#!/usr/bin/env python3
"""
discord-invite-bot

/invite (in #invites) -> creates a single-use Wizarr invitation and DMs the link.
New guild members are also auto-invited on join when AUTO_INVITE is enabled
(requires the privileged Server Members Intent in the Discord Developer Portal).

When the invitation is used, a background poll notices and completes the chain:
  1. Wizarr invitation `used_by` -> Jellyfin username
  2. Jellyfin GET /Users        -> Jellyfin user id
  3. Seerr POST /api/v1/user/import-from-jellyfin -> Seerr user (created or looked up)
  4. Questorr POST /api/user-mappings -> Discord user <-> Seerr user mapping

State lives in $DATA_DIR/state.json (one record per Discord user).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks

log = logging.getLogger("invite-bot")

# --------------------------------------------------------------------------
# config (env vars)
# --------------------------------------------------------------------------


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def _env_int(name: str, default: str = "0") -> int:
    raw = _env(name, default)
    try:
        return int(raw)
    except ValueError:
        raise SystemExit(f"env {name} must be an integer, got {raw!r}")


def _env_ints(name: str) -> list[int]:
    out: list[int] = []
    for part in _env(name).split(","):
        part = part.strip()
        if not part:
            continue
        try:
            out.append(int(part))
        except ValueError:
            raise SystemExit(f"env {name} must be comma-separated integers, got {part!r}")
    return out


def _env_bool(name: str, default: bool = False) -> bool:
    raw = _env(name).lower()
    if not raw:
        return default
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    raise SystemExit(f"env {name} must be a boolean, got {raw!r}")


DISCORD_TOKEN = _env("DISCORD_TOKEN")
GUILD_ID = _env_int("GUILD_ID") or None
INVITES_CHANNEL_ID = _env_int("INVITES_CHANNEL_ID") or None
ALLOWED_ROLE_IDS = set(_env_ints("ALLOWED_ROLE_IDS"))
ADMIN_CHANNEL_ID = _env_int("ADMIN_CHANNEL_ID") or None
# hide INVITES_CHANNEL_ID from a member once their invite is mapped
HIDE_INVITE_CHANNEL = _env_bool("HIDE_INVITE_CHANNEL", True)
# DM an invite automatically when a new member joins the guild
# (requires the privileged Server Members Intent in the Discord Developer Portal)
AUTO_INVITE = _env_bool("AUTO_INVITE", True)
# optional: Discord role id to give every new member on join (e.g. a "Viewer" role
# placed below the bot's role). Requires Manage Roles + Server Members Intent.
USER_DEFAULT_DISCORD_ROLE_ID = _env_int("USER_DEFAULT_DISCORD_ROLE_ID") or None

WIZARR_URL = _env("WIZARR_URL").rstrip("/")
WIZARR_PUBLIC_URL = _env("WIZARR_PUBLIC_URL").rstrip("/")
WIZARR_API_KEY = _env("WIZARR_API_KEY")
WIZARR_SERVER_IDS = _env_ints("WIZARR_SERVER_IDS")
WIZARR_LIBRARY_IDS = _env_ints("WIZARR_LIBRARY_IDS")
_raw_exp = _env("WIZARR_EXPIRES_DAYS", "1").lower()
if _raw_exp in ("", "none", "null"):
    WIZARR_EXPIRES_DAYS: Optional[int] = None
else:
    WIZARR_EXPIRES_DAYS = _env_int("WIZARR_EXPIRES_DAYS", "1")
    if WIZARR_EXPIRES_DAYS not in (1, 7, 30):
        raise SystemExit("WIZARR_EXPIRES_DAYS must be 1, 7, 30 or null")
WIZARR_DURATION = _env("WIZARR_DURATION", "unlimited")
WIZARR_ALLOW_DOWNLOADS = _env_bool("WIZARR_ALLOW_DOWNLOADS", False)
WIZARR_ALLOW_LIVE_TV = _env_bool("WIZARR_ALLOW_LIVE_TV", False)

JELLYFIN_URL = _env("JELLYFIN_URL").rstrip("/")
JELLYFIN_API_KEY = _env("JELLYFIN_API_KEY")

SEERR_URL = _env("SEERR_URL").rstrip("/")
SEERR_API_URL = f"{SEERR_URL}/api/v1" if SEERR_URL else ""
SEERR_API_KEY = _env("SEERR_API_KEY")

QUESTORR_URL = _env("QUESTORR_URL").rstrip("/")
QUESTORR_USERNAME = _env("QUESTORR_USERNAME")
QUESTORR_PASSWORD = _env("QUESTORR_PASSWORD")

POLL_INTERVAL = max(10, _env_int("POLL_INTERVAL", "30"))
DATA_DIR = _env("DATA_DIR", "/data")
STATE_PATH = os.path.join(DATA_DIR, "state.json")
HTTP_TIMEOUT = aiohttp.ClientTimeout(total=20)

_REQUIRED = {
    "DISCORD_TOKEN": DISCORD_TOKEN,
    "WIZARR_URL": WIZARR_URL,
    "WIZARR_PUBLIC_URL": WIZARR_PUBLIC_URL,
    "WIZARR_API_KEY": WIZARR_API_KEY,
    "WIZARR_SERVER_IDS": WIZARR_SERVER_IDS,
    "JELLYFIN_URL": JELLYFIN_URL,
    "JELLYFIN_API_KEY": JELLYFIN_API_KEY,
    "SEERR_URL": SEERR_URL,
    "SEERR_API_KEY": SEERR_API_KEY,
    "QUESTORR_URL": QUESTORR_URL,
    "QUESTORR_USERNAME": QUESTORR_USERNAME,
    "QUESTORR_PASSWORD": QUESTORR_PASSWORD,
}

# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class ApiError(RuntimeError):
    pass


class DmFailed(RuntimeError):
    """The user could not be DM'd (DMs closed / blocked)."""


