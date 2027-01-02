"""Bounded execution and hash-join merge for the cross-instance join tool.

The planner has already verified both sides and produced an immutable ``JoinPlan``. This
module owns only serial connection borrowing, streaming reads, parameterized right batches,
budget accounting, timeout/kill handling, and the in-memory hash match. No key values or row
values are ever logged or written to audit text.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import date, datetime, time as dt_time, timedelta
from decimal import Decimal
from typing import Any, Awaitable, Callable

from app.i18n import t
from app.masking.engine import apply as apply_masking
from app.query import write as write_exec
from app.query.join_plan import (
    MAX_ROW_WIDTH_BYTES,
    STAGE_FINALIZE,
    STAGE_LEFT_READ,
    STAGE_MERGE,
    STAGE_RIGHT_READ,
    JoinError,
    JoinLimits,
    JoinPlan,
    JoinSidePlan,
)
from app.sanitize import json_safe, map_db_error

logger = logging.getLogger(__name__)

LEFT_BATCH_SIZE = 32
CLEANUP_TIMEOUT_SECONDS = 0.5
RIGHT_FETCH_MAX_ROWS = 8

Revalidate = Callable[[JoinPlan, str], Awaitable[None]]


def timeout_error(stage: str, limits: JoinLimits) -> JoinError:
    return JoinError(
        "QUERY_TIMEOUT",
        t("error.join.timeout", seconds=limits.timeout_seconds),
        stage=stage,
        status="error",
    )


def limit_error(message_key: str, stage: str, **params: Any) -> JoinError:
    return JoinError(
        "JOIN_LIMIT_EXCEEDED",
        t(message_key, **params),
        stage=stage,
        status="error",
    )


def result_invalid(stage: str) -> JoinError:
    return JoinError(
        "JOIN_RESULT_INVALID",
        t("error.join.result_invalid"),
        stage=stage,
        status="error",
    )


def remaining(deadline: float, limits: JoinLimits, stage: str) -> float:
    left = deadline - time.monotonic()
    if left <= 0:
        raise timeout_error(stage, limits)
    return left


def _value_bytes(value: Any) -> int:
    if value is None:
        return 1
    if isinstance(value, bool):
        return 1
    if isinstance(value, (int, float)):
        return 8
    if isinstance(value, str):
        return len(value.encode("utf-8", errors="replace"))
    if isinstance(value, (bytes, bytearray)):
        return len(value)
    if isinstance(value, Decimal):
        return len(str(value).encode("utf-8"))
    if isinstance(value, (datetime, date, dt_time)):
        return len(value.isoformat().encode("utf-8"))
    if isinstance(value, timedelta):
        return len(str(value).encode("utf-8"))
    try:
        return len(json.dumps(json_safe(value), ensure_ascii=False).encode("utf-8"))
    except Exception:  # noqa: BLE001 - conservative estimate only
        return 32


def row_bytes(row: Any) -> int:
    """Conservative row footprint with per-cell container overhead."""
    return 64 + sum(16 + _value_bytes(value) for value in row)


@dataclass
class JoinBudget:
    limit: int
    used: int = 0
    by_kind: dict[str, int] = field(default_factory=dict)

    def add(self, kind: str, amount: int, *, stage: str) -> None:
        amount = max(0, int(amount))
        if self.used + amount > self.limit:
            self.by_kind[kind] = self.by_kind.get(kind, 0) + amount
            self.used += amount
            raise limit_error("error.join.limit_budget", stage)
        self.used += amount
        self.by_kind[kind] = self.by_kind.get(kind, 0) + amount


def _mask_rows(plan: JoinSidePlan, rows: list[tuple], mask_key: bytes) -> list[list]:
    if not rows:
        return []
    masked, _names = apply_masking(
        plan.mask_plan, list(plan.internal_columns), rows, mask_key
    )
    return masked


def _valid_key(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _timeout_stage_error(stage: str, limits: JoinLimits) -> JoinError:
    return timeout_error(stage, limits)


def _db_error_code(exc: BaseException) -> str:
    from app.errors import DataSourceConnectionError
    from sqlalchemy.exc import SQLAlchemyError

    if isinstance(exc, DataSourceConnectionError):
        return "DB_UNAVAILABLE"
    if isinstance(exc, SQLAlchemyError):
        code, _message = map_db_error(exc)
        return code
    if type(exc).__module__.split(".", 1)[0] in {"pymysql", "aiomysql"}:
        code, _message = map_db_error(exc)
        return code
    return "DB_ERROR"


async def _kill_query(engine, thread_id: int | None) -> None:
    if engine is None or thread_id is None:
        return
    try:
        async with asyncio.timeout(CLEANUP_TIMEOUT_SECONDS):
            await write_exec.kill_query(engine, thread_id)
    except Exception:  # noqa: BLE001 - bounded best-effort abort
        logger.warning("关联查询 KILL QUERY 清理超时或失败")


async def _close(conn) -> None:
    if conn is None:
        return
    try:
        async with asyncio.timeout(CLEANUP_TIMEOUT_SECONDS):
            await conn.close()
    except TimeoutError:
        logger.warning("关联查询关闭连接超时")
        await _invalidate(conn)
    except Exception:  # noqa: BLE001 - cleanup is best effort
        logger.warning("关联查询关闭连接失败")


async def _invalidate(conn) -> None:
    if conn is None:
        return
    try:
        async with asyncio.timeout(CLEANUP_TIMEOUT_SECONDS):
            await write_exec.invalidate(conn)
    except Exception:  # noqa: BLE001
        logger.warning("关联查询作废连接失败")


async def _connection_id(conn) -> int | None:
    try:
        return await write_exec.connection_id(conn)
    except Exception:  # noqa: BLE001 - only needed for timeout kill
        return None


def _read_left_sync(
    sync_conn,
    side: JoinSidePlan,
    mask_key: bytes,
    limits: JoinLimits,
    budget: JoinBudget,
    state: dict[str, Any] | None = None,
) -> list[tuple[list, int | None]]:
    """Synchronous streaming body executed inside AsyncConnection.run_sync."""
    result = sync_conn.exec_driver_sql(
        side.query_sql,
        side.parameters,
        execution_options={"stream_results": True, "max_row_buffer": LEFT_BATCH_SIZE},
    )
    rows: list[tuple[list, int | None]] = []
    raw_count = 0
    try:
        while True:
            available = max(1, (budget.limit - budget.used) // max(1, side.estimated_row_bytes))
            batch = result.fetchmany(min(LEFT_BATCH_SIZE, available, limits.max_left_rows + 1 - raw_count))
            if not batch:
                return rows
            if raw_count + len(batch) > limits.max_left_rows:
                # LIMIT L+1 is exhausted. Close the unbuffered cursor while its
                # connection is live, before read_left invalidates it on overflow.
                break
            if any(len(row) != len(side.internal_columns) for row in batch):
                raise result_invalid(STAGE_LEFT_READ)
            keys: list[int | None] = []
            for row in batch:
                if row_bytes(row) > MAX_ROW_WIDTH_BYTES:
                    raise limit_error("error.join.limit_width", STAGE_LEFT_READ)
                raw_key = row[side.key_index]
                if raw_key is not None and not _valid_key(raw_key):
                    raise result_invalid(STAGE_LEFT_READ)
                keys.append(raw_key)
            masked = _mask_rows(side, [tuple(row) for row in batch], mask_key)
            raw_count += len(masked)
            for raw_row, masked_row, raw_key in zip(batch, masked, keys):
                budget.add(
                    "left_rows",
                    max(row_bytes(raw_row), row_bytes(masked_row)),
                    stage=STAGE_LEFT_READ,
                )
                rows.append((masked_row, raw_key))
                if state is not None:
                    state["left_rows"] = raw_count
    except BaseException:
        try:
            sync_conn.invalidate()
        except Exception:  # noqa: BLE001
            pass
        raise
    finally:
        try:
            result.close()
        except Exception:  # noqa: BLE001
            logger.warning("关联查询关闭左结果集失败")
    raise limit_error("error.join.limit_rows", STAGE_LEFT_READ, limit=limits.max_left_rows)


async def read_left(
    services,
    datasource,
    plan: JoinPlan,
    deadline: float,
    budget: JoinBudget,
    revalidate: Revalidate,
    *,
    metrics: Any = None,
    state: dict[str, Any] | None = None,
) -> list[tuple[list, int | None]]:
    """Stream the left side in 32-row batches; reject row L+1 or budget overflow outright."""
    side = plan.left
    limits = plan.limits
    rem = remaining(deadline, limits, STAGE_LEFT_READ)
    engine = None
    conn = None
    thread_id: int | None = None
    sent = False
    try:
        async with asyncio.timeout(rem):
            engine = await services.pool.get(datasource)
            conn = await engine.connect()
            # Planned SQL already qualifies every table as `database`.`table`, no USE needed.
            thread_id = await _connection_id(conn)
            await revalidate(plan, STAGE_LEFT_READ)
            remaining(deadline, limits, STAGE_LEFT_READ)
            if state is not None:
                state["left_attempted_batches"] = 1
            sent = True
            rows = await conn.run_sync(
                _read_left_sync, side, services.mask_key, limits, budget, state
            )
        return rows
    except asyncio.CancelledError:
        if sent:
            await _kill_query(engine, thread_id)
        await _invalidate(conn)
        raise
    except TimeoutError as exc:
        if sent:
            await _kill_query(engine, thread_id)
        await _invalidate(conn)
        raise _timeout_stage_error(STAGE_LEFT_READ, limits) from exc
    except JoinError:
        if conn is not None:
            await _invalidate(conn)
        raise
    except Exception as exc:  # noqa: BLE001 - normalize without driver details
        if conn is not None:
            await _invalidate(conn)
        code = _db_error_code(exc)
        raise JoinError(
            code,
            t("error.join.db_unavailable" if code == "DB_UNAVAILABLE" else "error.join.db_error"),
            stage=STAGE_LEFT_READ,
            status="error",
        ) from exc
    finally:
        await _close(conn)


def collect_keys(rows: list[tuple[list, int | None]], budget: JoinBudget) -> list[int]:
    """Distinct non-null keys in first-appearance order; no NULLs reach the right side."""
    keys: list[int] = []
    seen: set[int] = set()
    for _values, key in rows:
        if key is None or key in seen:
            continue
        seen.add(key)
        keys.append(key)
        budget.add("keys", 48, stage=STAGE_MERGE)
    return keys


def right_batch_statement(side: JoinSidePlan, size: int) -> str:
    if size <= 0:
        raise ValueError("batch size must be positive")
    placeholders = ", ".join(["%s"] * size)
    return f"{side.query_sql}({placeholders})"


def _read_right_sync(
    sync_conn,
    side: JoinSidePlan,
    batch: tuple[int, ...],
    mask_key: bytes,
    budget: JoinBudget,
) -> list[tuple[int, tuple]]:
    """Stream at most len(batch)+1 rows in small budget-aware chunks, accounting each chunk."""
    statement = right_batch_statement(side, len(batch))
    result = sync_conn.exec_driver_sql(
        statement,
        tuple(batch),
        execution_options={
            "stream_results": True,
            "max_row_buffer": RIGHT_FETCH_MAX_ROWS,
        },
    )
    try:
        batch_set = set(batch)
        local_seen: set[int] = set()
        pairs: list[tuple[int, tuple]] = []
        total_fetched = 0
        estimated_row = max(1, int(side.estimated_row_bytes or 0))
        while True:
            remaining_budget = budget.limit - budget.used
            # Keep low-budget reads to one row at a time; only larger budgets fetch small chunks.
            max_chunk = RIGHT_FETCH_MAX_ROWS
            if remaining_budget < 4 * MAX_ROW_WIDTH_BYTES:
                max_chunk = 1
            elif remaining_budget < 16 * MAX_ROW_WIDTH_BYTES:
                max_chunk = min(max_chunk, 2)
            if remaining_budget <= 0:
                chunk_size = 1
            else:
                chunk_size = max(1, min(max_chunk, remaining_budget // estimated_row))
            chunk = result.fetchmany(min(chunk_size, len(batch) + 1 - total_fetched))
            if not chunk:
                break
            if total_fetched + len(chunk) > len(batch):
                raise result_invalid(STAGE_RIGHT_READ)
            if any(len(row) != len(side.internal_columns) for row in chunk):
                raise result_invalid(STAGE_RIGHT_READ)
            chunk_keys: list[int] = []
            for row in chunk:
                if row_bytes(row) > MAX_ROW_WIDTH_BYTES:
                    raise limit_error("error.join.limit_width", STAGE_RIGHT_READ)
                raw_key = row[side.key_index]
                if not _valid_key(raw_key):
                    raise result_invalid(STAGE_RIGHT_READ)
                if raw_key not in batch_set or raw_key in local_seen:
                    raise result_invalid(STAGE_RIGHT_READ)
                local_seen.add(raw_key)
                chunk_keys.append(raw_key)
            budget.add(
                "batch_buffer",
                sum(row_bytes(row) for row in chunk),
                stage=STAGE_RIGHT_READ,
            )
            masked = _mask_rows(side, [tuple(row) for row in chunk], mask_key)
            for raw_row, masked_row, raw_key in zip(chunk, masked, chunk_keys):
                budget.add(
                    "right_rows",
                    max(row_bytes(raw_row), row_bytes(masked_row)),
                    stage=STAGE_RIGHT_READ,
                )
                pairs.append((raw_key, tuple(masked_row)))
            total_fetched += len(chunk)
        return pairs
    except BaseException:
        try:
            sync_conn.invalidate()
        except Exception:  # noqa: BLE001
            pass
        raise
    finally:
        try:
            result.close()
        except Exception:  # noqa: BLE001
            logger.warning("关联查询关闭右结果集失败")


async def read_right_batches(
    services,
    datasource,
    plan: JoinPlan,
    keys: list[int],
    deadline: float,
    budget: JoinBudget,
    revalidate: Revalidate,
    request_id: str,
    *,
    metrics: Any = None,
    state: dict[str, Any] | None = None,
) -> tuple[dict[int, tuple], int, list[int], float]:
    """Fetch right batches with exactly B driver placeholders; return (table, batches, counts, ms)."""
    side = plan.right
    limits = plan.limits
    batch_size = limits.batch_size
    table: dict[int, tuple] = {}
    seen_keys: set[int] = set()
    batch_counts: list[int] = []
    started = time.perf_counter()
    if not keys:
        if metrics is not None:
            try:
                metrics.mcp_join_batches.observe(0)
            except Exception:  # noqa: BLE001
                pass
        return table, 0, batch_counts, 0.0
    attempted = 0

    def _write_progress() -> None:
        if state is None:
            return
        state["right_attempted_batches"] = attempted
        state["right_rows"] = len(table)
        state["right_batches"] = len(batch_counts)
        state["right_counts"] = list(batch_counts)
        state["right_duration_ms"] = int(round((time.perf_counter() - started) * 1000))

    for offset in range(0, len(keys), batch_size):
        batch = keys[offset : offset + batch_size]
        # Reserve known overhead before sending any keys, including on a partial last batch.
        budget.add("batch_buffer", len(batch) * 64, stage=STAGE_RIGHT_READ)
        # Re-check credentials/grants/route/target sources/rules before every batch.
        revalidate_rem = remaining(deadline, limits, STAGE_RIGHT_READ)
        try:
            async with asyncio.timeout(revalidate_rem):
                await revalidate(plan, STAGE_RIGHT_READ)
        except TimeoutError as exc:
            raise _timeout_stage_error(STAGE_RIGHT_READ, limits) from exc
        rem = remaining(deadline, limits, STAGE_RIGHT_READ)
        engine = None
        conn = None
        thread_id: int | None = None
        sent = False
        try:
            async with asyncio.timeout(rem):
                engine = await services.pool.get(datasource)
                conn = await engine.connect()
                thread_id = await _connection_id(conn)
                # Waiting for a pooled connection can be long: re-check access after the
                # session is initialized and immediately before sending any business SQL.
                recheck_rem = remaining(deadline, limits, STAGE_RIGHT_READ)
                async with asyncio.timeout(recheck_rem):
                    await revalidate(plan, STAGE_RIGHT_READ)
                remaining(deadline, limits, STAGE_RIGHT_READ)
                attempted += 1
                _write_progress()
                sent = True
                pairs = await conn.run_sync(
                    _read_right_sync, side, tuple(batch), services.mask_key, budget
                )
                for raw_key, masked_row in pairs:
                    if raw_key in seen_keys or raw_key in table:
                        raise result_invalid(STAGE_RIGHT_READ)
                    seen_keys.add(raw_key)
                    table[raw_key] = masked_row
            batch_counts.append(len(batch))
            _write_progress()
            # Template and count only; never log key values or bound arguments.
            logger.info(
                "channel=mcp join_right_batch request_id=%s batch=%s size=%s template=%s",
                request_id,
                len(batch_counts),
                len(batch),
                side.sql_template,
            )
        except asyncio.CancelledError:
            if sent:
                await _kill_query(engine, thread_id)
            await _invalidate(conn)
            _write_progress()
            raise
        except TimeoutError as exc:
            if sent:
                await _kill_query(engine, thread_id)
            await _invalidate(conn)
            _write_progress()
            raise _timeout_stage_error(STAGE_RIGHT_READ, limits) from exc
        except JoinError:
            if conn is not None:
                await _invalidate(conn)
            _write_progress()
            raise
        except Exception as exc:  # noqa: BLE001
            if conn is not None:
                await _invalidate(conn)
            _write_progress()
            code = _db_error_code(exc)
            raise JoinError(
                code,
                t("error.join.db_unavailable" if code == "DB_UNAVAILABLE" else "error.join.db_error"),
                stage=STAGE_RIGHT_READ,
                status="error",
            ) from exc
        finally:
            await _close(conn)
    if metrics is not None:
        try:
            metrics.mcp_join_batches.observe(len(batch_counts))
        except Exception:  # noqa: BLE001
            pass
    return table, len(batch_counts), batch_counts, (time.perf_counter() - started) * 1000


def merge_rows(
    plan: JoinPlan,
    left_rows: list[tuple[list, int | None]],
    right_table: dict[int, tuple],
    budget: JoinBudget,
) -> list[list]:
    """Left-outer/inner hash merge in original left order; keys compare as raw integers."""
    left = plan.left
    right = plan.right
    left_keep = (
        len(left.visible_columns) if left.hidden_key else len(left.internal_columns)
    )
    right_keep = (
        len(right.visible_columns) if right.hidden_key else len(right.internal_columns)
    )
    null_right = [None] * right_keep
    merged: list[list] = []
    for left_values, key in left_rows:
        hit = key is not None and key in right_table
        if not hit and plan.join_type == "inner":
            continue
        left_part = list(left_values[:left_keep])
        if hit:
            right_part = list(right_table[key][:right_keep])
        else:
            right_part = list(null_right)
        row = [json_safe(value) for value in (*left_part, *right_part)]
        budget.add("result_rows", row_bytes(row), stage=STAGE_MERGE)
        merged.append(row)
    return merged


def masked_column_names(plan: JoinPlan) -> list[str]:
    names: list[str] = []
    left = plan.left
    right = plan.right
    for index, name in enumerate(left.visible_columns):
        if left.masked_flags[index]:
            names.append(f"left.{name}")
    for index, name in enumerate(right.visible_columns):
        if right.masked_flags[index]:
            names.append(f"right.{name}")
    return names


def result_column_names(plan: JoinPlan) -> list[str]:
    return [f"left.{name}" for name in plan.left.visible_columns] + [
        f"right.{name}" for name in plan.right.visible_columns
    ]


def serialize_result(response: dict) -> str:
    """Serialize exactly like FastMCP's unstructured TextContent for dict-returning tools."""
    import pydantic_core

    return pydantic_core.to_json(response, fallback=str, indent=2).decode("utf-8")


def check_result_bytes(response: dict, limits: JoinLimits) -> None:
    size = len(serialize_result(response).encode("utf-8"))
    if size > limits.max_result_bytes:
        raise limit_error("error.join.limit_result", STAGE_FINALIZE)
