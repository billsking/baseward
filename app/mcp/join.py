"""MCP adapter and full audit lifecycle for the cross-instance join query tool."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any
from uuid import uuid4

from mcp.server.fastmcp.exceptions import ToolError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlglot.errors import SqlglotError

from app.audit.service import AuditUnavailableError, _audit_request_id
from app.clock import utcnow
from app.datasources.pool import DataSourcePool
from app.db.models import (
    ApiToken,
    DataSource,
    DataSourceDatabase,
    MaskingRule,
    ShortCredential,
    TokenScopeRow,
)
from app.masking.rules import ManualRule
from app.i18n import t, translate_error
from app.netip import ip_matches
from app.observability import new_request_id
from app.query import join as join_exec
from app.query.join_plan import (
    LEFT,
    MAX_COLUMNS,
    MAX_IDENTIFIER_LENGTH,
    MAX_SQL_BYTES,
    RIGHT,
    STAGE_FINALIZE,
    STAGE_INTENT,
    STAGE_LEFT_READ,
    STAGE_MERGE,
    STAGE_METADATA,
    STAGE_PLAN,
    STAGE_PREFLIGHT,
    STAGE_RIGHT_READ,
    JoinError,
    JoinPlan,
    build_join_plan,
    effective_join_limits,
    match_join_route,
    parse_join_request,
    preflight_join,
)
from app.query.pipeline import elapsed_ms

logger = logging.getLogger(__name__)

FAILURE_AUDIT_TIMEOUT_SECONDS = 2.0


def input_schema(texts: dict[str, str]) -> dict:
    """Describe the wire contract without moving validation ahead of admission and audit."""
    def obj(**fields):
        return {
            "type": "object", "properties": fields, "additionalProperties": False,
            "required": [key for key in fields if key != "database"],
        }

    source = {"type": "string", "minLength": 1, "maxLength": 255}
    database = {"type": ["string", "null"], "maxLength": 128}
    name = {"type": "string", "minLength": 1, "maxLength": MAX_IDENTIFIER_LENGTH}
    return obj(
        left=obj(datasource=source, database=database, sql={
            "type": "string", "minLength": 1, "maxLength": MAX_SQL_BYTES,
            "examples": ["SELECT id FROM orders WHERE status = 'failed' ORDER BY id"],
        }),
        right=obj(datasource=source, database=database, table=name, columns={
            "type": "array", "items": name, "minItems": 1, "maxItems": MAX_COLUMNS, "uniqueItems": True,
        }),
        join=obj(
            type={"type": "string", "enum": ["left", "inner"]},
            left_key={**name, "description": texts["join.left_key"], "examples": ["user_id"]},
            right_key={**name, "description": texts["join.right_key"], "examples": ["id"]},
        ),
    )


async def reject_arguments(services, principal, client_ip, message, metrics):
    await _record_early_failure(
        services, request_id=_audit_request_id(new_request_id()), principal=principal, client_ip=client_ip,
        error=JoinError("INVALID_ARGUMENT", message, stage=STAGE_PREFLIGHT, status="denied"),
        started=time.perf_counter(), sql_text=None, metrics=metrics,
    )


def _tool_error(code: str, message: str, request_id: str) -> ToolError:
    payload = {
        "error": {
            "code": code,
            "message": translate_error(message),
            "request_id": request_id,
        }
    }
    return ToolError(json.dumps(payload, ensure_ascii=False))


def _left_sql_for_audit(left: object) -> str | None:
    if isinstance(left, dict):
        value = left.get("sql")
        if isinstance(value, str):
            return value[:MAX_SQL_BYTES]
    return None


def _observe_stage(metrics: Any, stage: str, started: float) -> None:
    if metrics is None:
        return
    try:
        metrics.mcp_join_stage_duration.labels(stage).observe(
            max(0.0, time.perf_counter() - started)
        )
    except Exception:  # noqa: BLE001
        pass


def _observe_failure(metrics: Any, stage: str, code: str, status: str) -> None:
    if metrics is None:
        return
    try:
        metrics.mcp_join_failures.labels(stage, code).inc()
        if code == "JOIN_LIMIT_EXCEEDED":
            result = "limited"
        elif code == "QUERY_TIMEOUT":
            result = "timeout"
        elif status == "denied":
            result = "denied"
        elif status == "interrupted":
            result = "interrupted"
        else:
            result = "error"
        metrics.mcp_join_requests.labels(result).inc()
    except Exception:  # noqa: BLE001
        pass


def _observe_success(
    metrics: Any,
    *,
    left_rows: int,
    right_rows: int,
    keys: int,
    budget: join_exec.JoinBudget,
    stage_times: dict[str, float],
) -> None:
    if metrics is None:
        return
    try:
        metrics.mcp_join_rows.labels(LEFT).observe(left_rows)
        metrics.mcp_join_rows.labels(RIGHT).observe(right_rows)
        metrics.mcp_join_distinct_keys.observe(keys)
        for kind, amount in budget.by_kind.items():
            if kind in {"left_rows", "keys", "batch_buffer", "right_rows", "result_rows"}:
                metrics.mcp_join_work_bytes.labels(kind).observe(amount)
        metrics.mcp_join_requests.labels("success").inc()
    except Exception:  # noqa: BLE001
        pass


class _AccessChanged(Exception):
    pass


def _preflight_unexpected_error(exc: BaseException, request_id: str) -> JoinError:
    """Map parser/management-store/internal failures to whitelisted, non-leaking codes."""
    if isinstance(exc, SqlglotError):
        return JoinError(
            "SQL_PARSE_ERROR",
            t("error.join.sql_parse_error"),
            stage=STAGE_PREFLIGHT,
            status="denied",
        )
    from app.query.join_plan import _classify_db_error

    is_db = isinstance(exc, SQLAlchemyError) or type(exc).__module__.split(".", 1)[0] in {
        "pymysql",
        "aiomysql",
    }
    code = _classify_db_error(exc) if is_db else "INTERNAL_ERROR"
    return JoinError(
        code,
        t("error.join.internal_error", request_id=request_id),
        stage=STAGE_PREFLIGHT,
        status="error",
    )


async def _record_early_failure(
    services,
    *,
    request_id: str,
    principal,
    client_ip: str,
    error: JoinError,
    started: float,
    sql_text: str | None,
    metrics: Any,
) -> None:
    """Write the pre-intent audit row (best effort, bounded) and raise the safe tool error."""
    recorded_id: str | None = None
    try:
        async with asyncio.timeout(FAILURE_AUDIT_TIMEOUT_SECONDS):
            recorded_id = await services.audit.record_join_denied(
                request_id,
                principal,
                client_ip,
                error.code,
                error.message,
                elapsed_ms(started),
                sql_text,
                status=error.status,
            )
    except Exception as exc:  # noqa: BLE001 - audit failure must not leak or mask the safe error
        logger.warning(
            "channel=mcp join_early_audit_failed request_id=%s code=%s error_type=%s",
            request_id,
            error.code,
            type(exc).__name__,
        )
    # If the write did not confirm an audit row of our own, the inbound
    # correlation ID might belong to another request. Never return that ID
    # as the error's audit handle. A fresh ID does not imply a stored record.
    if not recorded_id:
        recorded_id = str(uuid4())
        logger.warning(
            "channel=mcp join_early_audit_unconfirmed request_id=%s error_request_id=%s",
            request_id,
            recorded_id,
        )
    _observe_failure(metrics, error.stage, error.code, error.status)
    raise _tool_error(error.code, error.message, recorded_id) from None


async def _revalidate(
    services,
    principal,
    client_ip: str,
    plan: JoinPlan,
    stage: str,
) -> None:
    """Re-check credentials, route target, datasource state, exposure, grants and masking rules."""
    try:
        if not services.settings.mcp_join_enabled or not await services.mcp_allowlist.is_allowed(client_ip):
            raise _AccessChanged
        now = utcnow()
        left_id, right_id = plan.left.datasource_id, plan.right.datasource_id
        # Read every management-store input in one session/transaction: same checks, far fewer
        # pool checkouts and rollback round-trips per batch revalidation.
        async with services.session_factory() as session:
            if getattr(principal, "token_kind", "access") == "short":
                credential_id = getattr(principal, "short_credential_id", None)
                if credential_id is None or not principal.short_credential_hash:
                    raise _AccessChanged
                cred_row = (
                    await session.execute(
                        select(
                            ShortCredential.revoked_at,
                            ShortCredential.expires_at,
                            ShortCredential.source_ip,
                            ApiToken.id,
                            ApiToken.enabled,
                            ApiToken.expires_at,
                            ApiToken.route_subject_id,
                        )
                        .outerjoin(ApiToken, ApiToken.id == ShortCredential.parent_token_id)
                        .where(
                            ShortCredential.id == credential_id,
                            ShortCredential.credential_hash == principal.short_credential_hash,
                        )
                    )
                ).first()
                if cred_row is None:
                    raise _AccessChanged
                revoked_at, cred_exp, source_ip, p_id, p_enabled, p_exp, p_subject = cred_row
                if revoked_at is not None or cred_exp <= now:
                    raise _AccessChanged
                if not ip_matches(source_ip, client_ip):
                    raise _AccessChanged
                if (
                    p_id is None
                    or int(p_id) != principal.token_id
                    or not p_enabled
                    or (p_exp is not None and p_exp <= now)
                    or p_subject != principal.route_subject_id
                ):
                    raise _AccessChanged
                expires_at = min(cred_exp, p_exp or cred_exp)
            else:
                token_row = (
                    await session.execute(
                        select(
                            ApiToken.enabled,
                            ApiToken.token_kind,
                            ApiToken.expires_at,
                            ApiToken.route_subject_id,
                            ApiToken.scope_version,
                            TokenScopeRow.scope_json,
                        )
                        .outerjoin(TokenScopeRow, TokenScopeRow.token_id == ApiToken.id)
                        .where(ApiToken.id == principal.token_id, ApiToken.actor_policy == principal.actor_policy)
                    )
                ).first()
                if token_row is None:
                    raise _AccessChanged
                t_enabled, t_kind, t_exp, t_subject, t_scope_ver, raw_scope = token_row
                if (
                    not t_enabled
                    or t_kind == "exchange"
                    or (t_exp is not None and t_exp <= now)
                    or t_subject != principal.route_subject_id
                ):
                    raise _AccessChanged
                if int(t_scope_ver or 0) != int(getattr(principal, "scope_version", 0) or 0):
                    raise _AccessChanged
                from app.tokens.scope import UNRESTRICTED, TokenScope

                try:
                    current_scope = UNRESTRICTED if raw_scope is None else TokenScope.from_json(raw_scope)
                except Exception as exc:  # noqa: BLE001 - unreadable grants stop the join
                    raise _AccessChanged from exc
                if current_scope != principal.scope:
                    raise _AccessChanged
                expires_at = t_exp

            ds_rows = (
                await session.execute(
                    select(
                        DataSource.id,
                        DataSource.host,
                        DataSource.port,
                        DataSource.default_database,
                        DataSource.enabled,
                        DataSourceDatabase.name.label("database_name"),
                        DataSource.username,
                        DataSource.password_cipher,
                        DataSource.tls_mode,
                        DataSource.tls_ca,
                    )
                    .outerjoin(
                        DataSourceDatabase,
                        DataSourceDatabase.datasource_id == DataSource.id,
                    )
                    .where(DataSource.id.in_([left_id, right_id]))
                )
            ).all()
            datasources_by_id = {}
            names_by_id: dict[int, set[str]] = {}
            for row in ds_rows:
                datasources_by_id.setdefault(row.id, row)
                if row.database_name is not None:
                    names_by_id.setdefault(row.id, set()).add(row.database_name)
            left_ds = datasources_by_id.get(left_id)
            right_ds = datasources_by_id.get(right_id)
            if left_ds is None or right_ds is None or not left_ds.enabled or not right_ds.enabled:
                raise _AccessChanged
            if (
                DataSourcePool._signature(left_ds) != plan.left.connection_signature
                or DataSourcePool._signature(right_ds) != plan.right.connection_signature
            ):
                raise _AccessChanged
            route = match_join_route(
                list(getattr(services.settings, "mcp_join_routes", []) or []),
                token_id=principal.token_id,
                route_subject_id=getattr(principal, "route_subject_id", ""),
                left_datasource_id=plan.left.datasource_id,
                left_host=left_ds.host,
                left_port=left_ds.port,
                left_database=plan.left.database,
                left_table=plan.left.table,
                left_key=plan.left.key_column,
                right_datasource_id=plan.right.datasource_id,
                right_database=plan.right.database,
                right_table=plan.right.table,
                right_key=plan.right.key_column,
                right_host=right_ds.host,
                right_port=right_ds.port,
            )
            if route is None:
                raise _AccessChanged

            exposed_by_id = {
                ds_id: (
                    frozenset(names_by_id[ds_id])
                    if names_by_id.get(ds_id)
                    else frozenset({datasources_by_id[ds_id].default_database})
                )
                for ds_id in (left_id, right_id)
            }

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
                    .where(MaskingRule.datasource_id.in_([left_id, right_id]))
                    .order_by(
                        MaskingRule.datasource_id.asc(),
                        MaskingRule.database_name.asc(),
                        MaskingRule.table_name.asc(),
                        MaskingRule.column_name.asc(),
                    )
                )
            ).all()
            rules_by_id: dict[int, list[Any]] = {}
            for r_id, r_ds, r_db, r_tbl, r_col, r_strat, r_pat in rule_rows:
                rules_by_id.setdefault(int(r_ds), []).append(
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

            for side, datasource in ((plan.left, left_ds), (plan.right, right_ds)):
                database = side.database
                if database not in exposed_by_id[datasource.id]:
                    raise _AccessChanged
                if not principal.scope.allows_database(datasource.id, database):
                    raise _AccessChanged
                if not principal.scope.allows_table(datasource.id, database, side.table):
                    raise _AccessChanged
                for column in side.internal_columns:
                    if not principal.scope.allows_column(datasource.id, database, side.table, column):
                        raise _AccessChanged
                if tuple(rules_by_id.get(datasource.id, ())) != side.rules:
                    raise _AccessChanged
        if not services.settings.mcp_join_enabled or (expires_at is not None and expires_at <= utcnow()):
            raise _AccessChanged
    except _AccessChanged:
        raise JoinError(
            "JOIN_ACCESS_CHANGED",
            t("error.join.access_changed"),
            stage=stage,
            status="error",
        ) from None
    except JoinError:
        raise
    except Exception as exc:  # noqa: BLE001 - unverifiable state must stop batches
        logger.warning(
            "channel=mcp join_revalidate_failed request_id=%s stage=%s error_type=%s",
            plan.request_id,
            stage,
            type(exc).__name__,
        )
        raise JoinError(
            "JOIN_ACCESS_CHANGED",
            t("error.join.access_changed"),
            stage=stage,
            status="error",
        ) from exc


def _legs_snapshot(
    state: dict[str, Any],
    plan: JoinPlan | None,
    request,
    *,
    overall_status: str | None = None,
    failed_stage: str | None = None,
) -> dict[str, dict[str, Any]]:
    left_sql = plan.left.sql_template if plan is not None else request.left_sql
    right_sql = plan.right.sql_template if plan is not None else state.get("right_template")

    def leg(side: str, sql_template: str | None, batch_key_counts: Any) -> dict[str, Any]:
        stored = state.get(f"{side}_status")
        attempted = int(state.get(f"{side}_attempted_batches") or 0)
        completed = int(state.get(f"{side}_batches") or 0)
        if stored in {"success", "skipped"}:
            leg_status, leg_stage = stored, None
        elif overall_status is None:
            leg_status, leg_stage = stored or "pending", None
        else:
            leg_status, leg_stage = overall_status, failed_stage
        return {
            "sql_template": sql_template,
            "row_count": state.get(f"{side}_rows"),
            "batch_count": completed,
            "attempted_batch_count": attempted,
            "batch_key_counts": batch_key_counts,
            "duration_ms": state.get(f"{side}_duration_ms"),
            "status": leg_status,
            "failed_stage": leg_stage,
        }

    return {
        LEFT: leg(LEFT, left_sql, None),
        RIGHT: leg(RIGHT, right_sql, state.get("right_counts")),
    }


async def _mark_failure(
    services,
    *,
    request_id: str,
    status: str,
    code: str,
    message: str,
    started: float,
    failed_stage: str,
    state: dict[str, Any],
    plan: JoinPlan | None,
    request,
    row_count: int | None = None,
) -> None:
    legs = _legs_snapshot(
        state, plan, request, overall_status=status, failed_stage=failed_stage
    )
    try:
        async with asyncio.timeout(FAILURE_AUDIT_TIMEOUT_SECONDS):
            await services.audit.mark_join_failure(
                request_id,
                status,
                code,
                message,
                elapsed_ms(started),
                failed_stage=failed_stage,
                row_count=row_count,
                legs=legs,
                best_effort=True,
            )
    except Exception:  # noqa: BLE001 - best effort on failure path
        logger.warning(
            "channel=mcp join_audit_failure_write_failed request_id=%s code=%s",
            request_id,
            code,
        )


async def join_query(
    services,
    principal,
    client_ip: str,
    left: object,
    right: object,
    join: object,
    *,
    metrics: Any = None,
    **extra: Any,
) -> dict:
    """MCP join_query entry point: one full audit lifecycle and no partial data on failure."""
    request_id = _audit_request_id(new_request_id())
    started = time.perf_counter()
    settings = services.settings
    limits = effective_join_limits(settings)
    deadline = time.monotonic() + limits.timeout_seconds
    if extra:
        error = JoinError("INVALID_ARGUMENT", t("error.join.invalid_argument"), stage=STAGE_PREFLIGHT, status="denied")
        await _record_early_failure(
            services,
            request_id=request_id,
            principal=principal,
            client_ip=client_ip,
            error=error,
            started=started,
            sql_text=_left_sql_for_audit(left),
            metrics=metrics,
        )
    if not getattr(settings, "mcp_join_enabled", False):
        error = JoinError("INVALID_ARGUMENT", t("error.join.disabled"), stage=STAGE_PREFLIGHT, status="denied")
        await _record_early_failure(
            services,
            request_id=request_id,
            principal=principal,
            client_ip=client_ip,
            error=error,
            started=started,
            sql_text=_left_sql_for_audit(left),
            metrics=metrics,
        )

    # Portal grants are intentionally single-source. A configured route must not
    # broaden the authorization of a personal token.
    if principal.user_bound:
        error = JoinError(
            "JOIN_ROUTE_DENIED", t("error.join.route_denied"),
            stage=STAGE_PREFLIGHT, status="denied",
        )
        await _record_early_failure(
            services,
            request_id=request_id,
            principal=principal,
            client_ip=client_ip,
            error=error,
            started=started,
            sql_text=_left_sql_for_audit(left),
            metrics=metrics,
        )

    stage_times: dict[str, float] = {}
    stage_started = time.perf_counter()

    try:
        request = parse_join_request(left, right, join)
    except JoinError as exc:
        await _record_early_failure(
            services,
            request_id=request_id,
            principal=principal,
            client_ip=client_ip,
            error=exc,
            started=started,
            sql_text=_left_sql_for_audit(left),
            metrics=metrics,
        )
    except Exception as exc:  # noqa: BLE001 - parser/argument failures stay safe and audited
        logger.warning(
            "channel=mcp join_parse_failed request_id=%s error_type=%s",
            request_id,
            type(exc).__name__,
        )
        error = _preflight_unexpected_error(exc, request_id)
        await _record_early_failure(
            services,
            request_id=request_id,
            principal=principal,
            client_ip=client_ip,
            error=error,
            started=started,
            sql_text=_left_sql_for_audit(left),
            metrics=metrics,
        )

    try:
        preflight = await preflight_join(
            services, principal, request, deadline=deadline, request_id=request_id
        )
    except JoinError as exc:
        stage_times[STAGE_PREFLIGHT] = time.perf_counter() - stage_started
        _observe_stage(metrics, STAGE_PREFLIGHT, stage_started)
        await _record_early_failure(
            services,
            request_id=request_id,
            principal=principal,
            client_ip=client_ip,
            error=exc,
            started=started,
            sql_text=request.left_sql,
            metrics=metrics,
        )
    except Exception as exc:  # noqa: BLE001 - never leak parser or management-store text
        stage_times[STAGE_PREFLIGHT] = time.perf_counter() - stage_started
        _observe_stage(metrics, STAGE_PREFLIGHT, stage_started)
        logger.warning(
            "channel=mcp join_preflight_failed request_id=%s error_type=%s",
            request_id,
            type(exc).__name__,
        )
        error = _preflight_unexpected_error(exc, request_id)
        await _record_early_failure(
            services,
            request_id=request_id,
            principal=principal,
            client_ip=client_ip,
            error=error,
            started=started,
            sql_text=request.left_sql,
            metrics=metrics,
        )
    stage_times[STAGE_PREFLIGHT] = time.perf_counter() - stage_started
    _observe_stage(metrics, STAGE_PREFLIGHT, stage_started)

    # Persist main + both pending leg intents in one transaction before any upstream metadata read.
    intent_started = time.perf_counter()
    intent_error: JoinError | None = None
    try:
        intent_remaining = deadline - time.monotonic()
        if intent_remaining <= 0:
            raise TimeoutError
        async with asyncio.timeout(intent_remaining):
            await services.audit.start_join(
                request_id,
                "mcp_tool",
                principal,
                "join_query",
                request.left_sql,
                client_ip,
                join_type=request.join_type,
                legs={
                    LEFT: {
                        "datasource_id": preflight.left_datasource.id,
                        "datasource_name": preflight.left_datasource.name,
                        "database_name": preflight.left_database,
                        "table_name": preflight.left_shape.table,
                        "key_column": request.left_key,
                        "sql_template": request.left_sql,
                    },
                    RIGHT: {
                        "datasource_id": preflight.right_datasource.id,
                        "datasource_name": preflight.right_datasource.name,
                        "database_name": preflight.right_database,
                        "table_name": request.right_table,
                        "key_column": request.right_key,
                        "sql_template": None,
                    },
                },
            )
    except TimeoutError:
        intent_error = JoinError(
            "QUERY_TIMEOUT",
            t("error.join.timeout", seconds=limits.timeout_seconds),
            stage=STAGE_INTENT,
            status="error",
        )
    except AuditUnavailableError:
        intent_error = JoinError(
            "AUDIT_UNAVAILABLE",
            t("error.join.audit_unavailable"),
            stage=STAGE_INTENT,
            status="error",
        )
    if intent_error is not None:
        stage_times[STAGE_INTENT] = time.perf_counter() - intent_started
        _observe_stage(metrics, STAGE_INTENT, intent_started)
        # No confirmed intent belongs to this call. A duplicate inbound trace ID
        # may name another pending join, so only attempt an insert, never an update.
        await _record_early_failure(
            services,
            request_id=request_id,
            principal=principal,
            client_ip=client_ip,
            error=intent_error,
            started=started,
            sql_text=request.left_sql,
            metrics=metrics,
        )
    stage_times[STAGE_INTENT] = time.perf_counter() - intent_started
    _observe_stage(metrics, STAGE_INTENT, intent_started)

    state: dict[str, Any] = {
        "left_status": "pending",
        "left_attempted_batches": 0,
        "left_batches": 0,
        "left_rows": 0,
        "left_duration_ms": None,
        "right_status": "pending",
        "right_attempted_batches": 0,
        "right_rows": 0,
        "right_batches": 0,
        "right_duration_ms": None,
        "right_counts": None,
        "right_template": None,
    }
    plan: JoinPlan | None = None
    current_stage = STAGE_METADATA
    budget = None
    keys: list[int] = []
    try:
        plan_started = time.perf_counter()
        plan = await build_join_plan(
            services,
            principal,
            preflight,
            request_id=request_id,
            deadline=deadline,
        )
        state["right_template"] = plan.right.sql_template
        _observe_stage(metrics, STAGE_PLAN, plan_started)
        stage_times[STAGE_PLAN] = time.perf_counter() - plan_started

        budget = join_exec.JoinBudget(plan.limits.max_work_bytes)
        current_stage = STAGE_LEFT_READ
        left_started = time.perf_counter()
        async def revalidate(current_plan, stage):
            await _revalidate(services, principal, client_ip, current_plan, stage)

        left_rows = await join_exec.read_left(
            services,
            preflight.left_datasource,
            plan,
            deadline,
            budget,
            revalidate,
            metrics=metrics,
            state=state,
        )
        state["left_status"] = "success"
        state["left_rows"] = len(left_rows)
        state["left_batches"] = 1
        state["left_duration_ms"] = elapsed_ms(left_started)
        stage_times[STAGE_LEFT_READ] = time.perf_counter() - left_started
        _observe_stage(metrics, STAGE_LEFT_READ, left_started)

        current_stage = STAGE_RIGHT_READ
        keys = join_exec.collect_keys(left_rows, budget)
        right_started = time.perf_counter()
        right_table, right_batches, right_counts, right_ms = await join_exec.read_right_batches(
            services,
            preflight.right_datasource,
            plan,
            keys,
            deadline,
            budget,
            revalidate,
            request_id,
            metrics=metrics,
            state=state,
        )
        state["right_status"] = "skipped" if not keys else "success"
        state["right_rows"] = len(right_table)
        state["right_batches"] = right_batches
        state["right_counts"] = right_counts
        state["right_duration_ms"] = int(round(right_ms))
        stage_times[STAGE_RIGHT_READ] = time.perf_counter() - right_started
        _observe_stage(metrics, STAGE_RIGHT_READ, right_started)

        current_stage = STAGE_MERGE
        merge_started = time.perf_counter()
        join_exec.remaining(deadline, plan.limits, STAGE_MERGE)
        merged = join_exec.merge_rows(plan, left_rows, right_table, budget)
        join_exec.remaining(deadline, plan.limits, STAGE_MERGE)
        stage_times[STAGE_MERGE] = time.perf_counter() - merge_started
        _observe_stage(metrics, STAGE_MERGE, merge_started)

        current_stage = STAGE_FINALIZE
        finalize_started = time.perf_counter()
        # Re-validate credentials/grants/rules/route immediately before returning any data.
        try:
            finalize_rem = join_exec.remaining(deadline, plan.limits, STAGE_FINALIZE)
            async with asyncio.timeout(finalize_rem):
                await _revalidate(services, principal, client_ip, plan, STAGE_FINALIZE)
        except TimeoutError as exc:
            raise join_exec.timeout_error(STAGE_FINALIZE, plan.limits) from exc
        duration = elapsed_ms(started)
        response = {
            "request_id": request_id,
            "datasources": [preflight.left_datasource.name, preflight.right_datasource.name],
            "join_type": plan.join_type,
            "consistency": "best_effort",
            "columns": join_exec.result_column_names(plan),
            "rows": merged,
            "row_count": len(merged),
            "masked_columns": join_exec.masked_column_names(plan),
            "duration_ms": duration,
            "truncated": False,
            "export": None,
        }
        join_exec.check_result_bytes(response, plan.limits)
        # The overall deadline covers finalization and the success audit write.
        join_exec.remaining(deadline, plan.limits, STAGE_FINALIZE)
        legs = _legs_snapshot(state, plan, request)
        try:
            audit_rem = join_exec.remaining(deadline, plan.limits, STAGE_FINALIZE)
            async with asyncio.timeout(audit_rem):
                await services.audit.mark_join_success(
                    request_id, duration, len(merged), legs
                )
        except TimeoutError as exc:
            raise join_exec.timeout_error(STAGE_FINALIZE, plan.limits) from exc
        except AuditUnavailableError as exc:
            raise JoinError(
                "AUDIT_UNAVAILABLE",
                t("error.join.audit_unavailable"),
                stage=STAGE_FINALIZE,
                status="error",
            ) from exc
        stage_times[STAGE_FINALIZE] = time.perf_counter() - finalize_started
        _observe_stage(metrics, STAGE_FINALIZE, finalize_started)
        _observe_success(
            metrics,
            left_rows=len(left_rows),
            right_rows=len(right_table),
            keys=len(keys),
            budget=budget,
            stage_times=stage_times,
        )
        return response
    except asyncio.CancelledError:
        try:
            async with asyncio.timeout(2.0):
                await _mark_failure(
                    services,
                    request_id=request_id,
                    status="interrupted",
                    code="CLIENT_DISCONNECTED",
                    message=t("error.join.interrupted"),
                    started=started,
                    failed_stage=current_stage,
                    state=state,
                    plan=plan,
                    request=request,
                )
        except BaseException:  # noqa: BLE001 - cancellation cleanup must not mask the cancel
            pass
        _observe_failure(metrics, current_stage, "CLIENT_DISCONNECTED", "interrupted")
        logger.info(
            "channel=mcp join_interrupted request_id=%s stage=%s", request_id, current_stage
        )
        raise
    except JoinError as exc:
        await _mark_failure(
            services,
            request_id=request_id,
            status=exc.status,
            code=exc.code,
            message=exc.message,
            started=started,
            failed_stage=exc.stage,
            state=state,
            plan=plan,
            request=request,
        )
        _observe_failure(metrics, exc.stage, exc.code, exc.status)
        logger.info(
            "channel=mcp join_failed request_id=%s stage=%s code=%s",
            request_id,
            exc.stage,
            exc.code,
        )
        raise _tool_error(exc.code, exc.message, request_id) from exc
    except Exception as exc:  # noqa: BLE001 - never leak raw driver/internal text
        error = JoinError(
            "INTERNAL_ERROR",
            t("error.join.internal_error", request_id=request_id),
            stage=current_stage,
            status="error",
        )
        await _mark_failure(
            services,
            request_id=request_id,
            status="error",
            code=error.code,
            message=error.message,
            started=started,
            failed_stage=current_stage,
            state=state,
            plan=plan,
            request=request,
        )
        _observe_failure(metrics, current_stage, error.code, error.status)
        logger.warning(
            "channel=mcp join_unexpected_error request_id=%s stage=%s error_type=%s",
            request_id,
            current_stage,
            type(exc).__name__,
        )
        raise _tool_error(error.code, error.message, request_id) from exc
