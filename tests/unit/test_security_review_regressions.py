"""Regression coverage for authorization, masking, credentials and export failure boundaries."""
from __future__ import annotations

import asyncio
import base64
import time
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest
from mysql_mimic.errors import MysqlError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlglot import parse_one

from app.audit.service import AuditService
from app.clock import utcnow
from app.config import Settings
from app.credentials.service import CredentialService
from app.db.models import ApiToken, Base, DataSource, ExportCredential
from app.errors import ValidationError
from app.masking.engine import EMPTY_PLAN, apply, build_plan
from app.mcp.introspect import describe_column_tables_query
from app.mysql import streaming
from app.mysql.identity import ExportConnectionContext
from app.mysql.session import ExportSession
from app.policy import scope as scope_policy
from app.policy.engine import WRITE_ON_READONLY, evaluate
from app.security.principal import Principal
from app.tokens.scope import ColumnRef, TableRef, build_scope
from app.tokens.service import TokenService


@pytest.fixture
def restricted_scope(monkeypatch):
    async def metadata(*args):
        return {
            ("demo", "orders"): ("id", "secret"),
            ("demo", "other"): ("id", "secret"),
        }

    monkeypatch.setattr(scope_policy, "load_columns", metadata)
    return build_scope(
        [1], [TableRef(1, "demo", "orders"), TableRef(1, "demo", "other")],
        [ColumnRef(1, "demo", "orders", "id"), ColumnRef(1, "demo", "other", "id")],
    )


@pytest.mark.parametrize("sql", [
    "SELECT ROW_NUMBER() OVER w FROM orders WINDOW w AS (ORDER BY (SELECT MAX(id) FROM hidden))",
    "SELECT jt.item FROM JSON_TABLE((SELECT JSON_ARRAYAGG(id) FROM hidden), '$[*]' COLUMNS(item INT PATH '$')) jt",
    "SELECT id FROM orders UNION SELECT 1 ORDER BY (SELECT id FROM hidden)",
])
async def test_all_query_positions_are_authorized(restricted_scope, sql):
    ast = parse_one(sql, read="mysql")
    with pytest.raises(scope_policy.ScopeViolation) as exc:
        await scope_policy.enforce(ast, restricted_scope, 1, "demo", None)
    assert exc.value.code == scope_policy.TABLE_DENIED


async def test_data_bearing_table_function_fails_closed_when_lineage_unknown(restricted_scope):
    ast = parse_one(
        "SELECT jt.item FROM JSON_TABLE((SELECT JSON_ARRAYAGG(id) FROM orders), '$[*]' COLUMNS(item INT PATH '$')) jt",
        read="mysql",
    )
    with pytest.raises(scope_policy.ScopeViolation) as exc:
        await scope_policy.enforce(ast, restricted_scope, 1, "demo", None)
    assert exc.value.code == scope_policy.FIELD_SCOPE_CHECK_FAILED


@pytest.mark.parametrize("sql", [
    "SELECT o.id FROM orders o JOIN other x USING (secret)",
    "SELECT o.id FROM orders o NATURAL JOIN other x",
])
async def test_implicit_join_requires_column_grants(restricted_scope, sql):
    with pytest.raises(scope_policy.ScopeViolation) as exc:
        await scope_policy.enforce(parse_one(sql, read="mysql"), restricted_scope, 1, "demo", None)
    assert exc.value.code == scope_policy.FIELD_DENIED


async def test_permitted_implicit_join_still_works(restricted_scope):
    ast = parse_one("SELECT o.id FROM orders o JOIN other x USING (id)", read="mysql")
    assert not await scope_policy.enforce(ast, restricted_scope, 1, "demo", None)


@pytest.mark.parametrize("sql", [
    "DELETE FROM a USING report.orders a WHERE a.id=1",
    "DELETE FROM orders USING report.orders WHERE orders.id=1",
    "DELETE FROM a,b USING demo.orders a JOIN report.orders b ON a.id=b.id WHERE a.id=1",
])
def test_delete_using_checks_actual_write_targets(sql):
    decision = evaluate(sql, default_database="demo", read_only_for=lambda db: db == "report")
    assert not decision.allowed
    assert decision.code == WRITE_ON_READONLY


