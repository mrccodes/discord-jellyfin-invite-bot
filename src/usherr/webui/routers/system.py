"""System status, logs and bot lifecycle endpoints."""

from __future__ import annotations

import json
import logging
import threading
from collections import deque
from typing import Any

from fastapi import APIRouter, Depends, Query, Request

from ... import __version__
from ..auth import (
    PERMISSION_SETTINGS_READ,
    PERMISSION_SETUP_MANAGE,
    require_csrf,
    require_permission,
)
from . import bot_error_text, config_store_of, get_runtime, request_locale, runtime_setup_complete

router = APIRouter(tags=["system"])

_dep_settings_read = Depends(require_permission(PERMISSION_SETTINGS_READ))
_dep_setup_manage = Depends(require_permission(PERMISSION_SETUP_MANAGE))

_LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
_MAX_LOG_LINES = 500


class RingBufferHandler(logging.Handler):
    """In-memory ring buffer of recent ``usherr`` log lines."""

    def __init__(self, maxlen: int = _MAX_LOG_LINES) -> None:
        super().__init__(level=logging.DEBUG)
        self._lines: deque[str] = deque(maxlen=maxlen)
        self._lock = threading.Lock()
        self.setFormatter(logging.Formatter(_LOG_FORMAT))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = self.format(record)
        except Exception:
            self.handleError(record)
            return
        with self._lock:
            self._lines.append(message)

    def lines(self, count: int) -> list[str]:
        limit = max(1, min(int(count), _MAX_LOG_LINES))
        with self._lock:
            snapshot = list(self._lines)
        return snapshot[-limit:]


_HANDLER_LOCK = threading.Lock()
_RING_HANDLER: RingBufferHandler | None = None


def ensure_ring_handler() -> RingBufferHandler:
    global _RING_HANDLER
    with _HANDLER_LOCK:
        if _RING_HANDLER is None:
            _RING_HANDLER = RingBufferHandler()
        logger = logging.getLogger("usherr")
        if _RING_HANDLER not in logger.handlers:
            logger.addHandler(_RING_HANDLER)
        return _RING_HANDLER


@router.get("/system/status")
async def system_status(
    request: Request,
    _session: dict[str, Any] = _dep_settings_read,
) -> dict[str, Any]:
    runtime = get_runtime(request)
    store = config_store_of(runtime)
    repo = runtime.repo
    encryption = await store.encryption_status_for_api()

    async with repo.read() as conn:
        cursor = await conn.execute("SELECT status, COUNT(*) FROM webhook_outbox GROUP BY status")
        status_rows = await cursor.fetchall()
        await cursor.close()
    outbox_counts = {str(row[0]): int(row[1]) for row in status_rows}
    counts = {
        "users": len(await repo.list_users()),
        "pending_invites": len(await repo.list_invitations(["pending"])),
        "active_suspensions": len(await repo.list_active_suspensions()),
        "active_guestpasses": len(await repo.list_active_guestpasses()),
        "blocklisted": len(await repo.list_blocklist()),
        "webhooks": len(await repo.list_webhooks()),
        "outbox_pending": outbox_counts.get("pending", 0),
        "outbox_delivered": outbox_counts.get("delivered", 0),
        "outbox_failed": outbox_counts.get("failed", 0),
    }

    last_events: list[dict[str, Any]] = []
    async with repo.read() as conn:
        cursor = await conn.execute(
            "SELECT id, type, discord_user_id, payload, created_at FROM events "
            "ORDER BY created_at DESC, id DESC LIMIT 10"
        )
        rows = await cursor.fetchall()
        await cursor.close()
    for raw_row in rows:
        row = dict(raw_row)
        payload_raw = row.pop("payload", None)
        data: Any = None
        if isinstance(payload_raw, str) and payload_raw.strip():
            try:
                data = json.loads(payload_raw)
            except (TypeError, ValueError):
                data = payload_raw
        row["data"] = data
        last_events.append(row)

    bot_state = str(getattr(runtime, "bot_state", "stopped"))
    bot_error = bot_error_text(runtime, locale=request_locale(request))
    bot_running = bool(getattr(runtime, "bot_running", bot_state == "running"))
    bootstrap = getattr(runtime, "bootstrap", None)
    web_ui_port = getattr(bootstrap, "web_ui_port", None)
    if web_ui_port is None:
        web_ui_port = getattr(getattr(runtime, "settings", None), "web_ui_port", 8701)

    return {
        "version": __version__,
        "setup_complete": await runtime_setup_complete(runtime),
        "bot_running": bot_running,
        "bot_state": bot_state,
        "bot_error": bot_error,
        "web_ui_port": int(web_ui_port),
        "encryption": encryption,
        "counts": counts,
        "last_events": last_events,
    }


@router.post("/system/bot/restart")
async def restart_bot(
    request: Request,
    _session: dict[str, Any] = _dep_setup_manage,
    _sid: str = Depends(require_csrf),
) -> dict[str, Any]:
    runtime = get_runtime(request)
    restart = getattr(runtime, "restart_bot", None)
    if callable(restart):
        await restart()
    bot_state = str(getattr(runtime, "bot_state", "stopped"))
    ok = bot_state not in ("error", "needs_intents", "incomplete")
    return {"ok": ok, "bot_state": bot_state}


@router.get("/system/logs")
async def system_logs(
    request: Request,
    lines: int = Query(default=100, ge=1, le=_MAX_LOG_LINES),
    _session: dict[str, Any] = _dep_settings_read,
) -> dict[str, Any]:
    handler = ensure_ring_handler()
    return {"lines": handler.lines(lines)}
