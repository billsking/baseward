"""Concurrent token grant editing: optimistic versions, conflict drafts, and audit consistency."""

from __future__ import annotations

import asyncio
import base64
import html
import json
import re

import httpx
import pytest
from asgi_lifespan import LifespanManager
from sqlalchemy import func, select, text

from app.clock import utcnow
from app.config import Settings
from app.db.models import ApiToken, AuditLog, DataSource, TokenScopeHistory, TokenScopeRow
from app.db.schema import create_management_engine, create_session_factory, ensure_schema
from app.errors import ScopeConflictError, ValidationError
from app.main import create_app
from app.tokens.scope import UNRESTRICTED, TokenScope
from app.tokens.service import TokenService

MASTER_KEY = base64.b64encode(b"k" * 32).decode("ascii")


def _settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None,
        master_key=MASTER_KEY,
        admin_user="admin",
        admin_password="admin-test-123",
        admin_mfa_mode="off",
        db_url=None,
        db_host=None,
        db_user=None,
        db_password=None,
        db_path=str(tmp_path / "scope.db"),
        log_level="WARNING",
    )


def _datasource_scope(ds_id: int) -> TokenScope:
    return TokenScope.from_dict({
        "datasources": [ds_id],
        "unrestricted_tables": [],
        "unrestricted_databases": [],
    })


def _table_scope(ds_id: int, table: str, columns: tuple[str, ...] = ()) -> TokenScope:
    return TokenScope.from_dict({
        "datasources": [ds_id],
        "tables": [[ds_id, "sales", table]],
        "columns": [[ds_id, "sales", table, name] for name in columns],
        "unrestricted_tables": [],
        "unrestricted_databases": [],
    })


def _all_tables_scope(ds_id: int) -> TokenScope:
    return TokenScope.from_dict({
        "datasources": [ds_id],
        "unrestricted_tables": [ds_id],
        "unrestricted_databases": [],
    })


@pytest.fixture
async def service_env(tmp_path):
    engine = create_management_engine(_settings(tmp_path))
    try:
        await ensure_schema(engine)
        factory = create_session_factory(engine)
        async with factory() as db:
            now = utcnow()
            source = DataSource(
                name="sales", host="localhost", username="test", password_cipher="x",
                default_database="sales", enabled=1, created_at=now, updated_at=now,
            )
            db.add(source)
            await db.commit()
            ds_id = source.id
        yield engine, factory, ds_id
    finally:
        await engine.dispose()


@pytest.fixture
def settings(tmp_path, monkeypatch) -> Settings:
    for key in (
        "GATEWAY_DB_URL", "GATEWAY_DB_HOST", "GATEWAY_DB_USER",
        "GATEWAY_DB_PASSWORD", "GATEWAY_DB_PATH",
    ):
        monkeypatch.delenv(key, raising=False)
    return _settings(tmp_path)


@pytest.fixture
async def env(settings):
    app = create_app(settings)
    async with LifespanManager(app):
        services = app.state.services
        now = utcnow()
        async with services.session_factory() as db:
            source = DataSource(
                name="sales", host="localhost", username="test", password_cipher="x",
                default_database="sales", enabled=1, created_at=now, updated_at=now,
            )
            db.add(source)
            await db.commit()
            ds_id = source.id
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
            yield services, client, csrf, ds_id


def _attr_scope(body: str, name: str) -> dict:
    match = re.search(fr'data-{name}="([^"]*)"', body)
    assert match is not None
    return json.loads(html.unescape(match.group(1)))


def _hidden_version(body: str) -> str:
    match = re.search(r'name="scope_version" value="([^"]*)"', body)
    assert match is not None
    return html.unescape(match.group(1))


async def _scope_post(client, csrf: str, token_id: int, scope: dict, **extra):
    form = {
        "_csrf": csrf,
        "scope_ds_mode": "specified" if scope.get("datasources") else "all",
        "scope_payload": json.dumps(scope),
        **extra,
    }
    return await client.post(f"/admin/tokens/{token_id}/scope", data=form)


