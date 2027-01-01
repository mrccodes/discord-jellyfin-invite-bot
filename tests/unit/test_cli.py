from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest

import usherr.__main__ as cli
from usherr import __version__
from usherr.config import ConfigError


def test_version(capsys, monkeypatch) -> None:
    def _boom():
        raise AssertionError("config must not be loaded for --version")

    monkeypatch.setattr(cli, "load_bootstrap_settings", _boom)
    code = cli.main(["--version"])
    captured = capsys.readouterr()
    assert code == 0
    assert captured.out == f"usherr {__version__}\n"
    assert captured.err == ""


def test_check_config_success_without_db(capsys, monkeypatch, settings) -> None:
    settings.state_path.unlink(missing_ok=True)
    monkeypatch.setattr(cli, "load_bootstrap_settings", lambda: settings)
    assert cli.main(["--check-config"]) == 0
    captured = capsys.readouterr()
    assert captured.out == "Configuration OK (setup incomplete — open the Web UI)\n"
    assert captured.err == ""


def test_check_config_bootstrap_errors(capsys, monkeypatch) -> None:
    def _raise():
        raise ConfigError(["env LOG_LEVEL must be one of DEBUG, INFO", "bad key"])

    monkeypatch.setattr(cli, "load_bootstrap_settings", _raise)
    assert cli.main(["--check-config"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Configuration error:" in captured.err
    assert "env LOG_LEVEL must be one of DEBUG, INFO" in captured.err
    assert "bad key" in captured.err


def test_check_config_fresh_install_only_requires_bootstrap(capsys, monkeypatch, settings) -> None:
    settings.state_path.unlink(missing_ok=True)
    monkeypatch.setattr(cli, "load_bootstrap_settings", lambda: settings)
    assert cli.main(["--check-config"]) == 0
    captured = capsys.readouterr()
    assert captured.out == "Configuration OK (setup incomplete — open the Web UI)\n"
    assert "missing required" not in captured.err


def test_check_config_validates_existing_db(capsys, monkeypatch, settings) -> None:
    settings.state_path.parent.mkdir(parents=True, exist_ok=True)
    settings.state_path.touch()
    initialize = AsyncMock(return_value=settings)
    monkeypatch.setattr(cli, "load_bootstrap_settings", lambda: settings)
    monkeypatch.setattr(cli, "_initialize_store", initialize)
    assert cli.main(["--check-config"]) == 0
    initialize.assert_awaited_once_with(settings)
    assert capsys.readouterr().out == "Configuration OK\n"


def test_check_config_validates_enabled_db_webhooks(capsys, monkeypatch, settings) -> None:
    settings.state_path.parent.mkdir(parents=True, exist_ok=True)

    async def _seed() -> None:
        repo = cli.Repository(settings.state_path)
        await repo.initialize()
        try:
            await repo.create_webhook(
                name="bad-hook",
                enabled=1,
                url="ftp://bad.test/hook",
                events='["user.mapped"]',
                headers="{}",
            )
        finally:
            await repo.close()

    asyncio.run(_seed())
    monkeypatch.setattr(cli, "load_bootstrap_settings", lambda: settings)
    monkeypatch.setattr(cli, "_initialize_store", AsyncMock(return_value=settings))
    assert cli.main(["--check-config"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "url must be an http(s) URL" in captured.err


def test_check_config_existing_db_errors(capsys, monkeypatch, settings) -> None:
    settings.state_path.parent.mkdir(parents=True, exist_ok=True)
    settings.state_path.touch()
    initialize = AsyncMock(side_effect=ConfigError(["missing required setting 'discord.token'"]))
    monkeypatch.setattr(cli, "load_bootstrap_settings", lambda: settings)
    monkeypatch.setattr(cli, "_initialize_store", initialize)
    assert cli.main(["--check-config"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "missing required setting 'discord.token'" in captured.err


async def test_initialize_store_seeds_and_returns_db_settings(
    base_env, tmp_path, monkeypatch
) -> None:
    for name, value in base_env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    bootstrap = cli.load_bootstrap_settings()
    settings = await cli._initialize_store(bootstrap)
    assert settings.discord_token == "test-discord-token"
    assert settings.guild_id == 111111111111111111
    assert settings.wizarr_public_url == "https://join.example.test"
    assert bootstrap.state_path.exists()


def test_run_bot_lazy_import_and_logging(monkeypatch, settings) -> None:
    monkeypatch.setattr(cli, "load_bootstrap_settings", lambda: settings)
    monkeypatch.setattr(cli, "_initialize_store", AsyncMock(return_value=settings))
    logging_calls: list[str] = []
    monkeypatch.setattr(
        "usherr.logging_setup.configure_logging",
        lambda level: logging_calls.append(level),
    )
    created: dict = {}

    class FakeBot:
        def __init__(self, passed_settings) -> None:
            created["settings"] = passed_settings

        def run(self, token, **kwargs) -> None:
            created["token"] = token
            created["kwargs"] = kwargs

    importlib_calls: list[str] = []

    def fake_import_module(name: str):
        importlib_calls.append(name)
        if name == "usherr.bot":
            return SimpleNamespace(UsherrBot=FakeBot)
        raise ImportError(name)

    monkeypatch.setattr(cli.importlib, "import_module", fake_import_module)
    code = cli.main([])
    assert code == 0
    assert logging_calls == [settings.log_level]
    assert importlib_calls == ["usherr.bot"]
    assert created["settings"] is settings
    assert created["token"] == settings.discord_token
    assert created["kwargs"] == {"log_handler": None}


def test_run_bot_bootstrap_config_error_returns_1(capsys, monkeypatch) -> None:
    def _raise():
        raise ConfigError(["env WEB_UI_PORT must be an integer between 1 and 65535"])

    monkeypatch.setattr(cli, "load_bootstrap_settings", _raise)
    assert cli.main([]) == 1
    assert "WEB_UI_PORT" in capsys.readouterr().err


def test_run_bot_store_config_error_returns_1(capsys, monkeypatch, settings) -> None:
    monkeypatch.setattr(cli, "load_bootstrap_settings", lambda: settings)
    monkeypatch.setattr(
        cli,
        "_initialize_store",
        AsyncMock(side_effect=ConfigError(["missing required setting 'discord.token'"])),
    )
    assert cli.main([]) == 1
    assert "missing required setting 'discord.token'" in capsys.readouterr().err


def test_run_bot_privileged_intents_required_prints_guidance(capsys, monkeypatch, settings) -> None:
    monkeypatch.setattr(cli, "load_bootstrap_settings", lambda: settings)
    monkeypatch.setattr(cli, "_initialize_store", AsyncMock(return_value=settings))
    monkeypatch.setattr("usherr.logging_setup.configure_logging", lambda level: None)

    class FakeBot:
        def __init__(self, passed_settings) -> None:
            self.settings = passed_settings

        def run(self, token, **kwargs) -> None:
            raise discord.PrivilegedIntentsRequired(None)

    monkeypatch.setattr(
        cli.importlib,
        "import_module",
        lambda name: SimpleNamespace(UsherrBot=FakeBot),
    )
    code = cli.main([])
    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == ""
    assert "Server Members Intent" in captured.err
    assert "Discord Developer Portal" in captured.err
    assert "Privileged Gateway Intents" in captured.err


def test_argparse_help(capsys) -> None:
    with pytest.raises(SystemExit) as exc_info:
        cli.main(["--help"])
    assert exc_info.value.code == 0
    out = capsys.readouterr().out
    assert "--check-config" in out
    assert "--version" in out
