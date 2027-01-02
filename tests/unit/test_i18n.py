from __future__ import annotations

import json
from pathlib import Path

import pytest

from usherr import i18n


def _use_catalogs(
    monkeypatch: pytest.MonkeyPatch,
    catalogs: dict[str, dict[str, dict[str, object]]],
    discord_map: dict[str, str] | None = None,
) -> None:
    monkeypatch.setattr(i18n, "_CATALOGS", catalogs)
    monkeypatch.setattr(i18n, "_DISCORD_MAP", {} if discord_map is None else discord_map)


def test_shipped_tree_discovers_only_locale_directories(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(i18n, "_CATALOGS", None)
    tags = i18n.available_locales()
    assert "en" in tags
    assert "discord_locales.json" not in tags
    assert "review-state.json" not in tags
    assert set(tags) == {path.name for path in i18n.LOCALES_DIR.iterdir() if path.is_dir()}
    for tag in tags:
        lower = tag.lower()
        for marker in ("test", "fixture", "mock", "fake"):
            assert marker not in lower


def test_english_catalog_skeletons_and_metadata_files_exist() -> None:
    en_dir = i18n.LOCALES_DIR / "en"
    for namespace in ("commands", "cogs", "bot", "api", "cli"):
        path = en_dir / f"{namespace}.json"
        assert path.is_file()
        data = json.loads(path.read_text(encoding="utf-8"))
        assert isinstance(data, dict)
    review_state = json.loads((i18n.LOCALES_DIR / "review-state.json").read_text(encoding="utf-8"))
    assert review_state == {"version": 1, "locales": {}}
    discord_map = json.loads(
        (i18n.LOCALES_DIR / "discord_locales.json").read_text(encoding="utf-8")
    )
    assert isinstance(discord_map, dict)


def test_synthetic_locale_directory_discovery_ignores_top_level_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    locales_dir = tmp_path / "locales"
    (locales_dir / "en").mkdir(parents=True)
    (locales_dir / "de-DE").mkdir(parents=True)
    (locales_dir / "en" / "commands.json").write_text(
        json.dumps({"kick": {"description": "Kick a member"}}), encoding="utf-8"
    )
    (locales_dir / "de-DE" / "commands.json").write_text(
        json.dumps({"kick": {"description": "Mitglied kicken"}}), encoding="utf-8"
    )
    (locales_dir / "discord_locales.json").write_text('{"de-DE": "de"}', encoding="utf-8")
    (locales_dir / "review-state.json").write_text(
        '{"version": 1, "locales": {}}', encoding="utf-8"
    )
    # A non-BCP-47 directory is ignored as well.
    (locales_dir / "__pycache__").mkdir()
    monkeypatch.setattr(i18n, "LOCALES_DIR", locales_dir)
    monkeypatch.setattr(i18n, "_CATALOGS", None)

    assert i18n.available_locales() == ["de-DE", "en"]
    assert i18n.translate("commands.kick.description", locale="de-DE") == "Mitglied kicken"
    assert i18n.translate("commands.kick.description", locale="de") == "Mitglied kicken"
    assert i18n.translate("commands.kick.description", locale="fr") == "Kick a member"


def test_shared_resolve_matrix_matches_frontend_fixture(monkeypatch: pytest.MonkeyPatch) -> None:
    """Both TS and Python suites consume the same resolution matrix (plan D9)."""
    matrix_path = (
        Path(__file__).resolve().parents[2]
        / "frontend"
        / "src"
        / "test"
        / "fixtures"
        / "i18n"
        / "resolve-matrix.json"
    )
    matrix = json.loads(matrix_path.read_text(encoding="utf-8"))
    assert matrix["cases"]
    for case in matrix["cases"]:
        _use_catalogs(monkeypatch, {tag: {} for tag in case["supported"]})
        tags = i18n.available_locales()
        matched = next(
            (
                match
                for preferred in case["preferred"]
                if (match := i18n._match_locale(preferred, tags))
            ),
            None,
        )
        assert (matched or "en") == case["expected"], case["name"]


def test_resolve_locale_tag_exact_case_and_unique_base(monkeypatch: pytest.MonkeyPatch) -> None:
    _use_catalogs(monkeypatch, {"en": {}, "de-DE": {}})

    assert i18n.resolve_locale_tag("de-DE") == "de-DE"
    assert i18n.resolve_locale_tag("de-de") == "de-DE"
    assert i18n.resolve_locale_tag("DE-de") == "de-DE"
    assert i18n.resolve_locale_tag("de") == "de-DE"
    assert i18n.resolve_locale_tag("de-AT") == "de-DE"
    assert i18n.resolve_locale_tag("de_DE") == "de-DE"
    assert i18n.resolve_locale_tag("en-US") == "en"
    assert i18n.resolve_locale_tag("fr") == "en"
    assert i18n.resolve_locale_tag("fr", default="de-DE") == "de-DE"
    assert i18n.resolve_locale_tag("fr", default="de") == "de-DE"
    assert i18n.resolve_locale_tag("fr", default="fr") == "en"
    assert i18n.resolve_locale_tag(None) == "en"
    assert i18n.resolve_locale_tag("   ") == "en"
    assert i18n.resolve_locale_tag(None, default="de-de") == "de-DE"


def test_resolve_locale_tag_ambiguous_base_does_not_guess(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use_catalogs(monkeypatch, {"en": {}, "pt-BR": {}, "pt-PT": {}, "de-DE": {}})

    assert i18n.resolve_locale_tag("pt-BR") == "pt-BR"
    assert i18n.resolve_locale_tag("pt-br") == "pt-BR"
    assert i18n.resolve_locale_tag("pt-PT") == "pt-PT"
    assert i18n.resolve_locale_tag("pt") == "en"
    assert i18n.resolve_locale_tag("pt", default="de-DE") == "de-DE"
    assert i18n.resolve_locale_tag("fr", default="pt") == "en"
    assert i18n.resolve_locale_tag("pt-PT", default="de-DE") == "pt-PT"


def _translation_catalogs() -> dict[str, dict[str, dict[str, object]]]:
    return {
        "en": {
            "bot": {
                "greeting": "Hello {{name}}",
                "onlyEnglish": "English only",
                "emptyInGerman": "English value",
                "blankInGerman": "English blank",
                "fallbackValue": "English fallback value",
                "emptyEnglish": "   ",
            }
        },
        "de-DE": {
            "bot": {
                "greeting": "Hallo {{name}}",
                "onlyGerman": "Nur Deutsch",
                "emptyInGerman": "",
                "blankInGerman": "   ",
                "fallbackValue": "",
            }
        },
        "fr-FR": {
            "bot": {
                "fallbackValue": "Valeur de secours",
            }
        },
    }


def test_translate_resolution_chain_and_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    _use_catalogs(monkeypatch, _translation_catalogs())

    assert i18n.translate("bot.greeting", locale="de-DE", name="Ada") == "Hallo Ada"
    assert i18n.translate("bot.greeting", locale="de", name="Ada") == "Hallo Ada"
    assert i18n.translate("bot.greeting", locale="DE-de", name="Ada") == "Hallo Ada"
    assert i18n.translate("bot.onlyGerman", locale="de-AT") == "Nur Deutsch"

    # Unsupported requested tag -> caller fallback_locale -> English.
    assert i18n.translate("bot.onlyGerman", locale="es", fallback_locale="de-DE") == "Nur Deutsch"
    assert (
        i18n.translate("bot.greeting", locale="es", fallback_locale="de", name="Ada") == "Hallo Ada"
    )
    assert (
        i18n.translate("bot.fallbackValue", locale="es", fallback_locale="fr-FR")
        == "Valeur de secours"
    )
    assert (
        i18n.translate("bot.fallbackValue", locale="es", fallback_locale="fr")
        == "Valeur de secours"
    )
    assert (
        i18n.translate("bot.fallbackValue", locale="es", fallback_locale="xx")
        == "English fallback value"
    )

    # Missing key in the requested locale falls back to English.
    assert i18n.translate("bot.onlyEnglish", locale="de-DE") == "English only"
    # Empty / whitespace-only values are treated as missing and fall back to English.
    assert i18n.translate("bot.emptyInGerman", locale="de-DE") == "English value"
    assert i18n.translate("bot.blankInGerman", locale="de-DE") == "English blank"
    assert i18n.translate("bot.fallbackValue", locale="de-DE") == "English fallback value"

    # English itself also treats blank values as missing.
    assert i18n.translate("bot.emptyEnglish", locale="en") == "bot.emptyEnglish"

    assert i18n.translate("bot.unknown", default="Fallback text") == "Fallback text"
    assert i18n.translate("bot.unknown") == "bot.unknown"
    assert i18n.translate("nodot", default="Kept") == "Kept"
    assert i18n.translate("nodot") == "nodot"


def test_translate_interpolation_and_missing_params(monkeypatch: pytest.MonkeyPatch) -> None:
    _use_catalogs(
        monkeypatch,
        {
            "en": {
                "bot": {
                    "pair": "Hello {{name}} and {{ other }}",
                    "bad": "Broken {name} braces",
                }
            }
        },
    )

    assert i18n.translate("bot.pair", name="Ada") == "Hello Ada and {{ other }}"
    assert i18n.translate("bot.pair", name="Ada", other="Grace") == "Hello Ada and Grace"
    assert i18n.translate("bot.pair", name="Ada", extra="ignored") == ("Hello Ada and {{ other }}")
    assert i18n.translate("bot.bad", name="Ada") == "Broken {name} braces"


def test_translate_plurals_use_babel_categories(monkeypatch: pytest.MonkeyPatch) -> None:
    _use_catalogs(
        monkeypatch,
        {
            "en": {
                "bot": {
                    "items_one": "{{count}} item",
                    "items_other": "{{count}} items",
                }
            },
            "ru-RU": {
                "bot": {
                    "items_one": "{{count}} предмет",
                    "items_few": "{{count}} предмета",
                    "items_many": "{{count}} предметов",
                }
            },
            "de-DE": {
                "bot": {
                    "items_other": "{{count}} Einträge",
                    "baseOnly": "Wert {{count}}",
                }
            },
        },
    )

    assert i18n.translate("bot.items", locale="en", count=1) == "1 item"
    assert i18n.translate("bot.items", locale="en", count=2) == "2 items"

    assert i18n.translate("bot.items", locale="ru-RU", count=1) == "1 предмет"
    assert i18n.translate("bot.items", locale="ru-RU", count=2) == "2 предмета"
    assert i18n.translate("bot.items", locale="ru-RU", count=5) == "5 предметов"
    assert i18n.translate("bot.items", locale="ru-RU", count=21) == "21 предмет"

    # Missing plural category falls back to _other.
    assert i18n.translate("bot.items", locale="de-DE", count=1) == "1 Einträge"
    # Missing plural keys fall back to the base key.
    assert i18n.translate("bot.baseOnly", locale="de-DE", count=3) == "Wert 3"
    # Bad plural counts degrade to the _other/base lookup instead of raising.
    assert i18n.translate("bot.items", locale="en", count="abc") == "abc items"


def test_translate_plurals_fall_back_to_english(monkeypatch: pytest.MonkeyPatch) -> None:
    _use_catalogs(
        monkeypatch,
        {
            "en": {"bot": {"items_one": "{{count}} item", "items_other": "{{count}} items"}},
            "de-DE": {"bot": {"otherKey": "x"}},
        },
    )
    assert i18n.translate("bot.items", locale="de-DE", count=2) == "2 items"
    assert i18n.translate("bot.items", locale="de-DE", count=1) == "1 item"


def test_translate_never_raises_on_bad_inputs(monkeypatch: pytest.MonkeyPatch) -> None:
    class Exploding:
        def __str__(self) -> str:
            raise RuntimeError("boom")

    _use_catalogs(monkeypatch, {"en": {"bot": {"greeting": "Hello {{name}}"}}})

    assert i18n.translate("bot.greeting", name=Exploding()) == "Hello {{name}}"
    assert i18n.translate("bot.greeting", locale=object(), name="Ada") == "Hello Ada"  # type: ignore[arg-type]
    assert i18n.translate("bot.greeting", locale=None, fallback_locale=object()) == (  # type: ignore[arg-type]
        "Hello {{name}}"
    )

    # Corrupt catalog shapes degrade to the fallback text instead of raising.
    _use_catalogs(
        monkeypatch,
        {
            "en": {
                "bot": "not-an-object",
                "broken": {"value": ["not", "a", "string"]},
            }
        },
    )
    assert i18n.translate("bot.greeting", default="fallback") == "fallback"
    assert i18n.translate("bot.broken.value", default="fallback") == "fallback"
    assert i18n.translate("bot.greeting") == "bot.greeting"


def test_discord_locale_mapping_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    _use_catalogs(
        monkeypatch,
        {"en": {}, "de-DE": {}, "pt-BR": {}},
        discord_map={"de-DE": "de", "pt-BR": "pt-BR"},
    )

    assert i18n.discord_locale_map() == {"de-DE": "de", "pt-BR": "pt-BR"}
    mapping_copy = i18n.discord_locale_map()
    mapping_copy["fr-FR"] = "fr"
    assert "fr-FR" not in i18n.discord_locale_map()

    assert i18n.canonical_to_discord("de-DE") == "de"
    assert i18n.canonical_to_discord("de-de") == "de"
    assert i18n.canonical_to_discord("de") == "de"
    assert i18n.canonical_to_discord("pt-BR") == "pt-BR"
    assert i18n.canonical_to_discord("fr-FR") is None
    assert i18n.canonical_to_discord(None) is None
    assert i18n.canonical_to_discord("") is None

    assert i18n.discord_to_canonical("de") == "de-DE"
    assert i18n.discord_to_canonical("DE") == "de-DE"
    assert i18n.discord_to_canonical("pt-BR") == "pt-BR"
    assert i18n.discord_to_canonical("pt-br") == "pt-BR"
    assert i18n.discord_to_canonical("fr") is None
    assert i18n.discord_to_canonical(None) is None
    assert i18n.discord_to_canonical("   ") is None


def test_real_discord_mapping_file_loads(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(i18n, "_DISCORD_MAP", None)
    mapping = i18n.discord_locale_map()
    assert isinstance(mapping, dict)
    assert "en" not in mapping
    for tag, code in mapping.items():
        assert isinstance(tag, str)
        assert isinstance(code, str) and code


def test_clear_cache_reloads_from_disk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    locales_dir = tmp_path / "locales"
    (locales_dir / "en").mkdir(parents=True)
    (locales_dir / "en" / "bot.json").write_text(json.dumps({"hello": "Hello"}), encoding="utf-8")
    monkeypatch.setattr(i18n, "LOCALES_DIR", locales_dir)
    monkeypatch.setattr(i18n, "_CATALOGS", None)
    assert i18n.available_locales() == ["en"]
    (locales_dir / "de-DE").mkdir()
    (locales_dir / "de-DE" / "bot.json").write_text(
        json.dumps({"hello": "Hallo"}), encoding="utf-8"
    )
    # Cached until cleared.
    assert i18n.available_locales() == ["en"]
    i18n.clear_cache()
    assert i18n.available_locales() == ["de-DE", "en"]
    assert i18n.translate("bot.hello", locale="de-DE") == "Hallo"
