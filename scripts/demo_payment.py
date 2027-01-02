"""Replay a payment alert through the local demo gateway, using two real MCP sessions."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.demo_bootstrap import (  # noqa: E402
    DEMO_DB_NAME,
    DEMO_DS_NAME,
    PAYMENT_ROLES,
    SECRETS_FILE_NAME,
    _read_kv,
)

# The failure window never changes. Only the cutoff for later successes moves.
FAILED = """FROM pay_attempt AS f
WHERE f.status = 'FAILED'
  AND f.attempted_at >= '2026-12-15 10:00:00'
  AND f.attempted_at <  '2026-12-15 10:10:00'"""
COUNTS = f"SELECT COUNT(*) AS failures, COUNT(DISTINCT f.order_no) AS orders {FAILED}"
DETAIL = "SELECT * FROM pay_attempt WHERE order_no = 'P002' ORDER BY attempted_at"
PHONE = "SELECT DISTINCT order_no, phone FROM pay_attempt WHERE order_no = 'P002'"


def pending(cutoff: str) -> str:
    return f"""SELECT DISTINCT f.order_no {FAILED}
  AND NOT EXISTS (
    SELECT 1 FROM pay_attempt AS s
    WHERE s.order_no = f.order_no AND s.status = 'SUCCESS'
      AND s.attempted_at >= '2026-12-15 10:00:00'
      AND s.attempted_at <  '2026-12-15 {cutoff}:00'
  )
ORDER BY f.order_no"""


@asynccontextmanager
async def session_for(token: str):
    # Never send a demo credential to a configurable destination or an HTTP proxy.
    async with httpx.AsyncClient(
        headers={"Authorization": f"Bearer {token}"},
        trust_env=False,
        timeout=20,
    ) as http:
        async with streamable_http_client(
            "http://127.0.0.1:8080/mcp",
            http_client=http,
        ) as (read, write, _):
            async with ClientSession(read, write) as client:
                await client.initialize()
                yield client


async def call(client, *, sql=None, expect_denied=False):
    args = {"datasource": DEMO_DS_NAME, "database": DEMO_DB_NAME}
    if sql is None:
        result = await client.call_tool(
            "describe_datasource", {**args, "pattern": "pay_attempt"}
        )
    else:
        result = await client.call_tool("execute_sql", {**args, "sql": sql})
    if bool(result.isError) != expect_denied:
        raise ValueError("unexpected MCP decision")
    if result.structuredContent is not None:
        return result.structuredContent
    # FastMCP may wrap a JSON error in a human-readable prefix.
    text = next(item.text for item in result.content if item.type == "text")
    return json.loads(text[text.index("{") : text.rindex("}") + 1])


def check(ok: bool) -> None:
    # Never echo raw rows on failure, especially when checking phone masking.
    if not ok:
        raise ValueError("unexpected payment demo result")


async def replay(secrets: dict[str, str], lang: str) -> int:
    def tr(zh: str, en: str) -> str:
        return en if lang == "en" else zh

    print(
        tr(
            "BaseWard  /  支付排障  ·  模拟数据  ·  北京时间",
            "BaseWard  /  Payment triage  ·  Synthetic data  ·  UTC+8",
        )
    )
    step = tr("连接值班身份", "connect as pay-oncall")
    try:
        oncall_key, fields = PAYMENT_ROLES["pay-oncall"]
        async with session_for(secrets[oncall_key]) as client:
            step = "pay-oncall / describe_datasource"
            schema = await call(client)
            table = next(t for t in schema["tables"] if t["table"] == "pay_attempt")
            check({c["name"] for c in table["columns"]} == set(fields))
            print(tr("\n哪些订单需要核对？", "\nWhich orders need follow-up?"))
            step = "pay-oncall / COUNT"
            counts = await call(client, sql=COUNTS)
            check(counts["rows"] == [[6, 4]])
            failures, orders = counts["rows"][0]
            print(
                tr(
                    f"  10:00–10:10   {failures} 次失败，涉及 {orders} 笔订单",
                    f"  10:00–10:10   {failures} failed attempts across {orders} orders",
                )
            )
            for cutoff, expected in (
                ("10:15", [["P002"], ["P004"]]),
                ("10:16", [["P004"]]),
            ):
                step = f"pay-oncall / {cutoff}"
                result = await call(client, sql=pending(cutoff))
                check(result["rows"] == expected)
                ids = ", ".join(row[0] for row in result["rows"])
                print(
                    tr(
                        f"  {cutoff} 前      待核对  {ids}",
                        f"  Before {cutoff}  Pending  {ids}",
                    )
                )
            step = "pay-oncall / SELECT *"
            detail = await call(client, sql=DETAIL)
            check(
                sorted(detail["columns"]) == sorted(fields) and len(detail["rows"]) == 2
            )
            last = dict(zip(detail["columns"], detail["rows"][-1], strict=True))
            check(
                last["status"] == "SUCCESS"
                and last["attempted_at"].endswith("10:15:00")
            )
            print(
                tr(
                    "  P002 恰好在 10:15:00 成功。查询区间不含截止时刻。",
                    "  P002 succeeded at 10:15:00, exactly at the excluded cutoff.",
                )
            )
            print(tr("\n同一条 SQL，两个身份", "\nSame SQL, two roles"))
            print(
                tr(
                    "  值班身份的 SELECT * 只返回 4 列，不含手机号和原始回调。",
                    "  On-call SELECT * returns 4 columns, omitting phone and callback.",
                )
            )
            print(f"  {PHONE}")
            step = "pay-oncall / phone"
            denied = (await call(client, sql=PHONE, expect_denied=True))["error"]
            check(denied["code"] == "FIELD_DENIED")
            request_id = UUID(denied["request_id"])
            print(f"  pay-oncall    {denied['code']}")

        step = "pay-support / phone"
        support_key, _ = PAYMENT_ROLES["pay-support"]
        async with session_for(secrets[support_key]) as client:
            masked = await call(client, sql=PHONE)
            check(
                masked["rows"] == [["P002", "138****1002"]]
                and masked["masked_columns"] == ["phone"]
            )
            print(f"  pay-support   {masked['rows'][0][1]}")
            print(
                tr(
                    "\n以管理员身份登录后，打开拒绝记录",
                    "\nSign in as admin, then open the denied request",
                )
            )
            port = int(os.getenv("DEMO_HTTP_PORT", "8080"))
            print(f"  http://127.0.0.1:{port}/admin/audit/{request_id}")
    except Exception:
        print(
            tr(
                f"核对未通过  {step}。请检查演示容器、样本和角色权限。",
                f"Check failed at {step}. Check the demo containers, sample data and role grants.",
            ),
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--lang", choices=("zh", "en"), default=os.getenv("GATEWAY_MCP_LANGUAGE", "zh")
    )
    args = parser.parse_args()
    path = Path(os.getenv("GATEWAY_DATA_DIR", "/data")) / SECRETS_FILE_NAME
    sys.exit(asyncio.run(replay(_read_kv(path), args.lang)))
