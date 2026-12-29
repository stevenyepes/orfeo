"""*Bandeja* without its widgets (D-216): the daemon's items read as cards, what each card
says and which buttons it has, the filter by source, when a button may be pressed, the
requests a press sends and the daemon's refusals in the app's words."""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from orfeo.adapters.ipc.async_client import Connected, Disconnected, Event
from orfeo.application.ports import Failure
from orfeo.entrypoints.app.inbox_model import (
    APPEAR_GRACE,
    Appeared,
    Buttons,
    Card,
    Filter,
    Inbox,
    cancel_request,
    card_of,
    cards_of,
    confirm_request,
    decided_of,
    refusal,
    shown,
)
from orfeo.entrypoints.app.strings import Lang, Strings
from tests.unit.app.answers import Daemon

ES = Strings(Lang.ES)
EN = Strings(Lang.EN)

RED: dict[str, object] = {
    "id": "orfeo:2026-12-14T10:00:05.000000+00:00",
    "source": "orfeo",
    "kind": "confirm",
    "intent": "reboot",
    "label": "reinicia el equipo",
    "detail": "systemctl reboot",
    "risk": "red",
    "lang": "es",
    "seconds_left": 4.5,
    "argv": ["systemctl", "reboot"],
}
TOOL: dict[str, object] = {
    "id": "session:call-1",
    "source": "session",
    "kind": "tool",
    "tool": "Bash",
    "ask": "Claude pide permiso para usar Bash. ¿Confirmas?",
    "detail": "rm -rf build",
    "risk": "red",
    "lang": "es",
    "session": "sesión orfeo",
    "pet": "🐳",
    "background": True,
    "asked": True,
    "seconds_left": 20.0,
}
QUESTION: dict[str, object] = {
    **TOOL,
    "id": "session:call-2",
    "kind": "question",
    "tool": "AskUserQuestion",
    "ask": "¿Cómo?",
    "detail": "¿Cómo?\n1. Reiniciar\n2. Teclas",
    "options": ["Reiniciar", "Teclas"],
    "background": False,
    "asked": False,
}
CHOICE: dict[str, object] = {
    "id": "orfeo:2026-12-14T10:00:08.000000+00:00",
    "source": "orfeo",
    "kind": "choice",
    "intent": "probe_green / probe_float",
    "options": ["probe_green", "probe_float"],
    "detail": "1 · probe_green   2 · probe_float",
    "risk": "green",
    "lang": "es",
}
SIGN_IN: dict[str, object] = {
    "id": "mcp:mailspring",
    "source": "mcp",
    "kind": "sign_in",
    "plugin": "mailspring",
    "label": "mailspring needs you to sign in",
    "detail": "orfeo mcp login mailspring",
    "risk": None,
    "lang": None,
}
DECIDED: dict[str, object] = {
    "id": "orfeo:x",
    "source": "orfeo",
    "kind": "confirm",
    "title": "reinicia el equipo",
    "detail": "systemctl reboot",
    "decision": "denied",
    "via": "click",
    "answer": None,
    "session": None,
    "at": "2026-12-14T10:42:00-05:00",
}


def card(raw: dict[str, object]) -> Card:
    found = card_of(raw)
    assert found is not None
    return found


def test_each_item_is_a_card_and_one_without_an_id_or_a_source_is_left_out() -> None:
    cards = cards_of([RED, {"source": "orfeo"}, {"id": "x"}, "junk", TOOL])
    assert [c.id for c in cards] == [RED["id"], TOOL["id"]]
    red = cards[0]
    assert (red.title, red.detail, red.seconds_left, red.asked) == (
        "reinicia el equipo",
        "systemctl reboot",
        4.5,
        True,
    )
    assert card(TOOL).title == "Claude pide permiso para usar Bash. ¿Confirmas?"
    assert card(CHOICE).title == "probe_green / probe_float"
    assert card({"id": "x", "source": "orfeo"}).title == "x"
    assert cards_of(None) == ()


def test_a_card_s_buttons_follow_its_kind() -> None:
    assert card(RED).buttons is Buttons.CONFIRM
    assert card({**RED, "kind": "look"}).buttons is Buttons.CONFIRM
    assert card(TOOL).buttons is Buttons.PERMIT
    assert card(QUESTION).buttons is Buttons.OPTIONS
    assert card(CHOICE).buttons is Buttons.OPTIONS
    assert card(SIGN_IN).buttons is Buttons.SIGN_IN


def test_a_queued_question_s_options_wait_their_turn() -> None:
    assert not card(QUESTION).pickable
    assert card({**QUESTION, "asked": True}).pickable
    assert card(CHOICE).pickable
    assert not card(RED).pickable
    assert card(QUESTION).why(ES) == (
        "Claude Code te pregunta; espera su turno detrás de la anterior."
    )


