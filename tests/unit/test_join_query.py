"""Cross-instance join query (phase 1): contract, planning, execution, audit and limits.

The real SQLite management store is used for grants/masking/audit/datasources, while a
deterministic fake upstream engine stands in for the two MySQL instances so the full
orchestrator can be exercised without a live MySQL server.
"""

from __future__ import annotations

import asyncio
import base64
import copy
import json

import pytest
from mcp.server.fastmcp.exceptions import ToolError
from sqlglot import parse_one

from app.audit.service import AuditUnavailableError
from app.clock import utcnow
from app.config import Settings
from app.db.models import (
    ApiToken,
    AuditJoinLeg,
    AuditLog,
    DataSource,
    DataSourceDatabase,
    MaskingRule,
    ShortCredential,
)
from app.db.schema import ensure_schema
from app.mcp.join import join_query
from app.query.join_plan import (
    JoinError,
    analyze_left_select,
    index_supports_unique_key,
    parse_join_request,
)
from app.security.principal import Principal
from app.services import Services
from app.tokens.scope import ColumnRef, TableRef, build_scope

MASTER_KEY = base64.b64encode(b"k" * 32).decode("ascii")


def error_payload(exc: ToolError) -> dict:
    text = str(exc)
    return json.loads(text[text.index("{"):])


class FakeResult:
    def __init__(self, rows=None) -> None:
        self.rows = list(rows or [])

    def fetchmany(self, size: int):
        out = self.rows[:size]
        self.rows = self.rows[size:]
        return out

    def fetchall(self):
        out = list(self.rows)
        self.rows = []
        return out

    def scalar(self):
        if not self.rows:
            return None
        row = self.rows[0]
        self.rows = self.rows[1:]
        return row[0] if isinstance(row, (tuple, list)) else row

    def close(self) -> None:
        return None


class TrackingResult(FakeResult):
    def __init__(self, rows, owner: "FakeEngine") -> None:
        super().__init__(rows)
        self.owner = owner

    def fetchmany(self, size: int):
        batch = super().fetchmany(size)
        self.owner.fetch_sizes.append(size)
        self.owner.rows_fetched += len(batch)
        return batch


class FakeSyncConn:
    def __init__(self, engine: "FakeEngine") -> None:
        self.engine = engine
        self.invalidated = False

    def invalidate(self) -> None:
        self.invalidated = True
        self.engine.invalidated += 1

    def exec_driver_sql(self, statement, parameters=None, *, execution_options=None):
        return self.engine.execute(statement, parameters, execution_options, sync=True)


class FakeAsyncConn:
    def __init__(self, engine: "FakeEngine") -> None:
        self.engine = engine
        self.invalidated = False
        self.closed = False

    def __await__(self):
        async def _self():
            return self
        return _self().__await__()

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        await self.close()

    async def exec_driver_sql(self, statement, parameters=None, *, execution_options=None):
        return self.engine.execute(statement, parameters, execution_options, sync=False)

    async def run_sync(self, fn, *args):
        return fn(FakeSyncConn(self.engine), *args)

    async def close(self):
        self.closed = True

    async def invalidate(self):
        self.invalidated = True
        self.engine.invalidated += 1


class FakeEngine:
    def __init__(
        self,
        *,
        tables: dict[tuple[str, str], dict] | None = None,
        left_rows: list[tuple] | None = None,
        right_rows: list[tuple] | None = None,
        right_key_index: int = 2,
        fail_on_right_call: dict | None = None,
        delay_right: float = 0.0,
        ignore_key_filter: bool = False,
        timeout_metadata: bool = False,
    ) -> None:
        self.tables = tables or {}
        self.left_rows = list(left_rows or [])
        self.right_rows = list(right_rows or [])
        self.right_key_index = right_key_index
        self.calls: list[tuple[str, object]] = []
        self.left_calls: list[tuple[str, object]] = []
        self.right_calls: list[tuple[str, object]] = []
        self.invalidated = 0
        self.fail_on_right_call = fail_on_right_call or {}
        self.delay_right = delay_right
        self.ignore_key_filter = ignore_key_filter
        self.timeout_metadata = timeout_metadata
        self.fetch_sizes: list[int] = []
        self.rows_fetched = 0

    # AsyncEngine-like surface used by the join path.
    def connect(self) -> FakeAsyncConn:
        return FakeAsyncConn(self)

    async def dispose(self) -> None:
        return None

    def execute(self, statement: str, parameters, execution_options, *, sync: bool):
        text = " ".join(str(statement).split())
        self.calls.append((text, parameters))
        if self.timeout_metadata and "information_schema" in text:
            raise TimeoutError("simulated metadata timeout")
        if "FROM information_schema.tables" in text:
            database, table = parameters
            meta = self.tables.get((str(database), str(table)))
            if meta is None:
                return FakeResult([])
            return FakeResult(
                [(meta.get("schema", database), meta.get("name", table), meta.get("table_type", "BASE TABLE"))]
            )
        if "FROM information_schema.columns" in text:
            if "WHERE (table_schema, table_name) IN" in text:
                rows = []
                params = list(parameters or ())
                for i in range(0, len(params), 2):
                    meta = self.tables.get((str(params[i]), str(params[i + 1])))
                    if not meta:
                        continue
                    for column in meta["columns"]:
                        rows.append((params[i], params[i + 1], column["name"]))
                return FakeResult(rows)
            database, table = parameters
            meta = self.tables.get((str(database), str(table)))
            if not meta:
                return FakeResult([])
            return FakeResult(
                [
                    (
                        c["name"],
                        c.get("data_type", "int"),
                        c.get("column_type", c.get("data_type", "int")),
                        "YES" if c.get("nullable", False) else "NO",
                        c.get("extra", ""),
                        c.get("char_max_length"),
                        c.get("char_octet_length"),
                        c.get("numeric_precision"),
                        c.get("numeric_scale"),
                        c.get("datetime_precision"),
                    )
                    for c in meta["columns"]
                ]
            )
        if "FROM information_schema.statistics" in text:
            database, table = parameters
            meta = self.tables.get((str(database), str(table)))
            if not meta:
                return FakeResult([])
            return FakeResult([tuple(row) for row in meta.get("indexes", [])])
        if "CONNECTION_ID()" in text:
            return FakeResult([(42,)])
        if text.startswith("USE "):
            return FakeResult([])
        if text.startswith("KILL QUERY"):
            return FakeResult([])
        if "LIMIT" in text and " IN (" not in text:
            self.left_calls.append((text, parameters))
            return FakeResult(self.left_rows)
        if " IN (" in text:
            self.right_calls.append((text, parameters))
            if self.fail_on_right_call:
                call_index = len(self.right_calls)
                action = self.fail_on_right_call.get(call_index)
                if action == "timeout":
                    raise TimeoutError("simulated right timeout")
                if action == "cancel":
                    raise asyncio.CancelledError()
                if action == "error":
                    from sqlalchemy.exc import OperationalError

                    raise OperationalError(text, parameters, Exception("driver args secret"))
            keys = set(parameters or ())
            rows = [
                row for row in self.right_rows
                if self.ignore_key_filter or row[self.right_key_index] in keys
            ]
            return TrackingResult(rows, self)
        return FakeResult([])


class FakePool:
    def __init__(self, engines: dict[int, FakeEngine]) -> None:
        self.engines = engines

    async def get(self, datasource):
        return self.engines[datasource.id]

    def snapshot(self):
        return [(idx, 0, 0, 0) for idx in self.engines]

    async def close_all(self) -> None:
        return None


