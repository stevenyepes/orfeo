"""The desktop app's requests over the socket (D-212): a typed `transcript`, the dry-run
`match`, the `inbox` and its event, and `confirm` / `cancel` by a held item's id, a click
held to the 0.5 s rule; an option picked by a click, and today's decided items (D-216).
Commands and toasts are fakes that fail an unexpected call."""

import asyncio
from datetime import timedelta
from pathlib import Path

import pytest

from orfeo.domain.history import Entered
from orfeo.domain.inbox import CLICK_GRACE
from tests.fakes import (
    ManualClock,
    MemoryHistory,
    RecordingPicks,
    ScriptedChat,
    ScriptedNotifier,
    ScriptedRunner,
)
from tests.integration.daemon_harness import (
    MESSAGES,
    Client,
    Message,
    ask,
    factory,
    running,
    until_event,
    write_plugin,
)
from tests.integration.test_daemon_llm import TWO_READINGS, slot_of
from tests.integration.test_daemon_session import opened, subscribed, talking, tool
from tests.unit.application.test_execute_conversation import ScriptedHost

GRACE = CLICK_GRACE.total_seconds()
RED = "sonda de prueba red"


@pytest.fixture
def sock(private_runtime: Path) -> Path:
    return private_runtime / "orfeo" / "orfeo.sock"


@pytest.fixture
def plugin(tmp_path: Path) -> Path:
    return write_plugin(tmp_path)


async def inbox(sock: Path) -> list[Message]:
    reply = await ask(sock, {"cmd": "inbox"})
    assert reply["ok"] is True, reply
    return MESSAGES.validate_python(reply["items"])


async def until_held(sock: Path) -> list[Message]:
    for _ in range(500):
        if held := await inbox(sock):
            return held
        await asyncio.sleep(0.01)
    pytest.fail("nothing reached the inbox")


# --- a typed line --------------------------------------------------------------------


def test_a_typed_line_is_heard_as_words_and_its_events_and_entry_say_typed(
    plugin: Path, sock: Path
) -> None:
    history = MemoryHistory()
    build = factory(
        plugin, runner=ScriptedRunner(None), notifier=ScriptedNotifier(), history=history
    )

    async def scenario() -> tuple[Message, list[Message], Message]:
        async with running(build, sock):
            watcher = await subscribed(sock)
            line: Message = {"cmd": "transcript", "text": "test probe green", "typed": True}
            reply = await ask(sock, line)
            seen = await until_event(watcher, "ran")
            await watcher.close()
            return reply, seen, await ask(sock, {"cmd": "history", "limit": 1})

    reply, seen, recent = asyncio.run(scenario())
    (newest,) = MESSAGES.validate_python(recent["entries"])
    assert {k: v for k, v in newest.items() if k != "at"} == {
        "label": "test probe green",
        "text": "test probe green",
        "outcome": "ran",
        "intent": "probe_green",
        "argv": ["true"],
        "detail": None,
        "meta": None,
        "layer": "template",
        "repeatable": True,
        "via": "typed",
    }
    assert reply == {"ok": True, "outcome": "ran", "intent": "probe_green", "argv": ["true"]}
    marked = {event["event"]: event.get("typed") for event in seen}
    assert marked == {"heard": True, "ran": True}
    assert [(e.text, e.via) for e in history.entries] == [("test probe green", Entered.TYPED)]


def test_a_line_both_typed_and_a_buttons_is_refused(plugin: Path, sock: Path) -> None:
    history = MemoryHistory()
    build = factory(plugin, runner=ScriptedRunner(), notifier=ScriptedNotifier(), history=history)

    async def scenario() -> Message:
        async with running(build, sock):
            line: Message = {"cmd": "transcript", "text": "x", "typed": True, "button": True}
            return await ask(sock, line)

    reply = asyncio.run(scenario())
    assert reply["ok"] is False
    assert "typed and button" in str(reply["error"])
    assert history.entries == []


# --- the dry run ---------------------------------------------------------------------


