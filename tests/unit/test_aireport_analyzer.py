"""AI report digest: aggregates, risk signals, and raw-SQL containment."""

from __future__ import annotations

import json
import uuid
from datetime import timedelta

import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.aireport.analyzer import SAMPLE_LIMIT, build_prompt, classify_statement, collect_report_data
from app.clock import utcnow
from app.db.models import AuditLog, Base, DataSource, MaskingRule


@pytest.fixture
async def session_factory(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'digest.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


def _audit_row(**overrides) -> AuditLog:
    now = utcnow()
    values = {
        "request_id": str(uuid.uuid4()),
        "event_type": "mcp_tool",
        "user_name": "alice",
        "tool": "execute_sql",
        "status": "success",
        "created_at": now - timedelta(minutes=5),
        "finished_at": now - timedelta(minutes=5),
    }
    values.update(overrides)
    return AuditLog(**values)


async def test_digest_flags_large_sensitive_export_and_dangerous_statement(session_factory) -> None:
    now = utcnow()
    async with session_factory() as session:
        datasource = DataSource(
            name="sales",
            host="10.0.0.8",
            port=3306,
            username="reader",
            password_cipher="x",
            default_database="sales_db",
            is_read_only=0,
            enabled=1,
            created_at=now,
            updated_at=now,
        )
        session.add(datasource)
        await session.flush()
        session.add(
            MaskingRule(
                datasource_id=datasource.id,
                database_name="sales_db",
                table_name="customers",
                column_name="phone",
                strategy="mask",
                mask_pattern=None,
                created_at=now,
                updated_at=now,
            )
        )
        session.add_all(
            [
                _audit_row(
                    event_type="mysql_export",
                    tool="mysql_query",
                    datasource_name="sales",
                    datasource_id=datasource.id,
                    database_name="sales_db",
                    sql_text="SELECT * FROM customers WHERE id > 100",
                    row_count=50_000,
                    duration_ms=9_500,
                ),
                _audit_row(
                    user_name="bob",
                    status="denied",
                    deny_reason="DDL_DENIED",
                    datasource_name="sales",
                    database_name="sales_db",
                    sql_text="DROP TABLE orders",
                ),
                _audit_row(
                    datasource_name="sales",
                    database_name="sales_db",
                    sql_text="SELECT * FROM orders LIMIT 5",
                    row_count=5,
                ),
            ]
        )
        await session.commit()

    payload = await collect_report_data(
        session_factory, now - timedelta(hours=1), now + timedelta(minutes=1)
    )

    assert payload["totals"]["events"] == 3
    assert sum(payload["totals"]["by_local_hour"].values()) == 3
    risk = payload["risk"]
    assert risk["exports"]["export_events"] == 1
    assert risk["exports"]["rows_total"] == 50_000
    assert risk["exports"]["large_export_count"] == 1
    export_sample = risk["exports"]["samples"][0]
    assert export_sample["user"] == "alice"
    assert export_sample["sensitive_tables"] == ["sales_db.customers"]

    assert risk["dangerous_statements"]["by_type"].get("DROP") == 1
    dangerous = risk["dangerous_statements"]["samples"][0]
    assert dangerous["user"] == "bob"
    assert dangerous["statement"] == "DROP"
    assert dangerous["deny_reason"] == "DDL_DENIED"

    # The raw SQL and sensitive export are linked locally, never shipped verbatim.
    system_prompt, user_prompt = build_prompt(payload)
    assert "审计统计与风险摘要" in system_prompt
    assert "SELECT * FROM customers" not in user_prompt
    assert "DROP TABLE orders" not in user_prompt
    assert "sales_db.customers" in user_prompt
    json.loads(user_prompt.split("```json\n", 1)[1].split("\n```", 1)[0])


async def test_digest_never_exports_sql_or_free_form_diagnostics(session_factory) -> None:
    now = utcnow()
    sql = "UPDATE customers SET phone='private-value' WHERE id=7"
    error = str(OperationalError(sql, (), Exception("private-driver-message")))
    async with session_factory() as session:
        session.add_all([
            _audit_row(status="denied", sql_text=sql, deny_reason="WRITE_ON_READONLY",
                       error_message=error),
            _audit_row(status="denied", sql_text="privatekeyword !!!",
                       deny_reason="private-reason " + sql, error_message=error),
            _audit_row(status="error", sql_text="DROP TABLE customers",
                       deny_reason="DB_ERROR", error_message=error),
        ])
        await session.commit()

    digest = await collect_report_data(session_factory, now - timedelta(hours=1), now)
    denied = digest["risk"]["denials"]
    assert {item["reason"] for item in denied["by_reason"]} == {"WRITE_ON_READONLY", "UNKNOWN"}
    assert digest["risk"]["dangerous_statements"]["samples"][0]["deny_reason"] == "DB_ERROR"
    for content in (json.dumps(digest), build_prompt(digest)[1], build_prompt(digest, locale="en")[1]):
        assert "private" not in content.lower()
        assert "UPDATE customers" not in content
        assert "DROP TABLE" not in content


async def test_risk_counts_span_entire_window_with_bounded_examples(session_factory) -> None:
    end = utcnow()
    start = end - timedelta(hours=1)
    statements = {
        "DROP": "DROP TABLE t",
        "TRUNCATE": "TRUNCATE TABLE t",
        "RENAME": "/* migration */ RENAME TABLE t TO t2",
        "ALTER": "ALTER TABLE t ADD COLUMN a INT",
        "CREATE": "CREATE TABLE t (id INT)",
        "GRANT": "GRANT SELECT ON t TO reader",
        "REVOKE": "REVOKE SELECT ON t FROM reader",
    }
    async with session_factory() as session:
        session.add_all([
            _audit_row(created_at=start, status="denied", sql_text=sql, deny_reason="DDL_BLOCKED")
            for sql in statements.values()
        ])
        session.add(_audit_row(created_at=start, sql_text="UPDATE t SET a=1", row_count=1000))
        session.add_all([
            _audit_row(created_at=start + timedelta(minutes=1), sql_text="SELECT 1")
            for _ in range(1001)
        ])
        session.add_all([
            _audit_row(created_at=start + timedelta(minutes=2), status="denied",
                       sql_text="DROP TABLE t", deny_reason="DDL_BLOCKED", user_name="newer")
            for _ in range(SAMPLE_LIMIT)
        ])
        session.add(_audit_row(created_at=end, sql_text="DROP TABLE outside_window"))
        await session.commit()

    risk = (await collect_report_data(session_factory, start, end))["risk"]
    danger = risk["dangerous_statements"]
    expected = dict.fromkeys(statements, 1)
    expected["DROP"] += SAMPLE_LIMIT
    assert danger["by_type"] == expected
    assert danger["count"] == sum(expected.values())
    assert len(danger["samples"]) == SAMPLE_LIMIT
    assert all(item["user"] == "newer" for item in danger["samples"])
    assert risk["bulk_writes"]["count"] == 1
    assert risk["denials"]["by_reason"] == [{"reason": "DDL_BLOCKED", "count": danger["count"]}]


def test_classify_statement_variants() -> None:
    assert classify_statement("select * from db1.t1")[0] == "SELECT"
    assert classify_statement("DROP TABLE t")[0] == "DROP"
    assert classify_statement("update t set a=1")[0] == "UPDATE"
    tables = classify_statement("select * from db1.t1 join t2 on t1.id = t2.id")[1]
    assert ("db1", "t1") in tables
    assert (None, "t2") in tables
    assert classify_statement("not really sql !!!")[0] == "NOT"


def test_build_prompt_prefers_custom_system_prompt() -> None:
    payload = {"period": {"start_local": "2026-12-08 09:00", "end_local": "2026-12-09 09:00"}}
    system, user = build_prompt(payload, "自定义提示词")
    assert system == "自定义提示词"
    assert "统计窗口" in user
    default_system, _ = build_prompt(payload)
    assert "资深安全审计分析师" in default_system
    blank_system, _ = build_prompt(payload, "   ")
    assert "资深安全审计分析师" in blank_system


def test_builtin_prompt_switches_by_locale() -> None:
    payload = {"period": {"start_local": "2026-12-08 09:00", "end_local": "2026-12-09 09:00"}}
    zh_system, zh_user = build_prompt(payload, locale="zh-CN")
    assert "资深安全审计分析师" in zh_system
    assert "统计窗口" in zh_user
    assert "SQL 原文" in zh_user

    en_system, en_user = build_prompt(payload, locale="en-US")
    assert "security audit analyst" in en_system
    assert "Reporting window" in en_user
    assert "raw SQL is never sent" in en_user
    assert "统计窗口" not in en_user

    custom_system, _ = build_prompt(payload, system_prompt="override", locale="en")
    assert custom_system == "override"