def make_settings(tmp_path, **overrides) -> Settings:
    route = {
        "token_bindings": [{"token_id": 1, "route_subject_id": "rs_test"}],
        "left": {
            "datasource_id": 1,
            "database": "trade",
            "table": "orders",
            "key": "user_id",
        },
        "right": {
            "datasource_id": 2,
            "database": "crm",
            "table": "members",
            "key": "id",
            "host": "members.internal",
            "port": 3306,
        },
    }
    data = {
        "master_key": MASTER_KEY,
        "db_host": None,
        "db_user": None,
        "db_password": None,
        "db_path": str(tmp_path / "gw.db"),
        "admin_user": None,
        "admin_password": None,
        "mcp_join_enabled": True,
        "mcp_join_routes": [route],
        "mcp_join_max_left_rows": 2000,
        "mcp_join_batch_size": 200,
        "mcp_join_max_work_bytes": 8_000_000,
        "mcp_join_max_result_bytes": 2_000_000,
        "mcp_join_timeout_seconds": 30,
        "mcp_join_max_concurrent": 4,
    }
    data.update(overrides)
    return Settings(_env_file=None, **data)


DEFAULT_LEFT_META = {
    ("trade", "orders"): {
        "schema": "trade",
        "name": "orders",
        "columns": [
            {"name": "id", "data_type": "int", "column_type": "int"},
            {"name": "user_id", "data_type": "int", "column_type": "int"},
            {
                "name": "status",
                "data_type": "varchar",
                "column_type": "varchar(20)",
                "nullable": True,
                "char_max_length": 20,
                "char_octet_length": 80,
            },
            {
                "name": "note",
                "data_type": "varchar",
                "column_type": "varchar(20)",
                "nullable": True,
                "char_max_length": 20,
                "char_octet_length": 80,
            },
        ],
    }
}

DEFAULT_RIGHT_META = {
    ("crm", "members"): {
        "schema": "crm",
        "name": "members",
        "columns": [
            {"name": "id", "data_type": "int", "column_type": "int"},
            {
                "name": "tier",
                "data_type": "varchar",
                "column_type": "varchar(20)",
                "nullable": True,
                "char_max_length": 20,
                "char_octet_length": 80,
            },
            {
                "name": "phone",
                "data_type": "varchar",
                "column_type": "varchar(20)",
                "nullable": True,
                "char_max_length": 20,
                "char_octet_length": 80,
            },
        ],
        "indexes": [("PRIMARY", 0, 1, "id", None, "BTREE", "YES")],
    }
}


@pytest.fixture
async def join_env(tmp_path):
    settings = make_settings(tmp_path)
    services = Services(settings)
    await ensure_schema(services.engine)
    now = utcnow()
    async with services.session_factory() as session:
        left_ds = DataSource(
            name="orders-ro",
            host="orders.internal",
            port=3306,
            username="u",
            password_cipher="cipher",
            default_database="trade",
            is_read_only=1,
            enabled=1,
            remark="订单只读",
            created_at=now,
            updated_at=now,
        )
        right_ds = DataSource(
            name="members-ro",
            host="members.internal",
            port=3306,
            username="u",
            password_cipher="cipher",
            default_database="crm",
            is_read_only=1,
            enabled=1,
            remark="会员只读",
            created_at=now,
            updated_at=now,
        )
        session.add_all([left_ds, right_ds])
        await session.flush()
        session.add_all(
            [
                DataSourceDatabase(
                    datasource_id=left_ds.id,
                    name="trade",
                    is_read_only=1,
                    created_at=now,
                    updated_at=now,
                ),
                DataSourceDatabase(
                    datasource_id=right_ds.id,
                    name="crm",
                    is_read_only=1,
                    created_at=now,
                    updated_at=now,
                ),
            ]
        )
        token = ApiToken(
            user_name="tester",
            token_hash="h" * 64,
            token_prefix="gw_test",
            actor_policy="ignore",
            token_kind="access",
            enabled=1,
            scope_version=0,
            created_at=now,
        )
        session.add(token)
        await session.commit()
        await session.refresh(left_ds)
        await session.refresh(right_ds)
        await session.refresh(token)
        route = {
            "token_bindings": [
                {"token_id": token.id, "route_subject_id": token.route_subject_id}
            ],
            "left": {
                "datasource_id": left_ds.id,
                "database": "trade",
                "table": "orders",
                "key": "user_id",
            },
            "right": {
                "datasource_id": right_ds.id,
                "database": "crm",
                "table": "members",
                "key": "id",
                "host": "members.internal",
                "port": 3306,
            },
        }
        settings.mcp_join_routes = [route]
        left_engine = FakeEngine(
            tables=copy.deepcopy(DEFAULT_LEFT_META),
            left_rows=[(501, 7), (502, 7), (503, None), (504, 9)],
        )
        right_engine = FakeEngine(
            tables=copy.deepcopy(DEFAULT_RIGHT_META),
            right_rows=[("gold", "13812341234", 7)],
        )
        services.pool = FakePool({left_ds.id: left_engine, right_ds.id: right_engine})
        # Unrestricted scope for the baseline fixture.
        from app.tokens.scope import UNRESTRICTED

        principal = Principal(
            user_name="tester",
            token_id=token.id,
            token_prefix=token.token_prefix,
            scope=UNRESTRICTED,
            scope_version=0,
            route_subject_id=token.route_subject_id,
        )
        env = {
            "settings": settings,
            "services": services,
            "template": settings.mcp_join_routes[0],
            "left_ds": left_ds,
            "right_ds": right_ds,
            "token": token,
            "principal": principal,
            "left_engine": left_engine,
            "right_engine": right_engine,
        }
        yield env
    await services.close()


async def _call(env, left=None, right=None, join=None, principal=None, **kwargs):
    left = left or {
        "datasource": "orders-ro",
        "database": "trade",
        "sql": "SELECT id FROM orders WHERE status = 'failed' ORDER BY id",
    }
    right = right or {
        "datasource": "members-ro",
        "database": "crm",
        "table": "members",
        "columns": ["tier", "phone"],
    }
    join = join or {"type": "left", "left_key": "user_id", "right_key": "id"}
    return await join_query(
        env["services"],
        principal or env["principal"],
        "127.0.0.1",
        left,
        right,
        join,
        **kwargs,
    )


