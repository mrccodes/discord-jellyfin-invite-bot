from __future__ import annotations

import json
import time
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from starlette.requests import Request
from starlette.responses import Response

import usherr.webui.auth as auth_module
from usherr.state import Repository
from usherr.webui.auth import (
    COOKIE_NAME,
    SESSION_MAX_AGE,
    SESSION_TTL_SECONDS,
    SessionManager,
    require_auth,
    require_csrf,
)

SECRET = b"unit-test-session-secret"


def _request(
    *,
    cookie_value: str | None = None,
    path: str = "/api/settings",
    method: str = "GET",
    runtime: Any = None,
) -> Request:
    headers: list[tuple[bytes, bytes]] = []
    if cookie_value is not None:
        headers.append((b"cookie", f"{COOKIE_NAME}={cookie_value}".encode()))
    scope: dict[str, Any] = {
        "type": "http",
        "method": method,
        "path": path,
        "headers": headers,
        "query_string": b"",
        "server": ("testserver", 80),
        "client": ("testclient", 12345),
        "scheme": "http",
        "root_path": "",
        "http_version": "1.1",
    }
    if runtime is not None:
        scope["app"] = SimpleNamespace(state=SimpleNamespace(runtime=runtime))
    return Request(scope)


def _manager(repo: Repository) -> SessionManager:
    return SessionManager(SECRET, repo)


def test_signed_cookie_roundtrip_and_tamper_detection(repository: Repository) -> None:
    manager = _manager(repository)
    token = manager.sign("sid-1")
    verified = manager.verify_token(token)
    assert verified is not None
    assert verified["sid"] == "sid-1"
    assert verified["exp"] > int(time.time())
    assert manager.verify_token(token + "x") is None
    payload, sig = token.split(".", 1)
    tampered_payload = manager.sign("sid-2").split(".", 1)[0]
    assert manager.verify_token(f"{tampered_payload}.{sig}") is None
    assert manager.verify_token(None) is None
    assert manager.verify_token("") is None
    assert manager.verify_token("no-dot") is None
    assert manager.verify_token("a.") is None
    assert manager.verify_token(".b") is None
    assert manager.verify_token("!!!.!!!") is None
    # Payload signed with a different secret must not verify.
    other = SessionManager(b"another-secret", repository)
    assert manager.verify_token(other.sign("sid-1")) is None
    # Invalid JSON payload with valid signature format is rejected.
    import base64
    import hashlib
    import hmac

    bad_payload = base64.urlsafe_b64encode(b"not-json").decode("ascii")
    bad_sig = base64.urlsafe_b64encode(
        hmac.new(SECRET, bad_payload.encode("ascii"), hashlib.sha256).digest()
    ).decode("ascii")
    assert manager.verify_token(f"{bad_payload}.{bad_sig}") is None

    good_payload = base64.urlsafe_b64encode(b'{"sid": 5, "exp": 9999999999}').decode("ascii")
    good_sig = base64.urlsafe_b64encode(
        hmac.new(SECRET, good_payload.encode("ascii"), hashlib.sha256).digest()
    ).decode("ascii")
    assert manager.verify_token(f"{good_payload}.{good_sig}") is None
    assert payload


