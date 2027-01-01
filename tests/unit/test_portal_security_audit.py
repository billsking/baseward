"""Security event limits and audit-failure behavior through the portal HTTP boundary."""

import base64
import re

import httpx
import pytest
from asgi_lifespan import LifespanManager
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.access.service import AccessService
from app.config import Settings
from app.db.models import AdminUser, AuditLog
from app.main import create_app
from app.portal import routes


def csrf(response):
    return re.search(r'name="_csrf" value="([^"]+)"', response.text).group(1)


@pytest.mark.asyncio
async def test_login_audit_failure_and_flood_bound(tmp_path, monkeypatch):
    settings = Settings(
        _env_file=None,
        master_key=base64.b64encode(b"f" * 32).decode(),
        db_url=f"sqlite+aiosqlite:///{tmp_path / 'audit.db'}",
        db_host=None,
        db_user=None,
        db_password=None,
        admin_user="root",
        admin_password="synthetic-admin-123",
        admin_mfa_mode="off",
        cookie_secure=False,
        mysql_export_enabled=False,
        datasource_health_interval_seconds=0,
        log_level="WARNING",
    )
    app = create_app(settings)
    async with LifespanManager(app):
        factory = app.state.services.session_factory
        async with factory() as session:
            actor = await session.scalar(select(AdminUser.id))
        access = AccessService(factory)
        user = await access.create_user("verified-user", "test-password-123", actor)
        other = await access.create_user("other-user", "other-password-123", actor)
        transport = httpx.ASGITransport(app=app, client=("192.0.2.100", 1234))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as browser:

            async def login():
                page = await browser.get("/portal/login")
                return await browser.post(
                    "/portal/login",
                    data={
                        "_csrf": csrf(page),
                        "username": "verified-user",
                        "password": "test-password-123",
                    },
                )

            async def audit_failure(*args, **kwargs):
                raise IntegrityError(
                    "test insert", {"secret": "not-to-log"}, Exception("failure")
                )

            with monkeypatch.context() as patch:
                patch.setattr(AccessService, "record_security_event", audit_failure)
                result = await login()
                assert result.status_code == 503
                assert browser.cookies.get("gw_portal_session") is None

            monkeypatch.setattr(routes, "AUDIT_EVENT_LIMIT", 2)
            monkeypatch.setattr(routes, "_audit_clock", lambda: 6000.0)
            # Forged CSRF requests cannot amplify durable writes, even changing supplied names.
            for index in range(10):
                result = await browser.post(
                    "/portal/login",
                    data={
                        "_csrf": "bad",
                        "username": f"sensitive-guess-{index}",
                        "password": "sensitive-untrusted-password",
                    },
                )
                assert result.status_code == 400
            assert (await login()).status_code == 303
            async with factory() as session:
                records = list(
                    (
                        await session.scalars(
                            select(AuditLog).where(
                                AuditLog.event_type == "portal_security"
                            )
                        )
                    ).all()
                )
            assert len([x for x in records if x.tool == "portal_access_denied"]) == 2
            assert len([x for x in records if x.tool == "portal_audit_limited"]) == 1
            assert any(
                x.tool == "portal_login"
                and x.status == "success"
                and x.actor_id == user.id
                for x in records
            )
            assert all("sensitive-" not in str(x.__dict__) for x in records)

            # One valid account cannot exhaust a process-wide "successful" audit
            # budget or deny a different account, even behind the same IP.
            monkeypatch.setattr(routes, "LOGIN_SUCCESS_SOURCE_LIMIT", 2)
            monkeypatch.setattr(routes, "LOGIN_SUCCESS_ACCOUNT_LIMIT", 3)

            async def sign_in(client, name, password):
                client.cookies.clear()
                page = await client.get("/portal/login")
                return await client.post(
                    "/portal/login",
                    data={
                        "_csrf": csrf(page),
                        "username": name,
                        "password": password,
                    },
                )

            assert (
                await sign_in(browser, "verified-user", "test-password-123")
            ).status_code == 303
            for _ in range(3):
                assert (
                    await sign_in(browser, "verified-user", "test-password-123")
                ).status_code == 429
                assert browser.cookies.get("gw_portal_session") is None
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=("192.0.2.101", 1234)),
                base_url="http://test",
            ) as rotated:
                assert (
                    await sign_in(rotated, "verified-user", "test-password-123")
                ).status_code == 303
                assert (
                    await sign_in(rotated, "verified-user", "test-password-123")
                ).status_code == 429
            assert (
                await sign_in(browser, "other-user", "other-password-123")
            ).status_code == 303
            # Same actor can authenticate again only when its own window advances.
            monkeypatch.setattr(routes, "_audit_clock", lambda: 6061.0)
            assert (
                await sign_in(browser, "verified-user", "test-password-123")
            ).status_code == 303
            async with factory() as session:
                records = list(
                    (
                        await session.scalars(
                            select(AuditLog).where(
                                AuditLog.event_type == "portal_security"
                            )
                        )
                    ).all()
                )
            assert any(
                x.tool == "portal_login_rate"
                and x.actor_id == user.id
                and x.status == "denied"
                for x in records
            )
            assert any(
                x.tool == "portal_login"
                and x.actor_id == other.id
                and x.status == "success"
                for x in records
            )
            assert not any(
                "test-password-123" in str(x.__dict__)
                or "other-password-123" in str(x.__dict__)
                for x in records
            )
