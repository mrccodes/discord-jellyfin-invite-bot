"""Questorr dashboard API client (cookie/JWT auth)."""

from __future__ import annotations

import json
import logging
from typing import Any

import aiohttp

from ..config import Settings
from .http import ApiError

log = logging.getLogger("usherr.clients.questorr")


class QuestorrClient:
    """Questorr's dashboard API: cookie (JWT) auth, /api/seerr-users, /api/user-mappings."""

    def __init__(self, session: aiohttp.ClientSession, settings: Settings) -> None:
        self.session = session
        self.settings = settings
        self._cookie: str | None = None

    @property
    def _base(self) -> str:
        return self.settings.questorr_url

    @property
    def _timeout(self) -> aiohttp.ClientTimeout:
        return self.settings.http_timeout

    async def _login(self) -> None:
        try:
            async with self.session.post(
                f"{self._base}/api/auth/login",
                json={
                    "username": self.settings.questorr_username,
                    "password": self.settings.questorr_password,
                },
                timeout=self._timeout,
            ) as resp:
                text = await resp.text()
                if resp.status != 200:
                    raise ApiError(
                        f"Questorr login -> HTTP {resp.status}: {text[:200]}",
                        status=resp.status,
                    )
                cookie = resp.cookies.get("auth_token")
                if cookie is None:
                    raise ApiError("Questorr login returned no auth_token cookie")
                self._cookie = cookie.value
                log.info("Questorr: logged in")
        except (TimeoutError, aiohttp.ClientError) as exc:
            raise ApiError(f"Questorr login -> {type(exc).__name__}: {exc}") from exc

    async def _request(
        self,
        method: str,
        path: str,
        *,
        payload: dict[str, Any] | None = None,
    ) -> tuple[int, str]:
        """Perform an authenticated request, re-logging in once on 401/403."""
        for attempt in (0, 1):
            if not self._cookie:
                await self._login()
            try:
                kwargs: dict[str, Any] = {
                    "headers": {"Cookie": f"auth_token={self._cookie}"},
                    "timeout": self._timeout,
                }
                if payload is not None:
                    kwargs["json"] = payload
                async with self.session.request(method, f"{self._base}{path}", **kwargs) as resp:
                    text = await resp.text()
                    if resp.status in (401, 403) and attempt == 0:
                        self._cookie = None
                        continue
                    return resp.status, text
            except (TimeoutError, aiohttp.ClientError) as exc:
                raise ApiError(f"Questorr {method} {path} -> {type(exc).__name__}: {exc}") from exc
        raise ApiError("Questorr request failed: still unauthorized after re-login")

    async def _get(self, path: str) -> Any:
        status, text = await self._request("GET", path)
        if status != 200:
            raise ApiError(
                f"Questorr GET {path} -> HTTP {status}: {text[:300]}",
                status=status,
            )
        if not text.strip():
            return None
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise ApiError(f"Questorr GET {path} -> non-JSON response") from exc

    async def seerr_users(self) -> list[dict[str, Any]]:
        data = await self._get("/api/seerr-users")
        if not isinstance(data, dict) or not data.get("success"):
            raise ApiError(f"Questorr /api/seerr-users -> unexpected response: {str(data)[:200]}")
        users = data.get("users") or []
        if not isinstance(users, list):
            raise ApiError("Questorr /api/seerr-users -> 'users' is not a list")
        return users

    async def upsert_mapping(self, mapping: dict[str, Any]) -> None:
        status, text = await self._request("POST", "/api/user-mappings", payload=mapping)
        if status != 200:
            raise ApiError(
                f"Questorr POST /api/user-mappings -> HTTP {status}: {text[:300]}",
                status=status,
            )
        try:
            body = json.loads(text) if text.strip() else {}
        except json.JSONDecodeError:
            body = {}
        if not isinstance(body, dict) or not body.get("success"):
            raise ApiError(f"Questorr rejected mapping: {text[:300]}")

    async def delete_mapping(self, discord_user_id: str) -> None:
        path = f"/api/user-mappings/{discord_user_id}"
        status, text = await self._request("DELETE", path)
        if status in (200, 204):
            if text.strip():
                try:
                    body = json.loads(text)
                except json.JSONDecodeError:
                    body = None
                if isinstance(body, dict) and body.get("success") is False:
                    raise ApiError(f"Questorr rejected mapping deletion: {text[:300]}")
            return
        raise ApiError(
            f"Questorr DELETE {path} -> HTTP {status}: {text[:300]}",
            status=status,
        )
