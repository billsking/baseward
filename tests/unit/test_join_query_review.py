"""Regression tests for the join-query review fixes (identity, revalidation, deadline,
budgets, error handling, admission, audit legs, reports and tooling)."""

# ruff: noqa: F811 - the shared join_env fixture is imported from test_join_query

from __future__ import annotations

import asyncio
import copy
import json
import sys
import time
import uuid
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from mcp.server.fastmcp.exceptions import ToolError
from starlette.applications import Starlette

from app.aireport import analyzer
from app.clock import utcnow
from app.db.models import AuditJoinLeg, AuditLog, DataSource, MaskingRule, ShortCredential
from app.query.join import serialize_result
from app.query.join_plan import JoinError, index_supports_unique_key
from app.security.mcp_auth import BearerAuthMiddleware
from app.security.principal import Principal
from tests.unit.test_join_query import (  # noqa: F401 - fixtures/helpers reused
    FakeAsyncConn,
    _call,
    error_payload,
    join_env,
)


class GatedAsyncConn(FakeAsyncConn):
    """Connection acquisition blocks on an event to simulate a saturated pool."""

    def __init__(self, engine, gate: asyncio.Event) -> None:
        super().__init__(engine)
        self.gate = gate

    async def __aenter__(self):
        await self.gate.wait()
        return self

    def __await__(self):
        async def _wait():
            await self.gate.wait()
            return self

        return _wait().__await__()


async def test_route_subject_blocks_recreated_token_and_rebind_works(join_env):
    services = join_env["services"]
    old_id = join_env["token"].id
    old_subject = join_env["token"].route_subject_id
    async with services.session_factory() as session:
        row = await session.get(__import__("app.db.models", fromlist=["ApiToken"]).ApiToken, old_id)
        await session.delete(row)
        await session.commit()
    plaintext, new_token = await services.tokens.create("recreated-user")
    assert new_token.id == old_id  # SQLite reuses the maximum id
    assert new_token.route_subject_id != old_subject
    principal = await services.tokens.authenticate(plaintext)
    assert principal is not None
    assert principal.route_subject_id == new_token.route_subject_id
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env, principal=principal)
    assert error_payload(exc_info.value)["error"]["code"] == "JOIN_ROUTE_DENIED"
    assert join_env["left_engine"].left_calls == []
    assert join_env["right_engine"].right_calls == []

    route = copy.deepcopy(join_env["template"])
    route["token_bindings"] = [
        {"token_id": new_token.id, "route_subject_id": new_token.route_subject_id}
    ]
    join_env["settings"].mcp_join_routes = [route]
    result = await _call(join_env, principal=principal)
    assert result["row_count"] == 4


async def test_route_identity_change_and_short_parent_reuse_rejected(join_env):
    from app.mcp.join import _revalidate
    from app.query.join_plan import build_join_plan, parse_join_request, preflight_join

    services = join_env["services"]
    request = parse_join_request(
        {"datasource": "orders-ro", "database": "trade", "sql": "SELECT id FROM orders"},
        {
            "datasource": "members-ro",
            "database": "crm",
            "table": "members",
            "columns": ["tier", "phone"],
        },
        {"type": "left", "left_key": "user_id", "right_key": "id"},
    )
    preflight = await preflight_join(services, join_env["principal"], request)
    plan = await build_join_plan(services, join_env["principal"], preflight, request_id="r")
    # A token identity change invalidates both preflight and plan revalidation.
    new_subject = "rs_rotated_identity"
    async with services.session_factory() as session:
        token = await session.get(
            __import__("app.db.models", fromlist=["ApiToken"]).ApiToken,
            join_env["token"].id,
        )
        token.route_subject_id = new_subject
        await session.commit()
    with pytest.raises(JoinError) as exc_info:
        await _revalidate(services, join_env["principal"], "127.0.0.1", plan, "right_read")
    assert exc_info.value.code == "JOIN_ACCESS_CHANGED"
    with pytest.raises(ToolError) as tool_exc:
        await join_query_review_call(join_env, join_env["principal"])
    assert error_payload(tool_exc.value)["error"]["code"] == "JOIN_ACCESS_CHANGED"
    assert join_env["right_engine"].right_calls == []

    # Short credential inheriting the old parent subject cannot continue after parent identity reuse.
    async with services.session_factory() as session:
        parent = await session.get(
            __import__("app.db.models", fromlist=["ApiToken"]).ApiToken,
            join_env["token"].id,
        )
        parent.route_subject_id = join_env["token"].route_subject_id
        await session.commit()
        now = utcnow()
        credential = ShortCredential(
            credential_hash="c" * 64,
            credential_prefix="sc_test",
            parent_token_id=join_env["token"].id,
            actor_provider="dingtalk",
            actor_id="u1",
            actor_name="User",
            scope_json=None,
            source_ip="127.0.0.1",
            expires_at=now.replace(year=now.year + 1),
            created_at=now,
        )
        session.add(credential)
        await session.commit()
        await session.refresh(credential)
    short_principal = Principal(
        user_name="tester",
        token_id=join_env["token"].id,
        token_prefix=join_env["token"].token_prefix,
        token_kind="short",
        short_prefix="sc_test",
        short_credential_id=credential.id,
        short_credential_hash=credential.credential_hash,
        route_subject_id=join_env["token"].route_subject_id,
    )
    async with services.session_factory() as session:
        parent = await session.get(
            __import__("app.db.models", fromlist=["ApiToken"]).ApiToken,
            join_env["token"].id,
        )
        parent.route_subject_id = "rs_different_parent"
        await session.commit()
    with pytest.raises(ToolError) as tool_exc:
        await join_query_review_call(join_env, short_principal)
    assert error_payload(tool_exc.value)["error"]["code"] == "JOIN_ACCESS_CHANGED"
    assert join_env["right_engine"].right_calls == []


