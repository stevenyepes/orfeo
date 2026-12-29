"""To-dos in the daemon (D-200): one added with a due time rings like a reminder and is
then the focus item; those that fell due while the daemon was down ring at start, as
missed. Alarms ring when the test says so, on a clock the test moves; the machine's
zone is UTC."""

import asyncio
import time
from collections.abc import Iterator
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

from orfeo.application.execute import Executor
from orfeo.domain.feedback import Earcon
from orfeo.domain.language import Language
from orfeo.domain.listing import LISTING_WINDOW
from orfeo.domain.session import TYPED_UNDO_WINDOW
from orfeo.domain.todos import Status, ToDo
from tests.fakes import (
    START,
    FakeOfferLog,
    ManualClock,
    ManualScheduler,
    MemoryHistory,
    MemoryToDoStore,
    RecordingPlayer,
    ScriptedNotifier,
    ScriptedRunner,
)
from tests.integration.daemon_harness import (
    Client,
    Message,
    ask,
    events_named,
    factory,
    running,
    until_event,
    write_plugin,
)
from tests.integration.test_daemon_timers import until_toasts

RINGS = ("next_due", "mark_rung", "repeating")


@pytest.fixture
def sock(private_runtime: Path) -> Path:
    return private_runtime / "orfeo" / "orfeo.sock"


@pytest.fixture
def plugin(tmp_path: Path) -> Path:
    return write_plugin(tmp_path)


@pytest.fixture(autouse=True)
def utc(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def due_before(todo_id: int, title: str, minutes: int) -> ToDo:
    return ToDo(
        todo_id, title, START - timedelta(days=1), Language.ES, START - timedelta(minutes=minutes)
    )


def test_a_to_do_due_rings_as_a_reminder_and_is_then_the_one_ese_pendiente_means(
    plugin: Path, sock: Path
) -> None:
    clock, scheduler, player = ManualClock(), ManualScheduler(), RecordingPlayer()
    notifier = ScriptedNotifier(None, None, None)
    store = MemoryToDoStore("add", "pending", "done", "get", *RINGS)
    build = factory(
        plugin, runner=ScriptedRunner(), notifier=notifier, history=MemoryHistory(), clock=clock
    )

    async def scenario() -> tuple[Message, Message, list[Message], Message, Message]:
        async with running(build, sock, sounds=player, scheduler=scheduler, todo_store=store):
            watcher = await Client.connect(sock)
            await watcher.ask({"cmd": "subscribe"})
            said = "recuérdame llamar a Ana a las diez"
            added = await ask(sock, {"cmd": "transcript", "text": said})
            status = await ask(sock, {"cmd": "status"})
            clock.advance(60 * 60)
            scheduler.ring()
            seen = await until_event(watcher, "timer_fired")
            await until_toasts(notifier, 2)
            done = await ask(sock, {"cmd": "transcript", "text": "tacha ese pendiente"})
            await watcher.close()
            return added, status, seen, done, await ask(sock, {"cmd": "status"})

    added, status, seen, done, after = asyncio.run(scenario())
    assert (added["outcome"], added["intent"]) == ("handled", "todo_add")
    [handled] = [event for event in seen if event.get("event") == "handled"]
    # What the OSD shows: the due time resolved, said back (D-200).
    assert handled["label"] == "Añadido a pendientes: «llamar a Ana», para hoy a las 10:00"
    assert added["detail"] == "to-do 1 added, due 2026-11-18T10:00+00:00"
    assert (status["todos"], status["undo"]) == (1, "todo_add")
    assert seen[-1] == {
        "event": "timer_fired",
        "id": 1,
        "kind": "todo",
        "title": "Pendiente",
        "text": "«llamar a Ana»",
        "lang": "es",
    }
    assert notifier.calls[1] == ("Pendiente", "«llamar a Ana»")
    assert Earcon.ALARM in player.played
    assert (done["outcome"], done["intent"]) == ("handled", "todo_done")
    assert notifier.calls[2] == ("Orfeo", "«llamar a Ana». Hecho: «llamar a Ana»")
    assert after["todos"] == 0
    assert store.todos[1].status is Status.DONE


def test_a_to_do_due_while_the_daemon_was_down_rings_at_start_as_missed(
    plugin: Path, sock: Path
) -> None:
    store = MemoryToDoStore(
        "pending", "get", "postpone", *RINGS, todos=(due_before(4, "comprar pan", 30),)
    )
    notifier = ScriptedNotifier(None, None)
    build = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=notifier,
        history=MemoryHistory(),
        clock=ManualClock(),
    )

    async def scenario() -> tuple[Message, Message]:
        async with running(build, sock, scheduler=ManualScheduler(), todo_store=store):
            await until_toasts(notifier, 1)
            status = await ask(sock, {"cmd": "status"})
            return status, await ask(sock, {"cmd": "transcript", "text": "más tarde"})

    status, later = asyncio.run(scenario())
    assert notifier.calls[0] == ("Pendiente vencido", "«comprar pan» (era hoy a las 8:30)")
    assert status["todos"] == 1
    # Rung, it is the focus item: "más tarde" puts it off to tomorrow at its hour (D-207).
    assert (later["outcome"], later["intent"]) == ("handled", "todo_later")
    assert later["detail"] == "to-do 4 put off, due 2026-11-19T08:30+00:00"
    assert store.todos[4].rung is False


