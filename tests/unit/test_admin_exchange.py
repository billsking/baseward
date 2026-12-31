"""Admin UI for token kinds and short-lived credentials (SQLite, no MySQL)."""

from __future__ import annotations

import base64
import html
import json
import re
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from asgi_lifespan import LifespanManager
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.clock import utcnow
from app.config import Settings
from app.db.models import ApiToken, AuditLog, DataSource, ShortCredential, TokenScopeRow
from app.main import create_app
from app.tokens.scope import UNRESTRICTED

MASTER_KEY = base64.b64encode(b"k" * 32).decode("ascii")
ACTOR_HEADERS = {
    "X-BaseWard-Actor-Provider": "dingtalk",
    "X-BaseWard-Actor-Id": "manager1234",
}


@pytest.fixture
def settings(monkeypatch, tmp_path) -> Settings:
    for key in (
        "GATEWAY_DB_URL",
        "GATEWAY_DB_HOST",
        "GATEWAY_DB_USER",
        "GATEWAY_DB_PASSWORD",
        "GATEWAY_DB_PATH",
    ):
        monkeypatch.delenv(key, raising=False)
    return Settings(
        _env_file=None,
        master_key=MASTER_KEY,
        admin_user="admin",
        admin_password="admin-test-123",
        db_path=str(tmp_path / "gateway.db"),
        log_level="WARNING",
    )


@pytest.fixture
async def env(settings):
    app = create_app(settings)
    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test", follow_redirects=False
        ) as client:
            response = await client.post(
                "/admin/login", data={"username": "admin", "password": "admin-test-123"}
            )
            assert response.status_code == 302
            dashboard = await client.get("/admin")
            csrf = re.search(r'name="_csrf" value="([^"]+)"', dashboard.text).group(1)
            yield app.state.services, client, csrf


async def _create_token(client, csrf, *, kind="access", name="bot", policy="ignore"):
    return await client.post(
        "/admin/tokens/new",
        data={
            "_csrf": csrf,
            "user_name": name,
            "actor_policy": policy,
            "token_kind": kind,
            "scope_ds_mode": "all",
            "scope_payload": '{"datasources":[],"tables":[],"columns":[]}',
        },
    )


async def test_token_scope_requires_explicit_unrestricted_selection(env) -> None:
    services, client, csrf = env
    for fields in (
        {},
        {"scope_payload": " ", "scope_ds_mode": "all"},
        {"scope_payload": "{}"},
        {"scope_payload": '{"datasources":[]}', "scope_ds_mode": "specified"},
        {"scope_payload": '{"datasources":[1]}', "scope_ds_mode": "all"},
    ):
        response = await client.post(
            "/admin/tokens/new", data={"_csrf": csrf, "user_name": "bot", **fields}
        )
        assert response.status_code == 400
        assert "授权范围格式不正确" in response.text
    assert await services.tokens.list_all() == []


async def test_scope_simulation_requires_csrf_and_valid_draft(env):
    _, client, csrf = env
    url = "/admin/tokens/scope/simulate"
    body = dict(datasource_id=1, scope_payload="{}", sql="SELECT 1", scope_ds_mode="all")
    assert (await client.post(url, json=body)).json()["error"]["code"] == "CSRF_FAILED"
    headers = {"X-CSRF-Token": csrf}
    for change in (dict(scope_payload=""), dict(scope_payload='{"datasources":false}'),
                   dict(scope_ds_mode="specified"), dict(sql=" "),
                   dict(sql="x" * 65537), dict(database=[]), dict(datasource_id=True)):
        response = await client.post(url, json=body | change, headers=headers)
        assert response.status_code == 400 and response.json()["error"]["code"] == "INVALID_ARGUMENT"
    assert (await client.post(url, json=body, headers=headers)).status_code == 404


async def test_invalid_saved_grant_lists_deny_authentication_and_show_broken_scope(env):
    services, client, _ = env
    secret, token = await services.tokens.create("broken-grants")
    now = utcnow()
    async with services.session_factory() as session:
        session.add(TokenScopeRow(token_id=token.id, scope_json='{"datasources":false}',
                                  created_at=now, updated_at=now))
        await session.commit()
    assert await services.tokens.authenticate(secret) is None
    response = await client.get(f"/admin/tokens/{token.id}/scope")
    assert response.json()["scope"]["datasources"] == [0]

    await services.tokens.update_scope(token.id, UNRESTRICTED)
    record = (await services.tokens.history_page(token.id, 1))[0][0]
    detail = await client.get(f"/admin/audit/{record.request_id}?view=added")
    assert "变更前范围不可用" in detail.text and "全部数据源" in detail.text
    assert re.findall(r'href="\?view=(\w+)[^"]*#grants"', detail.text) == ["after"]