async def join_query_review_call(env, principal):
    return await _call(env, principal=principal)


@pytest.mark.parametrize("side", ["left", "right"])
async def test_business_connection_revalidates_after_pool_wait(join_env, side, monkeypatch):
    services = join_env["services"]
    gate = asyncio.Event()
    waiting = asyncio.Event()
    engine = join_env[f"{side}_engine"]
    original_get = services.pool.get
    checkouts = 0

    async def block_business_checkout(ds):
        nonlocal checkouts
        current = await original_get(ds)
        if current is engine:
            checkouts += 1
            if checkouts == 2:  # Metadata lookup is the first checkout.
                monkeypatch.setattr(engine, "connect", lambda: GatedAsyncConn(engine, gate))
                waiting.set()
        return current

    monkeypatch.setattr(services.pool, "get", block_business_checkout)
    task = asyncio.create_task(_call(join_env))
    await asyncio.wait_for(waiting.wait(), 5)
    async with services.session_factory() as session:
        ds = await session.get(DataSource, join_env["right_ds"].id)
        ds.enabled = 0
        await session.commit()
    gate.set()
    with pytest.raises(ToolError) as exc_info:
        await asyncio.wait_for(task, 5)
    assert error_payload(exc_info.value)["error"]["code"] == "JOIN_ACCESS_CHANGED"
    assert join_env["right_engine"].right_calls == []
    rows, total = await services.audit.query({"tool": "join_query"})
    assert total == 1 and rows[0].status == "error"
    legs = await services.audit.join_legs(rows[0].request_id)
    if side == "left":
        assert join_env["left_engine"].left_calls == []
        assert legs[0].status == "error" and legs[0].attempted_batch_count == 0
    else:
        assert legs[0].status == "success"
    assert legs[1].status == "error" and legs[1].attempted_batch_count == 0
    assert legs[1].batch_count == 0


async def test_join_intent_collision_cannot_finalize_another_request(join_env):
    from app.observability import reset_request_id, set_request_id

    audit = join_env["services"].audit
    rid = str(uuid.uuid4())
    await audit.start_join(
        rid, "mcp_tool", None, "join_query", None, "127.0.0.1", join_type="left", legs={}
    )
    context = set_request_id(rid)
    try:
        with pytest.raises(ToolError) as exc_info:
            await _call(join_env)
    finally:
        reset_request_id(context)
    error = error_payload(exc_info.value)["error"]
    assert error["code"] == "AUDIT_UNAVAILABLE" and error["request_id"] != rid
    failed = await audit.get(error["request_id"])
    assert failed.status == "error" and failed.deny_reason == "AUDIT_UNAVAILABLE"
    assert (await audit.get(rid)).status == "pending"
    assert [leg.status for leg in await audit.join_legs(rid)] == ["pending", "pending"]
    assert not join_env["left_engine"].calls and not join_env["right_engine"].calls


@pytest.mark.parametrize("failure", ["none", "exception", "timeout"])
async def test_join_intent_collision_failed_denial_never_returns_other_audit(join_env, monkeypatch, failure):
    from app.mcp import join as join_mcp
    from app.observability import reset_request_id, set_request_id

    audit = join_env["services"].audit
    rid = str(uuid.uuid4())
    await audit.start_join(
        rid, "mcp_tool", None, "join_query", None, "127.0.0.1", join_type="left", legs={}
    )

    async def failed_record(*args, **kwargs):
        if failure == "exception":
            raise RuntimeError("simulated audit failure")
        if failure == "timeout":
            await asyncio.sleep(1)
        return None

    monkeypatch.setattr(audit, "record_join_denied", failed_record)
    monkeypatch.setattr(join_mcp, "FAILURE_AUDIT_TIMEOUT_SECONDS", 0.01)
    context = set_request_id(rid)
    try:
        with pytest.raises(ToolError) as exc_info:
            await _call(join_env)
    finally:
        reset_request_id(context)
    error = error_payload(exc_info.value)["error"]
    assert error["code"] == "AUDIT_UNAVAILABLE" and error["request_id"] != rid
    assert await audit.get(error["request_id"]) is None
    assert (await audit.get(rid)).status == "pending"
    assert [leg.status for leg in await audit.join_legs(rid)] == ["pending", "pending"]
    assert not join_env["left_engine"].calls and not join_env["right_engine"].calls


async def test_join_valid_long_trace_id_fits_audit(join_env):
    from app.observability import reset_request_id, set_request_id

    context = set_request_id("a" * 128)
    try:
        result = await _call(join_env)
    finally:
        reset_request_id(context)
    rid = result["request_id"]
    assert len(rid) == 36
    assert (await join_env["services"].audit.get(rid)).status == "success"


