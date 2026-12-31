"""RBAC matrix, admin account lifecycle, and plaintext-export privilege gates (SQLite)."""

from __future__ import annotations

import base64
import re
from types import SimpleNamespace

import httpx
import pytest
from asgi_lifespan import LifespanManager
from sqlalchemy import func, select

from app.config import Settings
from app.db.models import AdminUser, AuditLog
from app.main import create_app
from app.security import admin_accounts
from app.security.admin_rbac import (
    ROLE_AUDITOR,
    ROLE_OPERATOR,
    ROLE_SUPER_ADMIN,
    is_json_admin_path,
    is_path_allowed,
)

MASTER_KEY = base64.b64encode(b"k" * 32).decode("ascii")


def _settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None,
        master_key=MASTER_KEY,
        db_url=None,
        db_host=None,
        db_user=None,
        db_password=None,
        db_path=str(tmp_path / "rbac.db"),
        admin_user="rootadmin",
        admin_password="root-admin-pass-1",
        admin_mfa_mode="off",
        log_level="WARNING",
    )


async def _login(app, username: str, password: str) -> httpx.AsyncClient:
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test", follow_redirects=False
    )
    response = await client.post(
        "/admin/login", data={"username": username, "password": password}
    )
    assert response.status_code == 302, response.text
    assert "gw_admin_session=" in response.headers.get("set-cookie", "")
    return client


async def _csrf(client: httpx.AsyncClient, path: str = "/admin/settings") -> str:
    page = await client.get(path)
    assert page.status_code == 200, page.text
    match = re.search(r'name="_csrf" value="([^"]+)"', page.text)
    assert match is not None
    return match.group(1)


async def _create_account(
    root_client: httpx.AsyncClient, username: str, role: str, password: str = "user-pass-123"
):
    csrf = await _csrf(root_client, "/admin/admins")
    response = await root_client.post(
        "/admin/admins/new",
        data={
            "_csrf": csrf,
            "username": username,
            "password": password,
            "confirm_password": password,
            "role": role,
        },
    )
    assert response.status_code == 303, response.text


# ---------- Pure policy matrix ----------


def test_rbac_pure_matrix() -> None:
    # Public paths are open to unauthenticated callers before role evaluation.
    for method in ("GET", "POST"):
        assert is_path_allowed(ROLE_AUDITOR, method, "/admin/login")
        assert is_path_allowed(ROLE_AUDITOR, method, "/admin/login/mfa")

    # Self-service is available to every role.
    for role in (ROLE_SUPER_ADMIN, ROLE_OPERATOR, ROLE_AUDITOR):
        assert is_path_allowed(role, "GET", "/admin/settings")
        assert is_path_allowed(role, "POST", "/admin/settings/password")
        assert is_path_allowed(role, "POST", "/admin/settings/mfa/disable")
        assert is_path_allowed(role, "POST", "/admin/logout")
        assert is_path_allowed(role, "GET", "/admin/audit")
        assert is_path_allowed(role, "GET", "/admin/reports/3/download")

    # Admin accounts, global settings and audit cleanup belong to super_admin only.
    assert not is_path_allowed(ROLE_OPERATOR, "GET", "/admin/admins")
    assert not is_path_allowed(ROLE_OPERATOR, "POST", "/admin/admins/new")
    assert not is_path_allowed(ROLE_OPERATOR, "POST", "/admin/settings/retention")
    assert not is_path_allowed(ROLE_OPERATOR, "POST", "/admin/settings/cleanup")
    assert not is_path_allowed(ROLE_OPERATOR, "POST", "/admin/settings/ai-report")
    assert is_path_allowed(ROLE_SUPER_ADMIN, "POST", "/admin/settings/cleanup")

    # Operators write resources; auditors do not.
    assert is_path_allowed(ROLE_OPERATOR, "POST", "/admin/tokens/new")
    assert is_path_allowed(ROLE_OPERATOR, "POST", "/admin/reports/run")
    assert not is_path_allowed(ROLE_AUDITOR, "POST", "/admin/tokens/new")
    assert not is_path_allowed(ROLE_AUDITOR, "POST", "/admin/reports/run")
    assert not is_path_allowed(ROLE_AUDITOR, "GET", "/admin/credentials/new")
    assert not is_path_allowed(ROLE_AUDITOR, "GET", "/admin/tokens/1/edit")
    assert not is_path_allowed(ROLE_AUDITOR, "GET", "/admin/datasources/new")

    # Unknown write endpoints fail closed to super_admin only.
    assert not is_path_allowed(ROLE_OPERATOR, "POST", "/admin/future-unclassified")
    assert is_path_allowed(ROLE_SUPER_ADMIN, "POST", "/admin/future-unclassified")