async def test_join_query_left_happy_path_and_audit(join_env):
    result = await _call(join_env)
    assert result["datasources"] == ["orders-ro", "members-ro"]
    assert result["join_type"] == "left"
    assert result["consistency"] == "best_effort"
    assert result["columns"] == ["left.id", "right.tier", "right.phone"]
    assert result["rows"] == [
        [501, "gold", "138****1234"],
        [502, "gold", "138****1234"],
        [503, None, None],
        [504, None, None],
    ]
    assert result["row_count"] == 4
    assert result["masked_columns"] == ["right.phone"]
    assert result["truncated"] is False
    assert result["export"] is None
    assert result["request_id"]

    # Right query used exactly one placeholder and was bound with the distinct key tuple.
    assert len(join_env["right_engine"].right_calls) == 1
    statement, params = join_env["right_engine"].right_calls[0]
    assert statement.count("%s") == 2
    assert params == (7, 9)
    assert "7" not in statement and "9" not in statement
    # Left SQL got gateway LIMIT L+1 and a hidden key projection.
    left_statement, _ = join_env["left_engine"].left_calls[0]
    assert "LIMIT 2001" in left_statement
    assert "`user_id`" in left_statement

    # Audit: one main row (no single-source fields) and exactly two legs.
    main = await join_env["services"].audit.get(result["request_id"])
    assert main is not None
    assert main.event_type == "mcp_tool" and main.tool == "join_query"
    assert main.datasource_id is None and main.datasource_name is None and main.database_name is None
    assert main.status == "success" and main.row_count == 4
    legs = await join_env["services"].audit.join_legs(result["request_id"])
    assert [leg.side for leg in legs] == ["left", "right"]
    assert all(leg.status == "success" for leg in legs)
    left_leg, right_leg = legs
    assert left_leg.datasource_name == "orders-ro" and left_leg.table_name == "orders"
    assert left_leg.key_column == "user_id" and left_leg.row_count == 4
    assert right_leg.datasource_name == "members-ro" and right_leg.table_name == "members"
    assert right_leg.key_column == "id" and right_leg.row_count == 1
    assert right_leg.batch_count == 1
    assert json.loads(right_leg.batch_key_counts) == [2]
    assert "7" not in (right_leg.sql_template or "")
    assert "%s" in (right_leg.sql_template or "")


async def test_join_query_inner_and_explicit_key_kept(join_env):
    result = await _call(
        join_env,
        left={
            "datasource": "orders-ro",
            "database": "trade",
            "sql": "SELECT id, user_id FROM orders ORDER BY id",
        },
        join={"type": "inner", "left_key": "user_id", "right_key": "id"},
    )
    assert result["columns"][:2] == ["left.id", "left.user_id"]
    assert result["rows"] == [
        [501, 7, "gold", "138****1234"],
        [502, 7, "gold", "138****1234"],
    ]
    assert result["row_count"] == 2


async def test_join_empty_and_null_key_sets_skip_right_query(join_env):
    join_env["left_engine"].left_rows = []
    result = await _call(join_env)
    assert result["rows"] == [] and result["row_count"] == 0
    assert result["columns"] == ["left.id", "right.tier", "right.phone"]
    assert result["masked_columns"] == ["right.phone"]
    assert join_env["right_engine"].right_calls == []
    legs = await join_env["services"].audit.join_legs(result["request_id"])
    assert legs[1].status == "skipped" and legs[1].batch_count == 0

    join_env["left_engine"].left_rows = [(1, None), (2, None)]
    result = await _call(join_env)
    assert result["rows"] == [[1, None, None], [2, None, None]]
    assert join_env["right_engine"].right_calls == []


async def test_join_right_all_null_payload_is_hit(join_env):
    join_env["right_engine"].right_rows = [(None, None, 7)]
    result = await _call(join_env)
    assert result["rows"] == [
        [501, None, None],
        [502, None, None],
        [503, None, None],
        [504, None, None],
    ]
    # Inner join still keeps the key row whose right payload is all NULL.
    result = await _call(join_env, join={"type": "inner", "left_key": "user_id", "right_key": "id"})
    assert result["row_count"] == 2


async def test_join_batch_counts_and_parameter_order(join_env):
    # 2,001 distinct keys exceed the limit first, so raise limit then test 2,000 with batch 200.
    join_env["settings"].mcp_join_max_left_rows = 100
    join_env["settings"].mcp_join_batch_size = 30
    join_env["left_engine"].left_rows = [(index, index) for index in range(1, 96)]
    join_env["right_engine"].right_rows = []
    await _call(join_env)
    assert len(join_env["right_engine"].right_calls) == 4  # 30, 30, 30, 5
    sizes = [len(params) for _, params in join_env["right_engine"].right_calls]
    assert sizes == [30, 30, 30, 5]
    assert join_env["right_engine"].right_calls[0][1] == tuple(range(1, 31))
    assert join_env["right_engine"].right_calls[3][1] == tuple(range(91, 96))
    for statement, params in join_env["right_engine"].right_calls:
        assert statement.count("%s") == len(params)


async def test_join_left_row_overflow_stops_before_any_right_query(join_env, monkeypatch):
    closed = []
    left_engine = join_env["left_engine"]
    monkeypatch.setattr(FakeResult, "close", lambda result: closed.append(left_engine.invalidated))
    join_env["settings"].mcp_join_max_left_rows = 3
    join_env["settings"].mcp_join_batch_size = 3
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env)
    error = error_payload(exc_info.value)["error"]
    assert error["code"] == "JOIN_LIMIT_EXCEEDED"
    assert "row" in error["message"].lower() or "行" in error["message"]
    assert closed == [0] and join_env["left_engine"].invalidated
    assert join_env["right_engine"].right_calls == []
    rows, total = await join_env["services"].audit.query({"status": "error"})
    assert total == 1 and rows[0].tool == "join_query"
    legs = await join_env["services"].audit.join_legs(error["request_id"])
    assert legs[1].status == "error"


async def test_join_right_result_invalid_duplicate_or_out_of_batch(join_env):
    join_env["right_engine"].right_rows = [("gold", "1", 7), ("gold", "2", 7)]
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env)
    assert error_payload(exc_info.value)["error"]["code"] == "JOIN_RESULT_INVALID"

    join_env["right_engine"].right_rows = [("gold", "1", 9)]  # batch key is 7
    join_env["right_engine"].ignore_key_filter = True
    join_env["left_engine"].left_rows = [(501, 7)]
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env)
    assert error_payload(exc_info.value)["error"]["code"] == "JOIN_RESULT_INVALID"


async def test_join_route_denied_and_host_change(join_env):
    reverse = {
        **join_env["template"],
        "left": join_env["template"]["right"],
        "right": join_env["template"]["left"] | {"host": "orders.internal", "port": 3306},
    }
    join_env["settings"].mcp_join_routes = [reverse]
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env)
    error = error_payload(exc_info.value)["error"]
    assert error["code"] == "JOIN_ROUTE_DENIED"
    assert join_env["left_engine"].left_calls == []
    assert join_env["right_engine"].right_calls == []
    rows, total = await join_env["services"].audit.query({"tool": "join_query"})
    assert total == 1 and rows[0].status == "denied"

    # Host change in datasource row makes the configured route target mismatch.
    join_env["settings"].mcp_join_routes = [join_env["template"]]
    async with join_env["services"].session_factory() as session:
        ds = await session.get(DataSource, join_env["right_ds"].id)
        ds.host = "attacker.internal"
        await session.commit()
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env)
    assert error_payload(exc_info.value)["error"]["code"] == "JOIN_ROUTE_DENIED"