async def test_total_deadline_covers_preflight_intent_and_metadata(join_env, monkeypatch):
    services = join_env["services"]
    join_env["settings"].mcp_join_timeout_seconds = 0.15

    import app.query.join_plan as join_plan

    async def blocked_resolve(*args, **kwargs):
        await asyncio.sleep(5)

    monkeypatch.setattr(join_plan.query_pipeline, "resolve_datasource", blocked_resolve)
    started = time.monotonic()
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env)
    elapsed = time.monotonic() - started
    error = error_payload(exc_info.value)["error"]
    assert error["code"] == "QUERY_TIMEOUT"
    assert elapsed < 1.0
    assert join_env["left_engine"].calls == [] and join_env["right_engine"].calls == []
    main = await services.audit.get(error["request_id"])
    assert main is not None and main.status == "error"
    monkeypatch.undo()

    async def blocked_intent(*args, **kwargs):
        await asyncio.sleep(5)

    monkeypatch.setattr(services.audit, "start_join", blocked_intent)
    started = time.monotonic()
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env)
    elapsed = time.monotonic() - started
    error = error_payload(exc_info.value)["error"]
    assert error["code"] == "QUERY_TIMEOUT"
    main = await services.audit.get(error["request_id"])
    assert main is not None and main.status == "error" and main.deny_reason == "QUERY_TIMEOUT"
    assert elapsed < 1.0
    assert join_env["left_engine"].calls == [] and join_env["right_engine"].calls == []
    monkeypatch.undo()

    gate = asyncio.Event()
    left_engine = join_env["left_engine"]
    left_engine.connect = lambda: GatedAsyncConn(left_engine, gate)
    started = time.monotonic()
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env)
    elapsed = time.monotonic() - started
    error = error_payload(exc_info.value)["error"]
    assert error["code"] == "QUERY_TIMEOUT"
    assert elapsed < 1.0
    assert left_engine.left_calls == [] and join_env["right_engine"].right_calls == []
    legs = await services.audit.join_legs(error["request_id"])
    assert legs and all(leg.failed_stage == "metadata" for leg in legs), [
        (leg.side, leg.status, leg.failed_stage) for leg in legs
    ]


async def test_preflight_errors_are_safe_and_audited(join_env, monkeypatch):
    services = join_env["services"]
    # SQLGlot token error for an unclosed string literal.
    with pytest.raises(ToolError) as exc_info:
        await _call(
            join_env,
            left={
                "datasource": "orders-ro",
                "database": "trade",
                "sql": "SELECT id FROM orders WHERE status = 'unclosed",
            },
        )
    text = str(exc_info.value)
    error = error_payload(exc_info.value)["error"]
    assert error["code"] in {"SQL_PARSE_ERROR", "INVALID_ARGUMENT"}
    assert "unclosed" not in error["message"] and "Unterminated" not in text
    main = await services.audit.get(error["request_id"])
    assert main is not None and main.status in {"denied", "error"}
    assert main.request_id == error["request_id"]
    assert join_env["left_engine"].left_calls == []

    # Management-store exceptions map to whitelisted codes without leaking driver text.
    async def broken_service(*args, **kwargs):
        raise RuntimeError("mgmt-secret-detail")

    monkeypatch.setattr(services.datasources, "get_by_name", broken_service)
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env)
    text = str(exc_info.value)
    error = error_payload(exc_info.value)["error"]
    assert error["code"] in {"DB_ERROR", "DB_UNAVAILABLE", "INTERNAL_ERROR"}
    assert "mgmt-secret" not in text and "mgmt-secret" not in error["message"]
    main = await services.audit.get(error["request_id"])
    assert main is not None and main.status == "error"
    monkeypatch.undo()

    # Audit write failure still returns the safe tool error.
    async def broken_audit(*args, **kwargs):
        raise RuntimeError("audit-secret")

    monkeypatch.setattr(services.audit, "record_join_denied", broken_audit)
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env, left={"datasource": "orders-ro", "sql": "SELECT id FROM orders", "unmask": True})
    error = error_payload(exc_info.value)["error"]
    assert error["code"] == "INVALID_ARGUMENT"
    assert "audit-secret" not in str(exc_info.value)


async def test_invalid_top_level_audit_timeout_releases_slots(join_env, monkeypatch):
    from app.mcp.server import build_mcp
    from app.security.principal import current_principal

    services = join_env["services"]

    async def blocked(*args, **kwargs):
        await asyncio.Event().wait()

    monkeypatch.setattr(services.audit, "record_join_denied", blocked)
    monkeypatch.setattr("app.mcp.join.FAILURE_AUDIT_TIMEOUT_SECONDS", 0.03)
    server = build_mcp(services)
    token = current_principal.set(join_env["principal"])
    try:
        with pytest.raises(ToolError) as exc:
            await asyncio.wait_for(server._tool_manager.call_tool("join_query", {"unmask": True}), 1)
        assert error_payload(exc.value)["error"]["code"] == "INVALID_ARGUMENT"
        assert services.mcp_limiter.active == services.join_limiter.active == 0
    finally:
        current_principal.reset(token)


