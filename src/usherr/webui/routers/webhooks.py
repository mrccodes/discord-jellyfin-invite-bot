"""Webhook CRUD, test delivery and outbox history endpoints."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import sqlite3
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from ...clients.webhooks import (
    EVENT_TYPES,
    _has_malformed_template,
    seal_header_value,
    unseal_header_value,
)
from ...secrets import SecretStore
from ..auth import (
    PERMISSION_WEBHOOKS_READ,
    PERMISSION_WEBHOOKS_WRITE,
    require_csrf,
    require_permission,
)
from ..schemas import WebhookPayload
from . import get_runtime, validation_error_response

log = logging.getLogger("usherr.webui.webhooks")

router = APIRouter(tags=["webhooks"])

_dep_webhooks_read = Depends(require_permission(PERMISSION_WEBHOOKS_READ))
_dep_webhooks_write = Depends(require_permission(PERMISSION_WEBHOOKS_WRITE))

_HOOK_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_ENV_REF_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_ALLOWED_METHODS = frozenset({"GET", "POST", "PUT", "PATCH"})
_ALLOWED_GATE_FAILURES = frozenset({"block", "continue"})
_SENSITIVE_MARKERS = (
    "authorization",
    "cookie",
    "token",
    "secret",
    "api-key",
    "apikey",
    "password",
    "key",
)
_DELIVERIES_LIMIT = 200


def _parse_json(raw: Any, default: Any) -> Any:
    if raw is None or raw == "":
        return default
    if isinstance(raw, (dict, list)):
        return raw
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except (TypeError, ValueError):
            return default
    return default


def _looks_like_ciphertext(value: Any) -> bool:
    if not isinstance(value, str) or not value.startswith("v1:"):
        return False
    parts = value.split(":")
    return len(parts) == 3 and bool(parts[1]) and bool(parts[2])


def _is_sensitive_header(name: str) -> bool:
    lowered = str(name).lower()
    return any(marker in lowered for marker in _SENSITIVE_MARKERS)


def _is_env_ref(value: str) -> bool:
    return bool(_ENV_REF_RE.fullmatch(value.strip()))


def _has_malformed_env_ref(text: str) -> bool:
    pos = 0
    while True:
        start = text.find("${", pos)
        if start == -1:
            return False
        match = _ENV_REF_RE.match(text, start)
        if match is None:
            return True
        pos = match.end()


def _secret_store(secrets: SecretStore | None) -> SecretStore:
    return secrets if secrets is not None else SecretStore()


def _mask_header_value(value: Any, name: str, secrets: SecretStore | None = None) -> str:
    store = _secret_store(secrets)
    if isinstance(value, Mapping) and "__encrypted__" in value:
        try:
            plain = unseal_header_value(value, store)
        except Exception:
            return "••••"
        return store.mask(plain) if plain else ""
    if _looks_like_ciphertext(value):
        try:
            plain = unseal_header_value(value, store)
        except Exception:
            return "••••"
        return store.mask(plain) if plain else ""
    if not isinstance(value, str):
        return ""
    if _is_sensitive_header(name):
        if _is_env_ref(value):
            return value
        return store.mask(value) if value else ""
    return value


def _mask_headers(
    headers: Mapping[str, Any] | Any, secrets: SecretStore | None = None
) -> dict[str, str]:
    if not isinstance(headers, Mapping):
        return {}
    return {
        str(name): _mask_header_value(value, str(name), secrets) for name, value in headers.items()
    }


def _redact_delivery_header_value(value: Any, name: str) -> str:
    if isinstance(value, Mapping) and "__encrypted__" in value:
        return "••••"
    if isinstance(value, str):
        text = value
    elif value is None:
        return ""
    else:
        text = str(value)
    if not text:
        return ""
    if text.startswith("v1:") or "${" in text:
        return "••••"
    if _is_sensitive_header(name):
        return SecretStore().mask(text)
    return text


def _mask_plain_headers(
    headers: Mapping[str, Any] | Any,
) -> dict[str, str]:
    """Redact ciphertext, env templates and sensitive headers on delivery rows."""
    if not isinstance(headers, Mapping):
        return {}
    return {
        str(name): _redact_delivery_header_value(value, str(name))
        for name, value in headers.items()
    }


def normalize_webhook(row: Mapping[str, Any], secrets: SecretStore | None = None) -> dict[str, Any]:
    store = _secret_store(secrets)
    events_raw = _parse_json(row.get("events"), [])
    events = [str(item) for item in events_raw] if isinstance(events_raw, list) else []
    headers_raw = _parse_json(row.get("headers"), {})
    masked_headers = _mask_headers(headers_raw, store)

    secret_raw = row.get("secret")
    secret_configured = bool(secret_raw)
    secret_masked = ""
    if secret_configured:
        try:
            if _looks_like_ciphertext(secret_raw):
                plain_secret = store.unseal(secret_raw if isinstance(secret_raw, str) else None, 1)
            else:
                plain_secret = str(secret_raw)
            secret_masked = store.mask(plain_secret)
        except Exception:
            secret_masked = "••••"

    payload_raw = row.get("payload")
    payload: Any = None
    if isinstance(payload_raw, str):
        if payload_raw.strip():
            payload = _parse_json(payload_raw, payload_raw)
    elif payload_raw is not None:
        payload = payload_raw

    return {
        "id": int(row.get("id") or 0),
        "name": str(row.get("name") or ""),
        "enabled": bool(row.get("enabled")),
        "url": str(row.get("url") or ""),
        "method": str(row.get("method") or "POST").upper(),
        "events": events,
        "headers": masked_headers,
        "secret": secret_masked or None,
        "secret_configured": secret_configured,
        "secret_masked": secret_masked,
        "timeout_seconds": int(row.get("timeout_seconds") or 0),
        "retries": int(row.get("retries") or 0),
        "gate": bool(row.get("gate")),
        "gate_failure": str(row.get("gate_failure") or "block"),
        "payload": payload,
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def _validate_url(url: str) -> str | None:
    if not url:
        return "url is required"
    if _has_malformed_env_ref(url):
        return "url contains malformed ${ENV_VAR} reference"
    if _is_env_ref(url):
        return None
    probe = _ENV_REF_RE.sub("placeholder", url)
    parsed = urlparse(probe)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return "url must be an http(s) URL"
    return None


def _validate_payload(payload: WebhookPayload) -> tuple[list[str], dict[str, Any]]:
    errors: list[str] = []
    name = payload.name.strip()
    if not name:
        errors.append("name is required")
    elif not _HOOK_NAME_RE.match(name):
        errors.append("name may only contain letters, digits, '.', '_' and '-'")

    url = payload.url.strip()
    url_error = _validate_url(url)
    if url_error:
        errors.append(url_error)

    method = payload.method.strip().upper()
    if method not in _ALLOWED_METHODS:
        errors.append("method must be one of GET, POST, PUT, PATCH")

    events: list[str] = []
    if not payload.events:
        errors.append("events must not be empty")
    for raw_event in payload.events:
        event_name = str(raw_event).strip()
        if event_name != "*" and event_name not in EVENT_TYPES:
            errors.append(f"invalid event '{event_name}'")
            continue
        if event_name not in events:
            events.append(event_name)

    headers: dict[str, str] = {}
    for raw_name, raw_value in (payload.headers or {}).items():
        header_name = str(raw_name).strip()
        header_value = str(raw_value)
        if not header_name:
            errors.append("header names must not be empty")
            continue
        if any(ord(ch) < 32 for ch in header_name + header_value):
            errors.append(f"header '{header_name}' contains control characters")
            continue
        if _has_malformed_env_ref(header_value):
            errors.append(f"header '{header_name}' contains a malformed ${{ENV_VAR}} reference")
            continue
        headers[header_name] = header_value

    gate_failure = payload.gate_failure.strip().lower()
    if gate_failure not in _ALLOWED_GATE_FAILURES:
        errors.append("gate_failure must be 'block' or 'continue'")

    if payload.timeout_seconds < 0:
        errors.append("timeout_seconds must be a non-negative integer")
    if payload.retries < 0:
        errors.append("retries must be a non-negative integer")

    normalized_payload: Any = payload.payload
    if isinstance(normalized_payload, str):
        if not normalized_payload.strip():
            normalized_payload = None
        elif _has_malformed_template(normalized_payload):
            errors.append("payload contains malformed template syntax")
    elif _has_malformed_template(normalized_payload):
        errors.append("payload contains malformed template syntax")

    prepared = {
        "name": name,
        "enabled": bool(payload.enabled),
        "url": url,
        "method": method,
        "events": events,
        "headers": headers,
        "gate": bool(payload.gate),
        "gate_failure": gate_failure,
        "timeout_seconds": int(payload.timeout_seconds),
        "retries": int(payload.retries),
        "payload": normalized_payload,
    }
    return errors, prepared


def _stored_headers(
    input_headers: Mapping[str, str],
    existing_row: Mapping[str, Any] | None,
    secrets: SecretStore | None,
) -> dict[str, Any]:
    store = _secret_store(secrets)
    existing_headers: Any = {}
    if existing_row is not None:
        existing_headers = _parse_json(existing_row.get("headers"), {})
    if not isinstance(existing_headers, Mapping):
        existing_headers = {}

    stored: dict[str, Any] = {}
    for raw_name, raw_value in input_headers.items():
        name = str(raw_name).strip()
        value = str(raw_value)
        if value.startswith("••••"):
            if name in existing_headers:
                stored[name] = existing_headers[name]
            continue
        if _is_sensitive_header(name) and value and not _is_env_ref(value):
            stored[name] = seal_header_value(value, store)
        else:
            stored[name] = value
    return stored


def _stored_secret(
    requested_secret: str | None,
    existing_row: Mapping[str, Any] | None,
    secrets: SecretStore | None,
) -> str | None:
    store = _secret_store(secrets)
    if requested_secret is None or requested_secret == "":
        if existing_row is not None:
            existing_secret = existing_row.get("secret")
            return str(existing_secret) if existing_secret not in (None, "") else None
        return None
    sealed, _encrypted = store.seal(requested_secret)
    return sealed


@router.get("/webhooks")
async def list_webhooks(
    request: Request,
    _session: dict[str, Any] = _dep_webhooks_read,
) -> list[dict[str, Any]]:
    runtime = get_runtime(request)
    repo = runtime.repo
    secrets = getattr(runtime, "secrets", None)
    rows = await repo.list_webhooks()
    return [normalize_webhook(row, secrets) for row in rows]


@router.post("/webhooks", status_code=201)
async def create_webhook(
    payload: WebhookPayload,
    request: Request,
    _session: dict[str, Any] = _dep_webhooks_write,
    _sid: str = Depends(require_csrf),
) -> Any:
    runtime = get_runtime(request)
    repo = runtime.repo
    secrets = getattr(runtime, "secrets", None)
    errors, prepared = _validate_payload(payload)
    if not errors:
        existing_name = await repo.get_webhook_by_name(prepared["name"])
        if existing_name is not None:
            errors.append(f"webhook name '{prepared['name']}' already exists")
    if errors:
        return validation_error_response(errors)

    stored_headers = _stored_headers(prepared.pop("headers"), None, secrets)
    stored_secret = _stored_secret(payload.secret, None, secrets)
    try:
        row = await repo.create_webhook(
            **prepared,
            headers=stored_headers,
            secret=stored_secret,
        )
    except sqlite3.IntegrityError:
        return JSONResponse(
            status_code=409,
            content={"detail": f"webhook name '{prepared['name']}' already exists"},
        )
    reload_webhooks = getattr(runtime, "reload_webhooks", None)
    if callable(reload_webhooks):
        await reload_webhooks()
    return normalize_webhook(row, secrets)


@router.put("/webhooks/{webhook_id}")
async def update_webhook(
    webhook_id: int,
    payload: WebhookPayload,
    request: Request,
    _session: dict[str, Any] = _dep_webhooks_write,
    _sid: str = Depends(require_csrf),
) -> Any:
    runtime = get_runtime(request)
    repo = runtime.repo
    secrets = getattr(runtime, "secrets", None)
    existing = await repo.get_webhook(webhook_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="webhook not found")

    errors, prepared = _validate_payload(payload)
    if not errors:
        duplicate = await repo.get_webhook_by_name(prepared["name"])
        if duplicate is not None and int(duplicate["id"]) != webhook_id:
            errors.append(f"webhook name '{prepared['name']}' already exists")
    if errors:
        return validation_error_response(errors)

    stored_headers = _stored_headers(prepared.pop("headers"), existing, secrets)
    stored_secret = _stored_secret(payload.secret, existing, secrets)
    try:
        row = await repo.update_webhook(
            webhook_id,
            **prepared,
            headers=stored_headers,
            secret=stored_secret,
        )
    except sqlite3.IntegrityError:
        return JSONResponse(
            status_code=409,
            content={"detail": f"webhook name '{prepared['name']}' already exists"},
        )
    if row is None:
        raise HTTPException(status_code=404, detail="webhook not found")
    reload_webhooks = getattr(runtime, "reload_webhooks", None)
    if callable(reload_webhooks):
        await reload_webhooks()
    return normalize_webhook(row, secrets)


@router.delete("/webhooks/{webhook_id}")
async def delete_webhook(
    webhook_id: int,
    request: Request,
    _session: dict[str, Any] = _dep_webhooks_write,
    _sid: str = Depends(require_csrf),
) -> dict[str, Any]:
    runtime = get_runtime(request)
    deleted = await runtime.repo.delete_webhook(webhook_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="webhook not found")
    reload_webhooks = getattr(runtime, "reload_webhooks", None)
    if callable(reload_webhooks):
        await reload_webhooks()
    return {"ok": True, "id": webhook_id}


@router.get("/webhooks/deliveries")
async def list_deliveries(
    request: Request,
    _session: dict[str, Any] = _dep_webhooks_read,
) -> list[dict[str, Any]]:
    runtime = get_runtime(request)
    repo = runtime.repo
    deliveries: list[dict[str, Any]] = []
    async with repo.read() as conn:
        cursor = await conn.execute(
            "SELECT o.id, o.event_id, o.hook_name, o.url, o.method, o.headers, o.body, "
            "o.attempts, o.max_attempts, o.next_attempt_at, o.status, o.last_status, "
            "o.last_error, o.created_at, o.delivered_at, e.type AS event_type "
            "FROM webhook_outbox o LEFT JOIN events e ON e.id = o.event_id "
            "ORDER BY o.id DESC LIMIT ?",
            (_DELIVERIES_LIMIT,),
        )
        rows = await cursor.fetchall()
        await cursor.close()
    for raw_row in rows:
        row = dict(raw_row)
        headers_raw = _parse_json(row.get("headers"), {})
        row["headers"] = _mask_plain_headers(headers_raw)
        row["hook_id"] = None
        deliveries.append(row)
    return deliveries


@router.post("/webhooks/deliveries/{delivery_id}/retry")
async def retry_delivery(
    delivery_id: int,
    request: Request,
    _session: dict[str, Any] = _dep_webhooks_write,
    _sid: str = Depends(require_csrf),
) -> dict[str, Any]:
    runtime = get_runtime(request)
    repo = runtime.repo
    now_iso = datetime.now(UTC).isoformat(timespec="seconds")
    async with repo.transaction() as conn:
        cursor = await conn.execute("SELECT id FROM webhook_outbox WHERE id = ?", (delivery_id,))
        existing = await cursor.fetchone()
        await cursor.close()
        if existing is None:
            raise HTTPException(status_code=404, detail="delivery not found")
        await conn.execute(
            "UPDATE webhook_outbox SET status = 'pending', next_attempt_at = ?, "
            "attempts = 0, last_status = NULL, last_error = NULL, delivered_at = NULL "
            "WHERE id = ?",
            (now_iso, delivery_id),
        )
    webhooks = getattr(runtime, "webhooks", None)
    drain = getattr(webhooks, "drain_outbox", None)
    if callable(drain):
        task = asyncio.create_task(drain(), name=f"usherr-retry-delivery-{delivery_id}")
        background_tasks = getattr(runtime, "_background_tasks", None)
        if not isinstance(background_tasks, set):
            background_tasks = set()
            with contextlib.suppress(Exception):
                runtime._background_tasks = background_tasks
        if isinstance(background_tasks, set):
            background_tasks.add(task)

        def _log_drain_failure(done: asyncio.Task[Any]) -> None:
            if isinstance(background_tasks, set):
                background_tasks.discard(done)
            if done.cancelled():
                return
            exc = done.exception()
            if exc is not None:
                log.error(
                    "outbox drain failed after retrying delivery %s: %s",
                    delivery_id,
                    exc,
                )

        task.add_done_callback(_log_drain_failure)
    return {"ok": True, "queued": True}


@router.post("/webhooks/{webhook_id}/test")
async def test_webhook(
    webhook_id: int,
    request: Request,
    _session: dict[str, Any] = _dep_webhooks_write,
    _sid: str = Depends(require_csrf),
) -> dict[str, Any]:
    runtime = get_runtime(request)
    row = await runtime.repo.get_webhook(webhook_id)
    if row is None:
        raise HTTPException(status_code=404, detail="webhook not found")
    job_id = await runtime.jobs.submit("test_webhook", str(row["name"]))
    return {"job_id": job_id, "id": job_id, "webhook_id": webhook_id}
