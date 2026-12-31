"""Periodic maintenance loop independent of discord.py."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence

log = logging.getLogger("usherr.scheduler")


class Scheduler:
    """Runs a sequence of async tasks every ``interval_seconds``."""

    def __init__(
        self,
        interval_seconds: int,
        tasks: Sequence[Callable[[], Awaitable[None]]],
    ) -> None:
        self.interval_seconds = interval_seconds
        self.tasks = list(tasks)
        self.running: bool = False
        self._task: asyncio.Task[None] | None = None

    async def run_once(self) -> None:
        for task in self.tasks:
            try:
                await task()
            except Exception:
                log.exception("scheduler task %r failed", getattr(task, "__name__", task))

    async def _loop(self) -> None:
        try:
            while self.running:
                await self.run_once()
                if not self.running:
                    break
                await asyncio.sleep(self.interval_seconds)
        except asyncio.CancelledError:
            return

    def start(self) -> None:
        if self._task is not None and not self._task.done():
            self.running = True
            return
        self.running = True
        self._task = asyncio.create_task(self._loop(), name="usherr-scheduler")

    async def stop(self) -> None:
        self.running = False
        task = self._task
        self._task = None
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:
                log.exception("scheduler task raised during shutdown")
