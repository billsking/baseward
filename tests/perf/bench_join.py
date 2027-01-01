"""Join query capacity probe: measure MCP join_query latency and failures (phase 1).

Usage (with the gateway, tokens, and two configured join datasources):

    python tests/perf/bench_join.py --base-url http://127.0.0.1:8080 \
        --token gw_xxx --left orders-ro --right members-ro \
        --database trade --right-database crm --left-table orders \
        --right-table members --left-key user_id --right-key id \
        --columns tier,phone --requests 20 --concurrency 1

A token may run only one join at a time, so cross-token concurrency of N needs N
distinct tokens (repeat --token or pass comma-separated values). By default the
script refuses to reuse a token across concurrent workers; pass
--allow-shared-token to deliberately measure same-token throttling results.

The script only uses public configuration and never prints tokens, connection strings,
returned rows, or dynamic key values. Use it for repeated latency/RSS evidence; see
docs/join-acceptance.zh-CN.md for the acceptance targets and evidence.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from contextlib import asynccontextmanager, nullcontext
from contextvars import ContextVar
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


def _client_factory(trust_env: bool):
    def factory(headers=None, timeout=None, auth=None, **kwargs) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            headers=headers,
            timeout=timeout if timeout is not None else httpx.Timeout(30.0),
            auth=auth,
            trust_env=trust_env,
            **kwargs,
        )

    return factory


@dataclass
class Samples:
    latencies: list[float] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    error_codes: list[str] = field(default_factory=list)


def percentile(values: list[float], ratio: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, int(len(ordered) * ratio + 0.999999) - 1)]


def _tool_error_code(text: str) -> str | None:
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        payload = json.loads(text[start : end + 1])
    except (ValueError, TypeError):
        return None
    error = payload.get("error") if isinstance(payload, dict) else None
    code = error.get("code") if isinstance(error, dict) else None
    return str(code) if code else None


def _resolve_tokens(args) -> list[str]:
    raw = getattr(args, "tokens", None)
    if raw is None:
        raw = getattr(args, "token", None)
    if isinstance(raw, str):
        raw = [raw]
    tokens: list[str] = []
    for value in raw or ():
        for item in str(value).split(","):
            item = item.strip()
            if item:
                tokens.append(item)
    if not tokens:
        raise ValueError("at least one --token is required")
    return tokens


async def _one_call(args, samples: Samples, token: str | None = None) -> None:
    headers = {"Authorization": f"Bearer {token or getattr(args, 'token', '')}"}
    payload = {
        "left": {
            "datasource": args.left,
            "database": args.database,
            "sql": args.left_sql,
        },
        "right": {
            "datasource": args.right,
            "database": args.right_database,
            "table": args.right_table,
            "columns": [item for item in args.columns.split(",") if item],
        },
        "join": {"type": args.join_type, "left_key": args.left_key, "right_key": args.right_key},
    }
    await _measure(args, headers, samples, "join_query", payload, token or getattr(args, "token", None))


_CURRENT_SESSION: ContextVar = ContextVar("bench_join_session", default=None)


@asynccontextmanager
async def _session_scope(args, token):
    headers = {"Authorization": f"Bearer {token}"}
    async with streamablehttp_client(
        f"{args.base_url.rstrip('/')}/mcp/", headers=headers, timeout=30, sse_read_timeout=30,
        httpx_client_factory=_client_factory(bool(getattr(args, "use_system_proxy", False))),
    ) as (read_stream, write_stream, _):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            token_handle = _CURRENT_SESSION.set(session)
            try:
                yield session
            finally:
                _CURRENT_SESSION.reset(token_handle)


async def _measure(args, headers, samples, tool, payload, token=None):
    async def call(session):
        started = time.perf_counter()
        result = await session.call_tool(tool, payload)
        return result, (time.perf_counter() - started) * 1000.0

    try:
        session = _CURRENT_SESSION.get()
        if session is not None:
            result, elapsed = await call(session)
        else:
            async with streamablehttp_client(
                f"{args.base_url.rstrip('/')}/mcp/", headers=headers, timeout=30, sse_read_timeout=30,
                httpx_client_factory=_client_factory(bool(getattr(args, "use_system_proxy", False))),
            ) as (read_stream, write_stream, _):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    result, elapsed = await call(session)
    except Exception as exc:  # noqa: BLE001 - never record transport exception text
        samples.errors.append(type(exc).__name__)
        return
    if result.isError:
        samples.errors.append("tool_error")
        for item in result.content:
            code = _tool_error_code(getattr(item, "text", ""))
            if code:
                samples.error_codes.append(code)
                break
    else:
        samples.latencies.append(elapsed)


async def _run(args) -> dict:
    samples = Samples()
    workers, total = args.concurrency, args.requests
    if workers < 1 or total < 1:
        raise ValueError("requests and concurrency must be positive")
    tokens = list(dict.fromkeys(_resolve_tokens(args)))
    token_mode = "distinct" if workers <= len(tokens) else "shared"
    if token_mode == "shared" and not bool(getattr(args, "allow_shared_token", False)):
        raise ValueError(
            "each token may run only one join at a time: supply a distinct --token per worker "
            "for cross-token concurrency, or pass --allow-shared-token to measure same-token throttling"
        )
    queue: asyncio.Queue[int] = asyncio.Queue()
    for index in range(total):
        queue.put_nowait(index)
    issued = 0

    async def worker(worker_index: int) -> None:
        nonlocal issued
        token = tokens[worker_index % len(tokens)]
        scope = _session_scope(args, token) if getattr(args, "persistent", False) else nullcontext()
        async with scope:
            while True:
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    return
                issued += 1
                await _one_call(args, samples, token)

    probe_token = getattr(args, "probe_token", None)
    if probe_token in tokens:
        raise ValueError("use a separate token for SELECT 1")
    baseline, mixed = Samples(), Samples()
    done = asyncio.Event()

    async def probe(target, count, *, continuous=False):
        for _ in range(count if not continuous else 10**9):
            if done.is_set():
                break
            await _measure(args, {"Authorization": f"Bearer {probe_token}"}, target, "execute_sql",
                           {"datasource": args.left, "database": args.database, "sql": "SELECT 1"},
                           token=probe_token)
            await asyncio.sleep(0)

    process = None
    if getattr(args, "gateway_pid", None):
        import psutil

        process = psutil.Process(args.gateway_pid)
    warmup = getattr(args, "warmup", 0)
    if warmup > 0:
        async def warm_worker(index):
            scope = _session_scope(args, tokens[index]) if getattr(args, "persistent", False) else nullcontext()
            async with scope:
                for _ in range(warmup):
                    await _one_call(args, Samples(), tokens[index])

        await asyncio.gather(*(warm_worker(index) for index in range(min(workers, len(tokens)))))
    if probe_token:
        scope = _session_scope(args, probe_token) if getattr(args, "persistent", False) else nullcontext()
        async with scope:
            await probe(baseline, total)
    rss = [process.memory_info().rss] if process else []

    async def monitor():
        while not done.is_set():
            rss.append(process.memory_info().rss)
            await asyncio.sleep(0.05)

    async with asyncio.TaskGroup() as group:
        if process:
            group.create_task(monitor())
        if probe_token:
            async def mixed_probe():
                scope = _session_scope(args, probe_token) if getattr(args, "persistent", False) else nullcontext()
                async with scope:
                    await probe(mixed, total, continuous=True)

            group.create_task(mixed_probe())
        try:
            async with asyncio.TaskGroup() as jobs:
                for index in range(workers):
                    jobs.create_task(worker(index))
        finally:
            done.set()
    assert issued == total, f"issued {issued} != requests {total}"
    extra = {}
    if process:
        rss.append(process.memory_info().rss)
        extra.update(rss_base_bytes=rss[0], rss_peak_bytes=max(rss), rss_end_bytes=rss[-1],
                     rss_growth_bytes=max(rss) - rss[0])
    if probe_token:
        for name, sample in (("baseline", baseline), ("mixed", mixed)):
            extra[name] = {"success": len(sample.latencies), "errors": len(sample.errors),
                           "p50_ms": percentile(sample.latencies, 0.50),
                           "p95_ms": percentile(sample.latencies, 0.95)}
        if baseline.latencies and mixed.latencies and not (baseline.errors or mixed.errors or samples.errors):
            extra["probe_p95_delta_ms"] = extra["mixed"]["p95_ms"] - extra["baseline"]["p95_ms"]
    return {
        **extra,
        "requests": total,
        "issued": issued,
        "concurrency": workers,
        "token_count": len(tokens),
        "token_mode": token_mode,
        "success": len(samples.latencies),
        "errors": len(samples.errors),
        "error_codes": sorted(set(samples.error_codes)),
        "p50_ms": percentile(samples.latencies, 0.50),
        "p95_ms": percentile(samples.latencies, 0.95),
        "max_ms": max(samples.latencies) if samples.latencies else None,
        "error_types": sorted(set(samples.errors)),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    parser.add_argument(
        "--token",
        dest="tokens",
        action="append",
        required=True,
        help="Bearer token; repeat or comma-separate to supply distinct tokens for concurrency",
    )
    parser.add_argument(
        "--allow-shared-token",
        action="store_true",
        help="allow concurrent workers to reuse one token (measures same-token throttling)",
    )
    parser.add_argument("--left", required=True)
    parser.add_argument("--right", required=True)
    parser.add_argument("--database", required=True)
    parser.add_argument("--right-database", required=True)
    parser.add_argument("--left-table", default="orders")
    parser.add_argument("--right-table", default="members")
    parser.add_argument("--left-key", default="user_id")
    parser.add_argument("--right-key", default="id")
    parser.add_argument("--columns", default="tier,phone")
    parser.add_argument("--join-type", default="left", choices=["left", "inner"])
    parser.add_argument("--left-sql")
    parser.add_argument("--requests", type=int, default=20)
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--probe-token", help="separate token for standalone and mixed SELECT 1")
    parser.add_argument("--gateway-pid", type=int, help="sample local gateway RSS (requires psutil)")
    parser.add_argument("--warmup", type=int, default=0, help="unmeasured rounds per worker")
    parser.add_argument("--persistent", dest="persistent", action="store_true", default=True,
                        help="reuse one MCP session per worker (default)")
    parser.add_argument("--no-persistent", dest="persistent", action="store_false",
                        help="open a new MCP session for each request instead of reusing per worker")
    parser.add_argument("--use-system-proxy", action="store_true",
                        help="honour HTTP_PROXY/registry proxy settings (off by default for local benchmarks)")
    args = parser.parse_args()
    if args.left_sql is None:
        if not args.left_table.isidentifier():
            parser.error("invalid left table name")
        args.left_sql = f"SELECT id FROM `{args.left_table}` WHERE status = 'failed' ORDER BY id"
    summary = asyncio.run(_run(args))
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
