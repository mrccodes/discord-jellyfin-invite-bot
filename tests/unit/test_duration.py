from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from usherr.duration import format_duration, parse_duration
from usherr.models import DurationError


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("30m", timedelta(minutes=30)),
        ("12h", timedelta(hours=12)),
        ("7d", timedelta(days=7)),
        ("2w", timedelta(weeks=2)),
        ("1d12h", timedelta(days=1, hours=12)),
        ("1w2d3h4m", timedelta(weeks=1, days=2, hours=3, minutes=4)),
        ("  1D 12H  ", timedelta(days=1, hours=12)),
        ("1h 30m", timedelta(hours=1, minutes=30)),
        ("90m", timedelta(minutes=90)),
        ("1m", timedelta(minutes=1)),
        ("365d", timedelta(days=365)),
    ],
)
def test_parse_duration_valid(text: str, expected: timedelta) -> None:
    assert parse_duration(text) == expected


def test_parse_duration_accepts_now_argument() -> None:
    moment = datetime(2026, 1, 1, tzinfo=UTC)
    assert parse_duration("2h", now=moment) == timedelta(hours=2)


def test_parse_duration_max_days_boundary() -> None:
    assert parse_duration("30d", max_days=30) == timedelta(days=30)
    with pytest.raises(DurationError, match="at most 30 days"):
        parse_duration("30d1m", max_days=30)


@pytest.mark.parametrize(
    "text",
    ["", "   ", "0m", "30s", "abc", "1x", "1d-2h", "1d2", "d", "1.5h", "1 day"],
)
def test_parse_duration_invalid(text: str) -> None:
    with pytest.raises(DurationError) as exc_info:
        parse_duration(text)
    message = str(exc_info.value)
    if text in ("", "   "):
        assert "required" in message.lower()
    else:
        assert "Examples" in message or "at least" in message


def test_parse_duration_min_and_max_messages() -> None:
    with pytest.raises(DurationError, match="at least 1 minute"):
        parse_duration("0m")
    with pytest.raises(DurationError, match="at most 365 days"):
        parse_duration("366d")


def test_parse_duration_invalid_max_days() -> None:
    with pytest.raises(ValueError, match="max_days"):
        parse_duration("1h", max_days=0)


@pytest.mark.parametrize(
    ("td", "expected"),
    [
        (timedelta(0), "0m"),
        (timedelta(seconds=45), "45s"),
        (timedelta(minutes=30), "30m"),
        (timedelta(hours=12), "12h"),
        (timedelta(days=2, hours=3, minutes=30), "2d 3h 30m"),
        (timedelta(days=1, seconds=5), "1d 5s"),
        (timedelta(seconds=-90), "-1m 30s"),
    ],
)
def test_format_duration(td: timedelta, expected: str) -> None:
    assert format_duration(td) == expected
