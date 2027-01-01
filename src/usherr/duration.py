"""Human-readable duration parsing and formatting."""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from .models import DurationError

_EXAMPLES = "Examples: 30m, 12h, 7d, 2w, 1d12h."

_TOKEN_RE = re.compile(r"(\d+)\s*([wdhm])", re.IGNORECASE)

_UNIT_SECONDS = {
    "w": 7 * 24 * 60 * 60,
    "d": 24 * 60 * 60,
    "h": 60 * 60,
    "m": 60,
}


def parse_duration(text: str, *, max_days: int = 365, now: datetime | None = None) -> timedelta:
    """Parse a duration such as ``30m``, ``12h``, ``7d``, ``2w`` or ``1d12h``.

    Minimum is 1 minute; maximum is ``max_days`` days. Raises :class:`DurationError`
    for invalid or out-of-range input. ``now`` is accepted for API symmetry and
    future calendar-aware uses.
    """
    del now  # durations are relative; kept for callers/tests that pass a clock value
    if max_days < 1:
        raise ValueError("max_days must be >= 1")
    raw = (text or "").strip()
    if not raw:
        raise DurationError(f"Duration is required. {_EXAMPLES}")

    total_seconds = 0
    pos = 0
    found = False
    for match in _TOKEN_RE.finditer(raw):
        if raw[pos : match.start()].strip():
            raise DurationError(f"Invalid duration {text!r}. {_EXAMPLES}")
        found = True
        amount = int(match.group(1))
        unit = match.group(2).lower()
        total_seconds += amount * _UNIT_SECONDS[unit]
        pos = match.end()
    if not found or raw[pos:].strip():
        raise DurationError(f"Invalid duration {text!r}. {_EXAMPLES}")

    if total_seconds < 60:
        raise DurationError(f"Duration must be at least 1 minute. {_EXAMPLES}")
    max_seconds = max_days * 24 * 60 * 60
    if total_seconds > max_seconds:
        raise DurationError(f"Duration must be at most {max_days} days. {_EXAMPLES}")
    return timedelta(seconds=total_seconds)


def format_duration(td: timedelta) -> str:
    """Format a timedelta for humans, e.g. ``2d 3h 30m``."""
    total = int(td.total_seconds())
    if total == 0:
        return "0m"
    sign = "-" if total < 0 else ""
    total = abs(total)
    days, remainder = divmod(total, 24 * 60 * 60)
    hours, remainder = divmod(remainder, 60 * 60)
    minutes, seconds = divmod(remainder, 60)
    parts: list[str] = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if minutes:
        parts.append(f"{minutes}m")
    if seconds:
        parts.append(f"{seconds}s")
    return sign + " ".join(parts)