def test_json_admin_path_matching() -> None:
    assert is_json_admin_path("POST", "/admin/tokens/scope/simulate")
    assert is_path_allowed(ROLE_OPERATOR, "POST", "/admin/tokens/scope/simulate")
    assert is_json_admin_path("GET", "/admin/credentials/options")
    assert is_json_admin_path("GET", "/admin/tokens/5/scope")
    assert is_json_admin_path("GET", "/admin/datasources/2/databases")
    assert is_json_admin_path("POST", "/admin/datasources/new/databases/refresh")
    assert is_json_admin_path("POST", "/admin/datasources/2/databases/refresh")
    assert not is_json_admin_path("POST", "/admin/tokens/5/scope")
    assert not is_json_admin_path("GET", "/admin/admins")


# ---------- Admin account lifecycle ----------


async def test_admin_lifecycle_and_rbac_end_to_end(tmp_path) -> None:
    app = create_app(_settings(tmp_path))
    async with LifespanManager(app):
        services = app.state.services
        root_client = await _login(app, "rootadmin", "root-admin-pass-1")
        try:
            await _create_account(root_client, "op1", ROLE_OPERATOR)
            await _create_account(root_client, "aud1", ROLE_AUDITOR)

            # Duplicate username is rejected with 400, short password rejected with 400.
            csrf = await _csrf(root_client, "/admin/admins")
            dup = await root_client.post(
                "/admin/admins/new",
                data={"_csrf": csrf, "username": "op1", "password": "abcdefgh", "confirm_password": "abcdefgh", "role": ROLE_OPERATOR},
            )
            assert dup.status_code == 400
            short = await root_client.post(
                "/admin/admins/new",
                data={"_csrf": csrf, "username": "shorty", "password": "abc", "confirm_password": "abc", "role": ROLE_OPERATOR},
            )
            assert short.status_code == 400

            # Self role change / self disable are rejected.
            async with services.session_factory() as db:
                root_id = await db.scalar(select(AdminUser.id).where(AdminUser.username == "rootadmin"))
            with pytest.raises(Exception):
                await admin_accounts.change_role(
                    services.session_factory, admin_id=root_id, role=ROLE_OPERATOR, actor_admin_id=root_id
                )
            with pytest.raises(Exception):
                await admin_accounts.set_enabled(
                    services.session_factory, admin_id=root_id, enabled=False, actor_admin_id=root_id
                )

            # Operator and auditor permissions over real HTTP.
            op_client = await _login(app, "op1", "user-pass-123")
            aud_client = await _login(app, "aud1", "user-pass-123")
            try:
                # Nav entry for admins page hidden for non-super roles.
                op_settings = await op_client.get("/admin/settings")
                assert 'href="/admin/admins"' not in op_settings.text
                assert "/admin/settings/retention" not in op_settings.text
                assert "/admin/settings/password" in op_settings.text

                assert (await op_client.get("/admin/datasources")).status_code == 200
                assert (await op_client.get("/admin/admins")).status_code == 403
                assert (await op_client.get("/admin/credentials/new")).status_code == 200

                op_csrf = await _csrf(op_client)
                retention = await op_client.post(
                    "/admin/settings/retention",
                    data={"_csrf": op_csrf, "retention_days": "90"},
                )
                assert retention.status_code == 403

                assert (await aud_client.get("/admin/audit")).status_code == 200
                assert (await aud_client.get("/admin/tokens")).status_code == 200
                assert (await aud_client.get("/admin/tokens/1/edit")).status_code == 403
                assert (await aud_client.get("/admin/credentials/new")).status_code == 403

                aud_csrf = await _csrf(aud_client)
                created = await op_client.post("/admin/tokens/new", data={
                    "_csrf": op_csrf, "user_name": "readonly-view", "scope_ds_mode": "all",
                    "scope_payload": '{"datasources":[]}', "reason": "request-462",
                })
                assert created.status_code == 303
                token = (await services.tokens.list_all())[0]
                path = f"/admin/tokens/{token.id}"
                listing = (await aud_client.get("/admin/tokens")).text
                assert f"{path}/history" in listing
                assert all(f"{path}/{action}" not in listing for action in ("edit", "disable", "delete"))
                history = await aud_client.get(f"{path}/history")
                assert history.status_code == 200
                assert "request-462" in history.text and "op1" in history.text
                assert f"{path}/edit" not in history.text
                record = (await services.tokens.history_page(token.id, 1))[3]
                detail = await aud_client.get(f"/admin/audit/{record.request_id}")
                assert detail.status_code == 200 and "request-462" in detail.text
                assert (await aud_client.post(f"{path}/scope", data={"_csrf": aud_csrf})).status_code == 403

                tok_new = await aud_client.post(
                    "/admin/tokens/new", data={"_csrf": aud_csrf, "user_name": "bad"}
                )
                assert tok_new.status_code == 403

                # JSON endpoints return JSON 401/403 instead of HTML.
                unauth_json = httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="http://test"
                )
                async with unauth_json:
                    assert (await unauth_json.get(f"{path}/history")).status_code in (302, 401)
                    r401 = await unauth_json.get("/admin/credentials/options")
                assert r401.status_code == 401
                assert r401.headers["content-type"].startswith("application/json")
                r403 = await aud_client.post(
                    "/admin/datasources/1/databases/refresh",
                    data={"_csrf": aud_csrf},
                )
                assert r403.status_code == 403
                assert r403.headers["content-type"].startswith("application/json")
                assert r403.json()["error"]["code"] == "FORBIDDEN"
                simulation = await aud_client.post(
                    "/admin/tokens/scope/simulate", headers={"X-CSRF-Token": aud_csrf}, json={}
                )
                assert simulation.status_code == 403
                assert simulation.json()["error"]["code"] == "FORBIDDEN"

                # Role change invalidates the target's active session immediately.
                async with services.session_factory() as db:
                    op_id = await db.scalar(select(AdminUser.id).where(AdminUser.username == "op1"))
                root_csrf = await _csrf(root_client, "/admin/admins")
                promote = await root_client.post(
                    f"/admin/admins/{op_id}/role",
                    data={"_csrf": root_csrf, "role": ROLE_AUDITOR},
                )
                assert promote.status_code == 303
                after_demotion = await op_client.get("/admin/datasources")
                assert after_demotion.status_code == 401

                # Disabled account's cookie dies immediately and re-login is rejected.
                op2 = await _login(app, "aud1", "user-pass-123")
                async with services.session_factory() as db:
                    aud_id = await db.scalar(select(AdminUser.id).where(AdminUser.username == "aud1"))
                disable = await root_client.post(
                    f"/admin/admins/{aud_id}/status",
                    data={"_csrf": root_csrf, "enabled": "0"},
                )
                assert disable.status_code == 303
                assert (await op2.get("/admin/audit")).status_code == 401
                assert (await aud_client.get("/admin/audit")).status_code == 401
                reauth = httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="http://test"
                )
                async with reauth:
                    login = await reauth.post(
                        "/admin/login",
                        data={"username": "aud1", "password": "user-pass-123"},
                    )
                assert login.status_code == 401

                # Password reset by super admin revokes old password and sessions.
                reset = await root_client.post(
                    f"/admin/admins/{op_id}/password",
                    data={"_csrf": root_csrf, "password": "new-op-pass-456", "confirm_password": "new-op-pass-456"},
                )
                assert reset.status_code == 303
                fresh = await _login(app, "op1", "new-op-pass-456")
                await fresh.aclose()
            finally:
                await op_client.aclose()
                await aud_client.aclose()

            async with services.session_factory() as db:
                count = await db.scalar(
                    select(func.count()).select_from(AuditLog).where(AuditLog.event_type == "admin_account")
                )
            assert count >= 4
        finally:
            await root_client.aclose()


