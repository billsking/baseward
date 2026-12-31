"""Datasource health checks: interval validation, registry bookkeeping, and loop behavior (no MySQL)."""

from __future__ import annotations

import asyncio
import base64
from types import SimpleNamespace

import pytest
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.config import Settings, validate_health_interval
from app.datasources import health as module
from app.datasources.health import HealthRegistry, HealthState, check_datasource, health_loop, run_round
from app.datasources.service import DataSourceService
from app.db.models import Base, SystemSetting
from app.errors import DataSourceConnectionError, ValidationError

MASTER_KEY = base64.b64encode(b"k" * 32).decode("ascii")


@pytest.mark.parametrize("seconds", [0, 10, 60, 86400])
def test_validate_health_interval_accepts(seconds: int) -> None:
    assert validate_health_interval(seconds) == seconds


@pytest.mark.parametrize("seconds", [-1, 1, 9, 86401])
def test_validate_health_interval_rejects(seconds: int) -> None:
    with pytest.raises(ValueError):
        validate_health_interval(seconds)


def test_settings_reject_intervals_between_1_and_9() -> None:
    with pytest.raises(PydanticValidationError):
        Settings(_env_file=None, master_key=MASTER_KEY, datasource_health_interval_seconds=5)


def _row(datasource_id: int = 1, *, enabled: int = 1) -> SimpleNamespace:
    return SimpleNamespace(
        id=datasource_id,
        name=f"ds-{datasource_id}",
        host="127.0.0.1",
        port=3306,
        username="reader",
        password_cipher="cipher",
        default_database="demo",
        enabled=enabled,
    )


def test_registry_record_snapshot_prune() -> None:
    registry = HealthRegistry()
    state = HealthState("healthy", module.utcnow(), 3, None)
    registry.record(1, state)
    assert registry.get(1) == state
    assert registry.snapshot() == {1: state}

    registry.record(2, state)
    registry.prune({1})
    assert registry.get(2) is None
    assert set(registry.snapshot()) == {1}


async def test_check_datasource_records_healthy(monkeypatch) -> None:
    monkeypatch.setattr(module, "decrypt_secret", lambda cipher, key: "password")

    async def fake_test(host, port, username, password, database, **kwargs) -> int:
        assert (host, port, username, password, database) == (
            "127.0.0.1",
            3306,
            "reader",
            "password",
            "demo",
        )
        return 12

    monkeypatch.setattr(module, "test_connection", fake_test)
    registry = HealthRegistry()
    await check_datasource(_row(), b"k" * 32, registry)
    state = registry.get(1)
    assert state is not None
    assert state.status == "healthy"
    assert state.latency_ms == 12
    assert state.error is None


async def test_check_datasource_records_unhealthy(monkeypatch) -> None:
    monkeypatch.setattr(module, "decrypt_secret", lambda cipher, key: "password")

    async def fake_test(*args, **kwargs) -> int:
        raise DataSourceConnectionError("数据源连接失败（错误码 2003）")

    monkeypatch.setattr(module, "test_connection", fake_test)
    registry = HealthRegistry()
    await check_datasource(_row(), b"k" * 32, registry)
    state = registry.get(1)
    assert state is not None
    assert state.status == "unhealthy"
    assert "2003" in (state.error or "")


async def test_check_datasource_swallows_unexpected_errors(monkeypatch) -> None:
    def broken_decrypt(cipher, key):
        raise RuntimeError("bad ciphertext")

    monkeypatch.setattr(module, "decrypt_secret", broken_decrypt)
    monkeypatch.setattr(module.logger, "exception", lambda *args, **kwargs: None)
    registry = HealthRegistry()
    await check_datasource(_row(), b"k" * 32, registry)
    state = registry.get(1)
    assert state is not None
    assert state.status == "unhealthy"
    assert state.error == "健康检查执行失败"