def test_several_to_dos_due_while_down_ring_once_and_focus_none(plugin: Path, sock: Path) -> None:
    missed = (due_before(1, "comprar pan", 30), due_before(2, "pagar la luz", 90))
    store = MemoryToDoStore(*RINGS, todos=missed)
    notifier = ScriptedNotifier(None)
    build = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=notifier,
        history=MemoryHistory(),
        clock=ManualClock(),
    )

    async def scenario() -> Message:
        async with running(build, sock, scheduler=ManualScheduler(), todo_store=store):
            watcher = await Client.connect(sock)
            await watcher.ask({"cmd": "subscribe"})
            await until_toasts(notifier, 1)
            later = await ask(sock, {"cmd": "transcript", "text": "más tarde"})
            await watcher.close()
            return later

    later = asyncio.run(scenario())
    assert notifier.calls == [
        ("Pendientes vencidos", "2 pendientes vencieron mientras Orfeo estaba apagado.")
    ]
    assert all(todo.rung for todo in store.todos.values())
    assert later["outcome"] == "failed"
    assert "none was in the last 5 minutes" in str(later["detail"])


def test_a_picked_to_do_done_is_listed_again_and_the_panel_shows_the_listing(
    plugin: Path, sock: Path
) -> None:
    pan, luz = due_before(1, "comprar pan", -60), due_before(2, "pagar la luz", -120)
    store = MemoryToDoStore("pending", "done", "get", *RINGS, todos=(pan, luz))
    built = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(None, None, None, None),
        history=MemoryHistory(),
        clock=ManualClock(),
    )

    def build() -> Executor:
        return replace(built(), offer_log=FakeOfferLog(offers=True, takes=True, counts={}))

    async def scenario() -> tuple[list[Message], list[Message], list[Message]]:
        async with running(build, sock, scheduler=ManualScheduler(), todo_store=store):
            watcher = await Client.connect(sock)
            await watcher.ask({"cmd": "subscribe"})
            _ = await ask(sock, {"cmd": "transcript", "text": "qué tengo pendiente"})
            _ = await until_event(watcher, "answered")
            _ = await ask(sock, {"cmd": "transcript", "text": "la uno"})
            picked = await until_event(watcher, "focused")
            _ = await ask(sock, {"cmd": "transcript", "text": "hecho"})
            done = await until_event(watcher, "listing")
            _ = await ask(sock, {"cmd": "transcript", "text": "muéstralos todos"})
            shown = await until_event(watcher, "handled")
            await watcher.close()
            return picked, done, shown

    picked, done, shown = asyncio.run(scenario())
    assert events_named(picked)[-2:] == ["handled", "focused"]
    assert picked[-2]["intent"] == "choose_option"
    assert picked[-2]["item"] == "comprar pan"
    assert picked[-1] == {"event": "focused", "listing": 1, "n": 1}
    match done[-1]:
        case {
            "event": "listing",
            "listing": {"id": 2, "intent": "todo_list", "items": [{"label": "pagar la luz"}]},
        }:
            pass
        case other:
            pytest.fail(f"unexpected event {other!r}")
    match shown[-1]:
        case {"intent": "list_panel", "panel": {"kind": "list", "listing": {"id": 2}}}:
            pass
        case other:
            pytest.fail(f"unexpected event {other!r}")
    assert not store.todos[1].open


