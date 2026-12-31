from __future__ import annotations

import aiohttp
import pytest
from aioresponses import aioresponses

from usherr.clients.http import DEFAULT_TIMEOUT, ApiError, http_json


def test_default_timeout() -> None:
    assert DEFAULT_TIMEOUT.total == 20


async def test_http_json_returns_parsed_json(aiohttp_session) -> None:
    with aioresponses() as mocked:
        mocked.get("http://service.test/items", payload={"items": [1, 2]}, status=200)
        result = await http_json(aiohttp_session, "GET", "http://service.test/items")
    assert result == {"items": [1, 2]}


async def test_http_json_sends_headers_and_payload(aiohttp_session) -> None:
    with aioresponses() as mocked:
        mocked.post("http://service.test/create", payload={"ok": True}, status=200)
        result = await http_json(
            aiohttp_session,
            "POST",
            "http://service.test/create",
            headers={"X-Api-Key": "secret-key"},
            payload={"name": "alice"},
        )
    assert result == {"ok": True}
    requests = list(mocked.requests.values())[0]
    request = requests[0]
    assert request.kwargs["headers"] == {"X-Api-Key": "secret-key"}
    assert request.kwargs["json"] == {"name": "alice"}


async def test_http_json_empty_body_returns_none(aiohttp_session) -> None:
    with aioresponses() as mocked:
        mocked.delete("http://service.test/item/1", status=204)
        result = await http_json(aiohttp_session, "DELETE", "http://service.test/item/1")
    assert result is None


async def test_http_json_non_json_returns_text(aiohttp_session) -> None:
    with aioresponses() as mocked:
        mocked.get("http://service.test/plain", body="hello world", status=200)
        result = await http_json(aiohttp_session, "GET", "http://service.test/plain")
    assert result == "hello world"


async def test_http_json_http_error_raises_api_error_with_status(aiohttp_session) -> None:
    long_text = "x" * 500
    with aioresponses() as mocked:
        mocked.get("http://service.test/fail", body=long_text, status=500)
        with pytest.raises(ApiError) as exc_info:
            await http_json(
                aiohttp_session,
                "GET",
                "http://service.test/fail",
                headers={"Authorization": "Bearer super-secret-token"},
            )
    error = exc_info.value
    assert error.status == 500
    message = str(error)
    assert "GET http://service.test/fail -> HTTP 500" in message
    assert "super-secret-token" not in message
    assert len(message) < 400


async def test_http_json_allow_statuses_returns_body(aiohttp_session) -> None:
    with aioresponses() as mocked:
        mocked.get("http://service.test/missing", payload={"error": "missing"}, status=404)
        result = await http_json(
            aiohttp_session,
            "GET",
            "http://service.test/missing",
            allow_statuses=(404,),
        )
    assert result == {"error": "missing"}


async def test_http_json_timeout_raises_api_error(aiohttp_session) -> None:
    with aioresponses() as mocked:
        mocked.get("http://service.test/slow", exception=TimeoutError())
        with pytest.raises(ApiError) as exc_info:
            await http_json(aiohttp_session, "GET", "http://service.test/slow")
    assert exc_info.value.status is None
    assert "TimeoutError" in str(exc_info.value)


async def test_http_json_client_error_raises_api_error(aiohttp_session) -> None:
    with aioresponses() as mocked:
        mocked.get(
            "http://service.test/broken",
            exception=aiohttp.ClientConnectionError("connection refused"),
        )
        with pytest.raises(ApiError) as exc_info:
            await http_json(
                aiohttp_session,
                "GET",
                "http://service.test/broken",
                headers={"X-Secret": "hidden"},
            )
    assert exc_info.value.status is None
    assert "ClientConnectionError" in str(exc_info.value)
    assert "hidden" not in str(exc_info.value)
