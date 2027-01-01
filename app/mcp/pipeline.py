"""Single execution orchestration for MCP tools: auth result -> datasource -> policy -> execute -> mask -> audit."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime, timezone

from mcp.server.fastmcp.exceptions import ToolError
from sqlglot import exp

from app.credentials.service import CREDENTIAL_ISSUE_DENIED
from app.datasources import databases
from app.errors import AuditUnavailableError, ValidationError
from app.i18n import t, translate_error
from app.masking.engine import apply as apply_masking
from app.mcp import introspect
from app.observability import new_request_id
from app.query import pipeline as query_pipeline
from app.query import write as write_exec
from app.query.write import (
    connection_id as _connection_id,
    invalidate as _invalidate,
    kill_query as _kill_query,
    literal_sql as _literal_sql,
)
from app.sanitize import error_detail, json_safe
from app.security.principal import Principal
from app.tokens.scope import TokenScope

logger = logging.getLogger(__name__)

OBJECT_TYPES = {"all", "table", "column"}
PATTERN_LIMIT = 128
DATABASE_LIMIT = 128
RESULT_LIMIT = 200
DESCRIBE_LIMIT_MAX = 100
DESCRIBE_COLUMNS_PER_TABLE = 100
DESCRIBE_COLUMNS_TOTAL = 3000
CANDIDATE_LIMIT = query_pipeline.CANDIDATE_LIMIT

HANDOFF_HINT_ISSUED = "结果已截断，请用下方 export 凭证通过 MySQL 协议取全量数据。"
HANDOFF_NOTICE = (
    "该凭证仅用于本次导出，请勿写入代码仓库或配置文件；"
    "凭证绑定 source_ip（本次 MCP 请求被网关看到的来源 IP），取数脚本要从同一来源地址连接，"
    "否则握手会被拒绝；取数完成后可忽略，到期自动失效。"
)
UNMASKED_NOTICE = (
    "本次凭证获准导出非脱敏数据，返回值为明文，请仅在明确授权下使用；"
    "凭证同样绑定 source_ip 且到期自动失效，请勿写入代码仓库或配置文件。"
)
EXPORT_UNAVAILABLE = "EXPORT_UNAVAILABLE"
REASON_LIMIT = 200

QUERY_TIMEOUT = "QUERY_TIMEOUT"
WRITE_LIMIT_EXCEEDED = "WRITE_LIMIT_EXCEEDED"
KILL_TIMEOUT_SECONDS = 5.0


def _tool_error(code: str, message: str, request_id: str) -> ToolError:
    payload = {"error": {"code": code, "message": translate_error(message), "request_id": request_id}}
    return ToolError(json.dumps(payload, ensure_ascii=False))


async def _get_datasource(
    services,
    name: str,
    request_id: str,
    principal: Principal,
    client_ip: str,
    tool: str,
    sql_text: str | None,
    started: float,
):
    """Metadata tools share the SQL path's resolver so name/scope rules never diverge."""
    try:
        return await query_pipeline.resolve_datasource(services, principal, name)
    except query_pipeline.GatewayError as exc:
        await services.audit.record_denied(
            request_id,
            "mcp_tool",
            principal,
            exc.datasource,
            tool,
            sql_text,
            client_ip,
            exc.code,
            exc.message,
            query_pipeline.elapsed_ms(started),
        )
        raise _tool_error(exc.code, exc.message, request_id) from exc


async def _start_audit(
    services,
    request_id: str,
    principal: Principal,
    datasource,
    tool: str,
    sql_text: str | None,
    client_ip: str,
    database_name: str | None = None,
) -> None:
    try:
        await services.audit.start(
            request_id,
            "mcp_tool",
            principal,
            datasource,
            tool,
            sql_text,
            client_ip,
            credential_account=principal.short_prefix,
            database_name=database_name,
        )
    except AuditUnavailableError as exc:
        raise _tool_error("AUDIT_UNAVAILABLE", t("error.query.audit_unavailable_block"), request_id) from exc


def _mysql_errno(exc: BaseException) -> int | None:
    original = getattr(exc, "orig", exc)
    args = getattr(original, "args", ())
    if args and isinstance(args[0], int):
        return args[0]
    return None


def _query_timeout(services) -> float | None:
    seconds = services.settings.mcp_query_timeout_seconds
    return seconds if seconds and seconds > 0 else None


def _first_unqualified_table(ast) -> str | None:
    """For the 1146 candidate hint: take the first real table without a database qualifier (skip CTE names)."""
    if ast is None:
        return None
    cte_names = {item.alias_or_name.lower() for item in ast.find_all(exp.CTE)}
    for table in ast.find_all(exp.Table):
        name = table.name or ""
        if not name or table.db or name.lower() in cte_names:
            continue
        return name
    return None


