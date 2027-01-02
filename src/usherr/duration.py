"""Human-readable duration parsing and formatting."""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from .i18n import translate
from .models import DurationError

_TOKEN_RE = re.compile(r"(\d+)\s*([wdhm])", re.IGNORECASE)

_UNIT_SECONDS = {
    "w": 7 * 24 * 60 * 60,
    "d": 24 * 60 * 60,
    "h": 60 * 60,
    "m": 60,
}


def _examples(locale: str | None) -> str:
    return translate("bot.duration.examples", locale=locale)


def parse_duration(
    text: str,
    *,
    max_days: int = 365,
    now: datetime | None = None,
    locale: str | None = None,
) -> timedelta:
    """Parse a duration such as ``30m``, ``12h``, ``7d``, ``2w`` or ``1d12h``.

    Minimum is 1 minute; maximum is ``max_days`` days. Raises :class:`DurationError`
    for invalid or out-of-range input. ``now`` is accepted for API symmetry and
    future calendar-aware uses. ``locale`` selects the language of the error
    messages (English by default).
    """
    del now  # durations are relative; kept for callers/tests that pass a clock value
    if max_days < 1:
        raise ValueError("max_days must be >= 1")
    examples = _examples(locale)
    raw = (text or "").strip()
    if not raw:
        raise DurationError(translate("bot.duration.required", locale=locale, examples=examples))

    total_seconds = 0
    pos = 0
    found = False
    for match in _TOKEN_RE.finditer(raw):
        if raw[pos : match.start()].strip():
            raise DurationError(
                translate(
                    "bot.duration.invalid",
                    locale=locale,
                    text=repr(text),
                    examples=examples,
                )
            )
        found = True
        amount = int(match.group(1))
        unit = match.group(2).lower()
        total_seconds += amount * _UNIT_SECONDS[unit]
        pos = match.end()
    if not found or raw[pos:].strip():
        raise DurationError(
            translate(
                "bot.duration.invalid",
                locale=locale,
                text=repr(text),
                examples=examples,
            )
        )

    if total_seconds < 60:
        raise DurationError(translate("bot.duration.minimum", locale=locale, examples=examples))
    max_seconds = max_days * 24 * 60 * 60
    if total_seconds > max_seconds:
        raise DurationError(
            translate(
                "bot.duration.maximum",
                locale=locale,
                max_days=max_days,
                examples=examples,
            )
        )
    return timedelta(seconds=total_seconds)


def format_duration(td: timedelta, locale: str | None = None) -> str:
    """Format a timedelta for humans, e.g. ``2d 3h 30m``."""
    total = int(td.total_seconds())
    if total == 0:
        return translate("bot.duration.zero", locale=locale)
    sign = "-" if total < 0 else ""
    total = abs(total)
    days, remainder = divmod(total, 24 * 60 * 60)
    hours, remainder = divmod(remainder, 60 * 60)
    minutes, seconds = divmod(remainder, 60)
    parts: list[str] = []
    if days:
        parts.append(f"{days}{translate('bot.duration.units.days', locale=locale)}")
    if hours:
        parts.append(f"{hours}{translate('bot.duration.units.hours', locale=locale)}")
    if minutes:
        parts.append(f"{minutes}{translate('bot.duration.units.minutes', locale=locale)}")
    if seconds:
        parts.append(f"{seconds}{translate('bot.duration.units.seconds', locale=locale)}")
    return sign + " ".join(parts)