@pytest.mark.parametrize("change", ["actor", "ip", "switch", "credentials", "tls"])
async def test_left_read_rechecks_live_policy_and_connection(join_env, monkeypatch, change):
    import app.mcp.join as adapter

    services = join_env["services"]
    original = adapter._revalidate

    async def changed(s, principal, ip, plan, stage):
        assert stage == "left_read"
        if change == "actor":
            await services.tokens.update_actor_policy(principal.token_id, "require")
        elif change == "ip":
            async def blocked(_ip):
                return False

            monkeypatch.setattr(services.mcp_allowlist, "is_allowed", blocked)
        elif change == "switch":
            services.settings.mcp_join_enabled = False
        else:
            async with services.session_factory() as session:
                ds = await session.get(DataSource, plan.right.datasource_id)
                if change == "credentials":
                    ds.username = "replacement"
                else:
                    ds.tls_mode = "require"
                await session.commit()
        await original(s, principal, ip, plan, stage)

    monkeypatch.setattr(adapter, "_revalidate", changed)
    with pytest.raises(ToolError) as exc:
        await _call(join_env)
    error = error_payload(exc.value)["error"]
    assert error["code"] == "JOIN_ACCESS_CHANGED"
    assert not join_env["left_engine"].left_calls and not join_env["right_engine"].right_calls
    assert (await services.audit.get(error["request_id"])).error_message.startswith("[left_read]")


async def test_invalid_join_arguments_after_quota_do_not_audit(join_env):
    from app.mcp.limits import JoinLimiter, McpLimiter
    from app.mcp.server import build_mcp
    from app.metrics import Metrics
    from app.security.principal import current_principal

    services = join_env["services"]
    services.mcp_limiter = McpLimiter(10, 10, 1)  # one request per minute per token
    services.join_limiter = JoinLimiter(4, 1)
    metrics = Metrics(services)
    mcp = build_mcp(services, metrics)
    invalid = {
        "left": {"datasource": "orders-ro", "sql": "SELECT id FROM orders"},
        "right": {"datasource": "members-ro", "table": "members", "columns": ["tier"]},
        "join": {"type": "left", "left_key": "user_id", "right_key": "id"},
        "unmask": True,
    }
    token = current_principal.set(join_env["principal"])
    try:
        with pytest.raises(ToolError) as first:
            await mcp._tool_manager.call_tool("join_query", invalid)
        assert error_payload(first.value)["error"]["code"] == "INVALID_ARGUMENT"
        rows, total = await services.audit.query({"tool": "join_query"})
        assert total == 1
        with pytest.raises(ToolError) as second:
            await mcp._tool_manager.call_tool("join_query", invalid)
        assert error_payload(second.value)["error"]["code"] == "RATE_LIMITED"
        rows, total = await services.audit.query({"tool": "join_query"})
        assert total == 1
        assert services.mcp_limiter.active == 0 and services.join_limiter.active == 0
    finally:
        current_principal.reset(token)
    body = metrics.render().decode()
    assert 'baseward_mcp_tool_calls_total{outcome="throttled",tool="join_query"} 1.0' in body

    # Join concurrency quota also rejects invalid arguments before denial auditing.
    services.mcp_limiter = McpLimiter(10, 10, 0)
    services.join_limiter = JoinLimiter(4, 1)
    assert services.join_limiter.try_acquire(join_env["token"].id) is None
    token = current_principal.set(join_env["principal"])
    try:
        with pytest.raises(ToolError) as exc_info:
            await mcp._tool_manager.call_tool("join_query", invalid)
        assert error_payload(exc_info.value)["error"]["code"] == "TOO_MANY_CONCURRENT"
        rows, total = await services.audit.query({"tool": "join_query"})
        assert total == 1
        assert services.mcp_limiter.active == 0
        assert services.join_limiter.active == 1
    finally:
        current_principal.reset(token)
        services.join_limiter.release(join_env["token"].id)


async def test_route_key_matching_is_case_insensitive(join_env):
    right_engine = join_env["right_engine"]
    right_engine.tables[("crm", "members")]["columns"][0]["name"] = "ID"
    result = await _call(join_env)
    assert result["row_count"] == 4
    statement, _params = right_engine.right_calls[0]
    assert "`ID`" in statement

    right_engine.tables[("crm", "members")]["columns"][0]["name"] = "id"
    route = copy.deepcopy(join_env["template"])
    route["right"]["key"] = "ID"
    join_env["settings"].mcp_join_routes = [route]
    result = await _call(
        join_env,
        join={"type": "left", "left_key": "user_id", "right_key": "id"},
    )
    assert result["row_count"] == 4

    modified = copy.deepcopy(join_env["template"])
    modified["right"]["key"] = "other"
    join_env["settings"].mcp_join_routes = [modified]
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env)
    assert error_payload(exc_info.value)["error"]["code"] == "JOIN_ROUTE_DENIED"


@pytest.mark.parametrize("missing", ["column_type", "non_unique", "seq", "visible"])
async def test_incomplete_key_metadata_blocks_business_reads(join_env, missing):
    table = join_env["right_engine"].tables[("crm", "members")]
    if missing == "column_type":
        table["columns"][0]["column_type"] = None
    else:
        index = ["PRIMARY", 0, 1, "id", None, "BTREE", "YES"]
        index[{"non_unique": 1, "seq": 2, "visible": 6}[missing]] = None
        table["indexes"] = [tuple(index)]
    with pytest.raises(ToolError) as exc:
        await _call(join_env)
    assert error_payload(exc.value)["error"]["code"] == "JOIN_KEY_UNSUPPORTED"
    assert not join_env["left_engine"].left_calls and not join_env["right_engine"].right_calls


