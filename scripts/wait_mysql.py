#!/usr/bin/env python
"""Wait for a MySQL-protocol endpoint to accept authenticated queries, then run setup SQL.

Used by CI compatibility jobs (and local engine checks) where container healthchecks differ
across MySQL, MariaDB, TiDB and OceanBase. Uses pymysql from requirements-dev.txt.

Examples:
    python scripts/wait_mysql.py --port 3306 --user root --password root
    python scripts/wait_mysql.py --user root@test --password '' \
        --exec-sql "ALTER USER root IDENTIFIED BY 'root'" \
        --exec-sql "SET GLOBAL ob_query_timeout = 600000000"
"""

from __future__ import annotations

import argparse
import os
import time
from typing import Callable, Sequence


def wait_until_ready(
    *,
    host: str,
    port: int,
    user: str,
    password: str,
    exec_sql: Sequence[str] = (),
    timeout_seconds: float = 120.0,
    interval_seconds: float = 2.0,
    connect: Callable | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Connect, run SELECT 1 and exec_sql; raise TimeoutError when deadline passes."""
    if connect is None:
        import pymysql

        def connect(**kwargs):
            return pymysql.connect(**kwargs)

    deadline = time.monotonic() + timeout_seconds
    attempt = 0
    last_error: Exception | None = None
    while True:
        attempt += 1
        conn = None
        try:
            conn = connect(
                host=host,
                port=int(port),
                user=user,
                password=password,
                connect_timeout=5,
                autocommit=True,
            )
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
                cur.fetchone()
                for statement in exec_sql:
                    cur.execute(statement)
            conn.close()
            print(f"MySQL endpoint {host}:{port} ready after {attempt} attempt(s).", flush=True)
            return
        except Exception as exc:  # noqa: BLE001 - retry any driver/transient init error
            last_error = exc
            if conn is not None:
                try:
                    conn.close()
                except Exception:  # noqa: BLE001
                    pass
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"MySQL endpoint {host}:{port} not ready within {timeout_seconds:.0f}s: {last_error}"
                ) from last_error
            print(
                f"Waiting for {host}:{port} (attempt {attempt}): {type(exc).__name__}: {exc}",
                flush=True,
            )
            sleep(interval_seconds)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default=os.environ.get("TEST_DB_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("TEST_DB_PORT", "3306")))
    parser.add_argument("--user", default=os.environ.get("WAIT_MYSQL_USER", "root"))
    parser.add_argument("--password", default=os.environ.get("WAIT_MYSQL_PASSWORD", ""))
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument("--interval", type=float, default=3.0)
    parser.add_argument("--exec-sql", action="append", default=[])
    args = parser.parse_args(argv)

    try:
        wait_until_ready(
            host=args.host,
            port=args.port,
            user=args.user,
            password=args.password,
            exec_sql=args.exec_sql,
            timeout_seconds=args.timeout,
            interval_seconds=args.interval,
        )
    except TimeoutError as exc:
        print(str(exc), file=os.sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