async def test_version_tracks_restriction_unrestriction_and_noop(service_env):
    _, factory, ds_id = service_env
    tokens = TokenService(factory)
    _, token = await tokens.create("alice")
    restricted = _table_scope(ds_id, "orders", ("id",))

    assert await tokens.scope_and_version(token.id) == (UNRESTRICTED, 0)
    await tokens.update_scope(
        token.id, restricted, expected_version=0,
        admin_username="ops", reason="first restriction",
    )
    assert await tokens.scope_and_version(token.id) == (restricted, 1)

    # Stale saves fail before changing anything, even when re-saving the saved scope.
    stale = _all_tables_scope(ds_id)
    for draft in (stale, restricted):
        with pytest.raises(ScopeConflictError):
            await tokens.update_scope(token.id, draft, expected_version=0)
    assert await tokens.scope_and_version(token.id) == (restricted, 1)
    assert (await tokens.history_page(token.id, 1))[1] == 2

    # Re-saving an identical scope with the current version is still a no-op.
    await tokens.update_scope(token.id, restricted, expected_version=1)
    assert await tokens.scope_and_version(token.id) == (restricted, 1)
    assert (await tokens.history_page(token.id, 1))[1] == 2

    await tokens.update_scope(
        token.id, UNRESTRICTED, expected_version=1,
        admin_username="ops", reason="remove restriction",
    )
    scope, version = await tokens.scope_and_version(token.id)
    assert scope == UNRESTRICTED and version == 2
    async with factory() as db:
        assert await db.get(TokenScopeRow, token.id) is None
    rows, total, _, _ = await tokens.history_page(token.id, 1)
    assert total == 3
    assert rows[0].reason == "remove restriction" and rows[0].expanded
    async with factory() as db:
        audit = await db.scalar(
            select(AuditLog).where(AuditLog.request_id == rows[0].request_id)
        )
        change = await db.get(TokenScopeHistory, audit.id)
        assert change.before_json == restricted.to_json()
        assert change.after_json == UNRESTRICTED.to_json()

    with pytest.raises(ScopeConflictError):
        await tokens.update_scope(token.id, restricted, expected_version=1)
    assert await tokens.scope_and_version(token.id) == (UNRESTRICTED, 2)
    assert (await tokens.history_page(token.id, 1))[1] == 3

    for invalid in (-1, True, "1", 1.5):
        with pytest.raises(ValidationError):
            await tokens.update_scope(token.id, restricted, expected_version=invalid)


async def test_two_concurrent_restrictions_record_only_the_winner(service_env):
    _, factory, ds_id = service_env
    tokens = TokenService(factory)
    _, token = await tokens.create("race")
    first = _table_scope(ds_id, "users", ("phone",))
    second = _table_scope(ds_id, "orders", ("order_no",))

    results = await asyncio.gather(
        tokens.update_scope(
            token.id, first, expected_version=0, admin_username="op-a", reason="first"
        ),
        tokens.update_scope(
            token.id, second, expected_version=0, admin_username="op-b", reason="second"
        ),
        return_exceptions=True,
    )
    assert sum(result is None for result in results) == 1
    assert sum(isinstance(result, ScopeConflictError) for result in results) == 1

    scope, version = await tokens.scope_and_version(token.id)
    assert version == 1 and scope in (first, second)
    rows, total, _, _ = await tokens.history_page(token.id, 1)
    assert total == 2
    winner = rows[0]
    assert winner.reason in ("first", "second") and winner.user_name in ("op-a", "op-b")
    expected_after = first if winner.reason == "first" else second
    async with factory() as db:
        audit = await db.scalar(
            select(AuditLog).where(AuditLog.request_id == winner.request_id)
        )
        change = await db.get(TokenScopeHistory, audit.id)
        assert change.before_json == UNRESTRICTED.to_json()
        assert change.after_json == expected_after.to_json()
        assert await db.scalar(
            select(func.count()).select_from(AuditLog).where(
                AuditLog.event_type == "token_scope_changed"
            )
        ) == 1


async def test_concurrent_unrestriction_and_restriction_keep_one_winner(service_env):
    _, factory, ds_id = service_env
    tokens = TokenService(factory)
    _, token = await tokens.create("unrestrict-race", _table_scope(ds_id, "users"))
    narrowed = _table_scope(ds_id, "orders")

    results = await asyncio.gather(
        tokens.update_scope(
            token.id, UNRESTRICTED, expected_version=0,
            admin_username="op-a", reason="unrestrict",
        ),
        tokens.update_scope(
            token.id, narrowed, expected_version=0,
            admin_username="op-b", reason="narrow",
        ),
        return_exceptions=True,
    )
    assert sum(result is None for result in results) == 1
    assert sum(isinstance(result, ScopeConflictError) for result in results) == 1

    scope, version = await tokens.scope_and_version(token.id)
    assert version == 1 and scope in (UNRESTRICTED, narrowed)
    rows, total, _, _ = await tokens.history_page(token.id, 1)
    assert total == 2
    assert rows[0].user_name in ("op-a", "op-b")
    async with factory() as db:
        count = await db.scalar(
            select(func.count()).select_from(AuditLog).where(
                AuditLog.event_type == "token_scope_changed"
            )
        )
        assert count == 1


