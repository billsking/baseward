"""Dual-side planning for the cross-instance join query MCP tool.

This module owns the strict request/AST subset, directional route matching, upstream metadata
verification, key/type/unique-index checks, masking plans, and the immutable bilateral plan.
It never executes a business table SELECT; callers commit the audit intent first and then run
``app.query.join``. Any rejection here happens before business row reads.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any

from sqlglot import exp

from app.datasources import databases
from app.datasources.pool import DataSourcePool
from app.i18n import t
from app.masking import engine as masking
from app.masking.rules import STRATEGY_OFF, ManualRule, detect_auto
from app.policy import scope as scope_policy
from app.query import pipeline as query_pipeline
from app.sanitize import map_db_error

logger = logging.getLogger(__name__)

MAX_COLUMNS = 32
MAX_SQL_BYTES = 16 * 1024
MAX_IN_ITEMS = 200
MAX_ROW_WIDTH_BYTES = 64 * 1024
MAX_IDENTIFIER_LENGTH = 64

LEFT = "left"
RIGHT = "right"
SIDES = (LEFT, RIGHT)

# Fixed stage names used by audit legs and bounded metrics labels.
STAGE_PREFLIGHT = "preflight"
STAGE_INTENT = "intent"
STAGE_METADATA = "metadata"
STAGE_PLAN = "plan"
STAGE_LEFT_READ = "left_read"
STAGE_RIGHT_READ = "right_read"
STAGE_MERGE = "merge"
STAGE_FINALIZE = "finalize"

JOIN_TYPES = frozenset({"left", "inner"})

_BAD_IDENTIFIER_CHARS = frozenset(
    "\"'`.;,()*/%#\\ \t\r\n" + "".join(chr(code) for code in range(32)) + chr(127)
)

_ALLOWED_AST_NODES = (
    exp.Select,
    exp.Column,
    exp.Identifier,
    exp.Table,
    exp.From,
    exp.Where,
    exp.Order,
    exp.Ordered,
    exp.Paren,
    exp.And,
    exp.Or,
    exp.EQ,
    exp.NEQ,
    exp.LT,
    exp.LTE,
    exp.GT,
    exp.GTE,
    exp.Is,
    exp.Not,
    exp.In,
    exp.Literal,
    exp.Boolean,
    exp.Neg,
    exp.Null,
)

_COMPARISONS = (exp.EQ, exp.NEQ, exp.LT, exp.LTE, exp.GT, exp.GTE)

# Projected columns of these types have no practical bound; the first release rejects them.
UNBOUNDED_COLUMN_TYPES = frozenset(
    {
        "tinytext",
        "text",
        "mediumtext",
        "longtext",
        "tinyblob",
        "blob",
        "mediumblob",
        "longblob",
        "json",
        "geometry",
        "point",
        "linestring",
        "polygon",
        "multipoint",
        "multilinestring",
        "multipolygon",
        "geometrycollection",
        "vector",
    }
)

_FIXED_TYPE_BYTES = {
    "tinyint": 1,
    "smallint": 2,
    "mediumint": 3,
    "int": 4,
    "integer": 4,
    "bigint": 8,
    "float": 4,
    "double": 8,
    "real": 8,
    "date": 3,
    "time": 8,
    "datetime": 8,
    "timestamp": 4,
    "year": 1,
    "bit": 8,
}

_WORD_RE = re.compile(r"^[\w$]+$", re.UNICODE)


class JoinError(Exception):
    """Join-path failure with a whitelisted code/message and the stage that failed."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        stage: str = STAGE_PREFLIGHT,
        status: str = "denied",
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.stage = stage
        self.status = status


def invalid(message_key: str, *, code: str = "INVALID_ARGUMENT", stage: str = STAGE_PREFLIGHT, **params: Any) -> JoinError:
    return JoinError(code, t(message_key, **params), stage=stage, status="denied")


@dataclass(frozen=True)
class JoinRequest:
    left_datasource: str
    left_database: str | None
    left_sql: str
    right_datasource: str
    right_database: str | None
    right_table: str
    right_columns: tuple[str, ...]
    join_type: str
    left_key: str
    right_key: str


@dataclass(frozen=True)
class LeftShape:
    ast: exp.Select
    table: str
    table_database: str | None
    projections: tuple[str, ...]
    referenced_columns: tuple[str, ...]
    where_columns: tuple[str, ...]
    order_columns: tuple[str, ...]


@dataclass(frozen=True)
class ColumnMeta:
    name: str
    data_type: str
    column_type: str
    nullable: bool
    extra: str = ""
    char_max_length: int | None = None
    char_octet_length: int | None = None
    numeric_precision: int | None = None
    numeric_scale: int | None = None
    datetime_precision: int | None = None

    @property
    def lowered(self) -> str:
        return self.name.lower()

    @property
    def signed(self) -> bool:
        text = (self.column_type or "").lower()
        if "unsigned" in text or "zerofill" in text:
            return False
        return True

    @property
    def key_type(self) -> tuple[str, bool] | None:
        base = (self.data_type or "").strip().lower()
        if base == "integer":
            base = "int"
        if base not in {"int", "bigint"}:
            return None
        declaration = (self.column_type or "").strip().lower()
        match = re.fullmatch(r"(int|integer|bigint)(?:\(\d+\))?(?: unsigned)?(?: zerofill)?", declaration)
        if not match or ("int" if match[1] == "integer" else match[1]) != base:
            return None
        return base, self.signed


@dataclass(frozen=True)
class TableMeta:
    database: str
    table: str
    columns: tuple[ColumnMeta, ...]
    indexes: tuple[tuple[Any, ...], ...] = ()

    def column(self, name: str) -> ColumnMeta | None:
        lowered = name.lower()
        for column in self.columns:
            if column.lowered == lowered:
                return column
        return None


@dataclass(frozen=True)
class JoinSidePlan:
    side: str
    datasource_id: int
    datasource_name: str
    host: str
    port: int
    connection_signature: str
    database: str
    table: str
    key_column: str
    visible_columns: tuple[str, ...]
    hidden_key: bool
    internal_columns: tuple[str, ...]
    key_index: int
    masked_flags: tuple[bool, ...]
    mask_plan: masking.MaskPlan
    rules: tuple[ManualRule, ...]
    estimated_row_bytes: int
    sql_template: str
    # Left: final SELECT including hidden key and gateway LIMIT. Right: SELECT + WHERE prefix.
    query_sql: str
    columns_sql: tuple[str, ...]  # quoted identifiers for right-side SELECT
    parameters: dict[str, str] = field(default_factory=dict, repr=False)
    quoted_table: str = ""
    quoted_key: str = ""


@dataclass(frozen=True)
class JoinPlan:
    request_id: str
    join_type: str
    left: JoinSidePlan
    right: JoinSidePlan
    limits: "JoinLimits"