def test_delete_using_readonly_join_remains_allowed():
    decision = evaluate(
        "DELETE FROM a USING demo.orders a JOIN report.orders b ON a.id=b.id WHERE a.id=1",
        default_database="demo", read_only_for=lambda db: db == "report",
    )
    assert decision.allowed


@pytest.mark.parametrize("sql", [
    "SELECT * FROM (SELECT id AS value FROM users UNION ALL SELECT phone AS p FROM users) x",
    "SELECT value FROM (SELECT 1 AS value UNION ALL SELECT phone AS p FROM users) x",
    "WITH c AS (SELECT id AS value FROM users UNION ALL SELECT phone AS p FROM users) SELECT * FROM c",
    "SELECT * FROM (SELECT id AS value FROM users UNION ALL SELECT 1 UNION ALL SELECT phone AS p FROM users) x",
])
def test_union_masks_by_position_not_branch_alias(sql):
    plan = build_plan(parse_one(sql, read="mysql"), 1, "demo", [])
    rows, masked = apply(plan, ["value"], [("13812345678",)], b"k" * 32)
    assert rows == [["138****5678"]]
    assert masked == ["value"]


def test_cte_declared_names_keep_duplicate_original_names_by_position():
    sql = "WITH c(a,b) AS (SELECT id AS x, phone AS x FROM users) SELECT b FROM c"
    plan = build_plan(parse_one(sql, read="mysql"), 1, "demo", [])
    rows, masked = apply(plan, ["b"], [("13812345678",)], b"k" * 32)
    assert rows == [["138****5678"]]
    assert masked == ["b"]


def test_unknown_union_wildcard_fails_closed():
    with pytest.raises(ValueError, match="UNION masking"):
        build_plan(parse_one("SELECT * FROM users UNION ALL SELECT phone FROM users", read="mysql"),
                   1, "demo", [])


def test_metadata_reverse_lookup_includes_column_filter():
    query, params = describe_column_tables_query(
        ["secret"], "demo", [("demo", "orders")],
        column_scope=([], [("demo", "orders", "id")], []),
    )
    assert "(c.table_schema, c.table_name, c.column_name) IN" in query
    assert params[3:6] == ["demo", "orders", "id"]


def _session(source_ip="192.0.2.1"):
    ds = NS(id=1)
    cred = NS(account_name="synthetic", source_ip=source_ip)
    principal = Principal("test", 1, "gw_test")
    services = NS(
        credentials=NS(
            get_for_auth=AsyncMock(return_value=(cred, None)),
            resolve_principal=AsyncMock(return_value=(principal, ds)),
        ),
        audit=NS(record_denied=AsyncMock()),
    )
    session = ExportSession(services, None, None, None)
    session.username = "synthetic"
    session._peer_ip = "192.0.2.1"
    session._ctx = ExportConnectionContext(cred, principal, ds, "192.0.2.1")
    session.database = "demo"
    return session, services


async def test_existing_connection_rechecks_ip():
    session, services = _session("192.0.2.2")
    with pytest.raises(MysqlError, match="CREDENTIAL_IP_MISMATCH"):
        await session._refresh_identity("request", "SELECT 1", time.perf_counter())
    services.credentials.resolve_principal.assert_not_awaited()


async def test_static_protocol_query_is_also_blocked_after_rebinding():
    session, services = _session("192.0.2.2")
    with pytest.raises(MysqlError, match="CREDENTIAL_IP_MISMATCH"):
        await session.handle_query("SELECT 1", {})
    services.credentials.resolve_principal.assert_not_awaited()


async def test_metadata_rechecks_current_identity_and_never_reuses_old_scope(monkeypatch):
    session, services = _session()
    monkeypatch.setattr("app.mysql.session.query_pipeline.database_options",
                        AsyncMock(return_value=(frozenset({"demo"}), [], [NS(name="demo")])))
    old, new = object(), object()
    session._load_schema = AsyncMock(side_effect=[old, new])
    assert await session.schema() is old
    assert await session.schema() is new
    assert services.credentials.get_for_auth.await_count == 2
    services.credentials.get_for_auth.return_value = (None, "CREDENTIAL_REVOKED")
    with pytest.raises(MysqlError, match="CREDENTIAL_REVOKED"):
        await session.schema()