async def test_cleanup_timeout_preserves_failure(join_env, monkeypatch):
    monkeypatch.setattr("app.query.join.CLEANUP_TIMEOUT_SECONDS", 0.01)
    engine = join_env["right_engine"]
    engine.fail_on_right_call = {1: "timeout"}
    blocked = []

    async def stall(conn):
        if conn.engine is engine and engine.right_calls:
            blocked.append(conn)
            await asyncio.Event().wait()

    monkeypatch.setattr(FakeAsyncConn, "close", stall)
    monkeypatch.setattr(FakeAsyncConn, "invalidate", stall)
    async with asyncio.timeout(2):
        with pytest.raises(ToolError) as exc:
            await _call(join_env)
    assert len(blocked) >= 2
    assert error_payload(exc.value)["error"]["code"] == "QUERY_TIMEOUT"


async def test_switch_rollback_retains_audit_and_stops_new_reads(join_env):
    from app.mcp.server import build_mcp

    services = join_env["services"]
    result = await _call(join_env)
    services.settings.mcp_join_enabled = False
    services.settings.mcp_join_routes = []
    for language in ("zh", "en"):
        services.settings.mcp_language = language
        names = {tool.name for tool in build_mcp(services)._tool_manager.list_tools()}
        assert len(names) == 5 and "join_query" not in names
    with pytest.raises(ToolError):
        await _call(join_env)
    assert len(join_env["left_engine"].left_calls) == len(join_env["right_engine"].right_calls) == 1
    legs = await services.audit.join_legs(result["request_id"])
    assert [leg.status for leg in legs] == ["success", "success"]


async def test_invisible_unique_index_is_rejected(join_env):
    assert not index_supports_unique_key(
        [("PRIMARY", 0, 1, "id", None, "BTREE", "NO")], "id"
    )
    assert index_supports_unique_key(
        [("PRIMARY", 0, 1, "id", None, "BTREE", "YES")], "id"
    )
    right_engine = join_env["right_engine"]
    right_engine.tables[("crm", "members")]["indexes"] = [
        ("PRIMARY", 0, 1, "id", None, "BTREE", "NO")
    ]
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env)
    assert error_payload(exc_info.value)["error"]["code"] == "JOIN_KEY_UNSUPPORTED"
    assert join_env["left_engine"].left_calls == []
    assert any("is_visible" in text.lower() for text, _params in right_engine.calls)


@pytest.mark.parametrize("success", [True, False])
async def test_join_terminal_write_requires_both_pending_legs(join_env, success):
    from app.errors import AuditUnavailableError

    services = join_env["services"]
    audit = services.audit
    rid = str(uuid.uuid4())
    await audit.start_join(rid, "mcp_tool", None, "join_query", None, "127.0.0.1",
                           join_type="left", legs={})
    main = await audit.get(rid)
    async with services.session_factory() as session:
        right = await session.get(AuditJoinLeg, (main.id, "right"))
        right.status = "interrupted"
        await session.commit()

    with pytest.raises(AuditUnavailableError):
        if success:
            await audit.mark_join_success(rid, 30, 1, {})
        else:
            await audit.mark_join_failure(rid, "error", "DB_ERROR", "failed", 30, best_effort=False)
    assert (await audit.get(rid)).status == "pending"
    assert [leg.status for leg in await audit.join_legs(rid)] == ["pending", "interrupted"]


async def test_failure_audit_preserves_completed_side_and_batch_counts(join_env, monkeypatch):
    services = join_env["services"]
    join_env["settings"].mcp_join_batch_size = 1
    join_env["left_engine"].left_rows = [(1, 7), (2, 9)]
    join_env["right_engine"].right_rows = [("gold", "1", 7), ("silver", "2", 9)]
    join_env["right_engine"].fail_on_right_call = {2: "error"}
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env)
    error = error_payload(exc_info.value)["error"]
    assert error["code"] in {"DB_ERROR", "DB_UNAVAILABLE"}
    legs = await services.audit.join_legs(error["request_id"])
    left_leg, right_leg = legs
    assert left_leg.status == "success"
    assert left_leg.batch_count == 1 and left_leg.attempted_batch_count == 1
    assert left_leg.row_count == 2 and left_leg.failed_stage is None
    assert right_leg.status == "error"
    assert right_leg.failed_stage == "right_read"
    assert right_leg.batch_count == 1 and right_leg.attempted_batch_count == 2
    assert right_leg.row_count == 1
    assert json.loads(right_leg.batch_key_counts) == [1]

    # Left completed, right never sent: left stays success, right records zero attempts.
    join_env["settings"].mcp_join_batch_size = 200
    join_env["right_engine"].fail_on_right_call = {}
    join_env["left_engine"].left_rows = [(501, 7), (502, 7), (503, None), (504, 9)]
    join_env["right_engine"].right_rows = [("gold", "13812341234", 7)]
    original = __import__("app.mcp.join", fromlist=["_revalidate"])._revalidate

    async def deny_first(services, principal, client_ip, plan, stage):
        if stage != "right_read":
            return await original(services, principal, client_ip, plan, stage)
        raise JoinError("JOIN_ACCESS_CHANGED", "changed", stage=stage, status="error")

    monkeypatch.setattr("app.mcp.join._revalidate", deny_first)
    join_env["right_engine"].right_calls.clear()
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env)
    assert error_payload(exc_info.value)["error"]["code"] == "JOIN_ACCESS_CHANGED"
    assert join_env["right_engine"].right_calls == []
    legs = await services.audit.join_legs(error_payload(exc_info.value)["error"]["request_id"])
    assert legs[0].status == "success" and legs[0].row_count == 4
    assert legs[1].status == "error" and legs[1].failed_stage == "right_read"
    assert legs[1].attempted_batch_count == 0 and legs[1].batch_count == 0
    assert legs[1].row_count == 0
    monkeypatch.setattr("app.mcp.join._revalidate", original)

    # Timeout on the first right batch records one attempted batch and left success.
    join_env["settings"].mcp_join_batch_size = 1
    join_env["right_engine"].fail_on_right_call = {1: "timeout"}
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env)
    error = error_payload(exc_info.value)["error"]
    assert error["code"] == "QUERY_TIMEOUT"
    legs = await services.audit.join_legs(error["request_id"])
    assert legs[0].status == "success"
    assert legs[1].status == "error" and legs[1].failed_stage == "right_read"
    assert legs[1].attempted_batch_count == 1 and legs[1].batch_count == 0
    assert legs[1].row_count == 0


