"""A stuck export statement must time out, be killed, and not poison the pool."""

import asyncio
from types import SimpleNamespace

import pytest

from app.datasources.export_pool import ExportPool


class _SlowCursor:
    async def execute(self, _sql: str) -> None:
        await asyncio.sleep(10)

    async def close(self) -> None:
        pass


class _Conn:
    def __init__(self) -> None:
        self.closed = False

    async def select_db(self, _database: str) -> None:
        pass

    async def cursor(self, _cursor_type) -> _SlowCursor:
        return _SlowCursor()

    def thread_id(self) -> int:
        return 42

    def close(self) -> None:
        self.closed = True


class _Pool:
    def __init__(self) -> None:
        self.conn = _Conn()
        self.released = False

    async def acquire(self) -> _Conn:
        return self.conn

    def release(self, _conn) -> None:
        self.released = True


async def test_export_statement_timeout_kills_and_discards_connection():
    settings = SimpleNamespace(
        master_key_bytes=b"k" * 32,
        mysql_export_max_concurrent=2,
        mysql_export_query_timeout_seconds=0.01,
    )
    pool = ExportPool(settings)
    fake_pool = _Pool()
    killed: list[int] = []

    async def fake_get(_datasource):
        return fake_pool

    async def fake_kill(_datasource, thread_id: int) -> None:
        killed.append(thread_id)

    pool.get = fake_get  # type: ignore[method-assign]
    pool.kill_query = fake_kill  # type: ignore[method-assign]

    with pytest.raises(TimeoutError):
        async with pool.stream_cursor(SimpleNamespace(id=1), "SELECT SLEEP(3600)", "db"):
            pass

    assert killed == [42]
    assert fake_pool.conn.closed is True
    assert fake_pool.released is True