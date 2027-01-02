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
from .clients.webhooks import WebhookDeliveryClient, hooks_from_rows
from .clients.wizarr import WizarrClient
from .clock import Clock, SystemClock
from .cogs.admin import AdminCog
from .cogs.invites import InvitesCog
from .cogs.listeners import ListenersCog
from .cogs.translator import CatalogTranslator
from .config import Settings
from .notifications import DiscordNotifier, Notifier
from .scheduler import Scheduler
from .secrets import SecretStore
from .services.access import AccessService
from .services.membership import MembershipService
from .services.onboarding import OnboardingService
from .services.webhooks import WebhookService
from .state import Repository

log = logging.getLogger("usherr")


class UsherrBot(commands.Bot):
    """Discord bot that wires settings, services, scheduler and cogs together."""

    def __init__(
        self,
        settings: Settings,
        *,
        session: aiohttp.ClientSession | None = None,
        repo: Repository | None = None,
        clock: Clock | None = None,
        notifier: Notifier | None = None,
        webhooks: WebhookService | None = None,
        scheduler: Scheduler | None = None,
    ) -> None:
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
        self._injected_session = session
        self._injected_repo = repo
        self._injected_clock = clock
        self._injected_notifier = notifier
        self._injected_webhooks = webhooks
        self._injected_scheduler = scheduler
        self._owns_session = session is None
        self._owns_repo = repo is None
        self._owns_scheduler = scheduler is None

    async def setup_hook(self) -> None:
        settings = self.settings
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        if self._injected_session is not None:
            self.session = self._injected_session
        else:
            self.session = aiohttp.ClientSession()

        clock: Clock = self._injected_clock or SystemClock()
        if self._injected_repo is not None:
            repo = self._injected_repo
            self._owns_repo = False
        else:
            repo = Repository(settings.state_path)
            await repo.initialize()
        self.repo = repo

        wizarr = WizarrClient(self.session, settings)
        jellyfin = JellyfinClient(self.session, settings)
        seerr = SeerrClient(self.session, settings)
        questorr = QuestorrClient(self.session, settings)
        webhook_client = WebhookDeliveryClient(self.session)

        if self._injected_notifier is not None:
            notifier = self._injected_notifier
        else:
            notifier = DiscordNotifier(self)
        self.notifier = notifier
        if self._injected_webhooks is not None:
            webhooks = self._injected_webhooks
        else:
            secrets = SecretStore(settings.encryption_key)
            webhook_rows = await repo.list_webhooks(enabled_only=True)
            try:
                hooks = hooks_from_rows(webhook_rows, secrets=secrets)
            except ValueError as exc:
                log.error("invalid webhook configuration in database: %s", exc)
                raise
            webhooks = WebhookService(repo, hooks, webhook_client, notifier, clock, secrets=secrets)
            await webhooks.reload_hooks()
        recover = getattr(webhooks, "recover_interrupted_gates", None)
        if callable(recover):
            await recover()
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

        if self._injected_scheduler is not None:
            scheduler = self._injected_scheduler
            self._owns_scheduler = False
            scheduler.interval_seconds = settings.poll_interval
            scheduler.tasks = [
                onboarding.poll_invitations,
                access.run_maintenance,
                webhooks.drain_outbox,  # type: ignore[list-item]
            ]
            self.scheduler = scheduler
            scheduler.start()
        else:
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

        await self.tree.set_translator(CatalogTranslator(lambda: self.settings))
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
                if self._owns_scheduler:
                    try:
                        await scheduler.stop()
                    except Exception:
                        log.exception("error while stopping scheduler")
                self.scheduler = None

            repo = self.repo
            if repo is not None:
                if self._owns_repo:
                    try:
                        await repo.close()
                    except Exception:
                        log.exception("error while closing repository")
                self.repo = None

            session = self.session
            if session is not None:
                if self._owns_session:
                    try:
                        await session.close()
                    except Exception:
                        log.exception("error while closing HTTP session")
                self.session = None
        finally:
            await super().close()


__all__ = ["UsherrBot"]
