"""Timers and reminders in the daemon (D-085), across its restarts (D-103). Alarms ring
when the test says so, on a clock the test moves: nothing waits for a timer's real
length."""

import asyncio
import logging
import time
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest

from orfeo.adapters.timers.json_file import JsonTimers
from orfeo.application.ports import Failure
from orfeo.domain.feedback import Earcon
from orfeo.domain.language import Language
from orfeo.domain.timers import Timer, TimerBook
from tests.fakes import (
    ManualClock,
    ManualScheduler,
    MemoryHistory,
    RecordingPlayer,
    ScriptedNotifier,
    ScriptedRunner,
    ScriptedTimerStore,
)
from tests.integration.daemon_harness import (
    Client,
    Message,
    ask,
    factory,
    running,
    until_event,
    write_plugin,
)


@pytest.fixture
def sock(private_runtime: Path) -> Path:
    return private_runtime / "orfeo" / "orfeo.sock"


@pytest.fixture
def plugin(tmp_path: Path) -> Path:
    return write_plugin(tmp_path)


async def until_toasts(notifier: ScriptedNotifier, count: int) -> None:
    for _ in range(500):
        if len(notifier.calls) >= count:
            return
        await asyncio.sleep(0.01)
    pytest.fail(f"only {len(notifier.calls)} toasts of {count}")


def test_a_reminder_goes_off_with_its_alarm_its_event_and_its_toast(
    plugin: Path, sock: Path
) -> None:
    clock, scheduler, player = ManualClock(), ManualScheduler(), RecordingPlayer()
    notifier = ScriptedNotifier(None, None)
    build = factory(
        plugin, runner=ScriptedRunner(), notifier=notifier, history=MemoryHistory(), clock=clock
    )

    async def scenario() -> tuple[Message, Message, list[Message], Message]:
        async with running(build, sock, sounds=player, scheduler=scheduler):
            watcher = await Client.connect(sock)
            await watcher.ask({"cmd": "subscribe"})
            said = "recuérdame en 20 minutos sacar la ropa"
            answer = await ask(sock, {"cmd": "transcript", "text": said})
            status = await ask(sock, {"cmd": "status"})
            clock.advance(20 * 60)
            scheduler.ring()
            seen = await until_event(watcher, "timer_fired")
            await until_toasts(notifier, 2)
            await watcher.close()
            return answer, status, seen, await ask(sock, {"cmd": "status"})

    answer, status, seen, after = asyncio.run(scenario())
    assert answer == {
        "ok": True,
        "outcome": "handled",
        "intent": "remind",
        "detail": "reminder 1 set for 1200 s",
    }
    assert (status["timers"], status["undo"]) == (1, "remind")
    assert seen[-1] == {
        "event": "timer_fired",
        "id": 1,
        "kind": "reminder",
        "title": "Recordatorio",
        "text": "sacar la ropa",
        "lang": "es",
    }
    assert notifier.calls == [
        ("Orfeo", "Te lo recuerdo en 20 min: sacar la ropa"),
        ("Recordatorio", "sacar la ropa"),
    ]
    assert player.played == [Earcon.SUCCESS, Earcon.ALARM]
    assert after["timers"] == 0


def test_a_timer_going_off_makes_no_toast_while_a_ui_watches(plugin: Path, sock: Path) -> None:
    clock, scheduler = ManualClock(), ManualScheduler()
    notifier = ScriptedNotifier()
    build = factory(
        plugin, runner=ScriptedRunner(), notifier=notifier, history=MemoryHistory(), clock=clock
    )

    async def scenario() -> list[Message]:
        async with running(build, sock, scheduler=scheduler):
            ui = await Client.connect(sock)
            await ui.ask({"cmd": "subscribe", "ui": True})
            _ = await ask(sock, {"cmd": "transcript", "text": "set a timer for 5 minutes"})
            clock.advance(5 * 60)
            scheduler.ring()
            seen = await until_event(ui, "timer_fired")
            await ui.close()
            return seen

    seen = asyncio.run(scenario())
    assert seen[-1] == {
        "event": "timer_fired",
        "id": 1,
        "kind": "timer",
        "title": "Timer",
        "text": "Time's up! 5 min went by.",
        "lang": "en",
    }
    assert notifier.calls == []