@pytest.mark.parametrize("target", ["audit_log", "token_scope_history"])
async def test_audit_failure_rolls_back_scope_and_version(service_env, target):
    _, factory, ds_id = service_env
    tokens = TokenService(factory)
    _, token = await tokens.create("rollback")
    draft = _datasource_scope(ds_id)
    async with factory.begin() as db:
        await db.execute(text(f"""
            CREATE TRIGGER fail_scope_save BEFORE INSERT ON {target}
            BEGIN SELECT RAISE(ABORT, 'unavailable'); END
        """))
    with pytest.raises(ValidationError):
        await tokens.update_scope(
            token.id, draft, expected_version=0, admin_username="ops", reason="ticket-1"
        )
    assert await tokens.scope_and_version(token.id) == (UNRESTRICTED, 0)
    assert (await tokens.history_page(token.id, 1))[1] == 1
    async with factory() as db:
        assert await db.get(TokenScopeRow, token.id) is None
        assert await db.scalar(
            select(func.count()).select_from(AuditLog).where(
                AuditLog.event_type == "token_scope_changed"
            )
        ) == 0
        await db.execute(text("DROP TRIGGER fail_scope_save"))
        await db.commit()
    await tokens.update_scope(
        token.id, draft, expected_version=0, admin_username="ops", reason="ticket-1"
    )
    assert await tokens.scope_and_version(token.id) == (draft, 1)


async def test_admin_conflict_preserves_draft_shows_latest_diff_and_requires_confirmation(env):
    services, client, csrf, ds_id = env
    _, token = await services.tokens.create("editor")
    saved = _all_tables_scope(ds_id)
    draft = _table_scope(ds_id, "orders", ("id",))

    assert (await client.get(f"/admin/tokens/{token.id}/scope")).json()["version"] == 0
    edit = await client.get(f"/admin/tokens/{token.id}/edit")
    assert _hidden_version(edit.text) == "0"
    assert 'data-conflict="0"' in edit.text

    first = await _scope_post(
        client, csrf, token.id, saved.to_dict(), scope_version="0", reason="ticket-a"
    )
    assert first.status_code == 302
    assert (await client.get(f"/admin/tokens/{token.id}/scope")).json()["version"] == 1

    conflict = await _scope_post(
        client, csrf, token.id, draft.to_dict(), scope_version="0", reason="ticket-b"
    )
    assert conflict.status_code == 409
    assert 'data-conflict="1"' in conflict.text
    assert _hidden_version(conflict.text) == "1"
    assert _attr_scope(conflict.text, "initial") == draft.to_dict()
    assert _attr_scope(conflict.text, "saved") == saved.to_dict()
    assert 'name="conflict_confirmed" value="1"' in conflict.text
    assert "required" in re.search(r'<input[^>]*data-scope-conflict-confirm[^>]*>', conflict.text).group(0)
    assert 'value="ticket-b"' in conflict.text
    assert "授权已被其他管理员更新" in conflict.text

    assert await services.tokens.scope_and_version(token.id) == (saved, 1)
    assert (await services.tokens.history_page(token.id, 1))[1] == 2
    async with services.session_factory() as db:
        assert await db.scalar(
            select(func.count()).select_from(AuditLog).where(
                AuditLog.event_type == "token_scope_changed"
            )
        ) == 1

    unconfirmed = await _scope_post(
        client, csrf, token.id, draft.to_dict(), scope_version="1",
        reason="ticket-b", conflict_confirm_required="1",
    )
    assert unconfirmed.status_code == 400
    assert 'data-conflict="1"' in unconfirmed.text
    assert _attr_scope(unconfirmed.text, "initial") == draft.to_dict()
    assert _attr_scope(unconfirmed.text, "saved") == saved.to_dict()
    assert "请先确认最新授权差异" in unconfirmed.text
    assert await services.tokens.scope_and_version(token.id) == (saved, 1)

    confirmed = await _scope_post(
        client, csrf, token.id, draft.to_dict(), scope_version="1",
        reason="ticket-b", conflict_confirm_required="1", conflict_confirmed="1",
    )
    assert confirmed.status_code == 302
    assert await services.tokens.scope_and_version(token.id) == (draft, 2)
    rows, total, _, _ = await services.tokens.history_page(token.id, 1)
    assert total == 3
    assert rows[0].reason == "ticket-b" and rows[0].user_name == "admin"
    async with services.session_factory() as db:
        audit = await db.scalar(
            select(AuditLog).where(AuditLog.request_id == rows[0].request_id)
        )
        change = await db.get(TokenScopeHistory, audit.id)
        assert change.before_json == saved.to_json()
        assert change.after_json == draft.to_json()
        assert await db.scalar(
            select(func.count()).select_from(AuditLog).where(
                AuditLog.event_type == "token_scope_changed"
            )
        ) == 2


