"""Discord gateway event listeners for membership lifecycle and startup backfill."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import discord
from discord.ext import commands

from . import to_target_user

if TYPE_CHECKING:
    from ..bot import UsherrBot

log = logging.getLogger("usherr.cogs.listeners")


def _role_ids(member: Any) -> set[int]:
    ids: set[int] = set()
    for role in getattr(member, "roles", ()) or ():
        role_id = getattr(role, "id", role)
        try:
            ids.add(int(role_id))
        except (TypeError, ValueError):
            continue
    return ids


class ListenersCog(commands.Cog):
    def __init__(self, bot: UsherrBot) -> None:
        self.bot = bot
        self._backfilled = False

    def _guild_matches(self, member: discord.Member) -> bool:
        guild_id = self.bot.settings.guild_id
        if not guild_id:
            return True
        guild = getattr(member, "guild", None)
        return getattr(guild, "id", None) == guild_id

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        if self._backfilled:
            return
        self._backfilled = True
        try:
            onboarding = self.bot.onboarding
            if onboarding is not None:
                try:
                    await onboarding.backfill_hidden_channels()
                except Exception:
                    log.exception("could not backfill hidden invite channels")
                try:
                    await onboarding.backfill_role_swaps()
                except Exception:
                    log.exception("could not backfill onboarding role swaps")
        except Exception:
            log.exception("could not run startup backfill")

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        if member.bot or not self._guild_matches(member):
            return
        try:
            membership = self.bot.membership
            if membership is not None:
                await membership.on_member_join(to_target_user(member))
        except Exception:
            log.exception("on_member_join handler failed")

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        if not self._guild_matches(member):
            return
        try:
            membership = self.bot.membership
            if membership is not None:
                await membership.on_member_leave(to_target_user(member))
        except Exception:
            log.exception("on_member_remove handler failed")

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member) -> None:
        if not self._guild_matches(after):
            return
        before_roles = _role_ids(before)
        after_roles = _role_ids(after)
        removed = before_roles - after_roles
        if not removed or not (removed & set(self.bot.settings.watch_role_ids)):
            return
        try:
            membership = self.bot.membership
            if membership is not None:
                await membership.on_member_role_lost(
                    to_target_user(after),
                    removed,  # type: ignore[arg-type]
                    after_roles,  # type: ignore[arg-type]
                )
        except Exception:
            log.exception("on_member_update handler failed")
