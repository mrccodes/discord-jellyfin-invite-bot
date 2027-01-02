from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import discord
import pytest

import usherr.__main__ as cli
import usherr.webui.runtime as runtime_module
from usherr.config import Settings, load_bootstrap_settings
from usherr.state import Repository
from usherr.webui.runtime import RuntimeNotifier, UsherrRuntime


def _set_env(
    monkeypatch: pytest.MonkeyPatch,
    env: dict[str, str],
    *,
    extra: dict[str, str] | None = None,
) -> None:
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    for key, value in (extra or {}).items():
        monkeypatch.setenv(key, value)


def _clear_required_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for name in (
        "DISCORD_TOKEN",
        "GUILD_ID",
        "INVITES_CHANNEL_ID",
        "HIDE_INVITE_CHANNEL",
        "AUTO_INVITE",
        "USER_DEFAULT_DISCORD_ROLE_ID",
        "ALLOWED_ROLE_IDS",
        "ADMIN_CHANNEL_ID",
        "WIZARR_URL",
        "WIZARR_PUBLIC_URL",
        "WIZARR_API_KEY",
        "WIZARR_SERVER_IDS",
        "WIZARR_LIBRARY_IDS",
        "WIZARR_EXPIRES_DAYS",
        "WIZARR_DURATION",
        "WIZARR_ALLOW_DOWNLOADS",
        "WIZARR_ALLOW_LIVE_TV",
        "JELLYFIN_URL",
        "JELLYFIN_API_KEY",
        "SEERR_URL",
        "SEERR_API_KEY",
        "QUESTORR_URL",
        "QUESTORR_USERNAME",
        "QUESTORR_PASSWORD",
        "POLL_INTERVAL",
        "USHERR_ENCRYPTION_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("WEB_UI_PORT", raising=False)
    monkeypatch.setenv("LOG_LEVEL", "INFO")


class FakeBotBase:
    instances: list[FakeBotBase] = []
    login_error: BaseException | None = None

    def __init__(self, settings: Any, **kwargs: Any) -> None:
        self.settings = settings
        self.kwargs = kwargs
        self.notifier: Any = None
        self.closed = False
        self.logged_in_token: str | None = None
        self.__class__.instances.append(self)

    async def __aenter__(self) -> FakeBotBase:
        return self

    async def __aexit__(self, *args: Any) -> None:
        self.closed = True

    async def login(self, token: str) -> None:
        if self.__class__.login_error is not None:
            raise self.__class__.login_error
        self.logged_in_token = token

    async def connect(self) -> None:
        await asyncio.sleep(0)


class LongRunningBot(FakeBotBase):
    gate: asyncio.Event = asyncio.Event()

    async def connect(self) -> None:
        await self.__class__.gate.wait()


class RaisingIntentsBot(FakeBotBase):
    login_error = discord.PrivilegedIntentsRequired(None)


class RaisingLoginBot(FakeBotBase):
    login_error = RuntimeError("gateway unavailable")


async def _wait_state(runtime: UsherrRuntime, state: str, timeout: float = 2.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while runtime.bot_state != state:
        if loop.time() > deadline:
            raise AssertionError(f"bot_state stayed {runtime.bot_state!r}, wanted {state!r}")
        await asyncio.sleep(0.005)


async def test_start_with_valid_env_boots_ui_and_stop_closes_resources(
    tmp_path: Path, base_env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_env(monkeypatch, base_env)
    bootstrap = load_bootstrap_settings()
    runtime = UsherrRuntime(bootstrap)
    await runtime.start()
    try:
        assert runtime.config_errors == []
        assert runtime.settings.discord_token == "test-discord-token"
        assert runtime.repo is not None
        assert runtime.config_store is not None
        assert runtime.secrets is not None
        assert runtime.session is not None
        assert runtime.webhook_client is not None
        assert runtime.webhooks is not None
        assert runtime.scheduler is not None and runtime.scheduler.running
        assert runtime.jobs is not None
        assert runtime.session_manager is not None
        assert runtime.app is not None
        assert runtime.server is not None
        assert runtime.bot_state == "incomplete"
        assert runtime.bot_running is False
        assert runtime.webhooks.hooks == []
        secret = await runtime.config_store.get_internal("webui.session_secret")
        assert isinstance(secret, str) and secret
        assert runtime.session_manager.secret == secret.encode("utf-8")

        import httpx

        transport = httpx.ASGITransport(app=runtime.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            session = await client.get("/api/session")
            assert session.status_code == 200
            assert session.json()["authenticated"] is False
            assert session.json()["bootstrapped"] is False
            assert session.json()["setup_complete"] is False
            assert (await client.get("/api/system/status")).status_code == 401
            bootstrap = await client.post(
                "/api/auth/bootstrap",
                json={"username": "admin", "password": "admin-password-123"},
            )
            assert bootstrap.status_code == 200, bootstrap.text
            assert bootstrap.json()["authenticated"] is True
            status = await client.get("/api/system/status")
            assert status.status_code == 200
            assert status.json()["setup_complete"] is False
    finally:
        await runtime.stop()
    assert runtime.session is None
    assert runtime.repo is None
    assert runtime.scheduler is None
    assert runtime.bot_task is None
    # Stopping twice is a harmless no-op.
    await runtime.stop()


async def test_start_with_invalid_config_and_invalid_webhooks_still_boots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_required_env(monkeypatch, tmp_path)
    bootstrap = load_bootstrap_settings()
    bootstrap.state_path.parent.mkdir(parents=True, exist_ok=True)
    seed_repo = Repository(bootstrap.state_path)
    await seed_repo.initialize()
    await seed_repo.create_webhook(
        name="broken-hook",
        enabled=1,
        url="ftp://not-valid",
        events='["user.mapped"]',
        headers="{}",
    )
    await seed_repo.close()

    runtime = UsherrRuntime(bootstrap)
    await runtime.start()
    try:
        assert runtime.config_errors
        assert any("discord.token" in error for error in runtime.config_errors)
        assert runtime.webhook_errors
        assert runtime.settings is bootstrap
        assert runtime.webhooks is not None
        assert runtime.webhooks.hooks == []
        assert runtime.bot_state == "incomplete"
        import httpx

        transport = httpx.ASGITransport(app=runtime.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            bootstrap = await client.post(
                "/api/auth/bootstrap",
                json={"username": "admin", "password": "admin-password-123"},
            )
            assert bootstrap.status_code == 200, bootstrap.text
            state = await client.get("/api/setup/state")
            assert state.status_code == 200
            body = state.json()
            assert body["checks"][0]["ok"] is False
            assert body["checks"][0]["errors"]
    finally:
        await runtime.stop()


async def test_reload_settings_starts_and_restarts_bot_with_injected_services(
    tmp_path: Path,
    base_env: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_env(monkeypatch, base_env)
    LongRunningBot.instances = []
    LongRunningBot.gate = asyncio.Event()
    monkeypatch.setattr(runtime_module, "UsherrBot", LongRunningBot)
    runtime = UsherrRuntime(load_bootstrap_settings())
    await runtime.start()
    try:
        assert runtime.bot_state == "incomplete"
        assert not await runtime.config_store.get_internal("webui.setup_complete")
        await runtime.config_store.set_internal("webui.setup_complete", True)

        await runtime.reload_settings()
        await _wait_state(runtime, "running")
        assert runtime.bot_running is True
        assert len(LongRunningBot.instances) == 1
        bot = LongRunningBot.instances[0]
        assert bot.settings is runtime.settings
        assert bot.kwargs["session"] is runtime.session
        assert bot.kwargs["repo"] is runtime.repo
        assert bot.kwargs["clock"] is runtime.clock
        assert bot.kwargs["notifier"] is runtime.notifier
        assert bot.kwargs["webhooks"] is runtime.webhooks
        assert bot.kwargs["scheduler"] is runtime.scheduler
        assert bot.logged_in_token == "test-discord-token"

        # Calling start_bot while running is a no-op.
        await runtime.start_bot()
        assert len(LongRunningBot.instances) == 1

        # A settings change reloads settings and gracefully restarts the bot.
        await runtime.config_store.set_value("discord.guild_id", 99999)
        await runtime.reload_settings()
        await _wait_state(runtime, "running")
        assert len(LongRunningBot.instances) == 2
        assert bot.closed is True
        assert runtime.settings.guild_id == 99999

        await runtime.restart_bot()
        await _wait_state(runtime, "running")
        assert len(LongRunningBot.instances) == 3

        await runtime.stop_bot()
        assert runtime.bot_state == "stopped"
        assert runtime.bot_task is None
        assert runtime.bot is None

        # Restarting while setup is incomplete stops the bot and marks incomplete.
        await runtime.config_store.set_internal("webui.setup_complete", False)
        await runtime.reload_settings()
        assert runtime.bot_state == "incomplete"
    finally:
        await runtime.stop()


async def test_reload_settings_keeps_last_good_on_invalid_config_and_bad_webhooks(
    tmp_path: Path,
    base_env: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_env(monkeypatch, base_env)
    monkeypatch.setattr(runtime_module, "UsherrBot", LongRunningBot)
    LongRunningBot.instances = []
    LongRunningBot.gate = asyncio.Event()
    runtime = UsherrRuntime(load_bootstrap_settings())
    await runtime.start()
    try:
        good_url = runtime.settings.wizarr_url
        assert good_url == "http://wizarr.local:5690"
        await runtime.repo.set_setting("wizarr.url", '"not-a-url"', source="ui")
        await runtime.reload_settings()
        assert runtime.config_errors
        assert runtime.settings.wizarr_url == good_url
        assert runtime.bot_state == "incomplete"

        # Valid update reloads webhooks from the database.
        await runtime.repo.set_setting("wizarr.url", '"http://wizarr.local:5690"', source="ui")
        await runtime.reload_settings()
        assert runtime.config_errors == []
        await runtime.repo.create_webhook(
            name="reload-hook",
            enabled=1,
            url="https://hooks.test/reload",
            events='["user.mapped"]',
            headers="{}",
        )
        await runtime.reload_webhooks()
        assert runtime.webhooks is not None
        assert [hook.name for hook in runtime.webhooks.hooks] == ["reload-hook"]

        # Invalid rows are rejected and logged without crashing the runtime.
        await runtime.repo.create_webhook(
            name="bad-reload-hook",
            enabled=1,
            url="ftp://bad",
            events='["user.mapped"]',
            headers="{}",
        )
        await runtime.reload_webhooks()
        assert runtime.webhook_errors
        assert runtime.reload_webhooks is not None
    finally:
        await runtime.stop()


async def test_bot_privileged_intents_and_login_errors(
    tmp_path: Path,
    base_env: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _set_env(monkeypatch, base_env)
    RaisingIntentsBot.instances = []
    monkeypatch.setattr(runtime_module, "UsherrBot", RaisingIntentsBot)
    runtime = UsherrRuntime(load_bootstrap_settings())
    await runtime.start()
    try:
        await runtime.config_store.set_internal("webui.setup_complete", True)
        with caplog.at_level(logging.ERROR, logger="usherr.webui.runtime"):
            await runtime.reload_settings()
            await _wait_state(runtime, "needs_intents")
        assert runtime.bot_error and "Server Members Intent" in runtime.bot_error
        assert "Server Members Intent" in caplog.text
        assert "Discord Developer Portal" in caplog.text
        await runtime.stop_bot()
        assert runtime.bot_state == "stopped"
    finally:
        await runtime.stop()

    RaisingLoginBot.instances = []
    monkeypatch.setattr(runtime_module, "UsherrBot", RaisingLoginBot)
    runtime2 = UsherrRuntime(load_bootstrap_settings())
    await runtime2.start()
    try:
        await runtime2.config_store.set_internal("webui.setup_complete", True)
        await runtime2.reload_settings()
        await _wait_state(runtime2, "error")
        assert runtime2.bot_error and "gateway unavailable" in runtime2.bot_error
    finally:
        await runtime2.stop()


async def test_friendly_bot_error_translations() -> None:
    forbidden = discord.Forbidden(
        SimpleNamespace(status=403, reason="Forbidden"),
        {"code": 50001, "message": "Missing Access"},
    )
    message = runtime_module._friendly_bot_error(forbidden)
    assert "50001 Missing Access" in message
    assert "Check guild access & permissions" in message
    assert "applications.commands" in message

    unauthorized = discord.HTTPException(
        SimpleNamespace(status=401, reason="Unauthorized"), "401: Unauthorized"
    )
    message = runtime_module._friendly_bot_error(unauthorized)
    assert "401 Unauthorized" in message
    assert "Reset Token" in message
    assert "Reset Token" in runtime_module._friendly_bot_error(
        discord.LoginFailure("Improper token has been passed.")
    )

    intents = discord.PrivilegedIntentsRequired(None)
    assert "Server Members Intent" in runtime_module._friendly_bot_error(intents)

    assert runtime_module._friendly_bot_error(RuntimeError("boom")) == "RuntimeError: boom"


def test_friendly_bot_error_catalog_key_and_request_localization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import usherr.i18n as i18n
    from usherr.webui.routers import bot_error_text

    monkeypatch.setattr(
        i18n,
        "_CATALOGS",
        {
            "en": {"api": {"system": {"botError": {"privilegedIntents": "EN-INTENTS"}}}},
            "qaa-QZ": {"api": {"system": {"botError": {"privilegedIntents": "QAA-INTENTS"}}}},
        },
    )
    exc = discord.PrivilegedIntentsRequired(None)
    assert runtime_module._friendly_bot_error_key(exc) == ("api.system.botError.privilegedIntents")
    assert runtime_module._friendly_bot_error(exc, locale="qaa-QZ") == "QAA-INTENTS"

    runtime = SimpleNamespace(
        bot_error="EN-INTENTS",
        bot_error_key="api.system.botError.privilegedIntents",
        settings=SimpleNamespace(default_locale="qaa-QZ"),
    )
    assert bot_error_text(runtime, locale="en") == "EN-INTENTS"
    assert bot_error_text(runtime, locale="fr") == "QAA-INTENTS"
    runtime.bot_error_key = None
    assert bot_error_text(runtime, locale="qaa-QZ") == "EN-INTENTS"
    assert bot_error_text(SimpleNamespace(bot_error=None), locale="qaa-QZ") is None


class RaisingForbiddenBot(FakeBotBase):
    login_error = discord.Forbidden(
        SimpleNamespace(status=403, reason="Forbidden"),
        {"code": 50001, "message": "Missing Access"},
    )


class HangingLoginBot(FakeBotBase):
    async def login(self, token: str) -> None:
        await asyncio.Event().wait()


async def test_bot_forbidden_50001_startup_sets_friendly_error(
    base_env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_env(monkeypatch, base_env)
    RaisingForbiddenBot.instances = []
    monkeypatch.setattr(runtime_module, "UsherrBot", RaisingForbiddenBot)
    runtime = UsherrRuntime(load_bootstrap_settings())
    await runtime.start()
    try:
        await runtime.config_store.set_internal("webui.setup_complete", True)
        await runtime.reload_settings()
        await runtime.wait_for_bot_start(timeout=2.0)
        assert runtime.bot_state == "error"
        assert runtime.bot_error and "50001 Missing Access" in runtime.bot_error
        assert "applications.commands" in runtime.bot_error
    finally:
        await runtime.stop()


async def test_wait_for_bot_start_returns_when_ready_or_timed_out(
    base_env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_env(monkeypatch, base_env)
    LongRunningBot.instances = []
    LongRunningBot.gate = asyncio.Event()
    monkeypatch.setattr(runtime_module, "UsherrBot", LongRunningBot)
    runtime = UsherrRuntime(load_bootstrap_settings())
    await runtime.start()
    try:
        await runtime.config_store.set_internal("webui.setup_complete", True)
        await runtime.start_bot()
        await runtime.wait_for_bot_start(timeout=2.0)
        assert runtime.bot_state == "running"
        assert runtime._bot_ready.is_set()
    finally:
        await runtime.stop()

    HangingLoginBot.instances = []
    monkeypatch.setattr(runtime_module, "UsherrBot", HangingLoginBot)
    runtime2 = UsherrRuntime(load_bootstrap_settings())
    await runtime2.start()
    try:
        await runtime2.config_store.set_internal("webui.setup_complete", True)
        await runtime2.start_bot()
        loop = asyncio.get_running_loop()
        started = loop.time()
        await runtime2.wait_for_bot_start(timeout=0.05)
        assert loop.time() - started < 1.0
        assert runtime2.bot_state == "starting"
    finally:
        await runtime2.stop()


async def test_bot_creation_error_and_start_bot_requires_setup(
    base_env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_env(monkeypatch, base_env)

    class BrokenBot:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            raise RuntimeError("cannot construct")

    monkeypatch.setattr(runtime_module, "UsherrBot", BrokenBot)
    runtime = UsherrRuntime(load_bootstrap_settings())
    await runtime.start()
    try:
        await runtime.config_store.set_internal("webui.setup_complete", False)
        await runtime.start_bot()
        assert runtime.bot_state == "incomplete"
        await runtime.config_store.set_internal("webui.setup_complete", True)
        await runtime.start_bot()
        assert runtime.bot_state == "error"
        assert runtime.bot_error and "cannot construct" in runtime.bot_error
        assert runtime.bot_task is None
    finally:
        await runtime.stop()


async def test_run_starts_uvicorn_and_stop_shuts_it_down(
    base_env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_env(monkeypatch, base_env)

    class FakeServer:
        def __init__(self, config: Any) -> None:
            self.config = config
            self.should_exit = False
            self.started = False

        async def serve(self) -> None:
            self.started = True
            while not self.should_exit:
                await asyncio.sleep(0.005)

    monkeypatch.setattr(runtime_module.uvicorn, "Server", FakeServer)
    runtime = UsherrRuntime(load_bootstrap_settings())
    run_task = asyncio.create_task(runtime.run())
    loop = asyncio.get_running_loop()
    deadline = loop.time() + 2
    while runtime.server is None or not getattr(runtime.server, "started", False):
        if loop.time() > deadline:
            raise AssertionError("runtime did not start")
        await asyncio.sleep(0.005)
    assert isinstance(runtime.server, FakeServer)
    assert runtime.server.config.port == 8701
    await runtime.stop()
    await asyncio.wait_for(run_task, timeout=2)
    assert isinstance(runtime.server, FakeServer)
    assert runtime.server.should_exit is True
    assert runtime.repo is None
    assert runtime.session is None


async def test_stop_is_idempotent_and_awaits_in_flight_cleanup(
    base_env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_env(monkeypatch, base_env)
    runtime = UsherrRuntime(load_bootstrap_settings())
    await runtime.start()
    started = asyncio.Event()
    release = asyncio.Event()
    close_calls = 0

    class SlowRepo:
        async def close(self) -> None:
            nonlocal close_calls
            close_calls += 1
            started.set()
            await release.wait()

    runtime.repo = SlowRepo()  # type: ignore[assignment]
    first = asyncio.create_task(runtime.stop())
    await asyncio.wait_for(started.wait(), timeout=2)
    second = asyncio.create_task(runtime.stop())
    await asyncio.sleep(0.01)
    assert not second.done()
    release.set()
    await asyncio.wait_for(asyncio.gather(first, second), timeout=2)
    assert close_calls == 1
    assert runtime.session is None
    assert runtime.repo is None
    assert runtime.scheduler is None
    await runtime.stop()


def test_signal_handler_requests_stop_without_scheduling_stop() -> None:
    callbacks: list[Any] = []

    class FakeLoop:
        def add_signal_handler(self, sig: Any, callback: Any) -> None:
            callbacks.append(callback)

    class FakeRuntime:
        def __init__(self) -> None:
            self.requested = 0
            self.stopped = 0

        def request_stop(self) -> None:
            self.requested += 1

        async def stop(self) -> None:
            self.stopped += 1

    runtime = FakeRuntime()
    loop = FakeLoop()
    cli._install_signal_handlers(runtime, loop)  # type: ignore[arg-type]
    assert len(callbacks) == 2
    for callback in callbacks:
        callback()
    assert runtime.requested == 2
    assert runtime.stopped == 0


async def test_session_secret_persists_across_restarts(
    base_env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_env(monkeypatch, base_env)
    bootstrap = load_bootstrap_settings()
    first = UsherrRuntime(bootstrap)
    await first.start()
    secret = first.session_manager.secret
    assert secret
    await first.stop()
    second = UsherrRuntime(bootstrap)
    await second.start()
    try:
        assert second.session_manager is not None
        assert second.session_manager.secret == secret
    finally:
        await second.stop()


def test_cli_default_starts_runtime_and_installs_signal_handlers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bootstrap = Settings(data_dir=tmp_path / "data")
    created: list[Any] = []
    signals: list[Any] = []
    logging_levels: list[str] = []

    class FakeRuntime:
        def __init__(self, passed: Settings) -> None:
            self.bootstrap = passed
            self.ran = False
            self.stopped = False
            created.append(self)

        async def run(self) -> None:
            self.ran = True

        async def stop(self) -> None:
            self.stopped = True

    monkeypatch.setattr(cli, "load_bootstrap_settings", lambda **kwargs: bootstrap)
    monkeypatch.setattr(
        cli,
        "_initialize_store",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("runtime path must not call _initialize_store")
        ),
    )
    monkeypatch.setattr(runtime_module, "UsherrRuntime", FakeRuntime)
    monkeypatch.setattr("usherr.logging_setup.configure_logging", logging_levels.append)
    monkeypatch.setattr(
        cli, "_install_signal_handlers", lambda runtime, loop: signals.append(runtime)
    )
    assert cli.main([]) == 0
    assert len(created) == 1
    assert created[0].bootstrap is bootstrap
    assert created[0].ran is True
    assert logging_levels == [bootstrap.log_level]
    assert signals == [created[0]]
    assert created[0].stopped is False


async def test_runtime_notifier_delegates_and_no_ops_without_bot(
    base_env: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _set_env(monkeypatch, base_env)
    runtime = UsherrRuntime(load_bootstrap_settings())
    notifier = runtime.notifier
    assert isinstance(notifier, RuntimeNotifier)

    with caplog.at_level(logging.INFO, logger="usherr.webui.runtime"):
        assert await notifier.send_dm("123", "hello") is False
        await notifier.notify_admin("admin alert")
        assert await notifier.hide_invite_channel("123") is False
        assert await notifier.swap_onboarding_roles("123") is False
        assert await notifier.grant_default_role("123") is False
        assert await notifier.kick_member("123", "reason") is False
    assert "skipping DM" in caplog.text
    assert "admin notice" in caplog.text

    class FakeDelegate:
        def __init__(self) -> None:
            self.calls: list[tuple[Any, ...]] = []

        async def send_dm(self, discord_id: str, text: str, files: Any = ()) -> bool:
            self.calls.append(("dm", discord_id, text))
            return True

        async def notify_admin(self, text: str) -> None:
            self.calls.append(("admin", text))

        async def hide_invite_channel(self, discord_id: str) -> bool:
            self.calls.append(("hide", discord_id))
            return True

        async def swap_onboarding_roles(self, discord_id: str) -> bool:
            self.calls.append(("swap", discord_id))
            return True

        async def grant_default_role(self, discord_id: str) -> bool:
            self.calls.append(("grant", discord_id))
            return True

        async def kick_member(self, discord_id: str, reason: str = "") -> bool:
            self.calls.append(("kick", discord_id, reason))
            return True

    delegate = FakeDelegate()
    runtime.bot = SimpleNamespace(notifier=delegate)
    assert await notifier.send_dm("123", "hello") is True
    await notifier.notify_admin("alert")
    assert await notifier.hide_invite_channel("123") is True
    assert await notifier.swap_onboarding_roles("123") is True
    assert await notifier.grant_default_role("123") is True
    assert await notifier.kick_member("123", "why") is True
    assert delegate.calls == [
        ("dm", "123", "hello"),
        ("admin", "alert"),
        ("hide", "123"),
        ("swap", "123"),
        ("grant", "123"),
        ("kick", "123", "why"),
    ]

    # If bot.notifier is the runtime notifier itself, a DiscordNotifier wrapper
    # is created lazily and cached on the bot.
    inner = FakeDelegate()
    bot_with_self = SimpleNamespace(notifier=notifier, _discord_notifier=inner)
    runtime.bot = bot_with_self
    assert await notifier.grant_default_role("55") is True
    assert inner.calls == [("grant", "55")]

    # When the bot task is done, the runtime notifier no-ops again.
    runtime.bot_task = asyncio.create_task(asyncio.sleep(0))
    await runtime.bot_task
    assert await notifier.send_dm("123", "hello") is False