async def test_conflict_repeats_against_newer_saved_version_and_keeps_draft(env):
    services, client, csrf, ds_id = env
    _, token = await services.tokens.create("repeat")
    scope_a = _table_scope(ds_id, "users", ("phone",))
    scope_b = _table_scope(ds_id, "orders", ("order_no",))
    scope_c = _datasource_scope(ds_id)

    assert (await _scope_post(
        client, csrf, token.id, scope_b.to_dict(), scope_version="0"
    )).status_code == 302
    first_conflict = await _scope_post(
        client, csrf, token.id, scope_a.to_dict(), scope_version="0", reason="draft-a"
    )
    assert first_conflict.status_code == 409
    assert _hidden_version(first_conflict.text) == "1"
    assert _attr_scope(first_conflict.text, "saved") == scope_b.to_dict()
    assert _attr_scope(first_conflict.text, "initial") == scope_a.to_dict()

    assert (await _scope_post(
        client, csrf, token.id, scope_c.to_dict(), scope_version="1", reason="ticket-c"
    )).status_code == 302
    second_conflict = await _scope_post(
        client, csrf, token.id, scope_a.to_dict(), scope_version="1",
        reason="draft-a", conflict_confirm_required="1", conflict_confirmed="1",
    )
    assert second_conflict.status_code == 409
    assert _hidden_version(second_conflict.text) == "2"
    assert _attr_scope(second_conflict.text, "saved") == scope_c.to_dict()
    assert _attr_scope(second_conflict.text, "initial") == scope_a.to_dict()
    assert await services.tokens.scope_and_version(token.id) == (scope_c, 2)

    final = await _scope_post(
        client, csrf, token.id, scope_a.to_dict(), scope_version="2",
        reason="ticket-a", conflict_confirm_required="1", conflict_confirmed="1",
    )
    assert final.status_code == 302
    assert await services.tokens.scope_and_version(token.id) == (scope_a, 3)
    rows, total, _, _ = await services.tokens.history_page(token.id, 1)
    assert [row.reason for row in rows] == ["ticket-a", "ticket-c", "", ""]
    async with services.session_factory() as db:
        audit = await db.scalar(
            select(AuditLog).where(AuditLog.request_id == rows[0].request_id)
        )
        change = await db.get(TokenScopeHistory, audit.id)
        assert change.before_json == scope_c.to_json()
        assert change.after_json == scope_a.to_json()
        assert await db.scalar(
            select(func.count()).select_from(AuditLog).where(
                AuditLog.event_type == "token_scope_changed"
            )
        ) == 3


async def test_admin_versions_cover_first_restriction_unrestriction_and_invalid_input(env):
    services, client, csrf, ds_id = env
    _, token = await services.tokens.create("lifecycle")
    for missing in ("", "abc", "-1", "1.5", "2147483648"):
        bad = await _scope_post(
            client, csrf, token.id, _datasource_scope(ds_id).to_dict(),
            scope_version=missing,
        )
        assert bad.status_code == 400
        assert "授权版本无效" in bad.text
        assert await services.tokens.scope_and_version(token.id) == (UNRESTRICTED, 0)

    unrestricted = {"datasources": [], "tables": [], "columns": []}
    restricted = _datasource_scope(ds_id).to_dict()
    first = await _scope_post(client, csrf, token.id, restricted, scope_version="0")
    assert first.status_code == 302
    assert (await client.get(f"/admin/tokens/{token.id}/scope")).json()["version"] == 1
    edit = await client.get(f"/admin/tokens/{token.id}/edit")
    assert _hidden_version(edit.text) == "1"

    second = await _scope_post(client, csrf, token.id, unrestricted, scope_version="1")
    assert second.status_code == 302
    snapshot = (await client.get(f"/admin/tokens/{token.id}/scope")).json()
    assert snapshot["version"] == 2 and snapshot["scope"] == unrestricted
    assert (await services.tokens.history_page(token.id, 1))[1] == 3

    stale = await _scope_post(client, csrf, token.id, restricted, scope_version="1")
    assert stale.status_code == 409
    assert _hidden_version(stale.text) == "2"
    assert await services.tokens.scope_and_version(token.id) == (UNRESTRICTED, 2)
    async with services.session_factory() as db:
        row = await db.get(ApiToken, token.id)
        assert row.scope_version == 2
        assert await db.scalar(
            select(func.count()).select_from(TokenScopeRow).where(
                TokenScopeRow.token_id == token.id
            )
        ) == 0