@dataclass(frozen=True)
class JoinLimits:
    max_left_rows: int
    batch_size: int
    max_work_bytes: int
    max_result_bytes: int
    timeout_seconds: float
    max_concurrent: int


@dataclass(frozen=True)
class JoinPreflight:
    request: JoinRequest
    left_datasource: Any
    right_datasource: Any
    left_database: str
    right_database: str
    left_shape: LeftShape
    exposed_left: frozenset[str]
    exposed_right: frozenset[str]
    route: dict[str, Any]
    limits: JoinLimits


def effective_join_limits(settings: Any) -> JoinLimits:
    """Cap dedicated join limits with any non-zero general MCP limits."""
    max_rows = int(settings.mcp_join_max_left_rows)
    if int(getattr(settings, "mcp_result_max_rows", 0) or 0) > 0:
        max_rows = min(max_rows, int(settings.mcp_result_max_rows))
    max_result_bytes = int(settings.mcp_join_max_result_bytes)
    if int(getattr(settings, "mcp_result_max_bytes", 0) or 0) > 0:
        max_result_bytes = min(max_result_bytes, int(settings.mcp_result_max_bytes))
    timeout = float(settings.mcp_join_timeout_seconds)
    general_timeout = float(getattr(settings, "mcp_query_timeout_seconds", 0) or 0)
    if general_timeout > 0:
        timeout = min(timeout, general_timeout)
    return JoinLimits(
        max_left_rows=max_rows,
        batch_size=int(settings.mcp_join_batch_size),
        max_work_bytes=int(settings.mcp_join_max_work_bytes),
        max_result_bytes=max_result_bytes,
        timeout_seconds=timeout,
        max_concurrent=int(settings.mcp_join_max_concurrent),
    )