# ---------- Unmasked-export field gates ----------


async def test_operator_cannot_grant_or_issue_unmasked_export(tmp_path, monkeypatch) -> None:
    app = create_app(_settings(tmp_path))
    async with LifespanManager(app):
        services = app.state.services
        root_client = await _login(app, "rootadmin", "root-admin-pass-1")
        try:
            await _create_account(root_client, "op2", ROLE_OPERATOR)
            op_client = await _login(app, "op2", "user-pass-123")
            try:
                # Operator's tokens page has no allow_unmasked_export checkbox.
                tokens_page = await op_client.get("/admin/tokens")
                assert 'name="allow_unmasked_export"' not in tokens_page.text

                csrf = await _csrf(op_client, "/admin/tokens")
                created = False

                async def fake_create(*args, **kwargs):
                    nonlocal created
                    created = True
                    return "gw_plain", SimpleNamespace()

                monkeypatch.setattr(services.tokens, "create", fake_create)
                async def _async_empty(*args, **kwargs):
                    return []

                monkeypatch.setattr(services.tokens, "list_all", _async_empty)
                resp = await op_client.post(
                    "/admin/tokens/new",
                    data={
                        "_csrf": csrf,
                        "user_name": "alice",
                        "token_kind": "access",
                        "actor_policy": "ignore",
                        "allow_unmasked_export": "1",
                    },
                )
                assert resp.status_code == 400
                assert not created

                # Operator editing policy on a token that already has unmasked export must not strip it.
                token_row = SimpleNamespace(
                    id=7, user_name="alice", allow_unmasked_export=1, token_kind="access", actor_policy="ignore"
                )
                captured = {}

                async def fake_get(token_id):
                    return token_row

                async def fake_update_policy(token_id, actor_policy, allow_unmasked, user, ip):
                    captured["allow_unmasked_export"] = allow_unmasked

                async def fake_scope_for(token_id):
                    return SimpleNamespace(to_json=lambda: "{}")

                async def fake_scope_and_version(token_id):
                    return SimpleNamespace(to_json=lambda: "{}"), 0

                monkeypatch.setattr(services.tokens, "get", fake_get)
                monkeypatch.setattr(services.tokens, "update_policy", fake_update_policy)
                monkeypatch.setattr(services.tokens, "scope_for", fake_scope_for)
                monkeypatch.setattr(services.tokens, "scope_and_version", fake_scope_and_version)
                monkeypatch.setattr(services.datasources, "list_all", _async_empty)
                edit_resp = await op_client.post(
                    "/admin/tokens/7/policy",
                    data={"_csrf": csrf, "actor_policy": "ignore"},
                )
                assert edit_resp.status_code == 302, edit_resp.text
                assert captured["allow_unmasked_export"] is True

                # Trying to turn it ON for a token that lacks it is rejected.
                token_row.allow_unmasked_export = 0
                deny_resp = await op_client.post(
                    "/admin/tokens/7/policy",
                    data={"_csrf": csrf, "actor_policy": "ignore", "allow_unmasked_export": "1"},
                )
                assert deny_resp.status_code == 400

                # Plaintext credential issue is denied at form validation.
                cred_csrf = await _csrf(op_client, "/admin/credentials")
                issued = False

                async def fake_issue(**kwargs):
                    nonlocal issued
                    issued = True
                    return "acc", "pw"

                monkeypatch.setattr(services.credentials, "issue", fake_issue)
                cred_resp = await op_client.post(
                    "/admin/credentials/new",
                    data={
                        "_csrf": cred_csrf,
                        "token_id": "1",
                        "datasource_id": "1",
                        "kind": "short",
                        "unmask": "1",
                    },
                )
                assert cred_resp.status_code == 400
                assert not issued
            finally:
                await op_client.aclose()
        finally:
            await root_client.aclose()


