"""Opt-in, destructive only within the disposable integration fixture databases.

Run once per direction with CI=1 and .env.test in an isolated network:
python -m pytest -qs -o strict_database_cleanup=true tests/integration/mixed_join_http.py

Both endpoints need DDL on test databases. The non-TiDB endpoint used to stall
the SELECT also needs LOCK TABLES and permission to interrupt its own query.
"""

import asyncio
import socket
import time
from contextlib import asynccontextmanager

import pytest
import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from sqlalchemy import select

from app.access.service import AccessService
from app.config import Settings
from app.db.models import AdminUser, AuditLog
from app.main import create_app
from app.tokens.scope import TokenScope
from tests.integration.conftest import call_tool
from tests.integration.test_join_query import _join_setup
from tests.perf.bench_join import _client_factory

pytestmark = pytest.mark.integration
DEADLINE = 2


@asynccontextmanager
async def _gateway(env, **overrides):
    # Restart with the real, validated startup configuration after seeding routes.
    config = env.settings.model_dump()
    config.update(
        mcp_join_timeout_seconds=DEADLINE, mcp_join_batch_size=1,
        mcp_join_max_left_rows=2, mysql_export_enabled=False,
        datasource_health_interval_seconds=0,
    )
    config.update(overrides)
    app = create_app(Settings(_env_file=None, **config))
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(30):
                while not server.started:
                    if task.done():
                        await task
                        pytest.fail("Gateway did not start")
                    await asyncio.sleep(0.05)
            yield f"http://127.0.0.1:{sock.getsockname()[1]}/mcp/", app.state.services
        finally:
            server.should_exit = True
            await task


@asynccontextmanager
async def _client(url, token, language):
    async with streamablehttp_client(
        url, headers={"Authorization": f"Bearer {token}"},
        httpx_client_factory=_client_factory(False), timeout=10, sse_read_timeout=10,
    ) as (read, write, _), ClientSession(read, write) as session:
        assert "join_query" in (await session.initialize()).instructions
        tools = (await session.list_tools()).tools
        assert len(tools) == 6
        tool = next(item for item in tools if item.name == "join_query")
        assert tool.inputSchema["required"] == ["left", "right", "join"]
        terms = ("personal", "visible") if language == "en" else ("个人", "可见")
        assert all(term in tool.description.lower() for term in terms)
        yield session


def _scope(*sources):
    tables = [[source.id, source.default_database, "join_members"] for source in sources]
    return TokenScope.from_dict({
        "datasources": [source.id for source in sources],
        "tables": tables,
        "columns": [
            [*table, name] for table in tables for name in ("id", "user_id", "tier", "phone")
        ],
        "unrestricted_tables": [], "unrestricted_databases": [],
    })


async def _personal_token(env, source):
    factory = env.services.session_factory
    async with factory() as db:
        admin = (await db.scalars(select(AdminUser.id))).one()
    access = AccessService(factory)
    user = await access.create_user("synthetic-user", "temporary-pass-123", admin)
    await access.change_password(user.id, "temporary-pass-123", "changed-pass-123")
    await access.configure_catalog(source.id, "Members", "Synthetic", _scope(source), True, admin)
    request = await access.request_access(user.id, source.id, "Synthetic QA", 1)
    await access.decide_request(request.id, admin, True, "Approved")
    grant, = await access.list_grants(user.id)
    plain, token = await access.issue_token(user.id, grant.id)
    # Deliberately bind this exact identity. The single-source grant must still win.
    env.settings.mcp_join_routes[0]["token_bindings"].append({
        "token_id": token.id, "route_subject_id": token.route_subject_id,
    })
    return plain, token.id


async def _check(services, session, args, token_id, code=None, stage=None):
    started = time.monotonic()
    failed, result = await call_tool(session, "join_query", args)
    elapsed = time.monotonic() - started
    assert failed == (code is not None), result
    if failed:
        assert set(result) == {"error"}
        assert set(result["error"]) == {"code", "message", "request_id"}
        assert result["error"]["code"] == code
        request_id = result["error"]["request_id"]
    else:
        assert result["rows"] == [[1, "right-gold", "138****1234"], [2, "right-silver", "139****1111"]]
        assert result["masked_columns"] == ["right.phone"]
        request_id = result["request_id"]

    # Use separate management transactions immediately on response, without retries.
    main = await services.audit.get(request_id)
    legs = await services.audit.join_legs(request_id)
    assert main.tool == "join_query" and main.token_id == token_id
    assert main.finished_at and main.deny_reason == code
    if not failed:
        assert main.status == "success"
        assert [leg.status for leg in legs] == ["success", "success"]
        assert legs[1].batch_count == legs[1].attempted_batch_count == 2
    elif not stage:
        assert main.status == "denied" and legs == []
    else:
        assert main.status == ("denied" if code == "JOIN_KEY_UNSUPPORTED" else "error")
        left, right = legs
        assert right.status == main.status and right.failed_stage == stage
        assert left.status == ("success" if stage == "right_read" else main.status)
        assert left.attempted_batch_count == int(stage != "metadata")
        assert right.attempted_batch_count == int(stage == "right_read")
        assert right.batch_count == 0
    assert all(checked == 0 for _, checked, _, _ in services.pool.snapshot())
    print("HTTP", request_id, code or "OK", stage or "-", round(elapsed * 1000, 2), "ms")
    return request_id


