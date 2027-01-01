"""Build the AI report digest: audit aggregates plus locally derived risk signals.

SQL text never leaves the gateway: statement types and touched table names are derived
locally (sqlglot), and only counts, metadata and known reason codes are sent.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections import Counter
from contextlib import nullcontext
from datetime import datetime
from typing import Any

import sqlglot
from sqlglot import exp
from sqlalchemy import extract, func, select

from app.clock import to_shanghai
from app.db.models import AuditJoinLeg, AuditLog, DataSource, MaskingRule
from app.i18n import normalize_locale

LARGE_EXPORT_ROWS = 10_000
BULK_WRITE_ROWS = 1_000
SCAN_BATCH_SIZE = 256
SAMPLE_LIMIT = 20
TOP_LIMIT = 10
SQL_PARSE_LIMIT = 2_000

HIGH_RISK_STATEMENTS = frozenset({"DROP", "TRUNCATE", "ALTER", "CREATE", "RENAME", "GRANT", "REVOKE"})
WRITE_STATEMENTS = frozenset({"INSERT", "UPDATE", "DELETE", "REPLACE", "MERGE"})
_REPORT_STATEMENTS = HIGH_RISK_STATEMENTS | WRITE_STATEMENTS | {
    "SELECT", "UNION", "SHOW", "DESCRIBE", "EXPLAIN", "USE", "SET", "CALL",
}

# Audit reasons can also contain free-form text. Only publish known gateway codes.
_REPORT_REASONS = frozenset("""
    ACTOR_INVALID ACTOR_MISMATCH ACTOR_REQUIRED AUDIT_UNAVAILABLE AUTH_INVALID
    CLIENT_DISCONNECTED CREDENTIAL_EXPIRED CREDENTIAL_IP_MISMATCH CREDENTIAL_ISSUE_DENIED
    CREDENTIAL_NOT_FOUND CREDENTIAL_PASSWORD_INVALID CREDENTIAL_REVOKED
    DATABASE_DENIED DATABASE_NOT_EXPOSED DATASOURCE_AMBIGUOUS DATASOURCE_DENIED
    DATASOURCE_DISABLED DATASOURCE_MISSING DATASOURCE_NOT_FOUND DB_ERROR DB_UNAVAILABLE
    DDL_BLOCKED DDL_DENIED EMPTY_SQL EXCHANGE_INVALID EXCHANGE_ONLY EXCHANGE_TOKEN_REQUIRED
    EXPORT_BUSY EXPORT_CONCURRENCY_LIMIT EXPORT_ROW_LIMIT EXPORT_TIME_LIMIT EXPORT_UNAVAILABLE
    FIELD_AMBIGUOUS FIELD_DENIED FIELD_SCOPE_CHECK_FAILED FIELDS_REQUIRED INTERNAL_ERROR
    INTO_OUTFILE INVALID_ARGUMENT INVALID_CREDENTIALS IP_NOT_ALLOWED JOIN_ACCESS_CHANGED JOIN_KEY_UNSUPPORTED
    JOIN_LIMIT_EXCEEDED JOIN_MASKED_PREDICATE JOIN_RESULT_INVALID JOIN_ROUTE_DENIED KILL_DENIED LOCKED_OUT
    LOCKING_READ MFA_INVALID MULTI_STATEMENT NO_DATABASE_SELECTED NO_WHERE PARENT_TOKEN_DISABLED
    QUERY_TIMEOUT RATE_LIMITED ROW_LIMIT_EXCEEDED SHORT_CREDENTIAL_EXPIRED
    SHORT_CREDENTIAL_IP_MISMATCH SHORT_CREDENTIAL_REVOKED SQL_PARSE_ERROR TABLE_DENIED
    TIME_LIMIT_EXCEEDED TOKEN_DISABLED TOO_MANY_CONCURRENT UNMASKED_EXPORT_DENIED
    UNSUPPORTED_STATEMENT WRITE_LIMIT_EXCEEDED WRITE_ON_READONLY