async def test_last_enabled_super_admin_cannot_be_disabled_or_demoted(tmp_path) -> None:
    from app.clock import utcnow
    from app.db.schema import create_management_engine, create_session_factory, ensure_schema
    from app.errors import ValidationError

    settings = Settings(
        _env_file=None,
        master_key=MASTER_KEY,
        db_url=None,
        db_host=None,
        db_user=None,
        db_password=None,
        db_path=str(tmp_path / "last-super.db"),
    )
    engine = create_management_engine(settings)
    try:
        await ensure_schema(engine)
        factory = create_session_factory(engine)
        now = utcnow()
        async with factory() as db:
            db.add_all([
                AdminUser(
                    username="only-super", password_hash="x", role=ROLE_SUPER_ADMIN, enabled=1,
                    session_version=0, created_at=now, updated_at=now,
                ),
                AdminUser(
                    username="op", password_hash="x", role=ROLE_OPERATOR, enabled=1,
                    session_version=0, created_at=now, updated_at=now,
                ),
            ])
            await db.commit()
            super_id = await db.scalar(select(AdminUser.id).where(AdminUser.username == "only-super"))
            op_id = await db.scalar(select(AdminUser.id).where(AdminUser.username == "op"))

        with pytest.raises(ValidationError):
            await admin_accounts.set_enabled(
                factory, admin_id=super_id, enabled=False, actor_admin_id=op_id
            )
        with pytest.raises(ValidationError):
            await admin_accounts.change_role(
                factory, admin_id=super_id, role=ROLE_AUDITOR, actor_admin_id=op_id
            )
    finally:
        await engine.dispose()
