"""FastAPI routers for the usherr Web UI API."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse

from ...i18n import resolve_locale_tag, translate


def get_runtime(request: Request) -> Any:
    return request.app.state.runtime


def request_locale(request: Request) -> str:
    """Resolve the Web UI API locale for a request.

    Order: ``X-Usherr-Locale`` header -> runtime ``settings.default_locale``
    (``webui.default_locale``) -> ``en``. Never consults ``discord.locale`` and
    never raises.
    """
    requested: str | None = None
    default: str | None = None
    try:
        header_value = request.headers.get("X-Usherr-Locale")
        if isinstance(header_value, str):
            requested = header_value
    except Exception:
        requested = None
    try:
        runtime = get_runtime(request)
        settings = getattr(runtime, "settings", None)
        default_value = getattr(settings, "default_locale", None)
        if isinstance(default_value, str):
            default = default_value
    except Exception:
        default = None
    return resolve_locale_tag(requested, default=default)


def bot_error_text(runtime: Any, locale: str = "en") -> str | None:
    """Localize a runtime bot startup error for an API response.

    The runtime stores both the English diagnostic and an optional catalog key;
    requests get ``request locale`` -> runtime ``settings.default_locale`` -> the
    stored English diagnostic (never ``discord.locale``).
    """
    raw = getattr(runtime, "bot_error", None)
    if not isinstance(raw, str) or not raw:
        return raw if isinstance(raw, str) else None
    key = getattr(runtime, "bot_error_key", None)
    if not isinstance(key, str) or not key:
        return raw
    settings = getattr(runtime, "settings", None)
    fallback = getattr(settings, "default_locale", None)
    return translate(
        key,
        locale=locale or "en",
        fallback_locale=fallback if isinstance(fallback, str) and fallback else "en",
        default=raw,
    )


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


def validation_error_response(errors: Sequence[str], locale: str = "en") -> JSONResponse:
    error_list = list(errors)
    if error_list:
        detail = "; ".join(error_list)
    else:
        detail = translate(
            "api.validation.failed",
            locale=locale or "en",
            default="Validation failed",
        )
    return JSONResponse(
        status_code=422,
        content={"detail": detail, "errors": error_list},
    )


__all__ = [
    "bot_error_text",
    "config_store_of",
    "get_runtime",
    "request_locale",
    "runtime_setup_complete",
    "validation_error_response",
]