async def test_join_invalid_arguments_and_unsupported_sql(join_env):
    bad_requests = [
        ({"datasource": "orders-ro", "sql": "SELECT id FROM orders", "unmask": True}, None, None),
        ({"datasource": "orders-ro", "sql": "SELECT * FROM orders"}, None, None),
        ({"datasource": "orders-ro", "sql": "SELECT id AS x FROM orders"}, None, None),
        ({"datasource": "orders-ro", "sql": "SELECT id FROM orders LIMIT 5"}, None, None),
        ({"datasource": "orders-ro", "sql": "SELECT id FROM orders WHERE abs(id) = 1"}, None, None),
        (
            {"datasource": "orders-ro", "sql": "SELECT id FROM orders"},
            {"datasource": "members-ro", "table": "members", "columns": ["tier", "tier"]},
            None,
        ),
        (
            {"datasource": "orders-ro", "sql": "SELECT id FROM orders"},
            {"datasource": "members-ro", "table": "members", "columns": ["tier"], "sql": "SELECT 1"},
            None,
        ),
        (
            {"datasource": "orders-ro", "sql": "SELECT id FROM orders"},
            None,
            {"type": "right", "left_key": "user_id", "right_key": "id"},
        ),
        (
            {"datasource": "orders-ro", "sql": "SELECT id FROM orders"},
            {"datasource": "members-ro", "table": "members", "columns": ["tier; DROP"]},
            None,
        ),
    ]
    for left, right, join in bad_requests:
        with pytest.raises(ToolError) as exc_info:
            await _call(join_env, left=left, right=right, join=join)
        assert error_payload(exc_info.value)["error"]["code"] == "INVALID_ARGUMENT"
    # Same datasource is rejected before any upstream read.
    with pytest.raises(ToolError) as exc_info:
        await _call(
            join_env,
            right={
                "datasource": "orders-ro",
                "database": "trade",
                "table": "orders",
                "columns": ["status"],
            },
        )
    assert error_payload(exc_info.value)["error"]["code"] == "INVALID_ARGUMENT"
    assert join_env["left_engine"].left_calls == []


async def test_join_missing_grant_and_hidden_key_denied_zero_business_reads(join_env):
    scope = build_scope(
        [join_env["left_ds"].id],
        [TableRef(join_env["left_ds"].id, "trade", "orders")],
        [ColumnRef(join_env["left_ds"].id, "trade", "orders", "id")],
    )
    principal = Principal(
        user_name="tester",
        token_id=join_env["token"].id,
        token_prefix="gw_test",
        scope=scope,
        scope_version=0,
        route_subject_id=join_env["token"].route_subject_id,
    )
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env, principal=principal)
    error = error_payload(exc_info.value)["error"]
    assert error["code"] in {"TABLE_DENIED", "DATASOURCE_DENIED", "FIELD_DENIED"}
    assert join_env["left_engine"].left_calls == []


async def test_join_key_mask_rejection_and_masked_key_never_leaks(join_env):
    async with join_env["services"].session_factory() as session:
        session.add(
            MaskingRule(
                datasource_id=join_env["right_ds"].id,
                database_name="crm",
                table_name="members",
                column_name="id",
                strategy="hash",
                mask_pattern=None,
                created_at=utcnow(),
                updated_at=utcnow(),
            )
        )
        await session.commit()
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env)
    error = error_payload(exc_info.value)["error"]
    assert error["code"] == "JOIN_KEY_UNSUPPORTED"
    assert join_env["left_engine"].left_calls == []
    main = await join_env["services"].audit.get(error["request_id"])
    assert main is not None and main.status == "denied"


async def test_join_key_type_signedness_unique_index(join_env):
    # Left signed INT vs right unsigned INT -> key unsupported.
    join_env["right_engine"].tables[("crm", "members")]["columns"][0]["column_type"] = "int unsigned"
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env)
    assert error_payload(exc_info.value)["error"]["code"] == "JOIN_KEY_UNSUPPORTED"
    assert join_env["left_engine"].left_calls == []

    # Composite unique index where id is only the leading column is not usable.
    join_env["right_engine"].tables[("crm", "members")]["columns"][0]["column_type"] = "int"
    join_env["right_engine"].tables[("crm", "members")]["indexes"] = [
        ("uq_pair", 0, 1, "id", None, "BTREE"),
        ("uq_pair", 0, 2, "tier", None, "BTREE"),
    ]
    assert not index_supports_unique_key(join_env["right_engine"].tables[("crm", "members")]["indexes"], "id")
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env)
    assert error_payload(exc_info.value)["error"]["code"] == "JOIN_KEY_UNSUPPORTED"


async def test_join_item_limits_and_malicious_sql_never_execute(join_env):
    too_many = "SELECT id FROM orders WHERE id IN (" + ",".join(str(i) for i in range(201)) + ")"
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env, left={"datasource": "orders-ro", "sql": too_many})
    assert error_payload(exc_info.value)["error"]["code"] == "INVALID_ARGUMENT"

    long_sql = "SELECT id FROM orders WHERE status = '" + "x" * 17000 + "'"
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env, left={"datasource": "orders-ro", "sql": long_sql})
    assert error_payload(exc_info.value)["error"]["code"] == "INVALID_ARGUMENT"

    with pytest.raises(ToolError) as exc_info:
        await _call(
            join_env,
            left={"datasource": "orders-ro", "sql": "SELECT id FROM orders; DROP TABLE orders"},
        )
    assert error_payload(exc_info.value)["error"]["code"] in {"INVALID_ARGUMENT", "MULTI_STATEMENT"}
    assert join_env["left_engine"].left_calls == []


@pytest.mark.parametrize(("budget", "side"), [(100, "left"), (300, "right")])
async def test_join_budget_closes_stream_before_discard(join_env, monkeypatch, budget, side):
    join_env["left_engine"].left_rows = [(501, 7)]
    engine = join_env[f"{side}_engine"]
    closed = []
    monkeypatch.setattr(FakeResult, "close", lambda result: closed.append(engine.invalidated))
    join_env["settings"].mcp_join_max_work_bytes = budget
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env)
    assert error_payload(exc_info.value)["error"]["code"] == "JOIN_LIMIT_EXCEEDED"
    assert closed == ([0] if side == "left" else [0, 0])
    assert engine.invalidated == 1


async def test_cancel_during_stream_fetch_discards_without_draining(join_env, monkeypatch):
    def cancel(result, size):
        raise asyncio.CancelledError()

    def unexpected_drain(result):
        pytest.fail("a cancelled stream must not start more I/O")

    monkeypatch.setattr(TrackingResult, "fetchmany", cancel)
    monkeypatch.setattr(TrackingResult, "close", unexpected_drain)
    with pytest.raises(asyncio.CancelledError):
        await _call(join_env)
    assert join_env["right_engine"].invalidated == 1


async def test_join_work_budget_and_result_bytes_limits(join_env):
    join_env["settings"].mcp_join_max_work_bytes = 100
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env)
    assert error_payload(exc_info.value)["error"]["code"] == "JOIN_LIMIT_EXCEEDED"

    join_env["settings"].mcp_join_max_work_bytes = 8_000_000
    join_env["settings"].mcp_join_max_result_bytes = 100
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env)
    assert error_payload(exc_info.value)["error"]["code"] == "JOIN_LIMIT_EXCEEDED"


async def test_join_timeout_and_right_batch_failure_stops_followup(join_env):
    join_env["settings"].mcp_join_batch_size = 1
    join_env["right_engine"].fail_on_right_call = {1: "timeout"}
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env)
    error = error_payload(exc_info.value)["error"]
    assert error["code"] == "QUERY_TIMEOUT"
    assert len(join_env["right_engine"].right_calls) == 1
    main = await join_env["services"].audit.get(error["request_id"])
    assert main is not None and main.status == "error"
    # A normal follow-up call still succeeds after the timed-out connection is discarded.
    join_env["right_engine"].fail_on_right_call = {}
    join_env["settings"].mcp_join_timeout_seconds = 30
    follow_up = await _call(join_env)
    assert follow_up["row_count"] == 4


