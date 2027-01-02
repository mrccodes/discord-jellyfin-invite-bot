"""Grouped settings, secret reveal, encryption and export endpoints."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from ... import __version__
from ...config import ConfigError
from ...i18n import translate
from ...settings_store import SECRET_KEYS, SETTING_KEYS
from ..auth import (
    PERMISSION_SECURITY_MANAGE,
    PERMISSION_SECURITY_REVEAL,
    PERMISSION_SETTINGS_READ,
    PERMISSION_SETTINGS_WRITE,
    has_permission,
    require_csrf,
    require_permission,
)
from ..schemas import BulkSettingsRequest, SettingUpdateRequest
from . import (
    config_store_of,
    get_runtime,
    request_locale,
    validation_error_response,
)

log = logging.getLogger("usherr.webui.settings")

router = APIRouter(tags=["settings"])

_dep_settings_read = Depends(require_permission(PERMISSION_SETTINGS_READ))
_dep_settings_write = Depends(require_permission(PERMISSION_SETTINGS_WRITE))
_dep_security_reveal = Depends(require_permission(PERMISSION_SECURITY_REVEAL))
_dep_security_manage = Depends(require_permission(PERMISSION_SECURITY_MANAGE))

_BOOTSTRAP_ONLY = frozenset({"security.encryption_key"})


def _enrich_groups(groups: dict[str, list[dict[str, Any]]]) -> dict[str, list[dict[str, Any]]]:
    enriched: dict[str, list[dict[str, Any]]] = {}
    for group, entries in groups.items():
        out: list[dict[str, Any]] = []
        for entry in entries:
            key = str(entry.get("key", ""))
            kind = SETTING_KEYS.get(key, ("str", None, group))[0]
            item = dict(entry)
            item["type"] = kind
            is_secret = kind == "secret" or key in SECRET_KEYS
            item["masked"] = entry.get("value") if is_secret else ""
            if "configured" not in item:
                value = entry.get("value")
                item["configured"] = value not in (None, "", [], ())
            out.append(item)
        enriched[group] = out
    return enriched


@router.get("/settings")
async def get_settings(
    request: Request,
    _session: dict[str, Any] = _dep_settings_read,
) -> dict[str, Any]:
    runtime = get_runtime(request)
    locale = request_locale(request)
    store = config_store_of(runtime)
    groups = await store.grouped_view(locale=locale)
    return {
        "groups": _enrich_groups(groups),
        "encryption_status": await store.encryption_status_for_api(),
        "seeding_summary": store.seeding_summary(),
    }


@router.put("/settings/{key}")
async def update_setting(
    key: str,
    payload: SettingUpdateRequest,
    request: Request,
    _session: dict[str, Any] = _dep_settings_write,
    _sid: str = Depends(require_csrf),
) -> Any:
    runtime = get_runtime(request)
    locale = request_locale(request)
    store = config_store_of(runtime)
    if key not in SETTING_KEYS:
        raise HTTPException(
            status_code=404,
            detail=translate(
                "api.http.unknownSettingKey",
                locale=locale,
                default="unknown setting key: {{setting}}",
                setting=key,
            ),
        )
    if key in _BOOTSTRAP_ONLY:
        raise HTTPException(
            status_code=404,
            detail=translate(
                "api.http.bootstrapOnlySetting",
                locale=locale,
                default="setting '{{setting}}' is bootstrap-only and cannot be stored",
                setting=key,
            ),
        )
    try:
        await store.set_value(key, payload.value, source="ui", locale=locale)
    except ConfigError as exc:
        return validation_error_response(exc.errors, locale)
    except ValueError as exc:
        return validation_error_response(
            [
                translate(
                    "api.validation.setting",
                    locale=locale,
                    default="setting '{{setting}}': {{message}}",
                    setting=key,
                    message=str(exc),
                )
            ],
            locale,
        )
    reload_settings = getattr(runtime, "reload_settings", None)
    if callable(reload_settings):
        await reload_settings()
    return {"ok": True, "key": key}


@router.post("/settings/bulk")
async def bulk_update_settings(
    payload: BulkSettingsRequest,
    request: Request,
    _session: dict[str, Any] = _dep_settings_write,
    _sid: str = Depends(require_csrf),
) -> Any:
    runtime = get_runtime(request)
    locale = request_locale(request)
    store = config_store_of(runtime)
    try:
        await store.set_values(payload.values, source="ui", locale=locale)
    except ConfigError as exc:
        return validation_error_response(exc.errors, locale)
    except ValueError as exc:
        return validation_error_response([str(exc)], locale)
    reload_settings = getattr(runtime, "reload_settings", None)
    if callable(reload_settings):
        await reload_settings()
    return {"ok": True, "keys": sorted(payload.values)}


@router.post("/settings/encryption/apply")
async def apply_encryption(
    request: Request,
    _session: dict[str, Any] = _dep_security_manage,
    _sid: str = Depends(require_csrf),
) -> dict[str, Any]:
    runtime = get_runtime(request)
    locale = request_locale(request)
    jobs = runtime.jobs
    job_id = await jobs.submit("apply_encryption", locale=locale)
    return {"job_id": job_id}


@router.get("/settings/{key}/reveal")
async def reveal_setting(
    key: str,
    request: Request,
    _session: dict[str, Any] = _dep_security_reveal,
) -> dict[str, Any]:
    locale = request_locale(request)
    if key not in SECRET_KEYS:
        raise HTTPException(
            status_code=404,
            detail=translate(
                "api.http.notASecretSetting",
                locale=locale,
                default="not a secret setting",
            ),
        )
    runtime = get_runtime(request)
    store = config_store_of(runtime)
    value = await store.reveal_secret(key)
    log.info("audit: revealed secret setting '%s'", key)
    return {"key": key, "value": value or ""}


@router.get("/settings/export")
async def export_settings(
    request: Request,
    include_secrets: bool = Query(default=False),
    session: dict[str, Any] = _dep_settings_read,
) -> dict[str, Any]:
    locale = request_locale(request)
    if include_secrets and not has_permission(session["user"], PERMISSION_SECURITY_REVEAL):
        raise HTTPException(
            status_code=403,
            detail=translate(
                "api.auth.insufficientPermissions",
                locale=locale,
                default="Insufficient permissions",
            ),
        )
    runtime = get_runtime(request)
    store = config_store_of(runtime)
    groups = await store.grouped_view(locale=locale)
    entries: dict[str, dict[str, Any]] = {}
    for group_entries in groups.values():
        for entry in group_entries:
            entries[str(entry["key"])] = entry

    exported: dict[str, Any] = {}
    for key in SETTING_KEYS:
        entry = entries.get(key)
        if entry is None:
            continue
        kind = SETTING_KEYS[key][0]
        value = entry.get("value")
        if key in SECRET_KEYS:
            if include_secrets:
                revealed = await store.reveal_secret(key)
                exported[key] = revealed or ""
            else:
                exported[key] = value if isinstance(value, str) else ""
        elif key in _BOOTSTRAP_ONLY or kind == "secret":
            if include_secrets:
                bootstrap = getattr(runtime, "bootstrap", None)
                exported[key] = getattr(bootstrap, "encryption_key", None) or ""
            else:
                exported[key] = value if isinstance(value, str) else ""
        else:
            exported[key] = value

    webhooks: list[dict[str, Any]] = []
    repo = getattr(runtime, "repo", None)
    if repo is not None:
        try:
            rows = await repo.list_webhooks()
            from .webhooks import normalize_webhook

            secrets_store = getattr(runtime, "secrets", None)
            webhooks = [normalize_webhook(row, secrets_store) for row in rows]
        except Exception:
            log.exception("could not include webhooks in export")
            webhooks = []

    if include_secrets:
        log.info(
            "audit: exported configuration including secrets (%d secret values)",
            len(SECRET_KEYS),
        )

    return {
        "format": "usherr-config",
        "version": __version__,
        "include_secrets": include_secrets,
        "settings": exported,
        "webhooks": webhooks,
    }