def test_undo_cancels_the_timer_just_set(plugin: Path, sock: Path) -> None:
    scheduler = ManualScheduler()
    build = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(None, None),
        history=MemoryHistory(),
    )

    async def scenario() -> tuple[list[Message], Message]:
        async with running(build, sock, scheduler=scheduler):
            watcher = await Client.connect(sock)
            await watcher.ask({"cmd": "subscribe"})
            _ = await ask(sock, {"cmd": "transcript", "text": "pon un temporizador de 5 minutos"})
            _ = await ask(sock, {"cmd": "transcript", "text": "deshaz"})
            seen = await until_event(watcher, "undone")
            await watcher.close()
            return seen, await ask(sock, {"cmd": "status"})

    seen, status = asyncio.run(scenario())
    assert seen[-1] == {
        "event": "undone",
        "outcome": "handled",
        "intent": "undo",
        "detail": "undo of timer_set: cancelled timer 1",
        "lang": "es",
        "say": "Temporizador cancelado",
    }
    assert (status["timers"], status["undo"]) == (0, None)
    assert scheduler.alarms[0].cancelled


def test_a_stopping_daemon_without_a_store_says_which_timers_it_loses(
    plugin: Path, sock: Path, caplog: pytest.LogCaptureFixture
) -> None:
    scheduler = ManualScheduler()
    build = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(None, None),
        history=MemoryHistory(),
    )

    async def scenario() -> None:
        async with running(build, sock, scheduler=scheduler):
            for text in ("pon un temporizador de 5 minutos", "remind me in an hour to call mom"):
                _ = await ask(sock, {"cmd": "transcript", "text": text})

    with caplog.at_level(logging.WARNING, logger="orfeo.entrypoints.daemon"):
        asyncio.run(scenario())
    assert "2 pending timer(s) lost, not saved" in caplog.text
    assert "timer 1 (5 min left)" in caplog.text
    assert "reminder 2 (1 h left)" in caplog.text
    assert "call mom" not in caplog.text
    assert all(alarm.cancelled for alarm in scheduler.alarms)


