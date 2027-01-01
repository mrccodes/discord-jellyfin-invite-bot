"""Jellyfin user and policy API client."""

from __future__ import annotations

from typing import Any

import aiohttp

from ..config import Settings
from .http import ApiError, http_json


class JellyfinClient:
    """Thin client over Jellyfin's user API."""

    def __init__(self, session: aiohttp.ClientSession, settings: Settings) -> None:
        self.session = session
        self.settings = settings

    @property
    def _headers(self) -> dict[str, str]:
        # Jellyfin 10.11+ / 12 rejects the legacy X-Emby-Token header; the
        # MediaBrowser Authorization scheme works on both 10.x and 12.x.
        return {"Authorization": f'MediaBrowser Token="{self.settings.jellyfin_api_key}"'}

    async def find_user(self, username: str) -> dict[str, Any] | None:
        users = await http_json(
            self.session,
            "GET",
            f"{self.settings.jellyfin_url}/Users",
            headers=self._headers,
        )
        if not isinstance(users, list):
            raise ApiError(f"unexpected Jellyfin /Users response: {str(users)[:200]}")
        target = username.casefold()
        for user in users:
            if isinstance(user, dict) and str(user.get("Name") or "").casefold() == target:
                return user
        return None

    async def get_user(self, user_id: str) -> dict[str, Any]:
        data = await http_json(
            self.session,
            "GET",
            f"{self.settings.jellyfin_url}/Users/{user_id}",
            headers=self._headers,
        )
        if not isinstance(data, dict):
            raise ApiError(f"unexpected Jellyfin GET /Users/{user_id} response: {str(data)[:200]}")
        return data

    async def delete_user(self, user_id: str) -> None:
        await http_json(
            self.session,
            "DELETE",
            f"{self.settings.jellyfin_url}/Users/{user_id}",
            headers=self._headers,
        )

    async def get_policy(self, user_id: str) -> dict[str, Any]:
        user = await self.get_user(user_id)
        policy = user.get("Policy")
        if not isinstance(policy, dict):
            raise ApiError(f"Jellyfin user {user_id!r} has no Policy object")
        return policy

    async def update_policy(self, user_id: str, policy: dict[str, Any]) -> None:
        await http_json(
            self.session,
            "POST",
            f"{self.settings.jellyfin_url}/Users/{user_id}/Policy",
            headers=self._headers,
            payload=policy,
        )
