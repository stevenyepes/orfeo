"""*Inicio*, *Tareas* and *Recordatorios* without their widgets (D-214): the daemon's
listing read as sent and filtered without renumbering, every change the phrase the
daemon built, sent as a button's naming its listing, and the day's state from the
socket alone."""

import asyncio
from collections.abc import Coroutine
from datetime import UTC, datetime, timedelta, timezone

import pytest

from orfeo.adapters.ipc.async_client import Connected, Event
from orfeo.adapters.ipc.protocol import Json
from orfeo.application.ports import Failure
from orfeo.entrypoints.app.day_desk import HOME, DayChanged, DayDesk, Read, day_of
from orfeo.entrypoints.app.desk import Desk
from orfeo.entrypoints.app.home_model import (
    Tone,
    Waiting,
    date_line,
    greeting,
    said_of,
    said_time,
    tiles,
    waiting_of,
)
from orfeo.entrypoints.app.reminders_model import due_text, length_text, timers_of, title
from orfeo.entrypoints.app.strings import TABLES, Lang, Strings
from orfeo.entrypoints.app.todos_model import (
    Segment,
    button_label,
    detail,
    listing_answer,
    listing_of,
    voice_hint,
)
from tests.unit.app.answers import Daemon, Reply
from tests.unit.app.day_answers import (
    EMPTY_INBOX,
    HISTORY,
    INBOX,
    LISTING,
    STATUS_DAY,
    TIMERS,
    TODOS,
    UNKEPT,
    listing,
)

ES, EN = Strings(Lang.ES), Strings(Lang.EN)
BOGOTA = timezone(timedelta(hours=-5))
NOW = datetime(2026, 12, 14, 9, 30, tzinfo=BOGOTA)
"""Monday 14 December 2026, 9:30 in Bogotá."""


def run[T](coroutine: Coroutine[None, None, T]) -> T:
    return asyncio.run(coroutine)


class Clock:
    def __init__(self) -> None:
        self.at: float = 1000.0

    def __call__(self) -> float:
        return self.at


def day_over(
    *script: tuple[dict[str, Json], Reply],
) -> tuple[DayDesk, Daemon, Clock, list[DayChanged]]:
    daemon, clock = Daemon(*script), Clock()
    day = DayDesk(daemon, ES, clock)
    told: list[DayChanged] = []
    _ = day.listen(told.append)
    return day, daemon, clock, told


ASK_TODOS: dict[str, Json] = {"cmd": "todos", "lang": "es"}


def pressed(text: str, listing_id: int = 4) -> dict[str, Json]:
    return {"cmd": "transcript", "text": text, "button": True, "listing": listing_id}


HANDLED: dict[str, object] = {"ok": True, "outcome": "handled", "intent": "todo_done"}


# --- the listing -------------------------------------------------------------------------


def test_a_listing_keeps_the_daemon_s_numbers_through_every_filter() -> None:
    found = listing_of(LISTING)
    assert found is not None
    assert (found.id, found.kept, found.count, found.more) == (4, True, 4, 0)
    assert [row.n for row in found.shown(Segment.RECURRING)] == [3]
    assert [row.n for row in found.today] == [1, 2]
    groups = found.groups(Segment.PENDING)
    assert [(group.label, [row.n for row in group.rows]) for group in groups] == [
        ("Vencidos", [1]),
        ("Hoy", [2]),
        ("Esta semana", [3]),
        ("Sin fecha", [4]),
    ]
    assert [group.key for group in found.groups(Segment.RECURRING)] == ["week"]


def test_a_listing_of_another_kind_or_an_odd_one_is_not_the_to_dos() -> None:
    assert listing_of({**LISTING, "intent": "mail_unread"}) is None
    odd = listing_of({**LISTING, "id": True, "count": "4", "items": [{"n": "1"}, "x"]})
    assert odd is not None
    assert (odd.id, odd.count, odd.rows) == (0, 0, ())
    assert listing_answer(Failure("down")) == Failure("down")
    assert listing_answer({"ok": False, "error": "no to-dos are kept here"}) == Failure(
        "no to-dos are kept here"
    )
    assert listing_answer({"ok": True}) == Failure("the daemon sent no to-dos")


