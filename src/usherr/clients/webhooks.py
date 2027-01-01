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
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

import aiohttp

from ..models import RelayContent, RelayFile
from ..secrets import SecretStore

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
_HOOK_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_ENV_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_PLACEHOLDER_RE = re.compile(r"\$\{([^{}]*)\}")
_FULL_PLACEHOLDER_RE = re.compile(r"^\$\{([^{}]*)\}$")
_TEMPLATE_PATH_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z0-9_-]+)*$")

# Large enough to carry a 7 MiB decoded relay file (~9.3 MiB base64) plus JSON overhead.
MAX_RESPONSE_TEXT = 12 * 1024 * 1024
_MAX_ERROR_LENGTH = 200


_HEADER_ENCRYPTED_KEY = "__encrypted__"
_ENV_REF_FULL_RE = re.compile(r"^\$\{[A-Za-z_][A-Za-z0-9_]*\}$")
_SENSITIVE_HEADER_MARKERS = (
    "authorization",
    "cookie",
    "token",
    "secret",
    "api-key",
    "apikey",
    "password",
    "key",
)


def is_sensitive_header(name: str) -> bool:
    """Return True when a header name looks like it carries a credential."""
    lowered = str(name).lower()
    return any(marker in lowered for marker in _SENSITIVE_HEADER_MARKERS)


def _has_malformed_env_ref(text: str) -> bool:
    pos = 0
    while True:
        start = text.find("${", pos)
        if start == -1:
            return False
        match = _ENV_VAR_RE.match(text, start)
        if match is None:
            return True
        pos = match.end()


def _validate_url_template(url: str) -> str | None:
    if _has_malformed_env_ref(url):
        return "url contains malformed ${ENV_VAR} reference"
    if _ENV_REF_FULL_RE.match(url):
        return None
    probe = _ENV_VAR_RE.sub("placeholder", url)
    parsed = urlparse(probe)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        leading = _ENV_VAR_RE.match(url)
        if leading and url[leading.end() :].startswith("/"):
            return None
        return "url must be an http(s) URL"
    return None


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


def expand_env_vars(text: str, env: Mapping[str, str] | None = None) -> str:
    """Expand ``${ENV_VAR}`` references in ``text`` using ``env`` (default os.environ)."""
    env_map: Mapping[str, str] = os.environ if env is None else env
    missing: list[str] = []

    def replace(match: re.Match[str]) -> str:
        var_name = match.group(1)
        if var_name not in env_map:
            if var_name not in missing:
                missing.append(var_name)
            return ""
        value = env_map[var_name]
        return value if isinstance(value, str) else str(value)

    expanded = _ENV_VAR_RE.sub(replace, text)
    if missing:
        raise ValueError("unknown env var(s): " + ", ".join(missing))
    return expanded


