"""Non-MySQL schema upgrade guarantees: unique-constraint sync and VARCHAR widening."""

from __future__ import annotations

import base64
from types import SimpleNamespace

import pytest
from sqlalchemy import String
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError

from app.config import Settings
from app.db import schema
from app.db.models import Base
from app.db.schema import (
    _widen_string_columns,
    create_management_engine,
    ensure_schema,
)
from tests.join_upgrade import check_join_upgrade

MASTER_KEY = base64.b64encode(b"k" * 32).decode("ascii")


async def test_sqlite_join_audit_upgrade(tmp_path):
    engine = create_management_engine(Settings(
        _env_file=None, master_key=MASTER_KEY, db_host=None, db_url=None,
        db_path=str(tmp_path / "joins.db"),
    ))
    try:
        await ensure_schema(engine)
        await check_join_upgrade(engine)
    finally:
        await engine.dispose()


async def test_sqlite_missing_named_unique_constraint_is_added_and_enforced(tmp_path) -> None:
    settings = Settings(
        _env_file=None,
        master_key=MASTER_KEY,
        db_url=None,
        db_host=None,
        db_user=None,
        db_password=None,
        db_path=str(tmp_path / "sync.db"),
    )
    engine = create_management_engine(settings)
    try:
        await ensure_schema(engine)
        async with engine.begin() as conn:
            # Simulate a pre-constraint table: drop ai_report and recreate without UNIQUE(slot_key).
            await conn.exec_driver_sql("DROP TABLE ai_report")
            await conn.exec_driver_sql(
                """
                CREATE TABLE ai_report (
                  id INTEGER NOT NULL PRIMARY KEY,
                  trigger_type VARCHAR(16) NOT NULL,
                  status VARCHAR(16) NOT NULL,
                  slot_key VARCHAR(64),
                  requested_by VARCHAR(64),
                  period_start DATETIME NOT NULL,
                  period_end DATETIME NOT NULL,
                  model VARCHAR(128),
                  content TEXT,
                  stats_json TEXT,
                  error_message TEXT,
                  prompt_tokens INTEGER,
                  completion_tokens INTEGER,
                  duration_ms INTEGER,
                  created_at DATETIME NOT NULL,
                  started_at DATETIME,
                  finished_at DATETIME
                )
                """
            )

        await ensure_schema(engine)
        await ensure_schema(engine)  # second run must not attempt a duplicate index
        # Metadata must not be mutated by sync: a fresh DB created afterwards must still build cleanly.
        assert all(
            idx.name != "uq_ai_report_slot"
            for idx in Base.metadata.tables["ai_report"].indexes
        )
        fresh_engine = create_management_engine(settings.model_copy(update={"db_path": str(tmp_path / "fresh.db")}))
        try:
            await ensure_schema(fresh_engine)
        finally:
            await fresh_engine.dispose()

        async with engine.begin() as conn:
            # Use a subset of NOT NULL columns without unique constraints for row inserts.
            base_sql = (
                "INSERT INTO ai_report (trigger_type, status, slot_key, period_start, period_end, created_at) "
                "VALUES ('cron', 'success', '2026-12-28-09', '2026-12-28', '2026-12-28', '2026-12-28')"
            )
            await conn.exec_driver_sql(base_sql)
            with pytest.raises(IntegrityError):
                await conn.exec_driver_sql(base_sql)
    finally:
        await engine.dispose()


def _fake_pg_conn(executed: list[str]):
    dialect = postgresql.dialect()

    def execute(clause):
        executed.append(str(clause.compile(dialect=dialect)))

    return SimpleNamespace(dialect=dialect, execute=execute)


def test_widen_string_columns_emits_postgresql_alter_type(monkeypatch) -> None:
    executed: list[str] = []
    reflected = {
        "system_setting": {
            "setting_value": String(1024),
        },
        "export_credential": {
            "source_ip": String(255),
        },
        "admin_user": {
            "username": String(128),  # already wider than ORM -> never narrowed
        },
    }

    class _Inspector:
        def get_table_names(self):
            return list(Base.metadata.tables.keys())

        def get_columns(self, table_name):
            return [
                {"name": name, "type": typ}
                for name, typ in reflected.get(table_name, {}).items()
            ]

    monkeypatch.setattr(schema, "inspect", lambda _conn: _Inspector())
    conn = _fake_pg_conn(executed)
    widened = _widen_string_columns(conn)

    assert any("system_setting.setting_value(1024->4096)" in item for item in widened)
    assert any("export_credential.source_ip(255->1024)" in item for item in widened)
    assert not any("admin_user.username" in item for item in widened)
    assert "ALTER TABLE system_setting ALTER COLUMN setting_value TYPE VARCHAR(4096)" in executed
    assert "ALTER TABLE export_credential ALTER COLUMN source_ip TYPE VARCHAR(1024)" in executed


def test_widen_string_columns_is_noop_outside_postgresql() -> None:
    conn = SimpleNamespace(dialect=SimpleNamespace(name="sqlite"))
    assert _widen_string_columns(conn) == []


def test_mysql_management_engine_requests_session_autocommit_off(monkeypatch) -> None:
    captured: list[tuple] = []

    def fake_create(url, **kwargs):
        captured.append((url, kwargs))
        return SimpleNamespace()

    monkeypatch.setattr(schema, "create_async_engine", fake_create)
    for url in (
        "mysql+aiomysql://u:p@127.0.0.1:3306/mgmt?charset=utf8mb4",
        "postgresql+asyncpg://u:p@127.0.0.1:5432/mgmt",
    ):
        settings = Settings(
            _env_file=None,
            master_key=MASTER_KEY,
            db_url=url,
            db_host=None,
        )
        schema.create_management_engine(settings)

    mysql_kwargs = captured[0][1]
    assert mysql_kwargs["connect_args"]["init_command"] == "SET autocommit=0"
    assert "connect_args" not in captured[1][1]