def test_match_previews_the_templates_and_runs_records_and_publishes_nothing(
    plugin: Path, sock: Path
) -> None:
    history = MemoryHistory()
    build = factory(plugin, runner=ScriptedRunner(), notifier=ScriptedNotifier(), history=history)

    async def scenario() -> tuple[list[Message], Message]:
        async with running(build, sock):
            watcher = await subscribed(sock)
            answers = [
                await ask(sock, {"cmd": "match", "text": RED}),
                await ask(sock, {"cmd": "match", "text": RED, "lang": "en"}),
                await ask(sock, {"cmd": "match", "text": "esto es un dictado"}),
            ]
            # Anything published by now would come before this event.
            done = await ask(sock, {"cmd": "transcript", "text": "esto no es nada"})
            assert done["outcome"] == "no_match"
            first = await until_event(watcher, "heard")
            await watcher.close()
            return answers, first[0]

    answers, first = asyncio.run(scenario())
    preview: Message = {
        "ok": True,
        "outcome": "match",
        "intent": "probe_red",
        "slots": {},
        "risk": "red",
        "lang": "es",
        "label": RED,
        "argv": ["true"],
    }
    assert answers == [
        preview,
        {**preview, "label": "test probe red"},
        {"ok": True, "outcome": "no_match"},
    ]
    assert first["event"] == "heard"
    assert [e.text for e in history.entries] == ["esto no es nada"]


# --- the inbox, by id, and the click -------------------------------------------------


def test_a_click_too_soon_is_refused_then_confirms_and_otra_vez_asks_again(
    plugin: Path, sock: Path
) -> None:
    clock = ManualClock()
    history = MemoryHistory()
    runner = ScriptedRunner(None)
    notifier = ScriptedNotifier(None, None, None)
    build = factory(plugin, runner=runner, notifier=notifier, history=history, clock=clock)

    async def scenario() -> tuple[list[Message], list[Message], list[Message]]:
        async with running(build, sock):
            held = await ask(sock, {"cmd": "transcript", "text": RED})
            assert held["outcome"] == "pending", held
            listed = await inbox(sock)
            held_id = listed[0]["id"]
            answers = [
                await ask(sock, {"cmd": "confirm", "held": held_id, "click": True}),
                await ask(sock, {"cmd": "confirm", "held": "orfeo:nope", "click": True}),
            ]
            still = await inbox(sock)
            clock.advance(GRACE)
            answers.append(await ask(sock, {"cmd": "confirm", "held": held_id, "click": True}))
            after = await inbox(sock)
            answers.append(await ask(sock, {"cmd": "transcript", "text": "otra vez"}))
            return listed, still + after, answers

    listed, held_after, answers = asyncio.run(scenario())
    assert listed == [
        {
            "id": "orfeo:2026-11-18T09:00:05.000000+00:00",
            "source": "orfeo",
            "kind": "confirm",
            "intent": "probe_red",
            "detail": "probe_red: true",
            "risk": "red",
            "lang": "es",
            "seconds_left": 5.0,
            "label": RED,
            "argv": ["true"],
        }
    ]
    assert held_after == listed
    too_soon, gone, ran, again = answers
    assert too_soon == {"ok": False, "error": "too soon"}
    assert gone == {"ok": False, "error": "nothing held with that id"}
    assert (ran["outcome"], ran["intent"], ran["via"]) == ("ran", "probe_red", "confirm")
    assert again["outcome"] == "pending"
    assert runner.calls == [("true",)]
    click = history.entries[1]
    assert (click.intent_id, click.via, click.text) == ("confirm", Entered.CLICK, "confirmo")


def test_the_inbox_event_follows_what_is_held_and_cancel_by_id_drops_it(
    plugin: Path, sock: Path
) -> None:
    build = factory(
        plugin, runner=ScriptedRunner(), notifier=ScriptedNotifier(), history=MemoryHistory()
    )

    async def scenario() -> tuple[list[Message], Message, str]:
        async with running(build, sock):
            ui = await Client.connect(sock)
            assert (await ui.ask({"cmd": "subscribe", "ui": True}))["subscribed"] is True
            _ = await ask(sock, {"cmd": "transcript", "text": RED})
            shown = (await until_event(ui, "inbox"))[-1]
            (first,) = await inbox(sock)
            cancelled = await ask(sock, {"cmd": "cancel", "held": first["id"]})
            emptied = (await until_event(ui, "inbox"))[-1]
            await ui.close()
            return [shown, emptied], cancelled, str(first["id"])

    (shown, emptied), cancelled, first_id = asyncio.run(scenario())
    assert shown["event"] == "inbox"
    assert (emptied["event"], emptied["items"]) == ("inbox", [])
    (decided,) = MESSAGES.validate_python(emptied["decided"])
    assert (decided["id"], decided["decision"], decided["via"]) == (first_id, "denied", "request")
    assert cancelled == {"ok": True, "outcome": "cancelled", "intent": "probe_red"}


