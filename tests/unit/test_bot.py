from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord.ext import commands

import usherr.bot as bot_module
from usherr import __version__
from usherr.bot import UsherrBot
from usherr.clock import SystemClock
from usherr.config import Settings


def _patch_setup(monkeypatch, *, hooks=None, rows=None, load_error: Exception | None = None):
    session = MagicMock(name="session")
    session.close = AsyncMock()
    repo = MagicMock(name="repo")
    repo.initialize = AsyncMock()
    repo.close = AsyncMock()
    webhook_rows = rows if rows is not None else []
    repo.list_webhooks = AsyncMock(return_value=webhook_rows)
    clients = {
        name: MagicMock(name=name)
        for name in (
            "WizarrClient",
            "JellyfinClient",
            "SeerrClient",
            "QuestorrClient",
            "WebhookDeliveryClient",
        )
    }
    notifier = MagicMock(name="notifier")
    notifier.notify_admin = AsyncMock()
    webhooks = MagicMock(name="webhooks")
    webhooks.reload_hooks = AsyncMock()
    webhooks.recover_interrupted_gates = AsyncMock(return_value=0)
    webhooks.drain_outbox = AsyncMock()
    onboarding = MagicMock(name="onboarding")
    onboarding.poll_invitations = AsyncMock()
    membership = MagicMock(name="membership")
    access = MagicMock(name="access")
    access.run_maintenance = AsyncMock()
    scheduler = MagicMock(name="scheduler")
    scheduler.start = MagicMock()
    scheduler.stop = AsyncMock()
    invites_cog = MagicMock(name="invites_cog")
    admin_cog = MagicMock(name="admin_cog")
    listeners_cog = MagicMock(name="listeners_cog")

    monkeypatch.setattr(
        bot_module, "aiohttp", SimpleNamespace(ClientSession=MagicMock(return_value=session))
    )
    monkeypatch.setattr(bot_module, "Repository", MagicMock(return_value=repo))
    for name, obj in clients.items():
        monkeypatch.setattr(bot_module, name, MagicMock(return_value=obj))
    monkeypatch.setattr(bot_module, "DiscordNotifier", MagicMock(return_value=notifier))
    secrets_store = MagicMock(name="secrets_store")
    monkeypatch.setattr(bot_module, "SecretStore", MagicMock(return_value=secrets_store))
    hooks_loader = MagicMock(return_value=hooks or [], side_effect=load_error)
    monkeypatch.setattr(bot_module, "hooks_from_rows", hooks_loader)
    monkeypatch.setattr(bot_module, "WebhookService", MagicMock(return_value=webhooks))
    monkeypatch.setattr(bot_module, "OnboardingService", MagicMock(return_value=onboarding))
    monkeypatch.setattr(bot_module, "MembershipService", MagicMock(return_value=membership))
    monkeypatch.setattr(bot_module, "AccessService", MagicMock(return_value=access))
    monkeypatch.setattr(bot_module, "Scheduler", MagicMock(return_value=scheduler))
    monkeypatch.setattr(bot_module, "InvitesCog", MagicMock(return_value=invites_cog))
    monkeypatch.setattr(bot_module, "AdminCog", MagicMock(return_value=admin_cog))
    monkeypatch.setattr(bot_module, "ListenersCog", MagicMock(return_value=listeners_cog))
    return SimpleNamespace(
        session=session,
        repo=repo,
        clients=clients,
        notifier=notifier,
        rows=webhook_rows,
        secrets_store=secrets_store,
        hooks_from_rows=hooks_loader,
        webhooks=webhooks,
        onboarding=onboarding,
        membership=membership,
        access=access,
        scheduler=scheduler,
        invites_cog=invites_cog,
        admin_cog=admin_cog,
        listeners_cog=listeners_cog,
    )


def _prepare_bot(monkeypatch, settings) -> tuple[UsherrBot, SimpleNamespace]:
    bot = UsherrBot(settings)
    monkeypatch.setattr(bot, "add_cog", AsyncMock())
    monkeypatch.setattr(bot.tree, "sync", AsyncMock(return_value=[]))
    monkeypatch.setattr(bot.tree, "copy_global_to", MagicMock())
    deps = _patch_setup(monkeypatch)
    return bot, deps


@pytest.mark.parametrize("needs_intent", [True, False])
def test_intents_calculation_and_initial_attributes(
    make_settings, monkeypatch, needs_intent: bool
) -> None:
    monkeypatch.setattr(Settings, "needs_member_intent", property(lambda self: needs_intent))
    settings = make_settings()
    bot = UsherrBot(settings)
    assert bot.settings is settings
    assert bot.intents.guilds is True
    assert bot.intents.members is needs_intent
    assert bot.command_prefix == "!"
    assert bot.session is None
    assert bot.repo is None
    assert bot.notifier is None
    assert bot.webhooks is None
    assert bot.onboarding is None
    assert bot.membership is None
    assert bot.access is None
    assert bot.scheduler is None