def _required_dict(value: object, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise invalid("error.join.invalid_argument")
    return value


def _check_fields(value: dict[str, Any], allowed: set[str], *, required: set[str] | None = None) -> None:
    if not set(value) <= allowed:
        raise invalid("error.join.invalid_argument")
    if required and not required <= set(value):
        raise invalid("error.join.invalid_argument")


def _text(value: object, *, max_len: int, allow_blank: bool = False) -> str:
    if not isinstance(value, str):
        raise invalid("error.join.invalid_argument")
    if not allow_blank and not value.strip():
        raise invalid("error.join.invalid_argument")
    if len(value) > max_len or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise invalid("error.join.invalid_argument")
    return value


def _identifier(value: object) -> str:
    if not isinstance(value, str):
        raise invalid("error.join.identifier_invalid")
    if not value or len(value) > MAX_IDENTIFIER_LENGTH:
        raise invalid("error.join.identifier_invalid")
    if value != value.strip() or any(ch in _BAD_IDENTIFIER_CHARS for ch in value):
        raise invalid("error.join.identifier_invalid")
    if not _WORD_RE.match(value):
        raise invalid("error.join.identifier_invalid")
    return value


def parse_join_request(left: object, right: object, join: object) -> JoinRequest:
    """Validate the strict three-object request contract before any datasource access."""
    left_obj = _required_dict(left, LEFT)
    right_obj = _required_dict(right, RIGHT)
    join_obj = _required_dict(join, "join")
    _check_fields(left_obj, {"datasource", "database", "sql"}, required={"datasource", "sql"})
    _check_fields(
        right_obj,
        {"datasource", "database", "table", "columns"},
        required={"datasource", "table", "columns"},
    )
    _check_fields(join_obj, {"type", "left_key", "right_key"}, required={"type", "left_key", "right_key"})

    left_datasource = _text(left_obj["datasource"], max_len=255).strip()
    right_datasource = _text(right_obj["datasource"], max_len=255).strip()
    left_database = left_obj.get("database")
    right_database = right_obj.get("database")
    if left_database is not None:
        if not isinstance(left_database, str) or len(left_database) > 128 or "\x00" in left_database:
            raise invalid("error.join.invalid_argument")
        left_database = left_database.strip() or None
    if right_database is not None:
        if not isinstance(right_database, str) or len(right_database) > 128 or "\x00" in right_database:
            raise invalid("error.join.invalid_argument")
        right_database = right_database.strip() or None

    sql = left_obj["sql"]
    if not isinstance(sql, str) or not sql.strip() or chr(0) in sql:
        raise invalid("error.join.invalid_argument")
    if len(sql.encode("utf-8")) > MAX_SQL_BYTES:
        raise JoinError(
            "INVALID_ARGUMENT",
            t("error.join.sql_too_long"),
            stage=STAGE_PREFLIGHT,
            status="denied",
        )
    if _contains_comment(sql):
        raise invalid("error.join.unsupported_sql")

    right_table = _identifier(right_obj["table"])
    raw_columns = right_obj["columns"]
    if not isinstance(raw_columns, list) or not raw_columns:
        raise invalid("error.join.invalid_argument")
    if len(raw_columns) > MAX_COLUMNS:
        raise invalid("error.join.invalid_argument")
    columns: list[str] = []
    seen: set[str] = set()
    for raw in raw_columns:
        name = _identifier(raw)
        lowered = name.lower()
        if lowered in seen:
            raise invalid("error.join.invalid_argument")
        seen.add(lowered)
        columns.append(name)

    join_type_raw = join_obj["type"]
    if not isinstance(join_type_raw, str):
        raise invalid("error.join.invalid_argument")
    join_type = join_type_raw.strip().lower()
    if join_type not in JOIN_TYPES:
        raise invalid("error.join.invalid_argument")
    left_key = _identifier(join_obj["left_key"])
    right_key = _identifier(join_obj["right_key"])
    return JoinRequest(
        left_datasource=left_datasource,
        left_database=left_database,
        left_sql=sql,
        right_datasource=right_datasource,
        right_database=right_database,
        right_table=right_table,
        right_columns=tuple(columns),
        join_type=join_type,
        left_key=left_key,
        right_key=right_key,
    )


def _contains_comment(sql: str) -> bool:
    """Reject optimizer hints and ordinary comments outside quoted strings/identifiers."""
    quote: str | None = None
    index = 0
    length = len(sql)
    while index < length:
        char = sql[index]
        if quote is not None:
            if char == "\\" and quote != "`":
                index += 2
                continue
            if char == quote:
                if index + 1 < length and sql[index + 1] == quote:
                    index += 2
                    continue
                quote = None
            index += 1
            continue
        if char in ("'", '"', "`"):
            quote = char
            index += 1
            continue
        if char == "#":
            return True
        if char == "/" and index + 1 < length and sql[index + 1] == "*":
            return True
        if char == "-" and index + 1 < length and sql[index + 1] == "-":
            return True
        index += 1
    return False


def _is_literal(node: exp.Expression | None) -> bool:
    if isinstance(node, (exp.Literal, exp.Boolean)):
        return True
    if isinstance(node, exp.Neg):
        return isinstance(node.this, exp.Literal) and not node.this.is_string
    return False


def _is_plain_column(node: exp.Expression | None) -> bool:
    if not isinstance(node, exp.Column):
        return False
    if isinstance(node.this, exp.Star):
        return False
    if not isinstance(node.this, exp.Identifier):
        return False
    if node.args.get("db") or node.args.get("catalog"):
        return False
    table = node.table or ""
    if table and not _WORD_RE.match(table):
        return False
    return True


def _column_name(node: exp.Column, table: str) -> str:
    name = node.name or ""
    if not name:
        raise invalid("error.join.unsupported_sql")
    qualifier = (node.table or "").strip()
    if qualifier and qualifier.lower() != table.lower():
        raise invalid("error.join.unsupported_sql")
    return name


def _validate_condition(node: exp.Expression | None, table: str, columns: list[str]) -> None:
    if node is None:
        raise invalid("error.join.unsupported_sql")
    if isinstance(node, exp.Paren):
        _validate_condition(node.this, table, columns)
        return
    if isinstance(node, (exp.And, exp.Or)):
        _validate_condition(node.this, table, columns)
        _validate_condition(node.expression, table, columns)
        return
    if isinstance(node, exp.Not):
        inner = node.this
        if isinstance(inner, exp.Is) and isinstance(inner.expression, exp.Null):
            if not _is_plain_column(inner.this):
                raise invalid("error.join.unsupported_sql")
            columns.append(_column_name(inner.this, table))
            return
        raise invalid("error.join.unsupported_sql")
    if isinstance(node, exp.Is):
        if not isinstance(node.expression, exp.Null) or not _is_plain_column(node.this):
            raise invalid("error.join.unsupported_sql")
        columns.append(_column_name(node.this, table))
        return
    if isinstance(node, exp.In):
        if not _is_plain_column(node.this):
            raise invalid("error.join.unsupported_sql")
        if node.args.get("query") is not None or node.args.get("unnest") is not None:
            raise invalid("error.join.unsupported_sql")
        expressions = node.expressions or []
        if not expressions or len(expressions) > MAX_IN_ITEMS:
            raise invalid("error.join.unsupported_sql")
        if any(not _is_literal(item) for item in expressions):
            raise invalid("error.join.unsupported_sql")
        columns.append(_column_name(node.this, table))
        return
    if isinstance(node, _COMPARISONS):
        left, right = node.this, node.expression
        if _is_plain_column(left) and _is_literal(right):
            columns.append(_column_name(left, table))
            return
        if _is_plain_column(right) and _is_literal(left):
            columns.append(_column_name(right, table))
            return
        raise invalid("error.join.unsupported_sql")
    raise invalid("error.join.unsupported_sql")


def analyze_left_select(sql: str, ast: exp.Expression | None) -> LeftShape:
    """Validate the strict single-table SELECT subset and collect physical columns."""
    if _contains_comment(sql):
        raise invalid("error.join.unsupported_sql")
    if not isinstance(ast, exp.Select):
        raise invalid("error.join.unsupported_sql")
    for node in ast.walk():
        if not isinstance(node, _ALLOWED_AST_NODES):
            raise invalid("error.join.unsupported_sql")
    for forbidden in ("distinct", "hint", "with_", "joins", "group", "having", "qualify",
                      "windows", "laterals", "limit", "offset", "locks", "into", "sample",
                      "prewhere", "operation_modifiers", "exclude"):
        value = ast.args.get(forbidden)
        if value not in (None, False, (), []):
            raise invalid("error.join.unsupported_sql")
    from_ = ast.args.get("from_")
    if not isinstance(from_, exp.From) or not isinstance(from_.this, exp.Table):
        raise invalid("error.join.unsupported_sql")
    table_node = from_.this
    if not isinstance(table_node.this, exp.Identifier):
        raise invalid("error.join.unsupported_sql")
    if table_node.args.get("alias") is not None or table_node.args.get("joins"):
        raise invalid("error.join.unsupported_sql")
    if table_node.catalog or table_node.args.get("db") is not None and not isinstance(table_node.args.get("db"), exp.Identifier):
        raise invalid("error.join.unsupported_sql")
    table = table_node.name
    if not table:
        raise invalid("error.join.unsupported_sql")
    table_database = table_node.db or None
    if table_database is not None and not isinstance(table_node.args.get("db"), exp.Identifier):
        raise invalid("error.join.unsupported_sql")

    projections = ast.expressions or []
    if not projections or len(projections) > MAX_COLUMNS:
        raise invalid("error.join.invalid_argument")
    projection_names: list[str] = []
    seen: set[str] = set()
    for projection in projections:
        if not _is_plain_column(projection):
            raise invalid("error.join.unsupported_sql")
        name = _column_name(projection, table)
        lowered = name.lower()
        if lowered in seen:
            raise invalid("error.join.unsupported_sql")
        seen.add(lowered)
        projection_names.append(name)

    where = ast.args.get("where")
    where_columns: list[str] = []
    if where is not None:
        if not isinstance(where, exp.Where):
            raise invalid("error.join.unsupported_sql")
        _validate_condition(where.this, table, where_columns)

    order = ast.args.get("order")
    order_columns: list[str] = []
    if order is not None:
        if not isinstance(order, exp.Order):
            raise invalid("error.join.unsupported_sql")
        ordered = order.expressions or []
        if not ordered:
            raise invalid("error.join.unsupported_sql")
        for item in ordered:
            if not isinstance(item, exp.Ordered) or not _is_plain_column(item.this):
                raise invalid("error.join.unsupported_sql")
            if item.args.get("with_fill") is not None:
                raise invalid("error.join.unsupported_sql")
            order_columns.append(_column_name(item.this, table))

    referenced: list[str] = []
    seen_ref: set[str] = set()
    for name in (*projection_names, *where_columns, *order_columns):
        lowered = name.lower()
        if lowered not in seen_ref:
            seen_ref.add(lowered)
            referenced.append(name)
    return LeftShape(
        ast=ast,
        table=table,
        table_database=table_database,
        projections=tuple(projection_names),
        referenced_columns=tuple(referenced),
        where_columns=tuple(where_columns),
        order_columns=tuple(order_columns),
    )


def _route_binds_token(route: dict[str, Any], token_id: int, route_subject_id: str) -> bool:
    """Require an explicit (token id, non-reusable subject) binding; legacy token_ids never match."""
    if not route_subject_id:
        return False
    bindings = route.get("token_bindings")
    if not isinstance(bindings, (list, tuple)):
        return False
    for binding in bindings:
        if not isinstance(binding, dict):
            continue
        if binding.get("token_id") == token_id and binding.get("route_subject_id") == route_subject_id:
            return True
    return False


def _same_key(configured: Any, requested: str) -> bool:
    """Route key matching is case-insensitive; SQL still quotes the verified metadata name."""
    if not isinstance(configured, str) or not isinstance(requested, str):
        return False
    return configured.lower() == requested.lower()


def match_join_route(
    routes: list[dict[str, Any]],
    *,
    token_id: int,
    route_subject_id: str = "",
    left_datasource_id: int,
    left_host: str | None = None,
    left_port: int | None = None,
    left_database: str,
    left_table: str,
    left_key: str,
    right_datasource_id: int,
    right_database: str,
    right_table: str,
    right_key: str,
    right_host: str,
    right_port: int,
) -> dict[str, Any] | None:
    """Directional exact route match; the right target host/port must match the configured route."""
    for route in routes:
        if not _route_binds_token(route, token_id, route_subject_id):
            continue
        left = route.get("left", {})
        right = route.get("right", {})
        if (
            left.get("datasource_id") == left_datasource_id
            and ("host" not in left or (left["host"], left["port"]) == (left_host, left_port))
            and left.get("database") == left_database
            and left.get("table") == left_table
            and _same_key(left.get("key"), left_key)
            and right.get("datasource_id") == right_datasource_id
            and right.get("database") == right_database
            and right.get("table") == right_table
            and _same_key(right.get("key"), right_key)
            and right.get("host") == right_host
            and int(right.get("port", -1)) == int(right_port)
        ):
            return route
    return None


async def _check_scope_side(
    scope,
    *,
    datasource_id: int,
    datasource_name: str,
    database: str,
    table: str,
    columns: list[str],
    exposed: frozenset[str],
) -> None:
    if database not in exposed:
        raise invalid("error.query.database_not_exposed", code="DATABASE_NOT_EXPOSED", database=database, datasource=datasource_name)
    if not scope.allows_database(datasource_id, database):
        raise invalid("error.scope.db_denied", code="DATABASE_DENIED", database=database)
    if not scope.allows_table(datasource_id, database, table):
        raise invalid("error.scope.table_denied", code="TABLE_DENIED", table=f"{database}.{table}")
    for column in columns:
        if not scope.allows_column(datasource_id, database, table, column):
            raise invalid(
                "error.scope.field_denied",
                code="FIELD_DENIED",
                field=f"{database}.{table}.{column}",
            )


async def preflight_join(
    services,
    principal,
    request: JoinRequest,
    *,
    deadline: float | None = None,
    request_id: str | None = None,
) -> JoinPreflight:
    """Resolve both sides, check access/policy/AST/scope/route without touching upstream metadata."""
    from sqlglot.errors import SqlglotError

    routes = list(getattr(services.settings, "mcp_join_routes", []) or [])
    limits = effective_join_limits(services.settings)
    rem = _remaining(deadline, limits, STAGE_PREFLIGHT)

    async def body() -> JoinPreflight:
        async def resolve(name: str):
            try:
                return await query_pipeline.resolve_datasource(services, principal, name)
            except query_pipeline.GatewayError as exc:
                raise JoinError(exc.code, exc.message, stage=STAGE_PREFLIGHT, status="denied") from exc
            except SqlglotError:
                raise
            except Exception as exc:  # noqa: BLE001 - management store failures stay whitelisted
                code = _classify_db_error(exc)
                raise _db_join_error(code, STAGE_PREFLIGHT, request_id) from exc

        left_ds = await resolve(request.left_datasource)
        right_ds = await resolve(request.right_datasource)
        if left_ds.id == right_ds.id:
            raise invalid("error.join.same_source")

        left_database = request.left_database or left_ds.default_database
        right_database = request.right_database or right_ds.default_database
        # Reuse the existing database/policy preflight. Left uses the user's original SQL text.
        try:
            exposed_left, decision = await query_pipeline.check_sql_policy(
                services,
                left_ds,
                principal.scope,
                left_database,
                request.left_sql,
                channel="mcp",
                force_read_only=True,
            )
        except query_pipeline.GatewayError as exc:
            if exc.code == "SQL_PARSE_ERROR":
                raise _sql_parse_join_error() from None
            if exc.code == "WRITE_ON_READONLY":
                raise invalid("error.join.unsupported_sql", code=exc.code) from None
            raise JoinError(exc.code, exc.message, stage=STAGE_PREFLIGHT, status="denied") from exc
        except SqlglotError as exc:
            logger.warning(
                "关联查询预检解析 SQL 失败 request_id=%s error_type=%s",
                request_id,
                type(exc).__name__,
            )
            raise _sql_parse_join_error(STAGE_PREFLIGHT) from exc
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "关联查询预检策略失败 request_id=%s error_type=%s",
                request_id,
                type(exc).__name__,
            )
            code = _classify_db_error(exc)
            raise _db_join_error(code, STAGE_PREFLIGHT, request_id) from exc
        try:
            # Match exposed_and_policies' legacy fallback without loading unused write policies.
            names = await databases.list_exposed(services.session_factory, right_ds.id)
            exposed_right = frozenset(names or [right_ds.default_database])
        except Exception as exc:  # noqa: BLE001 - management store failures stay whitelisted
            code = _classify_db_error(exc)
            raise _db_join_error(code, STAGE_PREFLIGHT, request_id) from exc
        # Right exposure and database/table/column grants are enforced by _check_scope_side below
        # with identical DATABASE_NOT_EXPOSED / DATABASE_DENIED codes; no dummy SELECT 1 is needed.

        try:
            shape = analyze_left_select(request.left_sql, decision.ast)
        except SqlglotError as exc:
            logger.warning(
                "关联查询预检分析 SQL 失败 request_id=%s error_type=%s",
                request_id,
                type(exc).__name__,
            )
            raise _sql_parse_join_error(STAGE_PREFLIGHT) from exc
        if shape.table_database is not None and shape.table_database != left_database:
            raise invalid("error.join.unsupported_sql")

        left_columns = list(shape.referenced_columns)
        if request.left_key.lower() not in {name.lower() for name in left_columns}:
            left_columns.append(request.left_key)
        await _check_scope_side(
            principal.scope,
            datasource_id=left_ds.id,
            datasource_name=left_ds.name,
            database=left_database,
            table=shape.table,
            columns=left_columns,
            exposed=exposed_left,
        )
        right_columns = list(request.right_columns)
        if request.right_key.lower() not in {name.lower() for name in right_columns}:
            right_columns.append(request.right_key)
        await _check_scope_side(
            principal.scope,
            datasource_id=right_ds.id,
            datasource_name=right_ds.name,
            database=right_database,
            table=request.right_table,
            columns=right_columns,
            exposed=exposed_right,
        )

        route = match_join_route(
            routes,
            token_id=principal.token_id,
            route_subject_id=getattr(principal, "route_subject_id", ""),
            left_datasource_id=left_ds.id,
            left_host=left_ds.host,
            left_port=int(left_ds.port),
            left_database=left_database,
            left_table=shape.table,
            left_key=request.left_key,
            right_datasource_id=right_ds.id,
            right_database=right_database,
            right_table=request.right_table,
            right_key=request.right_key,
            right_host=right_ds.host,
            right_port=int(right_ds.port),
        )
        if route is None:
            raise invalid("error.join.route_denied", code="JOIN_ROUTE_DENIED")

        return JoinPreflight(
            request=request,
            left_datasource=left_ds,
            right_datasource=right_ds,
            left_database=left_database,
            right_database=right_database,
            left_shape=shape,
            exposed_left=exposed_left,
            exposed_right=exposed_right,
            route=route,
            limits=limits,
        )

    try:
        async with asyncio.timeout(rem):
            return await body()
    except TimeoutError as exc:
        raise _timeout_error(limits, STAGE_PREFLIGHT) from exc