def test_a_queued_tool_call_is_denied_by_its_id_and_the_one_asked_waits_on(
    plugin: Path, sock: Path
) -> None:
    async def scenario() -> tuple[list[Message], Message, Message, list[Message]]:
        notifier = ScriptedNotifier(None, None, None, None, None)
        async with running(talking(plugin, ScriptedHost(None), notifier), sock):
            await opened(sock)
            watcher = await subscribed(sock)
            first, second = await Client.connect(sock), await Client.connect(sock)
            await first.send(tool("rm -rf build"))
            _ = await until_event(watcher, "approving")
            await second.send(tool("make", call="call-2"))
            _ = await until_event(watcher, "sessions")
            listed = await inbox(sock)
            denied = await ask(sock, {"cmd": "cancel", "held": "session:call-2"})
            assert (await second.receive())["allowed"] is False
            allowed = await ask(sock, {"cmd": "confirm", "held": "session:call-1"})
            assert (await first.receive())["allowed"] is True
            left = await inbox(sock)
            for client in (first, second, watcher):
                await client.close()
            return listed, allowed, denied, left

    listed, allowed, denied, left = asyncio.run(scenario())
    asked, queued = listed
    assert {k: v for k, v in asked.items() if k != "seconds_left"} == {
        "id": "session:call-1",
        "source": "session",
        "kind": "tool",
        "tool": "Bash",
        "ask": "Claude pide permiso para usar Bash. ¿Confirmas?",
        "detail": "rm -rf build",
        "risk": "red",
        "lang": "es",
        "session": "sesión 1",
        "pet": "🐳",
        "background": False,
        "asked": True,
    }
    assert (queued["id"], queued["asked"], "seconds_left" in queued) == (
        "session:call-2",
        False,
        False,
    )
    assert allowed == {"ok": True, "outcome": "allowed", "tool": "Bash", "session": "sesión 1"}
    assert denied == {"ok": True, "outcome": "denied", "tool": "Bash", "session": "sesión 1"}
    assert left == []


# --- an option by click, and today's decided items (D-216) ---------------------------


def test_a_choice_is_answered_by_a_click_on_its_option_as_the_number_said_is(
    plugin: Path, sock: Path
) -> None:
    clock = ManualClock()
    history = MemoryHistory()
    picks = RecordingPicks()
    build = factory(
        plugin,
        runner=ScriptedRunner(None),
        notifier=ScriptedNotifier(None),
        history=history,
        slot=slot_of(ScriptedChat(TWO_READINGS)),
        picks=picks,
        clock=clock,
    )

    async def scenario() -> tuple[list[Message], Message]:
        async with running(build, sock):
            offered = await ask(sock, {"cmd": "transcript", "text": "dale a la sonda"})
            assert offered["outcome"] == "choice", offered
            (choice,) = await inbox(sock)
            pick: Message = {"cmd": "confirm", "held": choice["id"], "click": True}
            answers = [
                await ask(sock, {**pick, "option": 2}),
                await ask(sock, {"cmd": "confirm", "held": choice["id"], "option": 2}),
            ]
            clock.advance(GRACE)
            answers += [
                await ask(sock, {**pick, "option": 3}),
                await ask(sock, pick),
                await ask(sock, {**pick, "option": 2}),
            ]
            return answers, await ask(sock, {"cmd": "inbox"})

    (too_soon, unclicked, no_such, unpicked, picked), listed = asyncio.run(scenario())
    assert too_soon == {"ok": False, "error": "too soon"}
    assert unclicked["ok"] is False
    assert "only a click" in str(unclicked["error"])
    assert no_such == {"ok": False, "error": "no such option"}
    assert unpicked == {"ok": False, "error": "a choice is answered by its number, not confirmed"}
    assert picked == {
        "ok": True,
        "outcome": "ran",
        "intent": "probe_float",
        "argv": ["true", "on"],
        "via": "choose_option",
    }
    assert [(p.chosen.text, p.chosen.intent_id, p.rejected) for p in picks.picks] == [
        ("dale a la sonda", "probe_float", "probe_green")
    ]
    clicked = history.entries[-1]
    assert (clicked.intent_id, clicked.text, clicked.via) == (
        "choose_option",
        "la dos",
        Entered.CLICK,
    )
    assert listed["items"] == []
    (decided,) = MESSAGES.validate_python(listed["decided"])
    assert {k: v for k, v in decided.items() if k not in {"id", "at"}} == {
        "source": "orfeo",
        "kind": "choice",
        "title": "probe_green / probe_float",
        "detail": "1 · probe_green   2 · probe_float",
        "decision": "answered",
        "via": "click",
        "answer": "probe_float",
        "session": None,
    }


