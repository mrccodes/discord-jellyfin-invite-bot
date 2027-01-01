"""Invite and manual-link slash commands."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from . import ephemeral_text, is_guild_admin, to_target_user

if TYPE_CHECKING:
    from ..bot import UsherrBot

log = logging.getLogger("usherr.cogs.invites")


class InvitesCog(commands.Cog):
    def __init__(self, bot: UsherrBot) -> None:
        self.bot = bot

    @app_commands.command(
        name="invite",
        description="Get a personal invite link for the media server (sent via DM)",
    )
    @app_commands.describe(user="Member to invite (admin only)")
    @app_commands.guild_only()
    async def invite(
        self,
        interaction: discord.Interaction,
        user: discord.Member | None = None,
    ) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        admin_mode = user is not None
        try:
            if admin_mode and not is_guild_admin(interaction):
                await interaction.followup.send(
                    "You need the Manage Server permission to invite another member.",
                    ephemeral=True,
                )
                return
            onboarding = self.bot.onboarding
            if onboarding is None:
                raise RuntimeError("onboarding service is not initialized")
            target = to_target_user(user or interaction.user)
            result = await onboarding.handle_invite(
                target,
                admin_mode=admin_mode,
                is_admin=is_guild_admin(interaction),
                channel_id=interaction.channel_id,
            )
            await interaction.followup.send(ephemeral_text(result), ephemeral=True)
        except Exception as exc:
            log.exception("invite command failed")
            notifier = self.bot.notifier
            if notifier is not None:
                try:
                    await notifier.notify_admin(f"⚠️ `/invite` failed: {exc}")
                except Exception:
                    log.exception("could not notify admin about /invite failure")
            await interaction.followup.send(
                "Something went wrong while creating the invite — an admin has been notified.",
                ephemeral=True,
            )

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
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        seerr_user: str,
    ) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            onboarding = self.bot.onboarding
            if onboarding is None:
                raise RuntimeError("onboarding service is not initialized")
            result = await onboarding.link_existing(
                to_target_user(member), seerr_user, actor=str(interaction.user)
            )
            await interaction.followup.send(ephemeral_text(result), ephemeral=True)
        except Exception as exc:
            log.exception("link-existing command failed")
            notifier = self.bot.notifier
            if notifier is not None:
                try:
                    await notifier.notify_admin(f"⚠️ `/link-existing` failed: {exc}")
                except Exception:
                    log.exception("could not notify admin about /link-existing failure")
            await interaction.followup.send(
                "Something went wrong while linking the member — an admin has been notified.",
                ephemeral=True,
            )
