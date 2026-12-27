"""Admin UI for token kinds and short-lived credentials (SQLite, no MySQL)."""

from __future__ import annotations

import base64
import re
from datetime import timedelta

import httpx
import pytest
from asgi_lifespan import LifespanManager
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.clock import utcnow
from app.config import Settings
from app.db.models import ApiToken, AuditLog, DataSource, ShortCredential
from app.main import create_app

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
        },
    )


async def test_create_exchange_token_forces_require(env) -> None:
    services, client, csrf = env
    response = await _create_token(client, csrf, kind="exchange", policy="ignore")
    assert response.status_code == 200
    assert "gw_" in response.text
    async with services.session_factory() as session:
        row = await session.scalar(select(ApiToken).where(ApiToken.user_name == "bot"))
    assert row.token_kind == "exchange"
    assert row.actor_policy == "require"
    listing = await client.get("/admin/tokens")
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
    assert response.status_code == 200
    assert "token_kind 必须是 access/exchange 之一" in response.text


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