def test_the_agent_s_question_is_answered_by_clicks_one_question_at_a_time(
    plugin: Path, sock: Path
) -> None:
    question: Message = {
        **tool("…"),
        "tool": "AskUserQuestion",
        "questions": [
            {"text": "¿Cómo?", "options": ["Reiniciar", "Teclas"]},
            {"text": "¿Confirmo antes?", "options": ["Sí", "No"]},
        ],
    }

    async def scenario() -> tuple[list[Message], Message, Message]:
        notifier = ScriptedNotifier(None, None, None, None)
        async with running(talking(plugin, ScriptedHost(None), notifier), sock):
            await opened(sock)
            hook = await Client.connect(sock)
            await hook.send(question)
            watcher = await subscribed(sock)
            (asked,) = await until_held(sock)
            pick: Message = {"cmd": "confirm", "held": asked["id"], "click": True}
            answers = [await ask(sock, {**pick, "option": 1})]
            await asyncio.sleep(GRACE)
            answers.append(await ask(sock, {**pick, "option": 2}))
            (following,) = await inbox(sock)
            answers.append(await ask(sock, {**pick, "option": 1}))
            await asyncio.sleep(GRACE)
            answers.append(await ask(sock, {**pick, "option": 1}))
            reply = await hook.receive()
            listed = await ask(sock, {"cmd": "inbox"})
            await hook.close()
            await watcher.close()
            return [asked, following, *answers], reply, listed

    (asked, following, soon, first, soon_again, last), reply, listed = asyncio.run(scenario())
    assert (asked["kind"], asked["options"]) == ("question", ["Reiniciar", "Teclas"])
    assert (following["id"], following["options"]) == (asked["id"], ["Sí", "No"])
    assert soon == soon_again == {"ok": False, "error": "too soon"}
    assert first["ok"] is True
    assert last == {
        "ok": True,
        "outcome": "allowed",
        "tool": "AskUserQuestion",
        "session": "sesión 1",
    }
    assert reply == {
        "ok": True,
        "allowed": True,
        "answers": {"¿Cómo?": "Teclas", "¿Confirmo antes?": "Sí"},
    }
    (decided,) = MESSAGES.validate_python(listed["decided"])
    assert (decided["id"], decided["decision"], decided["via"], decided["answer"]) == (
        asked["id"],
        "answered",
        "click",
        "Sí",
    )
    assert decided["session"] == "sesión 1"


def test_a_red_denied_aloud_is_decided_by_voice_and_one_unanswered_expires(
    plugin: Path, sock: Path
) -> None:
    build = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(None, None, None, None),
        history=MemoryHistory(),
        window=timedelta(seconds=0.2),
    )

    async def scenario() -> Message:
        async with running(build, sock):
            watcher = await subscribed(sock)
            _ = await ask(sock, {"cmd": "transcript", "text": RED})
            _ = await ask(sock, {"cmd": "transcript", "text": "no"})
            _ = await ask(sock, {"cmd": "transcript", "text": RED})
            _ = await until_event(watcher, "expired")
            await watcher.close()
            return await ask(sock, {"cmd": "inbox"})

    listed = asyncio.run(scenario())
    decided = MESSAGES.validate_python(listed["decided"])
    assert [(d["title"], d["decision"], d["via"]) for d in decided] == [
        (RED, "expired", None),
        (RED, "denied", "voice"),
    ]