def _deadline_passed(deadline: float | None) -> bool:
    return deadline is not None and time.monotonic() >= deadline


def _remaining(deadline: float | None, limits: JoinLimits | None, stage: str) -> float | None:
    if deadline is None:
        return None
    left = deadline - time.monotonic()
    if left <= 0:
        if limits is None:
            raise TimeoutError("join deadline exceeded")
        raise _timeout_error(limits, stage)
    return left


def _timeout_error(limits: JoinLimits, stage: str = STAGE_PREFLIGHT) -> JoinError:
    return JoinError(
        "QUERY_TIMEOUT",
        t("error.join.timeout", seconds=limits.timeout_seconds),
        stage=stage,
        status="error",
    )


def _classify_db_error(exc: BaseException) -> str:
    from app.errors import DataSourceConnectionError
    from sqlalchemy.exc import SQLAlchemyError

    if isinstance(exc, DataSourceConnectionError):
        return "DB_UNAVAILABLE"
    if isinstance(exc, SQLAlchemyError) or type(exc).__module__.split(".", 1)[0] in {
        "pymysql",
        "aiomysql",
    }:
        code, _message = map_db_error(exc)
        return code
    return "DB_ERROR"


def _sql_parse_join_error(stage: str = STAGE_PREFLIGHT) -> JoinError:
    return JoinError(
        "SQL_PARSE_ERROR",
        t("error.join.sql_parse_error"),
        stage=stage,
        status="denied",
    )