def test_the_pane_says_what_a_to_do_is_and_offers_the_daemon_s_actions() -> None:
    found = listing_of(LISTING)
    assert found is not None
    mail = found.row(4)
    assert mail is not None
    shown = detail(mail, found, ES)
    assert shown.lines == (
        ("Vence", "Sin fecha"),
        ("Viene de", "un correo"),
        ("Suena en", "español"),
    )
    assert [action.role for action in shown.buttons] == ["done", "later", "read"]
    assert [button_label(action, mail, ES) for action in shown.buttons] == [
        "Hecho",
        "Mañana",
        "Abrir correo",
    ]
    assert shown.voice == ("la cuatro hecha", "la cuatro para mañana")
    assert not shown.stop_said
    weekly = found.row(3)
    assert weekly is not None
    repeating = detail(weekly, found, EN)
    assert ("Repeats", "cada martes") in repeating.lines
    assert repeating.stop_said


def test_a_to_do_done_is_not_offered_done_again() -> None:
    body = listing()
    items = body["items"]
    assert isinstance(items, list)
    first = items[0]
    assert isinstance(first, dict)
    first["acted"] = "done"
    found = listing_of(body)
    assert found is not None
    row = found.row(1)
    assert row is not None
    assert row.done
    assert [action.role for action in detail(row, found, ES).buttons] == ["later"]


def test_the_voice_hint_quotes_the_daemon_s_own_phrases() -> None:
    found = listing_of(LISTING)
    assert found is not None
    assert voice_hint(found.rows, ES) == "Por voz: «la uno hecha» · «la uno para mañana»"
    assert voice_hint((), ES) is None


# --- the day's state -------------------------------------------------------------------


def test_the_tiles_say_the_microphone_the_wake_word_the_models_and_the_voice() -> None:
    mic, wake, models, voice = tiles(STATUS_DAY, ES)
    assert (mic.value, mic.tone) == ("Listo", Tone.GOOD)
    assert (wake.value, wake.detail, wake.tone) == (
        "En pausa",
        "Otra app usa el micrófono: zoom",
        Tone.WARN,
    )
    assert (models.value, models.detail) == (
        "2 capas · perfil default",
        "Interpretar: gemma3 · Responder y actuar: qwen3",
    )
    assert (voice.value, voice.detail) == ("Activa", "Sin sonidos")


def test_the_models_tile_counts_one_layer_in_the_singular() -> None:
    one: dict[str, object] = {"profile": "gaming", "layers": {"slot": {"model": "gemma3"}}}
    assert tiles(one, ES)[2].value == "1 capa · perfil gaming"
    assert tiles(one, EN)[2].value == "1 layer · profile gaming"
    assert tiles(STATUS_DAY, EN)[2].value == "2 layers · profile default"


def test_tiles_of_a_daemon_in_trouble() -> None:
    status: dict[str, object] = {
        "audio": "failed",
        "audio_error": "no microphone",
        "wake_word": "failed",
        "wake_error": "no model",
        "voice_error": "no voice",
        "layers": {},
    }
    mic, wake, models, voice = tiles(status, EN)
    assert (mic.value, mic.detail, mic.tone) == ("Failed", "no microphone", Tone.BAD)
    assert (wake.detail, wake.tone) == ("no model", Tone.BAD)
    assert (models.value, models.tone) == ("No layer enabled", Tone.IDLE)
    assert (voice.value, voice.detail, voice.tone) == ("Did not load", "no voice", Tone.BAD)
    odd = tiles({"audio": "humming", "wake_word": "dreaming"}, ES)
    assert (odd[0].value, odd[1].value) == ("Desconocido", "Desconocido")


def test_the_greeting_follows_the_hour_and_the_date_the_app_s_language() -> None:
    assert greeting(NOW, ES) == "Buenos días"
    assert greeting(NOW.replace(hour=15), EN) == "Good afternoon"
    assert greeting(NOW.replace(hour=2), ES) == "Buenas noches"
    assert date_line(NOW, ES) == "lunes, 14 de diciembre"
    assert date_line(NOW, EN) == "Monday, December 14"


def test_what_was_said_with_its_hour_and_whether_it_can_be_repeated() -> None:
    said = said_of(HISTORY)
    assert not isinstance(said, Failure)
    assert [(s.text, s.repeatable, s.via) for s in said] == [
        ("sube el volumen", True, None),
        ("qué hora es", False, "typed"),
    ]
    assert said_time(said[0].at, NOW) == "9:05"
    assert said_time(said[1].at, NOW) == "13/12 5:00"
    assert said_time("not a time", NOW) == ""
    assert said_of({"ok": False, "error": "cannot read history"}) == Failure("cannot read history")