async def test_join_access_change_between_batches_stops(join_env, monkeypatch):
    join_env["settings"].mcp_join_batch_size = 1
    join_env["left_engine"].left_rows = [(1, 7), (2, 9)]
    join_env["right_engine"].right_rows = [("gold", "1", 7), ("silver", "2", 9)]

    import app.mcp.join as join_module

    calls = 0
    original = join_module._revalidate

    async def stop_before_second(services, principal, client_ip, plan, stage):
        nonlocal calls
        calls += stage == "right_read"
        if calls >= 3:
            raise JoinError(
                "JOIN_ACCESS_CHANGED",
                "changed",
                stage=stage,
                status="error",
            )
        return await original(services, principal, client_ip, plan, stage)

    monkeypatch.setattr(join_module, "_revalidate", stop_before_second)
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env)
    error = error_payload(exc_info.value)["error"]
    assert error["code"] == "JOIN_ACCESS_CHANGED"
    assert len(join_env["right_engine"].right_calls) == 1
    main = await join_env["services"].audit.get(error["request_id"])
    assert main is not None and main.status == "error"


async def test_join_scope_version_change_detected_by_revalidation(join_env):
    from app.mcp.join import _revalidate
    from app.query.join_plan import build_join_plan, parse_join_request, preflight_join

    request = parse_join_request(
        {
            "datasource": "orders-ro",
            "database": "trade",
            "sql": "SELECT id FROM orders",
        },
        {
            "datasource": "members-ro",
            "database": "crm",
            "table": "members",
            "columns": ["tier", "phone"],
        },
        {"type": "left", "left_key": "user_id", "right_key": "id"},
    )
    preflight = await preflight_join(join_env["services"], join_env["principal"], request)
    plan = await build_join_plan(
        join_env["services"], join_env["principal"], preflight, request_id="r"
    )
    await _revalidate(join_env["services"], join_env["principal"], "127.0.0.1", plan, "right_read")
    async with join_env["services"].session_factory() as session:
        token = await session.get(ApiToken, join_env["token"].id)
        token.scope_version = 1
        await session.commit()
    with pytest.raises(JoinError) as exc_info:
        await _revalidate(join_env["services"], join_env["principal"], "127.0.0.1", plan, "right_read")
    assert exc_info.value.code == "JOIN_ACCESS_CHANGED"
    # Masking rule change is also detected even with the same token version.
    join_env["principal"] = Principal(
        user_name="tester",
        token_id=join_env["token"].id,
        token_prefix="gw_test",
        scope=join_env["principal"].scope,
        scope_version=1,
        route_subject_id=join_env["token"].route_subject_id,
    )
    async with join_env["services"].session_factory() as session:
        session.add(
            MaskingRule(
                datasource_id=join_env["right_ds"].id,
                database_name="crm",
                table_name="members",
                column_name="tier",
                strategy="null",
                mask_pattern=None,
                created_at=utcnow(),
                updated_at=utcnow(),
            )
        )
        await session.commit()
    with pytest.raises(JoinError) as exc_info:
        await _revalidate(join_env["services"], join_env["principal"], "127.0.0.1", plan, "right_read")
    assert exc_info.value.code == "JOIN_ACCESS_CHANGED"


async def test_join_short_credential_uses_parent_route_and_revocation_stops(join_env, monkeypatch):
    now = utcnow()
    async with join_env["services"].session_factory() as session:
        row = ShortCredential(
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
        session.add(row)
        await session.commit()
        await session.refresh(row)
    principal = Principal(
        user_name="tester",
        token_id=join_env["token"].id,
        token_prefix=join_env["token"].token_prefix,
        token_kind="short",
        short_prefix="sc_test",
        bound_actor=None,
        short_credential_id=row.id,
        short_credential_hash=row.credential_hash,
        scope_version=0,
        route_subject_id=join_env["token"].route_subject_id,
    )
    from dataclasses import replace

    # An expired row can be deleted and its numeric ID reused for the same parent and IP.
    stale = replace(principal, short_credential_hash="x" * 64)
    with pytest.raises(ToolError) as denied:
        await _call(join_env, principal=stale)
    assert error_payload(denied.value)["error"]["code"] == "JOIN_ACCESS_CHANGED"
    assert not join_env["left_engine"].left_calls
    result = await _call(join_env, principal=principal)
    assert result["row_count"] == 4

    from datetime import timedelta

    from app.mcp.join import _revalidate
    from app.query.join_plan import build_join_plan, parse_join_request, preflight_join

    expiry = now + timedelta(hours=1)
    async with join_env["services"].session_factory() as session:
        cred = await session.get(ShortCredential, row.id)
        cred.expires_at = expiry
        await session.commit()
    request = parse_join_request(
        {"datasource": "orders-ro", "database": "trade", "sql": "SELECT id FROM orders"},
        {"datasource": "members-ro", "database": "crm", "table": "members", "columns": ["tier"]},
        {"type": "left", "left_key": "user_id", "right_key": "id"},
    )
    preflight = await preflight_join(join_env["services"], principal, request)
    plan = await build_join_plan(join_env["services"], principal, preflight, request_id="exp")

    import app.mcp.join as mcp_join

    ticks = iter([now + timedelta(minutes=59), expiry])
    monkeypatch.setattr(mcp_join, "utcnow", lambda: next(ticks))
    with pytest.raises(JoinError) as exc_info:
        await _revalidate(join_env["services"], principal, "127.0.0.1", plan, "right_read")
    assert exc_info.value.code == "JOIN_ACCESS_CHANGED"
    monkeypatch.undo()

    # Short credential expires between right batches: no follow-up key batch is sent.
    join_env["left_engine"].left_calls.clear()
    join_env["right_engine"].right_calls.clear()
    join_env["settings"].mcp_join_batch_size = 1
    join_env["left_engine"].left_rows = [(1, 1), (2, 2)]
    join_env["right_engine"].right_rows = [("gold", "13812341234", 1), ("silver", "13900001111", 2)]
    real_revalidate = mcp_join._revalidate
    checks = 0

    async def expire_before_second_batch(s, p, ip, plan, stage):
        nonlocal checks
        checks += stage == "right_read"
        if checks >= 3:
            async with join_env["services"].session_factory() as session:
                cred = await session.get(ShortCredential, row.id)
                cred.expires_at = utcnow() - timedelta(seconds=1)
                await session.commit()
        return await real_revalidate(s, p, ip, plan, stage)

    monkeypatch.setattr(mcp_join, "_revalidate", expire_before_second_batch)
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env, principal=principal)
    assert error_payload(exc_info.value)["error"]["code"] == "JOIN_ACCESS_CHANGED"
    right_business = [sql for sql, _ in join_env["right_engine"].right_calls if " IN (" in sql]
    assert len(right_business) == 1
    monkeypatch.setattr(mcp_join, "_revalidate", real_revalidate)

    async with join_env["services"].session_factory() as session:
        cred = await session.get(ShortCredential, row.id)
        cred.revoked_at = now
    async with join_env["services"].session_factory() as session:
        cred = await session.get(ShortCredential, row.id)
        cred.revoked_at = now
        await session.commit()
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env, principal=principal)
    assert error_payload(exc_info.value)["error"]["code"] == "JOIN_ACCESS_CHANGED"


async def test_join_intent_audit_failure_blocks_all_upstream_access(join_env, monkeypatch):
    async def boom(*args, **kwargs):
        raise AuditUnavailableError("down")

    monkeypatch.setattr(join_env["services"].audit, "start_join", boom)
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env)
    error = error_payload(exc_info.value)["error"]
    assert error["code"] == "AUDIT_UNAVAILABLE"
    # No upstream metadata or business query touched before the intent failed.
    assert join_env["left_engine"].calls == []
    assert join_env["right_engine"].calls == []


