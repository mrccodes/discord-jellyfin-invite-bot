"""Clock abstraction so time-dependent logic can be tested deterministically."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Protocol


class Clock(Protocol):
    """Source of current UTC time and ISO timestamps (second precision)."""

    def now(self) -> datetime:
        """Return the current timezone-aware UTC datetime."""
        ...

    def iso(self) -> str:
        """Return the current UTC time as an ISO-8601 string with second precision."""
        ...


class SystemClock:
    """Production clock backed by the system clock."""

    def now(self) -> datetime:
        return datetime.now(UTC)

    def iso(self) -> str:
        return self.now().isoformat(timespec="seconds")
