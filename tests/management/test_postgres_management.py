"""PostgreSQL management-store schema upgrades and admin operations.

Runs in CI's pg-management-tests job (TEST_PG_URL points at a disposable PostgreSQL 16).
Skipped cleanly on developer machines where TEST_PG_URL is unset.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
from unittest.mock import AsyncMock

import httpx
import pytest
from asgi_lifespan import LifespanManager
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.config import Settings
from app.db.schema import create_management_engine, create_session_factory, ensure_schema
from app.main import create_app
from app.security import admin_accounts
from app.security.admin_auth import authenticate_admin
from app.security.admin_rbac import ROLE_OPERATOR
from app.tokens.scope import TokenScope
from tests.join_upgrade import check_join_upgrade
from tests.remark_upgrade import check_remark_upgrade

PG_URL = os.environ.get("TEST_PG_URL", "")

pytestmark = pytest.mark.skipif(
    not PG_URL, reason="TEST_PG_URL not set; skipping PostgreSQL management-store tests"
)


def _settings() -> Settings:
    return Settings(
        _env_file=None,
        master_key=base64.b64encode(b"p" * 32).decode("ascii"),
        db_url=PG_URL,
        db_host=None,
        admin_user="pg_admin",
        admin_password="pg-admin-pass-123",
        admin_mfa_mode="off",
        log_level="WARNING",
    )


async def _reset_public_schema(engine) -> None:
    async with engine.begin() as conn:
        await conn.exec_driver_sql("DROP SCHEMA IF EXISTS public CASCADE")
        await conn.exec_driver_sql("CREATE SCHEMA public")


@pytest.fixture
async def pg_engine():
    engine = create_management_engine(_settings())
    try:
        await _reset_public_schema(engine)
        yield engine
    finally:
        await _reset_public_schema(engine)
        await engine.dispose()


async def test_postgres_join_audit_upgrade(pg_engine):
    await ensure_schema(pg_engine)
    await check_join_upgrade(pg_engine)


async def test_postgres_join_route_upgrade(pg_engine):
    await ensure_schema(pg_engine)
    async with pg_engine.begin() as conn:
        await conn.exec_driver_sql("DROP TABLE audit_join_leg")
        await conn.exec_driver_sql("ALTER TABLE api_token DROP COLUMN route_subject_id")
        await conn.exec_driver_sql(
            "INSERT INTO api_token (user_name, token_hash, token_prefix, actor_policy, "
            "token_kind, enabled, created_at) VALUES "
            "('a', 'hash-a', 'a', 'ignore', 'access', 1, NOW()), "
            "('b', 'hash-b', 'b', 'ignore', 'access', 1, NOW())"
        )

    await ensure_schema(pg_engine)
    query = "SELECT route_subject_id FROM api_token ORDER BY id"
    async with pg_engine.connect() as conn:
        subjects = (await conn.exec_driver_sql(query)).scalars().all()
        assert len(set(subjects)) == 2 and all(s.startswith("rs_") for s in subjects)
        assert await conn.scalar(text("SELECT COUNT(*) FROM audit_join_leg")) == 0
    await ensure_schema(pg_engine)
    async with pg_engine.begin() as conn:
        assert (await conn.exec_driver_sql(query)).scalars().all() == subjects
        for value in (subjects[0], None):
            with pytest.raises(IntegrityError):
                async with conn.begin_nested():
                    await conn.execute(
                        text("UPDATE api_token SET route_subject_id = :value WHERE user_name = 'b'"),
                        {"value": value},
                    )


async def test_postgres_remark_upgrade(pg_engine):
    await check_remark_upgrade(pg_engine)


async def test_postgres_upgrade_widens_columns_syncs_uniques_and_backfills_defaults(pg_engine) -> None:
    await ensure_schema(pg_engine)
    factory = create_session_factory(pg_engine)

    # Simulate a pre-0.1.0 database that already holds data with narrower VARCHAR columns,
    # no RBAC/TLS columns, and no slot_key unique constraint on ai_report.
    async with pg_engine.begin() as conn:
        await conn.exec_driver_sql(
            "ALTER TABLE system_setting ALTER COLUMN setting_value TYPE VARCHAR(1024)"
        )
        await conn.exec_driver_sql(
            "ALTER TABLE export_credential ALTER COLUMN source_ip TYPE VARCHAR(255)"
        )
        await conn.exec_driver_sql(
            "ALTER TABLE ai_report DROP CONSTRAINT IF EXISTS uq_ai_report_slot"
        )
        await conn.exec_driver_sql("DROP INDEX IF EXISTS uq_ai_report_slot")
        await conn.exec_driver_sql("ALTER TABLE admin_user DROP COLUMN role")
        await conn.exec_driver_sql("ALTER TABLE admin_user DROP COLUMN enabled")
        await conn.exec_driver_sql("ALTER TABLE datasource DROP COLUMN tls_mode")
        await conn.exec_driver_sql("ALTER TABLE datasource DROP COLUMN tls_ca")
        await conn.exec_driver_sql(
            "INSERT INTO admin_user (username, password_hash, session_version, created_at, updated_at) "
            "VALUES ('legacy_admin', 'hash', 0, NOW(), NOW())"
        )
        await conn.exec_driver_sql(
            "INSERT INTO datasource (name, host, port, username, password_cipher, default_database, "
            "is_read_only, enabled, created_at, updated_at) VALUES "
            "('legacy_ds', '127.0.0.1', 3306, 'u', 'cipher', 'demo', 1, 1, NOW(), NOW())"
        )

    await ensure_schema(pg_engine)
    await ensure_schema(pg_engine)  # idempotent replay

    async with pg_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT table_name, column_name, character_maximum_length "
                    "FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND "
                    "((table_name = 'system_setting' AND column_name = 'setting_value') OR "
                    "(table_name = 'export_credential' AND column_name = 'source_ip'))"
                )
            )
        ).all()
        lengths = {(r[0], r[1]): r[2] for r in rows}
        assert lengths[("system_setting", "setting_value")] == 4096
        assert lengths[("export_credential", "source_ip")] == 1024

        legacy_admin = (
            await conn.execute(
                text("SELECT role, enabled FROM admin_user WHERE username = 'legacy_admin'")
            )
        ).one()
        assert legacy_admin[0] == "super_admin" and legacy_admin[1] == 1
        legacy_ds = (
            await conn.execute(
                text("SELECT tls_mode, tls_ca FROM datasource WHERE name = 'legacy_ds'")
            )
        ).one()
        assert legacy_ds[0] == "disable" and legacy_ds[1] is None

    # Unique constraint restored on existing table: duplicate slot_key must fail.
    async with pg_engine.begin() as conn:
        await conn.exec_driver_sql(
            "INSERT INTO ai_report (trigger_type, status, slot_key, period_start, period_end, created_at) "
            "VALUES ('cron', 'success', 'slot-1', NOW(), NOW(), NOW())"
        )
        with pytest.raises(IntegrityError):
            async with conn.begin_nested():
                await conn.exec_driver_sql(
                    "INSERT INTO ai_report (trigger_type, status, slot_key, period_start, period_end, created_at) "
                    "VALUES ('cron', 'success', 'slot-1', NOW(), NOW(), NOW())"
                )

    assert await admin_accounts.list_admins(factory)  # ORM model columns all present


async def test_postgres_admin_crud_and_audit(pg_engine) -> None:
    await ensure_schema(pg_engine)
    factory = create_session_factory(pg_engine)
    settings = _settings()

    from app.db.schema import seed_admin

    async with factory() as session:
        await seed_admin(session, settings)

    services_stub = type("S", (), {"session_factory": factory})()
    root = await authenticate_admin(services_stub, "pg_admin", "pg-admin-pass-123")
    assert root is not None and root.role == "super_admin"

    created = await admin_accounts.create_admin(
        factory,
        username="ops_pg",
        password="ops-pass-12345",
        role=ROLE_OPERATOR,
        actor_username="pg_admin",
    )
    assert created.role == ROLE_OPERATOR and created.enabled == 1

    _, _, changed = await admin_accounts.set_enabled(
        factory, admin_id=created.id, enabled=False, actor_admin_id=root.id
    )
    assert changed
    assert await authenticate_admin(services_stub, "ops_pg", "ops-pass-12345") is None

    await admin_accounts.set_enabled(
        factory, admin_id=created.id, enabled=True, actor_admin_id=root.id
    )
    assert await authenticate_admin(services_stub, "ops_pg", "ops-pass-12345") is not None


async def test_postgres_full_app_boot_and_admin_login(pg_engine) -> None:
    settings = _settings()
    app = create_app(settings)
    async with LifespanManager(app, startup_timeout=60):
        services = app.state.services
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test", follow_redirects=False
        ) as client:
            ready = await client.get("/readyz")
            assert ready.status_code == 200
            assert ready.json()["management_backend"] == "postgresql"

            login = await client.post(
                "/admin/login",
                data={"username": "pg_admin", "password": "pg-admin-pass-123"},
            )
            assert login.status_code == 302

            dashboard = await client.get("/admin")
            assert dashboard.status_code == 200
            assert 'href="/admin/admins"' in dashboard.text

            page = await client.get("/admin/admins")
            assert page.status_code == 200
            assert "pg_admin" in page.text

            cleanup_rows = await services.audit.recent(5)
            assert isinstance(cleanup_rows, list)

        # Clean up tasks started by lifespan cleanly before dropping schema.
        await asyncio.sleep(0)


async def test_postgres_scope_simulation_only_changes_grants_on_save(pg_engine, monkeypatch) -> None:
    # The management database is real. This test needs no upstream MySQL server.
    monkeypatch.setattr("app.datasources.service.test_connection", AsyncMock())
    app = create_app(_settings())
    async with LifespanManager(app, startup_timeout=60), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        services = app.state.services
        ds = await services.datasources.create(
            name="warehouse", host="127.0.0.1", port=3306, username="reader",
            password="test-only", default_database="sales",
        )
        saved = TokenScope.from_dict(dict(
            datasources=[ds.id], tables=[[ds.id, "sales", "users"]],
            columns=[[ds.id, "sales", "users", "phone"]], unrestricted_tables=[],
            unrestricted_databases=[[ds.id, "archive"]],
        ))
        _, token = await services.tokens.create("pg-scope", saved)
        url = f"/admin/tokens/{token.id}/scope"
        login = await client.post(
            "/admin/login", data={"username": "pg_admin", "password": "pg-admin-pass-123"}
        )
        assert login.status_code == 302
        page = await client.get(f"/admin/tokens/{token.id}/edit")
        assert page.status_code == 200
        csrf = re.search(r'name="_csrf" value="([^"]+)"', page.text).group(1)
        draft = dict(datasources=[ds.id], tables=[], columns=[], unrestricted_tables=[], unrestricted_databases=[])
        fields = dict(
            scope_ds_mode="specified", scope_payload=json.dumps(draft),
            scope_version="0",
        )
        result = await client.post(
            "/admin/tokens/scope/simulate", headers={"X-CSRF-Token": csrf},
            json=dict(**fields, datasource_id=ds.id, database="sales", sql="SELECT phone FROM users"),
        )
        assert result.status_code == 200
        assert result.json()["code"] == "DATABASE_DENIED"
        assert (await client.get(url)).json()["scope"] == saved.to_dict()
        assert (await client.post(url, data=dict(**fields, _csrf=csrf))).status_code == 302
        assert (await client.get(url)).json()["scope"] == draft
        rows, total, _, first = await services.tokens.history_page(token.id, 1)
        assert total == 2 and first.event_type == "token_issued"
        assert rows[0].user_name == "pg_admin" and not rows[0].expanded
        detail = await client.get(f"/admin/audit/{rows[0].request_id}?view=removed")
        assert detail.status_code == 200 and "phone" in detail.text and "archive" in detail.text
