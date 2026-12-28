"""Shared DML execution for every channel (MCP and the MySQL export channel).

Policy, scope and audit start remain in ``app.query.pipeline``; this module owns only the
transactional execution, row-limit rollback and timeout kill so both channels behave identically.
"""

from __future__ import annotations

import asyncio
import logging
import time
from contextlib import nullcontext

from app.datasources import databases
from app.errors import AuditUnavailableError
from app.i18n import t
from app.query import pipeline as query_pipeline
from app.sanitize import error_detail

logger = logging.getLogger(__name__)

KILL_TIMEOUT_SECONDS = 5
QUERY_TIMEOUT = "QUERY_TIMEOUT"
WRITE_LIMIT_EXCEEDED = "WRITE_LIMIT_EXCEEDED"


def literal_sql(statement: str) -> str:
    """exec_driver_sql hands the DBAPI an empty tuple even without bound parameters, and
    aiomysql then runs "%" formatting over the statement; literal percent signs must be doubled."""
    return statement.replace("%", "%%")


class WriteLimitExceeded(Exception):
    """Raised inside the transaction so that engine.begin() rolls the write back."""

    def __init__(self, rows: int, limit: int) -> None:
        super().__init__("write affected rows over limit")
        self.rows = rows
        self.limit = limit


async def connection_id(conn) -> int | None:
    value = (await conn.exec_driver_sql("SELECT CONNECTION_ID()")).scalar()
    return int(value) if value is not None else None


async def kill_query(engine, thread_id: int | None) -> None:
    """Abort the upstream statement from another connection; best-effort, never raises."""
    if thread_id is None:
        return
    try:
        async with asyncio.timeout(KILL_TIMEOUT_SECONDS):
            async with engine.connect() as killer:
                await killer.exec_driver_sql(f"KILL QUERY {int(thread_id)}")
    except Exception:  # noqa: BLE001 - a failed abort must not hide the timeout
        logger.warning("写操作超时后 KILL QUERY 失败 thread_id=%s", thread_id)


async def invalidate(conn) -> None:
    """Discard a cancelled connection so the pool never reuses it with pending results."""
    try:
        await conn.invalidate()
    except Exception:  # noqa: BLE001 - invalidation is best-effort
        logger.warning("写操作超时后连接回收失败")


async def execute_write(
    services,
    prepared,
    *,
    timeout: float | None,
    max_affected_rows: int,
) -> tuple[int, int]:
    """Run one DML statement and return (affected rows, duration ms).

    Raises ``query_pipeline.GatewayError`` (audited=True) for row-limit, timeout, audit and
    database failures so channel adapters only map codes to their own error shape.
    """
    request_id = prepared.request_id
    started = time.perf_counter()
    row_count = 0
    try:
        engine = await services.pool.get(prepared.datasource)
        async with engine.begin() as conn:
            thread_id = None
            try:
                scope = asyncio.timeout(timeout) if timeout else nullcontext()
                async with scope:
                    await conn.exec_driver_sql(
                        literal_sql(databases.use_statement(prepared.database))
                    )
                    thread_id = await connection_id(conn)
                    result = await conn.exec_driver_sql(literal_sql(prepared.exec_sql))
                    row_count = max(int(result.rowcount or 0), 0)
                    if max_affected_rows and row_count > max_affected_rows:
                        raise WriteLimitExceeded(row_count, max_affected_rows)
            except TimeoutError:
                await kill_query(engine, thread_id)
                await invalidate(conn)
                raise
            duration = query_pipeline.elapsed_ms(started)
            await services.audit.mark_success(request_id, duration, row_count)
    except WriteLimitExceeded as exc:
        message = t("mcp.write_limit_exceeded", rows=exc.rows, limit=exc.limit)
        await services.audit.mark_error_best_effort(
            request_id, WRITE_LIMIT_EXCEEDED, message, query_pipeline.elapsed_ms(started)
        )
        raise query_pipeline.GatewayError(
            WRITE_LIMIT_EXCEEDED,
            message,
            audit_status="error",
            request_id=request_id,
            audited=True,
        ) from exc
    except TimeoutError as exc:
        message = t("mcp.query_timeout", seconds=timeout)
        await services.audit.mark_error_best_effort(
            request_id, QUERY_TIMEOUT, message, query_pipeline.elapsed_ms(started)
        )
        raise query_pipeline.GatewayError(
            QUERY_TIMEOUT,
            message,
            audit_status="error",
            request_id=request_id,
            audited=True,
        ) from exc
    except AuditUnavailableError as exc:
        await services.audit.mark_error_best_effort(
            request_id, "AUDIT_UNAVAILABLE", t("error.audit.update_failed"), query_pipeline.elapsed_ms(started)
        )
        raise query_pipeline.GatewayError(
            "AUDIT_UNAVAILABLE",
            t("error.query.audit_unavailable_block"),
            audit_status="error",
            request_id=request_id,
            audited=True,
        ) from exc
    except query_pipeline.GatewayError:
        raise
    except Exception as exc:  # noqa: BLE001
        code, message = query_pipeline.map_exception(exc, request_id)
        await services.audit.mark_error_best_effort(
            request_id, code, error_detail(exc), query_pipeline.elapsed_ms(started)
        )
        raise query_pipeline.GatewayError(
            code,
            message,
            audit_status="error",
            request_id=request_id,
            audited=True,
        ) from exc
    return row_count, duration