async def _database_denial(
    services,
    request_id: str,
    principal: Principal,
    datasource,
    client_ip: str,
    tool: str,
    database: str | None,
    exposed,
    available,
    started: float,
) -> None:
    """Two-level database check for metadata tools; returns early when it passes."""
    if not database:
        return
    available_names = [item.name for item in available]
    if principal.user_bound and database not in available_names:
        message = t("error.scope.db_denied", database=database)
        code = "DATABASE_DENIED"
    elif database not in exposed:
        message = t("error.query.database_not_exposed", database=database, datasource=datasource.name)
        if available_names:
            message += t("error.query.available_dbs_suffix", databases=t("label.list_sep").join(available_names))
        code = "DATABASE_NOT_EXPOSED"
    elif database not in available_names:
        message = t("error.scope.db_denied", database=database)
        code = "DATABASE_DENIED"
    else:
        return
    await services.audit.record_denied(
        request_id,
        "mcp_tool",
        principal,
        datasource,
        tool,
        None,
        client_ip,
        code,
        message,
        query_pipeline.elapsed_ms(started),
        database_name=database,
    )
    raise _tool_error(code, message, request_id)


async def execute_sql(
    services,
    principal: Principal,
    client_ip: str,
    datasource: str,
    sql: str,
    database: str | None = None,
) -> dict:
    request_id = new_request_id()
    started = time.perf_counter()

    try:
        prepared = await query_pipeline.prepare_read(
            services=services,
            principal=principal,
            client_ip=client_ip,
            datasource_name=datasource,
            sql=sql,
            channel="mcp",
            row_cap=services.settings.mcp_result_max_rows or None,
            request_id=request_id,
            started_at=started,
            database=database,
        )
    except query_pipeline.GatewayError as exc:
        raise _tool_error(exc.code, exc.message, request_id) from exc

    if prepared.decision.is_write:
        return await _execute_write(services, prepared)

    return await _execute_read(services, principal, client_ip, prepared, sql)


async def _execute_write(services, prepared: query_pipeline.PreparedRead) -> dict:
    try:
        row_count, duration = await write_exec.execute_write(
            services,
            prepared,
            timeout=_query_timeout(services),
            max_affected_rows=services.settings.mcp_write_max_affected_rows,
        )
    except query_pipeline.GatewayError as exc:
        raise _tool_error(exc.code, exc.message, prepared.request_id) from exc
    return {
        "request_id": prepared.request_id,
        "datasource": prepared.datasource.name,
        "database": prepared.database,
        "statement_type": prepared.decision.statement_type,
        "columns": [],
        "rows": [],
        "row_count": row_count,
        "duration_ms": duration,
        "masked_columns": [],
        "truncated": False,
        "truncated_reason": None,
        "hint": None,
        "export": None,
    }


