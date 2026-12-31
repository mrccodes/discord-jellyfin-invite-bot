"""CLI entry point for usherr."""

from __future__ import annotations

import argparse
import importlib
import logging
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import discord

from . import __version__
from .config import ConfigError, Settings, load_settings

log = logging.getLogger("usherr")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="usherr",
        description="usherr - Discord media access lifecycle bot",
    )
    parser.add_argument(
        "--version",
        action="store_true",
        help="Print the usherr version and exit.",
    )
    parser.add_argument(
        "--check-config",
        action="store_true",
        help="Validate environment configuration (and webhooks config if present) and exit.",
    )
    return parser


def _print_config_errors(errors: Sequence[str]) -> None:
    print("Configuration error:", file=sys.stderr)
    for error in errors:
        print(f" - {error}", file=sys.stderr)


def _validate_webhooks(settings: Settings) -> list[str]:
    """Validate the optional webhooks YAML file if it exists.

    The webhooks client is loaded lazily; ``load_hooks(path: Path)`` is expected
    to raise ConfigError with a list of problems for invalid configuration.
    """
    webhooks_file: Path = settings.webhooks_file
    if not webhooks_file.exists():
        return []
    try:
        module = importlib.import_module("usherr.clients.webhooks")
        load_hooks: Any = module.load_hooks
    except (ImportError, AttributeError):
        return []
    try:
        load_hooks(webhooks_file)
    except ConfigError as exc:
        return exc.errors
    except Exception as exc:  # noqa: BLE001 - surface any loader failure as a config error
        return [f"webhooks config {webhooks_file}: {type(exc).__name__}: {exc}"]
    return []


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.version:
        print(f"usherr {__version__}")
        return 0

    try:
        settings = load_settings()
    except ConfigError as exc:
        _print_config_errors(exc.errors)
        return 1

    webhook_errors = _validate_webhooks(settings)
    if args.check_config:
        if webhook_errors:
            _print_config_errors(webhook_errors)
            return 1
        print("Configuration OK")
        return 0

    if webhook_errors:
        _print_config_errors(webhook_errors)
        return 1

    from .logging_setup import configure_logging

    configure_logging(settings.log_level)
    log.info("usherr %s starting", __version__)
    bot_module = importlib.import_module("usherr.bot")
    bot_class: Any = bot_module.UsherrBot
    bot = bot_class(settings)
    try:
        bot.run(settings.discord_token, log_handler=None)
    except discord.PrivilegedIntentsRequired:
        print(
            "Error: the Server Members Intent is required but is not enabled.\n"
            "Enable it in the Discord Developer Portal → your application → Bot → "
            "Privileged Gateway Intents → Server Members Intent, then restart usherr.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
