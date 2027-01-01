"""Signed session cookies, CSRF tokens and optional Web UI passcode."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets as stdlib_secrets
import time
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import Header, HTTPException, Request, Response

from ..state import Repository

log = logging.getLogger("usherr.webui.auth")

COOKIE_NAME = "usherr_session"
SESSION_TTL_SECONDS = 30 * 24 * 60 * 60  # 30 days, sliding; no idle timeout
SESSION_MAX_AGE = 2592000
PASSCODE_ITERATIONS = 120_000
PASSCODE_PREFIX = "pbkdf2_sha256"

KEY_PASSCODE = "webui.passcode_hash"
KEY_SETUP_COMPLETE = "webui.setup_complete"
KEY_AUTH_SESSIONS = "webui.auth_sessions"


def _read_internal_raw(row: dict[str, Any] | None, default: Any = None) -> Any:
    if row is None or row.get("value") is None:
        return default
    raw = row.get("value")
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except (TypeError, ValueError):
            return raw
    return raw


async def _read_internal(repo: Repository, key: str, default: Any = None) -> Any:
    return _read_internal_raw(await repo.get_setting(key), default)


async def _write_internal(repo: Repository, key: str, value: Any) -> None:
    await repo.set_setting(key, json.dumps(value), encrypted=0, source="ui")


def _b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii")


def _b64decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


class SessionManager:
    """Manages long-lived signed sessions, CSRF tokens and the optional passcode."""

    def __init__(self, secret: bytes, repo: Repository) -> None:
        if not secret:
            raise ValueError("session secret must not be empty")
        self.secret = bytes(secret)
        self.repo = repo

    # ---- signed cookie helpers ----

    @staticmethod
    def new_session_id() -> str:
        return stdlib_secrets.token_urlsafe(32)

    def sign(self, sid: str, exp: int | None = None) -> str:
        expiry = int(time.time()) + SESSION_TTL_SECONDS if exp is None else int(exp)
        payload = json.dumps(
            {"sid": sid, "exp": expiry}, separators=(",", ":"), sort_keys=True
        ).encode("utf-8")
        payload_b64 = _b64encode(payload)
        signature = hmac.new(self.secret, payload_b64.encode("ascii"), hashlib.sha256).digest()
        return f"{payload_b64}.{_b64encode(signature)}"

    def verify_token(self, token: str | None) -> dict[str, Any] | None:
        if not token or "." not in token:
            return None
        payload_b64, _, sig_b64 = token.partition(".")
        if not payload_b64 or not sig_b64:
            return None
        expected = hmac.new(self.secret, payload_b64.encode("ascii"), hashlib.sha256).digest()
        if not hmac.compare_digest(sig_b64, _b64encode(expected)):
            return None
        try:
            payload = json.loads(_b64decode(payload_b64).decode("utf-8"))
        except Exception:
            return None
        if not isinstance(payload, dict):
            return None
        sid = payload.get("sid")
        exp = payload.get("exp")
        if not isinstance(sid, str) or not sid or not isinstance(exp, int):
            return None
        if exp <= int(time.time()):
            return None
        return {"sid": sid, "exp": exp}

    def get_session_token(self, request: Request) -> dict[str, Any] | None:
        return self.verify_token(request.cookies.get(COOKIE_NAME))

    def set_cookie(self, response: Response, sid: str, exp: int | None = None) -> int:
        expiry = int(time.time()) + SESSION_TTL_SECONDS if exp is None else int(exp)
        token = self.sign(sid, expiry)
        response.set_cookie(
            key=COOKIE_NAME,
            value=token,
            max_age=SESSION_MAX_AGE,
            httponly=True,
            samesite="lax",
            path="/",
        )
        return expiry

    def clear_cookie(self, response: Response) -> None:
        response.delete_cookie(COOKIE_NAME, path="/")

    @staticmethod
    def expires_at(exp: int) -> str:
        return datetime.fromtimestamp(exp, UTC).isoformat(timespec="seconds")

    def csrf_token(self, sid: str) -> str:
        return hmac.new(self.secret, f"csrf:{sid}".encode(), hashlib.sha256).hexdigest()

    def check_csrf(self, sid: str, provided: str | None) -> bool:
        if not provided:
            return False
        return hmac.compare_digest(provided, self.csrf_token(sid))

    # ---- passcode ----

    async def is_passcode_set(self) -> bool:
        stored = await _read_internal(self.repo, KEY_PASSCODE, None)
        return isinstance(stored, str) and bool(stored)

    async def set_passcode(self, passcode: str) -> None:
        if not isinstance(passcode, str) or not passcode.strip():
            raise ValueError("passcode must be a non-empty string")
        salt = os.urandom(16)
        digest = hashlib.pbkdf2_hmac("sha256", passcode.encode("utf-8"), salt, PASSCODE_ITERATIONS)
        encoded = f"{PASSCODE_PREFIX}${PASSCODE_ITERATIONS}${salt.hex()}${digest.hex()}"
        await _write_internal(self.repo, KEY_PASSCODE, encoded)

    async def verify_passcode(self, passcode: str) -> bool:
        encoded = await _read_internal(self.repo, KEY_PASSCODE, None)
        if not isinstance(encoded, str) or not encoded:
            return False
        parts = encoded.split("$")
        if len(parts) != 4 or parts[0] != PASSCODE_PREFIX:
            return False
        try:
            iterations = int(parts[1])
            salt = bytes.fromhex(parts[2])
            expected = bytes.fromhex(parts[3])
        except (ValueError, TypeError):
            return False
        if iterations <= 0 or not salt or not expected:
            return False
        if not isinstance(passcode, str):
            return False
        digest = hashlib.pbkdf2_hmac("sha256", passcode.encode("utf-8"), salt, iterations)
        return hmac.compare_digest(digest, expected)

    # ---- authenticated session tracking ----

    async def _auth_sids(self) -> set[str]:
        stored = await _read_internal(self.repo, KEY_AUTH_SESSIONS, [])
        if not isinstance(stored, list):
            return set()
        return {str(item) for item in stored if isinstance(item, str)}

    async def _save_auth_sids(self, sids: set[str]) -> None:
        await _write_internal(self.repo, KEY_AUTH_SESSIONS, sorted(sids))

    async def mark_authenticated(self, sid: str) -> None:
        sids = await self._auth_sids()
        if sid not in sids:
            sids.add(sid)
            await self._save_auth_sids(sids)

    async def unmark_authenticated(self, sid: str) -> None:
        sids = await self._auth_sids()
        if sid in sids:
            sids.discard(sid)
            await self._save_auth_sids(sids)

    async def is_authenticated_sid(self, sid: str) -> bool:
        return sid in await self._auth_sids()

    async def is_authenticated(self, sid: str) -> bool:
        if not await self.is_passcode_set():
            return True
        return await self.is_authenticated_sid(sid)

    async def setup_complete(self) -> bool:
        return (await _read_internal(self.repo, KEY_SETUP_COMPLETE, False)) is True

    # ---- request resolution ----

    async def resolve_session(self, request: Request, response: Response) -> dict[str, Any]:
        token = self.get_session_token(request)
        sid = str(token["sid"]) if token else self.new_session_id()
        exp = self.set_cookie(response, sid)
        authenticated = await self.is_authenticated(sid)
        return {
            "sid": sid,
            "authenticated": authenticated,
            "csrf_token": self.csrf_token(sid),
            "setup_complete": await self.setup_complete(),
            "expires_at": self.expires_at(exp),
        }

    async def require_authenticated(self, request: Request, response: Response) -> str:
        token = self.get_session_token(request)
        if token is not None:
            sid = str(token["sid"])
        else:
            sid = self.new_session_id()
            self.set_cookie(response, sid)
        if not await self.is_authenticated(sid):
            raise HTTPException(status_code=401, detail="Not authenticated")
        return sid


def _session_manager(request: Request) -> SessionManager:
    runtime: Any = request.app.state.runtime
    manager: SessionManager | None = getattr(runtime, "session_manager", None)
    if manager is None:
        raise HTTPException(status_code=500, detail="Session manager is not available")
    return manager


async def require_auth(request: Request, response: Response) -> str:
    """Dependency: require an authenticated session and return its session id."""
    return await _session_manager(request).require_authenticated(request, response)


async def require_csrf(
    request: Request,
    x_csrf_token: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> str:
    """Dependency: require authentication plus a matching CSRF token for mutations.

    ``/api/session/passcode`` is exempt while the caller is verifying the passcode
    to unlock a locked session.
    """
    manager = _session_manager(request)
    token = manager.get_session_token(request)
    sid: str | None = str(token["sid"]) if token else None
    passcode_set = await manager.is_passcode_set()
    verifying = request.url.path == "/api/session/passcode"
    if sid is None or not await manager.is_authenticated(sid):
        if verifying and passcode_set:
            return ""
        raise HTTPException(status_code=401, detail="Not authenticated")
    if not manager.check_csrf(sid, x_csrf_token):
        raise HTTPException(status_code=403, detail="Invalid CSRF token")
    return sid


__all__ = [
    "COOKIE_NAME",
    "SESSION_MAX_AGE",
    "SESSION_TTL_SECONDS",
    "SessionManager",
    "require_auth",
    "require_csrf",
]