def test_deshaz_and_the_panel_list_the_to_dos_as_they_are_now(plugin: Path, sock: Path) -> None:
    pan, luz = due_before(1, "comprar pan", -60), due_before(2, "pagar la luz", -120)
    store = MemoryToDoStore("pending", "done", "get", "reopen", "add", *RINGS, todos=(pan, luz))
    built = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(*(None,) * 6),
        history=MemoryHistory(),
        clock=ManualClock(),
    )

    def build() -> Executor:
        return replace(built(), offer_log=FakeOfferLog(offers=True, takes=True, counts={}))

    async def scenario() -> tuple[Message, list[Message], Message, list[Message]]:
        async with running(build, sock, scheduler=ManualScheduler(), todo_store=store):
            watcher = await Client.connect(sock)
            await watcher.ask({"cmd": "subscribe"})
            _ = await ask(sock, {"cmd": "transcript", "text": "qué tengo pendiente"})
            _ = await until_event(watcher, "answered")
            _ = await ask(sock, {"cmd": "transcript", "text": "la uno hecha"})
            _ = await until_event(watcher, "listing")
            undone = await ask(sock, {"cmd": "transcript", "text": "deshaz"})
            relisted = await until_event(watcher, "listing")
            _ = store.add("sal", Language.ES, START)
            stale = await ask(
                sock,
                {"cmd": "transcript", "text": "la uno hecha", "button": True, "listing": 2},
            )
            _ = await ask(sock, {"cmd": "transcript", "text": "muéstralos todos"})
            shown = await until_event(watcher, "listing")
            await watcher.close()
            return undone, relisted, stale, shown

    undone, relisted, stale, shown = asyncio.run(scenario())
    assert (undone["outcome"], undone["detail"]) == (
        "handled",
        "undo of todo_done: reopened to-do 1",
    )
    match relisted[-1]["listing"]:
        case {"id": 3, "items": [{"label": "comprar pan"}, {"label": "pagar la luz"}]}:
            pass
        case other:
            pytest.fail(f"unexpected listing {other!r}")
    assert (stale["outcome"], stale["detail"]) == (
        "failed",
        "list 2 was replaced by a newer one",
    )
    assert store.todos[1].open
    panel = next(event for event in shown if event.get("intent") == "list_panel")
    assert panel["detail"] == "showed list 4 in the panel"
    match panel["panel"]:
        case {"kind": "list", "listing": {"id": 4, "count": 3}}:
            pass
        case other:
            pytest.fail(f"unexpected panel {other!r}")
    match shown[-1]:
        case {"event": "listing", "listing": {"id": 4}}:
            pass
        case other:
            pytest.fail(f"unexpected event {other!r}")


def test_a_button_pressed_twice_acts_on_its_listing_and_not_on_the_one_after_it(
    plugin: Path, sock: Path
) -> None:
    pan, luz = due_before(1, "comprar pan", -60), due_before(2, "pagar la luz", -120)
    store = MemoryToDoStore("pending", "done", "get", *RINGS, todos=(pan, luz))
    built = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(None, None, None),
        history=MemoryHistory(),
        clock=ManualClock(),
    )

    def build() -> Executor:
        return replace(built(), offer_log=FakeOfferLog(offers=True, takes=True, counts={}))

    press: Message = {"cmd": "transcript", "text": "la uno hecha", "button": True, "listing": 1}

    async def scenario() -> tuple[Message, Message]:
        async with running(build, sock, scheduler=ManualScheduler(), todo_store=store):
            _ = await ask(sock, {"cmd": "transcript", "text": "qué tengo pendiente"})
            # Both presses left before the listing that renumbered the to-dos came.
            return await ask(sock, press), await ask(sock, press)

    first, second = asyncio.run(scenario())
    assert (first["outcome"], first["intent"]) == ("handled", "todo_done")
    assert (second["outcome"], second["detail"]) == (
        "failed",
        "list 1 was replaced by a newer one",
    )
    assert not store.todos[1].open
    assert store.todos[2].open


