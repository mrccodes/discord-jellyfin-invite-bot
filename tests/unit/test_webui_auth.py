from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from starlette.requests import Request
from starlette.responses import Response

import usherr.i18n as i18n_module
import usherr.webui.auth as auth_module
from usherr.state import Repository
from usherr.webui.auth import (
    ALL_PERMISSIONS,
    COOKIE_NAME,
    SESSION_MAX_AGE,
    SESSION_TTL_SECONDS,
    BootstrapConflictError,
    SessionManager,
    has_permission,
    hash_password,
    public_user,
    require_auth,
    require_csrf,
    require_permission,
    validate_password,
    validate_username,
    verify_password,
)

SECRET = b"unit-test-session-secret"
ADMIN_PASSWORD = "admin-password-123"


def _request(
    *,
    cookie_value: str | None = None,
    path: str = "/api/settings",
    method: str = "GET",
    runtime: Any = None,
    headers: dict[str, str] | None = None,
    scheme: str = "http",
) -> Request:
    raw_headers: list[tuple[bytes, bytes]] = []
    if cookie_value is not None:
        raw_headers.append((b"cookie", f"{COOKIE_NAME}={cookie_value}".encode()))
    for key, value in (headers or {}).items():
        raw_headers.append((key.lower().encode(), value.encode()))
    scope: dict[str, Any] = {
        "type": "http",
        "method": method,
        "path": path,
        "headers": raw_headers,
        "query_string": b"",
        "server": ("testserver", 80),
        "client": ("testclient", 12345),
        "scheme": scheme,
        "root_path": "",
        "http_version": "1.1",
    }
    if runtime is not None:
        scope["app"] = SimpleNamespace(state=SimpleNamespace(runtime=runtime))
    return Request(scope)


def _manager(repo: Repository) -> SessionManager:
    return SessionManager(SECRET, repo)


def test_session_manager_requires_secret(repository: Repository) -> None:
    with pytest.raises(ValueError):
        SessionManager(b"", repository)


def test_password_hashing_roundtrip_and_format() -> None:
    encoded = hash_password("correct horse battery")
    parts = encoded.split("$")
    assert parts[0] == "pbkdf2_sha256"
    assert parts[1] == "200000"
    assert len(bytes.fromhex(parts[2])) == 16
    assert len(bytes.fromhex(parts[3])) == 32
    assert verify_password("correct horse battery", encoded) is True
    assert verify_password("wrong password", encoded) is False
    other = hash_password("correct horse battery")
    assert other != encoded
    assert verify_password("correct horse battery", other) is True
    for corrupt in (
        "",
        "not-a-hash",
        "pbkdf2_sha256$bad$aa$bb",
        "pbkdf2_sha256$1000$zz$bb",
        "pbkdf2_sha256$0$aa$bb",
        "other$1000$aa$bb",
        "pbkdf2_sha256$1000$aa$",
    ):
        assert verify_password("correct horse battery", corrupt) is False
    assert verify_password("x", None) is False
    with pytest.raises(ValueError):
        hash_password("")


def test_validation_and_public_user_helpers() -> None:
    assert validate_username("alice_1.ok") == "alice_1.ok"
    for bad in ("a", "has space", "x" * 33, "bad/slash", "", None, "admin\n"):
        with pytest.raises(ValueError):
            validate_username(bad)
    assert validate_password("123456789012") == "123456789012"
    for bad in ("short", "", None, 123456789012):
        with pytest.raises(ValueError):
            validate_password(bad)
    user = public_user(
        {
            "id": 3,
            "username": "bob",
            "password_hash": "secret",
            "permissions": ["settings:read"],
            "is_admin": False,
            "disabled": False,
            "created_at": "2026-01-01T00:00:00+00:00",
            "last_login_at": None,
        }
    )
    assert "password_hash" not in user
    assert user["username"] == "bob"
    assert has_permission(user, "settings:read") is True
    assert has_permission(user, "settings:write") is False
    admin = {**user, "is_admin": True}
    assert has_permission(admin, "settings:write") is True