class _HandoffUnavailable(Exception):
    """Auto-issue failure; carries only the gateway error code shown to the AI, never internal exception details."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _utc_iso(value: datetime) -> str:
    return value.replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")


READ_BATCH_SIZE = 32


def _append_rows(output: list, rows, cap: int, used: int) -> tuple[int, bool]:
    for row in rows:
        converted = [json_safe(value) for value in row]
        if cap > 0:
            used += len(json.dumps(converted, ensure_ascii=False).encode("utf-8"))
            if used > cap:
                return used, True
        output.append(converted)
    return used, False


def _truncate_by_bytes(rows: list[tuple], cap: int) -> tuple[list[list], bool]:
    kept = []
    _, truncated = _append_rows(kept, rows, cap, 0)
    return kept, truncated


def _read_batches(conn, services, prepared):
    """Run via AsyncConnection.run_sync to stream raw driver SQL without bind parsing."""
    result = conn.exec_driver_sql(
        _literal_sql(prepared.exec_sql),
        execution_options={"stream_results": True, "max_row_buffer": READ_BATCH_SIZE},
    )
    columns = list(result.keys())
    cap = services.settings.mcp_result_max_bytes
    rows = []
    used = 0
    while True:
        remaining = prepared.row_cap - len(rows) if prepared.row_cap else None
        size = min(READ_BATCH_SIZE, remaining + 1) if remaining is not None else READ_BATCH_SIZE
        batch = result.fetchmany(size)
        over_rows = remaining is not None and len(batch) > remaining
        masked, masked_columns = apply_masking(
            prepared.plan, columns, batch[:remaining] if over_rows else batch, services.mask_key
        )
        used, over_bytes = _append_rows(rows, masked, cap, used)
        if over_rows or over_bytes:
            # Closing an unbuffered cursor drains unread rows. Discard the connection instead.
            if over_rows:
                # SELECT/UNION was limited to row_cap + 1 by the policy pipeline.
                result.close()
            else:
                conn.invalidate()
            return columns, rows, masked_columns, "rows" if over_rows else "bytes"
        if len(batch) < size:
            result.close()
            return columns, rows, masked_columns, None


def _sample_code(host: str, port: int, user: str, database: str, sql: str) -> str:
    """Runnable fetch script; the password is read from the environment only and never written into the generated file."""
    return (
        "import csv\n"
        "import os\n"
        "\n"
        "import pymysql\n"
        "\n"
        "conn = pymysql.connect(\n"
        f"    host={host!r}, port={port}, user={user!r},\n"
        "    password=os.environ['GATEWAY_EXPORT_PASSWORD'],\n"
        f"    database={database!r}, charset='utf8mb4', ssl_disabled=True,\n"
        ")\n"
        "try:\n"
        "    with conn.cursor(pymysql.cursors.SSCursor) as cur:\n"
        f"        cur.execute({sql!r})\n"
        "        with open('export.csv', 'w', encoding='utf-8', newline='') as f:\n"
        "            writer = csv.writer(f)\n"
        "            writer.writerow([d[0] for d in cur.description])\n"
        "            for row in cur:\n"
        "                writer.writerow(row)\n"
        "finally:\n"
        "    conn.close()\n"
    )


async def _maybe_issue_export(
    services,
    principal: Principal,
    prepared: query_pipeline.PreparedRead,
    client_ip: str,
    sql: str,
) -> dict | None:
    """Issue a credential and assemble the handoff payload when preconditions hold.

    Return None when they do not (the caller then emits the truncation hint); raise
    `_HandoffUnavailable` on issue failure so the caller degrades to a hint — the main
    query result is unaffected either way.
    """
    settings = services.settings
    host = settings.export_advertise_host
    if not settings.mcp_export_auto_issue or not settings.mysql_export_enabled or not host:
        return None
    try:
        issued = await services.credentials.issue_auto(
            token_id=principal.token_id,
            datasource_id=prepared.datasource.id,
            database=prepared.database,
            principal=principal,
            trigger_request_id=prepared.request_id,
            client_ip=client_ip,
        )
    except ValidationError as exc:
        logger.warning("自动签发导出凭证被拒 request_id=%s", prepared.request_id)
        raise _HandoffUnavailable(CREDENTIAL_ISSUE_DENIED) from exc
    except Exception as exc:  # noqa: BLE001 - handoff failures must not affect the main query
        logger.warning(
            "自动签发导出凭证失败 request_id=%s error=%s",
            prepared.request_id,
            type(exc).__name__,
        )
        raise _HandoffUnavailable("INTERNAL_ERROR") from exc

    port = settings.export_advertise_port
    database = prepared.database
    return {
        "protocol": "mysql",
        "host": host,
        "port": port,
        "user": issued.account_name,
        "password": issued.password,
        "database": database,
        "source_ip": issued.source_ip,
        "expires_at": _utc_iso(issued.expires_at),
        "sql": sql,
        "notice": t("mcp.handoff_notice"),
        "sample_code": _sample_code(host, port, issued.account_name, database, sql),
    }


async def issue_export_credential(
    services,
    principal: Principal,
    client_ip: str,
    datasource: str,
    sql: str,
    reason: str,
    database: str | None = None,
    unmask: bool = False,
) -> dict:
    """Explicitly issue an export credential after prechecking authorization against the SQL; the Agent then fetches over the MySQL protocol."""
    request_id = new_request_id()
    started = time.perf_counter()
    settings = services.settings

    async def deny(code: str, message: str) -> None:
        await services.audit.record_denied(
            request_id,
            "mcp_tool",
            principal,
            None,
            "issue_export_credential",
            sql,
            client_ip,
            code,
            message,
            query_pipeline.elapsed_ms(started),
        )

    if principal.user_bound:
        message = "Personal MCP tokens cannot issue export credentials."
        await deny(CREDENTIAL_ISSUE_DENIED, message)
        raise _tool_error(CREDENTIAL_ISSUE_DENIED, message, request_id)

    if unmask:
        if not getattr(settings, "allow_unmasked_export", False):
            await deny("UNMASKED_EXPORT_DENIED", t("mcp.unmask_disabled_reason"))
            raise _tool_error(
                "UNMASKED_EXPORT_DENIED", t("mcp.unmask_export_disabled"), request_id
            )
        if not principal.allow_unmasked_export:
            await deny("UNMASKED_EXPORT_DENIED", t("mcp.unmask_not_granted_reason"))
            raise _tool_error(
                "UNMASKED_EXPORT_DENIED",
                t("mcp.unmask_not_granted"),
                request_id,
            )

    if not settings.mysql_export_enabled:
        await deny(EXPORT_UNAVAILABLE, t("mcp.export_disabled_short"))
        raise _tool_error(EXPORT_UNAVAILABLE, t("mcp.export_disabled"), request_id)
    host = settings.export_advertise_host
    if not host:
        await deny(EXPORT_UNAVAILABLE, t("mcp.export_no_host_short"))
        raise _tool_error(
            EXPORT_UNAVAILABLE, t("mcp.export_no_host"), request_id
        )

    normalized_reason = " ".join(reason.split())
    if not normalized_reason:
        await deny("INVALID_ARGUMENT", t("mcp.arg_reason_required"))
        raise _tool_error("INVALID_ARGUMENT", t("mcp.arg_reason_required"), request_id)
    if len(normalized_reason) > REASON_LIMIT:
        await deny("INVALID_ARGUMENT", t("mcp.arg_reason_too_long"))
        raise _tool_error(
            "INVALID_ARGUMENT", t("mcp.arg_reason_length", limit=REASON_LIMIT), request_id
        )

    try:
        prepared = await query_pipeline.prepare_read(
            services=services,
            principal=principal,
            client_ip=client_ip,
            datasource_name=datasource,
            sql=sql,
            channel="mcp_export",
            force_read_only=True,
            request_id=request_id,
            started_at=started,
            database=database,
        )
    except query_pipeline.GatewayError as exc:
        raise _tool_error(exc.code, exc.message, request_id) from exc

    try:
        issued = await services.credentials.issue_auto(
            token_id=principal.token_id,
            datasource_id=prepared.datasource.id,
            database=prepared.database,
            principal=principal,
            trigger_request_id=request_id,
            client_ip=client_ip,
            reason=normalized_reason,
            unmask=unmask,
        )
    except ValidationError as exc:
        message = t("mcp.credential_denied_generic")
        logger.warning("显式签发导出凭证被拒 request_id=%s", request_id)
        await query_pipeline.conclude_denied(
            services, prepared, CREDENTIAL_ISSUE_DENIED, message
        )
        raise _tool_error(CREDENTIAL_ISSUE_DENIED, message, request_id) from exc
    except Exception as exc:  # noqa: BLE001 - internal exceptions must not leak
        logger.warning(
            "显式签发导出凭证失败 request_id=%s error=%s",
            request_id,
            type(exc).__name__,
        )
        await query_pipeline.conclude_error(services, prepared, exc, "INTERNAL_ERROR")
        raise _tool_error("INTERNAL_ERROR", t("mcp.credential_issue_failed"), request_id) from exc

    try:
        await query_pipeline.conclude_success(services, prepared, 0)
    except query_pipeline.GatewayError as exc:
        raise _tool_error(exc.code, exc.message, request_id) from exc

    port = settings.export_advertise_port
    database = prepared.database
    return {
        "request_id": request_id,
        "protocol": "mysql",
        "host": host,
        "port": port,
        "user": issued.account_name,
        "password": issued.password,
        "database": database,
        "source_ip": issued.source_ip,
        "expires_at": _utc_iso(issued.expires_at),
        "sql": sql,
        "mask_mode": "off" if unmask else "inherit",
        "notice": t("mcp.unmasked_notice") if unmask else t("mcp.handoff_notice"),
        "sample_code": _sample_code(host, port, issued.account_name, database, sql),
    }


def _truncation_hint(
    settings, truncated_reason: str, export: dict | None, failure: str | None
) -> str:
    if export is not None:
        return t("mcp.handoff_hint_issued")
    if not settings.mcp_export_auto_issue:
        limit = (
            t("unit.row_count", count=settings.mcp_result_max_rows)
            if truncated_reason == "rows"
            else t("unit.byte_count", count=settings.mcp_result_max_bytes)
        )
        return t("mcp.truncation_no_auto_issue", limit=limit)
    if not settings.mysql_export_enabled:
        return t("mcp.truncation_export_disabled")
    if not settings.export_advertise_host:
        return t("mcp.truncation_no_advertise_host")
    return t("mcp.truncation_issue_failed", reason=failure)


async def _handoff(
    services,
    principal: Principal,
    prepared: query_pipeline.PreparedRead,
    client_ip: str,
    sql: str,
    truncated_reason: str | None,
) -> tuple[dict | None, str | None]:
    if truncated_reason is None:
        return None, None
    if principal.user_bound:
        return None, t("mcp.truncation_export_disabled")
    export = None
    failure = None
    try:
        export = await _maybe_issue_export(services, principal, prepared, client_ip, sql)
    except _HandoffUnavailable as exc:
        failure = exc.code
    return export, _truncation_hint(
        services.settings, truncated_reason, export, failure
    )


async def _execute_read(
    services,
    principal: Principal,
    client_ip: str,
    prepared: query_pipeline.PreparedRead,
    sql: str,
) -> dict:
    request_id = prepared.request_id
    truncated_reason: str | None = None
    timeout = _query_timeout(services)
    try:
        engine = await services.pool.get(prepared.datasource)
        async with engine.connect() as conn:
            thread_id = None
            try:
                async with asyncio.timeout(timeout):
                    await query_pipeline.require_current_user_grant(services, principal, prepared.datasource)
                    await conn.exec_driver_sql(
                        _literal_sql(databases.use_statement(prepared.database))
                    )
                    thread_id = await _connection_id(conn)
                    await query_pipeline.require_current_user_grant(services, principal, prepared.datasource)
                    columns, rows, masked_columns, truncated_reason = await conn.run_sync(
                        _read_batches, services, prepared
                    )
            except TimeoutError:
                await _kill_query(engine, thread_id)
                await _invalidate(conn)
                raise
        duration = await query_pipeline.conclude_success(
            services, prepared, len(rows)
        )
    except query_pipeline.GatewayError as exc:
        if not exc.audited:
            await query_pipeline.conclude_denied(services, prepared, exc.code, exc.message)
        raise _tool_error(exc.code, exc.message, request_id) from exc
    except TimeoutError as exc:
        message = t("mcp.query_timeout", seconds=timeout)
        await query_pipeline.conclude_error(services, prepared, exc, QUERY_TIMEOUT)
        raise _tool_error(QUERY_TIMEOUT, message, request_id) from exc
    except Exception as exc:  # noqa: BLE001
        code, message = query_pipeline.map_exception(exc, request_id)
        await query_pipeline.conclude_error(services, prepared, exc, code)
        if not principal.user_bound and _mysql_errno(exc) == 1146:
            table_name = _first_unqualified_table(prepared.decision.ast)
            candidates = await query_pipeline.suggest_databases(
                services,
                principal,
                prepared.datasource,
                table_name or "",
                prepared.database,
            )
            if candidates:
                message += t(
                    "mcp.table_not_found_suggestion",
                    table=table_name,
                    database=prepared.database,
                    candidates=t("label.list_sep").join(candidates),
                )
        raise _tool_error(code, message, request_id) from exc

    export, hint = await _handoff(
        services, principal, prepared, client_ip, sql, truncated_reason
    )
    return {
        "request_id": request_id,
        "datasource": prepared.datasource.name,
        "database": prepared.database,
        "statement_type": prepared.decision.statement_type,
        "columns": columns,
        "rows": rows,
        "row_count": len(rows),
        "duration_ms": duration,
        "masked_columns": masked_columns,
        "truncated": truncated_reason is not None,
        "truncated_reason": truncated_reason,
        "hint": hint,
        "export": export,
    }


async def _fetch_metadata(services, principal, ds, conn, query) -> list[tuple]:
    if query is None:
        return []
    await query_pipeline.require_current_user_grant(services, principal, ds)
    result = await conn.exec_driver_sql(query[0], tuple(query[1]))
    return list(result.fetchall())


def _scope_allowed_tables(
    scope: TokenScope, datasource_id: int
) -> tuple[list[tuple[str, str]] | None, list[str]]:
    """Return (explicit tables, whole-database grants); None for tables means every table of the datasource."""
    table_scope = scope.table_scope(datasource_id)
    if table_scope is None:
        return None, []
    databases, pairs = table_scope
    return sorted(pairs), sorted(databases)


def _scope_allowed_columns(
    scope: TokenScope, datasource_id: int
) -> tuple[list[tuple[str, str]], list[tuple[str, str, str]], list[str]] | None:
    table_scope = scope.table_scope(datasource_id)
    if table_scope is None:
        return None
    databases, tables = table_scope
    explicit = sorted(
        {
            (item.database, item.table, item.column)
            for item in scope.columns
            if item.datasource_id == datasource_id
        }
    )
    narrowed = {(item[0], item[1]) for item in explicit}
    return sorted(tables - narrowed), explicit, sorted(databases)


def _database_entries(available: list[databases.DatabasePolicy], *, user_bound: bool = False) -> list[dict]:
    entries = []
    for policy in available:
        entry = {"name": policy.name, "read_only": user_bound or policy.is_read_only}
        if policy.remark and not user_bound:
            entry["description"] = policy.remark
        entries.append(entry)
    return entries


async def search_objects(
    services,
    principal: Principal,
    client_ip: str,
    datasource: str,
    pattern: str,
    object_type: str = "all",
    database: str | None = None,
) -> dict:
    request_id = new_request_id()
    started = time.perf_counter()

    pattern = (pattern or "").strip()
    object_type = (object_type or "all").strip().lower()
    database = (database or "").strip() or None
    if not pattern or len(pattern) > PATTERN_LIMIT:
        message = t("mcp.arg_pattern_required", limit=PATTERN_LIMIT)
        await services.audit.record_denied(
            request_id, "mcp_tool", principal, None, "search_objects", None, client_ip,
            "INVALID_ARGUMENT", message, query_pipeline.elapsed_ms(started),
        )
        raise _tool_error("INVALID_ARGUMENT", message, request_id)
    if object_type not in OBJECT_TYPES:
        message = t("mcp.arg_object_type")
        await services.audit.record_denied(
            request_id, "mcp_tool", principal, None, "search_objects", None, client_ip,
            "INVALID_ARGUMENT", message, query_pipeline.elapsed_ms(started),
        )
        raise _tool_error("INVALID_ARGUMENT", message, request_id)
    if database and len(database) > DATABASE_LIMIT:
        message = t("mcp.arg_database_length", limit=DATABASE_LIMIT)
        await services.audit.record_denied(
            request_id, "mcp_tool", principal, None, "search_objects", None, client_ip,
            "INVALID_ARGUMENT", message, query_pipeline.elapsed_ms(started),
        )
        raise _tool_error("INVALID_ARGUMENT", message, request_id)

    ds = await _get_datasource(
        services, datasource, request_id, principal, client_ip, "search_objects", None, started
    )
    exposed, _policies, available = await query_pipeline.database_options(
        services, ds, principal.scope
    )
    await _database_denial(
        services,
        request_id,
        principal,
        ds,
        client_ip,
        "search_objects",
        database,
        exposed,
        available,
        started,
    )
    # With a database, search only it; otherwise search every usable database of the token (an empty list is always false, never no filter).
    search_scope: str | list[str] = database or [item.name for item in available]
    allowed_tables, unrestricted_databases = _scope_allowed_tables(
        principal.scope, ds.id
    )
    column_scope = _scope_allowed_columns(principal.scope, ds.id)
    await _start_audit(
        services,
        request_id,
        principal,
        ds,
        "search_objects",
        None,
        client_ip,
        database_name=database,
    )

    terms = introspect.tokenize(pattern)
    query_started = time.perf_counter()
    objects: list[tuple[int, dict]] = []
    truncated = False
    try:
        engine = await services.pool.get(ds)
        async with engine.connect() as conn:
            if object_type in ("all", "table"):
                rows = await _fetch_metadata(services, principal, ds,
                    conn,
                    introspect.search_tables_query(
                        terms,
                        search_scope,
                        allowed_tables,
                        unrestricted_databases=unrestricted_databases, include_comments=not principal.user_bound,
                    ),
                )
                truncated = truncated or len(rows) >= introspect.FETCH_LIMIT
                for table_schema, table_name, comment in rows:
                    if principal.user_bound:
                        if not principal.scope.allows_table(ds.id, table_schema, table_name):
                            continue
                        comment = ""
                    objects.append(
                        (
                            introspect.score(terms, table_name, comment),
                            {
                                "database": table_schema,
                                "table": table_name,
                                "type": "table",
                                "comment": comment,
                            },
                        )
                    )
            if object_type in ("all", "column"):
                rows = await _fetch_metadata(services, principal, ds,
                    conn,
                    introspect.search_columns_query(
                        terms,
                        search_scope,
                        allowed_tables,
                        column_scope,
                        unrestricted_databases=unrestricted_databases, include_comments=not principal.user_bound,
                    ),
                )
                truncated = truncated or len(rows) >= introspect.FETCH_LIMIT
                for table_schema, table_name, column_name, data_type, comment, _ in rows:
                    if principal.user_bound:
                        if not principal.scope.allows_column(ds.id, table_schema, table_name, column_name):
                            continue
                        comment = ""
                    objects.append(
                        (
                            introspect.score(
                                terms, column_name, comment, table_name=table_name
                            ),
                            {
                                "database": table_schema,
                                "table": table_name,
                                "type": "column",
                                "column": column_name,
                                "data_type": data_type,
                                "comment": comment,
                            },
                        )
                    )
        objects.sort(
            key=lambda item: (
                -item[0],
                item[1]["database"].lower(),
                item[1]["table"].lower(),
                item[1].get("column", "").lower(),
            )
        )
        if len(objects) > RESULT_LIMIT:
            truncated = True
            objects = objects[:RESULT_LIMIT]
        payload_objects = [item[1] for item in objects]
        duration = query_pipeline.elapsed_ms(query_started)
        await services.audit.mark_success(request_id, duration, len(objects))
    except AuditUnavailableError as exc:
        await services.audit.mark_error_best_effort(
            request_id, "AUDIT_UNAVAILABLE", t("error.audit.update_failed"), query_pipeline.elapsed_ms(query_started)
        )
        raise _tool_error("AUDIT_UNAVAILABLE", t("error.query.audit_unavailable_block"), request_id) from exc
    except Exception as exc:  # noqa: BLE001
        code, message = query_pipeline.map_exception(exc, request_id)
        await services.audit.mark_error_best_effort(
            request_id, code, error_detail(exc), query_pipeline.elapsed_ms(query_started)
        )
        raise _tool_error(code, message, request_id) from exc

    return {
        "request_id": request_id,
        "datasource": ds.name,
        "database": database,
        "databases": _database_entries(available, user_bound=principal.user_bound),
        "objects": payload_objects,
        "truncated": truncated,
    }


async def list_datasources(
    services,
    principal: Principal,
    client_ip: str,
) -> dict:
    request_id = new_request_id()
    await _start_audit(
        services, request_id, principal, None, "list_datasources", None, client_ip
    )

    query_started = time.perf_counter()
    try:
        items = []
        for item in await services.datasources.list_all():
            if not (item.enabled and principal.scope.allows_datasource(item.id)):
                continue
            try:
                await query_pipeline.require_current_user_grant(services, principal, item)
            except query_pipeline.GatewayError:
                continue
            _exposed, policies, available = await query_pipeline.database_options(
                services, item, principal.scope
            )
            items.append(
                {
                    "name": item.name,
                    "description": None if principal.user_bound else item.remark,
                    "default_database": next(
                        (p.name for p in available if p.name == item.default_database), None
                    ),
                    # Aggregate field independent of the token (A29/D70); check databases[] for per-database decisions.
                    "is_read_only": principal.user_bound or bool(item.is_read_only)
                    or all(policy.is_read_only for policy in policies),
                    "databases": _database_entries(available, user_bound=principal.user_bound),
                }
            )
        duration = query_pipeline.elapsed_ms(query_started)
        await services.audit.mark_success(request_id, duration, len(items))
    except AuditUnavailableError as exc:
        await services.audit.mark_error_best_effort(
            request_id, "AUDIT_UNAVAILABLE", t("error.audit.update_failed"), query_pipeline.elapsed_ms(query_started)
        )
        raise _tool_error("AUDIT_UNAVAILABLE", t("error.query.audit_unavailable_block"), request_id) from exc
    except Exception as exc:  # noqa: BLE001
        code, message = query_pipeline.map_exception(exc, request_id)
        await services.audit.mark_error_best_effort(
            request_id, code, error_detail(exc), query_pipeline.elapsed_ms(query_started)
        )
        raise _tool_error(code, message, request_id) from exc

    return {
        "request_id": request_id,
        "datasources": items,
        "count": len(items),
    }


async def describe_datasource(
    services,
    principal: Principal,
    client_ip: str,
    datasource: str,
    pattern: str | None = None,
    database: str | None = None,
    include_columns: bool = True,
    limit: int = 50,
) -> dict:
    request_id = new_request_id()
    started = time.perf_counter()

    pattern = (pattern or "").strip()
    database = (database or "").strip() or None
    if pattern and len(pattern) > PATTERN_LIMIT:
        message = t("mcp.arg_pattern_length", limit=PATTERN_LIMIT)
        await services.audit.record_denied(
            request_id, "mcp_tool", principal, None, "describe_datasource", None, client_ip,
            "INVALID_ARGUMENT", message, query_pipeline.elapsed_ms(started),
        )
        raise _tool_error("INVALID_ARGUMENT", message, request_id)
    if database and len(database) > DATABASE_LIMIT:
        message = t("mcp.arg_database_length", limit=DATABASE_LIMIT)
        await services.audit.record_denied(
            request_id, "mcp_tool", principal, None, "describe_datasource", None, client_ip,
            "INVALID_ARGUMENT", message, query_pipeline.elapsed_ms(started),
        )
        raise _tool_error("INVALID_ARGUMENT", message, request_id)
    if not 1 <= limit <= DESCRIBE_LIMIT_MAX:
        message = t("mcp.arg_limit_range", max=DESCRIBE_LIMIT_MAX)
        await services.audit.record_denied(
            request_id, "mcp_tool", principal, None, "describe_datasource", None, client_ip,
            "INVALID_ARGUMENT", message, query_pipeline.elapsed_ms(started),
        )
        raise _tool_error("INVALID_ARGUMENT", message, request_id)

    ds = await _get_datasource(
        services, datasource, request_id, principal, client_ip, "describe_datasource", None, started
    )
    exposed, policies, available = await query_pipeline.database_options(
        services, ds, principal.scope
    )
    await _database_denial(
        services,
        request_id,
        principal,
        ds,
        client_ip,
        "describe_datasource",
        database,
        exposed,
        available,
        started,
    )
    # Same rule as search_objects: with a database search only it, otherwise search every usable database.
    search_scope: str | list[str] = database or [item.name for item in available]
    allowed_tables, unrestricted_databases = _scope_allowed_tables(
        principal.scope, ds.id
    )
    column_scope = _scope_allowed_columns(principal.scope, ds.id)
    await _start_audit(
        services,
        request_id,
        principal,
        ds,
        "describe_datasource",
        None,
        client_ip,
        database_name=database,
    )

    terms = introspect.tokenize(pattern)
    query_started = time.perf_counter()
    try:
        engine = await services.pool.get(ds)
        async with engine.connect() as conn:
            table_rows = await _fetch_metadata(services, principal, ds,
                conn,
                introspect.search_tables_query(
                    terms,
                    search_scope,
                    allowed_tables,
                    unrestricted_databases=unrestricted_databases, include_comments=not principal.user_bound,
                ),
            )
            matched: dict[tuple[str, str], str] = {
                (schema, table): "" if principal.user_bound else comment
                for schema, table, comment in table_rows
                if not principal.user_bound or principal.scope.allows_table(ds.id, schema, table)
            }
            column_hits: set[tuple[str, str]] = set()
            column_table_rows = await _fetch_metadata(services, principal, ds,
                conn,
                introspect.describe_column_tables_query(
                    terms,
                    search_scope,
                    allowed_tables,
                    column_scope=column_scope,
                    unrestricted_databases=unrestricted_databases, include_comments=not principal.user_bound,
                ),
            )
            if terms:
                truncated = len(column_table_rows) >= introspect.FETCH_LIMIT
                for schema, table, comment in column_table_rows:
                    if principal.user_bound and not principal.scope.allows_table(ds.id, schema, table):
                        continue
                    matched.setdefault((schema, table), "" if principal.user_bound else comment)
                    column_hits.add((schema, table))
            else:
                truncated = False

            ordered = sorted(
                matched.items(),
                key=lambda item: (
                    -(
                        introspect.score(terms, item[0][1], item[1])
                        + (10 if item[0] in column_hits else 0)
                    ),
                    item[0][0].lower(),
                    item[0][1].lower(),
                ),
            )
            truncated = (
                truncated
                or len(table_rows) >= introspect.FETCH_LIMIT
                or len(ordered) > limit
            )
            selected = ordered[:limit]
            tables = [
                {"database": schema, "table": table, "comment": comment}
                for (schema, table), comment in selected
            ]
            if include_columns and selected:
                refs = [key for key, _ in selected]
                rows = await _fetch_metadata(services, principal, ds,
                    conn,
                    introspect.columns_for_tables_query(
                        refs, column_scope, limit=DESCRIBE_COLUMNS_TOTAL + 1, include_comments=not principal.user_bound
                    ),
                )
                buckets: dict[tuple[str, str], list[dict]] = {ref: [] for ref in refs}
                total = 0
                for (
                    schema,
                    table,
                    column,
                    data_type,
                    is_nullable,
                    column_key,
                    comment,
                    _,
                ) in rows:
                    if principal.user_bound:
                        if not principal.scope.allows_column(ds.id, schema, table, column):
                            continue
                        comment = ""
                    if total >= DESCRIBE_COLUMNS_TOTAL:
                        truncated = True
                        break
                    bucket = buckets.get((schema, table))
                    if bucket is None:
                        continue
                    if len(bucket) >= DESCRIBE_COLUMNS_PER_TABLE:
                        truncated = True
                        continue
                    bucket.append(
                        {
                            "name": column,
                            "data_type": data_type,
                            "nullable": str(is_nullable).upper() == "YES",
                            "primary_key": str(column_key).upper() == "PRI",
                            "comment": comment,
                        }
                    )
                    total += 1
                for item in tables:
                    item["columns"] = buckets.get(
                        (item["database"], item["table"]), []
                    )
        duration = query_pipeline.elapsed_ms(query_started)
        await services.audit.mark_success(request_id, duration, len(tables))
    except AuditUnavailableError as exc:
        await services.audit.mark_error_best_effort(
            request_id, "AUDIT_UNAVAILABLE", t("error.audit.update_failed"), query_pipeline.elapsed_ms(query_started)
        )
        raise _tool_error("AUDIT_UNAVAILABLE", t("error.query.audit_unavailable_block"), request_id) from exc
    except Exception as exc:  # noqa: BLE001
        code, message = query_pipeline.map_exception(exc, request_id)
        await services.audit.mark_error_best_effort(
            request_id, code, error_detail(exc), query_pipeline.elapsed_ms(query_started)
        )
        raise _tool_error(code, message, request_id) from exc

    return {
        "request_id": request_id,
        "datasource": ds.name,
        "description": None if principal.user_bound else getattr(ds, "remark", None),
        "default_database": next((p.name for p in available if p.name == ds.default_database), None),
        "is_read_only": principal.user_bound or bool(ds.is_read_only)
        or all(policy.is_read_only for policy in policies),
        "databases": _database_entries(available, user_bound=principal.user_bound),
        "tables": tables,
        "truncated": truncated,
    }