def test_a_button_acts_on_its_listing_past_the_window_that_words_have(
    plugin: Path, sock: Path
) -> None:
    pan, luz = due_before(1, "comprar pan", -60), due_before(2, "pagar la luz", -120)
    store = MemoryToDoStore("pending", "done", "get", "add", *RINGS, todos=(pan, luz))
    clock = ManualClock()
    built = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(None, None, None),
        history=MemoryHistory(),
        clock=clock,
    )

    def build() -> Executor:
        return replace(built(), offer_log=FakeOfferLog(offers=True, takes=True, counts={}))

    async def scenario() -> tuple[Message, Message, Message, list[Message]]:
        async with running(build, sock, scheduler=ManualScheduler(), todo_store=store):
            watcher = await Client.connect(sock)
            await watcher.ask({"cmd": "subscribe"})
            _ = await ask(sock, {"cmd": "transcript", "text": "qué tengo pendiente"})
            _ = await until_event(watcher, "answered")
            clock.advance(LISTING_WINDOW.total_seconds())
            said = await ask(sock, {"cmd": "transcript", "text": "la dos hecha"})
            pressed = await ask(
                sock,
                {"cmd": "transcript", "text": "la dos hecha", "button": True, "listing": 1},
            )
            _ = await until_event(watcher, "listing")
            clock.advance(LISTING_WINDOW.total_seconds())
            added = await ask(sock, {"cmd": "todo_add", "title": "sal", "listing": 2})
            relisted = await until_event(watcher, "listing")
            await watcher.close()
            return said, pressed, added, relisted

    said, pressed, added, relisted = asyncio.run(scenario())
    assert (said["outcome"], said["detail"]) == (
        "failed",
        "no list was shown in the last 5 minutes",
    )
    assert (pressed["outcome"], pressed["intent"]) == ("handled", "todo_done")
    assert not store.todos[2].open
    assert added["ok"] is True
    match relisted[-1]["listing"]:
        case {"id": 3, "items": [{"label": "comprar pan"}, {"label": "sal"}]}:
            pass
        case other:
            pytest.fail(f"unexpected listing {other!r}")


def test_a_typed_to_do_is_kept_as_typed_and_the_open_to_do_listing_is_sent_again(
    plugin: Path, sock: Path
) -> None:
    pan = due_before(1, "comprar pan", -60)
    store = MemoryToDoStore("pending", "add", *RINGS, todos=(pan,))
    runner, history = ScriptedRunner(), MemoryHistory()
    plain = factory(
        plugin,
        runner=runner,
        notifier=ScriptedNotifier(None, None),
        history=history,
        clock=ManualClock(),
    )

    def built() -> Executor:
        return replace(plain(), offer_log=FakeOfferLog(offers=True, counts={}))

    async def scenario() -> tuple[Message, list[Message]]:
        async with running(built, sock, scheduler=ManualScheduler(), todo_store=store):
            watcher = await Client.connect(sock)
            await watcher.ask({"cmd": "subscribe"})
            _ = await ask(sock, {"cmd": "transcript", "text": "qué tengo pendiente"})
            _ = await until_event(watcher, "answered")
            typed = "  llamar a Ana y abre firefox "
            added = await ask(sock, {"cmd": "todo_add", "title": typed})
            relisted = await until_event(watcher, "listing")
            await watcher.close()
            return added, relisted

    added, relisted = asyncio.run(scenario())
    assert added == {
        "ok": True,
        "todo": 2,
        "title": "llamar a Ana y abre firefox",
        "undo_seconds": int(TYPED_UNDO_WINDOW.total_seconds()),
    }
    kept = store.todos[2]
    # Typed, never heard: the words that would open an app are only its title.
    assert (kept.title, kept.due, kept.language) == (
        "llamar a Ana y abre firefox",
        None,
        Language.ES,
    )
    assert runner.calls == []
    assert [entry.text for entry in history.entries] == ["qué tengo pendiente"]
    assert events_named(relisted)[-1] == "listing"
    match relisted[-1]["listing"]:
        case {
            "id": 2,
            "intent": "todo_list",
            "items": [{"label": "comprar pan"}, {"label": "llamar a Ana y abre firefox"}],
        }:
            pass
        case other:
            pytest.fail(f"unexpected listing {other!r}")


def test_a_typed_to_do_without_a_listing_is_kept_in_the_language_asked(
    plugin: Path, sock: Path
) -> None:
    store = MemoryToDoStore("add", "pending", *RINGS)
    built = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(),
        history=MemoryHistory(),
        clock=ManualClock(),
    )

    async def scenario() -> tuple[Message, Message]:
        async with running(built, sock, scheduler=ManualScheduler(), todo_store=store):
            spanish = await ask(sock, {"cmd": "todo_add", "title": "pagar la luz"})
            return spanish, await ask(sock, {"cmd": "todo_add", "title": "call Ana", "lang": "en"})

    spanish, english = asyncio.run(scenario())
    assert (spanish["todo"], english["todo"]) == (1, 2)
    assert [todo.language for todo in store.todos.values()] == [Language.ES, Language.EN]


