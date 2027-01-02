"""Web UI user accounts, database-backed sessions, CSRF and permissions."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import secrets as stdlib_secrets
import sqlite3
import time
from collections import deque
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import Header, HTTPException, Request, Response

from ..i18n import translate
from ..state import Repository
from .routers import request_locale

log = logging.getLogger("usherr.webui.auth")

COOKIE_NAME = "usherr_session"
SESSION_TTL_SECONDS = 30 * 24 * 60 * 60  # 30 days, sliding; no idle timeout
SESSION_MAX_AGE = 2592000
PASSWORD_ITERATIONS = 200_000
PASSWORD_PREFIX = "pbkdf2_sha256"
MIN_PASSWORD_LENGTH = 12
USERNAME_RE = re.compile(r"^[A-Za-z0-9._-]{2,32}$")

KEY_SETUP_COMPLETE = "webui.setup_complete"

LOGIN_MAX_ATTEMPTS = 10
LOGIN_WINDOW_SECONDS = 60.0
LOGIN_MAX_TRACKED_IPS = 1024

PERMISSION_SETTINGS_READ = "settings:read"
PERMISSION_SETTINGS_WRITE = "settings:write"
PERMISSION_WEBHOOKS_READ = "webhooks:read"
PERMISSION_WEBHOOKS_WRITE = "webhooks:write"
PERMISSION_SECURITY_REVEAL = "security:reveal"
PERMISSION_SECURITY_MANAGE = "security:manage"
PERMISSION_USERS_MANAGE = "users:manage"
PERMISSION_SETUP_MANAGE = "setup:manage"

ALL_PERMISSIONS: tuple[str, ...] = (
    PERMISSION_SETTINGS_READ,
    PERMISSION_SETTINGS_WRITE,
    PERMISSION_WEBHOOKS_READ,
    PERMISSION_WEBHOOKS_WRITE,
    PERMISSION_SECURITY_REVEAL,
    PERMISSION_SECURITY_MANAGE,
    PERMISSION_USERS_MANAGE,
    PERMISSION_SETUP_MANAGE,
)

PERMISSION_PRESETS: dict[str, list[str]] = {
    "read_only": [PERMISSION_SETTINGS_READ, PERMISSION_WEBHOOKS_READ],
    "operator": [
        PERMISSION_SETTINGS_READ,
        PERMISSION_SETTINGS_WRITE,
        PERMISSION_WEBHOOKS_READ,
        PERMISSION_WEBHOOKS_WRITE,
        PERMISSION_SETUP_MANAGE,
    ],
    "custom": [],
}


def hash_password(password: str) -> str:
    if not isinstance(password, str) or not password:
        raise ValueError("password must be a non-empty string")
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PASSWORD_ITERATIONS)
    return f"{PASSWORD_PREFIX}${PASSWORD_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, encoded: str | None) -> bool:
    if not isinstance(password, str) or not isinstance(encoded, str) or not encoded:
        return False
    parts = encoded.split("$")
    if len(parts) != 4 or parts[0] != PASSWORD_PREFIX:
        return False
    try:
        iterations = int(parts[1])
        salt = bytes.fromhex(parts[2])
        expected = bytes.fromhex(parts[3])
    except (ValueError, TypeError):
        return False
    if iterations <= 0 or not salt or not expected:
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(digest, expected)


# Verified against when a username does not exist so failures take comparable time.
_DUMMY_PASSWORD_HASH = hash_password("usherr-nonexistent-user-password")


class BootstrapConflictError(ValueError):
    """Raised when the first-admin bootstrap is already complete."""


def validate_username(username: Any, locale: str = "en") -> str:
    if not isinstance(username, str) or not USERNAME_RE.fullmatch(username):
        raise ValueError(
            translate(
                "api.auth.usernameInvalid",
                locale=locale or "en",
                default=(
                    "Username must be 2-32 characters and contain only letters, "
                    "digits, '.', '_' or '-'"
                ),
            )
        )
    return username


def validate_password(password: Any, locale: str = "en") -> str:
    if not isinstance(password, str) or len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(
            translate(
                "api.auth.passwordTooShort",
                locale=locale or "en",
                default="Password must be at least {{min}} characters",
                min=MIN_PASSWORD_LENGTH,
            )
        )
    return password


def public_user(user: dict[str, Any]) -> dict[str, Any]:
    """Return a user dict safe to send over the API (never includes the hash)."""
    return {
        "id": int(user["id"]),
        "username": str(user["username"]),
        "is_admin": bool(user.get("is_admin")),
        "permissions": [str(item) for item in (user.get("permissions") or [])],
        "disabled": bool(user.get("disabled")),
        "created_at": user.get("created_at"),
        "last_login_at": user.get("last_login_at"),
    }


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def _parse_iso(text: Any) -> datetime | None:
    if not isinstance(text, str) or not text:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


class SessionManager:
    """Manages user accounts, database-backed sessions, CSRF and login throttling."""

    def __init__(self, secret: bytes, repo: Repository) -> None:
        if not secret:
            raise ValueError("session secret must not be empty")
        self.secret = bytes(secret)
        self.repo = repo
        self._login_failures: dict[str, deque[float]] = {}

    # ---- password helpers ----

    @staticmethod
    def hash_password(password: str) -> str:
        return hash_password(password)

    @staticmethod
    def verify_password(password: str, encoded: str | None) -> bool:
        return verify_password(password, encoded)

    # ---- users ----

    async def bootstrapped(self) -> bool:
        return await self.repo.count_webui_users() > 0

    async def authenticate(self, username: str, password: str) -> dict[str, Any] | None:
        row = await self.repo.get_webui_user_by_username(str(username))
        if row is None:
            verify_password(str(password), _DUMMY_PASSWORD_HASH)
            return None
        encoded = row.get("password_hash")
        valid = verify_password(str(password), encoded if isinstance(encoded, str) else None)
        if not valid or bool(row.get("disabled")):
            return None
        updated = await self.repo.update_webui_user(int(row["id"]), last_login_at=_iso(_now()))
        return public_user(updated or row)

    async def create_admin(
        self, username: str, password: str, locale: str = "en"
    ) -> dict[str, Any]:
        clean_username = validate_username(username, locale=locale)
        clean_password = validate_password(password, locale=locale)
        try:
            row = await self.repo.create_first_webui_user(
                clean_username,
                hash_password(clean_password),
                list(ALL_PERMISSIONS),
                is_admin=True,
            )
        except sqlite3.IntegrityError as exc:
            raise ValueError(
                translate(
                    "api.auth.usernameExists",
                    locale=locale or "en",
                    default="username already exists",
                )
            ) from exc
        if row is None:
            raise BootstrapConflictError("already bootstrapped")
        log.info("created initial Web UI admin user '%s'", clean_username)
        return public_user(row)

    # ---- sessions ----

    def csrf_token(self, sid: str) -> str:
        return hmac.new(self.secret, sid.encode("utf-8"), hashlib.sha256).hexdigest()

    def check_csrf(self, sid: str, provided: str | None) -> bool:
        if not provided:
            return False
        return hmac.compare_digest(provided, self.csrf_token(sid))

    async def create_session(self, user_id: int) -> tuple[str, str]:
        sid = stdlib_secrets.token_urlsafe(32)
        now = _now()
        expires = now + timedelta(seconds=SESSION_TTL_SECONDS)
        await self.repo.create_webui_session(
            sid,
            int(user_id),
            _iso(now),
            _iso(now),
            _iso(expires),
        )
        return sid, self.csrf_token(sid)

    async def get_session(self, sid: str) -> dict[str, Any] | None:
        if not sid:
            return None
        row = await self.repo.get_webui_session(sid)
        if row is None:
            return None
        now = _now()
        expires = _parse_iso(row.get("expires_at"))
        if expires is None or expires <= now:
            await self.repo.delete_webui_session(sid)
            return None
        user_row = await self.repo.get_webui_user(int(row["user_id"]))
        if user_row is None or bool(user_row.get("disabled")):
            await self.repo.delete_webui_session(sid)
            return None
        new_expires = now + timedelta(seconds=SESSION_TTL_SECONDS)
        new_expires_iso = _iso(new_expires)
        await self.repo.touch_webui_session(sid, _iso(now), new_expires_iso)
        user = public_user(user_row)
        return {
            "sid": sid,
            "user_id": int(user["id"]),
            "expires_at": new_expires_iso,
            "csrf_token": self.csrf_token(sid),
            "user": user,
        }

    async def revoke_session(self, sid: str) -> None:
        if sid:
            await self.repo.delete_webui_session(sid)

    async def get_current(self, request: Request) -> dict[str, Any] | None:
        sid = request.cookies.get(COOKIE_NAME)
        if not sid:
            return None
        return await self.get_session(sid)

    def set_cookie(self, response: Response, sid: str, *, secure: bool = False) -> None:
        response.set_cookie(
            key=COOKIE_NAME,
            value=sid,
            max_age=SESSION_MAX_AGE,
            httponly=True,
            samesite="lax",
            secure=secure,
            path="/",
        )

    def clear_cookie(self, response: Response) -> None:
        response.delete_cookie(COOKIE_NAME, path="/")

    @staticmethod
    def needs_secure(request: Request) -> bool:
        try:
            if request.url.scheme == "https":
                return True
        except Exception:  # pragma: no cover - defensive for partial test scopes
            pass
        proto = request.headers.get("x-forwarded-proto", "")
        return proto.split(",")[0].strip().lower() == "https"

    # ---- login rate limiting ----

    @staticmethod
    def _prune_failures(failures: deque[float], cutoff: float) -> None:
        while failures and failures[0] < cutoff:
            failures.popleft()

    def _evict_login_failures(self, now: float) -> None:
        cutoff = now - LOGIN_WINDOW_SECONDS
        stale = [
            key
            for key, failures in self._login_failures.items()
            if not failures or failures[-1] < cutoff
        ]
        for key in stale:
            del self._login_failures[key]
        while len(self._login_failures) >= LOGIN_MAX_TRACKED_IPS:
            oldest_key = min(
                self._login_failures,
                key=lambda key: self._login_failures[key][-1] if self._login_failures[key] else 0.0,
            )
            del self._login_failures[oldest_key]

    def login_rate_limited(self, ip: str) -> bool:
        key = str(ip)
        now = time.monotonic()
        failures = self._login_failures.get(key)
        if failures is None:
            return False
        self._prune_failures(failures, now - LOGIN_WINDOW_SECONDS)
        if not failures:
            self._login_failures.pop(key, None)
            return False
        return len(failures) >= LOGIN_MAX_ATTEMPTS

    def record_login_failure(self, ip: str) -> None:
        key = str(ip)
        now = time.monotonic()
        failures = self._login_failures.get(key)
        if failures is None:
            if len(self._login_failures) >= LOGIN_MAX_TRACKED_IPS:
                self._evict_login_failures(now)
            failures = deque()
            self._login_failures[key] = failures
        else:
            self._prune_failures(failures, now - LOGIN_WINDOW_SECONDS)
        failures.append(now)

    def clear_login_failures(self, ip: str) -> None:
        self._login_failures.pop(str(ip), None)

    # ---- misc ----

    async def setup_complete(self) -> bool:
        row = await self.repo.get_setting(KEY_SETUP_COMPLETE)
        if row is None or row.get("value") is None:
            return False
        raw = row.get("value")
        if isinstance(raw, str):
            try:
                return json.loads(raw) is True
            except (TypeError, ValueError):
                return False
        return raw is True


def _session_manager(request: Request) -> SessionManager:
    runtime: Any = request.app.state.runtime
    manager: SessionManager | None = getattr(runtime, "session_manager", None)
    if manager is None:
        raise HTTPException(
            status_code=500,
            detail=translate(
                "api.auth.sessionManagerUnavailable",
                locale=request_locale(request),
                default="Session manager is not available",
            ),
        )
    return manager


def has_permission(user: dict[str, Any], permission: str) -> bool:
    if bool(user.get("is_admin")):
        return True
    return permission in (user.get("permissions") or [])


async def require_auth(request: Request) -> dict[str, Any]:
    """Dependency: require a valid user session and return it."""
    cached: dict[str, Any] | None = getattr(request.state, "auth", None)
    if cached is not None:
        return cached
    manager = _session_manager(request)
    session = await manager.get_current(request)
    if session is None:
        raise HTTPException(
            status_code=401,
            detail=translate(
                "api.auth.authenticationRequired",
                locale=request_locale(request),
                default="Authentication required",
            ),
        )
    request.state.auth = session
    return session


def require_permission(
    permission: str,
) -> Callable[[Request], Awaitable[dict[str, Any]]]:
    """Dependency factory: require authentication plus a permission (admins bypass)."""

    async def dependency(request: Request) -> dict[str, Any]:
        session = await require_auth(request)
        if not has_permission(session["user"], permission):
            raise HTTPException(
                status_code=403,
                detail=translate(
                    "api.auth.insufficientPermissions",
                    locale=request_locale(request),
                    default="Insufficient permissions",
                ),
            )
        return session

    dependency.__name__ = f"require_permission_{permission.replace(':', '_')}"
    return dependency


async def require_csrf(
    request: Request,
    x_csrf_token: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> str:
    """Dependency: require authentication plus a matching CSRF token for mutations."""
    session = await require_auth(request)
    manager = _session_manager(request)
    sid = str(session["sid"])
    if not manager.check_csrf(sid, x_csrf_token):
        raise HTTPException(
            status_code=403,
            detail=translate(
                "api.auth.invalidCsrf",
                locale=request_locale(request),
                default="Invalid CSRF token",
            ),
        )
    return sid


__all__ = [
    "ALL_PERMISSIONS",
    "BootstrapConflictError",
    "COOKIE_NAME",
    "LOGIN_MAX_ATTEMPTS",
    "LOGIN_MAX_TRACKED_IPS",
    "LOGIN_WINDOW_SECONDS",
    "MIN_PASSWORD_LENGTH",
    "PERMISSION_PRESETS",
    "SESSION_MAX_AGE",
    "SESSION_TTL_SECONDS",
    "SessionManager",
    "hash_password",
    "has_permission",
    "public_user",
    "require_auth",
    "require_csrf",
    "require_permission",
    "validate_password",
    "validate_username",
    "verify_password",
]
