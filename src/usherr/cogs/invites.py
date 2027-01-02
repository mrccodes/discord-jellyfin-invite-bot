"""Invite and manual-link slash commands."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from ..i18n import interaction_locale, translate
from . import ephemeral_text, is_guild_admin, remember_user_locale, to_target_user

if TYPE_CHECKING:
    from ..bot import UsherrBot

log = logging.getLogger("usherr.cogs.invites")


class InvitesCog(commands.Cog):
    def __init__(self, bot: UsherrBot) -> None:
        self.bot = bot

    def _command_failed_notice(self, command: str, exc: Exception) -> str:
        settings = getattr(self.bot, "settings", None)
        admin_locale = getattr(settings, "discord_locale", None)
        return translate(
            "cogs.notification.command_failed",
            locale=admin_locale if isinstance(admin_locale, str) else None,
            command=command,
            error=exc,
        )

    @app_commands.command(
        name="invite",
        description=app_commands.locale_str("commands.invite.description"),
    )
    @app_commands.describe(user=app_commands.locale_str("commands.invite.params.user"))
    @app_commands.guild_only()
    async def invite(
        self,
        interaction: discord.Interaction,
        user: discord.Member | None = None,
    ) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        locale = interaction_locale(interaction, getattr(self.bot, "settings", None))
        await remember_user_locale(self.bot, interaction, locale)
        admin_mode = user is not None
        try:
            if admin_mode and not is_guild_admin(interaction):
                await interaction.followup.send(
                    translate("cogs.invites.permission_required", locale=locale),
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
                locale=locale,
            )
            await interaction.followup.send(ephemeral_text(result, locale=locale), ephemeral=True)
        except Exception as exc:
            log.exception("invite command failed")
            notifier = self.bot.notifier
            if notifier is not None:
                try:
                    await notifier.notify_admin(self._command_failed_notice("invite", exc))
                except Exception:
                    log.exception("could not notify admin about /invite failure")
            await interaction.followup.send(
                translate("cogs.invites.create_failed", locale=locale),
                ephemeral=True,
            )

    @app_commands.command(
        name="link-existing",
        description=app_commands.locale_str("commands.link_existing.description"),
    )
    @app_commands.describe(
        member=app_commands.locale_str("commands.link_existing.params.member"),
        seerr_user=app_commands.locale_str("commands.link_existing.params.seerr_user"),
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
        locale = interaction_locale(interaction, getattr(self.bot, "settings", None))
        await remember_user_locale(self.bot, interaction, locale)
        try:
            onboarding = self.bot.onboarding
            if onboarding is None:
                raise RuntimeError("onboarding service is not initialized")
            result = await onboarding.link_existing(
                to_target_user(member),
                seerr_user,
                actor=str(interaction.user),
                locale=locale,
            )
            await interaction.followup.send(ephemeral_text(result, locale=locale), ephemeral=True)
        except Exception as exc:
            log.exception("link-existing command failed")
            notifier = self.bot.notifier
            if notifier is not None:
                try:
                    await notifier.notify_admin(self._command_failed_notice("link-existing", exc))
                except Exception:
                    log.exception("could not notify admin about /link-existing failure")
            await interaction.followup.send(
                translate("cogs.invites.link_failed", locale=locale),
                ephemeral=True,
            )
