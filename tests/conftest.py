"""Shared test fixtures: settings factory, fake clock, fake notifier, repository."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import aiohttp
import pytest
import pytest_asyncio

from usherr.config import Settings
from usherr.state import Repository


class FakeClock:
    """Deterministic UTC clock for scheduler/service tests."""

    def __init__(self, start: datetime | None = None) -> None:
        self._now = start or datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)

    def now(self) -> datetime:
        return self._now

    def iso(self) -> str:
        return self._now.isoformat(timespec="seconds")

    def advance(
        self,
        *,
        seconds: float = 0,
        minutes: float = 0,
        hours: float = 0,
        days: float = 0,
    ) -> datetime:
        self._now = self._now + timedelta(seconds=seconds, minutes=minutes, hours=hours, days=days)
        return self._now

    def set(self, moment: datetime) -> datetime:
        self._now = moment
        return self._now


class FakeNotifier:
    """In-memory Notifier stub recording DMs, admin messages and hide calls."""

    def __init__(self) -> None:
        self.dms: list[dict[str, Any]] = []
        self.admin_messages: list[str] = []
        self.hidden: list[str] = []
        self.swapped: list[str] = []
        self.roles_granted: list[str] = []
        self.kicked: list[str] = []
        self.kick_reasons: list[str] = []
        self.dm_result = True
        self.hide_result = True
        self.swap_result = True
        self.grant_result = True
        self.kick_result = True
        self.dm_fail_ids: set[str] = set()

    async def send_dm(
        self, discord_id: str, text: str, files: list[Any] | tuple[Any, ...] = ()
    ) -> bool:
        uid = str(discord_id)
        if not self.dm_result or uid in self.dm_fail_ids:
            return False
        self.dms.append({"discord_id": uid, "text": text, "files": list(files)})
        return True

    async def notify_admin(self, text: str) -> None:
        self.admin_messages.append(text)

    async def hide_invite_channel(self, discord_id: str) -> bool:
        uid = str(discord_id)
        if not self.hide_result:
            return False
        self.hidden.append(uid)
        return True

    async def swap_onboarding_roles(self, discord_id: str) -> bool:
        uid = str(discord_id)
        if not self.swap_result:
            return False
        self.swapped.append(uid)
        return True

    async def grant_default_role(self, discord_id: str) -> bool:
        uid = str(discord_id)
        if not self.grant_result:
            return False
        self.roles_granted.append(uid)
        return True

    async def kick_member(self, discord_id: str, reason: str = "") -> bool:
        uid = str(discord_id)
        if not self.kick_result:
            return False
        self.kicked.append(uid)
        self.kick_reasons.append(reason)
        return True


class FakePermissions:
    def __init__(self, manage_guild: bool = False, administrator: bool = False) -> None:
        self.manage_guild = manage_guild
        self.administrator = administrator


class FakeMember:
    """Minimal Discord user/member stand-in for cog tests."""

    def __init__(
        self,
        id: int = 123,
        name: str = "alice",
        display_name: str | None = None,
        roles: tuple[int, ...] | list[Any] = (),
        bot: bool = False,
        in_guild: bool = True,
        guild_id: int | None = 111,
        manage_guild: bool = False,
        administrator: bool = False,
    ) -> None:
        self.id = id
        self.name = name
        self.display_name = display_name if display_name is not None else name
        self.roles = [SimpleNamespace(id=r) if isinstance(r, int) else r for r in roles]
        self.bot = bot
        self.in_guild = in_guild
        self.guild = SimpleNamespace(id=guild_id) if guild_id is not None else None
        self.guild_permissions = FakePermissions(manage_guild, administrator)

    def __str__(self) -> str:
        return self.name


class FakeResponse:
    def __init__(self) -> None:
        self.deferred: list[dict[str, Any]] = []
        self.sent: list[dict[str, Any]] = []

    async def defer(self, *, ephemeral: bool = False, thinking: bool = False) -> None:
        self.deferred.append({"ephemeral": ephemeral, "thinking": thinking})

    async def send_message(
        self, content: str | None = None, *, ephemeral: bool = False, **kwargs: Any
    ) -> None:
        self.sent.append({"content": content, "ephemeral": ephemeral, **kwargs})


class FakeFollowup:
    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []

    async def send(
        self, content: str | None = None, *, ephemeral: bool = False, **kwargs: Any
    ) -> None:
        self.messages.append({"content": content, "ephemeral": ephemeral, **kwargs})


class FakeInteraction:
    """Minimal discord.Interaction stand-in recording defer/followup calls."""

    def __init__(self, user: Any, *, channel_id: int = 111) -> None:
        self.user = user
        self.channel_id = channel_id
        self.response = FakeResponse()
        self.followup = FakeFollowup()


def valid_env(tmp_path: Path) -> dict[str, str]:
    """Return a complete valid environment mapping for load_settings tests."""
    return {
        "DISCORD_TOKEN": "test-discord-token",
        "GUILD_ID": "111111111111111111",
        "INVITES_CHANNEL_ID": "222222222222222222",
        "HIDE_INVITE_CHANNEL": "true",
        "AUTO_INVITE": "true",
        "USER_DEFAULT_DISCORD_ROLE_ID": "333333333333333333",
        "ALLOWED_ROLE_IDS": "444, 555",
        "ADMIN_CHANNEL_ID": "666666666666666666",
        "WIZARR_URL": "http://wizarr.local:5690/",
        "WIZARR_PUBLIC_URL": "https://join.example.test/",
        "WIZARR_API_KEY": "wizarr-api-key",
        "WIZARR_SERVER_IDS": "1, 2",
        "WIZARR_LIBRARY_IDS": "10,20",
        "WIZARR_EXPIRES_DAYS": "7",
        "WIZARR_DURATION": "unlimited",
        "WIZARR_ALLOW_DOWNLOADS": "false",
        "WIZARR_ALLOW_LIVE_TV": "true",
        "JELLYFIN_URL": "http://jellyfin.local:8096/",
        "JELLYFIN_API_KEY": "jellyfin-api-key",
        "SEERR_URL": "http://seerr.local:5055/",
        "SEERR_API_KEY": "seerr-api-key",
        "QUESTORR_URL": "http://questorr.local:3000/",
        "QUESTORR_USERNAME": "questorr-admin",
        "QUESTORR_PASSWORD": "questorr-password",
        "POLL_INTERVAL": "45",
        "DATA_DIR": str(tmp_path / "data"),
        "LOG_LEVEL": "debug",
    }


@pytest.fixture
def base_env(tmp_path: Path) -> dict[str, str]:
    return valid_env(tmp_path)


@pytest.fixture
def make_settings(tmp_path: Path) -> Callable[..., Settings]:
    def _make(**overrides: Any) -> Settings:
        data_dir = tmp_path / "data"
        data_dir.mkdir(parents=True, exist_ok=True)
        values: dict[str, Any] = {
            "discord_token": "test-discord-token",
            "guild_id": 123456789,
            "invites_channel_id": None,
            "hide_invite_channel": True,
            "auto_invite": True,
            "user_default_discord_role_id": None,
            "allowed_role_ids": frozenset(),
            "admin_channel_id": None,
            "self_serve": True,
            "watch_role_ids": frozenset(),
            "wizarr_url": "http://wizarr.test",
            "wizarr_public_url": "https://join.test",
            "wizarr_api_key": "wizarr-test-key",
            "wizarr_server_ids": (1,),
            "wizarr_library_ids": (),
            "wizarr_expires_days": 1,
            "wizarr_duration": "unlimited",
            "wizarr_allow_downloads": False,
            "wizarr_allow_live_tv": False,
            "jellyfin_url": "http://jellyfin.test",
            "jellyfin_api_key": "jellyfin-test-key",
            "seerr_url": "http://seerr.test",
            "seerr_api_key": "seerr-test-key",
            "questorr_url": "http://questorr.test",
            "questorr_username": "questorr-admin",
            "questorr_password": "questorr-secret",
            "poll_interval": 30,
            "data_dir": data_dir,
            "log_level": "INFO",
            "max_duration_days": 365,
            "guestpass_expiry_action": "disable",
            "kick_delete_seerr": True,
            "webhooks_file": data_dir / "webhooks.yaml",
        }
        values.update(overrides)
        if "data_dir" in overrides and "webhooks_file" not in overrides:
            values["webhooks_file"] = Path(values["data_dir"]) / "webhooks.yaml"
        Path(values["data_dir"]).mkdir(parents=True, exist_ok=True)
        return Settings(**values)

    return _make


@pytest.fixture
def settings(make_settings: Callable[..., Settings]) -> Settings:
    return make_settings()


@pytest.fixture
def fake_clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def fake_notifier() -> FakeNotifier:
    return FakeNotifier()


@pytest_asyncio.fixture
async def repository(settings: Settings) -> AsyncIterator[Repository]:
    repo = Repository(settings.state_path)
    await repo.initialize()
    try:
        yield repo
    finally:
        await repo.close()


@pytest_asyncio.fixture
async def aiohttp_session() -> AsyncIterator[aiohttp.ClientSession]:
    async with aiohttp.ClientSession() as session:
        yield session