async def _blocked_read(services, session, args, token_id, engine, side, interrupt):
    # Limit observation and interruption to the exact disposable database and table.
    database = engine.url.database
    async with engine.connect() as locker, engine.connect() as control:
        await locker.exec_driver_sql("LOCK TABLES join_members WRITE")
        code = "DB_UNAVAILABLE" if interrupt else "QUERY_TIMEOUT"
        task = asyncio.create_task(_check(services, session, args, token_id, code, side + "_read"))
        try:
            async with asyncio.timeout(DEADLINE):
                while True:
                    query_id = (await control.exec_driver_sql(
                        "SELECT ID FROM information_schema.processlist "
                        "WHERE DB = %s AND ID <> CONNECTION_ID() AND COMMAND = 'Query' "
                        "AND LEFT(INFO, 6) = 'SELECT' AND INSTR(INFO, %s) > 0",
                        (database, f"`{database}`.`join_members`"),
                    )).scalar_one_or_none()
                    if query_id is not None:
                        break
                    if task.done():
                        await task
                        pytest.fail("No blocked SELECT observed")
                    await asyncio.sleep(0.02)
            async with services.session_factory() as db:
                pending = (await db.scalars(select(AuditLog.request_id).where(
                    AuditLog.tool == "join_query", AuditLog.status == "pending",
                ))).one()
            legs = await services.audit.join_legs(pending)
            assert [leg.status for leg in legs] == ["pending", "pending"]
            if interrupt:
                await control.exec_driver_sql(f"KILL QUERY {int(query_id)}")
            assert await asyncio.wait_for(task, DEADLINE + 3) == pending
            # Releasing the lock must not be what lets the upstream SELECT finish.
            # KILL QUERY may leave the session itself alive but idle.
            async with asyncio.timeout(1):
                while (await control.exec_driver_sql(
                    "SELECT COUNT(*) FROM information_schema.processlist "
                    "WHERE DB = %s AND ID = %s AND COMMAND <> 'Sleep'",
                    (database, query_id),
                )).scalar_one():
                    await asyncio.sleep(0.02)
        finally:
            await locker.exec_driver_sql("UNLOCK TABLES")
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def test_mixed_join_http(env, test_config, strict_database_cleanup):
    assert strict_database_cleanup, "Pass -o strict_database_cleanup=true"
    assert test_config.get("join"), "Second endpoint TEST_JOIN_DB_* is required"
    async with _join_setup(env, test_config["join"]) as setup:
        left, right = setup["left"], setup["right"]
        env.settings.mcp_join_routes[0]["left"].update(host=left.host, port=left.port)
        token_id = setup["principal"].token_id
        await env.services.tokens.update_scope(token_id, _scope(left, right))
        personal, personal_id = await _personal_token(env, left)
        args = {
            "left": {"datasource": left.name, "sql": "SELECT id FROM join_members ORDER BY id"},
            "right": {"datasource": right.name, "table": "join_members", "columns": ["tier", "phone"]},
            "join": {"type": "left", "left_key": "user_id", "right_key": "id"},
        }
        async with _gateway(env) as (url, services):
            language = services.settings.mcp_language
            async with _client(url, personal, language) as user:
                failed, result = await call_tool(user, "execute_sql", args["left"])
                assert not failed and result["rows"] == [[1], [2]]
                await _check(services, user, args, personal_id, "JOIN_ROUTE_DENIED")
            async with _client(url, env.token, language) as session:
                await _check(services, session, args, token_id)
                reverse = {
                    **args, "left": {**args["left"], "datasource": right.name},
                    "right": {**args["right"], "datasource": left.name},
                }
                await _check(services, session, reverse, token_id, "JOIN_ROUTE_DENIED")
                denied = {**args, "right": {**args["right"], "columns": ["marker"]}}
                await _check(services, session, denied, token_id, "FIELD_DENIED")
                write = {**args, "left": {**args["left"], "sql": "DELETE FROM join_members WHERE id=2"}}
                await _check(services, session, write, token_id, "WRITE_ON_READONLY")

                # TiDB may ignore LOCK TABLES. Stall the other endpoint instead.
                side = "left" if setup["right_family"] == "tidb" else "right"
                engine = setup["primary" if side == "left" else "right_engine"]
                for interrupt in (True, False):
                    await _blocked_read(services, session, args, token_id, engine, side, interrupt)
                    await _check(services, session, args, token_id)

                async with setup["primary"].begin() as conn:
                    await conn.exec_driver_sql(
                        "INSERT INTO join_members (id, user_id, marker) VALUES (3, 2, 'left')"
                    )
                await _check(services, session, args, token_id, "JOIN_LIMIT_EXCEEDED", "left_read")
                async with setup["primary"].begin() as conn:
                    await conn.exec_driver_sql("ALTER TABLE join_members MODIFY user_id BIGINT NULL")
                await _check(services, session, args, token_id, "JOIN_KEY_UNSUPPORTED", "metadata")
