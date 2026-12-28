"""OpenAI-compatible chat completion client for AI reports."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

import httpx
from app.i18n import t

logger = logging.getLogger(__name__)

CONNECT_TIMEOUT_SECONDS = 10.0
MAX_RESPONSE_CHARS = 200_000
# A cron slot is single-shot, so one provider hiccup would lose the whole report; retry
# transport errors, overload/rate-limit statuses and empty bodies before giving up.
MAX_ATTEMPTS = 3
RETRY_BACKOFF_SECONDS = 2.0
MAX_RETRY_DELAY_SECONDS = 30.0
RETRYABLE_STATUS = frozenset({408, 409, 425, 429, 500, 502, 503, 504})


class LLMError(Exception):
    """LLM call failed; the message is safe to persist and display."""


class _TransientLLMError(LLMError):
    """Failure worth another attempt: network blip, provider overload, or an empty body."""

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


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
    """POST one chat completion, retrying transient failures.

    Raises LLMError with a bounded, key-free message once every attempt failed.
    """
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
    url = chat_completions_url(credentials.base_url)
    timeout = httpx.Timeout(timeout_seconds, connect=CONNECT_TIMEOUT_SECONDS)

    failure: _TransientLLMError | None = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.post(url, json=payload, headers=headers)
            return _parse_completion(response)
        except httpx.TimeoutException:
            failure = _TransientLLMError(t("error.llm.timeout"))
        except httpx.HTTPError as exc:
            failure = _TransientLLMError(t("error.llm.connect_failed", error_type=exc.__class__.__name__))
        except _TransientLLMError as exc:
            failure = exc
        if attempt >= MAX_ATTEMPTS:
            break
        delay = (
            failure.retry_after
            if failure.retry_after is not None
            else RETRY_BACKOFF_SECONDS * attempt
        )
        logger.warning(
            "AI 报告调用大模型接口失败（第 %s/%s 次），%.1f 秒后重试：%s",
            attempt,
            MAX_ATTEMPTS,
            delay,
            failure,
        )
        await asyncio.sleep(delay)
    raise LLMError(t("error.llm.retry_exhausted", failure=str(failure), count=MAX_ATTEMPTS))


def _parse_completion(response: httpx.Response) -> LLMResult:
    detail = response.text[:300].replace("\n", " ")
    if response.status_code in RETRYABLE_STATUS:
        raise _TransientLLMError(
            t("error.llm.http_status", status=response.status_code, detail=detail),
            retry_after=_retry_after_seconds(response),
        )
    if not 200 <= response.status_code < 300:
        raise LLMError(t("error.llm.http_status", status=response.status_code, detail=detail))
    try:
        data = response.json()
    except ValueError as exc:
        raise LLMError(t("error.llm.invalid_json")) from exc
    if not isinstance(data, dict):
        raise LLMError(t("error.llm.invalid_shape"))
    error = data.get("error")
    if error:
        raise LLMError(t("error.llm.api_error", detail=_error_text(error)))
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise _TransientLLMError(t("error.llm.missing_choices"))
    choice = choices[0]
    message = choice.get("message")
    message = message if isinstance(message, dict) else {}
    content = _message_text(message.get("content"))
    if not content:
        # Reasoning tokens share max_tokens on thinking models: a small budget is spent
        # before the body starts, so the run must fail with a hint instead of "empty".
        if choice.get("finish_reason") == "length":
            raise LLMError(t("error.llm.budget_exhausted"))
        if _message_text(message.get("reasoning_content")):
            raise LLMError(t("error.llm.only_reasoning"))
        raise _TransientLLMError(t("error.llm.empty_content"))
    usage = data.get("usage") or {}
    return LLMResult(
        content=content[:MAX_RESPONSE_CHARS],
        prompt_tokens=_int_or_none(usage.get("prompt_tokens")),
        completion_tokens=_int_or_none(usage.get("completion_tokens")),
    )


def _message_text(value: object) -> str:
    """Accept a plain string or the content-parts list some gateways return."""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        parts = [
            part.get("text")
            for part in value
            if isinstance(part, dict) and isinstance(part.get("text"), str)
        ]
        return "".join(parts).strip()
    return ""


def _error_text(error: object) -> str:
    if isinstance(error, dict):
        error = error.get("message") or error.get("type") or error
    return str(error)[:300].replace("\n", " ")


def _retry_after_seconds(response: httpx.Response) -> float | None:
    raw = response.headers.get("retry-after")
    if not raw:
        return None
    try:
        seconds = float(raw)
    except ValueError:
        return None
    return min(max(seconds, 0.0), MAX_RETRY_DELAY_SECONDS)


def _int_or_none(value: object) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None
