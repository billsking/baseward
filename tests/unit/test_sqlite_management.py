"""SQLite management store: the default when no server database is configured."""

from __future__ import annotations

import asyncio
import base64
import re
import sqlite3
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from asgi_lifespan import LifespanManager
from sqlalchemy import text

from app.audit.service import AuditService
from app.clock import utcnow
from app.config import Settings
from app.db.models import (
    ApiToken,
    DataSource,
    DataSourceDatabase,
    ExportCredential,
    MaskingRule,
    TokenScopeRow,
)
from app.db.schema import create_management_engine, create_session_factory, ensure_schema
from app.main import create_app

MASTER_KEY = base64.b64encode(b"k" * 32).decode("ascii")
EXPECTED_TABLES = {
    "admin_user",
    "datasource",
    "datasource_database",
    "masking_rule",
    "api_token",
    "token_scope",
    "audit_log",
    "system_setting",
    "export_credential",
    "short_credential",
}


@pytest.fixture
def sqlite_settings(monkeypatch, tmp_path) -> tuple[Settings, str]:
    for key in (
        "GATEWAY_DB_URL",
        "GATEWAY_DB_HOST",
        "GATEWAY_DB_USER",
        "GATEWAY_DB_PASSWORD",
        "GATEWAY_DB_PATH",
    ):
        monkeypatch.delenv(key, raising=False)
    db_path = tmp_path / "nested" / "gateway.db"
    settings = Settings(
        _env_file=None,
        master_key=MASTER_KEY,
        admin_user="admin",
        admin_password="admin-test-123",
        db_path=str(db_path),
        log_level="WARNING",
    )
    return settings, str(db_path)


async def test_app_boots_without_external_database(sqlite_settings) -> None:
    settings, db_path = sqlite_settings
    app = create_app(settings)
    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            health = await client.get("/healthz")
            ready = await client.get("/readyz", headers={"X-Request-ID": "trace-ready"})
            login = await client.get("/admin/login")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert ready.status_code == 200
    assert ready.json()["checks"]["management_db"] == "ok"
    assert ready.headers["x-request-id"] == "trace-ready"
    assert login.status_code == 200
    # The default path lives under a directory that does not exist before the first start.
    assert (settings.management_url.database or "").endswith("/nested/gateway.db")
    assert Path(db_path).exists()


