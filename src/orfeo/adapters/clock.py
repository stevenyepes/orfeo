import asyncio
from collections.abc import Callable
from datetime import UTC, datetime, timedelta


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


class LocalClock:
    """The wall clock in the machine's time zone: what a person asking the time means."""

    def now(self) -> datetime:
        return datetime.now().astimezone()


class _LoopAlarm:
    """A `call_later` armed from any thread. Arming and cancelling both go through the
    loop's queue, in order, so a cancel always finds the alarm armed."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop: asyncio.AbstractEventLoop = loop
        self._handle: asyncio.TimerHandle | None = None

    def arm(self, delay: float, callback: Callable[[], None]) -> None:
        self._handle = self._loop.call_later(delay, callback)

    def cancel(self) -> None:
        self._loop.call_soon_threadsafe(self._disarm)

    def _disarm(self) -> None:
        if self._handle is not None:
            self._handle.cancel()


class LoopScheduler:
    """Callbacks on an asyncio event loop (D-085): `later` may be called from a worker
    thread, and the callback always runs on the loop."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop: asyncio.AbstractEventLoop = loop

    def later(self, delay: timedelta, callback: Callable[[], None]) -> _LoopAlarm:
        alarm = _LoopAlarm(self._loop)
        self._loop.call_soon_threadsafe(alarm.arm, delay.total_seconds(), callback)
        return alarm