def test_what_waits_is_counted_with_its_voice_sessions() -> None:
    assert waiting_of(INBOX["items"]) == Waiting(1, 1, "¿Dejo que Claude ejecute ls?")
    assert waiting_of([]) == Waiting(0, 0, None)


def test_timers_with_when_they_ring_and_the_phrases_that_cancel_them() -> None:
    timers = timers_of(TIMERS)
    assert not isinstance(timers, Failure)
    first, second = timers.rows
    assert (timers.last, timers.cancel_last, timers.cancel_all) == (
        2,
        "cancela el temporizador",
        "cancela los temporizadores",
    )
    assert title(first, ES) == "Temporizador de 5 min"
    assert title(second, ES) == "sacar la ropa"
    now = datetime(2026, 12, 14, 15, 0, tzinfo=UTC).astimezone(BOGOTA)
    assert due_text(first, now, ES) == "Suena a las 10:05 · en 5 min"
    assert length_text(second.seconds, EN) == "1 h 05 min"
    assert length_text(40, ES) == "40 s"
    assert timers_of({"ok": False, "error": "no timers are kept here"}) == Failure(
        "no timers are kept here"
    )


def test_every_key_a_day_page_builds_has_a_string_in_both_languages() -> None:
    built = {f"home.audio.{s}" for s in ("off", "loading", "ready", "listening", "failed")}
    built |= {
        f"home.wake.{s}"
        for s in ("off", "loading", "asleep", "listening", "hearing", "following", "paused")
    }
    built |= {"home.audio.unknown", "home.wake.unknown", "home.wake.failed"}
    built |= {f"home.tile.{key}" for key in ("mic", "wake", "models", "voice")}
    built |= {f"todos.segment.{segment.value}" for segment in Segment}
    built |= {"todos.lang.es", "todos.lang.en"}
    for lang in Lang:
        assert built - set(TABLES[lang]) == set()


# --- the day desk ------------------------------------------------------------------------


def test_a_page_shown_reads_what_it_needs_and_again_once_the_daemon_is_back() -> None:
    once: tuple[tuple[dict[str, Json], Reply], ...] = (
        ({"cmd": "status"}, STATUS_DAY),
        ({"cmd": "history", "limit": 8}, HISTORY),
        (ASK_TODOS, TODOS),
        ({"cmd": "inbox"}, INBOX),
    )
    day, daemon, _, told = day_over(*once, *once)
    run(day.want(HOME))
    assert day.status == STATUS_DAY
    assert [s.text for s in day.said] == ["sube el volumen", "qué hora es"]
    assert day.listing is not None
    assert day.waiting.count == 1
    assert {DayChanged.STATUS, DayChanged.HISTORY, DayChanged.TODOS} <= set(told)
    run(day.heard(Connected()))
    daemon.done()


def test_a_daemon_down_is_kept_as_each_part_s_error() -> None:
    down = Failure("the daemon is not running")
    day, daemon, _, _ = day_over(
        ({"cmd": "status"}, down),
        ({"cmd": "history", "limit": 8}, down),
        (ASK_TODOS, down),
        ({"cmd": "inbox"}, down),
        ({"cmd": "timers", "lang": "es"}, down),
    )
    run(day.want((*HOME, Read.TIMERS)))
    daemon.done()
    assert (day.status, day.status_error) == (None, "the daemon is not running")
    assert day.said_error == day.listing_error == day.timers_error == down.message
    assert day.waiting.count == 0


def test_a_check_sends_the_to_do_s_phrase_as_a_button_naming_its_listing() -> None:
    day, daemon, _, _ = day_over((ASK_TODOS, TODOS), (pressed("la dos hecha"), HANDLED))
    run(day.refresh_todos())
    run(day.press(2, "la dos hecha"))
    daemon.done()
    assert daemon.asked[-1] == pressed("la dos hecha")


def test_an_unkept_listing_is_asked_for_again_before_a_press() -> None:
    day, daemon, _, _ = day_over(
        (ASK_TODOS, UNKEPT), (ASK_TODOS, TODOS), (pressed("la uno hecha"), HANDLED)
    )
    run(day.refresh_todos())
    assert day.listing is not None
    assert not day.listing.kept
    run(day.press(1, "la uno hecha"))
    daemon.done()