def _db_join_error(code: str, stage: str, request_id: str | None = None) -> JoinError:
    if code == "DB_UNAVAILABLE":
        message = t("error.join.db_unavailable")
    else:
        message = t("error.join.internal_error", request_id=request_id or "-")
    return JoinError(code, message, stage=stage, status="error")


def _is_missing_visibility_column(exc: BaseException) -> bool:
    original = getattr(exc, "orig", exc)
    args = getattr(original, "args", ())
    if args and args[0] == 1054:
        return True
    text = str(original).lower()
    return "is_visible" in text and ("unknown column" in text or "doesn't exist" in text)


async def _fetch_index_rows(conn, database: str, table: str):
    """Require affirmative visibility metadata. Never infer visibility from a missing column."""
    query_visible = (
        "SELECT index_name, non_unique, seq_in_index, column_name, sub_part, index_type, "
        "is_visible FROM information_schema.statistics "
        "WHERE table_schema = %s AND table_name = %s "
        "ORDER BY index_name, seq_in_index"
    )
    try:
        rows = (await conn.exec_driver_sql(query_visible, (database, table))).fetchall()
        return tuple(tuple(row) for row in rows)
    except Exception as exc:  # noqa: BLE001
        if not _is_missing_visibility_column(exc):
            raise
        # MariaDB 10.6+ exposes the inverse flag instead.
        try:
            rows = (await conn.exec_driver_sql(
                query_visible.replace("is_visible", "CASE WHEN ignored = 'NO' THEN 'YES' ELSE 'NO' END"),
                (database, table),
            )).fetchall()
        except Exception as legacy_exc:  # noqa: BLE001
            if _is_missing_visibility_column(legacy_exc):
                return ()
            raise
        return tuple(tuple(row) for row in rows)


async def _fetch_metadata_body(conn, database: str, table: str, *, need_indexes: bool):
    table_rows = (
        await conn.exec_driver_sql(
            "SELECT table_schema, table_name, table_type FROM information_schema.tables "
            "WHERE table_schema = %s AND table_name = %s",
            (database, table),
        )
    ).fetchall()
    if not table_rows:
        return None
    schema_name, table_name, table_type = table_rows[0]
    if (len(table_rows) != 1 or (schema_name, table_name) != (database, table)
            or str(table_type or "").upper() not in {"BASE TABLE", "TABLE"}):
        raise invalid("error.join.unknown_object", code=scope_policy.FIELD_SCOPE_CHECK_FAILED, stage=STAGE_METADATA)
    column_rows = (
        await conn.exec_driver_sql(
            "SELECT column_name, data_type, column_type, is_nullable, extra, "
            "character_maximum_length, character_octet_length, numeric_precision, "
            "numeric_scale, datetime_precision "
            "FROM information_schema.columns "
            "WHERE table_schema = %s AND table_name = %s "
            "ORDER BY ordinal_position",
            (database, table),
        )
    ).fetchall()
    if not column_rows:
        return None
    columns = tuple(
        ColumnMeta(
            name=str(row[0]),
            data_type=str(row[1] or ""),
            column_type=str(row[2] or ""),
            nullable=str(row[3] or "").upper() == "YES",
            extra=str(row[4] or ""),
            char_max_length=_opt_int(row[5]),
            char_octet_length=_opt_int(row[6]),
            numeric_precision=_opt_int(row[7]),
            numeric_scale=_opt_int(row[8]),
            datetime_precision=_opt_int(row[9]),
        )
        for row in column_rows
    )
    indexes: tuple[tuple[Any, ...], ...] = ()
    if need_indexes:
        indexes = await _fetch_index_rows(conn, database, table)
    return TableMeta(
        database=str(schema_name or database),
        table=str(table_name or table),
        columns=columns,
        indexes=indexes,
    )


async def _fetch_metadata(
    engine,
    database: str,
    table: str,
    *,
    need_indexes: bool,
    deadline: float | None = None,
    limits: JoinLimits | None = None,
):
    rem = _remaining(deadline, limits, STAGE_METADATA)
    from app.query.join import _close, _invalidate

    conn = None
    try:
        async with asyncio.timeout(rem):
            conn = await engine.connect()
            try:
                return await _fetch_metadata_body(conn, database, table, need_indexes=need_indexes)
            except BaseException:
                await _invalidate(conn)
                raise
    except TimeoutError as exc:
        raise _timeout_error(limits, STAGE_METADATA) from exc
    except JoinError:
        raise
    except Exception as exc:  # noqa: BLE001 - normalize without leaking driver text
        code = _classify_db_error(exc)
        raise JoinError(
            code,
            t("error.join.db_unavailable" if code == "DB_UNAVAILABLE" else "error.join.db_error"),
            stage=STAGE_METADATA,
            status="error",
        ) from exc
    finally:
        await _close(conn)