async def test_join_success_audit_failure_blocks_result(join_env, monkeypatch):
    async def boom(*args, **kwargs):
        raise AuditUnavailableError("down")

    monkeypatch.setattr(join_env["services"].audit, "mark_join_success", boom)
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env)
    assert error_payload(exc_info.value)["error"]["code"] == "AUDIT_UNAVAILABLE"


async def test_join_audit_query_by_either_source_and_cascade(join_env):
    result = await _call(join_env)
    by_left, left_total = await join_env["services"].audit.query({"datasource_name": "orders-ro"})
    by_right, right_total = await join_env["services"].audit.query({"datasource_name": "members-ro"})
    assert left_total == 1 and right_total == 1
    assert by_left[0].request_id == result["request_id"] == by_right[0].request_id

    # Retention cleanup removes the main row and cascades to both legs.
    async with join_env["services"].session_factory() as session:
        from sqlalchemy import delete

        await session.execute(
            delete(AuditLog).where(AuditLog.request_id == result["request_id"])
        )
        await session.commit()
        remaining = (await session.scalars(
            __import__("sqlalchemy").select(AuditJoinLeg)
        )).all()
        assert remaining == []


def test_join_request_and_ast_contract_edges():
    req = parse_join_request(
        {"datasource": "a", "sql": "SELECT id FROM t"},
        {"datasource": "b", "table": "x", "columns": ["c"]},
        {"type": "left", "left_key": "k", "right_key": "id"},
    )
    assert req.join_type == "left"
    ast = parse_one("SELECT id FROM t WHERE id IS NOT NULL ORDER BY id DESC", read="mysql")
    shape = analyze_left_select("SELECT id FROM t WHERE id IS NOT NULL ORDER BY id DESC", ast)
    assert shape.table == "t"
    assert shape.order_columns == ("id",)
    assert index_supports_unique_key([("PRIMARY", 0, 1, "id", None, "BTREE", "YES")], "ID")
    assert not index_supports_unique_key([("PRIMARY", 0, 1, "id", None, "BTREE")], "ID")
    assert not index_supports_unique_key([("PRIMARY", 0, 1, "id", None, "BTREE")], "other")
    assert not index_supports_unique_key([("uk", 0, 1, "id", 4, "BTREE")], "id")  # prefix index
    assert not index_supports_unique_key([("uk", 0, 1, None, None, "BTREE")], "id")  # expression index
    assert not index_supports_unique_key([("uk", 1, 1, "id", None, "BTREE")], "id")  # non-unique


# ---------------------------------------------------------------------------
# Additional phase-1 contract, admission, metrics, admin and report coverage
# ---------------------------------------------------------------------------


def test_join_config_validation_defaults_and_effective_limits():
    from app.errors import ConfigError
    from app.query.join_plan import effective_join_limits
    from pydantic import ValidationError

    def make(**overrides):
        data = {
            "master_key": MASTER_KEY,
            "db_host": "127.0.0.1",
            "db_user": "u",
            "db_password": "p",
        }
        data.update(overrides)
        return Settings(_env_file=None, **data)

    route = {
        "token_bindings": [{"token_id": 42, "route_subject_id": "rs_42"}],
        "left": {"datasource_id": 11, "database": "trade", "table": "orders", "key": "user_id"},
        "right": {
            "datasource_id": 23,
            "database": "crm",
            "table": "members",
            "key": "id",
            "host": "members.internal",
            "port": 3306,
        },
    }
    default = make()
    assert default.mcp_join_enabled is False and default.mcp_join_routes == []
    assert default.mcp_join_max_left_rows == 2000
    assert default.mcp_join_batch_size == 200
    assert default.mcp_join_max_work_bytes == 8_000_000
    assert default.mcp_join_max_result_bytes == 2_000_000
    assert default.mcp_join_timeout_seconds == 30
    assert default.mcp_join_max_concurrent == 2
    enabled = make(mcp_join_enabled=True, mcp_join_routes=[route])
    assert enabled.mcp_join_routes[0]["token_bindings"] == [
        {"token_id": 42, "route_subject_id": "rs_42"}
    ]
    # JSON environment string is accepted as well.
    as_json = make(mcp_join_enabled=True, mcp_join_routes=json.dumps([route]))
    assert as_json.mcp_join_routes == [route]

    for overrides in (
        {"mcp_join_enabled": True},  # empty routes
        {"mcp_join_enabled": True, "mcp_join_routes": [route], "mcp_join_max_left_rows": 0},
        {"mcp_join_enabled": True, "mcp_join_routes": [route], "mcp_join_batch_size": 0},
        {"mcp_join_enabled": True, "mcp_join_routes": [route], "mcp_join_max_work_bytes": -1},
        {"mcp_join_enabled": True, "mcp_join_routes": [route], "mcp_join_max_result_bytes": 0},
        {"mcp_join_enabled": True, "mcp_join_routes": [route], "mcp_join_timeout_seconds": 0},
        {"mcp_join_enabled": True, "mcp_join_routes": [route], "mcp_join_timeout_seconds": float("nan")},
        {"mcp_join_enabled": True, "mcp_join_routes": [route], "mcp_join_timeout_seconds": float("inf")},
        {"mcp_join_enabled": True, "mcp_join_routes": [route], "mcp_join_max_concurrent": 0},
        {"mcp_join_enabled": True, "mcp_join_routes": [route], "mcp_join_batch_size": 2001},
    ):
        with pytest.raises((ConfigError, ValidationError)):
            make(**overrides)
    legacy = {
        "token_ids": [42],
        "left": route["left"],
        "right": route["right"],
    }
    for bad_routes in (
        "not-json",
        [legacy],
        [{"token_bindings": [], "left": route["left"], "right": route["right"]}],
        [dict(route, token_bindings=[{"token_id": 42, "route_subject_id": "rs"}], left=dict(route["left"], table="*"))],
        [dict(route, left=dict(route["left"], key="user_id"), right=dict(route["right"], key="id; DROP"))],
        [dict(route, extra=1)],
        [dict(route, token_bindings=[{"token_id": 42, "route_subject_id": "rs_a"}, {"token_id": 42, "route_subject_id": "rs_b"}])],
        [dict(route, token_bindings=[{"token_id": 42}])],
        [dict(route, right=dict(route["right"], port=70000))],
        [dict(route, left=dict(route["left"], host="orders.internal"))],
        [dict(route, left=dict(route["left"], port=3306))],
        [dict(route, left=dict(route["left"], datasource_id=23))],  # same datasource
        [dict(route, left=dict(route["left"], key="user_id"), right=dict(route["right"], key="id; DROP"))],
    ):
        with pytest.raises((ConfigError, ValidationError)):
            make(mcp_join_enabled=True, mcp_join_routes=bad_routes)

    # Dedicated limits are still enforced when general MCP limits are 0; otherwise min wins.
    limits = effective_join_limits(enabled)
    assert limits.max_left_rows == 2000 and limits.timeout_seconds == 30
    capped = effective_join_limits(
        enabled.model_copy(
            update={
                "mcp_result_max_rows": 100,
                "mcp_result_max_bytes": 500,
                "mcp_query_timeout_seconds": 5,
            }
        )
    )
    assert capped.max_left_rows == 100 and capped.max_result_bytes == 500 and capped.timeout_seconds == 5
    unbounded = effective_join_limits(
        enabled.model_copy(
            update={
                "mcp_result_max_rows": 0,
                "mcp_result_max_bytes": 0,
                "mcp_query_timeout_seconds": 0,
            }
        )
    )
    assert unbounded.max_left_rows == 2000 and unbounded.max_result_bytes == 2_000_000 and unbounded.timeout_seconds == 30