def _stream(fetch):
    audit = NS(mark_success=AsyncMock(), mark_interrupted=AsyncMock(), mark_error_best_effort=AsyncMock())
    services = NS(mask_key=b"k" * 32, audit=audit, export_pool=NS(kill_query=AsyncMock()))
    cm = NS(__aexit__=AsyncMock())
    session = NS(release_quota=AsyncMock())
    # release_quota is synchronous
    from unittest.mock import Mock
    session.release_quota = Mock()
    cursor = NS(description=[("id",)], cursor=NS(fetchmany=fetch), thread_id=1)
    prepared = NS(request_id="test", started_at=time.perf_counter(), datasource=NS(id=1))
    settings = NS(mysql_export_max_seconds=0.05, mysql_export_fetch_batch=2, mysql_export_max_rows=10)
    rows = streaming.stream_rows(
        services=services, settings=settings, prepared=prepared, cursor=cursor,
        cursor_cm=cm, connection=None, plan=EMPTY_PLAN, session=session,
    )
    return rows, audit, services.export_pool, cm, session


async def test_stream_fetch_failure_is_not_audited_as_success():
    rows, audit, pool, cm, session = _stream(AsyncMock(side_effect=RuntimeError("synthetic")))
    with pytest.raises(RuntimeError):
        async for _ in rows:
            pass
    audit.mark_success.assert_not_awaited()
    audit.mark_error_best_effort.assert_awaited_once()
    pool.kill_query.assert_awaited_once()
    assert cm.__aexit__.await_args.args[0] is RuntimeError
    session.release_quota.assert_called_once()


async def test_stream_timeout_interrupts_stalled_fetch():
    async def stalled(_):
        await asyncio.sleep(10)
        return []
    rows, audit, pool, cm, session = _stream(stalled)
    with pytest.raises(streaming.ExportAborted, match="EXPORT_TIME_LIMIT"):
        async with asyncio.timeout(1):
            async for _ in rows:
                pass
    audit.mark_success.assert_not_awaited()
    audit.mark_interrupted.assert_awaited_once()
    pool.kill_query.assert_awaited_once()
    assert cm.__aexit__.await_args.args[0] is streaming.ExportAborted
    session.release_quota.assert_called_once()


async def test_concurrent_auto_issuance_is_atomic_across_service_instances(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'quota.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    settings = Settings(_env_file=None, master_key=base64.b64encode(b"k" * 32).decode(),
                        admin_password="test-password", mcp_export_max_active=1)
    try:
        async with factory() as db:
            now = utcnow()
            token = ApiToken(user_name="test", token_hash="a" * 64,
                             token_prefix="gw_test", created_at=now)
            ds = DataSource(name="demo", host="example.invalid", port=3306, username="test",
                            password_cipher="synthetic", default_database="demo",
                            created_at=now, updated_at=now)
            db.add_all([token, ds])
            await db.commit()
        tokens = TokenService(factory)
        audit = AuditService(factory)
        services = [CredentialService(factory, settings, tokens, None, audit) for _ in range(2)]
        kwargs = dict(token_id=token.id, datasource_id=ds.id, database="demo",
                      principal=Principal("test", token.id, token.token_prefix),
                      client_ip="192.0.2.1")
        await asyncio.gather(*[svc.issue_auto(trigger_request_id=str(i), **kwargs)
                               for i, svc in enumerate(services)])
        async with factory() as db:
            active = (await db.scalars(select(ExportCredential)
                                       .where(ExportCredential.revoked_at.is_(None)))).all()
            assert len(active) == 1
            account = active[0].account_name
        monkeypatch.setattr(services[0], "_create_credential",
                            AsyncMock(side_effect=ValidationError("synthetic insert failure")))
        with pytest.raises(ValidationError):
            await services[0].issue_auto(trigger_request_id="failed", **kwargs)
        async with factory() as db:
            active = (await db.scalars(select(ExportCredential)
                                       .where(ExportCredential.revoked_at.is_(None)))).all()
            assert [row.account_name for row in active] == [account]
    finally:
        await engine.dispose()
