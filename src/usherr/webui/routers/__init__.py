"""FastAPI routers for the usherr Web UI API."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse


def get_runtime(request: Request) -> Any:
    return request.app.state.runtime


def config_store_of(runtime: Any) -> Any:
    store = getattr(runtime, "config_store", None)
    if store is None:
        raise RuntimeError("configuration store is not available")
    return store


async def runtime_setup_complete(runtime: Any) -> bool:
    checker = getattr(runtime, "is_setup_complete", None)
    if callable(checker):
        return bool(await checker())
    store = getattr(runtime, "config_store", None)
    if store is not None:
        try:
            return bool(await store.get_internal("webui.setup_complete", False))
        except Exception:
            return False
    return False


def validation_error_response(errors: Sequence[str]) -> JSONResponse:
    error_list = list(errors)
    detail = "; ".join(error_list) if error_list else "Validation failed"
    return JSONResponse(
        status_code=422,
        content={"detail": detail, "errors": error_list},
    )


__all__ = [
    "config_store_of",
    "get_runtime",
    "runtime_setup_complete",
    "validation_error_response",
]