async def test_join_tool_registration_bilingual_and_strict_arguments(join_env):
    from app.metrics import Metrics
    from app.mcp.limits import McpLimiter
    from app.mcp.server import build_mcp
    from app.security.principal import current_principal

    services = join_env["services"]
    services.mcp_limiter = McpLimiter(10, 10, 0)
    services.settings.mcp_language = "zh"
    metrics = Metrics(services)
    zh_mcp = build_mcp(services, metrics)
    zh_tools = {tool.name: tool.description for tool in zh_mcp._tool_manager.list_tools()}
    assert set(zh_tools) == {
        "list_datasources",
        "describe_datasource",
        "search_objects",
        "execute_sql",
        "issue_export_credential",
        "join_query",
    }
    assert "跨实例" in zh_tools["join_query"]
    services.settings.mcp_language = "en"
    en_mcp = build_mcp(services, metrics)
    en_tools = {tool.name: tool.description for tool in en_mcp._tool_manager.list_tools()}
    assert len(en_tools) == 6
    assert "Cross-instance" in en_tools["join_query"]
    for server, personal, visible in ((zh_mcp, "个人", "可见"), (en_mcp, "personal", "visible")):
        assert personal in server.instructions.lower()
        assert personal in server._tool_manager.get_tool("join_query").description.lower()
        assert "join_query" in server.instructions
        schema = next(t.inputSchema for t in await server.list_tools() if t.name == "join_query")
        assert schema["required"] == ["left", "right", "join"]
        assert schema["additionalProperties"] is False
        fields = schema["properties"]
        assert all(not obj["additionalProperties"] for obj in fields.values())
        assert fields["left"]["required"] == ["datasource", "sql"]
        assert fields["right"]["properties"]["columns"]["maxItems"] == 32
        keys = fields["join"]["properties"]
        assert keys["type"]["enum"] == ["left", "inner"]
        assert "BIGINT" in keys["left_key"]["description"]
        assert visible in keys["right_key"]["description"]
    assert not any("一" <= ch <= "鿿" for ch in en_tools["join_query"])

    token = current_principal.set(join_env["principal"])
    try:
        # Unknown top-level argument (unmask/export/batch/custom right SQL) fails cleanly.
        with pytest.raises(ToolError) as exc_info:
            await en_mcp._tool_manager.call_tool(
                "join_query",
                {
                    "left": {"datasource": "orders-ro", "sql": "SELECT id FROM orders"},
                    "right": {"datasource": "members-ro", "table": "members", "columns": ["tier"]},
                    "join": {"type": "left", "left_key": "user_id", "right_key": "id"},
                    "unmask": True,
                },
            )
        text = str(exc_info.value)
        payload = json.loads(text[text.index("{"): text.rindex("}") + 1])
        assert payload["error"]["code"] == "INVALID_ARGUMENT"

        result = await en_mcp._tool_manager.call_tool(
            "join_query",
            {
                "left": {"datasource": "orders-ro", "sql": "SELECT id FROM orders"},
                "right": {
                    "datasource": "members-ro",
                    "table": "members",
                    "columns": ["tier", "phone"],
                },
                "join": {"type": "left", "left_key": "user_id", "right_key": "id"},
            },
        )
        assert result["row_count"] == 4
        # Admission releases both the MCP slot and the join slot.
        assert services.mcp_limiter.active == 0
        assert services.join_limiter.active == 0
    finally:
        current_principal.reset(token)
    body = metrics.render().decode()
    assert 'baseward_mcp_tool_calls_total{outcome="ok",tool="join_query"} 1.0' in body
    assert 'baseward_mcp_join_rows_count{side="left"} 1.0' in body
    assert 'baseward_mcp_join_rows_count{side="right"} 1.0' in body
    assert 'baseward_mcp_join_distinct_keys_count' in body
    assert 'baseward_mcp_join_batches_count' in body
    assert 'baseward_mcp_join_requests_total{result="success"} 1.0' in body
    assert 'baseward_mcp_join_failures_total{code="INVALID_ARGUMENT",stage="preflight"} 1.0' in body
    # Metrics labels never contain dynamic SQL, request ids, users or key values.
    label_parts = [
        line.split("}")[0]
        for line in body.splitlines()
        if line and not line.startswith("#") and "{" in line
    ]
    assert label_parts
    for labels in label_parts:
        for forbidden in ("orders-ro", "members-ro", "SELECT", "501"):
            assert forbidden not in labels, (forbidden, labels)


async def test_join_limiter_global_and_per_token_and_release(join_env):
    from app.mcp.limits import JoinLimiter, McpLimiter
    from app.mcp.server import build_mcp
    from app.metrics import Metrics
    from app.security.principal import current_principal

    services = join_env["services"]
    services.mcp_limiter = McpLimiter(10, 10, 0)
    services.join_limiter = JoinLimiter(1, 1)
    metrics = Metrics(services)
    mcp = build_mcp(services, metrics)
    # Hold the single global join slot for another token.
    assert services.join_limiter.try_acquire(999999) is None
    token = current_principal.set(join_env["principal"])
    try:
        with pytest.raises(ToolError) as exc_info:
            await mcp._tool_manager.call_tool(
                "join_query",
                {
                    "left": {"datasource": "orders-ro", "sql": "SELECT id FROM orders"},
                    "right": {
                        "datasource": "members-ro",
                        "table": "members",
                        "columns": ["tier", "phone"],
                    },
                    "join": {"type": "left", "left_key": "user_id", "right_key": "id"},
                },
            )
        payload = error_payload(exc_info.value)
        assert payload["error"]["code"] == "TOO_MANY_CONCURRENT"
        # Rejected join did not leak the outer MCP admission slot.
        assert services.mcp_limiter.active == 0
        assert join_env["left_engine"].left_calls == []
    finally:
        current_principal.reset(token)
    services.join_limiter.release(999999)
    body = metrics.render().decode()
    assert 'baseward_mcp_tool_calls_total{outcome="throttled",tool="join_query"} 1.0' in body

    # Per-token cap of one: a second concurrent join for the same token is rejected.
    services.join_limiter = JoinLimiter(4, 1)
    assert services.join_limiter.try_acquire(join_env["token"].id) is None
    token = current_principal.set(join_env["principal"])
    try:
        with pytest.raises(ToolError) as exc_info:
            await mcp._tool_manager.call_tool(
                "join_query",
                {
                    "left": {"datasource": "orders-ro", "sql": "SELECT id FROM orders"},
                    "right": {
                        "datasource": "members-ro",
                        "table": "members",
                        "columns": ["tier", "phone"],
                    },
                    "join": {"type": "left", "left_key": "user_id", "right_key": "id"},
                },
            )
        assert error_payload(exc_info.value)["error"]["code"] == "TOO_MANY_CONCURRENT"
        assert "one" in error_payload(exc_info.value)["error"]["message"].lower() or "上限" in error_payload(exc_info.value)["error"]["message"]
    finally:
        current_principal.reset(token)
        services.join_limiter.release(join_env["token"].id)


