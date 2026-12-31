"""Grant history must reflect saved permissions and share the audit transaction."""

from datetime import timedelta

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.audit.service import AuditService
from app.clock import utcnow
from app.db.models import ApiToken, AuditLog, DataSource, TokenScopeHistory, TokenScopeRow
from app.db.schema import ensure_schema
from app.errors import ValidationError
from app.tokens.history import grants
from app.tokens.scope import UNRESTRICTED, TokenScope
from app.tokens.service import TokenService

SOURCE = TokenScope.from_dict({"datasources": [1]})
EMPTY = TokenScope.from_dict({"datasources": [1], "unrestricted_tables": []})
DATABASE = TokenScope.from_dict({
    "datasources": [1], "unrestricted_tables": [], "unrestricted_databases": [[1, "sales"]],
})


def table(*columns):
    return TokenScope.from_dict({
        "datasources": [1], "tables": [[1, "sales", "orders"]],
        "columns": [[1, "sales", "orders", name] for name in columns],
        "unrestricted_tables": [], "unrestricted_databases": [],
    })


@pytest.mark.parametrize(("before", "after", "expanded"), [
    (UNRESTRICTED, SOURCE, False), (SOURCE, UNRESTRICTED, True),
    (SOURCE, DATABASE, False), (DATABASE, SOURCE, True),
    (EMPTY, DATABASE, True), (DATABASE, EMPTY, False),
    (table(), DATABASE, True), (DATABASE, table("id"), False),
    (table("id"), table(), True), (table(), table("id"), False),
    (table("id"), table("ID"), False), (table("id"), table("amount"), True),
    (table("id", "amount"), table("id"), False),
    (EMPTY, TokenScope.from_dict({"datasources": [2], "unrestricted_tables": []}), True),
])
def test_grant_expansion(before, after, expanded):
    old, new = grants(before), grants(after)
    assert any(not item.covered_by(old) for item in new - old) is expanded


@pytest.fixture
async def factory():
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as connection:
            await connection.exec_driver_sql("PRAGMA foreign_keys=ON")
        await ensure_schema(engine)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions.begin() as db:
            now = utcnow()
            db.add(DataSource(name="sales", host="localhost", username="test", password_cipher="x",
                              default_database="sales", enabled=1, created_at=now, updated_at=now))
        yield sessions
    finally:
        await engine.dispose()


@pytest.mark.parametrize("target", ["audit_log", "token_scope_history"])
async def test_issue_and_change_rollback_on_audit_failure(factory, target):
    tokens = TokenService(factory)
    _, token = await tokens.create("existing", table("id"))
    async with factory.begin() as db:
        await db.execute(text(f"""
            CREATE TRIGGER fail_insert BEFORE INSERT ON {target}
            BEGIN SELECT RAISE(ABORT, 'unavailable'); END
        """))
    with pytest.raises(ValidationError):
        await tokens.create("failed", DATABASE)
    for draft in (DATABASE, UNRESTRICTED):
        with pytest.raises(ValidationError):
            await tokens.update_scope(token.id, draft)
        assert await tokens.scope_for(token.id) == table("id")
    async with factory() as db:
        for model in (ApiToken, TokenScopeRow, AuditLog, TokenScopeHistory):
            assert len((await db.scalars(select(model))).all()) == 1


async def test_history_retention_delete_and_sqlite_id_reuse(factory):
    tokens = TokenService(factory)
    secret, token = await tokens.create("old", EMPTY)
    await tokens.update_scope(token.id, DATABASE, admin_username="ops", reason="  ticket 27  ")
    await tokens.update_scope(token.id, DATABASE, reason="no change")
    rows, total, page, first = await tokens.history_page(token.id, 99, 1)
    assert (total, page, rows[0].request_id) == (2, 2, first.request_id)
    assert first.event_type == "token_issued"
    rows, _, page, _ = await tokens.history_page(token.id, -1, 1)
    assert page == 1
    assert rows[0].expanded and rows[0].user_name == "ops" and rows[0].reason == "ticket 27"
    async with factory() as db:
        audit = await db.scalar(select(AuditLog).where(AuditLog.request_id == rows[0].request_id))
        change = await db.get(TokenScopeHistory, audit.id)
        assert change.before_json == EMPTY.to_json() and change.after_json == DATABASE.to_json()
        assert secret not in str(vars(audit)) + str(vars(change))
    await tokens.delete(token.id)
    _, new = await tokens.create("new")
    assert new.id == token.id
    assert (await tokens.history_page(new.id, 1))[1] == 1
    assert (await AuditService(factory).scope_change(audit.request_id)).token_id is None
    await AuditService(factory).cleanup_once(utcnow() + timedelta(days=1000))
    assert (await tokens.history_page(new.id, 1))[1] == 0
    async with factory() as db:
        assert await db.scalar(select(TokenScopeHistory)) is None


async def test_legacy_upgrade_and_repair(factory):
    tokens = TokenService(factory)
    _, token = await tokens.create("legacy", SOURCE)
    async with factory.begin() as db:
        await db.execute(text("DROP TABLE token_scope_history"))
        await db.execute(delete(AuditLog))
        (await db.get(TokenScopeRow, token.id)).scope_json = "broken"
    engine = factory.kw["bind"]
    await ensure_schema(engine)
    await ensure_schema(engine)
    assert (await tokens.history_page(token.id, 1))[3] is None
    await tokens.update_scope(token.id, table("id"))
    first = (await tokens.history_page(token.id, 1))[3]
    assert first.event_type == "token_scope_changed" and not first.has_before
    assert not first.expanded and first.added_count == first.removed_count == 0


async def test_plaintext_and_invalid_reason_never_recorded(factory):
    tokens = TokenService(factory)
    secret, token = await tokens.create("alice")
    for reason in ("x" * 257, "x\x00y", "Bearer " + secret):
        with pytest.raises(ValidationError):
            await tokens.update_scope(token.id, SOURCE, reason=reason)
    with pytest.raises(ValidationError):
        await tokens.create("other", table(secret))
    assert await tokens.scope_for(token.id) == UNRESTRICTED
    assert len(await tokens.list_all()) == 1
    assert (await tokens.history_page(token.id, 1))[1] == 1