async def http_json(
    session: aiohttp.ClientSession,
    method: str,
    url: str,
    *,
    headers: Optional[dict[str, str]] = None,
    payload: Optional[dict[str, Any]] = None,
) -> Any:
    try:
        async with session.request(
            method, url, headers=headers, json=payload, timeout=HTTP_TIMEOUT
        ) as resp:
            text = await resp.text()
            if resp.status >= 400:
                raise ApiError(f"{method} {url} -> HTTP {resp.status}: {text[:300]}")
            if not text.strip():
                return None
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return text
    except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
        raise ApiError(f"{method} {url} -> {type(exc).__name__}: {exc}") from exc


class State:
    """Tiny JSON-file state store: {invites: {discord_user_id: record}}."""

    def __init__(self, path: str) -> None:
        self.path = Path(path)
        self.invites: dict[str, dict] = {}
        if self.path.exists():
            try:
                self.invites = json.loads(self.path.read_text("utf-8")).get("invites", {})
            except Exception:
                log.exception("could not read %s, starting fresh", path)
                self.invites = {}

    async def save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"invites": self.invites}, indent=2), "utf-8")
        os.replace(tmp, self.path)


# --------------------------------------------------------------------------
# Wizarr / Jellyfin / Seerr
# --------------------------------------------------------------------------


def full_invite_url(inv: dict) -> str:
    url = inv.get("url") or (f"/j/{inv['code']}" if inv.get("code") else "")
    if not url:
        raise ApiError(f"invitation has neither url nor code: {inv}")
    if url.startswith(("http://", "https://")):
        return url
    if not url.startswith("/"):
        url = "/" + url
    return WIZARR_PUBLIC_URL + url


async def wizarr_create_invite(session: aiohttp.ClientSession, user: discord.abc.User) -> dict:
    payload: dict[str, Any] = {
        "server_ids": WIZARR_SERVER_IDS,
        "expires_in_days": WIZARR_EXPIRES_DAYS,
        "duration": WIZARR_DURATION,
        "unlimited": False,
        "label": f"discord:{user.id} ({user.name})"[:100],
        "guest_name": (user.display_name or user.name)[:100],
        "allow_downloads": WIZARR_ALLOW_DOWNLOADS,
        "allow_live_tv": WIZARR_ALLOW_LIVE_TV,
    }
    if WIZARR_LIBRARY_IDS:
        payload["library_ids"] = WIZARR_LIBRARY_IDS
    data = await http_json(
        session,
        "POST",
        f"{WIZARR_URL}/api/invitations",
        headers={"X-API-Key": WIZARR_API_KEY},
        payload=payload,
    )
    inv = data.get("invitation", data) if isinstance(data, dict) else data
    if not isinstance(inv, dict) or not (inv.get("url") or inv.get("code")):
        raise ApiError(f"unexpected Wizarr create response: {str(data)[:300]}")
    return inv


async def wizarr_list_invitations(session: aiohttp.ClientSession) -> list[dict]:
    data = await http_json(
        session, "GET", f"{WIZARR_URL}/api/invitations", headers={"X-API-Key": WIZARR_API_KEY}
    )
    if isinstance(data, dict):
        return data.get("invitations") or []
    return data or []


_USED_BY_OBJ_RE = re.compile(r"^<User (\d+)>$")


async def wizarr_resolve_used_by(session: aiohttp.ClientSession, used_by: str) -> str:
    """Return the Jellyfin username for a Wizarr invitation's `used_by` value.

    Wizarr's API currently serialises `used_by` as the string form of its ORM User
    object (e.g. "<User 6>") instead of the username; resolve that id through
    GET /api/users. A plain username is returned unchanged.
    """
    raw = (used_by or "").strip()
    match = _USED_BY_OBJ_RE.match(raw)
    if not match:
        return raw
    user_id = int(match.group(1))
    data = await http_json(
        session, "GET", f"{WIZARR_URL}/api/users", headers={"X-API-Key": WIZARR_API_KEY}
    )
    users = data.get("users") if isinstance(data, dict) else data
    for user in users or []:
        if user.get("id") == user_id and user.get("username"):
            return str(user["username"])
    raise ApiError(
        f"Wizarr used_by points at <User {user_id}> but GET /api/users has no such user"
    )