async def test_join_hidden_key_without_scope_is_denied_before_upstream(join_env):
    left_id = join_env["left_ds"].id
    right_id = join_env["right_ds"].id
    # Table/columns on both sides, but only id on the left (the hidden user_id key is not granted).
    scope = build_scope(
        [left_id, right_id],
        [
            TableRef(left_id, "trade", "orders"),
            TableRef(right_id, "crm", "members"),
        ],
        [
            ColumnRef(left_id, "trade", "orders", "id"),
            ColumnRef(left_id, "trade", "orders", "status"),
            ColumnRef(right_id, "crm", "members", "id"),
            ColumnRef(right_id, "crm", "members", "tier"),
            ColumnRef(right_id, "crm", "members", "phone"),
        ],
    )
    principal = Principal(
        user_name="tester",
        token_id=join_env["token"].id,
        token_prefix="gw_test",
        scope=scope,
        scope_version=0,
        route_subject_id=join_env["token"].route_subject_id,
    )
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env, principal=principal, left={
            "datasource": "orders-ro",
            "database": "trade",
            "sql": "SELECT id FROM orders WHERE status = 'failed'",
        })
    assert error_payload(exc_info.value)["error"]["code"] == "FIELD_DENIED"
    assert join_env["left_engine"].calls == []
    assert join_env["right_engine"].calls == []


async def test_join_unbounded_column_width_rejected_before_left_read(join_env):
    join_env["right_engine"].tables[("crm", "members")]["columns"][1].update(
        {"data_type": "longtext", "column_type": "longtext"}
    )
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env)
    assert error_payload(exc_info.value)["error"]["code"] == "JOIN_LIMIT_EXCEEDED"
    assert join_env["left_engine"].left_calls == []


async def test_join_same_column_name_uses_per_side_rules(join_env):
    # Both sides expose a column named "note"/"tier"; different rules apply per source/position.
    join_env["right_engine"].tables[("crm", "members")]["columns"][2]["name"] = "note"
    join_env["right_engine"].right_key_index = 2
    async with join_env["services"].session_factory() as session:
        session.add(
            MaskingRule(
                datasource_id=join_env["right_ds"].id,
                database_name="crm",
                table_name="members",
                column_name="note",
                strategy="null",
                mask_pattern=None,
                created_at=utcnow(),
                updated_at=utcnow(),
            )
        )
        await session.commit()
    left = {
        "datasource": "orders-ro",
        "database": "trade",
        "sql": "SELECT id, note FROM orders ORDER BY id",
    }
    right = {
        "datasource": "members-ro",
        "database": "crm",
        "table": "members",
        "columns": ["tier", "note"],
    }
    join_env["left_engine"].left_rows = [(501, "left-secret", 7)]
    join_env["right_engine"].right_rows = [("gold", "right-secret", 7)]
    result = await _call(join_env, left=left, right=right)
    assert result["columns"] == ["left.id", "left.note", "right.tier", "right.note"]
    assert result["rows"] == [[501, "left-secret", "gold", None]]
    assert result["masked_columns"] == ["right.note"]


async def test_join_cancellation_marks_interrupted_and_allows_followup(join_env):
    join_env["settings"].mcp_join_batch_size = 1
    join_env["right_engine"].fail_on_right_call = {1: "cancel"}
    with pytest.raises(asyncio.CancelledError):
        await _call(join_env)
    assert join_env["right_engine"].invalidated >= 1
    rows, total = await join_env["services"].audit.query({"tool": "join_query"})
    assert total == 1 and rows[0].status == "interrupted"
    legs = await join_env["services"].audit.join_legs(rows[0].request_id)
    assert legs[0].status == "success"
    assert legs[1].status == "interrupted"
    assert legs[1].batch_count == 0
    assert legs[1].attempted_batch_count == 1
    # Next normal call succeeds because resources were released.
    join_env["right_engine"].fail_on_right_call = {}
    result = await _call(join_env)
    assert result["row_count"] == 4


async def test_join_metadata_timeout_returns_query_timeout_and_no_business_read(join_env):
    join_env["left_engine"].timeout_metadata = True
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env)
    error = error_payload(exc_info.value)["error"]
    assert error["code"] == "QUERY_TIMEOUT"
    assert join_env["left_engine"].left_calls == []
    main = await join_env["services"].audit.get(error["request_id"])
    assert main is not None and main.status == "error"
    legs = await join_env["services"].audit.join_legs(error["request_id"])
    assert legs and all(leg.failed_stage == "metadata" for leg in legs)


async def test_join_print_audit_detail_and_report_summary(join_env):
    result = await _call(join_env)
    # Admin detail context: the audit service exposes both legs for the main request.
    legs = await join_env["services"].audit.join_legs(result["request_id"])
    assert [leg.side for leg in legs] == ["left", "right"]
    # Report digest: join main counts once; sensitive tables are detected on both legs.
    from app.aireport.analyzer import collect_report_data
    from app.clock import utcnow
    from datetime import timedelta

    now = utcnow()
    payload = await collect_report_data(
        join_env["services"].session_factory,
        now - timedelta(minutes=5),
        now + timedelta(minutes=5),
    )
    assert payload["totals"]["events"] == 1
    assert payload["totals"]["by_tool"]["join_query"] == 1
    # Right members.phone matches an auto rule? auto rules are not in masking_rule; add manual
    # sensitive rules on both sides to verify both-side identification and once-only event count.
    async with join_env["services"].session_factory() as session:
        for ds_id, db, table, col in (
            (join_env["left_ds"].id, "trade", "orders", "status"),
            (join_env["right_ds"].id, "crm", "members", "phone"),
        ):
            session.add(
                MaskingRule(
                    datasource_id=ds_id,
                    database_name=db,
                    table_name=table,
                    column_name=col,
                    strategy="mask",
                    mask_pattern="generic",
                    created_at=utcnow(),
                    updated_at=utcnow(),
                )
            )
        await session.commit()
    payload2 = await collect_report_data(
        join_env["services"].session_factory,
        now - timedelta(minutes=5),
        now + timedelta(minutes=5),
    )
    sensitive = payload2["risk"]["sensitive_tables"]
    assert sensitive["hit_events"] == 1
    labels = {item["table"] for item in sensitive["top_tables"]}
    assert "orders-ro: trade.orders" in labels
    assert "members-ro: crm.members" in labels
    assert payload2["totals"]["events"] == 1
    top_ds = {item["datasource"]: item["count"] for item in payload2["top_datasources"]}
    assert top_ds.get("orders-ro") == 1 and top_ds.get("members-ro") == 1


async def test_join_driver_failure_never_leaks_key_values(join_env):
    join_env["settings"].mcp_join_batch_size = 1
    join_env["right_engine"].fail_on_right_call = {1: "error"}
    with pytest.raises(ToolError) as exc_info:
        await _call(join_env)
    text = str(exc_info.value)
    error = error_payload(exc_info.value)["error"]
    assert error["code"] in {"DB_ERROR", "DB_UNAVAILABLE"}
    assert "secret" not in text and "driver args" not in text
    main = await join_env["services"].audit.get(error["request_id"])
    assert main is not None and main.status == "error"
    assert "secret" not in (main.error_message or "") and "driver args" not in (main.error_message or "")
    legs = await join_env["services"].audit.join_legs(error["request_id"])
    assert legs[1].status == "error" and legs[1].failed_stage == "right_read"
    # Only the first batch was attempted; later batches stopped.
    assert len(join_env["right_engine"].right_calls) == 1