async def test_bootstrap_authenticate_and_disabled_user(repository: Repository) -> None:
    manager = _manager(repository)
    assert await manager.bootstrapped() is False
    with pytest.raises(ValueError):
        await manager.create_admin("a", "long-enough-password")
    with pytest.raises(ValueError):
        await manager.create_admin("admin", "short")

    created = await manager.create_admin("Admin", ADMIN_PASSWORD)
    assert created["username"] == "Admin"
    assert created["is_admin"] is True
    assert set(created["permissions"]) == set(ALL_PERMISSIONS)
    assert "password_hash" not in created
    assert await manager.bootstrapped() is True
    with pytest.raises(BootstrapConflictError, match="already bootstrapped"):
        await manager.create_admin("second", ADMIN_PASSWORD)

    stored = await repository.get_webui_user(int(created["id"]))
    assert stored is not None
    assert stored["password_hash"].startswith("pbkdf2_sha256$200000$")

    assert await manager.authenticate("missing", ADMIN_PASSWORD) is None
    assert await manager.authenticate("Admin", "wrong-password-123") is None
    authenticated = await manager.authenticate("admin", ADMIN_PASSWORD)
    assert authenticated is not None
    assert authenticated["id"] == created["id"]
    assert authenticated["last_login_at"]
    assert "password_hash" not in authenticated

    await repository.update_webui_user(int(created["id"]), disabled=True)
    assert await manager.authenticate("Admin", ADMIN_PASSWORD) is None
    await repository.update_webui_user(int(created["id"]), disabled=False)
    assert await manager.authenticate("Admin", ADMIN_PASSWORD) is not None


async def test_session_lifecycle_sliding_expiry_and_revocation(
    repository: Repository, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = _manager(repository)
    admin = await manager.create_admin("admin", ADMIN_PASSWORD)
    clock = [datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)]
    monkeypatch.setattr(auth_module, "_now", lambda: clock[0])

    sid, csrf = await manager.create_session(int(admin["id"]))
    assert sid
    assert csrf == manager.csrf_token(sid)
    assert manager.check_csrf(sid, csrf)
    assert not manager.check_csrf(sid, "wrong")
    assert not manager.check_csrf(sid, None)

    first = await manager.get_session(sid)
    assert first is not None
    assert first["sid"] == sid
    assert first["user_id"] == admin["id"]
    assert first["user"]["username"] == "admin"
    assert first["csrf_token"] == csrf
    first_expiry = datetime.fromisoformat(first["expires_at"])
    assert first_expiry == clock[0] + timedelta(seconds=SESSION_TTL_SECONDS)

    # Activity slides expiry forward from now.
    clock[0] = clock[0] + timedelta(days=10)
    slid = await manager.get_session(sid)
    assert slid is not None
    slid_expiry = datetime.fromisoformat(slid["expires_at"])
    assert slid_expiry > first_expiry
    assert slid_expiry == clock[0] + timedelta(seconds=SESSION_TTL_SECONDS)
    row = await repository.get_webui_session(sid)
    assert row is not None and row["last_seen_at"]

    # 31 days with no activity expires and deletes the session.
    clock[0] = clock[0] + timedelta(days=31)
    assert await manager.get_session(sid) is None
    assert await repository.get_webui_session(sid) is None

    # Revoking deletes immediately.
    sid2, _ = await manager.create_session(int(admin["id"]))
    assert await manager.get_session(sid2) is not None
    await manager.revoke_session(sid2)
    assert await manager.get_session(sid2) is None
    await manager.revoke_session("missing")

    # Disabling a user invalidates existing sessions.
    sid3, _ = await manager.create_session(int(admin["id"]))
    await repository.update_webui_user(int(admin["id"]), disabled=True)
    assert await manager.get_session(sid3) is None
    assert await repository.get_webui_session(sid3) is None
    # Deleting a user invalidates existing sessions too.
    await repository.update_webui_user(int(admin["id"]), disabled=False)
    sid4, _ = await manager.create_session(int(admin["id"]))
    await repository.delete_webui_user(int(admin["id"]))
    assert await manager.get_session(sid4) is None