async def test_right_budget_stops_without_reading_whole_batch(join_env):
    join_env["settings"].mcp_join_batch_size = 5
    join_env["settings"].mcp_join_max_work_bytes = 130_000
    join_env["left_engine"].left_rows = [(index, index) for index in range(1, 6)]
    join_env["right_engine"].right_rows = [
        ("x" * 20_000, "y" * 20_000, index) for index in range(1, 6)
    ]
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env)
    assert error_payload(exc_info.value)["error"]["code"] == "JOIN_LIMIT_EXCEEDED"
    right_engine = join_env["right_engine"]
    assert right_engine.rows_fetched <= 2
    assert right_engine.fetch_sizes and all(size == 1 for size in right_engine.fetch_sizes)


async def test_known_batch_cost_is_reserved_before_key_transfer(join_env):
    # One left row (112 bytes) and one distinct key (48) fit. The batch (64) does not.
    join_env["left_engine"].left_rows = [(501, 7)]
    join_env["settings"].mcp_join_max_work_bytes = 200
    with pytest.raises(ToolError) as exc:
        await _call(join_env)
    error = error_payload(exc.value)["error"]
    assert error["code"] == "JOIN_LIMIT_EXCEEDED"
    assert not join_env["right_engine"].right_calls
    left, right = await join_env["services"].audit.join_legs(error["request_id"])
    assert left.status == "success"
    assert right.attempted_batch_count == 0 and right.failed_stage == "right_read"


@pytest.mark.parametrize("clause", ["WHERE status = 'failed'", "ORDER BY status"])
async def test_masked_predicate_stops_before_reads(join_env, clause):
    async with join_env["services"].session_factory() as session:
        session.add(MaskingRule(
            datasource_id=join_env["left_ds"].id, database_name="trade", table_name="orders",
            column_name="status", strategy="hash", created_at=utcnow(), updated_at=utcnow(),
        ))
        await session.commit()
    with pytest.raises(ToolError) as exc:
        await _call(join_env, left={"datasource": "orders-ro", "sql": f"SELECT id FROM orders {clause}"})
    code = error_payload(exc.value)["error"]["code"]
    assert code == analyzer._report_reason(code) == "JOIN_MASKED_PREDICATE"
    assert not join_env["left_engine"].left_calls and not join_env["right_engine"].right_calls


@pytest.mark.parametrize("pattern,value", [("phone", "1234567"), ("id_card", "1234567890"), ("bank_card", "1234")])
def test_short_sensitive_values_are_masked(pattern, value):
    from app.masking.rules import Rule, mask_value

    masked = mask_value(value, Rule("mask", pattern), b"")
    assert masked != value and "*" in masked


async def test_sensitive_key_rejected_despite_off_override(join_env):
    meta = join_env["right_engine"].tables[("crm", "members")]
    meta["columns"].append({"name": "mobile", "data_type": "int", "column_type": "int"})
    meta["indexes"] = [("uk", 0, 1, "mobile", None, "BTREE", "YES")]
    join_env["template"]["right"]["key"] = "mobile"
    async with join_env["services"].session_factory() as session:
        session.add(MaskingRule(
            datasource_id=join_env["right_ds"].id, database_name="crm", table_name="members",
            column_name="mobile", strategy="off", created_at=utcnow(), updated_at=utcnow(),
        ))
        await session.commit()
    with pytest.raises(ToolError) as exc:
        await _call(join_env, join={"type": "inner", "left_key": "user_id", "right_key": "mobile"})
    assert error_payload(exc.value)["error"]["code"] == "JOIN_KEY_UNSUPPORTED"
    assert not join_env["left_engine"].left_calls


async def test_route_source_binding_and_right_exposure_error(join_env):
    join_env["template"]["left"].update(host="replaced.internal", port=3306)
    with pytest.raises(ToolError) as exc:
        await _call(join_env)
    assert error_payload(exc.value)["error"]["code"] == "JOIN_ROUTE_DENIED"
    with pytest.raises(ToolError) as exc:
        await _call(join_env, right={
            "datasource": "members-ro", "database": "unlisted", "table": "members", "columns": ["tier"],
        })
    error = error_payload(exc.value)["error"]
    assert error["code"] == "DATABASE_NOT_EXPOSED"
    assert "unlisted" in error["message"] and "orders-ro" not in error["message"]
    assert not join_env["left_engine"].calls and not join_env["right_engine"].calls