def test_cookie_attributes_and_sliding_expiry(
    repository: Repository, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = _manager(repository)
    now = 1_800_000_000.0
    monkeypatch.setattr(auth_module.time, "time", lambda: now)
    response = Response()
    exp = manager.set_cookie(response, "sid-abc")
    assert exp == int(now) + SESSION_TTL_SECONDS
    header = response.headers["set-cookie"]
    assert COOKIE_NAME in header
    assert "HttpOnly" in header
    assert "SameSite=lax" in header.lower() or "samesite=lax" in header.lower()
    assert f"Max-Age={SESSION_MAX_AGE}" in header
    token = manager.sign("sid-1")
    assert manager.verify_token(token) is not None
    # 29 days later the token is still valid: no idle timeout while active.
    now += 29 * 24 * 3600
    assert manager.verify_token(token) is not None
    refreshed = manager.sign("sid-1")
    refreshed_info = manager.verify_token(refreshed)
    assert refreshed_info is not None
    assert refreshed_info["exp"] == int(now) + SESSION_TTL_SECONDS
    # 31 more days after the last refresh it expires.
    now += 31 * 24 * 3600
    assert manager.verify_token(refreshed) is None


def test_get_session_token_reads_request_cookie(repository: Repository) -> None:
    manager = _manager(repository)
    token = manager.sign("sid-cookie")
    request = _request(cookie_value=token)
    info = manager.get_session_token(request)
    assert info is not None and info["sid"] == "sid-cookie"
    assert manager.get_session_token(_request()) is None
    assert manager.get_session_token(_request(cookie_value="garbage")) is None


def test_csrf_token_is_deterministic_and_bound_to_sid(repository: Repository) -> None:
    manager = _manager(repository)
    token = manager.csrf_token("sid-1")
    assert token == manager.csrf_token("sid-1")
    assert token != manager.csrf_token("sid-2")
    assert manager.check_csrf("sid-1", token)
    assert not manager.check_csrf("sid-1", "wrong")
    assert not manager.check_csrf("sid-1", None)


async def test_passcode_set_verify_and_corruption_handling(repository: Repository) -> None:
    manager = _manager(repository)
    assert await manager.is_passcode_set() is False
    assert await manager.verify_passcode("anything") is False
    with pytest.raises(ValueError):
        await manager.set_passcode("   ")

    await manager.set_passcode("open-sesame")
    assert await manager.is_passcode_set() is True
    row = await repository.get_setting("webui.passcode_hash")
    assert row is not None
    encoded = json.loads(str(row["value"]))
    parts = encoded.split("$")
    assert parts[0] == "pbkdf2_sha256"
    assert len(parts) == 4
    assert int(parts[1]) > 0
    assert len(bytes.fromhex(parts[2])) == 16
    assert len(bytes.fromhex(parts[3])) == 32

    assert await manager.verify_passcode("open-sesame") is True
    assert await manager.verify_passcode("wrong") is False

    for corrupt in (
        "not-a-hash",
        "pbkdf2_sha256$bad$aa$bb",
        "pbkdf2_sha256$1000$zz$bb",
        "pbkdf2_sha256$0$aa$bb",
        "other$1000$aa$bb",
    ):
        await repository.set_setting("webui.passcode_hash", json.dumps(corrupt), source="ui")
        assert await manager.verify_passcode("open-sesame") is False


async def test_authentication_without_and_with_passcode(repository: Repository) -> None:
    manager = _manager(repository)
    assert await manager.is_authenticated("any-sid") is True
    assert await manager.is_authenticated_sid("any-sid") is False

    await manager.set_passcode("secret-pass")
    assert await manager.is_authenticated("sid-1") is False
    await manager.mark_authenticated("sid-1")
    await manager.mark_authenticated("sid-1")
    assert await manager.is_authenticated("sid-1") is True
    assert await manager.is_authenticated_sid("sid-2") is False
    await manager.unmark_authenticated("sid-1")
    await manager.unmark_authenticated("missing")
    assert await manager.is_authenticated("sid-1") is False


async def test_setup_complete_flag(repository: Repository) -> None:
    manager = _manager(repository)
    assert await manager.setup_complete() is False
    await repository.set_setting("webui.setup_complete", json.dumps(True), source="ui")
    assert await manager.setup_complete() is True
    await repository.set_setting("webui.setup_complete", "not-json", source="ui")
    assert await manager.setup_complete() is False


async def test_resolve_session_sets_sliding_cookie_and_auth_state(
    repository: Repository,
) -> None:
    manager = _manager(repository)
    response = Response()
    resolved = await manager.resolve_session(_request(), response)
    sid = resolved["sid"]
    assert resolved["authenticated"] is True
    assert resolved["setup_complete"] is False
    assert resolved["csrf_token"] == manager.csrf_token(sid)
    assert COOKIE_NAME in response.headers.get("set-cookie", "")
    token = manager.sign(sid)
    response2 = Response()
    resolved2 = await manager.resolve_session(_request(cookie_value=token), response2)
    assert resolved2["sid"] == sid
    assert COOKIE_NAME in response2.headers.get("set-cookie", "")

    await manager.set_passcode("lock-it")
    response3 = Response()
    locked = await manager.resolve_session(_request(cookie_value=token), response3)
    assert locked["authenticated"] is False


async def test_require_authenticated_dependency_behavior(repository: Repository) -> None:
    manager = _manager(repository)
    runtime = SimpleNamespace(session_manager=manager)
    response = Response()
    sid = await manager.require_authenticated(_request(runtime=runtime), response)
    assert sid
    assert COOKIE_NAME in response.headers.get("set-cookie", "")

    await manager.set_passcode("lock-it")
    with pytest.raises(HTTPException) as exc_info:
        await manager.require_authenticated(_request(runtime=runtime), Response())
    assert exc_info.value.status_code == 401
    token = manager.sign("sid-ok")
    await manager.mark_authenticated("sid-ok")
    sid2 = await manager.require_authenticated(
        _request(cookie_value=token, runtime=runtime), Response()
    )
    assert sid2 == "sid-ok"

    # Public dependency wrapper delegates to the runtime's session manager.
    sid3 = await require_auth(_request(cookie_value=token, runtime=runtime), Response())
    assert sid3 == "sid-ok"


async def test_require_csrf_dependency_behavior(repository: Repository) -> None:
    manager = _manager(repository)
    runtime = SimpleNamespace(session_manager=manager)
    sid = "sid-csrf"
    token = manager.sign(sid)
    ok_request = _request(cookie_value=token, runtime=runtime, method="POST")
    assert await require_csrf(ok_request, manager.csrf_token(sid)) == sid

    with pytest.raises(HTTPException) as exc_info:
        await require_csrf(ok_request, "wrong-token")
    assert exc_info.value.status_code == 403
    with pytest.raises(HTTPException) as exc_info:
        await require_csrf(ok_request, None)
    assert exc_info.value.status_code == 403

    no_cookie = _request(runtime=runtime, method="POST")
    with pytest.raises(HTTPException) as exc_info:
        await require_csrf(no_cookie, "anything")
    assert exc_info.value.status_code == 401

    await manager.set_passcode("lock-it")
    with pytest.raises(HTTPException) as exc_info:
        await require_csrf(ok_request, manager.csrf_token(sid))
    assert exc_info.value.status_code == 401

    passcode_request = _request(
        cookie_value=token,
        runtime=runtime,
        path="/api/session/passcode",
        method="POST",
    )
    assert await require_csrf(passcode_request, None) == ""
    no_cookie_verify = _request(runtime=runtime, path="/api/session/passcode", method="POST")
    assert await require_csrf(no_cookie_verify, None) == ""
