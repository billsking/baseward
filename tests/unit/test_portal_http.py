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
        mysql_export_enabled=False,
        log_level="WARNING",
    )
    app = create_app(settings)
    async with LifespanManager(app):
        async with app.state.services.session_factory.begin() as db:
            now = utcnow()
            row = DataSource(
                name="secret-internal",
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
        transport = httpx.ASGITransport(app=app)
        async with (
            httpx.AsyncClient(
                transport=transport, base_url="http://test", follow_redirects=False
            ) as admin,
            httpx.AsyncClient(
                transport=transport, base_url="http://test", follow_redirects=False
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
                        "request_id": request_id,
                        "decision": "approve",
                        "reason": "Business purpose approved",
                        "scope": scope,
                    },
                )
            ).status_code == 303
            home = await user.get("/portal")
            grant_id = re.search(r'name="grant_id" value="([^"]+)"', home.text).group(1)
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
            assert (
                await user.post(
                    "/portal/token/revoke", data={"_csrf": u_csrf, "token_id": token_id}
                )
            ).status_code == 303
            assert await app.state.services.tokens.authenticate(plain) is None
