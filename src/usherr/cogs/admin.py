"""Admin lifecycle slash commands: kick, suspend/unsuspend, guestpass and unblock."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import discord
from discord import app_commands
from discord.ext import commands

from ..duration import parse_duration
from ..models import DmFailed, DurationError
from . import ephemeral_text, to_target_user

if TYPE_CHECKING:
    from ..bot import UsherrBot

log = logging.getLogger("usherr.cogs.admin")

_DURATION_DESCRIPTION = "e.g. 30m, 12h, 7d, 2w, 1d12h"


class AdminCog(commands.Cog):
    def __init__(self, bot: UsherrBot) -> None:
        self.bot = bot

    async def _handle_unexpected(
        self, interaction: discord.Interaction, command: str, exc: Exception
    ) -> None:
        log.exception("%s command failed", command)
        notifier = self.bot.notifier
        if notifier is not None:
            try:
                await notifier.notify_admin(f"⚠️ `/{command}` failed: {exc}")
            except Exception:
                log.exception("could not notify admin about /%s failure", command)
        await interaction.followup.send(
            f"Something went wrong with `/{command}` — an admin has been notified.",
            ephemeral=True,
        )

    async def _parse(self, interaction: discord.Interaction, duration: str) -> Any | None:
        try:
            return parse_duration(duration, max_days=self.bot.settings.max_duration_days)
        except DurationError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return None

    @app_commands.command(
        name="kick",
        description="Kick a member and remove their media accounts (admin only)",
    )
    @app_commands.describe(
        member="Discord member to kick",
        reason="Optional reason recorded in the audit log",
        confirm="Set true to actually execute (preview otherwise)",
    )
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def kick(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        reason: str = "",
        confirm: bool = False,
    ) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            access = self.bot.access
            if access is None:
                raise RuntimeError("access service is not initialized")
            result = await access.kick(
                to_target_user(member),
                reason=reason,
                confirm=confirm,
                actor=str(interaction.user),
            )
            await interaction.followup.send(ephemeral_text(result), ephemeral=True)
        except Exception as exc:
            await self._handle_unexpected(interaction, "kick", exc)

    @app_commands.command(
        name="suspend",
        description="Suspend a member's Jellyfin access for a duration (admin only)",
    )
    @app_commands.describe(
        member="Discord member to suspend",
        duration=_DURATION_DESCRIPTION,
        reason="Optional reason recorded in the audit log",
    )
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def suspend(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        duration: str,
        reason: str = "",
    ) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            td = await self._parse(interaction, duration)
            if td is None:
                return
            access = self.bot.access
            if access is None:
                raise RuntimeError("access service is not initialized")
            result = await access.suspend(
                to_target_user(member),
                td,
                reason=reason,
                actor=str(interaction.user),
            )
            await interaction.followup.send(ephemeral_text(result), ephemeral=True)
        except Exception as exc:
            await self._handle_unexpected(interaction, "suspend", exc)

    @app_commands.command(
        name="unsuspend",
        description="End a member's active Jellyfin suspension (admin only)",
    )
    @app_commands.describe(member="Discord member to unsuspend")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def unsuspend(self, interaction: discord.Interaction, member: discord.Member) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            access = self.bot.access
            if access is None:
                raise RuntimeError("access service is not initialized")
            result = await access.unsuspend(to_target_user(member), actor=str(interaction.user))
            await interaction.followup.send(ephemeral_text(result), ephemeral=True)
        except Exception as exc:
            await self._handle_unexpected(interaction, "unsuspend", exc)

    @app_commands.command(
        name="guestpass",
        description="Grant a member a temporary guest pass for a duration (admin only)",
    )
    @app_commands.describe(
        member="Discord member to grant guest access",
        duration=_DURATION_DESCRIPTION,
        reason="Optional reason recorded in the audit log",
    )
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def guestpass(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        duration: str,
        reason: str = "",
    ) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            td = await self._parse(interaction, duration)
            if td is None:
                return
            access = self.bot.access
            if access is None:
                raise RuntimeError("access service is not initialized")
            result = await access.guestpass(
                to_target_user(member),
                td,
                reason=reason,
                actor=str(interaction.user),
            )
            await interaction.followup.send(ephemeral_text(result), ephemeral=True)
        except DmFailed:
            await interaction.followup.send(
                "Couldn't DM the member — ask them to enable DMs and re-run `/guestpass`.",
                ephemeral=True,
            )
        except Exception as exc:
            await self._handle_unexpected(interaction, "guestpass", exc)

    @app_commands.command(
        name="unblock",
        description="Remove a member from the blocklist (admin only)",
    )
    @app_commands.describe(member="Discord member to unblock")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def unblock(self, interaction: discord.Interaction, member: discord.Member) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            access = self.bot.access
            if access is None:
                raise RuntimeError("access service is not initialized")
            result = await access.unblock(to_target_user(member), actor=str(interaction.user))
            await interaction.followup.send(ephemeral_text(result), ephemeral=True)
        except Exception as exc:
            await self._handle_unexpected(interaction, "unblock", exc)


__all__ = ["AdminCog"]
