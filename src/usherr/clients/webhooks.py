"""Webhook configuration loading, templating, signing, delivery and relay parsing."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import logging
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import aiohttp
import yaml

from ..config import ConfigError
from ..models import RelayContent, RelayFile

log = logging.getLogger("usherr.clients.webhooks")

EVENT_TYPES: frozenset[str] = frozenset(
    {
        "onboarding.requested",
        "invite.created",
        "invite.redeemed",
        "user.mapped",
        "user.suspended",
        "user.unsuspended",
        "user.kicked",
        "user.guestpass.granted",
        "user.guestpass.expired",
        "user.blocklisted",
        "user.unblocked",
        "member.joined",
        "member.left",
        "member.role_lost",
    }
)

_ALLOWED_METHODS = frozenset({"GET", "POST", "PUT", "PATCH"})
_ALLOWED_GATE_FAILURES = frozenset({"block", "continue"})
_HOOK_KEYS = frozenset(
    {
        "name",
        "url",
        "events",
        "method",
        "headers",
        "secret",
        "timeout_seconds",
        "retries",
        "gate",
        "gate_failure",
        "payload",
    }
)
_HOOK_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_ENV_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_PLACEHOLDER_RE = re.compile(r"\$\{([^{}]*)\}")
_FULL_PLACEHOLDER_RE = re.compile(r"^\$\{([^{}]*)\}$")
_TEMPLATE_PATH_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z0-9_-]+)*$")

# Large enough to carry a 7 MiB decoded relay file (~9.3 MiB base64) plus JSON overhead.
MAX_RESPONSE_TEXT = 12 * 1024 * 1024
_MAX_ERROR_LENGTH = 200


class WebhookConfigError(ConfigError):
    """Invalid webhook configuration (subclass of ConfigError for CLI reporting)."""


@dataclass(frozen=True)
class HookSpec:
    name: str
    url: str
    events: frozenset[str]
    method: str = "POST"
    headers: dict[str, str] = field(default_factory=dict)
    secret: str | None = None
    timeout_seconds: int = 20
    retries: int = 5
    gate: bool = False
    gate_failure: str = "block"
    payload: Any = None


@dataclass(frozen=True)
class DeliveryResponse:
    ok: bool
    status: int | None
    text: str
    error: str | None


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _has_malformed_template(value: Any) -> bool:
    if isinstance(value, str):
        pos = 0
        while True:
            start = value.find("${", pos)
            if start == -1:
                return False
            end = value.find("}", start + 2)
            if end == -1:
                return True
            path = value[start + 2 : end]
            if not _TEMPLATE_PATH_RE.match(path):
                return True
            pos = end + 1
    if isinstance(value, Mapping):
        return any(_has_malformed_template(v) for v in value.values())
    if isinstance(value, list):
        return any(_has_malformed_template(v) for v in value)
    return False


def _expand_env(
    value: str,
    env: Mapping[str, str],
    label: str,
    field_name: str,
    errors: list[str],
) -> str:
    def replace(match: re.Match[str]) -> str:
        var_name = match.group(1)
        if var_name not in env:
            message = f"{label}: unknown env var {var_name} in {field_name}"
            if message not in errors:
                errors.append(message)
            return ""
        env_value = env[var_name]
        return env_value if isinstance(env_value, str) else str(env_value)

    return _ENV_VAR_RE.sub(replace, value)


def load_hooks(path: Path, env: Mapping[str, str] | None = None) -> list[HookSpec]:
    """Load and validate the YAML webhook configuration file."""
    env_map: Mapping[str, str] = os.environ if env is None else env
    if not path.exists():
        return []
    try:
        raw_text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise WebhookConfigError(
            [f"could not read webhooks config {path}: {type(exc).__name__}"]
        ) from exc
    if not raw_text.strip():
        return []
    try:
        data = yaml.safe_load(raw_text)
    except yaml.YAMLError as exc:
        problem = getattr(exc, "problem", None) or type(exc).__name__
        mark = getattr(exc, "problem_mark", None)
        where = f" (line {mark.line + 1})" if mark is not None else ""
        raise WebhookConfigError([f"invalid YAML in {path}: {problem}{where}"]) from exc
    if data is None:
        return []
    if not isinstance(data, list):
        raise WebhookConfigError(["webhooks config must be a YAML list of hooks"])

    errors: list[str] = []
    hooks: list[HookSpec] = []
    seen_names: set[str] = set()

    for index, item in enumerate(data):
        label = f"hook #{index + 1}"
        if not isinstance(item, Mapping):
            errors.append(f"{label}: must be a mapping")
            continue

        for key in item:
            if not isinstance(key, str) or key not in _HOOK_KEYS:
                errors.append(f"{label}: unknown key {key!r}")

        raw_name = item.get("name")
        name = ""
        if isinstance(raw_name, str) and raw_name.strip():
            candidate = raw_name.strip()
            if not _HOOK_NAME_RE.match(candidate):
                errors.append(f"{label}: name must match ^[A-Za-z0-9._-]+$")
            else:
                name = candidate
                label = f"hook '{name}'"
        else:
            errors.append(f"{label}: name is required and must be a non-empty string")
        if name:
            if name in seen_names:
                errors.append(f"duplicate hook name '{name}'")
            else:
                seen_names.add(name)

        raw_url = item.get("url")
        url = ""
        if not isinstance(raw_url, str) or not raw_url.strip():
            errors.append(f"{label}: url is required and must be a string")
        else:
            url = _expand_env(raw_url.strip(), env_map, label, "url", errors)
            parsed = urlparse(url)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                errors.append(f"{label}: url must be an http(s) URL")

        events: set[str] = set()
        if "events" not in item or item.get("events") is None:
            errors.append(f"{label}: events is required")
        else:
            raw_events = item["events"]
            if isinstance(raw_events, str):
                event_items: list[Any] = [raw_events]
            elif isinstance(raw_events, list):
                event_items = raw_events
                if not raw_events:
                    errors.append(f"{label}: events must not be empty")
            else:
                errors.append(f"{label}: events must be a list of event names")
                event_items = []
            for event in event_items:
                if not isinstance(event, str):
                    errors.append(f"{label}: invalid event {event!r}")
                    continue
                event_name = event.strip()
                if event_name != "*" and event_name not in EVENT_TYPES:
                    errors.append(f"{label}: invalid event '{event_name}'")
                    continue
                if event_name:
                    events.add(event_name)

        raw_method = item.get("method", "POST")
        method = "POST"
        if not isinstance(raw_method, str):
            errors.append(f"{label}: method must be one of GET, POST, PUT, PATCH")
        else:
            method = raw_method.strip().upper()
            if method not in _ALLOWED_METHODS:
                errors.append(f"{label}: method must be one of GET, POST, PUT, PATCH")
                method = "POST"

        headers: dict[str, str] = {}
        if "headers" in item and item["headers"] is not None:
            raw_headers = item["headers"]
            if not isinstance(raw_headers, Mapping):
                errors.append(f"{label}: headers must be a mapping")
            else:
                for header_name, header_value in raw_headers.items():
                    if not isinstance(header_name, str) or not header_name.strip():
                        errors.append(f"{label}: header names must be non-empty strings")
                        continue
                    if not isinstance(header_value, str):
                        errors.append(f"{label}: header '{header_name}' value must be a string")
                        continue
                    headers[header_name] = _expand_env(
                        header_value, env_map, label, f"header '{header_name}'", errors
                    )

        secret: str | None = None
        if "secret" in item and item["secret"] is not None:
            raw_secret = item["secret"]
            if not isinstance(raw_secret, str):
                errors.append(f"{label}: secret must be a string")
            else:
                expanded_secret = _expand_env(raw_secret, env_map, label, "secret", errors)
                secret = expanded_secret or None

        int_values: dict[str, int] = {"timeout_seconds": 20, "retries": 5}
        for key, default_value in (("timeout_seconds", 20), ("retries", 5)):
            if key not in item:
                continue
            value = item[key]
            if not _is_int(value) or value < 0:
                errors.append(f"{label}: {key} must be a non-negative integer")
                int_values[key] = default_value
            else:
                int_values[key] = int(value)
        timeout_seconds = int_values["timeout_seconds"]
        retries = int_values["retries"]

        gate = False
        if "gate" in item:
            raw_gate = item["gate"]
            if isinstance(raw_gate, bool):
                gate = raw_gate
            else:
                errors.append(f"{label}: gate must be a boolean")

        gate_failure = "block"
        if "gate_failure" in item:
            raw_gate_failure = item["gate_failure"]
            if isinstance(raw_gate_failure, str) and (
                raw_gate_failure.strip().lower() in _ALLOWED_GATE_FAILURES
            ):
                gate_failure = raw_gate_failure.strip().lower()
            else:
                errors.append(f"{label}: gate_failure must be 'block' or 'continue'")

        payload = item.get("payload")
        if _has_malformed_template(payload):
            errors.append(f"{label}: payload contains malformed template syntax")

        if name and url:
            hooks.append(
                HookSpec(
                    name=name,
                    url=url,
                    events=frozenset(events),
                    method=method,
                    headers=headers,
                    secret=secret,
                    timeout_seconds=timeout_seconds,
                    retries=retries,
                    gate=gate,
                    gate_failure=gate_failure,
                    payload=payload,
                )
            )

    if errors:
        raise WebhookConfigError(errors)
    return hooks


def _resolve_path(path: str, envelope: dict[str, Any]) -> Any:
    parts = path.split(".")
    if not parts:
        log.warning("webhook payload path %r not found in event envelope", path)
        return ""
    root = parts[0]
    if root == "event":
        current: Any = envelope
        parts = parts[1:]
    elif root == "data":
        current = envelope.get("data", {})
        parts = parts[1:]
    else:
        current = envelope
    for part in parts:
        if isinstance(current, Mapping) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            log.warning("webhook payload path %r not found in event envelope", path)
            return ""
    return current


def _render_string(value: str, envelope: dict[str, Any]) -> Any:
    full_match = _FULL_PLACEHOLDER_RE.match(value)
    if full_match:
        return _resolve_path(full_match.group(1), envelope)

    def replace(match: re.Match[str]) -> str:
        resolved = _resolve_path(match.group(1), envelope)
        if isinstance(resolved, str):
            return resolved
        if resolved is None:
            return ""
        if isinstance(resolved, (dict, list)):
            return json.dumps(resolved)
        return str(resolved)

    return _PLACEHOLDER_RE.sub(replace, value)


def _render_value(template: Any, envelope: dict[str, Any]) -> Any:
    if isinstance(template, str):
        return _render_string(template, envelope)
    if isinstance(template, Mapping):
        return {key: _render_value(value, envelope) for key, value in template.items()}
    if isinstance(template, list):
        return [_render_value(value, envelope) for value in template]
    return template


def render_payload(template: Any, envelope: dict[str, Any]) -> Any:
    """Render a webhook payload template against an event envelope.

    ``template is None`` produces the default JSON envelope string. Custom
    templates may contain ``${path}`` placeholders supporting ``event.*`` and
    ``data.*`` paths.
    """
    if template is None:
        return json.dumps(envelope)
    return _render_value(template, envelope)


def sign_body(body: bytes, secret: str) -> str:
    """Return the ``sha256=<hex>`` HMAC-SHA256 signature for raw request bytes."""
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


class WebhookDeliveryClient:
    """Sends a single webhook HTTP request and returns a structured response.

    ``X-Usherr-Event`` carries the event type (e.g. ``user.mapped``) and
    ``X-Usherr-Event-Id`` carries the unique event ID (``evt_...``).
    """

    def __init__(self, session: aiohttp.ClientSession) -> None:
        self.session = session

    async def send(
        self,
        hook: HookSpec,
        body: str,
        *,
        event_id: str,
        delivery_id: str,
        attempt: int,
        event_type: str = "",
    ) -> DeliveryResponse:
        raw_bytes = body.encode("utf-8")
        headers: dict[str, str] = {
            "Content-Type": "application/json",
            **hook.headers,
            "X-Usherr-Event": event_type,
            "X-Usherr-Event-Id": event_id,
            "X-Usherr-Delivery": delivery_id,
            "X-Usherr-Attempt": str(attempt),
        }
        if hook.secret:
            headers["X-Usherr-Signature"] = sign_body(raw_bytes, hook.secret)
        timeout = aiohttp.ClientTimeout(total=hook.timeout_seconds)
        try:
            async with self.session.request(
                hook.method,
                hook.url,
                headers=headers,
                data=raw_bytes,
                timeout=timeout,
            ) as response:
                text = (await response.text())[:MAX_RESPONSE_TEXT]
                if 200 <= response.status < 300:
                    return DeliveryResponse(
                        ok=True,
                        status=response.status,
                        text=text,
                        error=None,
                    )
                snippet = " ".join(text[:200].split())
                error = f"HTTP {response.status}"
                if snippet:
                    error = f"{error}: {snippet}"
                return DeliveryResponse(
                    ok=False,
                    status=response.status,
                    text=text,
                    error=error[:_MAX_ERROR_LENGTH],
                )
        except (TimeoutError, aiohttp.ClientError) as exc:
            error = f"{type(exc).__name__}: {exc}"
            return DeliveryResponse(
                ok=False,
                status=None,
                text="",
                error=error[:_MAX_ERROR_LENGTH],
            )


def _valid_filename(filename: str) -> bool:
    if not filename or filename in (".", ".."):
        return False
    if "/" in filename or "\\" in filename or ".." in filename:
        return False
    return not any(ord(char) < 32 for char in filename)


def parse_relay(
    response_text: str,
    *,
    max_files: int = 5,
    max_total_bytes: int = 7 * 1024 * 1024,
) -> RelayContent | None:
    """Parse an optional gate webhook relay contract from a JSON response body."""
    if not response_text or not response_text.strip():
        return None
    try:
        data = json.loads(response_text)
    except (ValueError, TypeError):
        log.warning("ignoring non-JSON webhook relay response")
        return None
    if not isinstance(data, dict):
        return None

    message = ""
    raw_message = data.get("dm_message")
    if isinstance(raw_message, str) and raw_message.strip():
        message = raw_message[:1900]

    files: list[RelayFile] = []
    total_bytes = 0
    raw_files = data.get("dm_files")
    if isinstance(raw_files, list):
        for entry in raw_files:
            if len(files) >= max_files:
                log.warning(
                    "webhook relay response exceeds max files (%d); ignoring remaining files",
                    max_files,
                )
                break
            if not isinstance(entry, Mapping):
                log.warning("ignoring malformed webhook relay file entry")
                continue
            filename = entry.get("filename")
            encoded = entry.get("content_base64")
            if not isinstance(filename, str) or not isinstance(encoded, str):
                log.warning("ignoring webhook relay file without filename/content_base64")
                continue
            filename = filename.strip()
            if not _valid_filename(filename):
                log.warning("ignoring webhook relay file with invalid filename")
                continue
            try:
                content = base64.b64decode(encoded, validate=True)
            except (binascii.Error, ValueError):
                log.warning("ignoring webhook relay file with invalid base64 content")
                continue
            if total_bytes + len(content) > max_total_bytes:
                log.warning("ignoring webhook relay file that exceeds total size limit")
                continue
            files.append(RelayFile(filename=filename, content=content))
            total_bytes += len(content)

    if not message and not files:
        return None
    return RelayContent(dm_message=message, dm_files=tuple(files))
