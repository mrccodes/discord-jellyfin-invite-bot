"""Wizarr invitation and user API client."""

from __future__ import annotations

import re
from typing import Any

import aiohttp

from ..config import Settings
from .http import ApiError, http_json

_USED_BY_OBJ_RE = re.compile(r"^<User (\d+)>$")


def _target_identity(target: Any) -> tuple[Any, str, str]:
    """Extract (id, username, display_name) from a TargetUser or discord.User-like object."""
    uid = getattr(target, "id", None)
    if uid is None:
        uid = getattr(target, "discord_id", None)
    name = getattr(target, "name", None)
    if not name:
        name = getattr(target, "username", "") or ""
    display_name = getattr(target, "display_name", "") or name
    return uid, str(name), str(display_name)


class WizarrClient:
    """Thin client over Wizarr's REST API."""

    def __init__(self, session: aiohttp.ClientSession, settings: Settings) -> None:
        self.session = session
        self.settings = settings

    @property
    def _headers(self) -> dict[str, str]:
        return {"X-API-Key": self.settings.wizarr_api_key}

    async def create_invitation(
        self,
        target: Any,
        *,
        expires_in_days: int | None = None,
        duration: str | None = None,
        label: str | None = None,
    ) -> dict[str, Any]:
        uid, name, display_name = _target_identity(target)
        expires = self.settings.wizarr_expires_days if expires_in_days is None else expires_in_days
        invite_duration = self.settings.wizarr_duration if duration is None else duration
        invite_label = (label if label is not None else f"discord:{uid} ({name})")[:100]
        payload: dict[str, Any] = {
            "server_ids": list(self.settings.wizarr_server_ids),
            "expires_in_days": expires,
            "duration": invite_duration,
            "unlimited": False,
            "label": invite_label,
            "guest_name": (display_name or name)[:100],
            "allow_downloads": self.settings.wizarr_allow_downloads,
            "allow_live_tv": self.settings.wizarr_allow_live_tv,
        }
        if self.settings.wizarr_library_ids:
            payload["library_ids"] = list(self.settings.wizarr_library_ids)
        data = await http_json(
            self.session,
            "POST",
            f"{self.settings.wizarr_url}/api/invitations",
            headers=self._headers,
            payload=payload,
        )
        inv = data.get("invitation", data) if isinstance(data, dict) else data
        if not isinstance(inv, dict) or not (inv.get("url") or inv.get("code")):
            raise ApiError(f"unexpected Wizarr create response: {str(data)[:300]}")
        return inv

    async def list_invitations(self) -> list[dict[str, Any]]:
        data = await http_json(
            self.session,
            "GET",
            f"{self.settings.wizarr_url}/api/invitations",
            headers=self._headers,
        )
        invitations = data.get("invitations") if isinstance(data, dict) else data
        return list(invitations or [])

    async def delete_invitation(self, invitation_id: Any) -> None:
        if invitation_id is None:
            return
        await http_json(
            self.session,
            "DELETE",
            f"{self.settings.wizarr_url}/api/invitations/{invitation_id}",
            headers=self._headers,
        )

    async def delete_user(self, user_id: Any) -> None:
        await http_json(
            self.session,
            "DELETE",
            f"{self.settings.wizarr_url}/api/users/{user_id}",
            headers=self._headers,
        )

    async def update_user_expiry(self, wizarr_user_id: Any, expires_iso: str) -> None:
        await http_json(
            self.session,
            "PUT",
            f"{self.settings.wizarr_url}/api/users/{wizarr_user_id}/update-expiry",
            headers=self._headers,
            payload={"expires": expires_iso},
        )

    def full_invite_url(self, inv: dict[str, Any]) -> str:
        url = inv.get("url") or (f"/j/{inv['code']}" if inv.get("code") else "")
        if not url:
            raise ApiError(f"invitation has neither url nor code: {inv}")
        if url.startswith(("http://", "https://")):
            return url
        if not url.startswith("/"):
            url = "/" + url
        return self.settings.wizarr_public_url + url

    async def resolve_used_by(self, used_by: str) -> str:
        raw = (used_by or "").strip()
        match = _USED_BY_OBJ_RE.match(raw)
        if not match:
            return raw
        user_id = int(match.group(1))
        data = await http_json(
            self.session,
            "GET",
            f"{self.settings.wizarr_url}/api/users",
            headers=self._headers,
        )
        users = data.get("users") if isinstance(data, dict) else data
        for user in users or []:
            if (
                isinstance(user, dict)
                and str(user.get("id")) == str(user_id)
                and user.get("username")
            ):
                return str(user["username"])
        raise ApiError(
            f"Wizarr used_by points at <User {user_id}> but GET /api/users has no such user"
        )
