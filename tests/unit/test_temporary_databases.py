"""Exercise database ownership and cleanup without a MySQL server."""

from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import pytest

from tests.integration.databases import DatabaseCleanupError, temporary_engine


@pytest.mark.parametrize("key", ["GATEWAY_DB_URL", "gateway_db_url", "GateWay_Db_Url"])
async def test_process_setup_masks_ambient_and_dotenv_urls(key, monkeypatch, tmp_path):
    from app.config import Settings
    from app.db.schema import create_management_engine
    from tests.fixture_env import prepare_test_environment

    monkeypatch.chdir(tmp_path)
    folder = tmp_path / "unrelated"
    url = f"sqlite+aiosqlite:///{folder.as_posix()}"
    (tmp_path / ".env").write_text(
        f"GATEWAY_DB_URL={url}/dotenv.db\n", encoding="utf-8"
    )
    monkeypatch.setenv(key, f"{url}/process.db")
    prepare_test_environment()
    settings = Settings()
    assert settings.db_url is None
    engine = create_management_engine(settings)
    try:
        assert engine.url.get_backend_name() == "mysql"
    finally:
        await engine.dispose()
    assert not folder.exists()


class FakeEngine:
    def __init__(self, *, existing=(), blocked=(), fail_commit=False):
        self.databases = set(existing)
        self.blocked = blocked
        self.fail_commit = fail_commit
        self.drops = []
        self.dispose = AsyncMock()

    @asynccontextmanager
    async def begin(self):
        yield self
        if self.fail_commit:
            self.fail_commit = False
            raise RuntimeError("connection lost after DDL")

    async def exec_driver_sql(self, sql):
        name = sql.split("`")[1]
        if sql.startswith("CREATE DATABASE "):
            if name in self.databases:
                raise RuntimeError("already exists")
            self.databases.add(name)
        else:
            assert sql.startswith("DROP DATABASE IF EXISTS ")
            self.drops.append(name)
            if name in self.blocked:
                raise RuntimeError("private driver detail")
            self.databases.remove(name)


async def test_partial_create_never_drops_a_collision_or_unattempted_name():
    engine = FakeEngine(existing=["collision", "untouched"])
    with pytest.raises(RuntimeError, match="already exists"):
        async with temporary_engine(engine, ["mine", "collision", "untouched"]):
            pytest.fail("setup should have stopped")
    assert engine.drops == ["mine"]
    assert engine.databases == {"collision", "untouched"}
    engine.dispose.assert_awaited_once()


async def test_successful_ddl_is_owned_even_if_transaction_exit_fails():
    engine = FakeEngine(fail_commit=True)
    with pytest.raises(RuntimeError, match="lost after DDL"):
        async with temporary_engine(engine, ["mine"]):
            pytest.fail("setup should have stopped")
    assert engine.drops == ["mine"]
    engine.dispose.assert_awaited_once()


async def test_cleanup_attempts_every_drop_and_reports_all_failures():
    engine = FakeEngine(blocked=["first", "last"])
    with pytest.raises(DatabaseCleanupError) as caught:
        async with temporary_engine(engine, ["first", "middle", "last"]):
            assert len(engine.databases) == 3
    assert engine.drops == ["last", "middle", "first"]
    assert engine.databases == {"first", "last"}
    assert "first" in str(caught.value) and "last" in str(caught.value)
    assert "private" not in str(caught.value)
    engine.dispose.assert_awaited_once()


async def test_cleanup_preserves_primary_and_notes_both_release_failures():
    engine = FakeEngine(blocked=["mine"])
    engine.dispose.side_effect = RuntimeError("private disposal detail")
    with pytest.raises(ValueError, match="seed failed") as caught:
        async with temporary_engine(engine, ["mine"]):
            raise ValueError("seed failed")
    note = " ".join(caught.value.__notes__)
    assert "mine" in note and "disposal failed" in note and "private" not in note
    engine.dispose.assert_awaited_once()


async def test_best_effort_mode_still_logs_and_releases_the_engine(caplog):
    engine = FakeEngine(blocked=["mine"])
    async with temporary_engine(engine, ["mine"], strict=False):
        pass
    assert "cleanup failed for mine" in caplog.text
    assert "private" not in caplog.text
    engine.dispose.assert_awaited_once()


async def test_invalid_identifiers_do_not_reach_the_driver():
    engine = FakeEngine()
    with pytest.raises(ValueError, match="identifier"):
        async with temporary_engine(engine, ["bad`name"]):
            pytest.fail("invalid name accepted")
    assert not engine.databases and not engine.drops
    engine.dispose.assert_awaited_once()


async def test_seed_engine_disposal_is_fatal_without_driver_details():
    engine = FakeEngine()
    engine.dispose.side_effect = RuntimeError("private disposal detail")
    with pytest.raises(DatabaseCleanupError, match="disposal failed") as caught:
        async with temporary_engine(engine):
            pass
    assert "private" not in str(caught.value)
    assert not engine.drops


async def test_fixture_uses_temporary_management_database_even_with_ambient_url(
    monkeypatch,
):
    from tests.integration import conftest

    admin, business = FakeEngine(), FakeEngine()
    engines = iter([admin, business])
    monkeypatch.setenv("GATEWAY_DB_URL", "sqlite+aiosqlite:///unrelated.db")
    monkeypatch.setattr(
        conftest, "create_async_engine", lambda *_a, **_kw: next(engines)
    )
    monkeypatch.setattr(conftest, "_seed_business_database", AsyncMock())

    def capture_settings(settings):
        assert settings.management_url.database in admin.databases
        assert settings.management_url.host == "test.invalid"
        raise RuntimeError("stop before app startup")

    monkeypatch.setattr(conftest, "create_app", capture_settings)
    config = dict(
        prefix="dbgw_test",
        host="test.invalid",
        port=3306,
        user="test",
        password="test",
        admin_user="admin",
        admin_password="admin-test-123",
    )
    fixture = conftest.env.__wrapped__(config, None, True)
    with pytest.raises(RuntimeError, match="stop before app startup"):
        await anext(fixture)
    assert not admin.databases and len(admin.drops) == 2
    admin.dispose.assert_awaited_once()
    business.dispose.assert_awaited_once()
