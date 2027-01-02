"""End-to-end join query over real MySQL management/business tables (marked integration).

Both ends use independent temporary databases on two MySQL-family instances configured by
``TEST_DB_*`` and ``TEST_JOIN_DB_*``; missing second-instance configuration skips locally
but fails in CI. Same-named tables on both ends carry distinct sentinel values and
one real MCP ClientSession call proves the result and right audit leg come from instance two.
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import secrets
from contextlib import asynccontextmanager, contextmanager

import pytest
from mcp.server.fastmcp.exceptions import ToolError
from sqlalchemy import event
from sqlalchemy.ext.asyncio import create_async_engine
from starlette.applications import Starlette

from app.mcp.join import join_query
from app.mcp.server import build_mcp
from app.security.mcp_auth import BearerAuthMiddleware
from tests.integration.conftest import (
    _create_database,
    _drop_databases,
    _url,
    business_engine,
    call_tool,
    mcp_session_for_app,
)

pytestmark = pytest.mark.integration

JOIN_MEMBERS_DDL = """
CREATE TABLE join_members (
  id INT NOT NULL,
  user_id INT NULL,
  tier VARCHAR(32) NULL,
  phone VARCHAR(32) NULL,
  marker VARCHAR(32) NOT NULL,
  PRIMARY KEY (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
"""


@pytest.fixture(scope="session")
def join_config(test_config):
    config = test_config.get("join")
    if not config:
        message = (
            "缺少第二端 MySQL 协议族配置：需要在 .env.test 中设置 TEST_JOIN_DB_HOST、"
            "TEST_JOIN_DB_USER、TEST_JOIN_DB_PASSWORD（及可选端口/前缀）"
        )
        if os.getenv("CI", "").lower() not in {"", "0", "false"}:
            pytest.fail(message)
        pytest.skip(message)
    return config


async def _instance_identity(conn) -> tuple[str, str]:
    """Identify disposable servers, never accept TiDB's all-zero compatibility UUID."""
    version = (await conn.exec_driver_sql("SELECT VERSION()")).scalar_one().lower()
    if "tidb" in version:
        # Only a standalone TiDB node is in scope. Multiple rows fail this assertion.
        family = "tidb"
        query = "SELECT instance FROM information_schema.cluster_info WHERE type = 'tidb'"
    elif "mariadb" in version:
        family, query = "mariadb", "SELECT @@server_uid"
    else:
        family, query = "mysql", "SELECT @@server_uuid"
    identity = (await conn.exec_driver_sql(query)).scalar_one()
    assert identity and identity.strip() and identity != "00000000-0000-0000-0000-000000000000"
    return family, identity


@asynccontextmanager
async def _join_setup(env, join_config, *, left_ddl=JOIN_MEMBERS_DDL, right_ddl=JOIN_MEMBERS_DDL):
    right_db = f"{join_config['prefix'][:36]}_{secrets.token_hex(4)}"
    right_admin = create_async_engine(
        _url(join_config), pool_pre_ping=True, connect_args={"connect_timeout": 5}
    )
    primary = business_engine(env)
    right_engine = None
    created = []
    try:
        async with primary.connect() as left_conn, right_admin.connect() as right_conn:
            left_id = await _instance_identity(left_conn)
            right_id = await _instance_identity(right_conn)
            assert left_id != right_id, "TEST_JOIN_DB_* must identify an independent instance"
            # Also reject aliases/proxies that can see the same disposable schema.
            overlap = await right_conn.exec_driver_sql(
                "SELECT schema_name FROM information_schema.schemata WHERE schema_name = %s",
                (env.biz_db,),
            )
            assert not overlap.all(), "The right server can see the left test database"

        await _create_database(right_admin, right_db, created)
        right_engine = create_async_engine(
            _url(join_config, right_db), connect_args={"connect_timeout": 5}
        )
        async with right_engine.begin() as conn:
            await conn.exec_driver_sql(right_ddl)
            await conn.exec_driver_sql(
                "INSERT INTO join_members (id, user_id, tier, phone, marker) "
                "VALUES (%s, %s, %s, %s, %s), (%s, %s, %s, %s, %s)",
                (
                    1,
                    1,
                    "right-gold",
                    "13812341234",
                    "right",
                    2,
                    2,
                    "right-silver",
                    "13900001111",
                    "right",
                ),
            )

        # Same table name on the primary instance with different sentinel payloads.
        async with primary.begin() as conn:
            await conn.exec_driver_sql("DROP TABLE IF EXISTS join_members")
            await conn.exec_driver_sql(left_ddl)
            await conn.exec_driver_sql(
                "INSERT INTO join_members (id, user_id, tier, phone, marker) "
                "VALUES (%s, %s, %s, %s, %s), (%s, %s, %s, %s, %s)",
                (
                    1,
                    1,
                    "left-wrong",
                    "13000000000",
                    "left",
                    2,
                    2,
                    "left-wrong",
                    "13000000001",
                    "left",
                ),
            )

        right = await env.services.datasources.create(
            name="join-members-right",
            host=join_config["host"],
            port=join_config["port"],
            username=join_config["user"],
            password=join_config["password"],
            default_database=right_db,
            databases=[right_db],
            remark="联表第二实例会员源",
        )
        left = await env.services.datasources.get_by_name(env.ds_name)
        assert left is not None
        principal = await env.services.tokens.authenticate(env.token)
        assert principal is not None
        assert principal.route_subject_id
        env.services.settings.mcp_join_enabled = True
        env.services.settings.mcp_join_routes = [
            {
                "token_bindings": [
                    {
                        "token_id": principal.token_id,
                        "route_subject_id": principal.route_subject_id,
                    }
                ],
                "left": {
                    "datasource_id": left.id,
                    "database": env.biz_db,
                    "table": "join_members",
                    "key": "user_id",
                },
                "right": {
                    "datasource_id": right.id,
                    "database": right_db,
                    "table": "join_members",
                    "key": "id",
                    "host": join_config["host"],
                    "port": join_config["port"],
                },
            }
        ]
        yield {
            "left_family": left_id[0],
            "right_family": right_id[0],
            "principal": principal,
            "left": left,
            "primary": primary,
            "right": right,
            "right_db": right_db,
            "right_engine": right_engine,
        }
    finally:
        try:
            if right_engine is not None:
                await right_engine.dispose()
            if created:
                await _drop_databases(right_admin, created, strict=True)
            try:
                async with primary.begin() as conn:
                    await conn.exec_driver_sql("DROP TABLE IF EXISTS join_members")
            except Exception:  # noqa: BLE001 - cleanup failure must not mask the test result
                pass
        finally:
            await primary.dispose()
            await right_admin.dispose()


async def test_join_query_real_mcp_client_reads_second_instance(env, join_config):
    async with _join_setup(env, join_config) as setup:
        right = setup["right"]
        # Build the tool surface with join enabled after runtime settings changed.
        mcp = build_mcp(env.services)
        standalone = Starlette()
        standalone.mount("/mcp", BearerAuthMiddleware(mcp.streamable_http_app(), env.services))
        arguments = {
            "left": {
                "datasource": env.ds_name,
                "database": env.biz_db,
                "sql": "SELECT id FROM join_members WHERE marker = 'left' ORDER BY id",
            },
            "right": {
                "datasource": right.name,
                "database": setup["right_db"],
                "table": "join_members",
                "columns": ["tier", "phone"],
            },
            "join": {"type": "left", "left_key": "user_id", "right_key": "id"},
        }
        async with mcp.session_manager.run():
            async with mcp_session_for_app(standalone, env.token) as session:
                tools = (await session.list_tools()).tools
                schema = next(tool.inputSchema for tool in tools if tool.name == "join_query")
                assert schema["properties"]["right"]["required"] == ["datasource", "table", "columns"]
                is_error, result = await call_tool(session, "join_query", arguments)
        assert is_error is False, result
        assert result["rows"] == [
            [1, "right-gold", "138****1234"],
            [2, "right-silver", "139****1111"],
        ]
        assert result["masked_columns"] == ["right.phone"]
        legs = await env.services.audit.join_legs(result["request_id"])
        assert [leg.side for leg in legs] == ["left", "right"]
        assert legs[1].datasource_id == right.id
        assert legs[1].datasource_name == right.name
        assert legs[1].status == "success"
        assert legs[1].batch_count == 1 and legs[1].attempted_batch_count == 1
        assert json.loads(legs[1].batch_key_counts) == [2]
        by_right, total = await env.services.audit.query(
            {"datasource_name": right.name}
        )
        assert total == 1 and by_right[0].request_id == result["request_id"]


async def test_join_query_inner_and_empty_left_skips_right(env, join_config):
    async with _join_setup(env, join_config) as setup:
        principal = setup["principal"]
        right = setup["right"]
        result = await join_query(
            env.services,
            principal,
            "127.0.0.1",
            {
                "datasource": env.ds_name,
                "database": env.biz_db,
                "sql": "SELECT id FROM join_members WHERE marker = 'left' ORDER BY id",
            },
            {
                "datasource": right.name,
                "database": setup["right_db"],
                "table": "join_members",
                "columns": ["tier", "phone"],
            },
            {"type": "inner", "left_key": "user_id", "right_key": "id"},
        )
        assert result["rows"] == [
            [1, "right-gold", "138****1234"],
            [2, "right-silver", "139****1111"],
        ]

        # Empty left result -> no keys -> right business query skipped, right leg marked skipped.
        result = await join_query(
            env.services,
            principal,
            "127.0.0.1",
            {
                "datasource": env.ds_name,
                "database": env.biz_db,
                "sql": "SELECT id FROM join_members WHERE id < 0 ORDER BY id",
            },
            {
                "datasource": right.name,
                "database": setup["right_db"],
                "table": "join_members",
                "columns": ["tier", "phone"],
            },
            {"type": "left", "left_key": "user_id", "right_key": "id"},
        )
        assert result["rows"] == [] and result["row_count"] == 0
        assert result["columns"] == ["left.id", "right.tier", "right.phone"]
        assert result["masked_columns"] == ["right.phone"]
        legs = await env.services.audit.join_legs(result["request_id"])
        assert legs[0].status == "success"
        assert legs[1].status == "skipped" and legs[1].batch_count == 0
        assert legs[1].attempted_batch_count == 0


async def _join(
    env, setup, *, kind="left", sql="SELECT id FROM join_members ORDER BY id",
    left_key="user_id", right_key="id",
):
    return await join_query(
        env.services,
        setup["principal"],
        "127.0.0.1",
        {"datasource": env.ds_name, "database": env.biz_db, "sql": sql},
        {
            "datasource": setup["right"].name,
            "database": setup["right_db"],
            "table": "join_members",
            "columns": ["tier"],
        },
        {"type": kind, "left_key": left_key, "right_key": right_key},
    )


async def test_left_literal_binding_and_generated_column_guard(env, join_config):
    # TiDB supports stored generated columns at creation, not via ALTER.
    ddl = JOIN_MEMBERS_DDL.replace(
        "PRIMARY KEY", "derived_id INT GENERATED ALWAYS AS (user_id) STORED, PRIMARY KEY"
    )
    async with _join_setup(env, join_config, left_ddl=ddl) as setup:
        value = "O'Brien 50%"
        async with setup["primary"].begin() as conn:
            await conn.exec_driver_sql("UPDATE join_members SET marker = %s WHERE id = 2", (value,))
        result = await _join(env, setup, sql="SELECT id FROM join_members WHERE marker IN ('O''Brien 50%', 'no')")
        assert result["rows"] == [[2, "right-silver"]]
        with pytest.raises(ToolError) as denied:
            await _join(env, setup, sql="SELECT derived_id FROM join_members")
        error = json.loads(str(denied.value))["error"]
        assert error["code"] == "FIELD_SCOPE_CHECK_FAILED"
        legs = await env.services.audit.join_legs(error["request_id"])
        assert len(legs) == 2 and not any(leg.attempted_batch_count for leg in legs)


async def test_join_matches_native_mysql_for_100_seeds(env, join_config):
    async with _join_setup(env, join_config) as setup:
        async with setup["right_engine"].begin() as conn:
            await conn.exec_driver_sql(
                "INSERT INTO join_members (id, tier, marker) VALUES (%s, %s, 'right')",
                [(i, None if i % 3 == 0 else f"tier-{i}") for i in range(3, 17)],
            )
            snapshot = (await conn.exec_driver_sql("SELECT id, tier FROM join_members")).all()

        # Load once, before either implementation reads the static dataset.
        left_rows = []
        for seed in range(100):
            rng = random.Random(seed)
            keys = [None] * 5 if seed == 0 else [None, 3, 1, 1, 99]
            if seed:
                keys.extend(rng.choices([None, *range(1, 24)], k=rng.randrange(1, 40)))
            left_rows.extend((100 * seed + i, key, str(seed)) for i, key in enumerate(keys))

        async with setup["primary"].connect() as conn:
            await conn.exec_driver_sql("DELETE FROM join_members")
            await conn.exec_driver_sql(
                "INSERT INTO join_members (id, user_id, marker) VALUES (%s, %s, %s)", left_rows
            )
            await conn.exec_driver_sql(
                "CREATE TEMPORARY TABLE right_snapshot (id INT PRIMARY KEY, tier VARCHAR(32))"
            )
            await conn.exec_driver_sql(
                "INSERT INTO right_snapshot VALUES (%s, %s)", [tuple(row) for row in snapshot]
            )
            await conn.commit()

            for seed in range(100):
                order = "DESC" if seed % 2 else "ASC"
                for kind in ("inner", "left"):
                    expected = await conn.exec_driver_sql(
                        "SELECT l.id AS `left.id`, r.tier AS `right.tier` FROM join_members l "
                        f"{kind} JOIN right_snapshot r ON l.user_id = r.id "
                        f"WHERE l.marker = %s ORDER BY l.id {order}",
                        (str(seed),),
                    )
                    result = await _join(
                        env, setup, kind=kind,
                        sql=f"SELECT id FROM join_members WHERE marker = '{seed}' ORDER BY id {order}",
                    )
                    assert result["columns"] == list(expected.keys()), (seed, kind)
                    assert result["rows"] == [list(row) for row in expected], (seed, kind)
                    assert result["row_count"] == len(result["rows"]), (seed, kind)


@contextmanager
def _capture_right_batches(engine):
    batches = []

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def record_batch(conn, cursor, statement, parameters, context, executemany):
        if "`join_members`" in statement and " IN (" in statement.upper():
            batches.append(tuple(parameters))

    try:
        yield batches
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record_batch)


async def test_join_batch_boundaries_and_left_overflow(env, join_config, caplog):
    async with _join_setup(env, join_config) as setup:
        settings = env.services.settings
        original_budget = settings.mcp_join_max_work_bytes
        try:
            for budget, stage in ((100, "left_read"), (450, "right_read")):
                settings.mcp_join_max_work_bytes = budget
                with pytest.raises(ToolError) as exc:
                    await _join(env, setup)
                error = json.loads(str(exc.value))["error"]
                assert error["code"] == "JOIN_LIMIT_EXCEEDED"
                legs = await env.services.audit.join_legs(error["request_id"])
                assert len(legs) == 2 and legs[1].failed_stage == stage
                assert all(checked_out == 0 for _, checked_out, _, _ in env.services.pool.snapshot())
                settings.mcp_join_max_work_bytes = original_budget
                assert (await _join(env, setup))["row_count"] == 2
        finally:
            settings.mcp_join_max_work_bytes = original_budget

        env.services.settings.mcp_result_max_rows = 2000
        async with setup["primary"].begin() as conn:
            await conn.exec_driver_sql("DELETE FROM join_members")
            # Only the 2,001st row would match. INNER must not silently trim the input.
            await conn.exec_driver_sql(
                "INSERT INTO join_members (id, user_id, marker) VALUES (%s, %s, 'left')",
                [(i, i + 2) for i in range(1, 2001)] + [(2001, 1)],
            )
        engine = await env.services.pool.get(setup["right"])
        with _capture_right_batches(engine) as batches:
            for count in (0, 1, 199, 200, 201, 2000):
                batches.clear()
                result = await _join(
                    env, setup, kind="inner",
                    sql=f"SELECT id FROM join_members WHERE id <= {count} ORDER BY id",
                )
                assert result["rows"] == []
                keys = tuple(range(3, count + 3))
                assert batches == [keys[i:i + 200] for i in range(0, count, 200)]
            batches.clear()
            with pytest.raises(ToolError) as exc:
                await _join(env, setup, kind="inner")
            assert json.loads(str(exc.value))["error"]["code"] == "JOIN_LIMIT_EXCEEDED"
            assert batches == []
        # SQLAlchemy logs cursor close failures without failing the awaiting task.
        assert "Error closing cursor" not in caplog.text
        assert "关联查询关闭结果集失败" not in caplog.text


async def test_join_mixed_case_key_and_invisible_index(env, join_config):
    async with _join_setup(env, join_config) as setup:
        route = env.services.settings.mcp_join_routes[0]
        route["left"]["key"] = "USER_ID"
        route["right"]["key"] = "user_id"
        maria = setup["right_family"] == "mariadb"
        hidden, visible = ("IGNORED", "NOT IGNORED") if maria else ("INVISIBLE", "VISIBLE")
        async with setup["right_engine"].begin() as conn:
            await conn.exec_driver_sql(
                "ALTER TABLE join_members CHANGE user_id User_ID INT NOT NULL"
            )
            await conn.exec_driver_sql(
                f"ALTER TABLE join_members ADD UNIQUE INDEX uq_user (User_ID) {hidden}"
            )
        with pytest.raises(ToolError) as exc:
            await _join(env, setup, right_key="USER_ID")
        error = json.loads(str(exc.value))["error"]
        assert error["code"] == "JOIN_KEY_UNSUPPORTED"
        legs = await env.services.audit.join_legs(error["request_id"])
        assert [leg.attempted_batch_count for leg in legs] == [0, 0]

        async with setup["right_engine"].begin() as conn:
            await conn.exec_driver_sql(f"ALTER TABLE join_members ALTER INDEX uq_user {visible}")
        result = await _join(env, setup, right_key="USER_ID")
        assert result["rows"] == [[1, "right-gold"], [2, "right-silver"]]
        legs = await env.services.audit.join_legs(result["request_id"])
        assert "`User_ID`" in legs[1].sql_template


@pytest.mark.parametrize(
    ("side", "action"), [("left", "revoke"), ("right", "revoke"), ("right", "disable_join")]
)
async def test_join_revocation_during_business_pool_wait(env, join_config, monkeypatch, side, action):
    async with _join_setup(env, join_config) as setup:
        env.services.settings.mcp_join_batch_size = 1
        pool = env.services.pool
        monkeypatch.setattr(pool, "_pool_size", 1)
        monkeypatch.setattr(pool, "_max_overflow", 0)
        get_engine = pool.get
        engine = await get_engine(setup[side])
        waiting = asyncio.Event()
        queries = []
        held = None

        @event.listens_for(engine.sync_engine, "before_cursor_execute")
        def record_query(conn, cursor, statement, parameters, context, executemany):
            if "`join_members`" in statement and (" IN (" in statement.upper() or " LIMIT " in statement.upper()):
                queries.append(tuple(parameters))

        checkouts = 0

        async def occupy_before_query(datasource):
            nonlocal held, checkouts
            current = await get_engine(datasource)
            if current is engine:
                checkouts += 1
            target = checkouts == 2 if side == "left" else len(queries) == 1
            if current is engine and target and held is None:
                # Hold the only connection before the first left or second right business read.
                held = await engine.connect()
                waiting.set()
            return current

        monkeypatch.setattr(pool, "get", occupy_before_query)
        task = asyncio.create_task(_join(env, setup))
        try:
            await asyncio.wait_for(waiting.wait(), timeout=10)
            assert not task.done()
            if action == "disable_join":
                env.services.settings.mcp_join_enabled = False
                env.services.settings.mcp_join_routes = []
            else:
                await env.services.tokens.disable(setup["principal"].token_id)
            await held.close()
            with pytest.raises(ToolError) as exc:
                await asyncio.wait_for(task, timeout=10)
        finally:
            if held is not None and not held.closed:
                await held.close()
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            event.remove(engine.sync_engine, "before_cursor_execute", record_query)

        error = json.loads(str(exc.value))["error"]
        assert error["code"] == "JOIN_ACCESS_CHANGED"
        left, right = await env.services.audit.join_legs(error["request_id"])
        if side == "left":
            assert queries == []
            assert left.status == "error" and left.failed_stage == "left_read"
            assert left.batch_count == left.attempted_batch_count == right.attempted_batch_count == 0
        else:
            assert queries == [(1,)]
            assert left.status == "success" and right.status == "error"
            assert right.batch_count == right.attempted_batch_count == 1
        if action == "disable_join":
            with pytest.raises(ToolError) as disabled:
                await _join(env, setup)
            assert json.loads(str(disabled.value))["error"]["code"] == "INVALID_ARGUMENT"
            assert queries == [(1,)]
            assert len(await env.services.audit.join_legs(error["request_id"])) == 2
        assert engine.pool.checkedout() == 0
        async with engine.connect() as conn:
            assert (await conn.exec_driver_sql("SELECT 1")).scalar_one() == 1


async def test_join_cross_engine_metadata_and_integer_precision(env, join_config):
    left_ddl = JOIN_MEMBERS_DDL.replace("PRIMARY KEY", """
        big_key BIGINT UNSIGNED,
        text_key VARCHAR(16) COLLATE utf8mb4_bin,
        wide_label VARCHAR(17000) CHARACTER SET latin1,
        PRIMARY KEY""")
    right_ddl = JOIN_MEMBERS_DDL.replace("PRIMARY KEY", """
        big_key BIGINT UNSIGNED UNIQUE,
        text_key VARCHAR(16) COLLATE utf8mb4_unicode_ci UNIQUE,
        unsigned_key INT UNSIGNED UNIQUE,
        PRIMARY KEY""")
    async with _join_setup(env, join_config, left_ddl=left_ddl, right_ddl=right_ddl) as setup:
        # Adjacent integers above the signed 64-bit range must never go through a float.
        for engine in (setup["primary"], setup["right_engine"]):
            async with engine.begin() as conn:
                await conn.exec_driver_sql(
                    "UPDATE join_members SET big_key = CASE WHEN id = 1 "
                    "THEN 18446744073709551614 ELSE 18446744073709551615 END"
                )
        async with setup["right_engine"].begin() as conn:
            await conn.exec_driver_sql("UPDATE join_members SET tier = %s WHERE id=2", ("银🌏",))

        route = env.settings.mcp_join_routes[0]
        route["left"]["key"] = route["right"]["key"] = "big_key"
        result = await _join(env, setup, left_key="big_key", right_key="big_key")
        assert result["rows"] == [[1, "right-gold"], [2, "银🌏"]]
        for left, right, projection, code in (
            ("text_key", "text_key", "id", "JOIN_KEY_UNSUPPORTED"),
            ("user_id", "unsigned_key", "id", "JOIN_KEY_UNSUPPORTED"),
            ("user_id", "id", "wide_label", "JOIN_LIMIT_EXCEEDED"),
        ):
            route["left"]["key"], route["right"]["key"] = left, right
            with pytest.raises(ToolError) as denied:
                await _join(env, setup, left_key=left, right_key=right,
                            sql=f"SELECT {projection} FROM join_members")
            error = json.loads(str(denied.value))["error"]
            assert error["code"] == code
            legs = await env.services.audit.join_legs(error["request_id"])
            assert [leg.attempted_batch_count for leg in legs] == [0, 0]
