"""Web UI user management endpoints (admin/``users:manage`` only)."""

from __future__ import annotations

import logging
import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from ...i18n import translate
from ..auth import (
    ALL_PERMISSIONS,
    PERMISSION_PRESETS,
    PERMISSION_SECURITY_MANAGE,
    PERMISSION_SECURITY_REVEAL,
    PERMISSION_SETTINGS_READ,
    PERMISSION_SETTINGS_WRITE,
    PERMISSION_SETUP_MANAGE,
    PERMISSION_USERS_MANAGE,
    PERMISSION_WEBHOOKS_READ,
    PERMISSION_WEBHOOKS_WRITE,
    hash_password,
    public_user,
    require_csrf,
    require_permission,
    validate_password,
    validate_username,
)
from ..schemas import UserCreateRequest, UserUpdateRequest
from . import get_runtime, request_locale

log = logging.getLogger("usherr.webui.users")

router = APIRouter(tags=["users"])

_dep_users_manage = Depends(require_permission(PERMISSION_USERS_MANAGE))


def _validate_permissions(values: list[str], locale: str = "en") -> list[str]:
    out: list[str] = []
    for raw in values:
        permission = str(raw)
        if permission not in ALL_PERMISSIONS:
            raise HTTPException(
                status_code=422,
                detail=translate(
                    "api.users.unknownPermission",
                    locale=locale,
                    default="Unknown permission: {{permission}}",
                    permission=permission,
                ),
            )
        if permission not in out:
            out.append(permission)
    return out


def _resolve_permissions(
    permissions: list[str], preset: str | None, locale: str = "en"
) -> list[str]:
    if preset is not None:
        key = str(preset).strip().lower()
        if key not in PERMISSION_PRESETS:
            raise HTTPException(
                status_code=422,
                detail=translate(
                    "api.users.unknownPreset",
                    locale=locale,
                    default="Unknown preset: {{preset}}",
                    preset=preset,
                ),
            )
        if key == "custom":
            return _validate_permissions(permissions, locale)
        return list(PERMISSION_PRESETS[key])
    return _validate_permissions(permissions, locale)


_NON_GRANTABLE_BY_MANAGERS = frozenset({PERMISSION_USERS_MANAGE, PERMISSION_SECURITY_MANAGE})


async def _active_admin_count(repo: Any) -> int:
    users = await repo.list_webui_users()
    return sum(1 for user in users if user.get("is_admin") and not user.get("disabled"))


def _require_admin_target(
    caller: dict[str, Any], target: dict[str, Any], locale: str = "en"
) -> None:
    if target.get("is_admin") and not caller.get("is_admin"):
        raise HTTPException(
            status_code=403,
            detail=translate(
                "api.users.adminOnlyTarget",
                locale=locale,
                default="Only administrators can modify administrator accounts",
            ),
        )


def _ensure_grantable(caller: dict[str, Any], permissions: list[str], locale: str = "en") -> None:
    if caller.get("is_admin"):
        return
    held = set(caller.get("permissions") or [])
    for permission in permissions:
        if permission in _NON_GRANTABLE_BY_MANAGERS or permission not in held:
            raise HTTPException(
                status_code=403,
                detail=translate(
                    "api.users.cannotGrant",
                    locale=locale,
                    default="You cannot grant permission: {{permission}}",
                    permission=permission,
                ),
            )


@router.get("/users")
async def list_users(
    request: Request,
    _session: dict[str, Any] = _dep_users_manage,
) -> list[dict[str, Any]]:
    runtime = get_runtime(request)
    users = await runtime.repo.list_webui_users()
    return [public_user(user) for user in users]


@router.post("/users", status_code=201)
async def create_user(
    payload: UserCreateRequest,
    request: Request,
    session: dict[str, Any] = _dep_users_manage,
    _sid: str = Depends(require_csrf),
) -> dict[str, Any]:
    runtime = get_runtime(request)
    locale = request_locale(request)
    repo = runtime.repo
    try:
        username = validate_username(payload.username, locale=locale)
        password = validate_password(payload.password, locale=locale)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    permissions = _resolve_permissions(payload.permissions, payload.preset, locale)
    _ensure_grantable(session["user"], permissions, locale)
    existing = await repo.get_webui_user_by_username(username)
    username_exists = translate(
        "api.users.usernameExists",
        locale=locale,
        default="Username already exists",
    )
    if existing is not None:
        raise HTTPException(status_code=409, detail=username_exists)
    try:
        row = await repo.create_webui_user(
            username, hash_password(password), permissions, is_admin=False
        )
    except sqlite3.IntegrityError as exc:
        raise HTTPException(status_code=409, detail=username_exists) from exc
    log.info("audit: created Web UI user '%s'", username)
    return public_user(row)


