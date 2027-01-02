"""Session, login, bootstrap, logout and password endpoints."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from ...i18n import translate
from ..auth import (
    COOKIE_NAME,
    BootstrapConflictError,
    SessionManager,
    hash_password,
    require_auth,
    require_csrf,
    validate_password,
    verify_password,
)
from ..schemas import BootstrapRequest, LoginRequest, PasswordChangeRequest
from . import get_runtime, request_locale

log = logging.getLogger("usherr.webui.session")

router = APIRouter(tags=["session"])


def _manager(request: Request) -> SessionManager:
    runtime = get_runtime(request)
    manager: SessionManager = runtime.session_manager
    return manager


def _client_ip(request: Request) -> str:
    return request.client.host if request.client is not None else "unknown"


async def _session_payload(
    manager: SessionManager,
    *,
    session: dict[str, Any] | None,
    bootstrapped: bool | None = None,
) -> dict[str, Any]:
    if bootstrapped is None:
        bootstrapped = await manager.bootstrapped()
    return {
        "authenticated": session is not None,
        "bootstrapped": bootstrapped,
        "setup_complete": await manager.setup_complete(),
        "csrf_token": session["csrf_token"] if session is not None else "",
        "user": session["user"] if session is not None else None,
        "expires_at": session["expires_at"] if session is not None else None,
    }


@router.get("/session")
async def get_session(request: Request, response: Response) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    manager = _manager(request)
    session = await manager.get_current(request)
    bootstrapped = await manager.bootstrapped()
    if session is not None:
        manager.set_cookie(response, str(session["sid"]), secure=manager.needs_secure(request))
    elif request.cookies.get(COOKIE_NAME):
        manager.clear_cookie(response)
    return await _session_payload(manager, session=session, bootstrapped=bootstrapped)


@router.post("/auth/bootstrap")
async def bootstrap_admin(
    payload: BootstrapRequest, request: Request, response: Response
) -> dict[str, Any]:
    manager = _manager(request)
    locale = request_locale(request)
    ip = _client_ip(request)
    if manager.login_rate_limited(ip):
        raise HTTPException(
            status_code=429,
            detail=translate(
                "api.session.tooManyAttempts",
                locale=locale,
                default="Too many failed attempts. Try again later.",
            ),
        )
    try:
        user = await manager.create_admin(payload.username, payload.password, locale=locale)
    except BootstrapConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail=translate(
                "api.session.alreadyBootstrapped",
                locale=locale,
                default="Web UI is already bootstrapped",
            ),
        ) from exc
    except ValueError as exc:
        manager.record_login_failure(ip)
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    manager.clear_login_failures(ip)
    sid, _csrf = await manager.create_session(int(user["id"]))
    manager.set_cookie(response, sid, secure=manager.needs_secure(request))
    session = await manager.get_session(sid)
    return await _session_payload(manager, session=session, bootstrapped=True)


@router.post("/auth/login")
async def login(payload: LoginRequest, request: Request, response: Response) -> dict[str, Any]:
    manager = _manager(request)
    locale = request_locale(request)
    ip = _client_ip(request)
    if manager.login_rate_limited(ip):
        raise HTTPException(
            status_code=429,
            detail=translate(
                "api.session.tooManyAttempts",
                locale=locale,
                default="Too many failed attempts. Try again later.",
            ),
        )
    user = await manager.authenticate(payload.username, payload.password)
    if user is None:
        manager.record_login_failure(ip)
        raise HTTPException(
            status_code=401,
            detail=translate(
                "api.session.invalidCredentials",
                locale=locale,
                default="Invalid username or password",
            ),
        )
    manager.clear_login_failures(ip)
    sid, _csrf = await manager.create_session(int(user["id"]))
    manager.set_cookie(response, sid, secure=manager.needs_secure(request))
    session = await manager.get_session(sid)
    return await _session_payload(manager, session=session)


@router.post("/auth/logout")
async def logout(
    request: Request,
    response: Response,
    sid: str = Depends(require_csrf),
) -> dict[str, Any]:
    manager = _manager(request)
    if sid:
        await manager.revoke_session(sid)
    manager.clear_cookie(response)
    return {"ok": True}


@router.post("/auth/password")
async def change_password(
    payload: PasswordChangeRequest,
    request: Request,
    sid: str = Depends(require_csrf),
) -> dict[str, Any]:
    manager = _manager(request)
    locale = request_locale(request)
    session = await require_auth(request)
    user_id = int(session["user_id"])
    raw_user = await manager.repo.get_webui_user(user_id)
    encoded = raw_user.get("password_hash") if raw_user is not None else None
    if not verify_password(payload.current_password, encoded if isinstance(encoded, str) else None):
        raise HTTPException(
            status_code=401,
            detail=translate(
                "api.session.currentPasswordIncorrect",
                locale=locale,
                default="Current password is incorrect",
            ),
        )
    try:
        new_password = validate_password(payload.new_password, locale=locale)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await manager.repo.update_webui_user(user_id, password_hash=hash_password(new_password))
    await manager.repo.delete_webui_sessions_for_user(user_id, exclude_id=sid)
    log.info("audit: user '%s' changed their password", session["user"]["username"])
    return {"ok": True}
