"""Unit tests for the OpenAI-compatible client used by AI reports."""

from __future__ import annotations

import httpx
import pytest

from app.aireport import client as client_module
from app.aireport.client import LLMCredentials, LLMError, complete_chat

CREDENTIALS = LLMCredentials(
    base_url="https://llm.example/v1", model="deepseek-v4.1-flash", api_key="sk-test"
)


class _FakeClient:
    """AsyncClient stand-in that replays queued responses or exceptions."""

    def __init__(self, responses: list[object], calls: list[dict]) -> None:
        self._responses = responses
        self._calls = calls

    async def __aenter__(self) -> "_FakeClient":
        return self

    async def __aexit__(self, *exc: object) -> bool:
        return False

    async def post(self, url: str, json: dict | None = None, headers: dict | None = None):
        self._calls.append(json or {})
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


@pytest.fixture
def fake_http(monkeypatch) -> tuple[list[dict], list[object]]:
    calls: list[dict] = []
    responses: list[object] = []

    def factory(*_args: object, **_kwargs: object) -> _FakeClient:
        return _FakeClient(responses, calls)

    async def no_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr(client_module.httpx, "AsyncClient", factory)
    monkeypatch.setattr(client_module.asyncio, "sleep", no_sleep)
    return calls, responses


def _completion(content: object, finish_reason: str = "stop", **usage: int) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": content}, "finish_reason": finish_reason}],
            "usage": usage,
        },
    )


async def _call() -> object:
    return await complete_chat(
        credentials=CREDENTIALS,
        system_prompt="system",
        user_prompt="user",
        timeout_seconds=5.0,
        max_tokens=8_192,
    )


async def test_completion_sends_configured_token_budget(fake_http) -> None:
    calls, responses = fake_http
    responses.append(_completion("报告", prompt_tokens=12, completion_tokens=34))

    result = await _call()

    assert result.content == "报告"
    assert result.completion_tokens == 34
    assert calls[0]["max_tokens"] == 8_192


async def test_content_parts_are_joined(fake_http) -> None:
    _, responses = fake_http
    responses.append(
        _completion([{"type": "text", "text": "# AI 审计\n"}, {"type": "text", "text": "## 1"}])
    )

    result = await _call()

    assert result.content == "# AI 审计\n## 1"


async def test_truncated_empty_completion_is_not_retried(fake_http) -> None:
    calls, responses = fake_http
    responses.append(
        httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {"content": "", "reasoning_content": "thinking..."},
                        "finish_reason": "length",
                    }
                ]
            },
        )
    )

    with pytest.raises(LLMError) as excinfo:
        await _call()

    assert "finish_reason=length" in str(excinfo.value)
    assert len(calls) == 1


async def test_reasoning_only_completion_fails_with_hint(fake_http) -> None:
    _, responses = fake_http
    responses.append(
        httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {"content": "", "reasoning_content": "thinking..."},
                        "finish_reason": "stop",
                    }
                ]
            },
        )
    )

    with pytest.raises(LLMError) as excinfo:
        await _call()

    assert "推理过程" in str(excinfo.value)


async def test_transient_status_is_retried(fake_http) -> None:
    calls, responses = fake_http
    responses.append(httpx.Response(503, text="busy"))
    responses.append(_completion("报告"))

    result = await _call()

    assert result.content == "报告"
    assert len(calls) == 2


async def test_transient_http_error_is_retried(fake_http) -> None:
    calls, responses = fake_http
    responses.append(httpx.ConnectError("boom"))
    responses.append(_completion("报告"))

    result = await _call()

    assert result.content == "报告"
    assert len(calls) == 2


async def test_empty_completion_retries_then_fails(fake_http) -> None:
    calls, responses = fake_http
    responses.extend([_completion("")] * 3)

    with pytest.raises(LLMError) as excinfo:
        await _call()

    assert "空内容" in str(excinfo.value)
    assert "已重试 3 次" in str(excinfo.value)
    assert len(calls) == 3


async def test_missing_choices_is_retried(fake_http) -> None:
    calls, responses = fake_http
    responses.append(httpx.Response(200, json={"choices": []}))
    responses.append(_completion("报告"))

    result = await _call()

    assert result.content == "报告"
    assert len(calls) == 2


async def test_client_error_is_not_retried(fake_http) -> None:
    calls, responses = fake_http
    responses.append(httpx.Response(400, text="bad request"))

    with pytest.raises(LLMError) as excinfo:
        await _call()

    assert "HTTP 400" in str(excinfo.value)
    assert len(calls) == 1


async def test_error_body_with_200_status_is_reported(fake_http) -> None:
    _, responses = fake_http
    responses.append(httpx.Response(200, json={"error": {"message": "quota exceeded"}}))

    with pytest.raises(LLMError) as excinfo:
        await _call()

    assert "quota exceeded" in str(excinfo.value)
