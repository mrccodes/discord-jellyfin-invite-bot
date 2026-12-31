from __future__ import annotations

import asyncio
import logging

from usherr.scheduler import Scheduler


async def test_run_once_executes_tasks_in_order_and_isolates_exceptions(caplog) -> None:
    events: list[str] = []

    async def first() -> None:
        events.append("first")

    async def broken() -> None:
        events.append("broken")
        raise RuntimeError("boom")

    async def last() -> None:
        events.append("last")

    scheduler = Scheduler(10, [first, broken, last])
    with caplog.at_level(logging.ERROR, logger="usherr.scheduler"):
        await scheduler.run_once()
    assert events == ["first", "broken", "last"]
    assert "scheduler task" in caplog.text
    assert scheduler.running is False


async def test_run_once_with_no_tasks() -> None:
    scheduler = Scheduler(5, [])
    await scheduler.run_once()
    assert scheduler.running is False


async def test_start_runs_immediately_and_stop_cancels(caplog) -> None:
    called = asyncio.Event()
    count = 0

    async def task() -> None:
        nonlocal count
        count += 1
        called.set()

    scheduler = Scheduler(60, [task])
    scheduler.start()
    assert scheduler.running is True
    await asyncio.wait_for(called.wait(), timeout=1)
    await scheduler.stop()
    assert scheduler.running is False
    assert count == 1
    await asyncio.sleep(0)
    assert count == 1


async def test_start_is_idempotent() -> None:
    called = asyncio.Event()
    count = 0

    async def task() -> None:
        nonlocal count
        count += 1
        called.set()

    scheduler = Scheduler(60, [task])
    scheduler.start()
    scheduler.start()
    await asyncio.wait_for(called.wait(), timeout=1)
    await asyncio.sleep(0)
    await scheduler.stop()
    assert count == 1


async def test_loop_repeats_every_interval() -> None:
    reached = asyncio.Event()
    count = 0

    async def task() -> None:
        nonlocal count
        count += 1
        if count >= 2:
            reached.set()

    scheduler = Scheduler(0.01, [task])
    scheduler.start()
    await asyncio.wait_for(reached.wait(), timeout=1)
    await scheduler.stop()
    assert count >= 2
    assert scheduler.running is False


async def test_loop_continues_after_task_exception(caplog) -> None:
    reached = asyncio.Event()
    calls: list[str] = []

    async def broken() -> None:
        calls.append("broken")
        raise RuntimeError("nope")

    async def good() -> None:
        calls.append("good")
        if calls.count("good") >= 2:
            reached.set()

    scheduler = Scheduler(0.01, [broken, good])
    with caplog.at_level(logging.ERROR, logger="usherr.scheduler"):
        scheduler.start()
        await asyncio.wait_for(reached.wait(), timeout=1)
        await scheduler.stop()
    assert calls.count("broken") >= 2
    assert calls.count("good") >= 2
    assert calls.index("broken") < calls.index("good")


async def test_stop_cancels_blocked_task_and_suppresses_cancelled_error() -> None:
    started = asyncio.Event()
    blocker = asyncio.Event()

    async def blocking() -> None:
        started.set()
        await blocker.wait()

    scheduler = Scheduler(60, [blocking])
    scheduler.start()
    await asyncio.wait_for(started.wait(), timeout=1)
    await scheduler.stop()
    assert scheduler.running is False


async def test_stop_before_start_and_restart() -> None:
    called = asyncio.Event()
    count = 0

    async def task() -> None:
        nonlocal count
        count += 1
        called.set()

    scheduler = Scheduler(60, [task])
    await scheduler.stop()
    assert scheduler.running is False

    scheduler.start()
    await asyncio.wait_for(called.wait(), timeout=1)
    await scheduler.stop()
    assert count == 1

    called.clear()
    scheduler.start()
    await asyncio.wait_for(called.wait(), timeout=1)
    await scheduler.stop()
    assert count == 2


async def test_stop_twice_is_safe() -> None:
    async def task() -> None:
        return None

    scheduler = Scheduler(60, [task])
    scheduler.start()
    await asyncio.sleep(0)
    await scheduler.stop()
    await scheduler.stop()
    assert scheduler.running is False