async def test_scope_history_detail_large_grant_and_legacy_boundary(env):
    services, client, csrf = env
    now = utcnow()
    async with services.session_factory() as db:
        source = DataSource(name="sales", host="localhost", username="test", password_cipher="x",
                            default_database="sales", enabled=1, created_at=now, updated_at=now)
        db.add(source)
        await db.commit()
    scope = dict(
        datasources=[source.id], unrestricted_tables=[], unrestricted_databases=[],
        tables=[[source.id, "sales", "orders"]],
        columns=[[source.id, "sales", "orders", f"col_{i:04d}"] for i in range(2500)],
    )
    post = await client.post("/admin/tokens/new", data={
        "_csrf": csrf, "user_name": "reader", "scope_payload": json.dumps(scope),
        "scope_ds_mode": "specified", "reason": "<script>bad()</script>",
    })
    assert post.status_code == 303
    token = (await services.tokens.list_all())[0]
    url = f"/admin/tokens/{token.id}/history"
    assert (await client.get("/admin/tokens/99999/history")).status_code == 404
    assert url in (await client.get(f"/admin/tokens/{token.id}/edit")).text
    issued = await client.get(url)
    assert issued.status_code == 200 and "+2501" in issued.text
    assert "&lt;script&gt;" in issued.text and "<script>bad()" not in issued.text
    rows, _, _, _ = await services.tokens.history_page(token.id, 1)
    assert rows[0].user_name == "admin"
    path = f"/admin/audit/{rows[0].request_id}"
    first = await client.get(path)
    assert "col_0000" in first.text and "col_2499" not in first.text
    last = await client.get(path + "?view=after&page=999")
    assert "col_2499" in last.text and "col_0000" not in last.text
    async with services.session_factory() as db:
        await db.execute(text("DELETE FROM audit_log WHERE event_type='token_issued'"))
        await db.commit()
    assert "暂无可查记录" in (await client.get(url)).text
    result = await client.post(f"/admin/tokens/{token.id}/scope", data={
        "_csrf": csrf, "scope_version": "0", "scope_ds_mode": "all",
        "scope_payload": '{"datasources":[]}', "reason": "ticket-12",
    })
    assert result.status_code == 302
    history = await client.get(url)
    for value in ("缺少签发记录", "范围扩大", "ticket-12", "−2501"):
        assert value in history.text
    first = (await services.tokens.history_page(token.id, 1))[3]
    path = f"/admin/audit/{first.request_id}"
    assert "col_2499" in (await client.get(path + "?view=before&page=26")).text
    assert "col_0000" in (await client.get(path + "?view=removed")).text
    assert "全部数据源" in (await client.get(path + "?view=added")).text


async def test_scope_simulation_does_not_expose_connection_failures(env, monkeypatch):
    services, client, csrf = env
    draft = dict(datasource_id=1, scope_payload="{}", sql="SELECT 'private-input'", scope_ds_mode="all")
    ds = SimpleNamespace(id=1, name="test", enabled=True, default_database="db", is_read_only=True)
    monkeypatch.setattr(services.datasources, "get", AsyncMock(return_value=ds))
    monkeypatch.setattr(services.pool, "get", AsyncMock(side_effect=RuntimeError("private-host")))
    response = await client.post("/admin/tokens/scope/simulate", json=draft, headers={"X-CSRF-Token": csrf})
    assert response.status_code == 503 and response.json()["error"]["code"] == "SIMULATION_FAILED"
    assert "private-" not in response.text


async def test_failed_scope_save_preserves_saved_baseline_and_draft(env):
    services, client, csrf = env
    await services.tokens.create("original")
    token = (await services.tokens.list_all())[0]
    response = await client.post(
        f"/admin/tokens/{token.id}/scope",
        data={"_csrf": csrf, "scope_version": "0",
              "scope_payload": '{"datasources":[999]}', "scope_ds_mode": "specified",
              "reason": "review-321"},
    )
    assert response.status_code == 400
    assert 'value="review-321"' in response.text
    for attr, expected in (("saved", []), ("initial", [999])):
        raw = re.search(fr'data-{attr}="([^"]*)"', response.text).group(1)
        assert json.loads(html.unescape(raw))["datasources"] == expected


