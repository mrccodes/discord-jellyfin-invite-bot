from __future__ import annotations

from datetime import UTC, datetime

from tests.conftest import FakeClock
from usherr.clock import SystemClock
from usherr.logging_setup import LOG_FORMAT, configure_logging


def test_system_clock_now_is_utc_aware() -> None:
    clock = SystemClock()
    moment = clock.now()
    assert moment.tzinfo is not None
    assert moment.utcoffset() == UTC.utcoffset(moment)


def test_system_clock_iso_has_second_precision() -> None:
    clock = SystemClock()
    value = clock.iso()
    parsed = datetime.fromisoformat(value)
    assert parsed.tzinfo is not None
    assert parsed.microsecond == 0
    assert len(value) == len("2026-01-01T00:00:00+00:00")


def test_fake_clock() -> None:
    clock = FakeClock(datetime(2026, 1, 1, tzinfo=UTC))
    assert clock.iso() == "2026-01-01T00:00:00+00:00"
    clock.advance(hours=1, minutes=30)
    assert clock.now().hour == 1
    assert clock.iso() == "2026-01-01T01:30:00+00:00"
    clock.set(datetime(2027, 2, 3, 4, 5, 6, tzinfo=UTC))
    assert clock.now().year == 2027


def test_configure_logging_format_and_levels() -> None:
    assert LOG_FORMAT == "%(asctime)s %(levelname)s %(name)s: %(message)s"
    configure_logging("debug")
    import logging

    assert logging.getLogger().level == logging.DEBUG
    assert logging.getLogger("usherr").level == logging.DEBUG
    configure_logging("not-a-level")
    assert logging.getLogger().level == logging.INFO
