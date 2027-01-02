"""Backend message catalogs, locale resolution and Discord locale mapping.

Catalogs live beside this module in ``locales/<tag>/<namespace>.json`` using the
same nested JSON format as the Web UI catalogs: dotted key paths, named
``{{placeholder}}`` interpolation and CLDR plural suffix keys
(``_one``/``_other``/...). Only directories are treated as locales; top-level
files such as ``discord_locales.json`` and ``review-state.json`` are data and
metadata, never locales.

Runtime lookups never raise: unknown locales, missing keys, empty or
whitespace-only values and invalid parameters degrade to the caller's fallback
locale, then English, then the caller-provided default or the key itself.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from babel import Locale as BabelLocale

log = logging.getLogger("usherr.i18n")

LOCALES_DIR = Path(__file__).resolve().parent / "locales"
DEFAULT_LOCALE = "en"
DISCORD_LOCALES_FILE = "discord_locales.json"

_LOCALE_TAG_RE = re.compile(r"^[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$")
_PLACEHOLDER_RE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")

# tag -> namespace -> parsed JSON object. Tests may replace this with synthetic
# catalogs or call clear_cache().
_CATALOGS: dict[str, dict[str, dict[str, Any]]] | None = None
# canonical tag -> Discord locale code. Tests may replace this directly.
_DISCORD_MAP: dict[str, str] | None = None


def clear_cache() -> None:
    """Drop cached catalog and Discord mapping data (used by tests)."""
    global _CATALOGS, _DISCORD_MAP
    _CATALOGS = None
    _DISCORD_MAP = None


def _read_json_object(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as handle:
            data: Any = json.load(handle)
    except (OSError, ValueError, TypeError):
        log.warning("could not read JSON data from %s", path)
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(key): value for key, value in data.items()}


def _load_catalogs() -> dict[str, dict[str, dict[str, Any]]]:
    global _CATALOGS
    if _CATALOGS is not None:
        return _CATALOGS
    catalogs: dict[str, dict[str, dict[str, Any]]] = {}
    try:
        entries = sorted(LOCALES_DIR.iterdir(), key=lambda path: path.name)
    except OSError:
        entries = []
    for entry in entries:
        if not entry.is_dir() or not _LOCALE_TAG_RE.match(entry.name):
            continue
        namespaces: dict[str, dict[str, Any]] = {}
        try:
            files = sorted(entry.glob("*.json"), key=lambda path: path.name)
        except OSError:
            files = []
        for file_path in files:
            namespaces[file_path.stem] = _read_json_object(file_path)
        catalogs[entry.name] = namespaces
    _CATALOGS = catalogs
    return catalogs


def available_locales() -> list[str]:
    """Return the canonical tags of shipped backend catalogs (always includes en)."""
    tags = set(_load_catalogs())
    tags.add(DEFAULT_LOCALE)
    return sorted(tags)


def _match_locale(candidate: object, tags: Sequence[str]) -> str | None:
    """Match one input tag against shipped tags: exact, then unique base language."""
    if not isinstance(candidate, str):
        return None
    raw = candidate.strip()
    if not raw:
        return None
    normalized = raw.replace("_", "-").lower()
    for tag in tags:
        if tag.lower() == normalized:
            return tag
    base = normalized.split("-", 1)[0]
    if not base:
        return None
    same_base = [tag for tag in tags if tag.lower().replace("_", "-").split("-", 1)[0] == base]
    if len(same_base) == 1:
        return same_base[0]
    return None


def resolve_locale_tag(requested: str | None, *, default: str | None = None) -> str:
    """Resolve a requested locale tag to a shipped canonical tag.

    Order: exact case-insensitive match, unique same-base-language shipped tag,
    the caller's ``default`` (resolved by the same rule), then ``en``.
    """
    try:
        tags = available_locales()
        matched = _match_locale(requested, tags)
        if matched is not None:
            return matched
        fallback = _match_locale(default, tags)
        if fallback is not None:
            return fallback
    except Exception:
        log.debug("locale resolution failed for %r", requested, exc_info=True)
    return DEFAULT_LOCALE


def _locale_chain(locale: str | None, fallback_locale: str | None) -> list[str]:
    tags = available_locales()
    chain: list[str] = []
    requested = _match_locale(locale, tags)
    if requested is not None:
        chain.append(requested)
    if requested != DEFAULT_LOCALE:
        fallback = _match_locale(fallback_locale, tags)
        if fallback is not None and fallback not in chain:
            chain.append(fallback)
    if DEFAULT_LOCALE not in chain:
        chain.append(DEFAULT_LOCALE)
    return chain


def _plural_category(tag: str, count: object) -> str | None:
    if isinstance(count, bool):
        number: int | float = int(count)
    elif isinstance(count, (int, float)):
        number = count
    elif isinstance(count, str):
        text = count.strip()
        if not text:
            return None
        try:
            number = int(text)
        except ValueError:
            try:
                number = float(text)
            except ValueError:
                return None
    else:
        return None
    try:
        parsed = BabelLocale.parse(tag.replace("-", "_"))
        return str(parsed.plural_form(number))
    except Exception:
        return None


def _lookup(tag: str, namespace: str, path: str) -> str | None:
    node: Any = _load_catalogs().get(tag, {}).get(namespace)
    if not isinstance(node, dict):
        return None
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    if isinstance(node, str) and node.strip() != "":
        return node
    return None


def _find_template(
    chain: Sequence[str],
    namespace: str,
    path: str,
    *,
    count_present: bool,
    count: object,
) -> str | None:
    for tag in chain:
        if not count_present:
            value = _lookup(tag, namespace, path)
            if value is not None:
                return value
            continue
        category = _plural_category(tag, count)
        candidates: list[str] = []
        if category:
            candidates.append(f"{path}_{category}")
        candidates.append(f"{path}_other")
        candidates.append(path)
        seen: set[str] = set()
        for candidate in candidates:
            if candidate in seen:
                continue
            seen.add(candidate)
            value = _lookup(tag, namespace, candidate)
            if value is not None:
                return value
    return None


def _interpolate(template: str, params: Mapping[str, Any]) -> str:
    if not params:
        return template

    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in params:
            return match.group(0)
        try:
            return str(params[name])
        except Exception:
            return match.group(0)

    return _PLACEHOLDER_RE.sub(replace, template)


def _split_key(key: str) -> tuple[str, str] | None:
    namespace, separator, path = key.partition(".")
    if not separator or not namespace or not path:
        return None
    return namespace, path


def translate(
    key: str,
    locale: str | None = None,
    *,
    default: str | None = None,
    fallback_locale: str | None = None,
    **params: Any,
) -> str:
    """Translate ``<namespace>.<dotted.path>`` for ``locale``.

    Resolution order: requested tag (exact/unique-base) -> ``fallback_locale``
    (same rule) -> ``en``. A missing key or an empty/whitespace-only value is
    treated as missing and falls through the chain. If the key is absent from
    English too, ``default`` is returned when given, otherwise the key itself.
    Never raises.
    """
    fallback_text: str = default if default is not None else key
    try:
        if not isinstance(key, str):
            return str(fallback_text)
        parts = _split_key(key)
        if parts is None:
            return fallback_text
        namespace, path = parts
        chain = _locale_chain(locale, fallback_locale)
        count_present = "count" in params and params["count"] is not None
        template = _find_template(
            chain,
            namespace,
            path,
            count_present=count_present,
            count=params.get("count"),
        )
        if template is None:
            return fallback_text
        return _interpolate(template, params)
    except Exception:
        log.debug("translation lookup failed for %r", key, exc_info=True)
        return fallback_text


def _load_discord_map() -> dict[str, str]:
    global _DISCORD_MAP
    if _DISCORD_MAP is not None:
        return _DISCORD_MAP
    raw = _read_json_object(LOCALES_DIR / DISCORD_LOCALES_FILE)
    mapping: dict[str, str] = {}
    for tag, code in raw.items():
        if isinstance(tag, str) and isinstance(code, str):
            mapping[tag] = code
    _DISCORD_MAP = mapping
    return mapping


def discord_locale_map() -> dict[str, str]:
    """Return a copy of the canonical-tag -> Discord-locale-code mapping."""
    return dict(_load_discord_map())


def canonical_to_discord(tag: str | None) -> str | None:
    """Map a canonical catalog tag (or input tag) to a Discord locale code."""
    try:
        mapping = _load_discord_map()
        if not mapping:
            return None
        matched = _match_locale(tag, sorted(mapping))
        if matched is None:
            return None
        return mapping.get(matched)
    except Exception:
        return None


def discord_to_canonical(code: str | None) -> str | None:
    """Map a Discord locale code back to its canonical catalog tag."""
    try:
        if not isinstance(code, str) or not code.strip():
            return None
        raw = code.strip()
        mapping = _load_discord_map()
        for tag, discord_code in mapping.items():
            if discord_code == raw:
                return tag
        lowered = raw.lower()
        for tag, discord_code in mapping.items():
            if discord_code.lower() == lowered:
                return tag
        return None
    except Exception:
        return None


def _discord_code(raw: Any) -> str | None:
    if raw is None:
        return None
    value = getattr(raw, "value", raw)
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def interaction_locale(interaction: Any, settings: Any) -> str:
    """Resolve the reply locale for a Discord interaction.

    Order: interaction locale -> guild locale (both inverse-mapped through
    ``discord_locales.json`` to a shipped catalog) -> ``settings.discord_locale``
    -> ``en``. Never raises and never consults ``webui.default_locale``.
    """
    fallback = getattr(settings, "discord_locale", None)
    try:
        tags = available_locales()
        for attr in ("locale", "guild_locale"):
            code = _discord_code(getattr(interaction, attr, None))
            if code is None:
                continue
            canonical = discord_to_canonical(code)
            if canonical is None:
                continue
            matched = _match_locale(canonical, tags)
            if matched is not None:
                return matched
    except Exception:
        log.debug("interaction locale resolution failed", exc_info=True)
    return resolve_locale_tag(None, default=fallback if isinstance(fallback, str) else None)


__all__ = [
    "DEFAULT_LOCALE",
    "LOCALES_DIR",
    "available_locales",
    "canonical_to_discord",
    "clear_cache",
    "discord_locale_map",
    "discord_to_canonical",
    "interaction_locale",
    "resolve_locale_tag",
    "translate",
]
