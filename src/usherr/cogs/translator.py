"""Discord slash-command translator backed by the backend message catalogs."""

from __future__ import annotations

import logging
from typing import Any

import discord
from discord import app_commands

from .. import i18n

log = logging.getLogger("usherr.cogs.translator")

_MISSING = "\x00usherr-missing\x00"


class CatalogTranslator(app_commands.Translator):
    """Translate ``locale_str`` command metadata from JSON catalogs.

    Accepts either a settings object or a callable returning one; only its
    ``discord_locale`` value is consulted, never ``webui.default_locale``.
    Returns ``None`` for unmapped locales, missing keys, English-identical
    results and any error so a broken catalog cannot fail ``tree.sync``.
    """

    def __init__(self, settings: Any = None) -> None:
        self._settings = settings

    def _discord_default(self) -> str | None:
        settings = self._settings
        if callable(settings):
            settings = settings()
        value = getattr(settings, "discord_locale", None)
        return value if isinstance(value, str) else None

    async def translate(
        self,
        string: app_commands.locale_str,
        locale: discord.Locale,
        context: Any,
    ) -> str | None:
        try:
            code = getattr(locale, "value", locale)
            if not isinstance(code, str) or not code.strip():
                return None
            canonical = i18n.discord_to_canonical(code)
            if canonical is None:
                return None
            if canonical not in i18n.available_locales():
                return None
            message = getattr(string, "message", string)
            if not isinstance(message, str) or not message.strip():
                return None
            english = i18n.translate(message, locale=i18n.DEFAULT_LOCALE, default=_MISSING)
            if english == _MISSING:
                return None
            translated = i18n.translate(
                message,
                locale=canonical,
                default=_MISSING,
                fallback_locale=self._discord_default(),
            )
            if translated in (_MISSING, english) or not translated.strip():
                return None
            return translated
        except Exception:
            log.debug("catalog translation failed", exc_info=True)
            return None


__all__ = ["CatalogTranslator"]