def test_a_card_says_where_it_comes_from_its_risk_and_why_it_waits() -> None:
    assert card(RED).source_line(ES) == "Orfeo"
    assert card(TOOL).source_line(ES) == "Claude Code · sesión orfeo (en segundo plano)"
    assert card(QUESTION).source_line(ES) == "Claude Code · sesión orfeo"
    assert card(SIGN_IN).source_line(EN) == "Plugin · mailspring"
    assert card(RED).chip(ES) == ("roja", "risk-red")
    assert card({**RED, "kind": "look", "risk": "yellow"}).chip(ES) == ("mirar", "risk-yellow")
    assert card(TOOL).chip(ES) == ("permiso", "risk-red")
    assert card({**QUESTION, "asked": True}).chip(ES) == ("pregunta", "risk-red")
    assert card(CHOICE).chip(ES) == ("elección", "risk-green")
    assert card(SIGN_IN).chip(ES) == ("inicio de sesión", "risk-none")
    assert card(RED).why(ES) == "Es una acción roja: no corre sin tu «confirmo»."
    assert card(TOOL).why(EN) == "Claude Code asks permission to use Bash."
    for raw in (RED, {**RED, "kind": "look"}, {**QUESTION, "asked": True}, CHOICE, SIGN_IN):
        assert card(raw).why(ES)
        assert card(raw).why(EN)
    assert card(RED).icon != card(TOOL).icon != card(SIGN_IN).icon
    assert card({"id": "x", "source": "elsewhere"}).icon == "dialog-question-symbolic"


@pytest.mark.parametrize(
    ("picked", "ids"),
    [
        (Filter.ALL, ["r", "t", "s"]),
        (Filter.ORFEO, ["r"]),
        (Filter.CLAUDE, ["t"]),
        (Filter.PLUGINS, ["s"]),
    ],
)
def test_the_tabs_filter_by_source(picked: Filter, ids: list[str]) -> None:
    cards = cards_of([{**RED, "id": "r"}, {**TOOL, "id": "t"}, {**SIGN_IN, "id": "s"}])
    assert [c.id for c in shown(cards, picked)] == ids


def test_every_tab_has_its_words() -> None:
    for picked in Filter:
        assert ES.get(f"inbox.filter.{picked}")
        assert EN.get(f"inbox.filter.{picked}")


def test_a_press_is_a_click_by_id_and_an_option_its_number() -> None:
    red, question = card(RED), card(QUESTION)
    assert confirm_request(red.id) == {"cmd": "confirm", "held": red.id, "click": True}
    assert confirm_request(question.id, 2) == {
        "cmd": "confirm",
        "held": question.id,
        "click": True,
        "option": 2,
    }
    assert cancel_request(red.id) == {"cmd": "cancel", "held": red.id, "click": True}


def test_the_daemon_s_refusals_are_said_in_the_app_s_words() -> None:
    assert refusal("too soon", ES) == "Demasiado pronto: espera medio segundo y vuelve a pulsar."
    assert refusal("nothing held with that id", EN) == "It is no longer waiting."
    assert refusal("no such option", ES) == "Orfeo no lo aceptó: no such option"


def test_a_card_s_buttons_wake_after_it_has_been_shown_long_enough() -> None:
    appeared = Appeared()
    assert appeared.wait("a", 0.0) == APPEAR_GRACE
    appeared.saw(["a"], 10.0)
    assert appeared.wait("a", 10.0) == APPEAR_GRACE
    assert appeared.wait("a", 10.0 + APPEAR_GRACE / 2) == pytest.approx(APPEAR_GRACE / 2)
    appeared.saw(["a", "b"], 10.0 + APPEAR_GRACE)
    assert appeared.wait("a", 10.0 + APPEAR_GRACE) == 0.0
    assert appeared.wait("b", 10.0 + APPEAR_GRACE) == APPEAR_GRACE
    appeared.saw(["b"], 20.0)
    appeared.saw(["a", "b"], 21.0)
    assert appeared.wait("a", 21.0) == APPEAR_GRACE


def test_a_decided_item_says_what_came_of_it_how_and_when() -> None:
    (denied,) = decided_of([DECIDED])
    assert denied.line(ES) == "Denegada con un clic · 10:42"
    assert denied.at == datetime(2026, 12, 14, 10, 42, tzinfo=timezone(timedelta(hours=-5)))
    answered = {**DECIDED, "decision": "answered", "answer": "Teclas", "via": "voice"}
    expired = {**DECIDED, "decision": "expired", "via": None, "at": None}
    (picked, ran_out) = decided_of([answered, expired])
    assert picked.line(EN) == "Answered “Teclas” by voice · 10:42"
    assert ran_out.line(ES) == "Caducó"
    for decision in ("confirmed", "denied", "answered", "expired", "dropped"):
        for via in ("voice", "typed", "click", "request", None):
            (one,) = decided_of([{**DECIDED, "decision": decision, "via": via}])
            assert one.line(ES)
            assert one.line(EN)


