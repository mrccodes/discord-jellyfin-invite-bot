"""Session, CSRF and optional passcode endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from ..auth import SessionManager, require_csrf
from ..schemas import PasscodeRequest
from . import get_runtime

router = APIRouter(tags=["session"])


def _manager(request: Request) -> SessionManager:
    runtime = get_runtime(request)
    manager: SessionManager = runtime.session_manager
    return manager


async def _session_payload(
    manager: SessionManager, sid: str, exp: int, *, authenticated: bool
) -> dict[str, Any]:
    return {
        "authenticated": authenticated,
        "csrf_token": manager.csrf_token(sid),
        "setup_complete": await manager.setup_complete(),
        "expires_at": manager.expires_at(exp),
    }


@router.get("/session")
async def get_session(request: Request, response: Response) -> dict[str, Any]:
    manager = _manager(request)
    resolved = await manager.resolve_session(request, response)
    return {
        "authenticated": resolved["authenticated"],
        "csrf_token": resolved["csrf_token"],
        "setup_complete": resolved["setup_complete"],
        "expires_at": resolved["expires_at"],
    }


@router.post("/session/passcode")
async def set_or_verify_passcode(
    payload: PasscodeRequest, request: Request, response: Response
) -> dict[str, Any]:
    manager = _manager(request)
    passcode = payload.passcode
    token = manager.get_session_token(request)
    sid: str | None = str(token["sid"]) if token else None
    passcode_set = await manager.is_passcode_set()
    provided_csrf = request.headers.get("X-CSRF-Token")

    if not passcode_set:
        if sid is None:
            raise HTTPException(status_code=401, detail="No session")
        if not manager.check_csrf(sid, provided_csrf):
            raise HTTPException(status_code=403, detail="Invalid CSRF token")
        if not passcode or not passcode.strip():
            raise HTTPException(status_code=422, detail="Passcode must not be empty")
        await manager.set_passcode(passcode)
        await manager.mark_authenticated(sid)
        exp = manager.set_cookie(response, sid)
        return await _session_payload(manager, sid, exp, authenticated=True)

    if sid is not None and await manager.is_authenticated_sid(sid):
        if not manager.check_csrf(sid, provided_csrf):
            raise HTTPException(status_code=403, detail="Invalid CSRF token")
        if not passcode or not passcode.strip():
            raise HTTPException(status_code=422, detail="Passcode must not be empty")
        await manager.set_passcode(passcode)
        await manager.mark_authenticated(sid)
        exp = manager.set_cookie(response, sid)
        return await _session_payload(manager, sid, exp, authenticated=True)

    # Locked session: verify the supplied passcode and rotate the session id.
    if not await manager.verify_passcode(passcode):
        raise HTTPException(status_code=401, detail="Invalid passcode")
    new_sid = manager.new_session_id()
    await manager.mark_authenticated(new_sid)
    exp = manager.set_cookie(response, new_sid)
    return await _session_payload(manager, new_sid, exp, authenticated=True)


@router.post("/session/logout")
async def logout(
    request: Request,
    response: Response,
    sid: str = Depends(require_csrf),
) -> dict[str, Any]:
    manager = _manager(request)
    if sid:
        await manager.unmark_authenticated(sid)
    manager.clear_cookie(response)
    return {"ok": True}