def test_a_press_waits_while_the_voice_holds_another_listing() -> None:
    day, daemon, _, told = day_over((ASK_TODOS, UNKEPT), (ASK_TODOS, UNKEPT))
    run(day.refresh_todos())
    run(day.press(1, "la uno hecha"))
    daemon.done()
    assert day.notice == ES.get("todos.busy")
    assert DayChanged.NOTICE in told


def test_a_press_on_a_number_that_now_names_another_to_do_sends_nothing() -> None:
    moved = listing(5)
    items = moved["items"]
    assert isinstance(items, list)
    items.pop(0)
    for n, item in enumerate(items, start=1):
        assert isinstance(item, dict)
        item["n"] = n
    day, daemon, _, _ = day_over((ASK_TODOS, TODOS), (ASK_TODOS, {"ok": True, "listing": moved}))
    run(day.refresh_todos())
    run(day.heard(Event({"event": "listing", "listing": {**LISTING, "intent": "mail_unread"}})))
    assert day.stale
    run(day.press(1, "la uno hecha"))
    daemon.done()
    assert day.notice == ES.get("todos.changed")
    assert not day.stale


def test_a_failure_the_daemon_words_after_a_press_is_said() -> None:
    failed: dict[str, object] = {"ok": True, "outcome": "failed", "intent": "item_act"}
    day, daemon, clock, _ = day_over(
        (ASK_TODOS, TODOS),
        (pressed("la uno hecha"), failed),
        (ASK_TODOS, TODOS),
        (ASK_TODOS, TODOS),
        (ASK_TODOS, TODOS),
    )
    run(day.want((Read.TODOS,)))
    run(day.press(1, "la uno hecha"))
    said: dict[str, object] = {
        "event": "failed",
        "intent": "item_act",
        "say": "Esa lista ya cambió: usa la nueva.",
    }
    unpressed, _, _, _ = day_over()
    run(unpressed.heard(Event(said)))
    assert unpressed.notice == ""
    clock.at += 10
    run(day.heard(Event(said)))
    assert day.notice == ""
    clock.at -= 9
    run(day.heard(Event(said)))
    daemon.done()
    assert day.notice == "Esa lista ya cambió: usa la nueva."


def test_a_typed_to_do_is_added_to_the_listing_shown_and_can_be_taken_back() -> None:
    added: dict[str, object] = {"ok": True, "todo": 9, "title": "pagar", "undo_seconds": 60}
    day, daemon, clock, told = day_over(
        (ASK_TODOS, TODOS),
        ({"cmd": "todo_add", "title": "pagar el 15", "lang": "es", "listing": 4}, added),
        (ASK_TODOS, TODOS),
        ({"cmd": "todo_undo", "todo": 9, "listing": 4}, {"ok": True, "todo": 9}),
        (ASK_TODOS, TODOS),
    )
    run(day.refresh_todos())
    assert run(day.add("pagar el 15")) is None
    assert day.notice == "Añadido: «pagar»"
    assert DayChanged.UNDO in told
    undo = day.undoable()
    assert undo is not None
    assert (undo.todo, undo.title) == (9, "pagar")
    run(day.take_back())
    daemon.done()
    assert day.notice == "Quitado: «pagar»"
    assert day.undoable() is None
    day.undo = undo
    clock.at += 61
    assert day.undoable() is None
    run(day.take_back())


def test_a_typed_to_do_the_daemon_refuses_keeps_its_reason() -> None:
    refused: dict[str, object] = {"ok": False, "error": "a to-do needs a title"}
    asked: dict[str, Json] = {"cmd": "todo_add", "title": "…", "lang": "es"}
    day, daemon, _, _ = day_over((asked, refused))
    assert run(day.add("…")) == "a to-do needs a title"
    daemon.done()
    assert day.undoable() is None


def test_a_new_date_is_the_to_do_picked_then_the_words_typed() -> None:
    typed: dict[str, Json] = {"cmd": "transcript", "text": "pospónla al viernes", "typed": True}
    day, daemon, _, _ = day_over((ASK_TODOS, TODOS), (pressed("la dos"), HANDLED), (typed, HANDLED))
    run(day.refresh_todos())
    run(day.pick_and_say(2, "la dos", "pospónla al viernes"))
    daemon.done()
    assert daemon.asked[-2:] == [pressed("la dos"), typed]