async def test_setup_hook_wires_services_scheduler_cogs_and_guild_sync(
    make_settings, monkeypatch, caplog
) -> None:
    settings = make_settings(guild_id=987654321)
    bot, deps = _prepare_bot(monkeypatch, settings)
    hooks = [MagicMock(name="hook")]
    rows = [{"id": 1, "name": "hook"}]

    deps = _patch_setup(monkeypatch, hooks=hooks, rows=rows)
    monkeypatch.setattr(bot, "add_cog", AsyncMock())
    monkeypatch.setattr(bot.tree, "sync", AsyncMock(return_value=[]))
    monkeypatch.setattr(bot.tree, "copy_global_to", MagicMock())

    with caplog.at_level(logging.INFO, logger="usherr"):
        await bot.setup_hook()

    assert settings.data_dir.exists()
    bot_module.aiohttp.ClientSession.assert_called_once_with()
    assert bot.session is deps.session
    bot_module.Repository.assert_called_once_with(settings.state_path)
    deps.repo.initialize.assert_awaited_once()
    assert bot.repo is deps.repo
    for name in (
        "WizarrClient",
        "JellyfinClient",
        "SeerrClient",
        "QuestorrClient",
    ):
        getattr(bot_module, name).assert_called_once_with(deps.session, settings)
    bot_module.WebhookDeliveryClient.assert_called_once_with(deps.session)
    bot_module.DiscordNotifier.assert_called_once_with(bot)
    assert bot.notifier is deps.notifier
    deps.repo.list_webhooks.assert_awaited_once_with(enabled_only=True)
    bot_module.SecretStore.assert_called_once_with(settings.encryption_key)
    deps.hooks_from_rows.assert_called_once_with(deps.rows, secrets=deps.secrets_store)
    webhook_call = bot_module.WebhookService.call_args
    webhook_args = webhook_call.args
    assert webhook_args[0] is deps.repo
    assert webhook_args[1] is hooks
    assert webhook_args[2] is deps.clients["WebhookDeliveryClient"]
    assert webhook_args[3] is deps.notifier
    assert isinstance(webhook_args[4], SystemClock)
    assert webhook_call.kwargs["secrets"] is deps.secrets_store
    deps.webhooks.reload_hooks.assert_awaited_once()
    deps.webhooks.recover_interrupted_gates.assert_awaited_once()
    assert bot.webhooks is deps.webhooks

    onboarding_args = bot_module.OnboardingService.call_args.args
    assert onboarding_args[:8] == (
        settings,
        deps.repo,
        deps.clients["WizarrClient"],
        deps.clients["JellyfinClient"],
        deps.clients["SeerrClient"],
        deps.clients["QuestorrClient"],
        deps.notifier,
        webhook_args[4],
    )
    assert onboarding_args[8] is deps.webhooks
    assert bot.onboarding is deps.onboarding

    membership_args = bot_module.MembershipService.call_args.args
    assert membership_args == (
        settings,
        deps.repo,
        deps.notifier,
        webhook_args[4],
        deps.webhooks,
        deps.onboarding,
    )
    assert bot.membership is deps.membership

    access_args = bot_module.AccessService.call_args.args
    assert access_args[:6] == (
        settings,
        deps.repo,
        deps.clients["WizarrClient"],
        deps.clients["JellyfinClient"],
        deps.clients["SeerrClient"],
        deps.clients["QuestorrClient"],
    )
    assert access_args[6:10] == (deps.notifier, webhook_args[4], deps.webhooks, deps.onboarding)
    assert bot.access is deps.access

    bot_module.Scheduler.assert_called_once()
    sched_args = bot_module.Scheduler.call_args.args
    assert sched_args[0] == settings.poll_interval
    assert sched_args[1] == [
        deps.onboarding.poll_invitations,
        deps.access.run_maintenance,
        deps.webhooks.drain_outbox,
    ]
    deps.scheduler.start.assert_called_once_with()
    assert bot.scheduler is deps.scheduler

    assert bot.add_cog.await_count == 3
    assert [call.args[0] for call in bot.add_cog.await_args_list] == [
        deps.invites_cog,
        deps.admin_cog,
        deps.listeners_cog,
    ]

    bot.tree.copy_global_to.assert_called_once()
    guild = bot.tree.copy_global_to.call_args.kwargs["guild"]
    assert guild.id == settings.guild_id
    bot.tree.sync.assert_awaited_once()
    assert bot.tree.sync.await_args.kwargs["guild"].id == settings.guild_id
    assert f"usherr {__version__} ready" in caplog.text
    assert "Server Members Intent" not in caplog.text


