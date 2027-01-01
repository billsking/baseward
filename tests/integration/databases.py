"""Ownership and cleanup of disposable MySQL-family test databases."""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from contextlib import asynccontextmanager

logger = logging.getLogger(__name__)


class DatabaseCleanupError(RuntimeError):
    """A fixture could not release one or more resources."""


async def create_database(engine, name: str, created: list[str] | None = None) -> None:
    if not re.fullmatch(r"[A-Za-z0-9_]+", name):
        raise ValueError("Invalid temporary database identifier")
    async with engine.begin() as conn:
        await conn.exec_driver_sql(
            f"CREATE DATABASE `{name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
        )
        # MySQL DDL commits implicitly. Record ownership before leaving begin(),
        # but never claim a pre-existing database after a failed CREATE.
        if created is not None:
            created.append(name)


async def drop_databases(engine, names: list[str], *, strict: bool = False) -> None:
    failures = []
    for name in names:
        if not re.fullmatch(r"[A-Za-z0-9_]+", name):
            raise ValueError("Invalid temporary database identifier")
        try:
            async with engine.begin() as conn:
                await conn.exec_driver_sql(f"DROP DATABASE IF EXISTS `{name}`")
        except Exception as exc:
            # Never log the driver message, connection parameters or SQL.
            failures.append(f"{name} ({type(exc).__name__})")
    if failures:
        message = "Temporary database cleanup failed for " + ", ".join(failures)
        if strict:
            raise DatabaseCleanupError(message)
        logger.error(message)


@asynccontextmanager
async def temporary_engine(engine, names: Sequence[str] = (), *, strict: bool = True):
    """Dispose the engine and drop only databases this context created."""
    created: list[str] = []
    primary = None
    try:
        for name in names:
            await create_database(engine, name, created)
        yield engine
    except BaseException as exc:
        primary = exc
        raise
    finally:
        errors = []
        try:
            await drop_databases(engine, created[::-1], strict=strict)
        except DatabaseCleanupError as exc:
            errors.append(str(exc))
        finally:
            try:
                await engine.dispose()
            except Exception as exc:
                errors.append(f"Test engine disposal failed ({type(exc).__name__})")
        if errors:
            message = ". ".join(errors)
            if primary is None:
                raise DatabaseCleanupError(message)
            primary.add_note(message)