async def _mcp_call(session, payload):
    result = await session.call_tool("join_query", payload)
    text = result.content[0].text if result.content else ""
    start, end = text.find("{"), text.rfind("}")
    parsed = json.loads(text[start : end + 1]) if start != -1 and end > start else {}
    return bool(getattr(result, "isError", False)), text, parsed


async def test_real_mcp_client_result_byte_boundary(join_env, monkeypatch):
    services = join_env["services"]
    plaintext, token = await services.tokens.create("mcp-boundary-user")
    principal = await services.tokens.authenticate(plaintext)
    assert principal is not None
    route = copy.deepcopy(join_env["template"])
    route["token_bindings"].append(
        {"token_id": token.id, "route_subject_id": token.route_subject_id}
    )
    join_env["settings"].mcp_join_routes = [route]

    import app.mcp.join as mcp_join_module

    monkeypatch.setattr(mcp_join_module, "elapsed_ms", lambda started: 0)
    from app.mcp.server import build_mcp

    mcp = build_mcp(services)
    standalone = Starlette()
    standalone.mount("/mcp", BearerAuthMiddleware(mcp.streamable_http_app(), services))
    payload = {
        "left": {
            "datasource": "orders-ro",
            "database": "trade",
            "sql": "SELECT id FROM orders WHERE status = 'failed' ORDER BY id",
        },
        "right": {
            "datasource": "members-ro",
            "database": "crm",
            "table": "members",
            "columns": ["tier", "phone"],
        },
        "join": {"type": "left", "left_key": "user_id", "right_key": "id"},
    }
    transport = httpx.ASGITransport(app=standalone)

    def factory(headers=None, timeout=None, auth=None) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=transport,
            base_url="http://test",
            headers=headers,
            timeout=timeout,
            auth=auth,
        )

    async with mcp.session_manager.run():
        async with streamablehttp_client(
            "http://test/mcp/",
            headers={"Authorization": f"Bearer {plaintext}"},
            httpx_client_factory=factory,
            timeout=30,
            sse_read_timeout=30,
        ) as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                is_error, first_text, first_payload = await _mcp_call(session, payload)
                assert is_error is False and first_payload["row_count"] == 4
                size = len(first_text.encode("utf-8"))
                assert size == len(serialize_result(first_payload).encode("utf-8"))

                join_env["settings"].mcp_join_max_result_bytes = size + 1
                is_error, text, parsed = await _mcp_call(session, payload)
                assert is_error is False and len(text.encode("utf-8")) == size

                join_env["settings"].mcp_join_max_result_bytes = size
                is_error, text, parsed = await _mcp_call(session, payload)
                assert is_error is False and len(text.encode("utf-8")) == size

                join_env["settings"].mcp_join_max_result_bytes = size - 1
                is_error, _text, parsed = await _mcp_call(session, payload)
                assert is_error is True
                assert parsed["error"]["code"] == "JOIN_LIMIT_EXCEEDED"


async def test_report_scanner_loads_join_legs_per_batch_and_dedupes(join_env, monkeypatch):
    services = join_env["services"]
    now = utcnow()
    rule = MaskingRule(
        datasource_id=join_env["right_ds"].id,
        database_name="crm",
        table_name="members",
        column_name="phone",
        strategy="mask",
        mask_pattern=None,
        created_at=now,
        updated_at=now,
    )
    async with services.session_factory() as session:
        session.add(rule)
        await session.flush()
        for index in range(260):
            row = AuditLog(
                request_id=str(uuid.uuid4()),
                event_type="mcp_tool",
                tool="join_query",
                user_name="tester",
                status="success",
                sql_text="SELECT id FROM orders",
                created_at=now,
                finished_at=now,
            )
            session.add(row)
            await session.flush()
            for side in ("left", "right"):
                session.add(
                    AuditJoinLeg(
                        audit_id=row.id,
                        side=side,
                        join_type="left",
                        datasource_id=join_env["right_ds"].id,
                        datasource_name=join_env["right_ds"].name,
                        database_name="crm",
                        table_name="members",
                        key_column="id",
                        status="success",
                        row_count=1,
                    )
                )
        await session.commit()

    calls: list[int] = []
    original = analyzer._join_legs_for_batch

    async def tracked(session, audit_ids):
        calls.append(len(audit_ids))
        return await original(session, audit_ids)

    monkeypatch.setattr(analyzer, "_join_legs_for_batch", tracked)
    from datetime import timedelta

    payload = await analyzer.collect_report_data(
        services.session_factory, now - timedelta(minutes=5), now + timedelta(minutes=5)
    )
    assert len(calls) >= 2 and max(calls) <= analyzer.SCAN_BATCH_SIZE
    sensitive = payload["risk"]["sensitive_tables"]
    assert sensitive["hit_events"] == 260
    top_tables = {item["table"]: item["hits"] for item in sensitive["top_tables"]}
    assert top_tables["members-ro: crm.members"] == 260
    top_ds = {item["datasource"]: item["count"] for item in payload["top_datasources"]}
    assert top_ds["members-ro"] == 260


