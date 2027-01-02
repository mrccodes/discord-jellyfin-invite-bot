"""Webhook event emission, gate execution, outbox delivery and response relay."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Sequence
from datetime import timedelta
from typing import Any
from uuid import uuid4

from ..clients.webhooks import (
    HookSpec,
    WebhookDeliveryClient,
    hooks_from_rows_with_errors,
    is_sensitive_header,
    parse_relay,
    render_payload,
    seal_header_value,
    unseal_header_value,
)
from ..clock import Clock
from ..i18n import translate
from ..models import Event, GateBlocked, RelayContent, RelayFile
from ..notifications import Notifier
from ..secrets import SecretStore
from ..state import Repository

log = logging.getLogger("usherr.services.webhooks")

BACKOFF_SECONDS: tuple[int, ...] = (15, 60, 300, 900, 3600)
_GATE_BUDGET_SECONDS = 60
_MAX_RELAY_FILES = 5
_MAX_RELAY_BYTES = 7 * 1024 * 1024


def _body_text(body: Any) -> str:
    if isinstance(body, str):
        return body
    if isinstance(body, (bytes, bytearray)):
        return bytes(body).decode("utf-8")
    return json.dumps(body)


class WebhookService:
    """Emits audit events and delivers configured outbound webhooks.

    ``UsherrBot.setup_hook`` must call :meth:`recover_interrupted_gates` once at
    startup so gate rows interrupted by a restart are failed (with admin
    notices) and in-flight outbox deliveries are re-queued.
    """

    def __init__(
        self,
        repo: Repository,
        hooks: Sequence[HookSpec],
        client: WebhookDeliveryClient,
        notifier: Notifier,
        clock: Clock,
        *,
        secrets: SecretStore | None = None,
    ) -> None:
        self.repo = repo
        self.hooks = list(hooks)
        self.client = client
        self.notifier = notifier
        self.clock = clock
        self.secrets = secrets
        self.load_errors: list[str] = []
        self._db_hooks_loaded = False
        self._drain_lock = asyncio.Lock()

    def _admin_locale(self) -> str | None:
        """Resolve the admin-notice locale: ``discord.locale`` -> ``en``.

        ``WebhookService`` has no direct settings reference, so the configured
        bot language is read from the notifier (``DiscordNotifier.settings`` or
        ``RuntimeNotifier.runtime.settings``). Missing settings fall back to en.
        """
        notifier = self.notifier
        settings = getattr(notifier, "settings", None)
        if settings is None:
            runtime = getattr(notifier, "runtime", None)
            if runtime is not None:
                settings = getattr(runtime, "settings", None)
        value = getattr(settings, "discord_locale", None)
        if isinstance(value, str) and value.strip():
            return value
        return None

    def is_enabled(self) -> bool:
        return bool(self.hooks)

    def matching_hooks(self, event_type: str) -> list[HookSpec]:
        return [hook for hook in self.hooks if event_type in hook.events or "*" in hook.events]

    def _outbox_headers(self, headers: dict[str, str]) -> dict[str, Any]:
        stored: dict[str, Any] = {}
        for name, value in headers.items():
            if (
                self.secrets is not None
                and self.secrets.enabled
                and value
                and is_sensitive_header(name)
            ):
                stored[name] = seal_header_value(value, self.secrets)
            else:
                stored[name] = value
        return stored

    async def refresh_from_db(self) -> list[HookSpec]:
        """Reload enabled hooks from the ``webhooks`` table and update ``self.hooks``.

        Invalid rows are logged and skipped instead of raising so a bad hook can
        never break event emission. Constructor-injected hooks are kept as a
        fallback until the database has supplied at least one row, which keeps
        direct/programmatic wiring working while making DB edits authoritative at
        runtime.
        """
        try:
            rows = await self.repo.list_webhooks(enabled_only=True)
            hooks, errors = hooks_from_rows_with_errors(rows, secrets=self.secrets)
        except Exception as exc:
            log.exception("could not load webhooks from database")
            self.load_errors = [f"{type(exc).__name__}: {exc}"]
            return self.hooks
        self.load_errors = list(errors)
        for error in errors:
            log.error("invalid webhook configuration skipped: %s", error)
        if hooks or self._db_hooks_loaded:
            self.hooks = hooks
        if rows:
            self._db_hooks_loaded = True
        return self.hooks

    async def reload_hooks(self) -> None:
        await self.refresh_from_db()

    async def send_test_event(self, hook_name: str) -> tuple[bool, str]:
        """Deliver a synthetic ``onboarding.requested`` event to one hook.

        Test deliveries are sent directly and never persisted to the audit log
        or outbox.
        """
        await self.refresh_from_db()
        hook = next((item for item in self.hooks if item.name == hook_name), None)
        if hook is None:
            return False, f"unknown webhook hook: {hook_name}"
        event = Event(
            id=f"evt_test_{uuid4().hex}",
            type="onboarding.requested",
            created_at=self.clock.iso(),
            data={
                "discord": {
                    "id": "0",
                    "username": "test-user",
                    "display_name": "Test User",
                    "roles": [],
                },
                "source": "test",
                "test": True,
            },
        )
        rendered = render_payload(hook.payload, event.envelope())
        body_text = _body_text(rendered)
        try:
            response = await self.client.send(
                hook,
                body_text,
                event_id=event.id,
                delivery_id=f"dlv_test_{hook.name}",
                attempt=1,
                event_type=event.type,
            )
        except Exception as exc:
            return False, f"{type(exc).__name__}: {exc}"
        if response.ok:
            return True, f"HTTP {response.status}"
        return False, response.error or f"HTTP {response.status}"

    async def recover_interrupted_gates(self) -> int:
        """Recover in-flight webhook rows after a restart.

        Stale ``gating`` rows are marked failed and reported to the admin
        channel; ``delivering`` rows are reset to ``pending`` for retry.
        ``UsherrBot.setup_hook`` must call this once before the scheduler starts.
        """
        rows = await self.repo.recover_stale_gate_rows()
        locale = self._admin_locale()
        for row in rows:
            await self.notifier.notify_admin(
                translate(
                    "bot.webhooks.admin.gate_interrupted",
                    locale=locale,
                    fallback_locale=locale,
                    hook=row["hook_name"],
                    event_id=row["event_id"],
                )
            )
        if rows:
            log.warning("recovered %d interrupted gate row(s) as failed", len(rows))
        return len(rows)

    async def emit(self, event_type: str, data: dict[str, Any]) -> Event:
        await self.refresh_from_db()
        event = Event(
            id=f"evt_{uuid4().hex}",
            type=event_type,
            created_at=self.clock.iso(),
            data=data,
        )
        envelope = event.envelope()
        async with self.repo.transaction():
            await self.repo.insert_event(event)
            for hook in self.matching_hooks(event_type):
                if hook.gate and event_type == "onboarding.requested":
                    continue
                body = render_payload(hook.payload, envelope)
                await self.repo.enqueue_delivery(
                    event_id=event.id,
                    hook_name=hook.name,
                    url=hook.url,
                    method=hook.method,
                    headers_json=self._outbox_headers(hook.headers),
                    body=body,
                    max_attempts=1 + hook.retries,
                    next_attempt_at=self.clock.iso(),
                    status="pending",
                )
        return event

    async def run_gate(self, event_type: str, data: dict[str, Any]) -> RelayContent:
        await self.refresh_from_db()
        if event_type != "onboarding.requested":
            return RelayContent()
        hooks = self.matching_hooks(event_type)
        if not hooks:
            return RelayContent()

        event = await self.emit(event_type, data)
        envelope = event.envelope()
        messages: list[str] = []
        files: list[RelayFile] = []
        total_bytes = 0

        for hook in hooks:
            if not hook.gate:
                continue
            relay = await self._execute_gate_hook(hook, event, envelope)
            if relay is None:
                continue
            if relay.dm_message:
                messages.append(relay.dm_message)
            for relay_file in relay.dm_files:
                if len(files) >= _MAX_RELAY_FILES:
                    log.warning(
                        "relay response from hook '%s' exceeded max files; ignoring extra files",
                        hook.name,
                    )
                    break
                if total_bytes + len(relay_file.content) > _MAX_RELAY_BYTES:
                    log.warning(
                        "relay response from hook '%s' exceeded total size limit; "
                        "ignoring extra file",
                        hook.name,
                    )
                    continue
                files.append(relay_file)
                total_bytes += len(relay_file.content)

        return RelayContent(dm_message="\n\n".join(messages), dm_files=tuple(files))

    async def _execute_gate_hook(
        self, hook: HookSpec, event: Event, envelope: dict[str, Any]
    ) -> RelayContent | None:
        rendered = render_payload(hook.payload, envelope)
        body_text = _body_text(rendered)
        max_attempts = 1 + hook.retries
        delivery_id = f"dlv_{event.id}_{hook.name}"
        row_id = await self.repo.enqueue_delivery(
            event_id=event.id,
            hook_name=hook.name,
            url=hook.url,
            method=hook.method,
            headers_json=self._outbox_headers(hook.headers),
            body=rendered,
            max_attempts=max_attempts,
            next_attempt_at=self.clock.iso(),
            status="gating",
        )

        loop = asyncio.get_running_loop()
        started = loop.time()
        attempt = 1
        last_response = None
        while attempt <= max_attempts:
            response = await self.client.send(
                hook,
                body_text,
                event_id=event.id,
                delivery_id=delivery_id,
                attempt=attempt,
                event_type=event.type,
            )
            last_response = response
            if response.ok:
                await self.repo.record_delivery_attempt(
                    row_id,
                    attempts=attempt,
                    status="delivered",
                    last_status=response.status,
                    last_error=None,
                    next_attempt_at=None,
                    delivered_at=self.clock.iso(),
                )
                return parse_relay(response.text)
            if attempt >= max_attempts:
                break
            delay = 2**attempt
            if loop.time() - started + delay > _GATE_BUDGET_SECONDS:
                break
            next_attempt_iso = (self.clock.now() + timedelta(seconds=delay)).isoformat(
                timespec="seconds"
            )
            await self.repo.record_delivery_attempt(
                row_id,
                attempts=attempt,
                status="gating",
                last_status=response.status,
                last_error=response.error,
                next_attempt_at=next_attempt_iso,
                delivered_at=None,
            )
            await asyncio.sleep(delay)
            attempt += 1

        assert last_response is not None
        final_error = last_response.error
        await self.repo.record_delivery_attempt(
            row_id,
            attempts=attempt,
            status="failed",
            last_status=last_response.status,
            last_error=final_error,
            next_attempt_at=None,
            delivered_at=None,
        )
        if hook.gate_failure == "block":
            locale = self._admin_locale()
            await self.notifier.notify_admin(
                translate(
                    "bot.webhooks.admin.gate_failed",
                    locale=locale,
                    fallback_locale=locale,
                    hook=hook.name,
                    event_id=event.id,
                    error=final_error,
                )
            )
            raise GateBlocked(f"onboarding gate '{hook.name}' failed: {final_error}")
        log.warning("onboarding gate '%s' failed (%s); continuing", hook.name, final_error)
        return None

    async def drain_outbox(self, limit: int = 50) -> int:
        async with self._drain_lock:
            return await self._drain_outbox_locked(limit)

    async def _drain_outbox_locked(self, limit: int) -> int:
        await self.refresh_from_db()
        rows = await self.repo.claim_due_deliveries(self.clock.iso(), limit)
        hooks_by_name = {hook.name: hook for hook in self.hooks}
        processed = 0
        for row in rows:
            processed += 1
            row_id = int(row["id"])
            attempts_so_far = int(row.get("attempts") or 0)
            hook_name = str(row.get("hook_name") or "")
            event_id = str(row.get("event_id") or "")
            try:
                hook = hooks_by_name.get(hook_name)
                if hook is None:
                    log.warning(
                        "webhook outbox row %s references unknown hook '%s'",
                        row_id,
                        hook_name,
                    )
                    await self.repo.record_delivery_attempt(
                        row_id,
                        attempts=attempts_so_far,
                        status="failed",
                        last_status=None,
                        last_error=f"unknown webhook hook: {hook_name}",
                        next_attempt_at=None,
                        delivered_at=None,
                    )
                    continue
                try:
                    parsed_headers = json.loads(row.get("headers") or "{}")
                except (TypeError, ValueError):
                    parsed_headers = {}
                if not isinstance(parsed_headers, dict):
                    parsed_headers = {}
                headers = {
                    str(key): unseal_header_value(value, self.secrets)
                    for key, value in parsed_headers.items()
                }
                temp_hook = HookSpec(
                    name=hook.name,
                    url=str(row["url"]),
                    events=frozenset(),
                    method=str(row["method"]),
                    headers=headers,
                    secret=hook.secret,
                    timeout_seconds=hook.timeout_seconds,
                )
                attempt = attempts_so_far + 1
                max_attempts = int(row.get("max_attempts") or 1)
                delivery_id = f"dlv_{event_id}_{hook_name}"
                event_row = await self.repo.get_event(event_id)
                event_type = str((event_row or {}).get("type") or "")
                response = await self.client.send(
                    temp_hook,
                    str(row["body"]),
                    event_id=event_id,
                    delivery_id=delivery_id,
                    attempt=attempt,
                    event_type=event_type,
                )
                if response.ok:
                    await self.repo.record_delivery_attempt(
                        row_id,
                        attempts=attempt,
                        status="delivered",
                        last_status=response.status,
                        last_error=None,
                        next_attempt_at=None,
                        delivered_at=self.clock.iso(),
                    )
                elif attempt >= max_attempts:
                    await self.repo.record_delivery_attempt(
                        row_id,
                        attempts=attempt,
                        status="failed",
                        last_status=response.status,
                        last_error=response.error,
                        next_attempt_at=None,
                        delivered_at=None,
                    )
                    locale = self._admin_locale()
                    await self.notifier.notify_admin(
                        translate(
                            "bot.webhooks.admin.delivery_failed",
                            locale=locale,
                            fallback_locale=locale,
                            hook=hook_name,
                            attempts=attempt,
                            event_id=event_id,
                            error=response.error,
                        )
                    )
                else:
                    delay = BACKOFF_SECONDS[min(attempt - 1, len(BACKOFF_SECONDS) - 1)]
                    next_attempt_at = (self.clock.now() + timedelta(seconds=delay)).isoformat(
                        timespec="seconds"
                    )
                    await self.repo.record_delivery_attempt(
                        row_id,
                        attempts=attempt,
                        status="pending",
                        last_status=response.status,
                        last_error=response.error,
                        next_attempt_at=next_attempt_at,
                        delivered_at=None,
                    )
            except Exception as exc:
                log.exception("webhook outbox delivery failed for row %s", row_id)
                try:
                    await self.repo.record_delivery_attempt(
                        row_id,
                        attempts=attempts_so_far,
                        status="failed",
                        last_status=None,
                        last_error=f"{type(exc).__name__}: {exc}",
                        next_attempt_at=None,
                        delivered_at=None,
                    )
                except Exception:
                    log.exception("could not mark webhook outbox row %s failed", row_id)
        return processed
