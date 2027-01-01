"""Actual HTTP user portal and admin approval flow using synthetic isolated SQLite."""

from __future__ import annotations

import base64
import re

import httpx
import pytest
from asgi_lifespan import LifespanManager

from app.clock import utcnow
from app.config import Settings
from app.db.models import DataSource
from app.main import create_app


def csrf(response):
    match = re.search(r'name="_csrf" value="([^"]+)"', response.text)
    assert match, response.status_code
    return match.group(1)


def secret(response):
    match = re.search(r"<pre>([^<]+)</pre>", response.text)
    assert match
    return match.group(1)


@pytest.mark.asyncio
async def test_portal_http_flow(tmp_path, monkeypatch):
    for key in (
        "GATEWAY_DB_URL",
        "GATEWAY_DB_HOST",
        "GATEWAY_DB_USER",
        "GATEWAY_DB_PASSWORD",
        "GATEWAY_DB_PATH",
    ):
        monkeypatch.delenv(key, raising=False)
    settings = Settings(
        _env_file=None,
        master_key=base64.b64encode(b"p" * 32).decode(),
        db_url=None,
        db_host=None,
        db_user=None,
        db_password=None,
        db_path=str(tmp_path / "portal.db"),
        admin_user="root",
        admin_password="synthetic-admin-123",
        admin_mfa_mode="off",
        cookie_secure=False,
        trusted_proxies="127.0.0.1/32",
        mysql_export_enabled=False,
        datasource_health_interval_seconds=0,
        log_level="WARNING",
    )
    app = create_app(settings)
    async with LifespanManager(app):
        async with app.state.services.session_factory.begin() as db:
            now = utcnow()
            row = DataSource(
                name="secret-internal",
                remark="internal-only-note",
                host="127.0.0.1",
                port=1,
                username="private-reader",
                password_cipher="synthetic-not-used",
                default_database="private_db",
                enabled=1,
                is_read_only=1,
                created_at=now,
                updated_at=now,
            )
            db.add(row)
            await db.flush()
            dsid = row.id
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 12345))
        async with (
            httpx.AsyncClient(
                transport=transport,
                base_url="http://test",
                follow_redirects=False,
                headers={"X-Forwarded-For": "192.0.2.11"},
            ) as admin,
            httpx.AsyncClient(
                transport=transport,
                base_url="http://test",
                follow_redirects=False,
                headers={"X-Forwarded-For": "192.0.2.12"},
            ) as user,
        ):
            login = await admin.post(
                "/admin/login",
                data={"username": "root", "password": "synthetic-admin-123"},
            )
            assert login.status_code == 302
            admin_page = await admin.get("/admin/access?lang=en")
            assert admin_page.status_code == 200
            a_csrf = csrf(admin_page)

            import json

            scope = json.dumps(
                {
                    "datasources": [dsid],
                    "tables": [[dsid, "private_db", "orders"]],
                    "columns": [],
                    "unrestricted_tables": [],
                    "unrestricted_databases": [],
                }
            )
            response = await admin.post(
                "/admin/access/catalog",
                data={
                    "_csrf": a_csrf,
                    "datasource_id": dsid,
                    "title": "Sales data",
                    "summary": "Quarterly sales data",
                    "scope": scope,
                    "enabled": "1",
                },
            )
            assert response.status_code == 303
            created = await admin.post(
                "/admin/access/user-create", data={"_csrf": a_csrf, "username": "alice"}
            )
            assert created.status_code == 200
            temp = secret(created)
            assert created.headers["cache-control"] == "no-store"
            assert (await user.get("/portal")).headers["location"] == "/portal/login"
            assert (
                await user.post(
                    "/portal/login", data={"username": "alice", "password": temp}
                )
            ).status_code == 400
            page = await user.get("/portal/login?lang=en")
            signed_in = await user.post(
                "/portal/login",
                data={"_csrf": csrf(page), "username": "alice", "password": temp},
            )
            assert signed_in.headers["location"] == "/portal/password"
            assert "Path=/portal" in signed_in.headers["set-cookie"]
            assert "HttpOnly" in signed_in.headers["set-cookie"]
            assert (await user.get("/portal")).headers["location"] == "/portal/password"
            page = await user.get("/portal/password")
            initial_cookie = user.cookies.get("gw_portal_session")
            same = await user.post(
                "/portal/password",
                data={
                    "_csrf": csrf(page),
                    "old_password": temp,
                    "new_password": temp,
                    "confirm_password": temp,
                },
            )
            assert same.status_code == 400
            wrong = await user.post(
                "/portal/password",
                data={
                    "_csrf": csrf(page),
                    "old_password": "wrong-password-not-logged",
                    "new_password": "new-secure-pass-123",
                    "confirm_password": "new-secure-pass-123",
                },
            )
            assert wrong.status_code == 400
            changed = await user.post(
                "/portal/password",
                data={
                    "_csrf": csrf(page),
                    "old_password": temp,
                    "new_password": "new-secure-pass-123",
                    "confirm_password": "new-secure-pass-123",
                },
            )
            assert changed.headers["location"] == "/portal/login"

            page = await user.get("/portal/login?lang=en")
            signed_in = await user.post(
                "/portal/login",
                data={
                    "_csrf": csrf(page),
                    "username": "alice",
                    "password": "new-secure-pass-123",
                },
            )
            assert signed_in.headers["location"] == "/portal"
            home = await user.get("/portal")
            assert home.status_code == 200
            assert "Sales data" in home.text and "private_db" not in home.text
            assert (
                "secret-internal" not in home.text and "private-reader" not in home.text
            )
            assert (await user.get("/admin/access")).status_code == 401
            # Even renaming a portal token to the admin cookie does not authenticate it.
            portal_cookie = user.cookies.get("gw_portal_session")
            assert (
                await user.get(
                    "/admin/access",
                    headers={"cookie": f"gw_admin_session={portal_cookie}"},
                )
            ).status_code == 401
            u_csrf = csrf(home)
            admin_cookie = admin.cookies.get("gw_admin_session")
            for cookie in [initial_cookie, admin_cookie]:
                assert (
                    await user.get(
                        "/portal", headers={"cookie": f"gw_portal_session={cookie}"}
                    )
                ).headers["location"] == "/portal/login"
            assert (
                await admin.post(
                    "/admin/access/user-create",
                    data={"_csrf": u_csrf, "username": "blocked"},
                )
            ).status_code == 400
            revision = re.search(r'name="revision" value="([^"]+)"', home.text).group(1)
            request_data = dict(
                _csrf=u_csrf,
                datasource_id=dsid,
                days=7,
                purpose="Annual report",
                revision=revision,
                choice=0,
            )
            for change in [
                dict(choice=""),
                dict(choice=-1),
                dict(choice=1),
                dict(revision="stale"),
                dict(scope=scope),
                dict(_csrf=a_csrf),
                dict(_csrf="非法"),
                dict(days=31),
                dict(datasource_id=2**80),
            ]:
                assert (
                    await user.post("/portal/request", data=request_data | change)
                ).status_code == 400
            bad = await user.post(
                "/portal/request",
                data={
                    "_csrf": "bad",
                    "datasource_id": dsid,
                    "purpose": "Annual report",
                    "days": "7",
                },
            )
            assert bad.status_code == 400
            requested = await user.post(
                "/portal/request",
                data={
                    "_csrf": u_csrf,
                    "choice": "0",
                    "revision": revision,
                    "datasource_id": dsid,
                    "purpose": "Annual report",
                    "days": "7",
                },
            )
            assert requested.status_code == 303
            queue = await admin.get("/admin/access?lang=en")
            request_id = re.search(
                r'name="request_id" value="([^"]+)"', queue.text
            ).group(1)
            assert (
                await admin.post(
                    "/admin/access/decide",
                    data={
                        "_csrf": a_csrf,
                        "decision": "approve",
                        "request_id": request_id,
                        "reason": "empty",
                    },
                )
            ).status_code == 400
            assert (
                await admin.post(
                    "/admin/access/decide",
                    data={
                        "_csrf": a_csrf,
                        "request_id": request_id,
                        "decision": "approve",
                        "reason": "Business purpose approved",
                        "scope": json.dumps(
                            json.loads(scope)
                            | {"columns": [[dsid, "private_db", "orders", "id"]]}
                        ),
                        "days": 5,
                    },
                )
            ).status_code == 303
            home = await user.get("/portal")
            home_en = await user.get("/portal?lang=en")
            grant_id = re.search(r'name="grant_id" value="([^"]+)"', home.text).group(1)
            assert "private_db" not in home.text
            assert "Approved scope is narrower than requested." in home_en.text
            assert "Approved duration is shorter than requested." in home_en.text
            assert "Business purpose approved" in home_en.text
            assert "private_db" not in home_en.text
            issued = await user.post(
                "/portal/token/issue", data={"_csrf": u_csrf, "grant_id": grant_id}
            )
            assert issued.status_code == 200
            plain = secret(issued)
            assert plain.startswith("gw_")
            assert plain not in (await user.get("/portal")).text
            assert await app.state.services.tokens.authenticate(plain)
            token_id = re.search(r'name="token_id" value="([^"]+)"', issued.text).group(
                1
            )
            from app.access.service import AccessService
            from app.db.models import AdminUser
            from sqlalchemy import select

            async with app.state.services.session_factory() as db:
                actor = await db.scalar(
                    select(AdminUser.id).where(AdminUser.username == "root")
                )
            access = AccessService(app.state.services.session_factory)
            bob = await access.create_user("bob", "other-temporary-123", actor)
            await access.change_password(
                bob.id, "other-temporary-123", "other-permanent-123"
            )
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=("198.51.100.8", 1234)),
                base_url="http://test",
                headers={"X-Forwarded-For": "203.0.113.8"},
            ) as other:
                await other.post(
                    "/portal/login",
                    data={
                        "_csrf": csrf(await other.get("/portal/login")),
                        "username": "bob",
                        "password": "other-permanent-123",
                    },
                )
                bob_home = await other.get("/portal")
                assert (
                    "Annual report" not in bob_home.text
                    and grant_id not in bob_home.text
                )
                assert plain[:10] not in bob_home.text
                for verb, ids in [
                    ("issue", {"grant_id": grant_id}),
                    ("revoke", {"token_id": token_id}),
                ]:
                    assert (
                        await other.post(
                            "/portal/token/" + verb,
                            data={"_csrf": csrf(bob_home), "user_id": bob.id, **ids},
                        )
                    ).status_code == 400
            for path in ["policy", "delete", "scope", "disable"]:
                result = await admin.post(
                    f"/admin/tokens/{token_id}/{path}",
                    data={
                        "_csrf": a_csrf,
                        "actor_policy": "ignore",
                        "allow_unmasked_export": "1",
                        "scope_version": "0",
                        "scope": "{}",
                    },
                )
                assert result.status_code == 403
            headers = {
                "Authorization": f"Bearer {plain}",
                "Accept": "application/json, text/event-stream",
            }
            payload = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "list_datasources", "arguments": {}},
            }
            assert (
                await user.post("/api/exchange", headers=headers)
            ).status_code == 403
            listed = await user.post("/mcp", headers=headers, json=payload)
            assert listed.status_code == 200 and "orders" not in listed.text
            assert (
                "private_db" in listed.text and "internal-only-note" not in listed.text
            )
            assert (
                "127.0.0.1" not in listed.text and "private-reader" not in listed.text
            )
            assert (
                await user.post(
                    "/portal/token/revoke", data={"_csrf": u_csrf, "token_id": token_id}
                )
            ).status_code == 303
            assert await app.state.services.tokens.authenticate(plain) is None

            assert (
                await user.post("/mcp/", headers=headers, json=payload)
            ).status_code == 401
            assert (
                await user.post("/portal/logout", data={"_csrf": a_csrf})
            ).status_code == 400
            assert (await user.get("/portal")).status_code == 200
            logout = await user.post("/portal/logout", data={"_csrf": u_csrf})
            assert logout.headers["location"] == "/portal/login"
            assert (
                await user.get(
                    "/portal", headers={"Cookie": f"gw_portal_session={portal_cookie}"}
                )
            ).status_code == 303
            page = await user.get("/portal/login")
            await user.post(
                "/portal/login",
                data={
                    "_csrf": csrf(page),
                    "username": "alice",
                    "password": "new-secure-pass-123",
                },
            )
            again = await user.get("/portal")
            issued = await user.post(
                "/portal/token/issue", data={"_csrf": csrf(again), "grant_id": grant_id}
            )
            second = secret(issued)
            uid = re.search(r'name="user_id" value="([^"]+)"', queue.text).group(1)
            reset = await admin.post(
                "/admin/access/user-reset", data={"_csrf": a_csrf, "user_id": uid}
            )
            assert reset.status_code == 200
            assert await app.state.services.tokens.authenticate(second) is None
            assert (await user.get("/portal")).headers["location"] == "/portal/login"
            page = await user.get("/portal/login")
            for role in ("operator", "auditor", "unknown"):
                async with app.state.services.session_factory.begin() as db:
                    root = await db.scalar(
                        select(AdminUser).where(AdminUser.username == "root")
                    )
                    root.role = role
                assert (await admin.get("/admin/access")).status_code in (401, 403)
                assert (
                    await admin.post(
                        "/admin/access/user-create",
                        data={"_csrf": a_csrf, "username": "forbidden"},
                    )
                ).status_code in (401, 403)
            from app.security.login_guard import LoginGuard

            # A fixed 300-second window may roll over during password hashing.
            # Keep this scenario inside one window to test the cross-username IP
            # limit, not wall-clock timing. All prior HTTP actions still use the
            # real login guard and the existing lock arrays.
            app.state.portal_login_guard = LoginGuard(5, 300, 300, clock=lambda: 6000.0)
            for i in range(6):
                page = await user.post(
                    "/portal/login",
                    data={
                        "_csrf": csrf(page),
                        "username": f"rotating{i}",
                        "password": "wrong",
                    },
                )
                assert page.status_code == (401 if i < 5 else 429)
            from app.db.models import AuditLog

            async with app.state.services.session_factory() as db:
                events = (await db.scalars(select(AuditLog))).all()
            security = [
                event for event in events if event.event_type == "portal_security"
            ]
            assert any(
                event.tool == "portal_login"
                and event.status == "success"
                and event.client_ip == "192.0.2.12"
                and event.actor_id
                for event in security
            )
            assert any(
                event.tool == "portal_login"
                and event.status == "denied"
                and event.actor_id is None
                and event.user_name == "unknown"
                for event in security
            )
            assert any(event.tool == "portal_login_lock" for event in security)
            assert any(event.tool == "portal_password_denied" for event in security)
            assert any(
                event.tool == "portal_access_denied"
                and event.actor_id == bob.id
                and event.client_ip == "198.51.100.8"
                for event in security
            )
            assert any(event.tool == "access_admin_denied" for event in security)
            assert any(
                event.tool == "access_request_decide"
                and event.client_ip == "192.0.2.11"
                for event in events
            )
            assert any(
                event.tool == "access_token_issue" and event.client_ip == "192.0.2.12"
                for event in events
            )
            for event in events:
                record = str(event.__dict__)
                assert all(
                    value not in record
                    for value in (
                        "wrong-password-not-logged",
                        temp,
                        plain,
                        second,
                        "new-secure-pass-123",
                        "rotating0",
                        "203.0.113.8",
                    )
                )
