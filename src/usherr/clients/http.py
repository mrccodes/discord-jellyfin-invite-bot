"""Shared aiohttp JSON request helper with consistent error handling."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

import aiohttp

DEFAULT_TIMEOUT = aiohttp.ClientTimeout(total=20)


class ApiError(RuntimeError):
    """An external API call failed (HTTP error, timeout, or network error)."""

    def __init__(self, message: str = "", status: int | None = None) -> None:
        self.status = status
        super().__init__(message)


async def http_json(
    session: aiohttp.ClientSession,
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    payload: Any = None,
    timeout: aiohttp.ClientTimeout = DEFAULT_TIMEOUT,
    allow_statuses: Sequence[int] = (),
) -> Any:
    """Perform an HTTP request and return parsed JSON, text, or None for empty bodies.

    Raises :class:`ApiError` for HTTP status >= 400 (unless listed in
    ``allow_statuses``), timeouts, and network errors. Headers and secrets are
    never included in error messages or logs.
    """
    try:
        kwargs: dict[str, Any] = {"headers": headers, "timeout": timeout}
        if payload is not None:
            kwargs["json"] = payload
        async with session.request(method, url, **kwargs) as resp:
            text = await resp.text()
            if resp.status >= 400 and resp.status not in allow_statuses:
                raise ApiError(
                    f"{method} {url} -> HTTP {resp.status}: {text[:300]}",
                    status=resp.status,
                )
            if not text.strip():
                return None
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return text
    except (TimeoutError, aiohttp.ClientError) as exc:
        raise ApiError(f"{method} {url} -> {type(exc).__name__}: {exc}") from exc
