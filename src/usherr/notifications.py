"""Notification adapter protocol and Discord implementation."""

from __future__ import annotations

import io
import logging
from collections.abc import Sequence
from typing import Any, Protocol

import discord

from .models import RelayFile

log = logging.getLogger("usherr.notifications")

_KICK_REASON = "kicked by admin"


class Notifier(Protocol):
    """Side-effect boundary for DMs, admin notices, channel hiding and Discord actions."""

    async def send_dm(
        self, discord_id: str, text: str, files: Sequence[RelayFile] = ()
    ) -> bool: ...

    async def notify_admin(self, text: str) -> None: ...

    async def hide_invite_channel(self, discord_id: str) -> bool: ...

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
        settings = self.settings
        channel_id = settings.invites_channel_id
        if not settings.hide_invite_channel or not channel_id:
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
            await self.notify_admin(
                f"⚠️ Could not hide <#{channel_id}> from <@{uid}>: give the bot "
                "`Manage Channels` on that channel and make sure the bot's role is above the "
                "member's highest role."
            )
            return False
        except discord.HTTPException as exc:
            log.warning("could not hide #%s from %s: %s", getattr(channel, "name", "?"), uid, exc)
            return False
        log.info("hid #%s from discord user %s", getattr(channel, "name", "?"), uid)
        return True

    async def grant_default_role(self, discord_id: str) -> bool:
        role_id = self.settings.user_default_discord_role_id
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
            await self.notify_admin(
                f"⚠️ `USER_DEFAULT_DISCORD_ROLE_ID` {role_id} does not exist in the server."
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
            await self.notify_admin(
                f"⚠️ Could not give default role `{role_name}` to <@{uid}>: give the bot "
                f"`Manage Roles` and make sure its role is above `{role_name}`."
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
