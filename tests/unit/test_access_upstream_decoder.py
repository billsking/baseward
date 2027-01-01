"""The isolated upstream harness must recognize actual FastMCP errors, not false passes."""

import json

import httpx
import pytest

from tests.management.access_upstream import decode_mcp


def response(result, *, sse=False):
    payload = {"jsonrpc": "2.0", "id": 1, "result": result}
    if sse:
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            text="event: message\ndata: " + json.dumps(payload) + "\n\n",
        )
    return httpx.Response(200, json=payload)


def test_decode_mcp_success_and_wrapped_error():
    data = {"rows": [[1, 42]]}
    assert decode_mcp(response({"structuredContent": data, "isError": False})) == (
        False,
        data,
    )
    error = {"error": {"code": "FIELD_DENIED", "message": "Denied"}}
    body = "Error executing tool execute_sql: " + json.dumps(error)
    assert decode_mcp(
        response(
            {"content": [{"type": "text", "text": body}], "isError": True}, sse=True
        )
    ) == (True, error)
    for invalid in (
        "junk " + json.dumps(error),
        body + " garbage",
        "Error executing tool execute_sql: {bad}",
    ):
        with pytest.raises((ValueError, AssertionError)):
            decode_mcp(
                response(
                    {"content": [{"type": "text", "text": invalid}], "isError": True}
                )
            )
    with pytest.raises(ValueError):
        decode_mcp(
            response({"content": [{"type": "text", "text": body}], "isError": False})
        )
