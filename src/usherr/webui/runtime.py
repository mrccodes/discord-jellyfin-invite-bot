"""In-process runtime that boots the Web UI and manages the Discord bot task."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import logging
import os
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import aiohttp
import discord
import uvicorn

from .. import bot as bot_module
from ..bot import UsherrBot
from ..clients.webhooks import WebhookDeliveryClient, hooks_from_rows_with_errors
from ..clock import Clock, SystemClock
from ..config import ConfigError, Settings
from ..i18n import translate
from ..models import RelayFile
from ..notifications import DiscordNotifier, Notifier
from ..scheduler import Scheduler
from ..secrets import SecretStore
from ..services.webhooks import WebhookService
from ..settings_store import ConfigStore
from ..state import Repository
from .app import create_app
from .auth import SessionManager
from .jobs import JobManager

log = logging.getLogger("usherr.webui.runtime")

_KEY_SESSION_SECRET = "webui.session_secret"
_ORIGINAL_USHERR_BOT: Any = UsherrBot


def _resolve_bot_class() -> Any:
    """Resolve UsherrBot, honouring monkeypatched module attributes in tests."""
    candidate: Any = UsherrBot
    if candidate is _ORIGINAL_USHERR_BOT:
        candidate = getattr(bot_module, "UsherrBot", candidate)
    return candidate


_BOT_ERROR_DEFAULTS: dict[str, str] = {
    "api.system.botError.missingAccess": (
        "Discord rejected slash-command sync (403 / 50001 Missing Access): the bot is "
        "not in the configured guild or was invited without the `applications.commands` "
        "scope. In Setup -> Discord, click 'Check guild access & permissions' and "
        "re-invite with both `bot` and `applications.commands` scopes."
    ),
    "api.system.botError.unauthorized": (
        "Discord rejected the bot token (401 Unauthorized): copy a fresh token from "
        "Developer Portal -> Bot -> Reset Token and paste it in Setup -> Discord."
    ),
    "api.system.botError.privilegedIntents": (
        "Server Members Intent is required but not enabled in the Discord "
        "Developer Portal (Bot -> Privileged Gateway Intents -> Server Members Intent)."
    ),
}


def _friendly_bot_error_key(exc: BaseException) -> str | None:
    """Return the catalog key for a common Discord startup failure, if any."""
    if isinstance(exc, discord.Forbidden) and getattr(exc, "code", None) == 50001:
        return "api.system.botError.missingAccess"
    unauthorized_cls = getattr(discord, "Unauthorized", None)
    is_unauthorized = (
        (unauthorized_cls is not None and isinstance(exc, unauthorized_cls))
        or isinstance(exc, discord.LoginFailure)
        or (isinstance(exc, discord.HTTPException) and getattr(exc, "status", None) == 401)
    )
    if is_unauthorized:
        return "api.system.botError.unauthorized"
    if isinstance(exc, discord.PrivilegedIntentsRequired):
        return "api.system.botError.privilegedIntents"
    return None


def _friendly_bot_error(exc: BaseException, locale: str = "en") -> str:
    """Translate common Discord startup failures into actionable setup guidance."""
    key = _friendly_bot_error_key(exc)
    if key is not None:
        return translate(key, locale=locale, default=_BOT_ERROR_DEFAULTS[key])
    return f"{type(exc).__name__}: {exc}"


class RuntimeNotifier:
    """Notifier that delegates to the running Discord bot, or logs/no-ops."""

    def __init__(self, runtime: UsherrRuntime) -> None:
        self.runtime = runtime

    def _delegate(self) -> Notifier | None:
        bot = self.runtime.bot
        if bot is None:
            return None
        task = self.runtime.bot_task
        if task is not None and task.done():
            return None
        notifier = getattr(bot, "notifier", None)
        if notifier is not None and notifier is not self:
            return notifier  # type: ignore[no-any-return]
        inner: Notifier | None = getattr(bot, "_discord_notifier", None)
        if inner is None:
            inner = DiscordNotifier(bot)
            with contextlib.suppress(Exception):
                bot._discord_notifier = inner  # type: ignore[attr-defined]
        return inner

    async def send_dm(self, discord_id: str, text: str, files: Sequence[RelayFile] = ()) -> bool:
        delegate = self._delegate()
        if delegate is None:
            log.info("bot is not running; skipping DM to discord user %s", discord_id)
            return False
        return bool(await delegate.send_dm(discord_id, text, files))

    async def notify_admin(self, text: str) -> None:
        delegate = self._delegate()
        if delegate is None:
            log.info("admin notice (bot not running): %s", text)
            return
        await delegate.notify_admin(text)

    async def hide_invite_channel(self, discord_id: str) -> bool:
        delegate = self._delegate()
        if delegate is None:
            return False
        return bool(await delegate.hide_invite_channel(discord_id))

    async def swap_onboarding_roles(self, discord_id: str) -> bool:
        delegate = self._delegate()
        if delegate is None:
            return False
        return bool(await delegate.swap_onboarding_roles(discord_id))

    async def grant_default_role(self, discord_id: str) -> bool:
        delegate = self._delegate()
        if delegate is None:
            return False
        return bool(await delegate.grant_default_role(discord_id))

    async def kick_member(self, discord_id: str, reason: str = "") -> bool:
        delegate = self._delegate()
        if delegate is None:
            return False
        return bool(await delegate.kick_member(discord_id, reason))


class UsherrRuntime:
    """Owns shared services, the FastAPI app/uvicorn server and the bot task."""

    def __init__(self, bootstrap: Settings) -> None:
        self.bootstrap = bootstrap
        self.settings: Settings = bootstrap
        self.config_errors: list[str] = []
        self.webhook_errors: list[str] = []
        self.repo: Repository | None = None
        self.config_store: ConfigStore | None = None
        self.secrets: SecretStore | None = None
        self.session: aiohttp.ClientSession | None = None
        self.clock: Clock = SystemClock()
        self.webhook_client: WebhookDeliveryClient | None = None
        self.notifier: RuntimeNotifier = RuntimeNotifier(self)
        self.webhooks: WebhookService | None = None
        self.scheduler: Scheduler | None = None
        self.jobs: JobManager | None = None
        self.session_manager: SessionManager | None = None
        self.app: Any = None
        self.server: uvicorn.Server | None = None
        self.bot: UsherrBot | None = None
        self.bot_task: asyncio.Task[None] | None = None
        self.bot_state: str = "stopped"
        self.bot_error: str | None = None
        self.bot_error_key: str | None = None
        self._bot_ready: asyncio.Event = asyncio.Event()
        self._stop_event: asyncio.Event = asyncio.Event()
        self._stop_lock: asyncio.Lock = asyncio.Lock()
        self._server_task: asyncio.Task[None] | None = None
        self._background_tasks: set[asyncio.Task[Any]] = set()
        self._stopped: bool = False
        self.static_dir: Path | None = None

    def request_stop(self) -> None:
        """Signal the runtime to shut down from a signal handler or callback."""
        self._stop_event.set()

    @property
    def bot_running(self) -> bool:
        return self.bot_state == "running"

    async def _drain_outbox(self) -> None:
        if self.webhooks is not None:
            await self.webhooks.drain_outbox()

    async def is_setup_complete(self) -> bool:
        if self.config_store is None:
            return False
        try:
            return bool(await self.config_store.get_internal("webui.setup_complete", False))
        except Exception:
            log.exception("could not read setup completion state")
            return False

    async def _load_session_secret(self) -> str:
        store = self.config_store
        assert store is not None
        raw: Any = None
        try:
            raw = await store.get_internal(_KEY_SESSION_SECRET)
        except Exception:
            log.exception("could not read persisted session secret")
        secret_text = raw if isinstance(raw, str) and raw else ""
        if not secret_text:
            secret_text = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
            try:
                await store.set_internal(_KEY_SESSION_SECRET, secret_text)
            except Exception:
                log.exception("could not persist session secret")
        return secret_text

    async def start(self) -> None:
        self._stopped = False
        self._stop_event = asyncio.Event()
        self.config_errors = []
        self.webhook_errors = []
        self.session = aiohttp.ClientSession()
        repo = Repository(self.bootstrap.state_path)
        await repo.initialize()
        self.repo = repo
        self.secrets = SecretStore(self.bootstrap.encryption_key)
        self.clock = SystemClock()
        self.config_store = ConfigStore(repo, self.secrets, env=os.environ)
        self.settings = self.bootstrap
        try:
            self.settings = await self.config_store.initialize()
        except ConfigError as exc:
            self.config_errors = list(exc.errors)
            self.settings = self.bootstrap
            log.error(
                "configuration is invalid; booting the Web UI so setup can repair it: %s",
                "; ".join(self.config_errors),
            )

        secret_text = await self._load_session_secret()
        self.session_manager = SessionManager(secret_text.encode("utf-8"), repo)
        self.webhook_client = WebhookDeliveryClient(self.session)
        try:
            rows = await repo.list_webhooks(enabled_only=True)
            hooks, hook_errors = hooks_from_rows_with_errors(rows, secrets=self.secrets)
            self.webhook_errors = list(hook_errors)
            for error in hook_errors:
                log.error("invalid webhook configuration in database: %s", error)
        except Exception as exc:
            self.webhook_errors = [str(exc)]
            hooks = []
            log.error("could not load webhook configuration in database: %s", exc)
        self.webhooks = WebhookService(
            repo,
            hooks,
            self.webhook_client,
            self.notifier,
            self.clock,
            secrets=self.secrets,
        )
        try:
            await self.webhooks.refresh_from_db()
            if self.webhooks.load_errors:
                self.webhook_errors = list(self.webhooks.load_errors)
        except Exception as exc:
            self.webhook_errors.append(str(exc))
            log.error("could not reload webhooks from database: %s", exc)

        self.scheduler = Scheduler(
            self.settings.poll_interval,
            [self._drain_outbox],
        )
        self.scheduler.start()
        self.jobs = JobManager(self)
        self.app = create_app(self)
        config = uvicorn.Config(
            self.app,
            host="0.0.0.0",
            port=self.bootstrap.web_ui_port,
            log_level="info",
            access_log=False,
            lifespan="off",
        )
        self.server = uvicorn.Server(config)
        if await self.is_setup_complete():
            await self.start_bot()
        else:
            self.bot_state = "incomplete"

    async def reload_settings(self) -> None:
        store = self.config_store
        if store is not None:
            try:
                errors = await store.validate_current()
                if errors:
                    raise ConfigError(errors)
                self.settings = await store.get_settings()
                self.config_errors = []
            except ConfigError as exc:
                self.config_errors = list(exc.errors)
                log.warning(
                    "keeping last known good settings; configuration is invalid: %s",
                    "; ".join(self.config_errors),
                )
        if self.webhooks is not None:
            try:
                await self.webhooks.refresh_from_db()
                self.webhook_errors = list(self.webhooks.load_errors)
            except Exception as exc:
                log.error("could not reload webhooks from database: %s", exc)
        if self.scheduler is not None:
            self.scheduler.interval_seconds = self.settings.poll_interval
        if await self.is_setup_complete():
            if not self.config_errors:
                await self.restart_bot()
        else:
            await self.stop_bot()
            self.bot_state = "incomplete"

    async def reload_webhooks(self) -> None:
        if self.webhooks is None:
            return
        try:
            await self.webhooks.refresh_from_db()
            self.webhook_errors = list(self.webhooks.load_errors)
        except Exception as exc:
            self.webhook_errors = [str(exc)]
            log.error("could not reload webhooks from database: %s", exc)

    async def start_bot(self) -> None:
        if not await self.is_setup_complete():
            self._bot_ready.clear()
            self.bot_state = "incomplete"
            return
        if self.bot_task is not None and not self.bot_task.done():
            return
        self._bot_ready.clear()
        self.bot_state = "starting"
        self.bot_error = None
        self.bot_error_key = None
        try:
            bot_class = _resolve_bot_class()
            bot = bot_class(
                self.settings,
                session=self.session,
                repo=self.repo,
                clock=self.clock,
                notifier=self.notifier,
                webhooks=self.webhooks,
                scheduler=self.scheduler,
            )
        except Exception as exc:
            self.bot_state = "error"
            self.bot_error = f"{type(exc).__name__}: {exc}"
            self.bot_error_key = None
            log.exception("could not create Discord bot")
            return
        self.bot = bot
        self.bot_task = asyncio.create_task(self._run_bot(bot), name="usherr-bot")
        await asyncio.sleep(0)

    async def _run_bot(self, bot: UsherrBot) -> None:
        token = self.settings.discord_token
        try:
            async with bot:
                await bot.login(token)
                self._bot_ready.set()
                self.bot_state = "running"
                self.bot_error = None
                self.bot_error_key = None
                log.info("Discord bot connected and running")
                await bot.connect()
            self.bot_state = "stopped"
        except asyncio.CancelledError:
            self.bot_state = "stopped"
            raise
        except discord.PrivilegedIntentsRequired as exc:
            self.bot_state = "needs_intents"
            self.bot_error = _friendly_bot_error(exc)
            self.bot_error_key = _friendly_bot_error_key(exc)
            log.error("Discord bot failed to start: %s", self.bot_error)
        except Exception as exc:
            self.bot_state = "error"
            self.bot_error = _friendly_bot_error(exc)
            self.bot_error_key = _friendly_bot_error_key(exc)
            log.error("Discord bot failed to start: %s", self.bot_error)
        finally:
            if self.bot_state == "running":
                self.bot_state = "stopped"

    async def wait_for_bot_start(self, timeout: float = 10.0) -> None:
        """Wait briefly for the bot to log in or fail startup."""
        bot_task = self.bot_task
        if bot_task is None:
            return
        if self._bot_ready.is_set() or bot_task.done():
            return
        ready_waiter = asyncio.create_task(self._bot_ready.wait(), name="usherr-bot-ready-wait")
        tasks: set[asyncio.Task[Any]] = {ready_waiter, bot_task}
        try:
            await asyncio.wait(tasks, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
        finally:
            if not ready_waiter.done():
                ready_waiter.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await ready_waiter

    async def stop_bot(self) -> None:
        task = self.bot_task
        self.bot_task = None
        if task is not None:
            if not task.done():
                task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:
                log.exception("Discord bot task raised during shutdown")
        self.bot = None
        if self.scheduler is not None:
            self.scheduler.interval_seconds = self.settings.poll_interval
            self.scheduler.tasks = [self._drain_outbox]
        if self.bot_state != "incomplete":
            self.bot_state = "stopped"

    async def restart_bot(self) -> None:
        await self.stop_bot()
        await self.start_bot()

    async def run(self) -> None:
        await self.start()
        if self.server is None:
            raise RuntimeError("uvicorn server was not created")
        self._server_task = asyncio.create_task(self.server.serve(), name="usherr-webui")
        stop_waiter = asyncio.create_task(self._stop_event.wait(), name="usherr-stop-wait")
        try:
            await asyncio.wait(
                {self._server_task, stop_waiter},
                return_when=asyncio.FIRST_COMPLETED,
            )
        finally:
            if not stop_waiter.done():
                stop_waiter.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await stop_waiter
            await self.stop()

    async def stop(self) -> None:
        self._stop_event.set()
        async with self._stop_lock:
            if self._stopped:
                return
            self._stopped = True
            if self.server is not None:
                self.server.should_exit = True
            try:
                await self.stop_bot()
            finally:
                if self.jobs is not None:
                    try:
                        await self.jobs.shutdown()
                    except Exception:
                        log.exception("error while shutting down background jobs")
                for task in list(self._background_tasks):
                    if not task.done():
                        task.cancel()
                if self._background_tasks:
                    results = await asyncio.gather(*self._background_tasks, return_exceptions=True)
                    for result in results:
                        if isinstance(result, Exception) and not isinstance(
                            result, asyncio.CancelledError
                        ):
                            log.warning("background task ended during shutdown: %s", result)
                    self._background_tasks.clear()
                if self.scheduler is not None:
                    try:
                        await self.scheduler.stop()
                    except Exception:
                        log.exception("error while stopping scheduler")
                    self.scheduler = None
                server_task = self._server_task
                self._server_task = None
                if server_task is not None and not server_task.done():
                    try:
                        await asyncio.wait_for(asyncio.shield(server_task), timeout=5)
                    except (asyncio.CancelledError, Exception):
                        if not server_task.done():
                            server_task.cancel()
                        with contextlib.suppress(asyncio.CancelledError, Exception):
                            await server_task
                if self.session is not None:
                    try:
                        await self.session.close()
                    except Exception:
                        log.exception("error while closing HTTP session")
                    self.session = None
                if self.repo is not None:
                    try:
                        await self.repo.close()
                    except Exception:
                        log.exception("error while closing repository")
                    self.repo = None


__all__ = ["RuntimeNotifier", "UsherrRuntime"]
