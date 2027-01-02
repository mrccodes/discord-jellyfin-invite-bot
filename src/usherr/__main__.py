"""CLI entry point for usherr."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import importlib
import logging
import os
import signal
import sys
from collections.abc import Sequence
from typing import Any

import discord

from . import __version__
from .clients.webhooks import hooks_from_rows_with_errors
from .config import ConfigError, Settings, load_bootstrap_settings
from .i18n import resolve_locale_tag, translate
from .secrets import SecretStore
from .settings_store import ConfigStore
from .state import Repository

log = logging.getLogger("usherr")


def cli_locale() -> str:
    """Resolve the CLI output locale from ``USHERR_LOCALE`` (falls back to ``en``).

    CLI output is independent of the stored ``webui.default_locale`` and
    ``discord.locale`` settings.
    """
    return resolve_locale_tag(os.environ.get("USHERR_LOCALE"))


def _build_parser(locale: str = "en") -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="usherr",
        description=translate(
            "cli.parser.description",
            locale=locale,
            default="usherr - Discord media access lifecycle bot",
        ),
    )
    parser.add_argument(
        "--version",
        action="store_true",
        help=translate(
            "cli.parser.versionHelp",
            locale=locale,
            default="Print the usherr version and exit.",
        ),
    )
    parser.add_argument(
        "--check-config",
        action="store_true",
        help=translate(
            "cli.parser.checkConfigHelp",
            locale=locale,
            default="Validate bootstrap env and database settings and exit.",
        ),
    )
    return parser


def _print_config_errors(errors: Sequence[str], locale: str = "en") -> None:
    print(
        translate(
            "cli.configError.header",
            locale=locale,
            default="Configuration error:",
        ),
        file=sys.stderr,
    )
    for error in errors:
        print(f" - {error}", file=sys.stderr)


async def _initialize_store(bootstrap: Settings, locale: str = "en") -> Settings:
    secrets = SecretStore(bootstrap.encryption_key)
    repo = Repository(bootstrap.state_path)
    await repo.initialize()
    try:
        store = ConfigStore(repo, secrets, env=os.environ)
        return await store.initialize(locale=locale)
    finally:
        await repo.close()


async def _validate_db_webhooks(bootstrap: Settings, settings: Settings) -> None:
    repo = Repository(settings.state_path)
    await repo.initialize()
    try:
        rows = await repo.list_webhooks(enabled_only=True)
    finally:
        await repo.close()
    _hooks, errors = hooks_from_rows_with_errors(
        rows, secrets=SecretStore(bootstrap.encryption_key)
    )
    if errors:
        raise ConfigError(errors)


def _install_signal_handlers(runtime: Any, loop: asyncio.AbstractEventLoop) -> None:
    def _request_stop() -> None:
        runtime.request_stop()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _request_stop)
            continue
        except (NotImplementedError, RuntimeError):
            pass

        def _handler(
            signum: int,
            frame: Any,
            _runtime: Any = runtime,
            _loop: asyncio.AbstractEventLoop = loop,
        ) -> None:
            _loop.call_soon_threadsafe(_runtime.request_stop)

        with contextlib.suppress(ValueError, OSError):
            signal.signal(sig, _handler)


def main(argv: Sequence[str] | None = None) -> int:
    locale = cli_locale()
    args = _build_parser(locale).parse_args(argv)
    if args.version:
        print(f"usherr {__version__}")
        return 0

    try:
        bootstrap = load_bootstrap_settings(locale=locale)
    except ConfigError as exc:
        _print_config_errors(exc.errors, locale=locale)
        return 1

    if args.check_config:
        if not bootstrap.state_path.exists():
            print(
                translate(
                    "cli.checkConfig.setupIncomplete",
                    locale=locale,
                    default="Configuration OK (setup incomplete — open the Web UI)",
                )
            )
            return 0
        try:
            settings = asyncio.run(_initialize_store(bootstrap, locale=locale))
            asyncio.run(_validate_db_webhooks(bootstrap, settings))
        except ConfigError as exc:
            _print_config_errors(exc.errors, locale=locale)
            return 1
        print(
            translate(
                "cli.checkConfig.ok",
                locale=locale,
                default="Configuration OK",
            )
        )
        return 0

    from .logging_setup import configure_logging

    # load_bootstrap_settings() only carries bootstrap values (discord_token is
    # empty), so normal runs always boot the Web UI runtime. A fully populated
    # Settings object (legacy embedders/tests) keeps the direct synchronous bot
    # startup path for backwards compatibility.
    if bootstrap.discord_token:
        try:
            settings = asyncio.run(_initialize_store(bootstrap, locale=locale))
        except ConfigError as exc:
            _print_config_errors(exc.errors, locale=locale)
            return 1
        configure_logging(settings.log_level)
        log.info("usherr %s starting", __version__)
        bot_module = importlib.import_module("usherr.bot")
        bot_class: Any = bot_module.UsherrBot
        bot = bot_class(settings)
        try:
            bot.run(settings.discord_token, log_handler=None)
        except discord.PrivilegedIntentsRequired:
            print(
                translate(
                    "cli.privilegedIntents.required",
                    locale=locale,
                    default=(
                        "Error: the Server Members Intent is required but is not enabled.\n"
                        "Enable it in the Discord Developer Portal → your application → Bot → "
                        "Privileged Gateway Intents → Server Members Intent, then restart usherr."
                    ),
                ),
                file=sys.stderr,
            )
            return 1
        return 0

    from .webui.runtime import UsherrRuntime

    configure_logging(bootstrap.log_level)
    log.info("usherr %s starting", __version__)
    runtime = UsherrRuntime(bootstrap)

    async def _serve() -> None:
        loop = asyncio.get_running_loop()
        _install_signal_handlers(runtime, loop)
        await runtime.run()

    asyncio.run(_serve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
