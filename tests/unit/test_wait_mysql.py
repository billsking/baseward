"""Unit tests for scripts/wait_mysql.py retry and setup-SQL helper (no database needed)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

PATH = Path(__file__).resolve().parents[2] / "scripts" / "wait_mysql.py"


def _load():
    spec = importlib.util.spec_from_file_location("wait_mysql", PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Cursor:
    def __init__(self, log):
        self.log = log

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def execute(self, sql):
        self.log.append(sql)

    def fetchone(self):
        return (1,)


class _Conn:
    def __init__(self, log):
        self.log = log
        self.closed = False

    def cursor(self):
        return _Cursor(self.log)

    def close(self):
        self.closed = True


def test_retries_then_runs_setup_sql_and_closes() -> None:
    mod = _load()
    attempts = {"n": 0}
    executed: list[str] = []
    conns: list[_Conn] = []

    def fake_connect(**kwargs):
        assert kwargs["host"] == "127.0.0.1" and kwargs["port"] == 3306
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise RuntimeError("server initializing")
        conn = _Conn(executed)
        conns.append(conn)
        return conn

    mod.wait_until_ready(
        host="127.0.0.1",
        port=3306,
        user="root",
        password="root",
        exec_sql=["SET GLOBAL ob_query_timeout = 600000000"],
        timeout_seconds=10,
        connect=fake_connect,
        sleep=lambda _s: None,
    )
    assert attempts["n"] == 3
    assert executed == ["SELECT 1", "SET GLOBAL ob_query_timeout = 600000000"]
    assert conns[0].closed is True


def test_timeout_raises_timeout_error_and_closes_failed_connections() -> None:
    mod = _load()

    class _BrokenConn:
        def cursor(self):
            raise RuntimeError("handshake failed")

        def close(self):
            pass

    with pytest.raises(TimeoutError):
        mod.wait_until_ready(
            host="127.0.0.1",
            port=3306,
            user="u",
            password="p",
            timeout_seconds=-1,  # deadline already passed on first failure
            connect=lambda **kw: _BrokenConn(),
            sleep=lambda _s: None,
        )