class _FakeServices:
    def __init__(self, rows, interval: int = 60) -> None:
        self.datasources = self
        self.rows = rows
        self.interval = interval
        self.interval_read = asyncio.Event()
        self.settings = SimpleNamespace(master_key_bytes=b"k" * 32)
        self.datasource_health = HealthRegistry()

    async def list_all(self):
        return list(self.rows)

    async def get_health_interval_seconds(self) -> int:
        self.interval_read.set()
        return self.interval


async def test_run_round_checks_only_enabled_and_prunes_deleted(monkeypatch) -> None:
    checked: list[int] = []

    async def fake_check(row, master_key, registry) -> None:
        checked.append(row.id)
        registry.record(row.id, HealthState("healthy", module.utcnow(), 1, None))

    monkeypatch.setattr(module, "check_datasource", fake_check)
    services = _FakeServices([_row(1), _row(2, enabled=0)])
    services.datasource_health.record(2, HealthState("unhealthy", module.utcnow(), 1, "old"))
    services.datasource_health.record(99, HealthState("healthy", module.utcnow(), 1, None))

    await run_round(services, services.datasource_health)

    assert checked == [1]
    assert services.datasource_health.get(99) is None
    assert services.datasource_health.get(2).error == "old"


async def test_loop_skips_rounds_when_disabled(monkeypatch) -> None:
    calls: list[int] = []

    async def fake_round(services, registry) -> None:
        calls.append(1)

    monkeypatch.setattr(module, "run_round", fake_round)
    services = _FakeServices([], interval=0)
    stop = asyncio.Event()
    task = asyncio.create_task(health_loop(services, stop))
    try:
        await asyncio.wait_for(services.interval_read.wait(), timeout=1)
    finally:
        stop.set()
        await asyncio.wait_for(task, timeout=1)
    assert calls == []


@pytest.mark.parametrize("initial_interval", [0, 60])
async def test_loop_runs_as_soon_as_enabled_then_stops(monkeypatch, initial_interval) -> None:
    calls: list[int] = []
    services = _FakeServices([], interval=initial_interval)
    stop = asyncio.Event()
    reads = 0

    async def read_interval() -> int:
        nonlocal reads
        reads += 1
        return initial_interval if reads == 1 else 60

    async def fake_round(services, registry) -> None:
        calls.append(reads)
        stop.set()

    monkeypatch.setattr(services, "get_health_interval_seconds", read_interval)
    monkeypatch.setattr(module, "run_round", fake_round)
    monkeypatch.setattr(module, "HEALTH_TICK_SECONDS", 0)
    await asyncio.wait_for(health_loop(services, stop), timeout=1)
    assert calls == [1 if initial_interval else 2]


@pytest.fixture
async def session_factory():
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


def _service(session_factory, default_interval: int = 90) -> DataSourceService:
    settings = Settings(
        _env_file=None,
        master_key=MASTER_KEY,
        datasource_health_interval_seconds=default_interval,
    )
    return DataSourceService(session_factory, settings, pool=None, export_pool=None)


async def test_interval_falls_back_to_env_default(session_factory) -> None:
    service = _service(session_factory)
    assert await service.get_health_interval_seconds() == 90


async def test_interval_saved_value_wins(session_factory) -> None:
    service = _service(session_factory)
    await service.set_health_interval_seconds(120)
    assert await service.get_health_interval_seconds() == 120
    await service.set_health_interval_seconds(0)
    assert await service.get_health_interval_seconds() == 0


async def test_interval_save_validates(session_factory) -> None:
    service = _service(session_factory)
    with pytest.raises(ValidationError):
        await service.set_health_interval_seconds(5)


async def test_interval_invalid_stored_value_falls_back(session_factory) -> None:
    service = _service(session_factory)
    async with session_factory() as session:
        session.add(
            SystemSetting(
                setting_key=module.HEALTH_INTERVAL_SETTING_KEY,
                setting_value="not-a-number",
                updated_at=module.utcnow(),
            )
        )
        await session.commit()
    assert await service.get_health_interval_seconds() == 90
