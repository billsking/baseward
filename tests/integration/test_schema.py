"""Management schema creation and the admin seed."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db.schema import ensure_schema, seed_admin
from tests.join_upgrade import check_join_upgrade
from tests.remark_upgrade import check_remark_upgrade

pytestmark = pytest.mark.integration

EXPECTED_TABLES = {
    "admin_user",
    "datasource",
    "datasource_database",
    "masking_rule",
    "api_token",
    "token_scope",
    "token_scope_history",
    "audit_log",
    "audit_join_leg",
    "system_setting",
    "export_credential",
    "short_credential",
}


async def _table_names(env) -> set[str]:
    async with env.services.engine.connect() as conn:
        result = await conn.execute(
            text(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = :name"
            ),
            {"name": env.mgmt_db},
        )
        return {row[0] for row in result.fetchall()}


async def _column_names(env, table: str) -> list[str]:
    async with env.services.engine.connect() as conn:
        result = await conn.execute(
            text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = :db AND table_name = :table ORDER BY ordinal_position"
            ),
            {"db": env.mgmt_db, "table": table},
        )
        return [row[0] for row in result.fetchall()]


async def test_schema_tables_and_idempotent(env):
    tables = await _table_names(env)
    assert EXPECTED_TABLES <= tables
    assert "credential_account" in await _column_names(env, "audit_log")
    assert "database_name" in await _column_names(env, "audit_log")
    assert "scope_version" in await _column_names(env, "api_token")

    # Re-running raises nothing and creates no duplicate data.
    await ensure_schema(env.services.engine)
    async with env.services.session_factory() as session:
        await seed_admin(session, env.settings)
    async with env.services.session_factory() as session:
        count = await session.scalar(text("SELECT COUNT(*) FROM admin_user"))
    assert count == 1


async def test_mysql_join_audit_upgrade(env):
    await check_join_upgrade(env.services.engine)


async def test_join_upgrade_backfills_unique_stable_route_identities(env):
    """Simulate a populated pre-022 management DB and a restart after upgrading."""
    engine = env.services.engine
    await env.services.tokens.create("legacy-join-user")
    async with engine.begin() as conn:
        await conn.exec_driver_sql("DROP TABLE audit_join_leg")
        await conn.exec_driver_sql("ALTER TABLE api_token DROP COLUMN route_subject_id")
        before = (await conn.exec_driver_sql("SELECT id, token_hash FROM api_token ORDER BY id")).all()
    assert len(before) >= 2
    identities = None
    for _ in range(2):
        await ensure_schema(engine)
        async with engine.connect() as conn:
            rows = (await conn.exec_driver_sql(
                "SELECT id, token_hash, route_subject_id FROM api_token ORDER BY id"
            )).all()
        assert [row[:2] for row in rows] == before
        subjects = [row.route_subject_id for row in rows]
        assert all(value.startswith("rs_") for value in subjects)
        assert len(set(subjects)) == len(rows)
        if identities is not None:
            assert subjects == identities
        identities = subjects
    assert "attempted_batch_count" in await _column_names(env, "audit_join_leg")
    assert await env.services.tokens.authenticate(env.token) is not None


async def test_ensure_schema_upgrades_v13_database(env):
    """A database with the v1.3 schema: missing tables and columns are added, and re-running raises nothing."""
    async with env.services.engine.begin() as conn:
        await conn.exec_driver_sql("DROP TABLE token_scope_history")
        await conn.exec_driver_sql("DROP TABLE export_credential")
        await conn.exec_driver_sql("ALTER TABLE audit_log DROP COLUMN credential_account")
    assert "export_credential" not in await _table_names(env)
    assert "credential_account" not in await _column_names(env, "audit_log")

    await ensure_schema(env.services.engine)
    await ensure_schema(env.services.engine)

    assert "token_scope_history" in await _table_names(env)
    assert "export_credential" in await _table_names(env)
    columns = await _column_names(env, "audit_log")
    assert columns.count("credential_account") == 1


async def test_interrupted_mfa_upgrade_resumes_without_losing_accounts(env, tmp_path, monkeypatch):
    engine = env.services.engine
    accounts = "SELECT id, username, password_hash, session_version FROM admin_user ORDER BY id"
    async with engine.begin() as conn:
        await conn.exec_driver_sql(
            "ALTER TABLE admin_user DROP COLUMN totp_setup_owner, DROP COLUMN totp_setup_until"
        )
        before = (await conn.exec_driver_sql(accounts)).all()
    # MySQL commits the first DDL even if a later statement fails.
    (tmp_path / "017_partial.sql").write_text(
        "ALTER TABLE admin_user ADD COLUMN totp_setup_owner VARCHAR(64) NULL;"
        "THIS IS NOT VALID SQL", encoding="utf-8"
    )
    with monkeypatch.context() as patch:
        patch.setattr("app.db.schema.MIGRATIONS_DIR", tmp_path)
        with pytest.raises(DBAPIError):
            await ensure_schema(engine)
    columns = await _column_names(env, "admin_user")
    assert "totp_setup_owner" in columns and "totp_setup_until" not in columns
    await ensure_schema(engine)
    await ensure_schema(engine)
    async with engine.connect() as conn:
        assert before and (await conn.exec_driver_sql(accounts)).all() == before
        assert (await conn.exec_driver_sql(
            "SELECT totp_setup_owner, totp_setup_until FROM admin_user"
        )).one() == (None, None)
    assert await env.services.tokens.authenticate(env.token) is not None


async def test_non_tolerated_schema_error_raises(env, tmp_path, monkeypatch):
    (tmp_path / "001_bad.sql").write_text("THIS IS NOT VALID SQL", encoding="utf-8")
    monkeypatch.setattr("app.db.schema.MIGRATIONS_DIR", tmp_path)
    with pytest.raises(DBAPIError):
        await ensure_schema(env.services.engine)


async def test_retention_default_seeded(env):
    days = await env.services.audit.get_retention_days()
    assert 1 <= days <= 3650


async def test_mysql_remark_upgrade(env):
    await check_remark_upgrade(env.services.engine)


async def test_multidb_migration_backfills_and_inherits_read_only(env):
    """AC50: one backfilled row per legacy datasource (read-only/writable), inheriting the original master switch."""
    async with env.services.engine.begin() as conn:
        await conn.exec_driver_sql("DROP TABLE datasource_database")
        await conn.exec_driver_sql("ALTER TABLE audit_log DROP COLUMN database_name")
        await conn.exec_driver_sql(
            "UPDATE datasource SET is_read_only = 0 WHERE name = 'testds'"
        )
        await conn.exec_driver_sql(
            "INSERT INTO datasource "
            "(name, host, port, username, password_cipher, default_database, "
            "is_read_only, enabled, remark, created_at, updated_at) "
            "VALUES ('readonly_ds', '127.0.0.1', 3306, 'u', 'cipher', 'other_db', "
            "1, 1, NULL, UTC_TIMESTAMP(3), UTC_TIMESTAMP(3))"
        )

    await ensure_schema(env.services.engine)
    await ensure_schema(env.services.engine)

    async def _rows():
        async with env.services.session_factory() as session:
            result = await session.execute(
                text(
                    "SELECT d.name, d.default_database, d.is_read_only, "
                    "dd.name, dd.is_read_only "
                    "FROM datasource d JOIN datasource_database dd "
                    "ON dd.datasource_id = d.id ORDER BY d.name"
                )
            )
            return result.all()

    rows = await _rows()
    assert len(rows) == 2
    for ds_name, default_db, ds_read_only, dd_name, dd_read_only in rows:
        assert dd_name == default_db, ds_name
        assert dd_read_only == ds_read_only, ds_name

    # The second job of INSERT IGNORE: restore a default-database row that was deleted separately.
    async with env.services.engine.begin() as conn:
        await conn.exec_driver_sql(
            "DELETE dd FROM datasource_database dd "
            "JOIN datasource d ON d.id = dd.datasource_id WHERE d.name = 'testds'"
        )
    await ensure_schema(env.services.engine)
    assert len(await _rows()) == 2

    columns = await _column_names(env, "audit_log")
    assert columns.count("database_name") == 1


async def test_orm_columns_exist_in_live_engine_schema(env):
    """Every ORM column must exist in the live schema produced by migrations/*.sql (MySQL-family replay path)."""
    from app.db.models import Base

    async with env.services.engine.connect() as conn:
        for table in Base.metadata.sorted_tables:
            result = await conn.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = DATABASE() AND table_name = :t"
                ),
                {"t": table.name},
            )
            live = {row[0].lower() for row in result.fetchall()}
            assert live, f"table {table.name} missing from migrated schema"
            expected = {col.name.lower() for col in table.columns}
            missing = expected - live
            assert not missing, f"{table.name} missing columns after migrations: {sorted(missing)}"

        rbac_cols = await conn.execute(
            text(
                "SELECT role, enabled FROM admin_user LIMIT 1"
            )
        )
        role, enabled = rbac_cols.one()
        assert role == "super_admin" and int(enabled) == 1