async def test_secret_in_reason_is_rejected_without_echo_or_audit(env):
    services, client, csrf = env
    secret, _ = await services.tokens.create("existing")
    response = await client.post("/admin/tokens/new", data={
        "_csrf": csrf, "user_name": "other", "scope_payload": '{"datasources":[]}',
        "scope_ds_mode": "all", "reason": f"Bearer {secret}",
    })
    assert response.status_code == 400 and secret not in response.text
    assert len(await services.tokens.list_all()) == 1
    assert secret not in str([vars(row) for row in await services.audit.recent(50)])


async def test_create_exchange_token_forces_require(env) -> None:
    services, client, csrf = env
    response = await _create_token(client, csrf, kind="exchange", policy="ignore")
    assert response.status_code == 303
    assert response.headers["location"] == "/admin/tokens"
    issued = await client.get(response.headers["location"])
    assert issued.status_code == 200
    assert "gw_" in issued.text
    assert "新 Token 已创建" in issued.text
    async with services.session_factory() as session:
        row = await session.scalar(select(ApiToken).where(ApiToken.user_name == "bot"))
    assert row.token_kind == "exchange"
    assert row.actor_policy == "require"
    listing = await client.get("/admin/tokens")
    assert "新 Token 已创建" not in listing.text
    assert 'name="token_kind"' in listing.text
    assert "仅换短期凭证" in listing.text


async def test_create_access_token_by_default(env) -> None:
    services, client, csrf = env
    await _create_token(client, csrf, name="alice")
    async with services.session_factory() as session:
        row = await session.scalar(select(ApiToken).where(ApiToken.user_name == "alice"))
    assert row.token_kind == "access"
    assert row.actor_policy == "ignore"


async def test_create_rejects_unknown_kind(env) -> None:
    _, client, csrf = env
    response = await _create_token(client, csrf, kind="root")
    assert response.status_code == 400
    assert "token_kind 必须是 access/exchange 之一" in response.text


async def test_token_create_failure_echoes_normalized_scope_and_mode(env) -> None:
    _, client, csrf = env
    first = await _create_token(client, csrf, name="dup")
    assert first.status_code == 303
    issued = await client.get(first.headers["location"])
    assert "新 Token 已创建" in issued.text

    duplicate = await _create_token(client, csrf, name="dup")
    assert duplicate.status_code == 400
    assert "已有启用 Token" in duplicate.text
    assert 'data-default-mode="all"' in duplicate.text
    initial = re.search(r'data-initial="([^"]*)"', duplicate.text)
    assert initial is not None
    assert json.loads(html.unescape(initial.group(1))) == {
        "datasources": [],
        "tables": [],
        "columns": [],
    }
    hidden = re.search(r'name="scope_payload" value="([^"]*)"', duplicate.text)
    assert hidden is not None
    assert json.loads(html.unescape(hidden.group(1))) == {
        "datasources": [],
        "tables": [],
        "columns": [],
    }

    bad_expiry = await client.post(
        "/admin/tokens/new",
        data={
            "_csrf": csrf,
            "user_name": "expiry-bot",
            "expires_at": "not-a-date",
            "scope_ds_mode": "all",
            "scope_payload": '{"datasources":[],"tables":[],"columns":[]}',
        },
    )
    assert bad_expiry.status_code == 400
    assert 'data-default-mode="all"' in bad_expiry.text


async def test_exchange_policy_downgrade_rejected(env) -> None:
    services, client, csrf = env
    await _create_token(client, csrf, kind="exchange")
    async with services.session_factory() as session:
        row = await session.scalar(select(ApiToken))
    response = await client.post(
        f"/admin/tokens/{row.id}/policy", data={"_csrf": csrf, "actor_policy": "ignore"}
    )
    assert response.status_code == 400
    assert "固定为 require" in response.text
    async with services.session_factory() as session:
        again = await session.get(ApiToken, row.id)
    assert again.actor_policy == "require"


