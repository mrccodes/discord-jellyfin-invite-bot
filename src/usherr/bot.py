"""usherr Discord bot wiring: services, scheduler and slash command cogs."""

from __future__ import annotations

import logging

import aiohttp
import discord
from discord.ext import commands

from . import __version__
from .clients.jellyfin import JellyfinClient
from .clients.questorr import QuestorrClient
from .clients.seerr import SeerrClient
from .clients.webhooks import WebhookDeliveryClient, load_hooks
from .clients.wizarr import WizarrClient
from .clock import SystemClock
from .cogs.admin import AdminCog
from .cogs.invites import InvitesCog
from .cogs.listeners import ListenersCog
from .config import Settings
from .notifications import DiscordNotifier, Notifier
from .scheduler import Scheduler
from .services.access import AccessService
from .services.membership import MembershipService
from .services.onboarding import OnboardingService
from .services.webhooks import WebhookService
from .state import Repository

log = logging.getLogger("usherr")


class UsherrBot(commands.Bot):
    """Discord bot that wires settings, services, scheduler and cogs together."""

    def __init__(self, settings: Settings) -> None:
        intents = discord.Intents(guilds=True, members=settings.needs_member_intent)
        super().__init__(
            command_prefix="!",
            intents=intents,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        self.settings = settings
        self.session: aiohttp.ClientSession | None = None
        self.repo: Repository | None = None
        self.notifier: Notifier | None = None
        self.webhooks: WebhookService | None = None
        self.onboarding: OnboardingService | None = None
        self.membership: MembershipService | None = None
        self.access: AccessService | None = None
        self.scheduler: Scheduler | None = None

    async def setup_hook(self) -> None:
        settings = self.settings
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        self.session = aiohttp.ClientSession()

        clock = SystemClock()
        repo = Repository(settings.state_path)
        await repo.initialize()
        self.repo = repo

        wizarr = WizarrClient(self.session, settings)
        jellyfin = JellyfinClient(self.session, settings)
        seerr = SeerrClient(self.session, settings)
        questorr = QuestorrClient(self.session, settings)
        webhook_client = WebhookDeliveryClient(self.session)

        notifier = DiscordNotifier(self)
        self.notifier = notifier
        hooks = load_hooks(settings.webhooks_file)
        webhooks = WebhookService(repo, hooks, webhook_client, notifier, clock)
        await webhooks.recover_interrupted_gates()
        self.webhooks = webhooks

        onboarding = OnboardingService(
            settings,
            repo,
            wizarr,
            jellyfin,
            seerr,
            questorr,
            notifier,
            clock,
            webhooks,
        )
        self.onboarding = onboarding
        membership = MembershipService(settings, repo, notifier, clock, webhooks, onboarding)
        self.membership = membership
        access = AccessService(
            settings,
            repo,
            wizarr,
            jellyfin,
            seerr,
            questorr,
            notifier,
            clock,
            webhooks,
            onboarding,
        )
        self.access = access

        scheduler = Scheduler(
            settings.poll_interval,
            [
                onboarding.poll_invitations,
                access.run_maintenance,
                webhooks.drain_outbox,  # type: ignore[list-item]
            ],
        )
        self.scheduler = scheduler
        scheduler.start()

        await self.add_cog(InvitesCog(self))
        await self.add_cog(AdminCog(self))
        await self.add_cog(ListenersCog(self))

        if settings.guild_id:
            guild = discord.Object(id=settings.guild_id)
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
            log.info("slash commands synced to guild %s", settings.guild_id)
        else:
            await self.tree.sync()
            log.info("slash commands synced globally (may take up to an hour)")

        log.info("usherr %s ready", __version__)

    async def close(self) -> None:
        try:
            scheduler = self.scheduler
            if scheduler is not None:
                try:
                    await scheduler.stop()
                except Exception:
                    log.exception("error while stopping scheduler")
                self.scheduler = None

            repo = self.repo
            if repo is not None:
                try:
                    await repo.close()
                except Exception:
                    log.exception("error while closing repository")
                self.repo = None

            session = self.session
            if session is not None:
                try:
                    await session.close()
                except Exception:
                    log.exception("error while closing HTTP session")
                self.session = None
        finally:
            await super().close()


__all__ = ["UsherrBot"]