@pytest.fixture
def utc(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The machine's zone, which `timers.json` loads a due time in, set to UTC."""
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.mark.usefixtures("utc")
def test_timers_survive_a_restart_and_one_due_meanwhile_rings_as_missed(
    plugin: Path, sock: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    store = JsonTimers(tmp_path / "state" / "timers.json")
    clock, player = ManualClock(), RecordingPlayer()
    first, second = ScriptedNotifier(None, None), ScriptedNotifier(None, None)

    async def before() -> None:
        build = factory(
            plugin, runner=ScriptedRunner(), notifier=first, history=MemoryHistory(), clock=clock
        )
        async with running(build, sock, scheduler=ManualScheduler(), timer_store=store):
            for text in ("recuérdame en 20 minutos sacar la ropa", "set a timer for 1 hour"):
                _ = await ask(sock, {"cmd": "transcript", "text": text})

    async def after() -> tuple[Message, Message, ManualScheduler]:
        scheduler = ManualScheduler()
        build = factory(
            plugin, runner=ScriptedRunner(), notifier=second, history=MemoryHistory(), clock=clock
        )
        async with running(build, sock, sounds=player, scheduler=scheduler, timer_store=store):
            await until_toasts(second, 1)
            status = await ask(sock, {"cmd": "status"})
            answer = await ask(sock, {"cmd": "transcript", "text": "¿cuánto falta?"})
            return status, answer, scheduler

    with caplog.at_level(logging.INFO, logger="orfeo.entrypoints.daemon"):
        asyncio.run(before())
        clock.advance(30 * 60)
        status, answer, scheduler = asyncio.run(after())
    assert "2 pending timer(s) kept for the next start: reminder 1" in caplog.text
    assert "1 pending timer(s) restored" in caplog.text
    assert "sacar la ropa" not in caplog.text
    assert second.calls[0] == ("Recordatorio perdido", "sacar la ropa (era a las 09:20)")
    assert player.played[0] == Earcon.ALARM
    assert status["timers"] == 1
    assert answer["outcome"] == "answered"
    assert second.calls[1][1] == "Faltan 30 min."
    assert [a.delay for a in scheduler.alarms] == [timedelta(seconds=10)]


def test_a_missed_timer_rings_at_start_and_ids_continue(plugin: Path, sock: Path) -> None:
    clock = ManualClock()
    missed = Timer(3, timedelta(minutes=5), clock.at - timedelta(minutes=1), Language.EN)
    store = ScriptedTimerStore(TimerBook((missed,), last_id=3), None, None)
    notifier = ScriptedNotifier(None, None)
    build = factory(
        plugin, runner=ScriptedRunner(), notifier=notifier, history=MemoryHistory(), clock=clock
    )

    async def scenario() -> Message:
        async with running(build, sock, scheduler=ManualScheduler(), timer_store=store):
            await until_toasts(notifier, 1)
            return await ask(sock, {"cmd": "transcript", "text": "set a timer for 5 minutes"})

    answer = asyncio.run(scenario())
    assert notifier.calls[0] == (
        "Missed timer",
        "5 min timer: due at 08:59, while Orfeo was off.",
    )
    assert answer["detail"] == "timer 4 set for 300 s"
    assert store.saved[0] == TimerBook((), last_id=3)
    assert [t.id for t in store.saved[1].timers] == [4]


def test_a_book_that_cannot_be_loaded_is_logged_and_the_daemon_starts_empty(
    plugin: Path, sock: Path, caplog: pytest.LogCaptureFixture
) -> None:
    store = ScriptedTimerStore(Failure("ignoring timers.json, moved to timers.json.bad: x"))
    build = factory(
        plugin, runner=ScriptedRunner(), notifier=ScriptedNotifier(), history=MemoryHistory()
    )

    async def scenario() -> Message:
        async with running(build, sock, scheduler=ManualScheduler(), timer_store=store):
            return await ask(sock, {"cmd": "status"})

    with caplog.at_level(logging.WARNING, logger="orfeo.entrypoints.daemon"):
        status = asyncio.run(scenario())
    assert status["timers"] == 0
    assert "no timers restored: ignoring timers.json, moved to timers.json.bad" in caplog.text


def test_without_a_scheduler_timers_fail_and_say_why(plugin: Path, sock: Path) -> None:
    build = factory(
        plugin, runner=ScriptedRunner(), notifier=ScriptedNotifier(), history=MemoryHistory()
    )

    async def scenario() -> Message:
        async with running(build, sock):
            return await ask(sock, {"cmd": "transcript", "text": "¿cuánto falta?"})

    answer = asyncio.run(scenario())
    assert answer["outcome"] == "failed"
    assert answer["detail"] == "timer_status needs the daemon (orfeo daemon)"


def test_a_timer_toast_that_cannot_be_shown_is_logged(
    plugin: Path, sock: Path, caplog: pytest.LogCaptureFixture
) -> None:
    clock, scheduler = ManualClock(), ManualScheduler()
    notifier = ScriptedNotifier(None, Failure("no notification daemon"))
    build = factory(
        plugin, runner=ScriptedRunner(), notifier=notifier, history=MemoryHistory(), clock=clock
    )

    async def scenario() -> None:
        async with running(build, sock, scheduler=scheduler):
            _ = await ask(sock, {"cmd": "transcript", "text": "set a timer for 5 minutes"})
            clock.advance(5 * 60)
            scheduler.ring()
            await until_toasts(notifier, 2)
            for _ in range(500):
                if "timer toast not shown" in caplog.text:
                    return
                await asyncio.sleep(0.01)

    with caplog.at_level(logging.WARNING, logger="orfeo.entrypoints.daemon"):
        asyncio.run(scenario())
    assert "timer toast not shown: no notification daemon" in caplog.text


def test_a_timer_too_late_is_dropped_and_a_failed_save_is_logged(
    plugin: Path, sock: Path, caplog: pytest.LogCaptureFixture
) -> None:
    clock = ManualClock()
    gone = Timer(2, timedelta(hours=1), clock.at - timedelta(days=2), Language.ES, "la cita")
    full = Failure("cannot save timers.json: No space left on device")
    store = ScriptedTimerStore(TimerBook((gone,), last_id=2), None, full)
    build = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(None),
        history=MemoryHistory(),
        clock=clock,
    )

    async def scenario() -> None:
        async with running(build, sock, scheduler=ManualScheduler(), timer_store=store):
            _ = await ask(sock, {"cmd": "transcript", "text": "set a timer for 5 minutes"})

    with caplog.at_level(logging.WARNING, logger="orfeo.entrypoints.daemon"):
        asyncio.run(scenario())
    assert "timer(s) dropped, due more than a day ago: reminder 2" in caplog.text
    assert "la cita" not in caplog.text
    assert "timers not saved, a restart would lose them: cannot save" in caplog.text
    assert "1 pending timer(s) lost, not saved: timer 3 (5 min left)" in caplog.text


def test_the_app_lists_the_timers_and_cancels_the_newest_by_its_phrase(
    plugin: Path, sock: Path
) -> None:
    build = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(None, None, None),
        history=MemoryHistory(),
        clock=ManualClock(),
    )

    async def scenario() -> tuple[Message, Message, Message]:
        async with running(build, sock, scheduler=ManualScheduler()):
            _ = await ask(sock, {"cmd": "transcript", "text": "pon un temporizador de 5 minutos"})
            said = "recuérdame en 10 minutos sacar la ropa"
            _ = await ask(sock, {"cmd": "transcript", "text": said})
            listed = await ask(sock, {"cmd": "timers"})
            match listed:
                case {"cancel": {"last": str() as phrase}}:
                    pass
                case other:
                    pytest.fail(f"no phrase cancels the newest: {other!r}")
            cancelled = await ask(sock, {"cmd": "transcript", "text": phrase, "button": True})
            return listed, cancelled, await ask(sock, {"cmd": "timers", "lang": "en"})

    listed, cancelled, after = asyncio.run(scenario())
    assert listed == {
        "ok": True,
        "timers": [
            {
                "id": 1,
                "kind": "timer",
                "note": None,
                "due": "2026-11-18T09:05:00+00:00",
                "seconds_left": 300,
                "seconds": 300,
                "lang": "es",
            },
            {
                "id": 2,
                "kind": "reminder",
                "note": "sacar la ropa",
                "due": "2026-11-18T09:10:00+00:00",
                "seconds_left": 600,
                "seconds": 600,
                "lang": "es",
            },
        ],
        "last": 2,
        "cancel": {"last": "cancela el temporizador", "all": "cancela los temporizadores"},
    }
    assert (cancelled["outcome"], cancelled["intent"]) == ("handled", "timer_cancel")
    assert cancelled["detail"] == "cancelled timer 2"
    match after:
        case {"timers": [{"id": 1}], "last": 1, "cancel": {"last": "cancel the timer"}}:
            pass
        case other:
            pytest.fail(f"unexpected answer {other!r}")


def test_the_app_s_timers_without_a_scheduler_are_refused(plugin: Path, sock: Path) -> None:
    build = factory(
        plugin, runner=ScriptedRunner(), notifier=ScriptedNotifier(), history=MemoryHistory()
    )

    async def scenario() -> Message:
        async with running(build, sock):
            return await ask(sock, {"cmd": "timers"})

    assert asyncio.run(scenario()) == {"ok": False, "error": "no timers are kept here"}
