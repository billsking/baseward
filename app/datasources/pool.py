"""Cache business-database pools per datasource."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time

from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.config import Settings
from app.datasources.tls import (
    attach_checkout_tls_guard,
    tls_connect_args,
    validate_tls_settings,
    verify_async_connection_tls,
)
from app.errors import DataSourceConnectionError
from app.i18n import t
from app.security.crypto import decrypt_secret

logger = logging.getLogger(__name__)

CONNECT_TIMEOUT_SECONDS = 5
TEST_TIMEOUT_SECONDS = 10


def _connection_url(host: str, port: int, username: str, password: str, database: str) -> URL:
    return URL.create(
        "mysql+aiomysql",
        username=username,
        password=password,
        host=host,
        port=port,
        database=database,
        query={"charset": "utf8mb4"},
    )


def _errno_of(exc: BaseException) -> int | None:
    original = getattr(exc, "orig", exc)
    args = getattr(original, "args", ())
    if args and isinstance(args[0], int):
        return args[0]
    return None


async def test_connection(
    host: str,
    port: int,
    username: str,
    password: str,
    database: str,
    *,
    tls_mode: str = "disable",
    tls_ca: str | None = None,
) -> int:
    """Run SELECT 1 on a temporary connection and return elapsed milliseconds; exceptions carry no password."""
    tls_mode, tls_ca = validate_tls_settings(tls_mode, tls_ca)
    engine = create_async_engine(
        _connection_url(host, port, username, password, database),
        pool_pre_ping=True,
        connect_args={
            "connect_timeout": CONNECT_TIMEOUT_SECONDS,
            **tls_connect_args(tls_mode, tls_ca),
        },
    )
    started = time.perf_counter()
    try:
        async with asyncio.timeout(TEST_TIMEOUT_SECONDS):
            async with engine.connect() as conn:
                await verify_async_connection_tls(conn, tls_mode)
                await conn.exec_driver_sql("SELECT 1")
    except DataSourceConnectionError:
        raise
    except Exception as exc:  # noqa: BLE001 - normalized into a business exception
        errno = _errno_of(exc)
        detail = f"（错误码 {errno}）" if errno is not None else ""
        logger.warning("数据源连接测试失败 %s:%s%s", host, port, detail)
        raise DataSourceConnectionError(
            t(
                "error.datasource.connection_failed",
                detail=t("error.datasource.error_code", errno=errno) if errno is not None else "",
            )
        ) from exc
    finally:
        await engine.dispose()
    return int((time.perf_counter() - started) * 1000)


class DataSourcePool:
    """One engine per datasource; rebuilt when the config signature changes."""

    def __init__(self, settings: Settings) -> None:
        self._master_key = settings.master_key_bytes
        self._pool_size = settings.datasource_pool_size
        self._max_overflow = settings.datasource_pool_max_overflow
        # SQLAlchemy reserves -1 for "never recycle"; a configured 0 maps onto it.
        recycle = settings.datasource_pool_recycle_seconds
        self._pool_recycle = recycle if recycle > 0 else -1
        self._engines: dict[int, tuple[str, AsyncEngine]] = {}
        self._lock = asyncio.Lock()

    @staticmethod
    def _signature(datasource) -> str:
        raw = (
            f"{datasource.host}|{datasource.port}|{datasource.username}|"
            f"{datasource.password_cipher}|{datasource.default_database}|"
            f"{getattr(datasource, 'tls_mode', 'disable')}|{getattr(datasource, 'tls_ca', None) or ''}"
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    async def get(self, datasource) -> AsyncEngine:
        signature = self._signature(datasource)
        async with self._lock:
            cached = self._engines.get(datasource.id)
            if cached is not None and cached[0] == signature:
                return cached[1]
            if cached is not None:
                await cached[1].dispose()
            password = decrypt_secret(datasource.password_cipher, self._master_key)
            tls_mode, tls_ca = validate_tls_settings(
                getattr(datasource, "tls_mode", "disable"), getattr(datasource, "tls_ca", None)
            )
            engine = create_async_engine(
                _connection_url(
                    datasource.host,
                    datasource.port,
                    datasource.username,
                    password,
                    datasource.default_database,
                ),
                pool_size=self._pool_size,
                max_overflow=self._max_overflow,
                pool_pre_ping=True,
                pool_recycle=self._pool_recycle,
                # OceanBase reports autocommit off in the handshake while its session stays on, so
                # aiomysql skips SET AUTOCOMMIT and engine.begin() would not roll back.
                connect_args={
                    "connect_timeout": CONNECT_TIMEOUT_SECONDS,
                    "init_command": "SET autocommit=0",
                    **tls_connect_args(tls_mode, tls_ca),
                },
            )
            attach_checkout_tls_guard(engine, tls_mode)
            self._engines[datasource.id] = (signature, engine)
            return engine

    def snapshot(self) -> list[tuple[int, int, int, int]]:
        """Pool occupancy per cached engine: (datasource_id, checked_out, size, overflow).

        Called from the event loop between awaits; ``get`` only mutates the map around awaits,
        and the copy keeps a scrape working even if a rebuild completes mid-iteration.
        """
        result: list[tuple[int, int, int, int]] = []
        for datasource_id, (_signature, engine) in list(self._engines.items()):
            pool = engine.pool
            result.append(
                (datasource_id, pool.checkedout(), pool.size(), pool.overflow())
            )
        return result

    async def invalidate(self, datasource_id: int) -> None:
        async with self._lock:
            cached = self._engines.pop(datasource_id, None)
            if cached is not None:
                await cached[1].dispose()

    async def close_all(self) -> None:
        async with self._lock:
            engines = list(self._engines.values())
            self._engines.clear()
        for _, engine in engines:
            await engine.dispose()