@router.put("/users/{user_id}")
async def update_user(
    user_id: int,
    payload: UserUpdateRequest,
    request: Request,
    session: dict[str, Any] = _dep_users_manage,
    _sid: str = Depends(require_csrf),
) -> dict[str, Any]:
    runtime = get_runtime(request)
    locale = request_locale(request)
    repo = runtime.repo
    target = await repo.get_webui_user(user_id)
    if target is None:
        raise HTTPException(
            status_code=404,
            detail=translate("api.users.notFound", locale=locale, default="user not found"),
        )
    _require_admin_target(session["user"], target, locale)

    fields: dict[str, Any] = {}
    if payload.permissions is not None:
        permissions = _validate_permissions(payload.permissions, locale)
        _ensure_grantable(session["user"], permissions, locale)
        fields["permissions"] = permissions
    if payload.disabled is not None:
        if (
            payload.disabled
            and target.get("is_admin")
            and not target.get("disabled")
            and await _active_admin_count(repo) <= 1
        ):
            raise HTTPException(
                status_code=409,
                detail=translate(
                    "api.users.cannotDisableLastAdmin",
                    locale=locale,
                    default="Cannot disable the last active admin",
                ),
            )
        fields["disabled"] = payload.disabled
    password_changed = False
    if payload.password is not None:
        try:
            new_password = validate_password(payload.password, locale=locale)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        fields["password_hash"] = hash_password(new_password)
        password_changed = True

    updated = await repo.update_webui_user(user_id, **fields)
    if updated is None:
        raise HTTPException(
            status_code=404,
            detail=translate("api.users.notFound", locale=locale, default="user not found"),
        )
    if password_changed or payload.disabled is True:
        if int(user_id) == int(session["user_id"]):
            await repo.delete_webui_sessions_for_user(user_id, exclude_id=str(session["sid"]))
        else:
            await repo.delete_webui_sessions_for_user(user_id)
    if fields:
        log.info("audit: updated Web UI user '%s'", updated["username"])
    return public_user(updated)


@router.delete("/users/{user_id}")
async def delete_user(
    user_id: int,
    request: Request,
    session: dict[str, Any] = _dep_users_manage,
    _sid: str = Depends(require_csrf),
) -> dict[str, Any]:
    runtime = get_runtime(request)
    locale = request_locale(request)
    repo = runtime.repo
    target = await repo.get_webui_user(user_id)
    if target is None:
        raise HTTPException(
            status_code=404,
            detail=translate("api.users.notFound", locale=locale, default="user not found"),
        )
    _require_admin_target(session["user"], target, locale)
    if (
        target.get("is_admin")
        and not target.get("disabled")
        and await _active_admin_count(repo) <= 1
    ):
        raise HTTPException(
            status_code=409,
            detail=translate(
                "api.users.cannotDeleteLastAdmin",
                locale=locale,
                default="Cannot delete the last admin",
            ),
        )
    await repo.delete_webui_sessions_for_user(user_id)
    deleted = await repo.delete_webui_user(user_id)
    if not deleted:
        raise HTTPException(
            status_code=404,
            detail=translate("api.users.notFound", locale=locale, default="user not found"),
        )
    log.info("audit: deleted Web UI user '%s'", target["username"])
    return {"ok": True, "id": user_id}


__all__ = [
    "ALL_PERMISSIONS",
    "PERMISSION_PRESETS",
    "PERMISSION_SECURITY_MANAGE",
    "PERMISSION_SECURITY_REVEAL",
    "PERMISSION_SETTINGS_READ",
    "PERMISSION_SETTINGS_WRITE",
    "PERMISSION_SETUP_MANAGE",
    "PERMISSION_USERS_MANAGE",
    "PERMISSION_WEBHOOKS_READ",
    "PERMISSION_WEBHOOKS_WRITE",
    "router",
]
