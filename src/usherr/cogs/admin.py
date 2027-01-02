"""Admin lifecycle slash commands: kick, suspend/unsuspend, guestpass and unblock."""

from __future__ import annotations

import inspect
import logging
from typing import TYPE_CHECKING, Any, cast

import discord
from discord import app_commands
from discord.ext import commands

from ..duration import parse_duration
from ..i18n import interaction_locale, translate
from ..models import DmFailed, DurationError
from . import ephemeral_text, remember_user_locale, to_target_user

if TYPE_CHECKING:
    from ..bot import UsherrBot

log = logging.getLogger("usherr.cogs.admin")

_DURATION_DESCRIPTION = app_commands.locale_str("commands.shared.duration")
# The duration parser accepts an optional locale for localized DurationError
# messages; pass it through when the parser signature provides it.
_PARSE_WITH_LOCALE = "locale" in inspect.signature(parse_duration).parameters
_PARSE_DURATION_ANY = cast(Any, parse_duration)


class AdminCog(commands.Cog):
    def __init__(self, bot: UsherrBot) -> None:
        self.bot = bot

    def _parse_duration(self, duration: str, locale: str) -> Any:
        max_days = self.bot.settings.max_duration_days
        if _PARSE_WITH_LOCALE:
            return _PARSE_DURATION_ANY(duration, max_days=max_days, locale=locale)
        return parse_duration(duration, max_days=max_days)

    async def _handle_unexpected(
        self,
        interaction: discord.Interaction,
        command: str,
        exc: Exception,
        *,
        locale: str = "en",
    ) -> None:
        log.exception("%s command failed", command)
        notifier = self.bot.notifier
        if notifier is not None:
            settings = getattr(self.bot, "settings", None)
            admin_locale = getattr(settings, "discord_locale", None)
            try:
                notice = translate(
                    "cogs.notification.command_failed",
                    locale=admin_locale if isinstance(admin_locale, str) else None,
                    command=command,
                    error=exc,
                )
                await notifier.notify_admin(notice)
            except Exception:
                log.exception("could not notify admin about /%s failure", command)
        await interaction.followup.send(
            translate("cogs.admin.unexpected", locale=locale, command=command),
            ephemeral=True,
        )

    async def _parse(
        self, interaction: discord.Interaction, duration: str, locale: str = "en"
    ) -> Any | None:
        try:
            return self._parse_duration(duration, locale)
        except DurationError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return None

    @app_commands.command(
        name="kick",
        description=app_commands.locale_str("commands.kick.description"),
    )
    @app_commands.describe(
        member=app_commands.locale_str("commands.kick.params.member"),
        reason=app_commands.locale_str("commands.kick.params.reason"),
        confirm=app_commands.locale_str("commands.kick.params.confirm"),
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
        locale = interaction_locale(interaction, getattr(self.bot, "settings", None))
        await remember_user_locale(self.bot, interaction, locale)
        try:
            access = self.bot.access
            if access is None:
                raise RuntimeError("access service is not initialized")
            result = await access.kick(
                to_target_user(member),
                reason=reason,
                confirm=confirm,
                actor=str(interaction.user),
                locale=locale,
            )
            await interaction.followup.send(ephemeral_text(result, locale=locale), ephemeral=True)
        except Exception as exc:
            await self._handle_unexpected(interaction, "kick", exc, locale=locale)

    @app_commands.command(
        name="suspend",
        description=app_commands.locale_str("commands.suspend.description"),
    )
    @app_commands.describe(
        member=app_commands.locale_str("commands.suspend.params.member"),
        duration=_DURATION_DESCRIPTION,
        reason=app_commands.locale_str("commands.suspend.params.reason"),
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
        locale = interaction_locale(interaction, getattr(self.bot, "settings", None))
        await remember_user_locale(self.bot, interaction, locale)
        try:
            td = await self._parse(interaction, duration, locale)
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
                locale=locale,
            )
            await interaction.followup.send(ephemeral_text(result, locale=locale), ephemeral=True)
        except Exception as exc:
            await self._handle_unexpected(interaction, "suspend", exc, locale=locale)

    @app_commands.command(
        name="unsuspend",
        description=app_commands.locale_str("commands.unsuspend.description"),
    )
    @app_commands.describe(member=app_commands.locale_str("commands.unsuspend.params.member"))
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def unsuspend(self, interaction: discord.Interaction, member: discord.Member) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        locale = interaction_locale(interaction, getattr(self.bot, "settings", None))
        await remember_user_locale(self.bot, interaction, locale)
        try:
            access = self.bot.access
            if access is None:
                raise RuntimeError("access service is not initialized")
            result = await access.unsuspend(
                to_target_user(member), actor=str(interaction.user), locale=locale
            )
            await interaction.followup.send(ephemeral_text(result, locale=locale), ephemeral=True)
        except Exception as exc:
            await self._handle_unexpected(interaction, "unsuspend", exc, locale=locale)

    @app_commands.command(
        name="guestpass",
        description=app_commands.locale_str("commands.guestpass.description"),
    )
    @app_commands.describe(
        member=app_commands.locale_str("commands.guestpass.params.member"),
        duration=_DURATION_DESCRIPTION,
        reason=app_commands.locale_str("commands.guestpass.params.reason"),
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
        locale = interaction_locale(interaction, getattr(self.bot, "settings", None))
        await remember_user_locale(self.bot, interaction, locale)
        try:
            td = await self._parse(interaction, duration, locale)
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
                locale=locale,
            )
            await interaction.followup.send(ephemeral_text(result, locale=locale), ephemeral=True)
        except DmFailed:
            await interaction.followup.send(
                translate("cogs.admin.dm_failed", locale=locale, command="guestpass"),
                ephemeral=True,
            )
        except Exception as exc:
            await self._handle_unexpected(interaction, "guestpass", exc, locale=locale)

    @app_commands.command(
        name="unblock",
        description=app_commands.locale_str("commands.unblock.description"),
    )
    @app_commands.describe(member=app_commands.locale_str("commands.unblock.params.member"))
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def unblock(self, interaction: discord.Interaction, member: discord.Member) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        locale = interaction_locale(interaction, getattr(self.bot, "settings", None))
        await remember_user_locale(self.bot, interaction, locale)
        try:
            access = self.bot.access
            if access is None:
                raise RuntimeError("access service is not initialized")
            result = await access.unblock(
                to_target_user(member), actor=str(interaction.user), locale=locale
            )
            await interaction.followup.send(ephemeral_text(result, locale=locale), ephemeral=True)
        except Exception as exc:
            await self._handle_unexpected(interaction, "unblock", exc, locale=locale)


__all__ = ["AdminCog"]