async def test_shutdown_releases_sqlite_connections_after_overlapping_reads(
    sqlite_settings, create_sqlite_app
) -> None:
    app = create_sqlite_app(sqlite_settings[0])
    async with LifespanManager(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        # Hold a session while readiness borrows another connection. The fixture
        # checks that both physical connections close, even when returned to a pool.
        async with app.state.services.session_factory() as session:
            assert await session.scalar(text("SELECT count(*) FROM admin_user")) == 1
            response = await client.get("/readyz")
            assert response.status_code == 200
            assert response.json()["checks"]["management_db"] == "ok"


async def test_busy_export_port_releases_startup_connections(sqlite_settings, create_sqlite_app) -> None:
    async with await asyncio.start_server(lambda _, writer: writer.close(), "127.0.0.1", 0) as listener:
        settings = sqlite_settings[0].model_copy(update={
            "mysql_export_enabled": True,
            "mysql_export_host": "127.0.0.1",
            "mysql_export_port": listener.sockets[0].getsockname()[1],
        })
        app = create_sqlite_app(settings)
        with pytest.raises(OSError):
            async with LifespanManager(app):
                pytest.fail("export listener unexpectedly started on an occupied port")
        assert app.state.export_server is None


async def _idle_loop(services, stop_event):
    await stop_event.wait()


async def test_shutdown_during_sqlite_connect_closes_the_handle(sqlite_settings, monkeypatch) -> None:
    loop = asyncio.get_running_loop()
    opened = asyncio.Event()
    closed = asyncio.Event()
    connect = sqlite3.connect

    class TrackedConnection(sqlite3.Connection):
        def close(self):
            super().close()
            loop.call_soon_threadsafe(closed.set)

    async def connect_on_startup(services, stop_event):
        def delayed_connect(*args, **kwargs):
            connection = connect(*args, factory=TrackedConnection, **kwargs)
            # Hold the raw handle in the driver thread until shutdown starts.
            loop.call_soon_threadsafe(opened.set)
            asyncio.run_coroutine_threadsafe(stop_event.wait(), loop).result(timeout=5)
            return connection

        await services.engine.dispose()  # Force a new connection after schema setup.
        monkeypatch.setattr(sqlite3, "connect", delayed_connect)
        async with services.engine.connect() as conn:
            await conn.exec_driver_sql("SELECT 1")

    monkeypatch.setattr("app.main.cleanup_loop", _idle_loop)
    monkeypatch.setattr("app.main.health_loop", _idle_loop)
    monkeypatch.setattr("app.main.report_loop", connect_on_startup)
    async with LifespanManager(create_app(sqlite_settings[0])):
        await asyncio.wait_for(opened.wait(), timeout=5)
    assert closed.is_set()


async def test_shutdown_cancels_stalled_worker_and_releases_session(
    sqlite_settings, create_sqlite_app, monkeypatch
) -> None:
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def stalled(services, stop_event):
        async with services.session_factory() as session:
            await session.scalar(text("SELECT 1"))
            started.set()
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                cancelled.set()
                raise

    monkeypatch.setattr("app.main.BACKGROUND_SHUTDOWN_GRACE_SECONDS", 0)
    monkeypatch.setattr("app.main.cleanup_loop", _idle_loop)
    monkeypatch.setattr("app.main.health_loop", stalled)
    monkeypatch.setattr("app.main.report_loop", _idle_loop)
    async with LifespanManager(create_sqlite_app(sqlite_settings[0])):
        await asyncio.wait_for(started.wait(), timeout=5)
    assert cancelled.is_set()


async def test_database_policy_form_survives_disabled_submit_button(sqlite_settings) -> None:
    app = create_app(sqlite_settings[0])
    async with LifespanManager(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        services = app.state.services
        now = utcnow()
        async with services.session_factory() as db:
            ds = DataSource(name="test", host="localhost", username="u", password_cipher="x",
                            default_database="demo", is_read_only=0, enabled=0,
                            created_at=now, updated_at=now)
            db.add(ds)
            await db.flush()
            db.add(DataSourceDatabase(datasource_id=ds.id, name="demo", is_read_only=1,
                                      created_at=now, updated_at=now))
            await db.commit()

        await client.post("/admin/login", data={"username": "admin", "password": "admin-test-123"})
        master = f"/admin/datasources/{ds.id}/policy"
        target = f"/admin/datasources/{ds.id}/databases/demo/policy"
        for mode in ("0", "1"):
            page = await client.get(master)
            form = page.text.split(f'action="{target}"', 1)[1].split("</form>", 1)[0]
            # app.js disables the submitter before serialization. Submit only hidden controls.
            data = dict(re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', form))
            assert data["read_only"] == mode
            if mode == "0":
                assert (await client.post(target, data=data)).status_code == 400
                data["confirm"] = "1"
                for url, field in ((target, "read_only"), (master, "is_read_only")):
                    for value in (None, "bad", ["0", "1"]):
                        invalid = {"_csrf": data["_csrf"], "confirm": "1"}
                        if value is not None:
                            invalid[field] = value
                        assert (await client.post(url, data=invalid)).status_code == 400
                assert (await services.datasources.get(ds.id)).is_read_only == 0
                assert (await services.datasources.stored_database_read_only(ds.id))["demo"]
            assert (await client.post(target, data=data)).status_code == 302
            stored = await services.datasources.stored_database_read_only(ds.id)
            assert stored["demo"] == (mode == "1")


async def test_schema_pragmas_and_foreign_key_cascades(sqlite_settings) -> None:
    settings, _ = sqlite_settings
    engine = create_management_engine(settings)
    try:
        await ensure_schema(engine)
        await ensure_schema(engine)  # idempotent replay

        factory = create_session_factory(engine)
        async with factory() as session:
            journal = await session.scalar(text("PRAGMA journal_mode"))
            foreign_keys = await session.scalar(text("PRAGMA foreign_keys"))
            tables = set(
                (await session.execute(text("SELECT name FROM sqlite_master WHERE type='table'"))).scalars()
            )
            retention = await session.scalar(
                text("SELECT setting_value FROM system_setting WHERE setting_key='audit_retention_days'")
            )
        assert journal == "wal"
        assert foreign_keys == 1
        assert EXPECTED_TABLES <= tables
        assert retention == "180"

        now = utcnow()
        async with factory() as session:
            datasource = DataSource(
                name="ds",
                host="127.0.0.1",
                port=3306,
                username="u",
                password_cipher="cipher",
                default_database="demo",
                is_read_only=1,
                enabled=1,
                created_at=now,
                updated_at=now,
            )
            token = ApiToken(
                user_name="u",
                token_hash="h" * 64,
                token_prefix="gw_test",
                enabled=1,
                created_at=now,
            )
            session.add_all([datasource, token])
            await session.flush()
            session.add_all(
                [
                    DataSourceDatabase(
                        datasource_id=datasource.id,
                        name="demo",
                        is_read_only=1,
                        created_at=now,
                        updated_at=now,
                    ),
                    MaskingRule(
                        datasource_id=datasource.id,
                        database_name="demo",
                        table_name="users",
                        column_name="phone",
                        strategy="mask",
                        created_at=now,
                        updated_at=now,
                    ),
                    TokenScopeRow(
                        token_id=token.id,
                        scope_json="{}",
                        created_at=now,
                        updated_at=now,
                    ),
                    ExportCredential(
                        account_name="gw_export",
                        auth_string="a" * 40,
                        token_id=token.id,
                        datasource_id=datasource.id,
                        default_database="demo",
                        issued_by="admin",
                        expires_at=now,
                        created_at=now,
                    ),
                ]
            )
            await session.commit()
            datasource_id, token_id = datasource.id, token.id

        # The services rely on ON DELETE CASCADE instead of deleting child rows themselves.
        async with factory() as session:
            await session.delete(await session.get(DataSource, datasource_id))
            await session.delete(await session.get(ApiToken, token_id))
            await session.commit()

        async with factory() as session:
            for table in (
                "datasource",
                "datasource_database",
                "masking_rule",
                "api_token",
                "token_scope",
                "export_credential",
            ):
                count = await session.scalar(text(f"SELECT COUNT(*) FROM {table}"))
                assert count == 0, table
    finally:
        await engine.dispose()


async def test_missing_columns_are_added_to_existing_sqlite_files(sqlite_settings) -> None:
    settings, _ = sqlite_settings
    engine = create_management_engine(settings)
    try:
        await ensure_schema(engine)
        async with engine.begin() as conn:
            await conn.exec_driver_sql("ALTER TABLE audit_log DROP COLUMN credential_account")
            await conn.exec_driver_sql("ALTER TABLE api_token DROP COLUMN scope_version")

        await ensure_schema(engine)

        async with engine.connect() as conn:
            columns = [
                row[1]
                for row in (await conn.exec_driver_sql("PRAGMA table_info(audit_log)")).fetchall()
            ]
            token_columns = [
                row[1]
                for row in (await conn.exec_driver_sql("PRAGMA table_info(api_token)")).fetchall()
            ]
        assert columns.count("credential_account") == 1
        assert token_columns.count("scope_version") == 1
    finally:
        await engine.dispose()


async def test_missing_actor_columns_and_index_are_added(sqlite_settings) -> None:
    settings, _ = sqlite_settings
    engine = create_management_engine(settings)
    try:
        await ensure_schema(engine)
        async with engine.begin() as conn:
            # SQLite refuses to drop an indexed column; remove the index first.
            await conn.exec_driver_sql("DROP INDEX idx_audit_actor")
            for column in ("actor_provider", "actor_id", "actor_name", "actor_trust"):
                await conn.exec_driver_sql(f"ALTER TABLE audit_log DROP COLUMN {column}")
            await conn.exec_driver_sql("ALTER TABLE api_token DROP COLUMN actor_policy")

        await ensure_schema(engine)

        async with engine.connect() as conn:
            audit_columns = {
                row[1]
                for row in (await conn.exec_driver_sql("PRAGMA table_info(audit_log)")).fetchall()
            }
            token_columns = {
                row[1]
                for row in (await conn.exec_driver_sql("PRAGMA table_info(api_token)")).fetchall()
            }
            audit_indexes = {
                row[1]
                for row in (await conn.exec_driver_sql("PRAGMA index_list(audit_log)")).fetchall()
            }
        assert {"actor_provider", "actor_id", "actor_name", "actor_trust"} <= audit_columns
        assert "actor_policy" in token_columns
        assert "idx_audit_actor" in audit_indexes
    finally:
        await engine.dispose()


async def test_audit_cleanup_catchup_state_roundtrip(sqlite_settings) -> None:
    settings, _ = sqlite_settings
    engine = create_management_engine(settings)
    try:
        await ensure_schema(engine)
        audit = AuditService(create_session_factory(engine))

        assert await audit.cleanup_due() is True
        await audit.mark_cleanup_done()
        assert await audit.cleanup_due() is False

        await audit.mark_cleanup_done(utcnow() - timedelta(hours=21))
        assert await audit.cleanup_due() is True
    finally:
        await engine.dispose()


async def test_sqlite_remark_upgrade(sqlite_settings):
    from tests.remark_upgrade import check_remark_upgrade

    engine = create_management_engine(sqlite_settings[0])
    try:
        await check_remark_upgrade(engine)
    finally:
        await engine.dispose()


async def test_mfa_upgrade_adds_nullable_fields_and_trust_index(sqlite_settings):
    engine = create_management_engine(sqlite_settings[0])
    try:
        await ensure_schema(engine)
        async with engine.begin() as conn:
            await conn.exec_driver_sql("DROP INDEX idx_admin_login_trust")
            await conn.exec_driver_sql("ALTER TABLE admin_login_event DROP COLUMN trust_hash")
            await conn.exec_driver_sql("ALTER TABLE admin_user DROP COLUMN mfa_display_hash")
            await conn.exec_driver_sql("ALTER TABLE admin_user DROP COLUMN totp_setup_owner")
            await conn.exec_driver_sql("ALTER TABLE admin_user DROP COLUMN totp_setup_until")
        await ensure_schema(engine)
        await ensure_schema(engine)
        async with engine.connect() as conn:
            await conn.exec_driver_sql("SELECT mfa_display_hash, totp_setup_owner, totp_setup_until FROM admin_user")
            await conn.exec_driver_sql("SELECT trust_hash FROM admin_login_event")
            rows = await conn.exec_driver_sql("PRAGMA index_list(admin_login_event)")
            assert "idx_admin_login_trust" in {row[1] for row in rows}
    finally:
        await engine.dispose()