def test_the_panels_undo_forgets_the_to_do_it_typed_and_lists_the_to_dos_again(
    plugin: Path, sock: Path
) -> None:
    pan = due_before(1, "comprar pan", -60)
    store = MemoryToDoStore("pending", "add", "get", "remove", *RINGS, todos=(pan,))
    history = MemoryHistory()
    plain = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(None),
        history=history,
        clock=ManualClock(),
    )

    def built() -> Executor:
        return replace(plain(), offer_log=FakeOfferLog(offers=True, counts={}))

    async def scenario() -> tuple[Message, Message, Message, list[Message]]:
        async with running(built, sock, scheduler=ManualScheduler(), todo_store=store):
            watcher = await Client.connect(sock)
            await watcher.ask({"cmd": "subscribe"})
            _ = await ask(sock, {"cmd": "transcript", "text": "qué tengo pendiente"})
            _ = await until_event(watcher, "answered")
            added = await ask(sock, {"cmd": "todo_add", "title": "pagar la luz", "listing": 1})
            _ = await until_event(watcher, "listing")
            status = await ask(sock, {"cmd": "status"})
            undone = await ask(sock, {"cmd": "todo_undo", "todo": added["todo"], "listing": 2})
            relisted = await until_event(watcher, "listing")
            await watcher.close()
            return added, status, undone, relisted

    added, status, undone, relisted = asyncio.run(scenario())
    assert (added["todo"], undone) == (2, {"ok": True, "todo": 2})
    assert list(store.todos) == [1]
    # Never heard, so never what "deshaz" would take back.
    assert status["undo"] is None
    assert [entry.text for entry in history.entries] == ["qué tengo pendiente"]
    match relisted[-1]["listing"]:
        case {"id": 3, "items": [{"label": "comprar pan"}]}:
            pass
        case other:
            pytest.fail(f"unexpected listing {other!r}")


def test_the_panels_undo_refuses_any_to_do_but_the_one_just_typed(plugin: Path, sock: Path) -> None:
    pan = due_before(1, "comprar pan", -60)
    store = MemoryToDoStore("pending", "add", "get", "remove", *RINGS, todos=(pan,))
    clock = ManualClock()
    built = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(),
        history=MemoryHistory(),
        clock=clock,
    )

    async def scenario() -> list[Message]:
        async with running(built, sock, scheduler=ManualScheduler(), todo_store=store):
            replies: list[Message] = []
            # None typed yet; then one not typed here; then the one typed before the last.
            replies.append(await ask(sock, {"cmd": "todo_undo", "todo": 1}))
            luz = await ask(sock, {"cmd": "todo_add", "title": "pagar la luz"})
            replies.append(await ask(sock, {"cmd": "todo_undo", "todo": 1}))
            _ = await ask(sock, {"cmd": "todo_add", "title": "llamar a Ana"})
            replies.append(await ask(sock, {"cmd": "todo_undo", "todo": luz["todo"]}))
            # The last, once undone, cannot be undone again.
            replies.append(await ask(sock, {"cmd": "todo_undo", "todo": 3}))
            replies.append(await ask(sock, {"cmd": "todo_undo", "todo": 3}))
            # Past its window.
            _ = await ask(sock, {"cmd": "todo_add", "title": "regar las plantas"})
            clock.advance(TYPED_UNDO_WINDOW.total_seconds())
            replies.append(await ask(sock, {"cmd": "todo_undo", "todo": 4}))
            return replies

    replies = asyncio.run(scenario())
    late = "is not the one just typed, or it is too late to undo"
    assert replies == [
        {"ok": False, "error": f"to-do 1 {late}"},
        {"ok": False, "error": f"to-do 1 {late}"},
        {"ok": False, "error": f"to-do 2 {late}"},
        {"ok": True, "todo": 3},
        {"ok": False, "error": f"to-do 3 {late}"},
        {"ok": False, "error": f"to-do 4 {late}"},
    ]
    assert sorted(store.todos) == [1, 2, 4]