async def test_bench_join_worker_claims_each_task_once_and_requires_distinct_tokens(monkeypatch):
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "perf" / "bench_join.py"
    spec = importlib.util.spec_from_file_location("bench_join_review", path)
    bench = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = bench
    spec.loader.exec_module(bench)

    seen_tokens: list[str] = []

    async def fake_call(args, samples, token=None):
        seen_tokens.append(token)
        samples.latencies.append(1.0)

    monkeypatch.setattr(bench, "_one_call", fake_call)
    base = dict(
        requests=5,
        concurrency=2,
        tokens=["tok-a", "tok-b"],
        allow_shared_token=False,
        left="l",
        right="r",
        database="d",
        right_database="r",
        left_table="t1",
        right_table="t2",
        left_key="k1",
        right_key="k2",
        columns="c1",
        join_type="left",
        left_sql="SELECT id FROM t1",
        base_url="http://127.0.0.1:8080",
    )
    summary = await bench._run(SimpleNamespace(**base))
    assert summary["requests"] == summary["issued"] == 5
    assert summary["success"] == 5
    assert len(seen_tokens) == 5 and set(seen_tokens) <= {"tok-a", "tok-b"}
    assert summary["token_mode"] == "distinct" and summary["token_count"] == 2

    seen_tokens.clear()
    with pytest.raises(ValueError):
        await bench._run(SimpleNamespace(**{**base, "tokens": ["tok-a"]}))
    with pytest.raises(ValueError):
        await bench._run(SimpleNamespace(**{**base, "tokens": ["tok-a, tok-a"]}))
    assert not seen_tokens
    shared = await bench._run(
        SimpleNamespace(**{**base, "tokens": ["tok-a"], "allow_shared_token": True})
    )
    assert shared["issued"] == 5 and shared["token_mode"] == "shared"
    assert seen_tokens == ["tok-a"] * 5

    async def fake_probe(args, headers, samples, tool, payload, token=None):
        assert tool == "execute_sql" and payload["sql"] == "SELECT 1"
        samples.latencies.append(3.0)

    monkeypatch.setattr(bench, "_measure", fake_probe)
    summary = await bench._run(SimpleNamespace(**base, probe_token="probe", warmup=1))
    assert summary["baseline"]["success"] == 5 and summary["mixed"]["success"] > 0
    assert summary["probe_p95_delta_ms"] == 0 and summary["issued"] == 5


def test_render_audit_join_status_filter_and_source_pair():
    from app.admin.rendering import render

    class _Req:
        method = "GET"
        url = SimpleNamespace(query="")
        query_params: dict = {}
        headers: dict = {}
        state = SimpleNamespace()

    from starlette.requests import Request

    request = Request(
        {"type": "http", "method": "GET", "path": "/admin/audit", "headers": [], "query_string": b""}
    )
    now = utcnow()
    main = SimpleNamespace(
        id=1,
        request_id="req-1",
        event_type="mcp_tool",
        user_name="tester",
        actor_name=None,
        actor_id=None,
        credential_account=None,
        client_ip="127.0.0.1",
        datasource_id=None,
        datasource_name=None,
        database_name=None,
        tool="join_query",
        status="error",
        deny_reason="DB_ERROR",
        duration_ms=10,
        row_count=None,
        created_at=now,
        finished_at=now,
        sql_text="SELECT id FROM orders",
    )
    session = SimpleNamespace(username="admin", csrf="c" * 64)
    raw = {
        "from": "",
        "to": "",
        "user_name": "",
        "datasource_name": "",
        "status": "",
        "q": "",
        "actor": "",
    }
    response = render(
        request,
        "audit.html",
        {
            "session": session,
            "rows": [main],
            "join_sources": {1: "orders-ro → members-ro"},
            "total": 1,
            "page": 1,
            "pages": 1,
            "raw": raw,
            "prev_url": None,
            "next_url": None,
        },
    )
    body = response.body.decode()
    assert "orders-ro → members-ro" in body
    assert 'value="skipped"' not in body

    legs = [
        SimpleNamespace(
            side="left",
            join_type="left",
            datasource_name="orders-ro",
            datasource_id=1,
            database_name="trade",
            table_name="orders",
            key_column="user_id",
            row_count=4,
            batch_count=1,
            attempted_batch_count=1,
            batch_key_counts=None,
            duration_ms=3,
            status="success",
            failed_stage=None,
            sql_template="SELECT id FROM orders",
        ),
        SimpleNamespace(
            side="right",
            join_type="left",
            datasource_name="members-ro",
            datasource_id=2,
            database_name="crm",
            table_name="members",
            key_column="id",
            row_count=0,
            batch_count=0,
            attempted_batch_count=0,
            batch_key_counts=None,
            duration_ms=0,
            status="skipped",
            failed_stage=None,
            sql_template="SELECT ... WHERE `id` IN (%s)",
        ),
    ]
    detail = render(
        Request(
            {
                "type": "http",
                "method": "GET",
                "path": "/admin/audit/req-1",
                "headers": [],
                "query_string": b"",
            }
        ),
        "audit_detail.html",
        {"session": session, "row": main, "join_legs": legs},
    ).body.decode()
    assert "已跳过" in detail
    assert "尝试批次" in detail
    assert ">0<" in detail


async def test_personal_principal_cannot_use_configured_join_route(join_env):
    """Even an otherwise valid administrator route must not expand a portal grant."""
    principal = replace(join_env["principal"], user_bound=True)
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env, principal=principal)
    assert error_payload(exc_info.value)["error"]["code"] == "JOIN_ROUTE_DENIED"
    assert not join_env["left_engine"].left_calls
    assert not join_env["right_engine"].right_calls
    async with join_env["services"].session_factory() as session:
        from sqlalchemy import select
        audit = (await session.scalars(select(AuditLog))).all()
        assert any(row.request_id == error_payload(exc_info.value)["request_id"] for row in audit)
