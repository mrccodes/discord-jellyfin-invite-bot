"""Seerr user API client."""

from __future__ import annotations

from typing import Any

import aiohttp

from ..config import Settings
from .http import ApiError, http_json


class SeerrClient:
    """Thin client over Seerr's user API (via the /api/v1 prefix)."""

    def __init__(self, session: aiohttp.ClientSession, settings: Settings) -> None:
        self.session = session
        self.settings = settings

    @property
    def _headers(self) -> dict[str, str]:
        return {"X-Api-Key": self.settings.seerr_api_key}

    async def ensure_user(self, jellyfin_user_id: str, username: str) -> dict[str, Any] | None:
        base = self.settings.seerr_api_url
        data = await http_json(
            self.session,
            "POST",
            f"{base}/user/import-from-jellyfin",
            headers=self._headers,
            payload={"jellyfinUserIds": [jellyfin_user_id]},
        )
        created: list[Any] = []
        if isinstance(data, dict):
            created = data.get("createdUsers") or []
        elif isinstance(data, list):
            created = data
        if created:
            first = created[0]
            return first if isinstance(first, dict) else None

        listing = await http_json(
            self.session, "GET", f"{base}/user?take=1000", headers=self._headers
        )
        users = listing.get("results", []) if isinstance(listing, dict) else (listing or [])
        jid = str(jellyfin_user_id)
        for user in users:
            if isinstance(user, dict) and str(user.get("jellyfinUserId") or "") == jid:
                return user
        target = username.casefold()
        for user in users:
            if not isinstance(user, dict):
                continue
            if (
                str(user.get("username") or "").casefold() == target
                or str(user.get("displayName") or "").casefold() == target
            ):
                return user
        return None

    async def find_user(self, user_id: Any) -> dict[str, Any] | None:
        try:
            data = await http_json(
                self.session,
                "GET",
                f"{self.settings.seerr_api_url}/user/{user_id}",
                headers=self._headers,
            )
        except ApiError as exc:
            if exc.status == 404:
                return None
            raise
        if not isinstance(data, dict):
            raise ApiError(f"unexpected Seerr GET /user/{user_id} response: {str(data)[:200]}")
        return data

    async def delete_user(self, user_id: Any) -> None:
        await http_json(
            self.session,
            "DELETE",
            f"{self.settings.seerr_api_url}/user/{user_id}",
            headers=self._headers,
        )


def match_seerr_users(users: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:
    """Match a Seerr user by numeric id, or exact (case-insensitive) username/displayName/email."""
    q = (query or "").strip().casefold()
    if not q:
        return []
    by_id = [u for u in users if q == str(u.get("id", "")).strip().casefold()]
    if by_id:
        return by_id
    return [
        u
        for u in users
        if any(
            q == str(u.get(field) or "").strip().casefold()
            for field in ("username", "displayName", "email")
        )
    ]