def test_the_panels_undo_leaves_a_typed_to_do_changed_since(plugin: Path, sock: Path) -> None:
    store = MemoryToDoStore("add", "get", *RINGS)
    built = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(),
        history=MemoryHistory(),
        clock=ManualClock(),
    )

    async def scenario() -> Message:
        async with running(built, sock, scheduler=ManualScheduler(), todo_store=store):
            _ = await ask(sock, {"cmd": "todo_add", "title": "pagar la luz"})
            store.todos[1] = replace(store.todos[1], status=Status.DONE, done_at=START)
            return await ask(sock, {"cmd": "todo_undo", "todo": 1})

    assert asyncio.run(scenario()) == {"ok": False, "error": "to-do 1 has changed since"}
    assert not store.todos[1].open


@pytest.mark.parametrize(
    ("title", "error"),
    [
        (" . ", "title: the text is empty"),
        ("x" * 121, "title: 121 characters exceed the limit of 120"),
    ],
)
def test_a_typed_title_the_title_slot_refuses_keeps_nothing(
    plugin: Path, sock: Path, title: str, error: str
) -> None:
    store = MemoryToDoStore(*RINGS)
    built = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(),
        history=MemoryHistory(),
        clock=ManualClock(),
    )

    async def scenario() -> Message:
        async with running(built, sock, scheduler=ManualScheduler(), todo_store=store):
            return await ask(sock, {"cmd": "todo_add", "title": title})

    assert asyncio.run(scenario()) == {"ok": False, "error": error}
    assert store.todos == {}


def test_a_typed_to_do_with_no_to_dos_kept_is_refused(plugin: Path, sock: Path) -> None:
    built = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(),
        history=MemoryHistory(),
        clock=ManualClock(),
    )

    async def scenario() -> Message:
        async with running(built, sock):
            return await ask(sock, {"cmd": "todo_add", "title": "pagar la luz"})

    assert asyncio.run(scenario()) == {"ok": False, "error": "no to-dos are kept here"}


def test_the_app_s_to_dos_are_listed_kept_and_acted_on_by_a_button_naming_them(
    plugin: Path, sock: Path
) -> None:
    pan, luz = due_before(1, "comprar pan", -60), due_before(2, "pagar la luz", -120)
    store = MemoryToDoStore("pending", "done", "get", *RINGS, todos=(pan, luz))
    history = MemoryHistory()
    built = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(None, None),
        history=history,
        clock=ManualClock(),
    )

    async def scenario() -> tuple[Message, list[Message], Message, Message, Message]:
        async with running(built, sock, scheduler=ManualScheduler(), todo_store=store):
            watcher = await Client.connect(sock)
            await watcher.ask({"cmd": "subscribe"})
            shown = await ask(sock, {"cmd": "todos"})
            told = await until_event(watcher, "listing")
            again = await ask(sock, {"cmd": "todos", "lang": "es"})
            said = await ask(sock, {"cmd": "transcript", "text": "la uno hecha"})
            pressed = await ask(
                sock, {"cmd": "transcript", "text": "la uno hecha", "button": True, "listing": 1}
            )
            await watcher.close()
            return shown, told, again, said, pressed

    shown, told, again, said, pressed = asyncio.run(scenario())
    match shown:
        case {
            "ok": True,
            "listing": {
                "id": 1,
                "intent": "todo_list",
                "items": [{"label": "comprar pan", "pick": "la uno"}, {"label": "pagar la luz"}],
            },
        }:
            pass
        case other:
            pytest.fail(f"unexpected answer {other!r}")
    assert told[-1] == {"event": "listing", "listing": shown["listing"]}
    # Unchanged, the same listing and id: a press from it still acts.
    assert again == shown
    # Listed with no word said, its numbers are a button's only.
    assert (said["outcome"], said["detail"]) == (
        "failed",
        "no list was shown in the last 5 minutes",
    )
    assert (pressed["outcome"], pressed["intent"]) == ("handled", "todo_done")
    assert not store.todos[1].open
    assert [entry.text for entry in history.entries] == ["la uno hecha", "la uno hecha"]


def test_the_app_s_to_dos_with_none_kept_are_refused(plugin: Path, sock: Path) -> None:
    built = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(),
        history=MemoryHistory(),
        clock=ManualClock(),
    )

    async def scenario() -> Message:
        async with running(built, sock):
            return await ask(sock, {"cmd": "todos"})

    assert asyncio.run(scenario()) == {"ok": False, "error": "no to-dos are kept here"}
