"""OpenAI-compatible chat completion client for AI reports."""

from __future__ import annotations

from dataclasses import dataclass

import httpx

CONNECT_TIMEOUT_SECONDS = 10.0
MAX_RESPONSE_CHARS = 200_000


class LLMError(Exception):
    """LLM call failed; the message is safe to persist and display."""


@dataclass(frozen=True)
class LLMCredentials:
    base_url: str
    model: str
    api_key: str


@dataclass(frozen=True)
class LLMResult:
    content: str
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


def chat_completions_url(base_url: str) -> str:
    base = base_url.rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    return f"{base}/chat/completions"


async def complete_chat(
    *,
    credentials: LLMCredentials,
    system_prompt: str,
    user_prompt: str,
    timeout_seconds: float,
    max_tokens: int,
) -> LLMResult:
    """POST one chat completion; raise LLMError with a bounded, key-free message on failure."""
    payload = {
        "model": credentials.model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.2,
        "max_tokens": max_tokens,
    }
    headers = {"Authorization": f"Bearer {credentials.api_key}"}
    timeout = httpx.Timeout(timeout_seconds, connect=CONNECT_TIMEOUT_SECONDS)
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(
                chat_completions_url(credentials.base_url), json=payload, headers=headers
            )
    except httpx.HTTPError as exc:
        raise LLMError(f"无法连接大模型接口：{exc.__class__.__name__}") from exc
    if response.status_code < 200 or response.status_code >= 300:
        detail = response.text[:300].replace("\n", " ")
        raise LLMError(f"大模型接口返回 HTTP {response.status_code}：{detail}")
    try:
        data = response.json()
    except ValueError as exc:
        raise LLMError("大模型接口响应不是合法 JSON") from exc
    choices = data.get("choices") if isinstance(data, dict) else None
    if not choices:
        raise LLMError("大模型接口响应缺少 choices")
    message = choices[0].get("message") if isinstance(choices[0], dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str) or not content.strip():
        raise LLMError("大模型返回了空内容")
    usage = data.get("usage") or {}
    return LLMResult(
        content=content.strip()[:MAX_RESPONSE_CHARS],
        prompt_tokens=_int_or_none(usage.get("prompt_tokens")),
        completion_tokens=_int_or_none(usage.get("completion_tokens")),
    )


def _int_or_none(value: object) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None