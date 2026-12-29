"""The timers' scheduler (D-085) on a real event loop. Delays are zero: nothing sleeps."""

import asyncio
import threading
from datetime import timedelta

from orfeo.adapters.clock import LoopScheduler


def test_a_callback_armed_from_a_worker_thread_runs_on_the_loop() -> None:
    async def scenario() -> tuple[int, int]:
        loop = asyncio.get_running_loop()
        rang: asyncio.Future[int] = loop.create_future()
        scheduler = LoopScheduler(loop)

        def arm() -> int:
            _ = scheduler.later(timedelta(0), lambda: rang.set_result(threading.get_ident()))
            return threading.get_ident()

        worker = await asyncio.to_thread(arm)
        return worker, await asyncio.wait_for(rang, 5)

    worker, ringer = asyncio.run(scenario())
    assert worker != ringer == threading.get_ident()


def test_a_cancelled_alarm_never_rings_whether_or_not_it_was_armed_yet() -> None:
    async def scenario() -> list[str]:
        loop = asyncio.get_running_loop()
        rang: list[str] = []
        scheduler = LoopScheduler(loop)
        scheduler.later(timedelta(0), lambda: rang.append("cancelled")).cancel()
        armed = scheduler.later(timedelta(0), lambda: rang.append("armed then cancelled"))
        await asyncio.sleep(0)
        armed.cancel()
        done = loop.create_future()
        _ = scheduler.later(timedelta(0), lambda: done.set_result(None))
        await asyncio.wait_for(done, 5)
        return rang

    assert asyncio.run(scenario()) == []