async def wizarr_delete_invitation(session: aiohttp.ClientSession, invitation_id: Any) -> None:
    if invitation_id is None:
        return
    await http_json(
        session,
        "DELETE",
        f"{WIZARR_URL}/api/invitations/{invitation_id}",
        headers={"X-API-Key": WIZARR_API_KEY},
    )


async def jellyfin_find_user(session: aiohttp.ClientSession, username: str) -> Optional[dict]:
    # Jellyfin 10.11+ / 12 rejects the legacy X-Emby-Token header (401); the
    # MediaBrowser Authorization scheme works on both 10.x and 12.x.
    users = await http_json(
        session,
        "GET",
        f"{JELLYFIN_URL}/Users",
        headers={"Authorization": f'MediaBrowser Token="{JELLYFIN_API_KEY}"'},
    )
    if not isinstance(users, list):
        raise ApiError(f"unexpected Jellyfin /Users response: {str(users)[:200]}")
    target = username.casefold()
    for user in users:
        if str(user.get("Name") or "").casefold() == target:
            return user
    return None


async def seerr_ensure_user(
    session: aiohttp.ClientSession, jellyfin_user_id: str, username: str
) -> Optional[dict]:
    headers = {"X-Api-Key": SEERR_API_KEY}
    data = await http_json(
        session,
        "POST",
        f"{SEERR_API_URL}/user/import-from-jellyfin",
        headers=headers,
        payload={"jellyfinUserIds": [jellyfin_user_id]},
    )
    created: list = []
    if isinstance(data, dict):
        created = data.get("createdUsers") or []
    elif isinstance(data, list):
        created = data
    if created:
        return created[0]

    # Already imported earlier: look the Seerr user up.
    listing = await http_json(session, "GET", f"{SEERR_API_URL}/user?take=1000", headers=headers)
    users = listing.get("results", []) if isinstance(listing, dict) else (listing or [])
    jid = str(jellyfin_user_id)
    for user in users:
        if str(user.get("jellyfinUserId") or "") == jid:
            return user
    target = username.casefold()
    for user in users:
        if (
            str(user.get("username") or "").casefold() == target
            or str(user.get("displayName") or "").casefold() == target
        ):
            return user
    return None


def match_seerr_users(users: list[dict], query: str) -> list[dict]:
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


class QuestorrClient:
    """Questorr's dashboard API: cookie (JWT) auth, /api/seerr-users, /api/user-mappings."""

    def __init__(self, session: aiohttp.ClientSession) -> None:
        self.session = session
        self._cookie: Optional[str] = None

    async def _login(self) -> None:
        try:
            async with self.session.post(
                f"{QUESTORR_URL}/api/auth/login",
                json={"username": QUESTORR_USERNAME, "password": QUESTORR_PASSWORD},
                timeout=HTTP_TIMEOUT,
            ) as resp:
                text = await resp.text()
                if resp.status != 200:
                    raise ApiError(f"Questorr login -> HTTP {resp.status}: {text[:200]}")
                cookie = resp.cookies.get("auth_token")
                if cookie is None:
                    raise ApiError("Questorr login returned no auth_token cookie")
                self._cookie = cookie.value
                log.info("Questorr: logged in")
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise ApiError(f"Questorr login -> {type(exc).__name__}: {exc}") from exc

    async def _get(self, path: str) -> Any:
        for attempt in (0, 1):
            if not self._cookie:
                await self._login()
            try:
                async with self.session.get(
                    f"{QUESTORR_URL}{path}",
                    headers={"Cookie": f"auth_token={self._cookie}"},
                    timeout=HTTP_TIMEOUT,
                ) as resp:
                    text = await resp.text()
                    if resp.status in (401, 403) and attempt == 0:
                        self._cookie = None
                        continue
                    if resp.status != 200:
                        raise ApiError(f"Questorr GET {path} -> HTTP {resp.status}: {text[:300]}")
                    try:
                        return json.loads(text) if text.strip() else None
                    except json.JSONDecodeError:
                        raise ApiError(f"Questorr GET {path} -> non-JSON response")
            except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                raise ApiError(f"Questorr GET {path} -> {type(exc).__name__}: {exc}") from exc
        raise ApiError("Questorr request failed: still unauthorized after re-login")

    async def seerr_users(self) -> list[dict]:
        data = await self._get("/api/seerr-users")
        if not isinstance(data, dict) or not data.get("success"):
            raise ApiError(f"Questorr /api/seerr-users -> unexpected response: {str(data)[:200]}")
        users = data.get("users") or []
        if not isinstance(users, list):
            raise ApiError("Questorr /api/seerr-users -> 'users' is not a list")
        return users

    async def upsert_mapping(self, mapping: dict) -> None:
        for attempt in (0, 1):
            if not self._cookie:
                await self._login()
            try:
                async with self.session.post(
                    f"{QUESTORR_URL}/api/user-mappings",
                    json=mapping,
                    headers={"Cookie": f"auth_token={self._cookie}"},
                    timeout=HTTP_TIMEOUT,
                ) as resp:
                    text = await resp.text()
                    if resp.status in (401, 403) and attempt == 0:
                        self._cookie = None  # token expired/revoked -> re-login once
                        continue
                    if resp.status != 200:
                        raise ApiError(
                            f"Questorr POST /api/user-mappings -> HTTP {resp.status}: {text[:300]}"
                        )
                    try:
                        body = json.loads(text) if text.strip() else {}
                    except json.JSONDecodeError:
                        body = {}
                    if not body.get("success"):
                        raise ApiError(f"Questorr rejected mapping: {text[:300]}")
                    return
            except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                raise ApiError(
                    f"Questorr POST /api/user-mappings -> {type(exc).__name__}: {exc}"
                ) from exc
        raise ApiError("Questorr mapping failed: still unauthorized after re-login")


