"""Setup wizard state, autosaved draft and finish endpoints."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from ...config import ConfigError
from ...i18n import translate
from ...settings_store import REQUIRED_SETTING_KEYS, SECRET_KEYS, SETTING_KEYS
from ..auth import PERMISSION_SETUP_MANAGE, require_csrf, require_permission
from ..schemas import SetupDraftRequest
from . import (
    bot_error_text,
    config_store_of,
    get_runtime,
    request_locale,
    validation_error_response,
)

log = logging.getLogger("usherr.webui.setup")

DRAFT_KEY = "webui.setup_draft"
SETUP_COMPLETE_KEY = "webui.setup_complete"
MAX_STEP = 8

router = APIRouter(tags=["setup"])

_dep_setup_manage = Depends(require_permission(PERMISSION_SETUP_MANAGE))


def _is_empty(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip() == ""
    if isinstance(value, (list, tuple, set, frozenset)):
        return len(value) == 0
    return False


def _is_secret_key(key: str) -> bool:
    if key in SECRET_KEYS:
        return True
    spec = SETTING_KEYS.get(key)
    return bool(spec and spec[0] == "secret")


def _normalize_draft(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {"step": 1, "completed_steps": [], "values": {}}
    step = raw.get("step")
    if not isinstance(step, int) or isinstance(step, bool) or not 1 <= step <= MAX_STEP:
        step = 1
    completed_raw = raw.get("completed_steps")
    completed: list[int] = []
    if isinstance(completed_raw, list):
        for item in completed_raw:
            if isinstance(item, int) and not isinstance(item, bool) and 1 <= item <= MAX_STEP:
                completed.append(item)
    values = raw.get("values")
    if not isinstance(values, dict):
        values = {}
    # Never return secret draft values over the API.
    safe_values = {k: v for k, v in values.items() if isinstance(k, str) and not _is_secret_key(k)}
    return {
        "step": step,
        "completed_steps": sorted(set(completed)),
        "values": safe_values,
    }


def _draftable_values(values: dict[str, Any]) -> dict[str, Any]:
    return {
        str(key): value
        for key, value in values.items()
        if key in SETTING_KEYS and not _is_secret_key(str(key))
    }


def _saveable_values(values: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in values.items():
        if key not in SETTING_KEYS or key == "security.encryption_key":
            continue
        if _is_secret_key(key) and _is_empty(value):
            # Blank secret drafts keep the previously stored secret.
            continue
        if key in REQUIRED_SETTING_KEYS and _is_empty(value):
            # Partial drafts are allowed; finish validates required settings.
            continue
        out[key] = value
    return out


@router.get("/setup/state")
async def get_setup_state(
    request: Request,
    _session: dict[str, Any] = _dep_setup_manage,
) -> dict[str, Any]:
    runtime = get_runtime(request)
    locale = request_locale(request)
    store = config_store_of(runtime)
    draft = _normalize_draft(await store.get_internal(DRAFT_KEY, {}))
    snapshot = await store.setup_state_snapshot()
    draft_values = dict(snapshot["values"])
    for key, value in draft["values"].items():
        if not _is_secret_key(key):
            draft_values[key] = value
    errors = await store.validate_current(locale=locale)
    encryption = await store.encryption_status_for_api()
    checks = [
        {
            "label": translate(
                "api.setup.checks.configuration.label",
                locale=locale,
                default="Configuration",
            ),
            "name": "configuration",
            "ok": not errors,
            "status": "ok" if not errors else "error",
            "detail": (
                translate(
                    "api.setup.checks.configuration.detail",
                    locale=locale,
                    default="All required settings are present",
                )
                if not errors
                else "; ".join(errors)
            ),
            "errors": errors,
        },
        {
            "label": translate(
                "api.setup.checks.encryption.label",
                locale=locale,
                default="Encryption",
            ),
            "name": "encryption",
            "ok": bool(encryption.get("enabled")),
            "status": "ok" if encryption.get("enabled") else "warning",
            "detail": (
                translate(
                    "api.setup.checks.encryption.detail",
                    locale=locale,
                    default="Secrets are encrypted at rest",
                )
                if encryption.get("enabled")
                else translate(
                    "api.setup.encryptionNotConfigured",
                    locale=locale,
                    default="Encryption key is not configured; secrets are stored in plaintext",
                )
            ),
        },
    ]
    return {
        "step": draft["step"],
        "completed_steps": draft["completed_steps"],
        "draft": draft_values,
        "configured_secrets": snapshot["configured_secrets"],
        "masked_secrets": snapshot["masked_secrets"],
        "sources": snapshot["sources"],
        "seeding_summary": store.seeding_summary(),
        "encryption_status": encryption,
        "checks": checks,
    }


@router.post("/setup/draft")
async def save_setup_draft(
    payload: SetupDraftRequest,
    request: Request,
    _session: dict[str, Any] = _dep_setup_manage,
    _sid: str = Depends(require_csrf),
) -> Any:
    runtime = get_runtime(request)
    locale = request_locale(request)
    store = config_store_of(runtime)
    step = payload.step
    if not isinstance(step, int) or isinstance(step, bool):
        step = 1
    step = min(MAX_STEP, max(1, step))

    incoming_values = payload.values if isinstance(payload.values, dict) else {}
    to_save = _saveable_values(incoming_values)
    if to_save:
        try:
            await store.set_values(to_save, source="ui", locale=locale)
        except ConfigError as exc:
            return validation_error_response(exc.errors, locale)
        except ValueError as exc:
            return validation_error_response([str(exc)], locale)

    existing = _normalize_draft(await store.get_internal(DRAFT_KEY, {}))
    merged_values = {
        **existing["values"],
        **_draftable_values(incoming_values),
    }
    completed = sorted(set(existing["completed_steps"]) | set(range(1, step)))
    draft = {
        "step": step,
        "completed_steps": completed,
        "values": merged_values,
    }
    await store.set_internal(DRAFT_KEY, draft)

    return {
        "ok": True,
        "step": step,
        "completed_steps": completed,
        "saved_keys": sorted(to_save),
    }


@router.post("/setup/finish")
async def finish_setup(
    request: Request,
    _session: dict[str, Any] = _dep_setup_manage,
    _sid: str = Depends(require_csrf),
) -> Any:
    runtime = get_runtime(request)
    locale = request_locale(request)
    store = config_store_of(runtime)
    errors = await store.validate_current(locale=locale)
    if errors:
        return validation_error_response(errors, locale)

    await store.set_internal(SETUP_COMPLETE_KEY, True)
    reload_settings = getattr(runtime, "reload_settings", None)
    if callable(reload_settings):
        await reload_settings()
    wait_for_bot_start = getattr(runtime, "wait_for_bot_start", None)
    if callable(wait_for_bot_start):
        await wait_for_bot_start()
    bot_state = str(getattr(runtime, "bot_state", "stopped"))
    bot_error = bot_error_text(runtime, locale=locale)
    if bot_state in ("error", "needs_intents") or bot_error:
        await store.delete_internal(SETUP_COMPLETE_KEY)
        message = (
            str(bot_error)
            if bot_error
            else translate(
                "api.setup.botStartFailed",
                locale=locale,
                default="Discord bot failed to start (state: {{state}}).",
                state=bot_state,
            )
        )
        log.warning(
            "setup finish failed to start Discord bot: bot_state=%s error=%s",
            bot_state,
            message,
        )
        return JSONResponse(
            status_code=422,
            content={
                "detail": message,
                "errors": [message],
                "bot_state": bot_state,
                "bot_error": bot_error,
            },
        )
    await store.delete_internal(DRAFT_KEY)
    log.info("setup finished via Web UI; bot_state=%s", bot_state)
    return {
        "ok": True,
        "setup_complete": True,
        "bot_state": bot_state,
    }
