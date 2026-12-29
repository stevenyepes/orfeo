"""The quick bar's logic (D-215): a preview asked once the typing pauses, from the
templates alone; Tab's completions from the cheat sheet; the recent lines; and Enter
as a typed transcript whose turn the bar shows."""

import asyncio
from collections.abc import Coroutine
from datetime import UTC, datetime

from orfeo.adapters.ipc.async_client import Connected
from orfeo.adapters.ipc.protocol import Json
from orfeo.application.ports import Failure
from orfeo.entrypoints.app.bar_model import (
    Bar,
    Debounce,
    Preview,
    completions,
    preview_of,
    recents,
)
from orfeo.entrypoints.app.desk import Desk
from orfeo.entrypoints.app.strings import Lang, Strings
from orfeo.entrypoints.app.talk import Talk
from tests.unit.app.answers import Daemon, Reply

AT = datetime(2026, 12, 14, 9, 30, tzinfo=UTC)
PHRASES = [
    "abre <app>",
    "abre firefox en el workspace <workspace>",
    "apaga pantalla",
    "apaga el equipo",
]
HELP: dict[str, object] = {
    "ok": True,
    "intents": [{"id": "x", "phrases": PHRASES}, {"id": "undo", "phrases": ["deshaz"]}],
}


def run[T](coroutine: Coroutine[None, None, T]) -> T:
    return asyncio.run(coroutine)


class Pauses:
    """A sleep that waits for the test to let it go, so typing can overtake it."""

    def __init__(self) -> None:
        self.waiting: list[asyncio.Event] = []

    async def __call__(self, _seconds: float) -> None:
        gate = asyncio.Event()
        self.waiting.append(gate)
        await gate.wait()


def bar_of(*script: tuple[dict[str, Json], Reply]) -> tuple[Bar, Daemon]:
    entries: list[object] = [
        {"text": "abre firefox", "via": "typed"},
        {"text": "confirmo", "via": "click"},
        {"text": "abre firefox"},
        {"text": "apaga pantalla"},
        {"text": ""},
    ]
    daemon = Daemon(
        ({"cmd": "history", "limit": 200}, {"ok": True, "entries": entries}),
        ({"cmd": "help", "lang": "es"}, HELP),
        ({"cmd": "help", "lang": "en"}, HELP),
        *script,
    )
    talk = Talk(Desk(daemon, Strings(Lang.ES)), clock=lambda: AT, monotonic=lambda: 0.0)
    run(talk.heard(Connected()))
    return Bar(talk, Debounce(0.0)), daemon


def test_only_the_last_of_quick_typing_is_previewed() -> None:
    async def scenario() -> list[bool]:
        pauses = Pauses()
        debounce = Debounce(0.15, pauses)
        first = asyncio.ensure_future(debounce.settled())
        second = asyncio.ensure_future(debounce.settled())
        await asyncio.sleep(0)
        for gate in pauses.waiting:
            gate.set()
        return [await first, await second]

    assert run(scenario()) == [False, True]


def test_a_preview_shows_the_templates_reading_with_its_risk() -> None:
    match: dict[str, object] = {
        "ok": True,
        "outcome": "match",
        "intent": "poweroff",
        "risk": "red",
        "label": "Apagar el equipo",
        "argv": ["systemctl", "poweroff"],
    }
    bar, daemon = bar_of(
        ({"cmd": "match", "text": "apaga el equipo", "lang": "es"}, match),
        ({"cmd": "match", "text": "hola", "lang": "es"}, {"ok": True, "outcome": "no_match"}),
    )
    told: list[None] = []
    bar.listen(lambda: told.append(None))
    run(bar.type("apaga el equipo"))
    assert bar.preview == Preview("poweroff", "red", "Apagar el equipo", ("systemctl", "poweroff"))
    assert Preview("x", "red", None, ()).chip(bar.talk.strings) == "roja · pide confirmo"
    assert bar.previewed == "apaga el equipo"
    run(bar.type("hola"))
    assert bar.preview is None
    run(bar.type("  "))
    assert (bar.preview, bar.previewed) == (None, "")
    daemon.done()
    assert len(told) == 3


def test_a_preview_overtaken_by_typing_is_dropped() -> None:
    bar, _ = bar_of(
        ({"cmd": "match", "text": "abre", "lang": "es"}, {"ok": True, "outcome": "no_match"}),
    )

    async def scenario() -> None:
        typing = asyncio.ensure_future(bar.type("abre"))
        await asyncio.sleep(0)
        bar.typed = "abre f"
        await typing

    run(scenario())
    assert bar.previewed == ""


def test_odd_answers_preview_nothing() -> None:
    assert preview_of(Failure("down")) is None
    assert preview_of({"ok": True, "outcome": "match"}) is None
    assert Preview("x", "odd", None, ()).chip(Strings(Lang.EN)) == "?"


def test_tab_goes_round_the_phrases_that_go_on_from_what_was_typed() -> None:
    assert completions("ab", PHRASES) == ["abre ", "abre firefox en el workspace "]
    assert completions("APAGA", PHRASES) == ["apaga pantalla", "apaga el equipo"]
    assert completions("apaga pantalla", PHRASES) == []
    assert completions(" ", PHRASES) == []
    bar, _ = bar_of()
    bar.typed = "apa"
    assert bar.complete() == "apaga pantalla"
    assert bar.complete() == "apaga el equipo"
    assert bar.complete() == "apaga pantalla"
    run(bar.type(""))
    bar.typed = "zz"
    assert bar.complete() is None


def test_recents_are_each_line_once_newest_first_never_a_click() -> None:
    entries: list[object] = [
        {"text": "a"},
        {"text": "b", "via": "click"},
        {"text": "a"},
        {"text": "c"},
    ]
    assert recents(entries) == ["a", "c"]
    assert recents(entries, limit=1) == ["a"]
    bar, _ = bar_of()
    assert bar.recents() == ["abre firefox", "apaga pantalla"]


def test_enter_sends_a_typed_transcript_and_keeps_its_turn() -> None:
    bar, daemon = bar_of(
        (
            {"cmd": "transcript", "text": "apaga pantalla", "typed": True},
            {"ok": False, "error": "busy"},
        ),
    )
    run(bar.enter("  "))
    bar.typed = "apaga pantalla"
    run(bar.enter())
    daemon.done()
    assert bar.sent is not None
    assert bar.sent.text == "apaga pantalla"
    assert bar.error == "busy"