async def test_short_credentials_page_and_revoke(env) -> None:
    services, client, csrf = env
    plaintext, _ = await services.tokens.create("bot", token_kind="exchange")
    issued = await client.post(
        "/api/exchange",
        headers={"Authorization": f"Bearer {plaintext}", **ACTOR_HEADERS},
        json={},
    )
    assert issued.status_code == 200
    page = await client.get("/admin/short-credentials")
    assert page.status_code == 200
    assert "manager1234" in page.text
    assert "sc_" in page.text
    async with services.session_factory() as session:
        row = await session.scalar(select(ShortCredential))
    revoked = await client.post(
        f"/admin/short-credentials/{row.id}/revoke", data={"_csrf": csrf}
    )
    assert revoked.status_code == 302
    assert "msg=short_credential_revoked" in revoked.headers["location"]
    async with services.session_factory() as session:
        again = await session.get(ShortCredential, row.id)
    assert again.revoked_at is not None
    follow = await client.get("/admin/short-credentials?msg=short_credential_revoked")
    assert "短期凭证已吊销" in follow.text
    url = "/admin/short-credentials?q=manager&status="
    assert "manager1234" in (await client.get(url + "revoked")).text
    assert "manager1234" not in (await client.get(url + "active")).text
    assert "manager1234" not in (await client.get("/admin/short-credentials?q=%25")).text


async def test_nav_links_short_credentials(env) -> None:
    _, client, _ = env
    page = await client.get("/admin")
    assert "/admin/short-credentials" in page.text

async def test_both_token_flags_and_audits_roll_back_together(env):
    services, client, csrf = env
    _, token = await services.tokens.create("policy")
    url = f"/admin/tokens/{token.id}/policy"
    form = {"_csrf": csrf, "actor_policy": "require", "allow_unmasked_export": "1"}
    async with services.engine.begin() as conn:
        await conn.execute(text("""
            CREATE TRIGGER fail_audit BEFORE INSERT ON audit_log
            WHEN NEW.tool = 'token_allow_unmasked_export'
            BEGIN SELECT RAISE(ABORT, 'audit unavailable'); END
        """))
    with pytest.raises(IntegrityError):
        await client.post(url, data=form)
    saved = await services.tokens.get(token.id)
    assert (saved.actor_policy, saved.allow_unmasked_export) == ("ignore", 0)
    async with services.session_factory() as db:
        assert not await db.scalar(select(AuditLog.id).where(AuditLog.tool == "token_actor_policy"))
        await db.execute(text("DROP TRIGGER fail_audit"))
        await db.commit()
    assert (await client.post(url, data=form)).status_code == 302
    saved = await services.tokens.get(token.id)
    assert (saved.actor_policy, saved.allow_unmasked_export) == ("require", 1)
    async with services.session_factory() as db:
        tools = (await db.scalars(select(AuditLog.tool).where(AuditLog.event_type == "setting_change"))).all()
        assert sorted(tools) == ["token_actor_policy", "token_allow_unmasked_export"]


async def test_filtered_token_pages_presets_and_credential_options(env):
    services, client, _ = env
    _, agent = await services.tokens.create("agent-only", actor_policy="require")
    _, exchange = await services.tokens.create("exchange-only", token_kind="exchange")
    _, access = await services.tokens.create("export-user")
    now = utcnow()
    async with services.session_factory() as db:
        db.add(DataSource(name="demo", host="localhost", username="test", password_cipher="x",
                          default_database="sales", enabled=1, created_at=now, updated_at=now))
        db.add_all([
            ApiToken(user_name=f"old_{i:02d}", token_hash=str(i), token_prefix=f"prefix_{i}",
                     enabled=1, created_at=now, expires_at=now - timedelta(days=1))
            for i in range(51)
        ])
        await db.commit()
        expired_id = await db.scalar(select(ApiToken.id).where(ApiToken.user_name == "old_00"))
    edit_page = await client.get(f"/admin/tokens/{expired_id}/edit")
    assert '<span class="badge badge-disabled">已过期</span>' in edit_page.text
    listing = await client.get("/admin/tokens?q=old_&status=expired&page=2")
    assert "old_00" in listing.text and "old_01" not in listing.text and "export-user" not in listing.text
    assert "q=old_&amp;status=expired&amp;page=1" in listing.text
    presets = (await client.get("/admin/tokens/scope/presets?page=2")).json()
    assert presets["pages"] == 2 and len(presets["tokens"]) == 4
    page = await client.get("/admin/credentials/new")
    assert "export-user" in page.text
    for token in (agent, exchange):
        assert token.user_name not in page.text
        assert (await client.get(f"/admin/credentials/options?token_id={token.id}")).status_code == 400
    options = await client.get(f"/admin/credentials/options?token_id={access.id}")
    assert options.json()["databases"] == ["sales"]
    assert options.json()["database"] == "sales"