def test_the_listing_follows_the_daemon_s_events() -> None:
    day, daemon, _, _ = day_over()
    run(day.heard(Event({"event": "listing", "listing": listing(6)})))
    assert day.listing is not None
    assert day.listing.id == 6
    answered: dict[str, object] = {
        "event": "answered",
        "intent": "todo_list",
        "listing": listing(7),
    }
    run(day.heard(Event(answered)))
    assert day.listing.id == 7
    panel: dict[str, object] = {
        "event": "handled",
        "panel": {"kind": "list", "listing": listing(8)},
    }
    run(day.heard(Event(panel)))
    assert day.listing.id == 8
    run(day.heard(Event({"event": "inbox", "items": INBOX["items"]})))
    assert day.waiting.count == 1
    daemon.done()


def test_a_listing_event_older_than_the_listing_read_is_left_out() -> None:
    """The event of a listing the daemon replaced may come after the `todos` answer
    that read the newer one (the stream and the request are apart)."""
    day, daemon, _, told = day_over((ASK_TODOS, {"ok": True, "listing": listing(5)}))
    run(day.refresh_todos())
    told.clear()
    run(day.heard(Event({"event": "listing", "listing": listing(4, count=0)})))
    run(day.heard(Event({"event": "listing", "listing": {**listing(3), "intent": "mail_unread"}})))
    assert day.listing is not None
    assert (day.listing.id, day.stale, told) == (5, False, [])
    run(day.heard(Event({"event": "listing", "listing": {**listing(6), "intent": "mail_unread"}})))
    assert day.stale
    daemon.done()


def test_an_outcome_asks_again_only_for_what_a_shown_page_needs() -> None:
    day, daemon, _, _ = day_over(
        (ASK_TODOS, TODOS),
        ({"cmd": "timers", "lang": "es"}, TIMERS),
        (ASK_TODOS, TODOS),
        ({"cmd": "timers", "lang": "es"}, TIMERS),
        ({"cmd": "timers", "lang": "es"}, TIMERS),
        (ASK_TODOS, TODOS),
    )
    run(day.want((Read.TODOS, Read.TIMERS)))
    run(day.heard(Event({"event": "handled", "intent": "todo_add"})))
    run(day.heard(Event({"event": "handled", "intent": "timer_set"})))
    run(day.heard(Event({"event": "timer_fired", "kind": "todo"})))
    run(day.heard(Event({"event": "wake_word", "state": "off"})))
    run(day.heard(Event({"event": "heard", "text": "x"})))
    daemon.done()


def test_timers_are_cancelled_by_the_daemon_s_phrase_and_read_again() -> None:
    phrase: dict[str, Json] = {
        "cmd": "transcript",
        "text": "cancela el temporizador",
        "button": True,
    }
    day, daemon, _, _ = day_over(
        (phrase, {"ok": True, "outcome": "handled", "intent": "timer_cancel"}),
        ({"cmd": "timers", "lang": "es"}, TIMERS),
    )
    run(day.cancel_timers("cancela el temporizador"))
    daemon.done()
    assert day.timers is not None


@pytest.mark.parametrize("down", [True, False])
def test_talk_is_a_command_press_and_its_refusal_is_said(down: bool) -> None:
    request: dict[str, Json] = {"cmd": "ptt_down", "mode": "command"} if down else {"cmd": "ptt_up"}
    day, daemon, _, _ = day_over((request, {"ok": False, "error": "audio is off"}))
    run(day.talk(down=down))
    daemon.done()
    assert day.notice == "No se pudo escuchar: audio is off"


def test_repeat_names_the_entry_and_a_refusal_is_said() -> None:
    at = "2026-12-14T14:05:00.000001+00:00"
    day, daemon, _, _ = day_over(
        ({"cmd": "repeat", "at": at}, {"ok": False, "error": "not repeatable"}),
        ({"cmd": "inbox"}, EMPTY_INBOX),
    )
    run(day.repeat(at))
    assert day.notice == "orfeod: not repeatable"
    run(day.refresh_inbox())
    daemon.done()


def test_a_window_s_desk_has_one_day_desk_fed_by_its_event_stream() -> None:
    status: tuple[dict[str, Json], Reply] = ({"cmd": "status"}, STATUS_DAY)
    profile: tuple[dict[str, Json], Reply] = ({"cmd": "profile"}, {"ok": True})
    daemon = Daemon(status, status, profile, status)
    desk = Desk(daemon, ES)
    day = day_of(desk)
    assert day_of(desk) is day
    run(day.want((Read.STATUS,)))
    run(desk.heard(Event({"event": "wake_word", "state": "off"})))
    daemon.done()
    assert day.status == STATUS_DAY
