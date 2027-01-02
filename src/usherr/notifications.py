"""Notification adapter protocol and Discord implementation."""

from __future__ import annotations

import io
import logging
from collections.abc import Sequence
from typing import Any, Protocol

import discord

from .i18n import translate
from .models import RelayFile

log = logging.getLogger("usherr.notifications")

_KICK_REASON = "kicked by admin"


class Notifier(Protocol):
    """Side-effect boundary for DMs, admin notices, channel hiding and Discord actions."""

    async def send_dm(
        self, discord_id: str, text: str, files: Sequence[RelayFile] = ()
    ) -> bool: ...

    async def notify_admin(self, text: str) -> None: ...

    async def hide_invite_channel(self, discord_id: str) -> bool:
        """Deprecated legacy channel-hiding path (only when legacy_hide_channels set)."""
        ...

    async def swap_onboarding_roles(self, discord_id: str) -> bool: ...

    async def grant_default_role(self, discord_id: str) -> bool: ...

    async def kick_member(self, discord_id: str, reason: str = "") -> bool: ...


def _to_int_id(discord_id: str) -> int | None:
    try:
        return int(discord_id)
    except (TypeError, ValueError):
        return None


class DiscordNotifier:
    """Notifier backed by a discord.py bot/client."""

    def __init__(self, bot: Any) -> None:
        self.bot = bot

    @property
    def settings(self) -> Any:
        return self.bot.settings

    def _admin_locale(self) -> str | None:
        value = getattr(self.settings, "discord_locale", None)
        if isinstance(value, str) and value.strip():
            return value
        return None

    def _resolve_guild(self) -> Any:
        guild = None
        guild_id = self.settings.guild_id
        if guild_id is not None:
            guild = self.bot.get_guild(guild_id)
        if guild is None:
            guilds = getattr(self.bot, "guilds", None) or []
            if guilds:
                guild = guilds[0]
        return guild

    async def send_dm(self, discord_id: str, text: str, files: Sequence[RelayFile] = ()) -> bool:
        uid = _to_int_id(discord_id)
        if uid is None:
            log.warning("send_dm: invalid discord id %r", discord_id)
            return False
        try:
            user = self.bot.get_user(uid)
            if user is None:
                user = await self.bot.fetch_user(uid)
        except (discord.Forbidden, discord.HTTPException) as exc:
            log.warning("could not resolve discord user %s for DM: %s", discord_id, exc)
            return False
        if user is None:
            return False
        attachments = [
            discord.File(io.BytesIO(relay_file.content), filename=relay_file.filename)
            for relay_file in list(files)[:5]
        ]
        try:
            if attachments:
                await user.send(text[:1900], files=attachments)
            else:
                await user.send(text[:1900])
        except discord.Forbidden:
            return False
        except discord.HTTPException as exc:
            log.warning("DM to discord user %s failed: %s", discord_id, exc)
            return False
        return True

    async def notify_admin(self, text: str) -> None:
        channel_id = self.settings.admin_channel_id
        if not channel_id:
            return
        try:
            channel = self.bot.get_channel(channel_id)
            if channel is None:
                channel = await self.bot.fetch_channel(channel_id)
            await channel.send(text[:1900])
        except Exception:
            log.exception("could not post to admin channel %s", channel_id)

    async def hide_invite_channel(self, discord_id: str) -> bool:
        """Deprecated: legacy per-member channel hiding for upgraded installations."""
        settings = self.settings
        channel_id = settings.invites_channel_id
        if not settings.hide_invite_channel or not settings.legacy_hide_channels or not channel_id:
            return False
        uid = _to_int_id(discord_id)
        if uid is None:
            return False
        channel = self.bot.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except discord.HTTPException as exc:
                log.warning("could not fetch invites channel %s: %s", channel_id, exc)
                return False
        if channel is None:
            return False
        if not isinstance(channel, discord.TextChannel):
            log.warning("invites channel %s is not a text channel", channel_id)
            return False

        guild = channel.guild
        member = guild.get_member(uid)
        if member is None:
            try:
                member = await guild.fetch_member(uid)
            except discord.NotFound:
                log.info("discord user %s left the server; nothing to hide", uid)
                return False
            except discord.HTTPException as exc:
                log.warning("could not fetch member %s: %s", uid, exc)
                return False
        if member is None:
            return False

        overwrite = channel.overwrites_for(member)
        overwrite.update(view_channel=False)
        try:
            await channel.set_permissions(member, overwrite=overwrite, reason="invite completed")
        except discord.Forbidden:
            log.warning(
                "missing permission to hide #%s from %s (need Manage Channels + role above theirs)",
                getattr(channel, "name", "?"),
                uid,
            )
            locale = self._admin_locale()
            await self.notify_admin(
                translate(
                    "bot.notifications.admin.hide_channel_failed",
                    locale=locale,
                    fallback_locale=locale,
                    channel_id=channel_id,
                    uid=uid,
                )
            )
            return False
        except discord.HTTPException as exc:
            log.warning("could not hide #%s from %s: %s", getattr(channel, "name", "?"), uid, exc)
            return False
        log.info("hid #%s from discord user %s", getattr(channel, "name", "?"), uid)
        return True

    async def swap_onboarding_roles(self, discord_id: str) -> bool:
        settings = self.settings
        onboarding_role_id = settings.onboarding_role_id
        member_role_id = settings.member_role_id
        if not onboarding_role_id and not member_role_id:
            return True
        if not member_role_id:
            log.warning(
                "role swap skipped for %s: member_role_id is not configured; "
                "refusing to remove the onboarding role without a replacement",
                discord_id,
            )
            return False
        uid = _to_int_id(discord_id)
        if uid is None:
            return False
        guild = self._resolve_guild()
        if guild is None:
            return False
        try:
            member = guild.get_member(uid)
            if member is None:
                member = await guild.fetch_member(uid)
        except discord.NotFound:
            return False
        except discord.HTTPException as exc:
            log.warning("role swap: could not fetch member %s: %s", discord_id, exc)
            locale = self._admin_locale()
            await self.notify_admin(
                translate(
                    "bot.notifications.admin.swap_failed",
                    locale=locale,
                    fallback_locale=locale,
                    uid=uid,
                    error=exc,
                )
            )
            return False
        if member is None:
            return False

        # Resolve the replacement role before removing anything.
        member_role = guild.get_role(member_role_id)
        if member_role is None:
            try:
                roles = await guild.fetch_roles()
            except discord.HTTPException as exc:
                log.warning("role swap: could not fetch roles: %s", exc)
                locale = self._admin_locale()
                await self.notify_admin(
                    translate(
                        "bot.notifications.admin.swap_failed",
                        locale=locale,
                        fallback_locale=locale,
                        uid=uid,
                        error=exc,
                    )
                )
                return False
            member_role = next((r for r in roles if getattr(r, "id", None) == member_role_id), None)
        if member_role is None:
            log.warning(
                "member role id %s not found in guild %s",
                member_role_id,
                getattr(guild, "id", "?"),
            )
            locale = self._admin_locale()
            await self.notify_admin(
                translate(
                    "bot.notifications.admin.member_role_missing",
                    locale=locale,
                    fallback_locale=locale,
                    role_id=member_role_id,
                )
            )
            return False

        member_roles = list(getattr(member, "roles", []) or ())
        changed = False
        try:
            # Grant the member role first so a permission failure never leaves the
            # member with neither role.
            if not any(getattr(role, "id", None) == member_role_id for role in member_roles):
                await member.add_roles(
                    member_role, reason="onboarding complete; switched to member role"
                )
                changed = True
            if onboarding_role_id:
                role_to_remove = next(
                    (
                        role
                        for role in member_roles
                        if getattr(role, "id", None) == onboarding_role_id
                    ),
                    None,
                )
                if role_to_remove is not None:
                    await member.remove_roles(
                        role_to_remove,
                        reason="onboarding complete; switching to member role",
                    )
                    changed = True
        except discord.Forbidden:
            log.warning(
                "missing permission to swap roles for %s (need Manage Roles + role hierarchy)",
                uid,
            )
            locale = self._admin_locale()
            await self.notify_admin(
                translate(
                    "bot.notifications.admin.swap_forbidden",
                    locale=locale,
                    fallback_locale=locale,
                    uid=uid,
                )
            )
            return False
        except discord.NotFound:
            return False
        except discord.HTTPException as exc:
            log.warning("role swap failed for %s: %s", discord_id, exc)
            locale = self._admin_locale()
            await self.notify_admin(
                translate(
                    "bot.notifications.admin.swap_failed",
                    locale=locale,
                    fallback_locale=locale,
                    uid=uid,
                    error=exc,
                )
            )
            return False
        return changed

    async def grant_default_role(self, discord_id: str) -> bool:
        role_id = self.settings.onboarding_role_id
        if not role_id:
            return False
        uid = _to_int_id(discord_id)
        if uid is None:
            return False
        guild = self._resolve_guild()
        if guild is None:
            return False

        member = guild.get_member(uid)
        if member is None:
            try:
                member = await guild.fetch_member(uid)
            except discord.NotFound:
                log.warning("default role: member %s not found in guild", discord_id)
                return False
            except discord.HTTPException as exc:
                log.warning("default role: could not fetch member %s: %s", discord_id, exc)
                return False
        if member is None:
            return False

        role = guild.get_role(role_id)
        if role is None:
            try:
                roles = await guild.fetch_roles()
            except discord.HTTPException as exc:
                log.warning("default role: could not fetch roles: %s", exc)
                return False
            role = next((r for r in roles if r.id == role_id), None)
        if role is None:
            log.warning(
                "default role id %s not found in guild %s", role_id, getattr(guild, "id", "?")
            )
            locale = self._admin_locale()
            await self.notify_admin(
                translate(
                    "bot.notifications.admin.default_role_missing",
                    locale=locale,
                    fallback_locale=locale,
                    role_id=role_id,
                )
            )
            return False
        if any(r.id == role.id for r in getattr(member, "roles", [])):
            return True

        try:
            await member.add_roles(role, reason="default role for new member")
        except discord.Forbidden:
            role_name = getattr(role, "name", str(role_id))
            log.warning(
                "missing permission to give role %s to %s (need Manage Roles + bot role above it)",
                role_name,
                uid,
            )
            locale = self._admin_locale()
            await self.notify_admin(
                translate(
                    "bot.notifications.admin.default_role_forbidden",
                    locale=locale,
                    fallback_locale=locale,
                    role_name=role_name,
                    uid=uid,
                )
            )
            return False
        except discord.HTTPException as exc:
            log.warning(
                "could not give default role %s to %s: %s",
                getattr(role, "name", role_id),
                discord_id,
                exc,
            )
            return False
        log.info(
            "assigned default role %s to %s",
            getattr(role, "name", role_id),
            discord_id,
        )
        return True

    async def kick_member(self, discord_id: str, reason: str = "") -> bool:
        uid = _to_int_id(discord_id)
        if uid is None:
            return False
        guild = self._resolve_guild()
        if guild is None:
            return False
        try:
            member = guild.get_member(uid)
            if member is None:
                member = await guild.fetch_member(uid)
        except discord.NotFound:
            return True
        except discord.HTTPException as exc:
            log.warning("kick: could not fetch member %s: %s", discord_id, exc)
            return False
        if member is None:
            return True

        chosen_reason = reason or _KICK_REASON
        try:
            await guild.kick(member, reason=chosen_reason)
        except discord.NotFound:
            return True
        except discord.Forbidden:
            log.warning(
                "missing permission to kick %s (need Kick Members + bot role above theirs)",
                uid,
            )
            return False
        except discord.HTTPException as exc:
            log.warning("could not kick discord user %s: %s", discord_id, exc)
            return False
        log.info("kicked discord user %s", discord_id)
        return True