async def test_get_current_cookies_and_secure_detection(
    repository: Repository,
) -> None:
    manager = _manager(repository)
    admin = await manager.create_admin("admin", ADMIN_PASSWORD)
    sid, _ = await manager.create_session(int(admin["id"]))
    runtime = SimpleNamespace(session_manager=manager)

    assert await manager.get_current(_request(runtime=runtime)) is None
    current = await manager.get_current(_request(cookie_value=sid, runtime=runtime))
    assert current is not None and current["user"]["username"] == "admin"
    bogus = await manager.get_current(_request(cookie_value="bogus", runtime=runtime))
    assert bogus is None

    response = Response()
    manager.set_cookie(response, sid)
    header = response.headers["set-cookie"]
    assert COOKIE_NAME in header
    assert "HttpOnly" in header
    assert "samesite=lax" in header.lower()
    assert f"Max-Age={SESSION_MAX_AGE}" in header
    assert "secure" not in header.lower()

    secure_response = Response()
    manager.set_cookie(secure_response, sid, secure=True)
    assert "secure" in secure_response.headers["set-cookie"].lower()

    cleared = Response()
    manager.clear_cookie(cleared)
    assert "Max-Age=0" in cleared.headers["set-cookie"] or "expires" in (
        cleared.headers["set-cookie"].lower()
    )

    assert manager.needs_secure(_request(scheme="http")) is False
    assert manager.needs_secure(_request(scheme="https")) is True
    assert manager.needs_secure(_request(headers={"X-Forwarded-Proto": "https"})) is True
    assert manager.needs_secure(_request(headers={"X-Forwarded-Proto": "http"})) is False
    assert manager.needs_secure(_request(headers={"X-Forwarded-Proto": "https, http"})) is True