""".split())
_FIRST_WORD = re.compile(r"^[\s(/*#-]*([A-Za-z]+)")


def _report_reason(value: str | None) -> str:
    return value if value in _REPORT_REASONS else "UNKNOWN"


def classify_statement(sql: str) -> tuple[str | None, list[tuple[str | None, str]]]:
    """Return (statement type, [(database, table)]); unparsable SQL falls back to the first word."""
    text = sql[:SQL_PARSE_LIMIT].strip()
    if not text:
        return None, []
    try:
        statement = sqlglot.parse_one(text, read="mysql")
    except Exception:  # noqa: BLE001 - any parser failure degrades to the keyword fallback
        statement = None
    if statement is not None:
        kind = statement.key.upper() if statement.key else None
        if isinstance(statement, exp.TruncateTable):
            kind = "TRUNCATE"
        elif isinstance(statement, exp.Command):
            # MySQL RENAME TABLE and REPLACE are generic commands in SQLGlot.
            command = str(statement.this).upper()
            if command in _REPORT_STATEMENTS:
                kind = command
        tables: list[tuple[str | None, str]] = []
        for table in statement.find_all(exp.Table):
            name = (table.name or "").strip()
            if name:
                tables.append(((table.db or "").strip() or None, name))
        return kind, tables
    match = _FIRST_WORD.match(text)
    return (match.group(1).upper() if match else None), []


def _local_str(value: datetime) -> str:
    local = to_shanghai(value)
    return local.strftime("%Y-%m-%d %H:%M") if local else ""


def _sample(
    row: AuditLog,
    statement: str | None = None,
    sensitive_tables: list[str] | None = None,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "time": _local_str(row.created_at),
        "event": row.event_type,
        "tool": row.tool,
        "user": row.user_name,
        "datasource": row.datasource_name,
        "database": row.database_name,
        "status": row.status,
    }
    if row.actor_name or row.actor_id:
        item["actor"] = row.actor_name or row.actor_id
    if row.credential_account:
        item["credential_account"] = row.credential_account
    if statement:
        item["statement"] = statement if statement in _REPORT_STATEMENTS else "OTHER"
    if row.row_count is not None:
        item["rows"] = row.row_count
    if row.duration_ms is not None:
        item["duration_ms"] = row.duration_ms
    if row.client_ip:
        item["client_ip"] = row.client_ip
    if sensitive_tables:
        item["sensitive_tables"] = sensitive_tables
    if row.deny_reason:
        item["deny_reason"] = _report_reason(row.deny_reason)
    return item


def _sensitive_hits(
    row: AuditLog,
    tables: list[tuple[str | None, str]],
    masked: dict[str, set[tuple[str, str]]],
) -> list[str]:
    rules = masked.get((row.datasource_name or "").strip().lower())
    if not rules or not tables:
        return []
    hits: set[str] = set()
    for database, name in tables:
        table = name.strip().lower()
        db = (database or row.database_name or "").strip().lower()
        if db and (db, table) in rules:
            hits.add(f"{db}.{table}")
        elif not db and any(rule_table == table for _db, rule_table in rules):
            hits.add(table)
    return sorted(hits)


async def _masked_tables(session) -> dict[str, set[tuple[str, str]]]:
    rows = await session.execute(
        select(DataSource.name, MaskingRule.database_name, MaskingRule.table_name).join(
            DataSource, DataSource.id == MaskingRule.datasource_id
        )
    )
    masked: dict[str, set[tuple[str, str]]] = {}
    for datasource_name, database, table in rows.all():
        key = (datasource_name or "").strip().lower()
        masked.setdefault(key, set()).add(
            ((database or "").strip().lower(), (table or "").strip().lower())
        )
    return masked


def _count_dict(rows: list[tuple[Any, Any]]) -> dict[str, int]:
    return {str(key): int(value) for key, value in rows if key is not None}


def _top_list(rows: list[tuple[Any, Any]], key: str, limit: int = TOP_LIMIT) -> list[dict[str, Any]]:
    items = [(item, int(count)) for item, count in rows if item is not None]
    items.sort(key=lambda pair: pair[1], reverse=True)
    return [{key: item, "count": count} for item, count in items[:limit]]


def _candidate_columns():
    """Read candidates with SQL truncated in the database so a few huge statements cannot blow up memory."""
    return (
        AuditLog.id,
        AuditLog.event_type,
        AuditLog.tool,
        AuditLog.user_name,
        AuditLog.actor_name,
        AuditLog.actor_id,
        AuditLog.credential_account,
        AuditLog.datasource_name,
        AuditLog.database_name,
        AuditLog.status,
        func.substr(AuditLog.sql_text, 1, SQL_PARSE_LIMIT).label("sql_text"),
        AuditLog.deny_reason,
        AuditLog.duration_ms,
        AuditLog.row_count,
        AuditLog.client_ip,
        AuditLog.created_at,
    )


def _join_side_sensitive_hits(
    legs: list[tuple[Any, Any, Any]], masked: dict[str, set[tuple[str, str]]]
) -> list[str]:
    """Sensitive-table labels for both sides of one join event; an event counts once."""
    hits: set[str] = set()
    for datasource_name, database, table_name in legs:
        source = (datasource_name or "").strip().lower()
        rules = masked.get(source)
        table = (table_name or "").strip().lower()
        if not rules or not table:
            continue
        db = (database or "").strip().lower()
        if db and (db, table) in rules:
            label = f"{db}.{table}"
        elif not db and any(rule_table == table for _db, rule_table in rules):
            label = table
        else:
            continue
        hits.add(f"{(datasource_name or '-')}: {label}")
    return sorted(hits)


async def _join_legs_for_batch(session, audit_ids: list[int]) -> dict[int, list[tuple[Any, Any, Any]]]:
    """Load join legs only for the current audit batch, so memory stays bounded."""
    if not audit_ids:
        return {}
    rows = (
        await session.execute(
            select(
                AuditJoinLeg.audit_id,
                AuditJoinLeg.datasource_name,
                AuditJoinLeg.database_name,
                AuditJoinLeg.table_name,
            ).where(AuditJoinLeg.audit_id.in_(audit_ids))
        )
    ).all()
    legs: dict[int, list[tuple[Any, Any, Any]]] = {}
    for audit_id, datasource_name, database, table_name in rows:
        legs.setdefault(audit_id, []).append((datasource_name, database, table_name))
    return legs


async def _scan_risks(session, window, masked, session_factory=None) -> dict[str, Any]:
    """Count the full window, keeping only a bounded batch and the newest examples."""
    dangerous_counts: Counter[str] = Counter()
    sensitive_table_hits: Counter[str] = Counter()
    bulk_write_count = 0
    sensitive_event_count = 0
    dangerous_samples: list[dict[str, Any]] = []
    bulk_write_samples: list[dict[str, Any]] = []
    sensitive_samples: list[dict[str, Any]] = []
    denied_samples: list[dict[str, Any]] = []
    denial_counts: Counter[str] = Counter()

    def scan_batch(rows, join_legs):
        nonlocal sensitive_event_count, bulk_write_count
        # Identical queries in a batch only need parsing once. Never cache SQL across batches.
        parsed = {}
        for row in rows:
            if row.sql_text not in parsed:
                parsed[row.sql_text] = classify_statement(row.sql_text) if row.sql_text else (None, [])
            statement, tables = parsed[row.sql_text]
            own_legs = join_legs.get(row.id) if row.tool == "join_query" else None
            if own_legs:
                # Join main rows have no single datasource: identify sensitive tables on both legs.
                sensitive = _join_side_sensitive_hits(own_legs, masked)
            else:
                sensitive = _sensitive_hits(row, tables, masked)
            if sensitive:
                sensitive_event_count += 1
                if own_legs:
                    for label in sensitive:
                        sensitive_table_hits[label] += 1
                else:
                    label_prefix = row.datasource_name or "-"
                    for table in sensitive:
                        sensitive_table_hits[f"{label_prefix}: {table}"] += 1
                if len(sensitive_samples) < SAMPLE_LIMIT and (
                    row.event_type == "mysql_export"
                    or statement in HIGH_RISK_STATEMENTS
                    or statement in WRITE_STATEMENTS
                ):
                    sensitive_samples.append(_sample(row, statement, sensitive))
            if row.status == "denied":
                denial_counts[_report_reason(row.deny_reason)] += 1
                if len(denied_samples) < SAMPLE_LIMIT:
                    denied_samples.append(_sample(row, statement))
            if statement in HIGH_RISK_STATEMENTS:
                dangerous_counts[statement] += 1
                if len(dangerous_samples) < SAMPLE_LIMIT:
                    dangerous_samples.append(_sample(row, statement, sensitive or None))
            elif statement in WRITE_STATEMENTS and (row.row_count or 0) >= BULK_WRITE_ROWS:
                bulk_write_count += 1
                if len(bulk_write_samples) < SAMPLE_LIMIT:
                    bulk_write_samples.append(_sample(row, statement, sensitive or None))

    query = (
        select(*_candidate_columns())
        .where(
            *window,
            AuditLog.event_type.in_(("mcp_tool", "mysql_export")) | (AuditLog.status == "denied"),
        )
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .execution_options(yield_per=SCAN_BATCH_SIZE)
    )
    result = await session.stream(query)
    try:
        leg_context = session_factory() if session_factory is not None else nullcontext(session)
        async with leg_context as leg_session:
            async for batch in result.partitions(SCAN_BATCH_SIZE):
                join_ids = [row.id for row in batch if row.tool == "join_query"]
                join_legs = await _join_legs_for_batch(leg_session, join_ids)
                # SQLGlot is synchronous. Keep parsing off the gateway event loop.
                await asyncio.to_thread(scan_batch, batch, join_legs)
    finally:
        await result.close()

    return {
        "dangerous_statements": {
            "count": sum(dangerous_counts.values()),
            "by_type": dict(dangerous_counts),
            "samples": dangerous_samples,
        },
        "bulk_writes": {
            "threshold": BULK_WRITE_ROWS,
            "count": bulk_write_count,
            "samples": bulk_write_samples,
        },
        "sensitive_tables": {
            "masked_table_count": sum(len(tables) for tables in masked.values()),
            "hit_events": sensitive_event_count,
            "top_tables": [
                {"table": table, "hits": hits}
                for table, hits in sensitive_table_hits.most_common(TOP_LIMIT)
            ],
            "samples": sensitive_samples,
        },
        "denials": {
            "by_reason": [
                {"reason": reason, "count": value}
                for reason, value in denial_counts.most_common(TOP_LIMIT)
            ],
            "samples": denied_samples,
        },
    }


async def collect_report_data(
    session_factory,
    start_utc: datetime,
    end_utc: datetime,
) -> dict[str, Any]:
    """Aggregate the audit window and derive risk signals; returns a JSON-ready payload."""
    window = (AuditLog.created_at >= start_utc, AuditLog.created_at < end_utc)
    hour_expr = extract("hour", AuditLog.created_at)
    count = func.count()

    async with session_factory() as session:
        total = int(await session.scalar(select(count).select_from(AuditLog).where(*window)) or 0)
        by_status = (await session.execute(
            select(AuditLog.status, count).where(*window).group_by(AuditLog.status)
        )).all()
        by_event = (await session.execute(
            select(AuditLog.event_type, count).where(*window).group_by(AuditLog.event_type)
        )).all()
        by_tool = (await session.execute(
            select(AuditLog.tool, count)
            .where(*window, AuditLog.tool.is_not(None))
            .group_by(AuditLog.tool)
        )).all()
        user_rows = (await session.execute(
            select(AuditLog.user_name, count).where(*window).group_by(AuditLog.user_name)
        )).all()
        denied_user_rows = (await session.execute(
            select(AuditLog.user_name, count)
            .where(*window, AuditLog.status == "denied")
            .group_by(AuditLog.user_name)
        )).all()
        datasource_rows = list((await session.execute(
            select(AuditLog.datasource_name, count)
            .where(*window, AuditLog.datasource_name.is_not(None))
            .group_by(AuditLog.datasource_name)
        )).all())
        leg_datasource_rows = (await session.execute(
            select(AuditJoinLeg.datasource_name, func.count(func.distinct(AuditJoinLeg.audit_id)))
            .join(AuditLog, AuditLog.id == AuditJoinLeg.audit_id)
            .where(
                *window,
                AuditLog.tool == "join_query",
                AuditJoinLeg.datasource_name.is_not(None),
            )
            .group_by(AuditJoinLeg.datasource_name)
        )).all()
        datasource_totals: dict[str, int] = {}
        for source_name, value in datasource_rows:
            datasource_totals[source_name] = datasource_totals.get(source_name, 0) + int(value)
        for source_name, value in leg_datasource_rows:
            datasource_totals[source_name] = datasource_totals.get(source_name, 0) + int(value)
        datasource_rows = list(datasource_totals.items())
        hourly_rows = (await session.execute(
            select(hour_expr, count).where(*window).group_by(hour_expr)
        )).all()
        export_row = (await session.execute(
            select(
                count,
                func.coalesce(func.sum(AuditLog.row_count), 0),
                func.coalesce(func.max(AuditLog.row_count), 0),
            ).where(
                *window,
                AuditLog.event_type == "mysql_export",
                AuditLog.status.in_(("success", "interrupted")),
            )
        )).one()
        large_export_count = int(await session.scalar(
            select(count).select_from(AuditLog).where(
                *window,
                AuditLog.event_type == "mysql_export",
                AuditLog.row_count >= LARGE_EXPORT_ROWS,
            )
        ) or 0)
        large_export_rows = (await session.execute(
            select(*_candidate_columns())
            .where(
                *window,
                AuditLog.event_type == "mysql_export",
                AuditLog.row_count >= LARGE_EXPORT_ROWS,
            )
            .order_by(AuditLog.row_count.desc(), AuditLog.id.desc())
            .limit(SAMPLE_LIMIT)
        )).all()
        auth_failure_count = int(await session.scalar(
            select(count).select_from(AuditLog).where(
                *window, AuditLog.event_type == "auth_failure"
            )
        ) or 0)
        auth_ip_rows = (await session.execute(
            select(AuditLog.client_ip, count)
            .where(*window, AuditLog.event_type == "auth_failure")
            .group_by(AuditLog.client_ip)
            .order_by(count.desc())
            .limit(TOP_LIMIT)
        )).all()
        credential_rows = (await session.execute(
            select(AuditLog.event_type, count)
            .where(*window, AuditLog.event_type.in_(("credential_lifecycle", "exchange")))
            .group_by(AuditLog.event_type)
        )).all()
        export_issue_count = int(await session.scalar(
            select(count).select_from(AuditLog).where(
                *window, AuditLog.tool == "issue_export_credential"
            )
        ) or 0)
        masked = await _masked_tables(session)
        risks = await _scan_risks(session, window, masked, session_factory)

    hourly = {hour: 0 for hour in range(24)}
    for utc_hour, value in hourly_rows:
        if utc_hour is None:
            continue
        # Fixed +8 shift: grouping by UTC hour then rotating is exact for a time-of-day histogram.
        hourly[(int(utc_hour) + 8) % 24] += int(value)

    denied_by_user = {user: int(value) for user, value in denied_user_rows if user is not None}
    top_users = _top_list(user_rows, "user")
    for item in top_users:
        item["denied"] = denied_by_user.get(item["user"], 0)

    large_export_samples: list[dict[str, Any]] = []
    for row in large_export_rows:
        statement, tables = classify_statement(row.sql_text) if row.sql_text else (None, [])
        sensitive = _sensitive_hits(row, tables, masked)
        large_export_samples.append(_sample(row, statement, sensitive or None))

    off_hours = sum(hourly[hour] for hour in list(range(0, 6)) + list(range(22, 24)))
    export_events, export_rows, export_max = (int(value or 0) for value in export_row)

    return {
        "period": {
            "start_local": _local_str(start_utc),
            "end_local": _local_str(end_utc),
            "timezone": "Asia/Shanghai",
            "hours": round((end_utc - start_utc).total_seconds() / 3600, 1),
        },
        "totals": {
            "events": total,
            "by_status": _count_dict(by_status),
            "by_event": _count_dict(by_event),
            "by_tool": _count_dict(by_tool),
            "by_local_hour": {str(hour): value for hour, value in hourly.items() if value},
        },
        "top_users": top_users,
        "top_datasources": _top_list(datasource_rows, "datasource"),
        "risk": {
            "exports": {
                "export_events": export_events,
                "rows_total": export_rows,
                "rows_max": export_max,
                "large_export_threshold": LARGE_EXPORT_ROWS,
                "large_export_count": large_export_count,
                "samples": large_export_samples,
            },
            **risks,
            "auth_failures": {
                "count": auth_failure_count,
                "by_ip": _top_list(auth_ip_rows, "client_ip"),
            },
            "off_hours": {"window": "22:00-06:00", "events": off_hours},
            "credential_activity": {
                "by_event": _count_dict(credential_rows),
                "export_credentials_issued": export_issue_count,
            },
        },
        "notes": [
            "统计来自审计日志；SQL 语句类型与命中表名在网关本地解析，未向模型发送 SQL 原文。",
            "sensitive_tables 依据脱敏规则判定；large_exports 为单次导出成功或中断时的行数达到阈值的记录。",
        ],
    }


SYSTEM_PROMPT_ZH = """你是 BaseWard 数据库网关的资深安全审计分析师，读者是数据库与安全负责人。
只依据用户消息中的“审计统计与风险摘要”撰写报告，不得编造事件、账号、数据源或数字；摘要未覆盖的维度写“本期无相关记录”。
使用简体中文 Markdown 输出，结构固定为：
# AI 审计报告
## 1. 风险总览
给出总体风险等级（高/中/低）与一句话结论。
## 2. 高危事件
逐条列出：时间、账号、数据源/库、操作类型、影响行数或导出行数、涉及敏感表（如有）、风险结论。重点说明“某账号导出了大批量敏感数据”“某账号执行了 DROP/TRUNCATE/ALTER 或大批量 UPDATE/DELETE 等危险操作”。
## 3. 异常与拦截
拒绝原因分布、认证失败、非工作时间活动等异常信号。
## 4. 使用热点
Top 账号、数据源、工具与时间分布的主要特点。
## 5. 处置建议
不超过 5 条，必须可执行，并与摘要中的风险一一对应。
硬性要求：所有结论必须能在摘要中找到依据；没有风险时明确写“未发现高风险事件”。"""

SYSTEM_PROMPT_EN = """You are a senior security audit analyst for the BaseWard database gateway. Your readers are the database and security leads.
Write the report only from the "audit statistics and risk digest" in the user message. Never invent events, accounts, datasources or numbers; for dimensions the digest does not cover, write "no relevant records in this period".
Output Markdown in English with exactly this structure:
# AI Audit Report
## 1. Risk overview
Give an overall risk level (high / medium / low) and a one-sentence conclusion.
## 2. High-risk events
For each event list: time, account, datasource/database, operation type, affected or exported rows, sensitive tables (if any), and the risk conclusion. Call out "account X exported a large amount of sensitive data" and "account X ran dangerous operations such as DROP/TRUNCATE/ALTER or bulk UPDATE/DELETE".
## 3. Anomalies and denials
Denial reasons, authentication failures, off-hours activity and other anomaly signals.
## 4. Usage hotspots
Key traits of the top accounts, datasources, tools and the time-of-day distribution.
## 5. Recommendations
At most 5, each actionable and tied to a risk in the digest.
Hard requirements: every conclusion must be traceable to the digest; when there is no risk, state "No high-risk events were found." """

SYSTEM_PROMPTS = {"zh-CN": SYSTEM_PROMPT_ZH, "en": SYSTEM_PROMPT_EN}

_NOTES = {
    "zh-CN": [
        "统计来自审计日志；SQL 语句类型与命中表名在网关本地解析，未向模型发送 SQL 原文。",
        "sensitive_tables 依据脱敏规则判定；large_exports 为单次导出成功或中断时的行数达到阈值的记录。",
    ],
    "en": [
        "All statistics come from the audit log; SQL statement types and touched table names are derived locally, and raw SQL is never sent to the model.",
        "sensitive_tables is based on masking rules; large_exports lists exports whose completed or interrupted row count reached the threshold.",
    ],
}


def default_system_prompt(locale: str | None) -> str:
    return SYSTEM_PROMPTS[normalize_locale(locale) or "zh-CN"]


def build_prompt(
    payload: dict[str, Any], system_prompt: str | None = None, locale: str | None = None
) -> tuple[str, str]:
    """Use the configured system prompt when present, otherwise the locale's built-in default."""
    resolved = normalize_locale(locale) or "zh-CN"
    period = payload["period"]
    localized = {**payload, "notes": _NOTES[resolved]}
    summary = json.dumps(localized, ensure_ascii=False, separators=(",", ":"))
    if resolved == "en":
        user_prompt = (
            f"Reporting window: {period['start_local']} to {period['end_local']} (Asia/Shanghai)\n"
            f"Audit statistics and risk digest (JSON):\n```json\n{summary}\n```\n"
            "Generate the report as instructed."
        )
    else:
        user_prompt = (
            f"统计窗口：{period['start_local']} 至 {period['end_local']}（Asia/Shanghai）\n"
            f"审计统计与风险摘要（JSON）：\n```json\n{summary}\n```\n请按要求生成报告。"
        )
    return (system_prompt or "").strip() or default_system_prompt(resolved), user_prompt