def _row_enabled(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def looks_like_ciphertext(value: Any) -> bool:
    if not isinstance(value, str) or not value.startswith("v1:"):
        return False
    parts = value.split(":")
    return len(parts) == 3 and bool(parts[1]) and bool(parts[2])


_looks_like_ciphertext = looks_like_ciphertext


def seal_header_value(value: str, secrets: SecretStore | None = None) -> str | dict[str, str]:
    """Encrypt a header value into a marker dict when encryption is enabled."""
    store = secrets if secrets is not None else SecretStore()
    if not store.enabled or not value:
        return value
    return {_HEADER_ENCRYPTED_KEY: store.encrypt(value)}


def unseal_header_value(value: Any, secrets: SecretStore | None = None) -> str:
    """Return the plaintext value for a stored header value (plain or encrypted)."""
    store = secrets if secrets is not None else SecretStore()
    if isinstance(value, Mapping) and _HEADER_ENCRYPTED_KEY in value:
        ciphertext = value[_HEADER_ENCRYPTED_KEY]
        if not isinstance(ciphertext, str):
            raise ValueError("encrypted header value must be a string")
        return store.unseal(ciphertext, True) or ""
    if _looks_like_ciphertext(value):
        return store.unseal(value, True) or ""
    if not isinstance(value, str):
        raise ValueError("header values must be strings")
    return value


def _parse_events(raw_events: Any) -> tuple[list[Any], str | None]:
    if raw_events is None or raw_events == "":
        return [], "events is required"
    if isinstance(raw_events, str):
        text = raw_events.strip()
        if not text:
            return [], "events is required"
        try:
            parsed: Any = json.loads(text)
        except (TypeError, ValueError):
            parsed = text
        if isinstance(parsed, str):
            return [parsed], None
        if isinstance(parsed, list):
            if not parsed:
                return [], "events must not be empty"
            return parsed, None
        return [], "events must be a list of event names"
    if isinstance(raw_events, list):
        if not raw_events:
            return [], "events must not be empty"
        return raw_events, None
    return [], "events must be a list of event names"


def hooks_from_rows_with_errors(
    rows: Sequence[Mapping[str, Any]],
    secrets: SecretStore | None = None,
    env: Mapping[str, str] | None = None,
) -> tuple[list[HookSpec], list[str]]:
    """Build validated hook specs from ``webhooks`` table rows.

    ``${ENV_VAR}`` references are intentionally left unexpanded here and are
    resolved by :class:`WebhookDeliveryClient` right before sending. ``env`` is
    accepted for backwards compatibility and ignored.
    """
    del env
    store = secrets if secrets is not None else SecretStore()
    ordered = sorted(rows, key=lambda row: int(row.get("id") or 0))
    errors: list[str] = []
    hooks: list[HookSpec] = []
    seen_names: set[str] = set()

    for index, row in enumerate(ordered):
        if not isinstance(row, Mapping):
            errors.append(f"hook #{index + 1}: must be a mapping")
            continue
        if not _row_enabled(row.get("enabled", 0)):
            continue

        label = f"hook #{index + 1}"
        row_errors: list[str] = []

        def err(message: str, _errors: list[str] = row_errors) -> None:
            _errors.append(message)

        raw_name = row.get("name")
        name = ""
        if isinstance(raw_name, str) and raw_name.strip():
            candidate = raw_name.strip()
            if not _HOOK_NAME_RE.match(candidate):
                err(f"{label}: name must match ^[A-Za-z0-9._-]+$")
            else:
                name = candidate
                label = f"hook '{name}'"
        else:
            err(f"{label}: name is required and must be a non-empty string")
        if name:
            if name in seen_names:
                err(f"duplicate hook name '{name}'")
            else:
                seen_names.add(name)

        raw_url = row.get("url")
        url = ""
        if not isinstance(raw_url, str) or not raw_url.strip():
            err(f"{label}: url is required and must be a string")
        else:
            url = raw_url.strip()
            url_error = _validate_url_template(url)
            if url_error is not None:
                err(f"{label}: {url_error}")

        event_items, event_error = _parse_events(row.get("events"))
        events: set[str] = set()
        if event_error is not None:
            err(f"{label}: {event_error}")
        for event in event_items:
            if not isinstance(event, str):
                err(f"{label}: invalid event {event!r}")
                continue
            event_name = event.strip()
            if event_name != "*" and event_name not in EVENT_TYPES:
                err(f"{label}: invalid event '{event_name}'")
                continue
            if event_name:
                events.add(event_name)

        raw_method = row.get("method")
        if raw_method is None or raw_method == "":
            method = "POST"
        elif not isinstance(raw_method, str):
            err(f"{label}: method must be one of GET, POST, PUT, PATCH")
            method = "POST"
        else:
            method = raw_method.strip().upper()
            if method not in _ALLOWED_METHODS:
                err(f"{label}: method must be one of GET, POST, PUT, PATCH")
                method = "POST"

        raw_headers = row.get("headers")
        header_items: Mapping[str, Any] = {}
        if raw_headers is None or raw_headers == "":
            header_items = {}
        elif isinstance(raw_headers, Mapping):
            header_items = raw_headers
        elif isinstance(raw_headers, str):
            try:
                parsed_headers = json.loads(raw_headers)
            except (TypeError, ValueError):
                err(f"{label}: headers must be a mapping")
            else:
                if parsed_headers is None:
                    parsed_headers = {}
                if isinstance(parsed_headers, Mapping):
                    header_items = parsed_headers
                else:
                    err(f"{label}: headers must be a mapping")
        else:
            err(f"{label}: headers must be a mapping")

        headers: dict[str, str] = {}
        for header_name, header_value in header_items.items():
            if not isinstance(header_name, str) or not header_name.strip():
                err(f"{label}: header names must be non-empty strings")
                continue
            try:
                plain_value = unseal_header_value(header_value, store)
            except ValueError as exc:
                err(f"{label}: header '{header_name}': {exc}")
                continue
            if _has_malformed_env_ref(plain_value):
                err(f"{label}: header '{header_name}' contains a malformed ${{ENV_VAR}} reference")
                continue
            headers[header_name] = plain_value

        secret: str | None = None
        raw_secret = row.get("secret")
        if raw_secret is not None and raw_secret != "":
            if not isinstance(raw_secret, str):
                err(f"{label}: secret must be a string")
            else:
                encrypted_secret = bool(row.get("secret_encrypted")) or (
                    _looks_like_ciphertext(raw_secret)
                )
                try:
                    plain_secret = store.unseal(raw_secret, 1) if encrypted_secret else raw_secret
                except ValueError as exc:
                    err(f"{label}: secret: {exc}")
                else:
                    if plain_secret is not None:
                        if _has_malformed_env_ref(plain_secret):
                            err(f"{label}: secret contains a malformed ${{ENV_VAR}} reference")
                        else:
                            secret = plain_secret or None

        int_values: dict[str, int] = {"timeout_seconds": 20, "retries": 5}
        for key, default_value in (("timeout_seconds", 20), ("retries", 5)):
            value = row.get(key)
            if value is None:
                int_values[key] = default_value
            elif not _is_int(value) or value < 0:
                err(f"{label}: {key} must be a non-negative integer")
                int_values[key] = default_value
            else:
                int_values[key] = int(value)
        timeout_seconds = int_values["timeout_seconds"]
        retries = int_values["retries"]

        raw_gate = row.get("gate")
        gate = False
        if raw_gate is None:
            gate = False
        elif isinstance(raw_gate, bool):
            gate = raw_gate
        elif _is_int(raw_gate) and raw_gate in (0, 1):
            gate = bool(raw_gate)
        else:
            err(f"{label}: gate must be a boolean")

        gate_failure = "block"
        raw_gate_failure = row.get("gate_failure")
        if raw_gate_failure is not None:
            if (
                isinstance(raw_gate_failure, str)
                and raw_gate_failure.strip().lower() in _ALLOWED_GATE_FAILURES
            ):
                gate_failure = raw_gate_failure.strip().lower()
            else:
                err(f"{label}: gate_failure must be 'block' or 'continue'")

        payload: Any = None
        raw_payload = row.get("payload")
        if raw_payload is not None:
            if isinstance(raw_payload, str):
                if raw_payload.strip() == "":
                    payload = None
                else:
                    try:
                        payload = json.loads(raw_payload)
                    except (TypeError, ValueError):
                        payload = raw_payload
            else:
                payload = raw_payload
        if _has_malformed_template(payload):
            err(f"{label}: payload contains malformed template syntax")

        if row_errors:
            errors.extend(row_errors)
        elif name and url:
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

    return hooks, errors


def hooks_from_rows(
    rows: Sequence[Mapping[str, Any]],
    secrets: SecretStore | None = None,
    env: Mapping[str, str] | None = None,
) -> list[HookSpec]:
    """Build validated hook specs, raising ``ValueError`` when any row is invalid."""
    hooks, errors = hooks_from_rows_with_errors(rows, secrets=secrets, env=env)
    if errors:
        raise ValueError("\n".join(errors))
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
        env: Mapping[str, str] | None = None,
    ) -> DeliveryResponse:
        env_map: Mapping[str, str] = os.environ if env is None else env
        try:
            target_url = expand_env_vars(hook.url, env_map)
            expanded_headers = {
                name: expand_env_vars(value, env_map) for name, value in hook.headers.items()
            }
            secret = expand_env_vars(hook.secret, env_map) if hook.secret else None
        except ValueError as exc:
            log.warning("webhook '%s': %s", hook.name, exc)
            error = f"environment expansion failed: {exc}"[:_MAX_ERROR_LENGTH]
            return DeliveryResponse(ok=False, status=None, text="", error=error)
        parsed_url = urlparse(target_url)
        if parsed_url.scheme not in ("http", "https") or not parsed_url.netloc:
            error = "url must be an http(s) URL after environment expansion"
            log.warning("webhook '%s': %s", hook.name, error)
            return DeliveryResponse(ok=False, status=None, text="", error=error[:_MAX_ERROR_LENGTH])
        raw_bytes = body.encode("utf-8")
        headers: dict[str, str] = {
            "Content-Type": "application/json",
            **expanded_headers,
            "X-Usherr-Event": event_type,
            "X-Usherr-Event-Id": event_id,
            "X-Usherr-Delivery": delivery_id,
            "X-Usherr-Attempt": str(attempt),
        }
        if secret:
            headers["X-Usherr-Signature"] = sign_body(raw_bytes, secret)
        timeout = aiohttp.ClientTimeout(total=hook.timeout_seconds)
        try:
            async with self.session.request(
                hook.method,
                target_url,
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