def test_a_decided_item_the_app_has_no_words_for_is_left_out() -> None:
    odd = [
        {**DECIDED, "decision": "maybe"},
        {**DECIDED, "via": "telepathy"},
        {**DECIDED, "id": None},
        {**DECIDED, "at": "yesterday"},
    ]
    (kept,) = decided_of(odd)
    assert kept.at is None


class Clock:
    def __init__(self) -> None:
        self.now: float = 100.0

    def __call__(self) -> float:
        return self.now


def inbox_of(daemon: Daemon, clock: Clock | None = None) -> tuple[Inbox, list[int]]:
    told: list[int] = []
    inbox = Inbox(daemon, lambda: told.append(1), clock or Clock())
    return inbox, told


LISTED: dict[str, object] = {"ok": True, "items": [RED, TOOL], "decided": [DECIDED]}


def test_the_list_is_read_and_its_time_left_counts_down() -> None:
    clock = Clock()
    inbox, told = inbox_of(Daemon(({"cmd": "inbox"}, LISTED)), clock)
    asyncio.run(inbox.refresh())
    assert [c.id for c in inbox.cards] == [RED["id"], TOOL["id"]]
    assert inbox.count == 2
    assert [d.id for d in inbox.decided] == ["orfeo:x"]
    assert told == [1]
    clock.now += 1.5
    assert inbox.left(inbox.cards[0]) == pytest.approx(3.0)
    clock.now += 10
    assert inbox.left(inbox.cards[0]) == 0.0
    assert inbox.left(card(SIGN_IN)) is None
    assert inbox.appeared.wait(str(RED["id"]), clock.now) == 0.0


def test_the_event_stream_keeps_the_list_and_a_lost_daemon_empties_it() -> None:
    daemon = Daemon(({"cmd": "inbox"}, LISTED))
    inbox, _ = inbox_of(daemon)
    asyncio.run(inbox.heard(Connected()))
    assert inbox.count == 2
    asyncio.run(inbox.heard(Event({"event": "inbox", "items": [SIGN_IN]})))
    assert [c.id for c in inbox.cards] == ["mcp:mailspring"]
    assert [d.id for d in inbox.decided] == ["orfeo:x"]
    asyncio.run(inbox.heard(Event({"event": "inbox", "items": [], "decided": []})))
    assert (inbox.cards, inbox.decided) == ((), ())
    asyncio.run(inbox.heard(Event({"event": "heard", "text": "hola"})))
    asyncio.run(inbox.heard(Disconnected("the daemon closed the event stream")))
    assert inbox.error == "the daemon closed the event stream"
    daemon.done()


def test_a_list_the_daemon_refuses_or_does_not_give_is_said_as_such() -> None:
    daemon = Daemon(
        ({"cmd": "inbox"}, Failure("the daemon is not running")),
        ({"cmd": "inbox"}, {"ok": False, "error": "unknown command"}),
        ({"cmd": "inbox"}, {"ok": False}),
    )
    inbox, _ = inbox_of(daemon)
    asyncio.run(inbox.refresh())
    assert inbox.error == "the daemon is not running"
    asyncio.run(inbox.refresh())
    assert inbox.error == "unknown command"
    asyncio.run(inbox.refresh())
    assert inbox.error == "the daemon refused the request"
    daemon.done()


def test_a_press_is_sent_then_the_list_asked_again_and_a_refusal_kept() -> None:
    red, question = card(RED), card({**QUESTION, "asked": True})
    daemon = Daemon(
        (confirm_request(red.id), {"ok": False, "error": "too soon"}),
        ({"cmd": "inbox"}, LISTED),
        (confirm_request(red.id), {"ok": True, "outcome": "ran"}),
        ({"cmd": "inbox"}, {"ok": True, "items": [TOOL], "decided": []}),
        (confirm_request(question.id, 2), {"ok": True, "outcome": "allowed"}),
        ({"cmd": "inbox"}, {"ok": True, "items": [], "decided": []}),
        (cancel_request(red.id), {"ok": False}),
        ({"cmd": "inbox"}, {"ok": True, "items": [], "decided": []}),
        (cancel_request(red.id), Failure("the daemon is not running")),
    )
    inbox, _ = inbox_of(daemon)
    assert asyncio.run(inbox.confirm(red)) == "too soon"
    assert inbox.count == 2
    assert asyncio.run(inbox.confirm(red)) is None
    assert [c.id for c in inbox.cards] == [TOOL["id"]]
    assert asyncio.run(inbox.confirm(question, 2)) is None
    assert asyncio.run(inbox.cancel(red)) == "the daemon refused the request"
    assert asyncio.run(inbox.cancel(red)) == "the daemon is not running"
    daemon.done()