async def test_login_rate_limit_window(
    repository: Repository, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = _manager(repository)
    now = [1000.0]
    monkeypatch.setattr(auth_module.time, "monotonic", lambda: now[0])
    assert manager.login_rate_limited("1.2.3.4") is False
    for _ in range(10):
        assert manager.login_rate_limited("1.2.3.4") is False
        manager.record_login_failure("1.2.3.4")
    assert manager.login_rate_limited("1.2.3.4") is True
    assert manager.login_rate_limited("5.6.7.8") is False
    manager.clear_login_failures("1.2.3.4")
    assert manager.login_rate_limited("1.2.3.4") is False
    for _ in range(10):
        manager.record_login_failure("1.2.3.4")
    assert manager.login_rate_limited("1.2.3.4") is True
    now[0] += 61
    assert manager.login_rate_limited("1.2.3.4") is False


async def test_login_failure_map_is_bounded_and_evicts_stale_ips(
    repository: Repository, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = _manager(repository)
    now = [1000.0]
    monkeypatch.setattr(auth_module.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(auth_module, "LOGIN_MAX_TRACKED_IPS", 3)
    for index in range(3):
        now[0] = 1000.0 + index
        manager.record_login_failure(f"10.0.0.{index}")
    assert len(manager._login_failures) == 3
    # A fourth fresh IP evicts the oldest recorded IP.
    now[0] = 1004.0
    manager.record_login_failure("10.0.0.3")
    assert len(manager._login_failures) == 3
    assert "10.0.0.0" not in manager._login_failures
    assert "10.0.0.3" in manager._login_failures
    # Advancing past the window allows stale IPs to be evicted for new ones.
    now[0] += 61
    manager.record_login_failure("10.0.0.4")
    assert len(manager._login_failures) == 1
    assert "10.0.0.4" in manager._login_failures


async def test_auth_errors_and_validation_use_request_locale(
    repository: Repository, monkeypatch: pytest.MonkeyPatch
) -> None:
    synth = "qaa-QZ"
    monkeypatch.setattr(
        i18n_module,
        "_CATALOGS",
        {
            "en": {"api": {}},
            synth: {
                "api": {
                    "auth": {
                        "authenticationRequired": "QAA-AUTH-REQUIRED",
                        "passwordTooShort": "QAA-PASSWORD-MIN {{min}}",
                        "usernameInvalid": "QAA-USERNAME-INVALID",
                    }
                }
            },
        },
    )
    manager = _manager(repository)
    runtime = SimpleNamespace(
        session_manager=manager,
        settings=SimpleNamespace(default_locale="en", discord_locale=synth),
    )
    with pytest.raises(HTTPException) as exc_info:
        await require_auth(_request(runtime=runtime, headers={"X-Usherr-Locale": synth}))
    assert exc_info.value.detail == "QAA-AUTH-REQUIRED"
    with pytest.raises(HTTPException) as exc_info:
        await require_auth(_request(runtime=runtime))
    assert exc_info.value.detail == "Authentication required"
    with pytest.raises(ValueError) as exc_info:
        validate_username("a", locale=synth)
    assert str(exc_info.value) == "QAA-USERNAME-INVALID"
    with pytest.raises(ValueError) as exc_info:
        validate_password("short", locale=synth)
    assert str(exc_info.value) == "QAA-PASSWORD-MIN 12"


async def test_setup_complete_flag(repository: Repository) -> None:
    manager = _manager(repository)
    assert await manager.setup_complete() is False
    await repository.set_setting("webui.setup_complete", json.dumps(True), source="ui")
    assert await manager.setup_complete() is True
    await repository.set_setting("webui.setup_complete", "not-json", source="ui")
    assert await manager.setup_complete() is False


async def test_require_auth_permission_and_csrf_dependencies(
    repository: Repository,
) -> None:
    manager = _manager(repository)
    admin = await manager.create_admin("admin", ADMIN_PASSWORD)
    sid, csrf = await manager.create_session(int(admin["id"]))
    runtime = SimpleNamespace(session_manager=manager)

    with pytest.raises(HTTPException) as exc_info:
        await require_auth(_request(runtime=runtime))
    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == "Authentication required"

    auth_request = _request(cookie_value=sid, runtime=runtime)
    session = await require_auth(auth_request)
    assert session["user"]["username"] == "admin"
    # Cached on request state.
    assert await require_auth(auth_request) is session
    assert auth_request.state.auth is session

    admin_dep = require_permission("any:permission")
    assert await admin_dep(auth_request) is session

    limited = await repository.create_webui_user(
        "viewer", hash_password(ADMIN_PASSWORD), ["settings:read"]
    )
    limited_sid, limited_csrf = await manager.create_session(int(limited["id"]))
    limited_request = _request(cookie_value=limited_sid, runtime=runtime)
    allowed_dep = require_permission("settings:read")
    denied_dep = require_permission("settings:write")
    assert (await allowed_dep(limited_request))["user"]["username"] == "viewer"
    with pytest.raises(HTTPException) as exc_info:
        await denied_dep(limited_request)
    assert exc_info.value.status_code == 403

    ok_request = _request(cookie_value=limited_sid, runtime=runtime, method="POST")
    assert await require_csrf(ok_request, limited_csrf) == limited_sid
    with pytest.raises(HTTPException) as exc_info:
        await require_csrf(ok_request, "wrong")
    assert exc_info.value.status_code == 403
    with pytest.raises(HTTPException) as exc_info:
        await require_csrf(ok_request, None)
    assert exc_info.value.status_code == 403
    with pytest.raises(HTTPException) as exc_info:
        await require_csrf(_request(runtime=runtime, method="POST"), "anything")
    assert exc_info.value.status_code == 401
