from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from starlette.requests import Request

from usherr import i18n
from usherr.services import user_locale
from usherr.webui.routers import request_locale


def _use_locale_data(
    monkeypatch: pytest.MonkeyPatch,
    *,
    tags: tuple[str, ...] = ("en", "de-DE"),
    discord_map: dict[str, str] | None = None,
) -> None:
    monkeypatch.setattr(i18n, "_CATALOGS", {tag: {} for tag in tags})
    monkeypatch.setattr(
        i18n,
        "_DISCORD_MAP",
        {"de-DE": "de"} if discord_map is None else discord_map,
    )


def test_interaction_locale_uses_interaction_then_guild_then_discord_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use_locale_data(monkeypatch)
    settings = SimpleNamespace(discord_locale="en", default_locale="de-DE")

    interaction = SimpleNamespace(locale="de", guild_locale="en-GB")
    assert i18n.interaction_locale(interaction, settings) == "de-DE"

    # Discord Locale-like values expose `.value`.
    interaction = SimpleNamespace(locale=SimpleNamespace(value="de"), guild_locale=None)
    assert i18n.interaction_locale(interaction, settings) == "de-DE"

    # Unmapped interaction locale falls through to guild locale.
    interaction = SimpleNamespace(locale="fr", guild_locale="de")
    assert i18n.interaction_locale(interaction, settings) == "de-DE"

    # Unknown locales fall through to settings.discord_locale -> en.
    settings_de = SimpleNamespace(discord_locale="de", default_locale="en")
    interaction = SimpleNamespace(locale="fr", guild_locale="fr-CA")
    assert i18n.interaction_locale(interaction, settings_de) == "de-DE"

    settings_unknown = SimpleNamespace(discord_locale="fr", default_locale="de-DE")
    assert i18n.interaction_locale(interaction, settings_unknown) == "en"

    # Never consults webui.default_locale (here default_locale=de-DE, bot=en).
    interaction = SimpleNamespace(locale="en-US", guild_locale=None)
    assert i18n.interaction_locale(interaction, settings) == "en"

    assert i18n.interaction_locale(None, settings) == "en"
    assert i18n.interaction_locale(SimpleNamespace(locale=None), None) == "en"


def test_interaction_locale_handles_empty_mapping(monkeypatch: pytest.MonkeyPatch) -> None:
    _use_locale_data(monkeypatch, discord_map={})
    settings = SimpleNamespace(discord_locale="de-DE")
    interaction = SimpleNamespace(locale="de", guild_locale="de")
    assert i18n.interaction_locale(interaction, settings) == "de-DE"


def _request(
    headers: list[tuple[bytes, bytes]],
    *,
    settings: Any = None,
    runtime: Any = None,
) -> Request:
    if runtime is None:
        runtime = SimpleNamespace(settings=settings)
    app = SimpleNamespace(state=SimpleNamespace(runtime=runtime))
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/settings",
        "headers": headers,
        "app": app,
    }
    return Request(scope)


def test_request_locale_header_and_default(monkeypatch: pytest.MonkeyPatch) -> None:
    _use_locale_data(monkeypatch)
    settings = SimpleNamespace(default_locale="en", discord_locale="de-DE")

    request = _request([(b"x-usherr-locale", b"de")], settings=settings)
    assert request_locale(request) == "de-DE"

    request = _request([(b"x-usherr-locale", b"DE-de")], settings=settings)
    assert request_locale(request) == "de-DE"

    # Unsupported header falls back to webui.default_locale, never discord.locale.
    request = _request([(b"x-usherr-locale", b"fr")], settings=settings)
    assert request_locale(request) == "en"

    settings_de = SimpleNamespace(default_locale="de-DE", discord_locale="en")
    request = _request([(b"x-usherr-locale", b"fr")], settings=settings_de)
    assert request_locale(request) == "de-DE"

    request = _request([], settings=settings_de)
    assert request_locale(request) == "de-DE"

    request = _request([], settings=settings)
    assert request_locale(request) == "en"


def test_request_locale_degrades_without_runtime_or_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use_locale_data(monkeypatch)

    request = _request(
        [(b"x-usherr-locale", b"de")],
        runtime=SimpleNamespace(),  # no settings attribute
    )
    assert request_locale(request) == "de-DE"

    # Missing app/runtime does not raise.
    bare = SimpleNamespace(headers={})
    assert request_locale(bare) == "en"  # type: ignore[arg-type]

    request = _request([(b"x-usherr-locale", b"fr")], settings=SimpleNamespace())
    assert request_locale(request) == "en"


async def test_user_locale_prefers_stored_locale_then_discord_default(
    repository: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_locale_data(monkeypatch)
    settings = SimpleNamespace(discord_locale="en", default_locale="de-DE")

    await repository.upsert_user(discord_user_id="1", status="mapped", locale="de-DE")
    assert await user_locale(repository, settings, "1") == "de-DE"

    # Unique base and case-insensitive stored tags resolve to the shipped tag.
    await repository.upsert_user(discord_user_id="2", status="mapped", locale="de")
    assert await user_locale(repository, settings, "2") == "de-DE"

    await repository.upsert_user(discord_user_id="3", status="mapped", locale="DE-de")
    assert await user_locale(repository, settings, "3") == "de-DE"

    # Unsupported stored locale falls back to discord.locale.
    await repository.upsert_user(discord_user_id="4", status="mapped", locale="fr-FR")
    settings_de = SimpleNamespace(discord_locale="de-DE", default_locale="en")
    assert await user_locale(repository, settings_de, "4") == "de-DE"

    # NULL stored locale (no row locale recorded) degrades to discord.locale -> en.
    await repository.upsert_user(discord_user_id="5", status="mapped")
    stored_user = await repository.get_user("5")
    assert stored_user is not None and stored_user["locale"] is None
    assert await user_locale(repository, settings_de, "5") == "de-DE"
    assert await user_locale(repository, settings, "5") == "en"

    # Missing user row never raises and resolves through the default.
    assert await user_locale(repository, settings_de, "missing") == "de-DE"
    assert await user_locale(repository, settings, "missing") == "en"

    # Unknown discord.locale also degrades to English.
    settings_unknown = SimpleNamespace(discord_locale="fr-FR", default_locale="de-DE")
    assert await user_locale(repository, settings_unknown, "missing") == "en"
    assert await user_locale(repository, settings_unknown, "1") == "de-DE"

    # discord_id None and missing settings attributes do not raise.
    assert await user_locale(repository, SimpleNamespace(), None) == "en"


async def test_user_locale_never_raises_on_repository_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use_locale_data(monkeypatch)

    class BrokenRepo:
        async def get_user(self, discord_user_id: str) -> Any:
            raise RuntimeError("database unavailable")

    settings = SimpleNamespace(discord_locale="de-DE", default_locale="en")
    assert await user_locale(BrokenRepo(), settings, "1") == "de-DE"
    assert await user_locale(BrokenRepo(), SimpleNamespace(discord_locale="fr"), "1") == "en"
