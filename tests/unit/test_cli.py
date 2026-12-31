from __future__ import annotations

from types import SimpleNamespace

import discord
import pytest

import usherr.__main__ as cli
from usherr.config import ConfigError


def test_version(capsys, monkeypatch) -> None:
    def _boom():
        raise AssertionError("load_settings must not be called for --version")

    monkeypatch.setattr(cli, "load_settings", _boom)
    code = cli.main(["--version"])
    captured = capsys.readouterr()
    assert code == 0
    assert captured.out == "usherr 1.0.0\n"
    assert captured.err == ""


def test_check_config_success(capsys, monkeypatch, settings) -> None:
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    assert cli.main(["--check-config"]) == 0
    captured = capsys.readouterr()
    assert captured.out == "Configuration OK\n"
    assert captured.err == ""


def test_check_config_reports_all_errors(capsys, monkeypatch) -> None:
    def _raise():
        raise ConfigError(["missing required env: A", "env B must be an integer"])

    monkeypatch.setattr(cli, "load_settings", _raise)
    assert cli.main(["--check-config"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Configuration error:" in captured.err
    assert "missing required env: A" in captured.err
    assert "env B must be an integer" in captured.err


def test_check_config_validates_real_webhooks_file(capsys, monkeypatch, settings) -> None:
    settings.webhooks_file.write_text(
        '- name: test\n  url: "https://hooks.test/hook"\n  events: ["*"]\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    assert cli.main(["--check-config"]) == 0
    assert capsys.readouterr().out == "Configuration OK\n"


def test_check_config_skips_webhooks_when_file_missing(capsys, monkeypatch, settings) -> None:
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    called = []
    monkeypatch.setattr(
        cli.importlib,
        "import_module",
        lambda name: called.append(name) or SimpleNamespace(),
    )
    assert cli.main(["--check-config"]) == 0
    assert called == []
    assert capsys.readouterr().out == "Configuration OK\n"


def test_check_config_validates_webhooks_via_lazy_import(capsys, monkeypatch, settings) -> None:
    settings.webhooks_file.write_text("- name: test\n", encoding="utf-8")
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    seen: list = []

    def load_hooks(path):
        seen.append(path)
        return []

    monkeypatch.setattr(
        cli.importlib,
        "import_module",
        lambda name: SimpleNamespace(load_hooks=load_hooks),
    )
    assert cli.main(["--check-config"]) == 0
    assert seen == [settings.webhooks_file]
    assert capsys.readouterr().out == "Configuration OK\n"


def test_check_config_webhook_config_error(capsys, monkeypatch, settings) -> None:
    settings.webhooks_file.write_text("- name: test\n", encoding="utf-8")
    monkeypatch.setattr(cli, "load_settings", lambda: settings)

    def load_hooks(path):
        raise ConfigError(["unknown hook key: bogus"])

    monkeypatch.setattr(
        cli.importlib,
        "import_module",
        lambda name: SimpleNamespace(load_hooks=load_hooks),
    )
    assert cli.main(["--check-config"]) == 1
    captured = capsys.readouterr()
    assert "unknown hook key: bogus" in captured.err


def test_check_config_webhook_loader_unexpected_error(capsys, monkeypatch, settings) -> None:
    settings.webhooks_file.write_text("- name: test\n", encoding="utf-8")
    monkeypatch.setattr(cli, "load_settings", lambda: settings)

    def load_hooks(path):
        raise ValueError("bad yaml")

    monkeypatch.setattr(
        cli.importlib,
        "import_module",
        lambda name: SimpleNamespace(load_hooks=load_hooks),
    )
    assert cli.main(["--check-config"]) == 1
    err = capsys.readouterr().err
    assert "webhooks config" in err
    assert "bad yaml" in err


def test_check_config_webhooks_module_without_load_hooks(capsys, monkeypatch, settings) -> None:
    settings.webhooks_file.write_text("- name: test\n", encoding="utf-8")
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    monkeypatch.setattr(cli.importlib, "import_module", lambda name: SimpleNamespace())
    assert cli.main(["--check-config"]) == 0
    assert capsys.readouterr().out == "Configuration OK\n"


def test_run_bot_lazy_import_and_logging(monkeypatch, settings) -> None:
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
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


def test_run_bot_config_error_returns_1(capsys, monkeypatch) -> None:
    def _raise():
        raise ConfigError(["missing required env: DISCORD_TOKEN"])

    monkeypatch.setattr(cli, "load_settings", _raise)
    assert cli.main([]) == 1
    assert "missing required env: DISCORD_TOKEN" in capsys.readouterr().err


def test_run_bot_invalid_webhooks_returns_1_before_starting(capsys, monkeypatch, settings) -> None:
    settings.webhooks_file.write_text("- name: broken\n", encoding="utf-8")
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    logging_calls: list[str] = []
    monkeypatch.setattr(
        "usherr.logging_setup.configure_logging",
        lambda level: logging_calls.append(level),
    )
    real_import = cli.importlib.import_module

    def fail_bot_import(name: str):
        if name == "usherr.bot":
            raise AssertionError(f"bot must not be imported: {name}")
        return real_import(name)

    monkeypatch.setattr(cli.importlib, "import_module", fail_bot_import)
    assert cli.main([]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Configuration error:" in captured.err
    assert "url is required" in captured.err
    assert "events is required" in captured.err
    assert logging_calls == []


def test_run_bot_privileged_intents_required_prints_guidance(capsys, monkeypatch, settings) -> None:
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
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