# --------------------------------------------------------------------------
# bot
# --------------------------------------------------------------------------


def invite_dm_text(user: discord.abc.User, url: str) -> str:
    if WIZARR_EXPIRES_DAYS:
        expiry = f"This link is single-use and expires in {WIZARR_EXPIRES_DAYS} day(s)."
    else:
        expiry = "This link is single-use."
    return (
        f"Hi {user.display_name}! Here is your personal invite link:\n\n{url}\n\n"
        f"{expiry} Open it to create your media server account — the wizard walks you "
        f"through the rest (apps, requests, Discord)."
    )


class InviteBot(commands.Bot):
    def __init__(self) -> None:
        intents = discord.Intents(
            guilds=True, members=bool(AUTO_INVITE or USER_DEFAULT_DISCORD_ROLE_ID)
        )
        super().__init__(
            command_prefix="!",
            intents=intents,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        self.session: Optional[aiohttp.ClientSession] = None
        self.state: Optional[State] = None
        self.questorr: Optional[QuestorrClient] = None

    async def setup_hook(self) -> None:
        Path(DATA_DIR).mkdir(parents=True, exist_ok=True)
        self.session = aiohttp.ClientSession()
        self.state = State(STATE_PATH)
        self.questorr = QuestorrClient(self.session)
        await self.add_cog(InviteCog(self))

        if GUILD_ID:
            guild = discord.Object(id=GUILD_ID)
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
            log.info("slash commands synced to guild %s", GUILD_ID)
        else:
            await self.tree.sync()
            log.info("slash commands synced globally (may take up to an hour)")

    async def on_ready(self) -> None:
        log.info("logged in as %s (id=%s)", self.user, self.user.id if self.user else "?")

    async def close(self) -> None:
        try:
            await super().close()
        finally:
            if self.session is not None:
                await self.session.close()


class InviteCog(commands.Cog):
    def __init__(self, bot: InviteBot) -> None:
        self.bot = bot

    async def cog_load(self) -> None:
        self._hide_backfilled = False
        self.poll_invitations.start()

    async def cog_unload(self) -> None:
        self.poll_invitations.cancel()

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        """Retry hiding the invites channel for already-mapped users (once per process).

        Covers records mapped before INVITES_CHANNEL_ID / HIDE_INVITE_CHANNEL were set,
        or mappings that succeeded while the bot lacked Manage Channels."""
        if self._hide_backfilled or not HIDE_INVITE_CHANNEL or not INVITES_CHANNEL_ID:
            return
        self._hide_backfilled = True
        assert self.bot.state
        changed = False
        for rec in self.bot.state.invites.values():
            if rec.get("status") == "mapped" and rec.get("channel_hidden") is not True:
                await self._hide_invite_channel(rec)
                changed = True
        if changed:
            await self.bot.state.save()

    # ---- notifications ----

    async def notify_admin(self, text: str) -> None:
        if not ADMIN_CHANNEL_ID:
            return
        try:
            channel = self.bot.get_channel(ADMIN_CHANNEL_ID) or await self.bot.fetch_channel(
                ADMIN_CHANNEL_ID
            )
            await channel.send(text[:1900])
        except Exception:
            log.exception("could not post to admin channel %s", ADMIN_CHANNEL_ID)

    async def send_dm(self, user: discord.abc.User, text: str) -> bool:
        try:
            await user.send(text)
            return True
        except discord.Forbidden:
            return False
        except discord.HTTPException:
            log.exception("DM to %s failed", getattr(user, "id", "?"))
            return False

    # ---- /invite ----

    @app_commands.command(
        name="invite", description="Get a personal invite link for the media server (sent via DM)"
    )
    @app_commands.guild_only()
    async def invite(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        assert self.bot.session and self.bot.state and self.bot.questorr
        state = self.bot.state

        if INVITES_CHANNEL_ID and interaction.channel_id != INVITES_CHANNEL_ID:
            await interaction.followup.send(
                f"Please use `/invite` in <#{INVITES_CHANNEL_ID}>.", ephemeral=True
            )
            return

        if ALLOWED_ROLE_IDS:
            roles = {r.id for r in getattr(interaction.user, "roles", [])}
            if not (roles & ALLOWED_ROLE_IDS):
                await interaction.followup.send(
                    "You don't have the role required to request an invite.", ephemeral=True
                )
                return

        uid = str(interaction.user.id)
        rec = state.invites.get(uid)

        if rec and rec.get("status") == "mapped":
            await interaction.followup.send(
                "You're already set up and linked to Seerr. If you need your invite "
                "or login link again, ask an admin.",
                ephemeral=True,
            )
            return

        if rec and rec.get("status") == "used":
            await interaction.followup.send(
                "Your invite was already used — I'm still finishing the account link. "
                "You'll get a DM when it's ready.",
                ephemeral=True,
            )
            return

        if rec and rec.get("status") == "pending" and rec.get("invite_id") is not None:
            inv = await self._get_wizarr_invitation(rec)
            if inv is not None:
                st = inv.get("status")
                if st == "pending":
                    rec["invite_url"] = full_invite_url(inv)
                    await state.save()
                    if await self.send_dm(
                        interaction.user, invite_dm_text(interaction.user, rec["invite_url"])
                    ):
                        await interaction.followup.send(
                            "I re-sent your invite link via DM.", ephemeral=True
                        )
                    else:
                        await interaction.followup.send(
                            "I couldn't DM you — enable DMs from server members and try again.",
                            ephemeral=True,
                        )
                    return
                if st == "used":
                    rec["status"] = "used"
                    rec["used_by"] = inv.get("used_by")
                    await state.save()
                    await interaction.followup.send(
                        "You already used your invite — finishing the account link now. "
                        "You'll get a DM when it's ready.",
                        ephemeral=True,
                    )
                    return
                # expired or unknown -> fall through and issue a fresh invite

        try:
            await self._issue_invite(interaction.user, source="command")
        except DmFailed:
            await interaction.followup.send(
                "I couldn't DM you — enable DMs from this server and run `/invite` again.",
                ephemeral=True,
            )
            return
        except ApiError as exc:
            log.error("Wizarr invite creation failed: %s", exc)
            await self.notify_admin(
                f"⚠️ `/invite` for <@{interaction.user.id}> failed at Wizarr: {exc}"
            )
            await interaction.followup.send(
                "Couldn't create an invite right now — an admin has been notified.",
                ephemeral=True,
            )
            return

        await interaction.followup.send(
            "Sent! Check your DMs for your personal invite link.", ephemeral=True
        )

    async def _issue_invite(self, user: discord.abc.User, *, source: str) -> dict:
        """Create a single-use Wizarr invite, DM the link, store a pending record.

        Raises ApiError if Wizarr fails and DmFailed if the DM cannot be sent."""
        assert self.bot.session and self.bot.state
        session, state = self.bot.session, self.bot.state
        inv = await wizarr_create_invite(session, user)
        url = full_invite_url(inv)
        if not await self.send_dm(user, invite_dm_text(user, url)):
            try:
                await wizarr_delete_invitation(session, inv.get("id"))
            except Exception:
                log.warning("could not clean up unused invitation %s", inv.get("id"))
            raise DmFailed(f"could not DM user {user.id}")
        uid = str(user.id)
        rec = {
            "discord_user_id": uid,
            "discord_username": user.name,
            "discord_display_name": user.display_name,
            "invite_id": inv.get("id"),
            "invite_code": inv.get("code"),
            "invite_url": url,
            "status": "pending",
            "source": source,
            "created_at": now_iso(),
            "used_by": None,
            "jellyfin_user_id": None,
            "seerr_user_id": None,
            "mapped_at": None,
            "error": None,
            "error_count": 0,
            "admin_notified": False,
            "channel_hidden": None,
        }
        state.invites[uid] = rec
        await state.save()
        log.info(
            "created invite %s for discord user %s (%s) [%s]",
            inv.get("id"),
            uid,
            user.name,
            source,
        )
        return rec

    # ---- auto invite for new members ----

    async def _apply_default_role(self, member: discord.Member) -> None:
        """Give a new member USER_DEFAULT_DISCORD_ROLE_ID (if configured)."""
        if not USER_DEFAULT_DISCORD_ROLE_ID:
            return
        guild = member.guild
        role = guild.get_role(USER_DEFAULT_DISCORD_ROLE_ID)
        if role is None:
            try:
                roles = await guild.fetch_roles()
            except discord.HTTPException as exc:
                log.warning("default role: could not fetch roles: %s", exc)
                return
            role = next((r for r in roles if r.id == USER_DEFAULT_DISCORD_ROLE_ID), None)
        if role is None:
            log.warning("default role id %s not found in guild %s", USER_DEFAULT_DISCORD_ROLE_ID, guild.id)
            await self.notify_admin(
                f"⚠️ `USER_DEFAULT_DISCORD_ROLE_ID` {USER_DEFAULT_DISCORD_ROLE_ID} does not exist in the server."
            )
            return
        if any(r.id == role.id for r in getattr(member, "roles", [])):
            return
        try:
            await member.add_roles(role, reason="default role for new member")
            log.info("assigned default role %s to new member %s (%s)", role.name, member.id, member.name)
        except discord.Forbidden:
            log.warning(
                "missing permission to give role %s to %s (need Manage Roles + bot role above it)",
                role.name,
                member.id,
            )
            await self.notify_admin(
                f"⚠️ Could not give default role `{role.name}` to <@{member.id}>: give the bot "
                f"`Manage Roles` and make sure its role is above `{role.name}`."
            )
        except discord.HTTPException as exc:
            log.warning("could not give default role %s to %s: %s", role.name, member.id, exc)

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        if member.bot:
            return
        if GUILD_ID and member.guild.id != GUILD_ID:
            return
        try:
            await self._apply_default_role(member)
        except Exception:  # noqa: BLE001 - never break the gateway event
            log.exception("default role assignment failed for %s (%s)", member.id, member.name)
        if not AUTO_INVITE:
            return
        assert self.bot.state
        uid = str(member.id)
        rec = self.bot.state.invites.get(uid)
        if rec:
            status = rec.get("status")
            if status in ("mapped", "used"):
                return  # already set up, or finishing an existing invite
            if status == "pending":
                inv = await self._get_wizarr_invitation(rec)
                if inv is not None and inv.get("status") == "pending":
                    rec["invite_url"] = full_invite_url(inv)
                    await self.bot.state.save()
                    await self.send_dm(member, invite_dm_text(member, rec["invite_url"]))
                    log.info("auto-invite: re-sent pending invite to %s (%s)", uid, member.name)
                    return
                if inv is not None and inv.get("status") == "used":
                    rec["status"] = "used"
                    if inv.get("used_by"):
                        rec["used_by"] = inv.get("used_by")
                    await self.bot.state.save()
                    return
                # expired / gone -> issue a fresh invite below

        try:
            await self._issue_invite(member, source="auto")
            log.info("auto-invite: sent invite to new member %s (%s)", uid, member.name)
        except DmFailed:
            log.info("auto-invite: %s (%s) has DMs closed", uid, member.name)
            await self.notify_admin(
                f"ℹ️ New member <@{member.id}> (`{member.name}`) joined but I couldn't DM their "
                "invite (DMs closed). They can run `/invite` once DMs are open."
            )
        except Exception as exc:  # noqa: BLE001 - never break the gateway event
            log.exception("auto-invite failed for %s (%s)", uid, member.name)
            await self.notify_admin(
                f"⚠️ Auto-invite for new member <@{member.id}> (`{member.name}`) failed: {exc}"
            )

    # ---- /link-existing (admin) ----

    @app_commands.command(
        name="link-existing",
        description="Link a Discord member to an existing Seerr user without an invite (admin only)",
    )
    @app_commands.describe(
        member="Discord member to link",
        seerr_user="Seerr username, display name, email, or numeric user id",
    )
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def link_existing(
        self, interaction: discord.Interaction, member: discord.Member, seerr_user: str
    ) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        assert self.bot.session and self.bot.state and self.bot.questorr
        session, state, questorr = self.bot.session, self.bot.state, self.bot.questorr

        if member.bot:
            await interaction.followup.send("That's a bot account.", ephemeral=True)
            return
        if GUILD_ID and member.guild.id != GUILD_ID:
            await interaction.followup.send("That member is not in this server.", ephemeral=True)
            return

        try:
            users = await questorr.seerr_users()
        except ApiError as exc:
            log.error("link-existing: could not list Seerr users: %s", exc)
            await interaction.followup.send(
                f"Could not read Seerr users from Questorr: {exc}", ephemeral=True
            )
            return

        matches = match_seerr_users(users, seerr_user)
        if not matches:
            await interaction.followup.send(
                f"No Seerr user matches `{seerr_user}`. Try their exact Seerr username, email "
                "or numeric id — if they don't have a Seerr account yet, they need to log into "
                "Seerr once first.",
                ephemeral=True,
            )
            return
        if len(matches) > 1:
            listing = ", ".join(
                f"{m.get('displayName') or m.get('username')} (#{m.get('id')})" for m in matches[:8]
            )
            await interaction.followup.send(
                f"Multiple Seerr users match `{seerr_user}`: {listing}. Re-run with the numeric id.",
                ephemeral=True,
            )
            return
        su = matches[0]

        try:
            await questorr.upsert_mapping(
                {
                    "discordUserId": str(member.id),
                    "seerrUserId": str(su["id"]),
                    "discordUsername": member.name,
                    "discordDisplayName": member.display_name,
                    "seerrUsername": su.get("username") or None,
                    "seerrDisplayName": su.get("displayName") or su.get("username") or None,
                }
            )
        except ApiError as exc:
            log.error("link-existing: Questorr rejected mapping: %s", exc)
            await interaction.followup.send(f"Questorr rejected the mapping: {exc}", ephemeral=True)
            return

        uid = str(member.id)
        rec = state.invites.get(uid) or {
            "discord_user_id": uid,
            "created_at": now_iso(),
            "used_by": None,
            "jellyfin_user_id": None,
            "error": None,
            "error_count": 0,
            "admin_notified": False,
            "channel_hidden": None,
        }
        # drop an unused pending Wizarr invite for this user, if one exists
        if rec.get("status") == "pending" and rec.get("invite_id") is not None:
            try:
                await wizarr_delete_invitation(session, rec["invite_id"])
            except Exception:
                log.warning("link-existing: could not delete pending invitation %s", rec.get("invite_id"))
        rec.update(
            {
                "discord_user_id": uid,
                "discord_username": member.name,
                "discord_display_name": member.display_name,
                "status": "mapped",
                "source": "manual",
                "seerr_user_id": str(su["id"]),
                "mapped_at": now_iso(),
                "error": None,
                "error_count": 0,
                "admin_notified": False,
            }
        )
        state.invites[uid] = rec
        await self._hide_invite_channel(rec)
        await state.save()
        log.info(
            "manually linked discord %s (%s) -> seerr %s (%s) by %s",
            uid, member.name, su["id"], su.get("username") or su.get("displayName"), interaction.user,
        )
        await self.send_dm(
            member,
            "You're all set! Your Discord account is now linked to Seerr, so anything you "
            "request from Discord shows up under your account.",
        )
        await self.notify_admin(
            f"🔗 Manually linked <@{uid}> (`{member.name}`) → Seerr user "
            f"`{su.get('username') or su.get('displayName')}` (#{su['id']}) by {interaction.user}"
        )
        msg = f"Linked {member.mention} to Seerr user **{su.get('displayName') or su.get('username')}** (#{su['id']})."
        if rec.get("channel_hidden") is True:
            msg += " The invites channel is hidden from them."
        elif rec.get("channel_hidden") is False:
            msg += " (Couldn't hide the invites channel — check logs/admin channel.)"
        await interaction.followup.send(msg[:1900], ephemeral=True)

    async def _get_wizarr_invitation(self, rec: dict) -> Optional[dict]:
        try:
            invitations = await wizarr_list_invitations(self.bot.session)
        except ApiError as exc:
            log.warning("could not list Wizarr invitations: %s", exc)
            return None
        for inv in invitations:
            if rec.get("invite_id") is not None and inv.get("id") == rec["invite_id"]:
                return inv
        for inv in invitations:
            if rec.get("invite_code") and inv.get("code") == rec["invite_code"]:
                return inv
        return None

    # ---- poll: used invites -> Seerr user -> Questorr mapping ----

    @tasks.loop(seconds=POLL_INTERVAL)
    async def poll_invitations(self) -> None:
        assert self.bot.session and self.bot.state
        state = self.bot.state
        pending = [r for r in state.invites.values() if r.get("status") in ("pending", "used")]
        if not pending:
            return
        try:
            invitations = await wizarr_list_invitations(self.bot.session)
        except ApiError as exc:
            log.warning("poll: Wizarr list failed: %s", exc)
            return

        by_id = {i.get("id"): i for i in invitations}
        by_code = {i.get("code"): i for i in invitations if i.get("code")}

        for rec in pending:
            inv = by_id.get(rec.get("invite_id")) or by_code.get(rec.get("invite_code"))
            if inv is None:
                continue
            status = inv.get("status")
            if rec.get("status") == "pending":
                if status == "expired":
                    rec["status"] = "expired"
                    await state.save()
                    continue
                if status != "used":
                    continue
                rec["status"] = "used"
                rec["used_by"] = inv.get("used_by")
                await state.save()
                log.info(
                    "invite %s used by %r (discord %s)",
                    rec.get("invite_id"),
                    inv.get("used_by"),
                    rec.get("discord_username"),
                )
            if rec.get("status") == "used":
                used_by = inv.get("used_by") or rec.get("used_by")
                if not used_by:
                    continue  # wait until Wizarr reports who used it
                await self._provision(rec, used_by)

    @poll_invitations.before_loop
    async def _before_poll(self) -> None:
        await self.bot.wait_until_ready()

    async def _provision(self, rec: dict, used_by: str) -> None:
        assert self.bot.session and self.bot.state and self.bot.questorr
        session, state, questorr = self.bot.session, self.bot.state, self.bot.questorr
        try:
            used_by = await wizarr_resolve_used_by(session, used_by)
            jf = await jellyfin_find_user(session, used_by)
            if not jf:
                raise ApiError(f"Jellyfin user {used_by!r} not found")
            jf_id = str(jf.get("Id"))
            seerr_user = await seerr_ensure_user(session, jf_id, used_by)
            if not seerr_user:
                raise ApiError(f"Seerr user for {used_by!r} not found after import")
            mapping = {
                "discordUserId": rec["discord_user_id"],
                "seerrUserId": str(seerr_user["id"]),
                "discordUsername": rec.get("discord_username") or None,
                "discordDisplayName": rec.get("discord_display_name") or None,
                "seerrUsername": seerr_user.get("username") or used_by,
                "seerrDisplayName": seerr_user.get("displayName") or used_by,
            }
            await questorr.upsert_mapping(mapping)
        except Exception as exc:  # noqa: BLE001 - keep polling on any failure
            rec["error"] = f"{type(exc).__name__}: {exc}"
            rec["error_count"] = int(rec.get("error_count") or 0) + 1
            log.warning(
                "provision failed for %s (jellyfin %r), attempt %s: %s",
                rec.get("discord_username"),
                used_by,
                rec["error_count"],
                exc,
            )
            if rec["error_count"] >= 3 and not rec.get("admin_notified"):
                rec["admin_notified"] = True
                await self.notify_admin(
                    f"⚠️ Linking failed {rec['error_count']}x for <@{rec['discord_user_id']}> "
                    f"(Jellyfin user `{used_by}`): {rec['error']}"
                )
            await state.save()
            return

        rec.update(
            status="mapped",
            used_by=used_by,
            jellyfin_user_id=jf_id,
            seerr_user_id=str(seerr_user["id"]),
            mapped_at=now_iso(),
            error=None,
            error_count=0,
        )
        await self._hide_invite_channel(rec)
        await state.save()
        log.info(
            "mapped discord %s (%s) -> seerr %s (jellyfin %s / %s)",
            rec["discord_user_id"],
            rec.get("discord_username"),
            seerr_user["id"],
            used_by,
            jf_id,
        )
        await self._notify_mapped(rec)

    async def _hide_invite_channel(self, rec: dict) -> None:
        """Deny view_channel for this member on the invites channel (non-fatal on failure)."""
        if not HIDE_INVITE_CHANNEL or not INVITES_CHANNEL_ID:
            return
        uid = int(rec["discord_user_id"])
        channel = self.bot.get_channel(INVITES_CHANNEL_ID)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(INVITES_CHANNEL_ID)
            except discord.HTTPException as exc:
                log.warning("could not fetch invites channel %s: %s", INVITES_CHANNEL_ID, exc)
                return
        if not isinstance(channel, discord.TextChannel):
            log.warning("invites channel %s is not a text channel", INVITES_CHANNEL_ID)
            return

        member = channel.guild.get_member(uid)
        if member is None:
            try:
                member = await channel.guild.fetch_member(uid)
            except discord.NotFound:
                log.info("discord user %s left the server; nothing to hide", uid)
                rec["channel_hidden"] = False
                return
            except discord.HTTPException as exc:
                log.warning("could not fetch member %s: %s", uid, exc)
                return

        overwrite = channel.overwrites_for(member)
        overwrite.update(view_channel=False)
        try:
            await channel.set_permissions(
                member,
                overwrite=overwrite,
                reason=f"invite completed (seerr user {rec.get('seerr_user_id')})",
            )
        except discord.Forbidden:
            log.warning(
                "missing permission to hide #%s from %s (need Manage Channels + role above theirs)",
                channel.name,
                uid,
            )
            rec["channel_hidden"] = False
            await self.notify_admin(
                f"⚠️ Mapped <@{uid}> but could not hide <#{INVITES_CHANNEL_ID}>: give the bot "
                "`Manage Channels` on that channel and make sure the bot's role is above the "
                "member's highest role."
            )
            return
        except discord.HTTPException as exc:
            log.warning("could not hide #%s from %s: %s", channel.name, uid, exc)
            rec["channel_hidden"] = False
            return

        rec["channel_hidden"] = True
        log.info("hid #%s from discord user %s", channel.name, uid)

    async def _notify_mapped(self, rec: dict) -> None:
        try:
            user = self.bot.get_user(int(rec["discord_user_id"])) or await self.bot.fetch_user(
                int(rec["discord_user_id"])
            )
            await user.send(
                "You're all set! Your Discord account is now linked to Seerr, so anything "
                "you request from Discord shows up under your account."
            )
        except Exception:
            log.info("could not DM %s about completed mapping", rec.get("discord_user_id"))
        await self.notify_admin(
            f"✅ Mapped <@{rec['discord_user_id']}> (`{rec.get('discord_username')}`) -> "
            f"Seerr user `{rec.get('seerr_user_id')}` (Jellyfin `{rec.get('used_by')}`)"
        )


def main() -> None:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    missing = [name for name, value in _REQUIRED.items() if not value]
    if missing:
        raise SystemExit("missing required env: " + ", ".join(missing))
    bot = InviteBot()
    bot.run(DISCORD_TOKEN, log_handler=None)


if __name__ == "__main__":
    main()