def _opt_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def index_supports_unique_key(index_rows: tuple[tuple[Any, ...], ...] | list[Any], key: str) -> bool:
    """True when one unique index consists solely of the full, non-prefix, non-expression key."""
    groups: dict[str, list[tuple[Any, ...]]] = {}
    for row in index_rows:
        if len(row) < 5:
            continue
        index_name = row[0]
        if index_name is None:
            continue
        groups.setdefault(str(index_name), []).append(tuple(row))
    key_lower = key.lower()
    for rows in groups.values():
        if len(rows) != 1:
            # Composite index (including key as leading column) is not enough.
            continue
        _name, non_unique, seq, column_name, sub_part = rows[0][:5]
        if str(non_unique) != "0" or str(seq) != "1":
            continue
        if sub_part is not None and str(sub_part) != "0":
            continue
        if column_name is None or str(column_name).lower() != key_lower:
            continue
        if len(rows[0]) < 7 or str(rows[0][6]).strip().upper() not in {"YES", "1", "TRUE"}:
            continue
        if str(rows[0][5]).upper() not in {"BTREE", "HASH"}:
            continue
        return True
    return False


def _estimate_column_bytes(column: ColumnMeta) -> int | None:
    data_type = (column.data_type or "").strip().lower()
    if data_type in UNBOUNDED_COLUMN_TYPES:
        return None
    if data_type in {"char", "varchar"}:
        if column.char_octet_length:
            return column.char_octet_length
        if column.char_max_length:
            return column.char_max_length * 4
        return 4 * 1024
    if data_type in {"binary", "varbinary"}:
        if column.char_max_length:
            return column.char_max_length
        return 4 * 1024
    if data_type in {"decimal", "numeric"}:
        precision = column.numeric_precision or 38
        return max(4, precision // 2 + 4)
    if data_type in {"enum", "set"}:
        if column.char_max_length:
            return column.char_max_length * 4
        return 4 * 1024
    if data_type in _FIXED_TYPE_BYTES:
        return _FIXED_TYPE_BYTES[data_type]
    # Unknown but bounded-looking types are charged conservatively; unbounded ones are rejected above.
    return 16


def estimate_row_bytes(columns: list[ColumnMeta]) -> tuple[int | None, bool]:
    """Return (estimated bytes, contains_unbounded); None when unbounded."""
    total = 64
    for column in columns:
        size = _estimate_column_bytes(column)
        if size is None:
            return None, True
        total += size + 16
    return total, False


def _quote_ident(name: str) -> str:
    return "`" + name.replace("`", "``") + "`"


def _quote_ident_param(name: str) -> str:
    # PyMySQL %-formats statements with parameters; literal percents in identifiers must be doubled.
    return _quote_ident(name).replace("%", "%%")


def _replace_columns(expression: exp.Expression, columns: dict[str, str]) -> exp.Expression:
    copied = expression.copy()
    for column in list(copied.find_all(exp.Column)):
        actual = columns.get((column.name or "").lower())
        if actual is None:
            raise invalid("error.join.unknown_object", code=scope_policy.FIELD_SCOPE_CHECK_FAILED, stage=STAGE_METADATA)
        column.set("this", exp.to_identifier(actual, quoted=True))
        column.set("table", None)
        column.set("db", None)
        column.set("catalog", None)
    return copied


def _build_left_ast(
    shape: LeftShape,
    internal_columns: tuple[str, ...],
    meta: TableMeta,
    database: str,
    *,
    limit: int | None = None,
) -> exp.Select:
    table = exp.Table(
        this=exp.to_identifier(meta.table, quoted=True),
        db=exp.to_identifier(meta.database or database, quoted=True),
    )
    select = exp.select(*(exp.column(name, quoted=True) for name in internal_columns)).from_(table)
    column_map = {column.lowered: column.name for column in meta.columns}
    where_node = shape.ast.args.get("where")
    if where_node is not None and where_node.this is not None:
        select = select.where(_replace_columns(where_node.this, column_map))
    order_node = shape.ast.args.get("order")
    if order_node is not None:
        ordered = []
        for item in order_node.expressions:
            column_expr = exp.column(column_map[item.this.name.lower()], quoted=True)
            ordered.append(column_expr.desc() if item.args.get("desc") else column_expr.asc())
        select = select.order_by(*ordered)
    if limit is not None:
        select = select.limit(limit)
    return select


def _bind_left_select(ast: exp.Select, limit: int) -> tuple[str, dict[str, str]]:
    """Leave string escaping to the connection's driver, including NO_BACKSLASH_ESCAPES."""
    query = ast.limit(limit)
    params = {}
    # Only generated bind names enter SQL. Named binds do not depend on AST traversal order.
    for identifier in query.find_all(exp.Identifier):
        identifier.set("this", identifier.name.replace("%", "%%"))
    for literal in list(query.find_all(exp.Literal)):
        if literal.is_string:
            key = f"v{len(params)}"
            params[key] = literal.this
            literal.replace(exp.Var(this=f"%({key})s"))
    return query.sql(dialect="mysql"), params


def _projection_ast(
    columns: tuple[str, ...], meta: TableMeta, database: str
) -> exp.Select:
    table = exp.Table(
        this=exp.to_identifier(meta.table, quoted=True),
        db=exp.to_identifier(meta.database or database, quoted=True),
    )
    return exp.select(*(exp.column(name, quoted=True) for name in columns)).from_(table)


def _build_right_template(
    columns: tuple[str, ...], meta: TableMeta, database: str, key: str
) -> str:
    quoted_cols = ", ".join(_quote_ident(name) for name in columns)
    table = f"{_quote_ident(meta.database or database)}.{_quote_ident(meta.table)}"
    return f"SELECT {quoted_cols} FROM {table} WHERE {_quote_ident(key)} IN (%s, ...)"


def _resolve_identifier(meta: TableMeta, name: str, *, key: bool = False, stage: str = STAGE_METADATA) -> ColumnMeta:
    column = meta.column(name)
    # Generated expressions may derive data from columns outside the token's grants.
    if column is None or re.search(r"\b(VIRTUAL|STORED|PERSISTENT) GENERATED\b", column.extra, re.I):
        if key:
            raise JoinError(
                "JOIN_KEY_UNSUPPORTED",
                t("error.join.key_unsupported"),
                stage=stage,
                status="denied",
            )
        raise invalid("error.join.unknown_object", code=scope_policy.FIELD_SCOPE_CHECK_FAILED, stage=stage)
    return column


def _check_key_masking(plan: masking.MaskPlan, internal_columns: tuple[str, ...], key_index: int) -> None:
    rules = masking.column_rules(plan, list(internal_columns))
    rule = rules[key_index] if key_index < len(rules) else None
    if detect_auto(internal_columns[key_index]) or (rule is not None and rule.strategy != STRATEGY_OFF):
        raise JoinError(
            "JOIN_KEY_UNSUPPORTED",
            t("error.join.key_masked"),
            stage=STAGE_METADATA,
            status="denied",
        )


async def build_join_plan(
    services,
    principal,
    preflight: JoinPreflight,
    *,
    request_id: str,
    deadline: float | None = None,
) -> JoinPlan:
    """Verify upstream metadata and build the immutable bilateral plan (no business SELECT yet)."""
    req = preflight.request
    limits = preflight.limits
    _remaining(deadline, limits, STAGE_METADATA)
    left_engine = await _get_engine(services, preflight.left_datasource, deadline, limits)
    right_engine = await _get_engine(services, preflight.right_datasource, deadline, limits)
    left_meta = await _fetch_metadata(
        left_engine,
        preflight.left_database,
        preflight.left_shape.table,
        need_indexes=False,
        deadline=deadline,
        limits=limits,
    )
    if left_meta is None:
        raise invalid("error.join.unknown_object", code=scope_policy.FIELD_SCOPE_CHECK_FAILED, stage=STAGE_METADATA)
    right_meta = await _fetch_metadata(
        right_engine,
        preflight.right_database,
        req.right_table,
        need_indexes=True,
        deadline=deadline,
        limits=limits,
    )
    if right_meta is None:
        raise invalid("error.join.unknown_object", code=scope_policy.FIELD_SCOPE_CHECK_FAILED, stage=STAGE_METADATA)

    # Every referenced or projected physical column must exist in verified metadata.
    for name in preflight.left_shape.referenced_columns:
        _resolve_identifier(left_meta, name)
    left_key_meta = _resolve_identifier(left_meta, req.left_key, key=True)
    right_key_meta = _resolve_identifier(right_meta, req.right_key, key=True)
    right_visible_meta: list[ColumnMeta] = []
    for name in req.right_columns:
        column = _resolve_identifier(right_meta, name)
        if req.right_key.lower() == column.lowered:
            right_key_meta = column
        right_visible_meta.append(column)
    if req.right_key.lower() in {column.lowered for column in right_visible_meta}:
        right_key_meta = next(
            column for column in right_visible_meta if column.lowered == req.right_key.lower()
        )
    else:
        right_key_meta = _resolve_identifier(right_meta, req.right_key, key=True)

    left_key_type = left_key_meta.key_type
    right_key_type = right_key_meta.key_type
    if left_key_type is None or right_key_type is None or left_key_type != right_key_type:
        raise JoinError(
            "JOIN_KEY_UNSUPPORTED",
            t("error.join.key_type"),
            stage=STAGE_METADATA,
            status="denied",
        )
    if not index_supports_unique_key(right_meta.indexes, right_key_meta.name):
        raise JoinError(
            "JOIN_KEY_UNSUPPORTED",
            t("error.join.key_unique"),
            stage=STAGE_METADATA,
            status="denied",
        )

    left_visible_columns = tuple(
        _resolve_identifier(left_meta, name).name for name in preflight.left_shape.projections
    )
    left_visible_lower = {name.lower() for name in left_visible_columns}
    if left_key_meta.lowered in left_visible_lower:
        left_internal = left_visible_columns
        left_hidden = False
        left_key_index = next(
            index for index, name in enumerate(left_visible_columns) if name.lower() == left_key_meta.lowered
        )
    else:
        left_internal = (*left_visible_columns, left_key_meta.name)
        left_hidden = True
        left_key_index = len(left_visible_columns)

    right_visible_columns = tuple(column.name for column in right_visible_meta)
    right_visible_lower = {name.lower() for name in right_visible_columns}
    if right_key_meta.lowered in right_visible_lower:
        right_internal = right_visible_columns
        right_hidden = False
        right_key_index = next(
            index for index, name in enumerate(right_visible_columns) if name.lower() == right_key_meta.lowered
        )
    else:
        right_internal = (*right_visible_columns, right_key_meta.name)
        right_hidden = True
        right_key_index = len(right_visible_columns)

    # Width checks use verified metadata; reject unbounded large fields and single rows > 64 KiB.
    left_internal_meta = [left_meta.column(name) for name in left_internal]
    right_internal_meta = [right_meta.column(name) for name in right_internal]
    if any(column is None for column in left_internal_meta + right_internal_meta):
        raise invalid("error.join.unknown_object", code=scope_policy.FIELD_SCOPE_CHECK_FAILED, stage=STAGE_METADATA)
    left_estimate, left_unbounded = estimate_row_bytes(left_internal_meta)  # type: ignore[arg-type]
    right_estimate, right_unbounded = estimate_row_bytes(right_internal_meta)  # type: ignore[arg-type]
    if left_unbounded or right_unbounded or left_estimate is None or right_estimate is None:
        raise JoinError(
            "JOIN_LIMIT_EXCEEDED",
            t("error.join.limit_width"),
            stage=STAGE_METADATA,
            status="error",
        )
    if left_estimate > MAX_ROW_WIDTH_BYTES or right_estimate > MAX_ROW_WIDTH_BYTES:
        raise JoinError(
            "JOIN_LIMIT_EXCEEDED",
            t("error.join.limit_width"),
            stage=STAGE_METADATA,
            status="error",
        )

    # Load masking rules and build per-side plans; scope.enforce validates hidden projections too.
    try:
        rule_rem = _remaining(deadline, limits, STAGE_PLAN)
        async with asyncio.timeout(rule_rem):
            from sqlalchemy import select

            from app.db.models import MaskingRule

            left_ds_id = preflight.left_datasource.id
            right_ds_id = preflight.right_datasource.id
            async with services.session_factory() as session:
                rule_rows = (
                    await session.execute(
                        select(
                            MaskingRule.id,
                            MaskingRule.datasource_id,
                            MaskingRule.database_name,
                            MaskingRule.table_name,
                            MaskingRule.column_name,
                            MaskingRule.strategy,
                            MaskingRule.mask_pattern,
                        )
                        .where(MaskingRule.datasource_id.in_([left_ds_id, right_ds_id]))
                        .order_by(
                            MaskingRule.datasource_id.asc(),
                            MaskingRule.database_name.asc(),
                            MaskingRule.table_name.asc(),
                            MaskingRule.column_name.asc(),
                        )
                    )
                ).all()
            grouped_rules: dict[int, list[ManualRule]] = {left_ds_id: [], right_ds_id: []}
            for r_id, r_ds, r_db, r_tbl, r_col, r_strat, r_pat in rule_rows:
                grouped_rules.setdefault(r_ds, []).append(
                    ManualRule(
                        id=r_id,
                        datasource_id=r_ds,
                        database=r_db,
                        table=r_tbl,
                        column=r_col,
                        strategy=r_strat,
                        pattern=r_pat,
                    )
                )
            left_rules = tuple(grouped_rules[left_ds_id])
            right_rules = tuple(grouped_rules[right_ds_id])
    except TimeoutError as exc:
        raise _timeout_error(limits, STAGE_PLAN) from exc
    except JoinError:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.warning("关联查询读取脱敏规则失败 request_id=%s", request_id)
        raise JoinError(
            "INTERNAL_ERROR",
            t("error.join.internal_error", request_id=request_id),
            stage=STAGE_PLAN,
            status="error",
        ) from exc

    left_ast = _build_left_ast(preflight.left_shape, left_internal, left_meta, preflight.left_database)
    right_ast = _projection_ast(right_internal, right_meta, preflight.right_database)
    try:
        left_plan = masking.build_plan(
            left_ast, preflight.left_datasource.id, preflight.left_database, list(left_rules)
        )
        right_plan = masking.build_plan(
            right_ast, preflight.right_datasource.id, preflight.right_database, list(right_rules)
        )
        # Filter/order columns need the same physical-column masking decision as projections.
        # Otherwise row membership or order can disclose a masked value.
        shape = preflight.left_shape
        predicates = tuple(dict.fromkeys(
            _resolve_identifier(left_meta, name).name
            for name in (*shape.where_columns, *shape.order_columns)
        ))
        if predicates:
            predicate_ast = _projection_ast(predicates, left_meta, preflight.left_database)
            predicate_plan = masking.build_plan(
                predicate_ast, left_ds_id, preflight.left_database, list(left_rules)
            )
            if any(rule and rule.strategy != STRATEGY_OFF
                   for rule in masking.column_rules(predicate_plan, list(predicates))):
                raise invalid("error.join.masked_predicate", code="JOIN_MASKED_PREDICATE", stage=STAGE_PLAN)
    except JoinError:
        raise
    except masking.MaskingPlanUnresolved as exc:
        raise invalid("error.join.metadata_unavailable", code=scope_policy.FIELD_SCOPE_CHECK_FAILED, stage=STAGE_PLAN) from exc
    except Exception as exc:  # noqa: BLE001
        logger.warning("关联查询构建脱敏计划失败 request_id=%s", request_id)
        raise JoinError(
            scope_policy.FIELD_SCOPE_CHECK_FAILED,
            t("error.join.metadata_unavailable"),
            stage=STAGE_PLAN,
            status="denied",
        ) from exc
    _check_key_masking(left_plan, left_internal, left_key_index)
    _check_key_masking(right_plan, right_internal, right_key_index)

    # Re-run scope enforcement on both final ASTs (hidden keys included) against live metadata.
    try:
        scope_rem = _remaining(deadline, limits, STAGE_PLAN)
        async with asyncio.timeout(scope_rem):
            await scope_policy.enforce(
                left_ast,
                principal.scope,
                preflight.left_datasource.id,
                preflight.left_database,
                left_engine,
                exposed_databases=preflight.exposed_left,
                datasource_name=preflight.left_datasource.name,
            )
            await scope_policy.enforce(
                right_ast,
                principal.scope,
                preflight.right_datasource.id,
                preflight.right_database,
                right_engine,
                exposed_databases=preflight.exposed_right,
                datasource_name=preflight.right_datasource.name,
            )
    except TimeoutError as exc:
        raise _timeout_error(limits, STAGE_PLAN) from exc
    except scope_policy.ScopeViolation as exc:
        raise JoinError(exc.code, exc.message, stage=STAGE_PLAN, status="denied") from exc

    left_mask_rules = masking.column_rules(left_plan, list(left_internal))
    right_mask_rules = masking.column_rules(right_plan, list(right_internal))
    left_masked_flags = tuple(
        rule is not None and rule.strategy != STRATEGY_OFF for rule in left_mask_rules
    )
    right_masked_flags = tuple(
        rule is not None and rule.strategy != STRATEGY_OFF for rule in right_mask_rules
    )

    left_exec_sql, params = _bind_left_select(left_ast, limits.max_left_rows + 1)
    right_quoted_table = (
        f"{_quote_ident(right_meta.database or preflight.right_database)}."
        f"{_quote_ident(right_meta.table)}"
    )
    right_sql_template = _build_right_template(
        right_internal, right_meta, preflight.right_database, right_key_meta.name
    )
    right_query_prefix = (
        f"SELECT {', '.join(_quote_ident_param(name) for name in right_internal)} "
        f"FROM {_quote_ident_param(right_meta.database or preflight.right_database)}."
        f"{_quote_ident_param(right_meta.table)} "
        f"WHERE {_quote_ident_param(right_key_meta.name)} IN "
    )

    left_side = JoinSidePlan(
        side=LEFT,
        datasource_id=preflight.left_datasource.id,
        datasource_name=preflight.left_datasource.name,
        host=preflight.left_datasource.host,
        port=int(preflight.left_datasource.port),
        connection_signature=DataSourcePool._signature(preflight.left_datasource),
        database=preflight.left_database,
        table=left_meta.table,
        key_column=left_key_meta.name,
        visible_columns=left_visible_columns,
        hidden_key=left_hidden,
        internal_columns=left_internal,
        key_index=left_key_index,
        masked_flags=left_masked_flags,
        mask_plan=left_plan,
        rules=left_rules,
        estimated_row_bytes=left_estimate,
        sql_template=req.left_sql,
        query_sql=left_exec_sql,
        parameters=params,
        columns_sql=tuple(_quote_ident_param(name) for name in left_internal),
    )
    right_side = JoinSidePlan(
        side=RIGHT,
        datasource_id=preflight.right_datasource.id,
        datasource_name=preflight.right_datasource.name,
        host=preflight.right_datasource.host,
        port=int(preflight.right_datasource.port),
        connection_signature=DataSourcePool._signature(preflight.right_datasource),
        database=preflight.right_database,
        table=right_meta.table,
        key_column=right_key_meta.name,
        visible_columns=right_visible_columns,
        hidden_key=right_hidden,
        internal_columns=right_internal,
        key_index=right_key_index,
        masked_flags=right_masked_flags,
        mask_plan=right_plan,
        rules=right_rules,
        estimated_row_bytes=right_estimate,
        sql_template=right_sql_template,
        query_sql=right_query_prefix,
        columns_sql=tuple(_quote_ident_param(name) for name in right_internal),
        quoted_table=right_quoted_table,
        quoted_key=_quote_ident_param(right_key_meta.name),
    )
    return JoinPlan(
        request_id=request_id,
        join_type=req.join_type,
        left=left_side,
        right=right_side,
        limits=limits,
    )


async def _get_engine(
    services,
    datasource,
    deadline: float | None = None,
    limits: JoinLimits | None = None,
):
    try:
        rem = _remaining(deadline, limits, STAGE_METADATA)
        async with asyncio.timeout(rem):
            return await services.pool.get(datasource)
    except TimeoutError as exc:
        raise _timeout_error(limits, STAGE_METADATA) from exc
    except JoinError:
        raise
    except Exception as exc:  # noqa: BLE001
        code = _classify_db_error(exc)
        raise JoinError(
            code,
            t("error.join.db_unavailable" if code == "DB_UNAVAILABLE" else "error.join.db_error"),
            stage=STAGE_METADATA,
            status="error",
        ) from exc