async def test_setup_hook_syncs_globally_when_no_guild_id(make_settings, monkeypatch) -> None:
    settings = make_settings(guild_id=None)
    bot, deps = _prepare_bot(monkeypatch, settings)
    await bot.setup_hook()
    bot.tree.copy_global_to.assert_not_called()
    bot.tree.sync.assert_awaited_once_with()
    deps.scheduler.start.assert_called_once()


async def test_setup_hook_registers_catalog_translator_before_sync(
    make_settings, monkeypatch
) -> None:
    settings = make_settings(discord_locale="de-DE")
    bot, _ = _prepare_bot(monkeypatch, settings)
    order: list[str] = []
    translator_ctor = MagicMock(return_value=MagicMock(name="translator"))
    monkeypatch.setattr(bot_module, "CatalogTranslator", translator_ctor)

    async def fake_set_translator(translator) -> None:
        order.append("set_translator")

    def fake_copy_global_to(*args, **kwargs) -> None:
        order.append("copy_global_to")

    async def fake_sync(*args, **kwargs) -> list:
        order.append("sync")
        return []

    monkeypatch.setattr(bot.tree, "set_translator", fake_set_translator)
    monkeypatch.setattr(bot.tree, "copy_global_to", fake_copy_global_to)
    monkeypatch.setattr(bot.tree, "sync", fake_sync)

    await bot.setup_hook()

    assert order == ["set_translator", "copy_global_to", "sync"]
    accessor = translator_ctor.call_args.args[0]
    assert callable(accessor)
    assert accessor() is settings


async def test_setup_hook_propagates_invalid_webhooks_config(
    make_settings, monkeypatch, caplog
) -> None:
    settings = make_settings()
    bot = UsherrBot(settings)
    monkeypatch.setattr(bot, "add_cog", AsyncMock())
    monkeypatch.setattr(bot.tree, "sync", AsyncMock(return_value=[]))
    monkeypatch.setattr(bot.tree, "copy_global_to", MagicMock())
    deps = _patch_setup(monkeypatch, load_error=ValueError(["bad hook config"]))
    with (
        caplog.at_level(logging.ERROR, logger="usherr"),
        pytest.raises(ValueError, match="bad hook config"),
    ):
        await bot.setup_hook()
    assert "invalid webhook configuration in database" in caplog.text
    deps.scheduler.start.assert_not_called()
    bot.add_cog.assert_not_awaited()
    bot.tree.sync.assert_not_awaited()


async def test_close_stops_scheduler_repo_session_and_super_even_on_errors(
    make_settings, monkeypatch
) -> None:
    bot = UsherrBot(make_settings())
    order: list[str] = []

    async def stop_scheduler() -> None:
        order.append("scheduler")
        raise RuntimeError("scheduler stop failed")

    async def close_repo() -> None:
        order.append("repo")
        raise RuntimeError("repo close failed")

    async def close_session() -> None:
        order.append("session")
        raise RuntimeError("session close failed")

    scheduler = MagicMock()
    scheduler.stop = AsyncMock(side_effect=stop_scheduler)
    repo = MagicMock()
    repo.close = AsyncMock(side_effect=close_repo)
    session = MagicMock()
    session.close = AsyncMock(side_effect=close_session)
    bot.scheduler = scheduler
    bot.repo = repo
    bot.session = session

    async def fake_parent_close(self) -> None:
        order.append("super")

    monkeypatch.setattr(commands.Bot, "close", fake_parent_close)
    await bot.close()
    assert order == ["scheduler", "repo", "session", "super"]
    assert bot.scheduler is None
    assert bot.repo is None
    assert bot.session is None


async def test_close_clears_resources_on_clean_shutdown(make_settings, monkeypatch) -> None:
    bot = UsherrBot(make_settings())
    scheduler = MagicMock()
    scheduler.stop = AsyncMock()
    repo = MagicMock()
    repo.close = AsyncMock()
    session = MagicMock()
    session.close = AsyncMock()
    bot.scheduler = scheduler
    bot.repo = repo
    bot.session = session
    parent_close = AsyncMock()
    monkeypatch.setattr(commands.Bot, "close", parent_close)
    await bot.close()
    scheduler.stop.assert_awaited_once()
    repo.close.assert_awaited_once()
    session.close.assert_awaited_once()
    parent_close.assert_awaited_once()
    assert bot.scheduler is None and bot.repo is None and bot.session is None
