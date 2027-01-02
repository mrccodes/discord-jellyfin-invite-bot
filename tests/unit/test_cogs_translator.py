from __future__ import annotations

from types import SimpleNamespace

import discord
import pytest
from discord import app_commands

from usherr import i18n
from usherr.cogs.translator import CatalogTranslator


def _use_catalogs(
    monkeypatch: pytest.MonkeyPatch,
    catalogs: dict[str, dict[str, dict[str, object]]],
    discord_map: dict[str, str] | None = None,
) -> None:
    monkeypatch.setattr(i18n, "_CATALOGS", catalogs)
    monkeypatch.setattr(
        i18n,
        "_DISCORD_MAP",
        {"de-DE": "de"} if discord_map is None else discord_map,
    )


async def test_translator_maps_discord_locale_to_canonical_catalog(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use_catalogs(
        monkeypatch,
        {
            "en": {"commands": {"kick": {"description": "Kick a member"}}},
            "de-DE": {"commands": {"kick": {"description": "Mitglied kicken"}}},
        },
    )
    translator = CatalogTranslator(SimpleNamespace(discord_locale="en", default_locale="de-DE"))
    string = app_commands.locale_str("commands.kick.description")
    result = await translator.translate(string, discord.Locale.german, None)
    assert result == "Mitglied kicken"


async def test_translator_returns_none_for_unmapped_or_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use_catalogs(
        monkeypatch,
        {
            "en": {
                "commands": {
                    "kick": {"description": "Kick a member"},
                    "same": {"description": "Same text"},
                    "missingInGerman": {"description": "Only English"},
                }
            },
            "de-DE": {
                "commands": {
                    "kick": {"description": "Mitglied kicken"},
                    "same": {"description": "Same text"},
                    "empty": {"description": ""},
                }
            },
        },
        discord_map={"de-DE": "de"},
    )
    translator = CatalogTranslator(SimpleNamespace(discord_locale="en", default_locale="de-DE"))

    # Unmapped Discord locale.
    assert (
        await translator.translate(
            app_commands.locale_str("commands.kick.description"), discord.Locale.french, None
        )
        is None
    )
    # Missing key in English and German.
    assert (
        await translator.translate(
            app_commands.locale_str("commands.unknown.description"),
            discord.Locale.german,
            None,
        )
        is None
    )
    # Key present in English only -> falls back to English -> None.
    assert (
        await translator.translate(
            app_commands.locale_str("commands.missingInGerman.description"),
            discord.Locale.german,
            None,
        )
        is None
    )
    # Empty German value falls back to English -> None.
    assert (
        await translator.translate(
            app_commands.locale_str("commands.empty.description"),
            discord.Locale.german,
            None,
        )
        is None
    )
    # English-identical translation -> None.
    assert (
        await translator.translate(
            app_commands.locale_str("commands.same.description"),
            discord.Locale.german,
            None,
        )
        is None
    )
    # A key that only exists in German is treated as missing from the English source.
    assert (
        await translator.translate(
            app_commands.locale_str("commands.kick.unknown"), discord.Locale.german, None
        )
        is None
    )


async def test_translator_uses_discord_locale_fallback_not_webui_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use_catalogs(
        monkeypatch,
        {
            "en": {
                "commands": {"a": {"description": "English A"}, "b": {"description": "English B"}}
            },
            "de-DE": {"commands": {"a": {"description": "Deutsch A"}}},
            "fr-FR": {"commands": {"b": {"description": "Francais B"}}},
        },
        discord_map={"de-DE": "de", "fr-FR": "fr"},
    )

    translator = CatalogTranslator(SimpleNamespace(discord_locale="fr-FR", default_locale="en"))
    assert (
        await translator.translate(
            app_commands.locale_str("commands.a.description"), discord.Locale.german, None
        )
        == "Deutsch A"
    )
    assert (
        await translator.translate(
            app_commands.locale_str("commands.b.description"), discord.Locale.german, None
        )
        == "Francais B"
    )

    callable_translator = CatalogTranslator(
        lambda: SimpleNamespace(discord_locale="fr-FR", default_locale="en")
    )
    assert (
        await callable_translator.translate(
            app_commands.locale_str("commands.b.description"), discord.Locale.german, None
        )
        == "Francais B"
    )

    # webui.default_locale must never influence slash command translation.
    translator_independent = CatalogTranslator(
        SimpleNamespace(discord_locale="en", default_locale="fr-FR")
    )
    assert (
        await translator_independent.translate(
            app_commands.locale_str("commands.b.description"), discord.Locale.german, None
        )
        is None
    )


async def test_translator_never_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    _use_catalogs(
        monkeypatch,
        {"en": {"commands": {"a": "A"}}, "de-DE": {"commands": {"a": "AA"}}},
    )
    translator = CatalogTranslator(SimpleNamespace(discord_locale="en"))

    def boom(*args: object, **kwargs: object) -> str:
        raise RuntimeError("boom")

    monkeypatch.setattr(i18n, "translate", boom)
    assert (
        await translator.translate(
            app_commands.locale_str("commands.a"), discord.Locale.german, None
        )
        is None
    )

    # Bad locale objects also degrade cleanly.
    assert await translator.translate(app_commands.locale_str("commands.a"), None, None) is None  # type: ignore[arg-type]
    assert (
        await translator.translate(app_commands.locale_str(""), discord.Locale.german, None) is None
    )


async def test_translator_skips_unshipped_canonical_catalog(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use_catalogs(
        monkeypatch,
        {"en": {"commands": {"a": "A"}}},
        discord_map={"de-DE": "de"},
    )
    translator = CatalogTranslator(SimpleNamespace(discord_locale="de-DE"))
    assert (
        await translator.translate(
            app_commands.locale_str("commands.a"), discord.Locale.german, None
        )
        is None
    )
