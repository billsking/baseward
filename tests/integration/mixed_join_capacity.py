"""Opt-in mixed-engine capacity check. Use only isolated, disposable test servers.

CI=1 python -m pytest -qs -o strict_database_cleanup=true tests/integration/mixed_join_capacity.py
"""

from __future__ import annotations

import asyncio
import time
from contextlib import AsyncExitStack

import pytest

from tests.integration.conftest import call_tool
from tests.integration.mixed_join_http import _client, _gateway, _scope
from tests.integration.test_join_query import _join_setup
from tests.perf.bench_join import percentile

pytestmark = pytest.mark.integration


async def _seed(setup):
    async with setup["primary"].begin() as conn:
        await conn.exec_driver_sql("DELETE FROM join_members")
        await conn.exec_driver_sql(
            "INSERT INTO join_members (id, user_id, marker) VALUES (%s, %s, 'left')",
            [(i, i) for i in range(1, 2001)],
        )
    async with setup["right_engine"].begin() as conn:
        await conn.exec_driver_sql("CREATE TABLE numbers (n INT PRIMARY KEY)")
        await conn.exec_driver_sql("INSERT INTO numbers VALUES (%s)", [(i,) for i in range(1000)])
        await conn.exec_driver_sql("DELETE FROM join_members")
        await conn.exec_driver_sql(
            "INSERT INTO join_members (id, tier, phone, marker) "
            "SELECT 1 + a.n * 1000 + b.n, 'gold', '13812341234', 'right' "
            "FROM numbers a CROSS JOIN numbers b"
        )
        assert (await conn.exec_driver_sql("SELECT COUNT(*) FROM join_members")).scalar_one() == 1_000_000


async def _measure_pair(clients, arguments, count):
    checkpoints = asyncio.Queue()

    async def measure(session, tool, payload, samples, repetitions, expected):
        for _ in range(repetitions):
            if samples is mixed:
                await asyncio.wait_for(checkpoints.get(), timeout=40)
                assert len(joins) < 200, "Probe fell behind the join workers"
            start = time.perf_counter()
            failed, result = await call_tool(session, tool, payload)
            samples.append((time.perf_counter() - start) * 1000)
            assert not failed and result["row_count"] == expected
            if samples is joins and len(joins) % 4 == 1:
                checkpoints.put_nowait(len(joins))
            if tool == "join_query":
                assert not result["truncated"] and result["rows"][-1][-1] == "138****1234"

    first, second, probe = clients
    sql = {"datasource": arguments["left"]["datasource"], "sql": "SELECT 1"}
    baseline, mixed, joins = [], [], []
    for client in first, second:
        await measure(client, "join_query", arguments, [], 1, count)
    await measure(probe, "execute_sql", sql, baseline, 50, 1)
    async with asyncio.TaskGroup() as tasks:
        for client in first, second:
            tasks.create_task(measure(client, "join_query", arguments, joins, 100, count))
        # Keep the probe below the unmodified per-token quota, including discovery.
        await measure(probe, "execute_sql", sql, mixed, 50, 1)
    assert (len(baseline), len(mixed), len(joins)) == (50, 50, 200)
    return tuple(percentile(samples, 0.95) for samples in (baseline, mixed, joins))


async def test_mixed_join_capacity(env, test_config, strict_database_cleanup):
    assert strict_database_cleanup and test_config.get("join")
    async with _join_setup(env, test_config["join"]) as setup:
        await _seed(setup)
        left, right = setup["left"], setup["right"]
        route = env.settings.mcp_join_routes[0]
        route["left"].update(host=left.host, port=left.port)
        groups = [("dup100", 100), ("uniq100", 100), ("dup2000", 2000), ("uniq2000", 2000)]
        accounts = {}
        for label, _ in groups:
            accounts[label] = []
            for role in ("first", "second", "probe"):
                scope = _scope(left) if role == "probe" else _scope(left, right)
                plain, token = await env.services.tokens.create(f"{label}-{role}", scope=scope)
                accounts[label].append(plain)
                if role != "probe":
                    route["token_bindings"].append({
                        "token_id": token.id, "route_subject_id": token.route_subject_id,
                    })
        deltas = []
        async with _gateway(
            env, mcp_join_batch_size=200, mcp_join_max_left_rows=2000, mcp_join_timeout_seconds=30,
        ) as (url, services):
            assert services.settings.mcp_join_max_concurrent == 2
            for label, count in groups:
                key = "1 + MOD(id, 10)" if label.startswith("dup") else "id"
                async with setup["primary"].begin() as conn:
                    await conn.exec_driver_sql(f"UPDATE join_members SET user_id = {key}")
                args = {
                    "left": {"datasource": left.name,
                             "sql": f"SELECT id FROM join_members WHERE id <= {count} ORDER BY id"},
                    "right": {"datasource": right.name, "table": "join_members",
                              "columns": ["tier", "phone"]},
                    "join": {"type": "left", "left_key": "user_id", "right_key": "id"},
                }
                async with AsyncExitStack() as stack:
                    clients = [
                        await stack.enter_async_context(_client(url, token, services.settings.mcp_language))
                        for token in accounts[label]
                    ]
                    baseline, mixed, join = await _measure_pair(clients, args, count)
                assert all(checked == 0 for _, checked, _, _ in services.pool.snapshot())
                deltas.append(mixed - baseline)
                print(f"{label} P95 ms baseline={baseline:.2f} mixed={mixed:.2f} "
                      f"delta={deltas[-1]:.2f} join={join:.2f}")
        assert max(deltas) <= 100
