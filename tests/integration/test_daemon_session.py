"""Voice sessions in the daemon (D-137): the agent's hooks over the socket, a tool call
held until "confirmo", and the turn's answer shown and said."""

import asyncio
import threading
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

from orfeo.adapters.clock import SystemClock
from orfeo.application.config import LiveSettings
from orfeo.application.converse import Conversations
from orfeo.application.execute import Executor
from orfeo.application.ports import Answer, Failure
from orfeo.domain.answer import Exchange
from orfeo.domain.conversation import APPROVE_WINDOW, Conversation, Kept
from orfeo.domain.feedback import Earcon
from orfeo.domain.language import Language
from orfeo.domain.providers import Trust
from tests.fakes import (
    HeldOutput,
    ManualScheduler,
    MemoryHistory,
    RecordingPlayer,
    ScriptedNotifier,
    ScriptedRunner,
    ScriptedVoices,
    silence,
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
from tests.integration.test_daemon_voice import TTS_ON, VOICE, live, playing, voice
from tests.integration.test_daemon_wake import (
    CONFIRM,
    GAP,
    MORE,
    TRIGGER,
    WAKE_ON,
    Files,
    Rig,
    settled,
)
from tests.unit.application.test_execute_conversation import (
    CLOUD,
    HOME,
    ID,
    MemoryIndex,
    ScriptedHost,
)

OPEN = "abre una sesión con Claude"


@pytest.fixture
def sock(private_runtime: Path) -> Path:
    return private_runtime / "orfeo" / "orfeo.sock"


@pytest.fixture
def plugin(tmp_path: Path) -> Path:
    return write_plugin(tmp_path)


def talking(
    plugin: Path,
    host: ScriptedHost,
    notifier: ScriptedNotifier,
    window: timedelta = APPROVE_WINDOW,
    *,
    runner: ScriptedRunner | None = None,
    history: MemoryHistory | None = None,
    settings: LiveSettings | None = None,
    new_id: Callable[[], str] = lambda: ID,
    index: MemoryIndex | None = None,
) -> Callable[[], Executor]:
    base = factory(
        plugin,
        runner=runner or ScriptedRunner(),
        notifier=notifier,
        history=history or MemoryHistory(),
        settings=settings,
    )
    conversations = Conversations(
        host=host,
        index=index or MemoryIndex(),
        clock=SystemClock(),
        directory=HOME,
        privacy=CLOUD,
        new_id=new_id,
    )

    def build() -> Executor:
        built = base()
        return replace(
            built, conversations=conversations, templates=built.matcher, approve_window=window
        )

    return build


def tool(command: str, session: str = ID, call: str = "call-1") -> Message:
    return {"cmd": "tool", "session": session, "call": call, "tool": "Bash", "detail": command}


async def opened(sock: Path) -> None:
    reply = await ask(sock, {"cmd": "transcript", "text": OPEN})
    assert reply["outcome"] == "handled", reply


async def subscribed(sock: Path) -> Client:
    client = await Client.connect(sock)
    assert (await client.ask({"cmd": "subscribe"}))["subscribed"] is True
    return client


def test_a_tool_call_outside_the_session_is_denied_at_once(plugin: Path, sock: Path) -> None:
    async def scenario() -> None:
        async with running(talking(plugin, ScriptedHost(), ScriptedNotifier()), sock):
            reply = await ask(sock, tool("rm -rf build"))
            assert reply == {"ok": True, "allowed": False, "reason": "not a session Orfeo runs"}

    asyncio.run(scenario())


def test_a_session_whose_agent_outlived_the_daemon_runs_again_unfocused(
    plugin: Path, sock: Path
) -> None:
    """D-174: herdr kept the agent through a restart; its tool calls are asked, not
    refused, and what is said still goes to the desktop."""
    now = SystemClock().now()
    index = MemoryIndex(Kept(Conversation(ID, "orfeo", HOME, project="orfeo"), now, now))
    host = ScriptedHost(running=True)

    async def scenario() -> tuple[object, Message]:
        notifier = ScriptedNotifier(None, None, None)
        async with running(talking(plugin, host, notifier, index=index), sock):
            sessions: object = []
            for _ in range(200):
                sessions = (await ask(sock, {"cmd": "status"}))["sessions"]
                if sessions:
                    break
                await asyncio.sleep(0.01)
            watcher = await subscribed(sock)
            hook = await Client.connect(sock)
            await hook.send(tool("ls"))
            _ = await until_event(watcher, "approving")
            reply = await ask(sock, {"cmd": "transcript", "text": "confirmo"})
            assert reply["outcome"] == "allowed", reply
            ruled = await hook.receive()
            await hook.close()
            await watcher.close()
            return sessions, ruled

    sessions, ruled = asyncio.run(scenario())
    assert sessions == [
        {"id": ID, "name": "orfeo", "pet": "🐙", "auto": False, "state": "idle", "focused": False}
    ]
    assert ruled == {"ok": True, "allowed": True}


@pytest.mark.parametrize(
    ("said", "allowed"), [("confirmo", True), ("no", False), ("mejor otra cosa", False)]
)
def test_a_held_tool_call_waits_for_the_users_word(
    plugin: Path, sock: Path, said: str, allowed: bool
) -> None:
    async def scenario() -> None:
        notifier = ScriptedNotifier(None, None, None)
        async with running(talking(plugin, ScriptedHost(None), notifier), sock):
            await opened(sock)
            watcher = await subscribed(sock)
            hook = await Client.connect(sock)
            await hook.send(tool("rm -rf build"))
            approving = (await until_event(watcher, "approving"))[-1]
            assert (approving["tool"], approving["detail"]) == ("Bash", "rm -rf build")
            assert approving["session"] == "sesión 1"
            await ask(sock, {"cmd": "transcript", "text": said})
            reply = await hook.receive()
            assert reply["allowed"] is allowed
            assert ("reason" in reply) is not allowed
            await hook.close()
            await watcher.close()

    asyncio.run(scenario())


def test_the_agents_questions_are_answered_one_by_one_by_number(plugin: Path, sock: Path) -> None:
    question: Message = {
        **tool("…"),
        "tool": "AskUserQuestion",
        "questions": [
            {"text": "¿Cómo?", "options": ["Reiniciar", "Teclas"]},
            {"text": "¿Confirmo antes?", "options": ["Sí", "No"]},
        ],
    }

    async def scenario() -> None:
        notifier = ScriptedNotifier(None, None, None)
        async with running(talking(plugin, ScriptedHost(None), notifier), sock):
            await opened(sock)
            watcher = await subscribed(sock)
            hook = await Client.connect(sock)
            await hook.send(question)
            first = (await until_event(watcher, "approving"))[-1]
            assert first["detail"] == "¿Cómo?\n1. Reiniciar\n2. Teclas"
            assert first["options"] == ["Reiniciar", "Teclas"]
            await ask(sock, {"cmd": "transcript", "text": "dos"})
            second = (await until_event(watcher, "approving"))[-1]
            assert second["options"] == ["Sí", "No"]
            await ask(sock, {"cmd": "transcript", "text": "la primera"})
            reply = await hook.receive()
            assert reply == {
                "ok": True,
                "allowed": True,
                "answers": {"¿Cómo?": "Teclas", "¿Confirmo antes?": "Sí"},
            }
            await hook.close()
            await watcher.close()

    asyncio.run(scenario())


def test_tool_calls_queue_and_each_is_asked_once_the_one_before_is_answered(
    plugin: Path, sock: Path
) -> None:
    """D-169: a second call waits unasked, then is announced in its turn."""

    async def scenario() -> None:
        notifier = ScriptedNotifier(None, None, None, None, None)
        async with running(talking(plugin, ScriptedHost(None), notifier), sock):
            await opened(sock)
            watcher = await subscribed(sock)
            first, second = await Client.connect(sock), await Client.connect(sock)
            await first.send(tool("rm -rf build"))
            asked = (await until_event(watcher, "approving"))[-1]
            assert asked["detail"] == "rm -rf build"
            await second.send(tool("make", call="call-2"))
            await ask(sock, {"cmd": "transcript", "text": "confirmo"})
            assert (await first.receive())["allowed"] is True
            asked = (await until_event(watcher, "approving"))[-1]
            assert (asked["detail"], asked["background"]) == ("make", False)
            await ask(sock, {"cmd": "transcript", "text": "no"})
            assert (await second.receive())["allowed"] is False
            for client in (first, second, watcher):
                await client.close()

    asyncio.run(scenario())


def test_the_call_ruled_is_closed_before_the_next_is_asked(plugin: Path, sock: Path) -> None:
    """A UI closes its held card on `allowed`: it must come before the next `approving`."""

    async def scenario() -> list[object]:
        notifier = ScriptedNotifier(None, None, None, None, None)
        async with running(talking(plugin, ScriptedHost(None), notifier), sock):
            await opened(sock)
            watcher = await subscribed(sock)
            first, second = await Client.connect(sock), await Client.connect(sock)
            await first.send(tool("rm -rf build"))
            _ = await until_event(watcher, "approving")
            await second.send(tool("make", call="call-2"))
            _ = await until_event(watcher, "sessions")
            await ask(sock, {"cmd": "transcript", "text": "confirmo"})
            seen = await until_event(watcher, "allowed")
            if "approving" not in events_named(seen):
                seen += await until_event(watcher, "approving")
            await ask(sock, {"cmd": "transcript", "text": "no"})
            for client in (first, second, watcher):
                await client.close()
            return events_named(seen)

    named = asyncio.run(scenario())
    assert named.index("allowed") < named.index("approving")


def test_a_held_tool_call_is_denied_when_its_time_runs_out(plugin: Path, sock: Path) -> None:
    async def scenario() -> None:
        notifier = ScriptedNotifier(None, None, None)
        window = timedelta(seconds=0.2)
        async with running(talking(plugin, ScriptedHost(None), notifier, window), sock):
            await opened(sock)
            watcher = await subscribed(sock)
            reply = await ask(sock, tool("rm -rf build"))
            assert reply == {"ok": True, "allowed": False, "reason": "not confirmed"}
            denied = (await until_event(watcher, "denied"))[-1]
            assert (denied["outcome"], denied["tool"], denied["pet"]) == ("denied", "Bash", "🐳")
            await watcher.close()

    asyncio.run(scenario())


def test_cancel_denies_a_held_tool_call(plugin: Path, sock: Path) -> None:
    async def scenario() -> None:
        notifier = ScriptedNotifier(None, None, None)
        async with running(talking(plugin, ScriptedHost(None), notifier), sock):
            await opened(sock)
            watcher = await subscribed(sock)
            hook = await Client.connect(sock)
            await hook.send(tool("rm -rf build"))
            _ = await until_event(watcher, "approving")
            cancelled = await ask(sock, {"cmd": "cancel"})
            assert cancelled["outcome"] == "denied"
            reply = await hook.receive()
            assert reply["allowed"] is False
            await hook.close()
            await watcher.close()

    asyncio.run(scenario())


def test_leaving_the_session_denies_a_held_tool_call(plugin: Path, sock: Path) -> None:
    async def scenario() -> None:
        notifier = ScriptedNotifier(None, None, None, None)
        async with running(talking(plugin, ScriptedHost(None), notifier), sock):
            await opened(sock)
            watcher = await subscribed(sock)
            hook = await Client.connect(sock)
            await hook.send(tool("rm -rf build"))
            _ = await until_event(watcher, "approving")
            # A held call takes the next utterance as its answer: a no, then the leave.
            await ask(sock, {"cmd": "transcript", "text": "adiós Claude"})
            assert (await hook.receive())["allowed"] is False
            await hook.close()
            await watcher.close()

    asyncio.run(scenario())


def test_a_bare_termina_la_sesion_is_a_turn_and_la_conversacion_leaves(
    plugin: Path, sock: Path
) -> None:
    async def scenario() -> None:
        host = ScriptedHost(None, None)
        notifier = ScriptedNotifier(None, None, None)
        async with running(talking(plugin, host, notifier), sock):
            await opened(sock)
            turn = await ask(sock, {"cmd": "transcript", "text": "Termina la sesión."})
            left = await ask(sock, {"cmd": "transcript", "text": "Termina la conversación."})
            assert (turn["outcome"], left["outcome"]) == ("turned", "handled"), (turn, left)
            assert host.calls == [("start", ID, "new"), ("prompt", ID, "Termina la sesión.")]

    asyncio.run(scenario())


def test_a_template_acts_in_a_session_and_the_rest_is_a_turn(plugin: Path, sock: Path) -> None:
    """D-170: the desktop still answers in session mode."""

    async def scenario() -> None:
        host, runner, history = ScriptedHost(None, None), ScriptedRunner(None), MemoryHistory()
        build = talking(plugin, host, ScriptedNotifier(None), runner=runner, history=history)
        async with running(build, sock):
            await opened(sock)
            acted = await ask(sock, {"cmd": "transcript", "text": "sonda de prueba green"})
            turned = await ask(sock, {"cmd": "transcript", "text": "revisa los logs"})
            assert (acted["outcome"], turned["outcome"]) == ("ran", "turned"), (acted, turned)
            assert acted["intent"] == "probe_green"
            assert runner.calls == [("true",)]
            assert host.calls == [("start", ID, "new"), ("prompt", ID, "revisa los logs")]
            assert history.entries[-1].intent_id == "probe_green"

    asyncio.run(scenario())


def test_a_button_leaves_a_held_tool_call_waiting_for_confirmo(plugin: Path, sock: Path) -> None:
    async def scenario() -> None:
        runner, notifier = ScriptedRunner(None), ScriptedNotifier(None, None, None)
        async with running(talking(plugin, ScriptedHost(None), notifier, runner=runner), sock):
            await opened(sock)
            watcher = await subscribed(sock)
            hook = await Client.connect(sock)
            await hook.send(tool("rm -rf build"))
            _ = await until_event(watcher, "approving")
            pressed: Message = {"cmd": "transcript", "text": "sonda de prueba green"}
            assert (await ask(sock, {**pressed, "button": True}))["outcome"] == "ran"
            assert runner.calls == [("true",)]
            await ask(sock, {"cmd": "transcript", "text": "confirmo"})
            assert (await hook.receive())["allowed"] is True
            await hook.close()
            await watcher.close()

    asyncio.run(scenario())


def test_the_turns_answer_is_shown_whole_and_said_short(plugin: Path, sock: Path) -> None:
    async def scenario() -> None:
        async with running(talking(plugin, ScriptedHost(None), ScriptedNotifier(None)), sock):
            await opened(sock)
            watcher = await subscribed(sock)
            answer = "Encontré **tres** errores en el journal. El primero es de nginx."
            request: Message = {"cmd": "turn_answered", "session": ID, "answer": answer}
            reply = await ask(sock, request)
            assert reply == {"ok": True, "said": "Encontré tres errores en el journal."}
            event = (await until_event(watcher, "answered"))[-1]
            assert (event["answer"], event["trust"], event["current"]) == (answer, "cloud", True)
            assert event["session"] == "sesión 1"
            await watcher.close()

    asyncio.run(scenario())


def test_an_answer_from_another_session_is_shown_not_said(plugin: Path, sock: Path) -> None:
    async def scenario() -> None:
        async with running(talking(plugin, ScriptedHost(), ScriptedNotifier()), sock):
            request: Message = {"cmd": "turn_answered", "session": "gone", "answer": "Hecho."}
            assert await ask(sock, request) == {"ok": True, "said": ""}

    asyncio.run(scenario())


def test_an_answer_from_a_session_left_running_is_toasted_and_kept_unheard(
    plugin: Path, sock: Path
) -> None:
    """D-169: leaving session mode leaves the agent running in the background."""

    async def scenario() -> None:
        notifier = ScriptedNotifier(None, None, None)
        async with running(talking(plugin, ScriptedHost(None), notifier), sock):
            await opened(sock)
            left = await ask(sock, {"cmd": "transcript", "text": "Termina la conversación."})
            assert left["outcome"] == "handled", left
            watcher = await subscribed(sock)
            request: Message = {"cmd": "turn_answered", "session": ID, "answer": "Hecho. Todo."}
            assert await ask(sock, request) == {"ok": True, "said": ""}
            event = (await until_event(watcher, "answered"))[-1]
            assert (event["current"], event["background"]) == (False, True)
            assert notifier.calls[-1][1] == "🐳 sesión 1 terminó: Hecho."
            await watcher.close()

    asyncio.run(scenario())


def test_switching_to_a_session_says_the_answer_it_gave_unheard(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    """D-170: a background answer is kept, and said once its session is focused."""
    settings = live(tmp_path, TTS_ON)
    engine, output = ScriptedVoices(VOICE), HeldOutput(None)

    async def scenario() -> Message:
        notifier = ScriptedNotifier(None, None, None, None)
        build = talking(plugin, ScriptedHost(None), notifier, settings=settings)
        async with running(
            build, sock, settings=settings, scheduler=ManualScheduler(), voice=voice(engine, output)
        ):
            await opened(sock)
            left = await ask(sock, {"cmd": "transcript", "text": "Termina la conversación."})
            assert left["outcome"] == "handled", left
            request: Message = {"cmd": "turn_answered", "session": ID, "answer": "Hecho. Todo."}
            assert await ask(sock, request) == {"ok": True, "said": ""}
            back = await ask(sock, {"cmd": "transcript", "text": "cambia a la sesión de sesión 1"})
            await playing(output)
            output.playbacks[0].finish()
            return back

    back = asyncio.run(scenario())
    assert (back["outcome"], back["intent"]) == ("handled", "session_switch"), back
    assert engine.calls == [("Hecho.", Language.ES, "ef_dora")]


def test_a_session_works_until_its_answer_comes(plugin: Path, sock: Path) -> None:
    """D-170: "¿qué sesiones hay?" says what each is doing."""

    async def scenario() -> tuple[Message, Message]:
        build = talking(plugin, ScriptedHost(None, None), ScriptedNotifier(None))
        async with running(build, sock):
            await opened(sock)
            _ = await ask(sock, {"cmd": "transcript", "text": "revisa los logs"})
            working = await ask(sock, {"cmd": "transcript", "text": "¿Qué sesiones hay?"})
            request: Message = {"cmd": "turn_answered", "session": ID, "answer": "Hecho."}
            _ = await ask(sock, request)
            idle = await ask(sock, {"cmd": "transcript", "text": "¿Qué sesiones hay?"})
            return working, idle

    working, idle = asyncio.run(scenario())
    assert working["answer"] == "Sesiones: 🐳 sesión 1, trabajando (la actual)."
    assert idle["answer"] == "Sesiones: 🐳 sesión 1, en espera (la actual)."


def test_the_sessions_are_said_without_their_pets(plugin: Path, sock: Path, tmp_path: Path) -> None:
    settings = live(tmp_path, TTS_ON)
    engine, output = ScriptedVoices(VOICE), HeldOutput(None)

    async def scenario() -> Message:
        build = talking(plugin, ScriptedHost(None), ScriptedNotifier(None), settings=settings)
        async with running(
            build, sock, settings=settings, scheduler=ManualScheduler(), voice=voice(engine, output)
        ):
            await opened(sock)
            listed = await ask(sock, {"cmd": "transcript", "text": "¿Qué sesiones hay?"})
            await playing(output)
            output.playbacks[0].finish()
            return listed

    listed = asyncio.run(scenario())
    assert listed["answer"] == "Sesiones: 🐳 sesión 1, en espera (la actual)."
    assert engine.calls == [("Sesiones: sesión 1, en espera (la actual).", Language.ES, "ef_dora")]


# --- the daemon's side of several sessions (D-171) ------------------------------------


LEAVE = "Termina la conversación."


async def left(sock: Path) -> None:
    reply = await ask(sock, {"cmd": "transcript", "text": LEAVE})
    assert reply["outcome"] == "handled", reply


def test_the_running_sessions_are_published_on_each_change_and_in_status(
    plugin: Path, sock: Path
) -> None:
    async def scenario() -> tuple[list[Message], Message]:
        build = talking(plugin, ScriptedHost(None, None), ScriptedNotifier(None, None))
        async with running(build, sock):
            watcher = await subscribed(sock)
            await opened(sock)
            seen = await until_event(watcher, "sessions")
            _ = await ask(sock, {"cmd": "transcript", "text": "revisa los logs"})
            seen += await until_event(watcher, "sessions")
            await left(sock)
            seen += await until_event(watcher, "sessions")
            status = await ask(sock, {"cmd": "status"})
            await watcher.close()
            return [m for m in seen if m["event"] == "sessions"], status

    shown, status = asyncio.run(scenario())
    one = {"id": ID, "name": "sesión 1", "pet": "🐳", "auto": False}
    assert shown == [
        {"event": "sessions", "sessions": [{**one, "state": "idle", "focused": True}]},
        {"event": "sessions", "sessions": [{**one, "state": "working", "focused": True}]},
        {"event": "sessions", "sessions": [{**one, "state": "working", "focused": False}]},
    ]
    assert status["sessions"] == [{**one, "state": "working", "focused": False}]


def test_a_background_answer_sounds_its_own_earcon_outside_session_mode(
    plugin: Path, sock: Path
) -> None:
    player = RecordingPlayer()

    async def scenario() -> Message:
        notifier = ScriptedNotifier(None, None, None)
        async with running(talking(plugin, ScriptedHost(None), notifier), sock, sounds=player):
            await opened(sock)
            await left(sock)
            player.played.clear()
            watcher = await subscribed(sock)
            request: Message = {"cmd": "turn_answered", "session": ID, "answer": "Hecho."}
            _ = await ask(sock, request)
            shown = (await until_event(watcher, "sessions"))[-1]
            await watcher.close()
            return shown

    shown = asyncio.run(scenario())
    assert player.played == [Earcon.NOTICE]
    assert shown["sessions"] == [
        {
            "id": ID,
            "name": "sesión 1",
            "pet": "🐳",
            "auto": False,
            "state": "unread",
            "focused": False,
        }
    ]


def test_background_tool_calls_are_asked_one_at_a_time_each_hook_on_its_own(
    plugin: Path, sock: Path
) -> None:
    async def scenario() -> None:
        notifier = ScriptedNotifier(None, None, None, None, None, None)
        async with running(talking(plugin, ScriptedHost(None), notifier), sock):
            await opened(sock)
            await left(sock)
            watcher = await subscribed(sock)
            first, second = await Client.connect(sock), await Client.connect(sock)
            await first.send(tool("rm -rf build"))
            asked = (await until_event(watcher, "approving"))[-1]
            assert (asked["detail"], asked["background"]) == ("rm -rf build", True)
            await second.send(tool("make", call="call-2"))
            shown = (await until_event(watcher, "sessions"))[-1]
            waiting = {"id": ID, "name": "sesión 1", "pet": "🐳", "auto": False, "state": "waiting"}
            assert shown["sessions"] == [{**waiting, "focused": False}]
            await ask(sock, {"cmd": "transcript", "text": "no"})
            assert (await first.receive())["allowed"] is False
            asked = (await until_event(watcher, "approving"))[-1]
            assert (asked["detail"], asked["background"]) == ("make", True)
            await ask(sock, {"cmd": "transcript", "text": "confirmo"})
            assert (await second.receive())["allowed"] is True
            for client in (first, second, watcher):
                await client.close()

    asyncio.run(scenario())


def test_a_click_focuses_a_session_and_another_closes_it(plugin: Path, sock: Path) -> None:
    async def scenario() -> tuple[Message, Message, Message, Message]:
        host = ScriptedHost(None, None)
        notifier = ScriptedNotifier(None, None, None, None)
        async with running(talking(plugin, host, notifier), sock):
            await opened(sock)
            await left(sock)
            focused = await ask(sock, {"cmd": "session_focus", "session": ID})
            status = await ask(sock, {"cmd": "status"})
            closed = await ask(sock, {"cmd": "session_close", "session": ID})
            gone = await ask(sock, {"cmd": "session_focus", "session": ID})
            assert host.calls[-1] == ("stop", ID)
            return focused, status, closed, gone

    focused, status, closed, gone = asyncio.run(scenario())
    assert (focused["outcome"], focused["intent"]) == ("handled", "session_switch"), focused
    one = {"id": ID, "name": "sesión 1", "pet": "🐳", "auto": False, "state": "idle"}
    assert status["sessions"] == [{**one, "focused": True}]
    assert (closed["outcome"], closed["intent"]) == ("handled", "session_close"), closed
    assert gone == {"ok": False, "error": "no such session runs"}


def test_the_wake_word_never_speaks_into_a_session_but_answers_a_background_call(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    """D-171: in session mode a hands-free order is no turn; a background session's
    call asked aloud opens the follow-up window, and "confirmo" there answers it."""
    rig, files = Rig(), Files(tmp_path, WAKE_ON)
    settings = files.settings()

    async def scenario() -> None:
        notifier = ScriptedNotifier(None, None, None, None, None, None)
        build = talking(plugin, ScriptedHost(None), notifier, settings=settings)
        async with running(
            build, sock, speech=rig.speech, settings=settings, wakeword=rig.wakeword
        ):
            _ = await settled(sock)
            await opened(sock)
            watcher = await subscribed(sock)
            rig.utter(TRIGGER, GAP, MORE)
            missed = (await until_event(watcher, "no_match"))[-1]
            assert missed["text"] == "esto no es ninguna orden."
            _ = await until_event(watcher, "follow_up")
            rig.speak(silence(5))
            _ = await until_event(watcher, "follow_up")
            await left(sock)
            hook = await Client.connect(sock)
            await hook.send(tool("rm -rf build"))
            asked = (await until_event(watcher, "approving"))[-1]
            assert asked["background"] is True
            opening = (await until_event(watcher, "follow_up"))[-1]
            assert opening["open"] is True
            rig.utter(CONFIRM)
            assert (await hook.receive())["allowed"] is True
            await hook.close()
            await watcher.close()

    asyncio.run(scenario())


def test_closing_the_session_asked_for_asks_the_next_sessions_call(
    plugin: Path, sock: Path
) -> None:
    ids = iter((ID, "second"))

    async def scenario() -> list[tuple[str, str]]:
        notifier = ScriptedNotifier(*[None] * 8)
        host = ScriptedHost(None, None, None)
        build = talking(plugin, host, notifier, new_id=lambda: next(ids))
        async with running(build, sock):
            await opened(sock)
            await left(sock)
            await opened(sock)
            watcher = await subscribed(sock)
            first, second = await Client.connect(sock), await Client.connect(sock)
            await first.send(tool("rm -rf build"))
            _ = await until_event(watcher, "approving")
            await second.send(tool("make", session="second", call="call-2"))
            _ = await until_event(watcher, "sessions")
            closed = await ask(sock, {"cmd": "session_close", "session": ID})
            assert closed["outcome"] == "handled", closed
            assert (await first.receive())["allowed"] is False
            asked = (await until_event(watcher, "approving"))[-1]
            assert (asked["detail"], asked["background"]) == ("make", False)
            await ask(sock, {"cmd": "transcript", "text": "confirmo"})
            assert (await second.receive())["allowed"] is True
            for client in (first, second, watcher):
                await client.close()
            return notifier.calls

    calls = asyncio.run(scenario())
    assert ("Orfeo", "Claude quiere usar Bash: make") in calls


# --- what the DMS plugin shows of the sessions (D-172) ---------------------------------


def test_each_session_event_carries_the_sessions_pet(plugin: Path, sock: Path) -> None:
    async def scenario() -> list[Message]:
        notifier = ScriptedNotifier(*[None] * 6)
        async with running(talking(plugin, ScriptedHost(None, None), notifier), sock):
            await opened(sock)
            watcher = await subscribed(sock)
            hook = await Client.connect(sock)
            await hook.send(tool("make"))
            seen = await until_event(watcher, "approving")
            await ask(sock, {"cmd": "transcript", "text": "confirmo"})
            assert (await hook.receive())["allowed"] is True
            seen += await until_event(watcher, "allowed")
            _ = await ask(sock, {"cmd": "transcript", "text": "revisa los logs"})
            seen += await until_event(watcher, "turned")
            request: Message = {"cmd": "turn_answered", "session": ID, "answer": "Hecho."}
            _ = await ask(sock, request)
            seen += await until_event(watcher, "answered")
            for client in (hook, watcher):
                await client.close()
            return seen

    seen = asyncio.run(scenario())
    pets = {m["event"]: m.get("pet") for m in seen if m["event"] != "sessions"}
    assert {name: pets.get(name) for name in ("approving", "allowed", "turned", "answered")} == {
        "approving": "🐳",
        "allowed": "🐳",
        "turned": "🐳",
        "answered": "🐳",
    }


def test_a_session_in_auto_mode_is_listed_so(plugin: Path, sock: Path) -> None:
    async def scenario() -> Message:
        host = ScriptedHost(None, None)
        notifier = ScriptedNotifier(*[None] * 4)
        async with running(talking(plugin, host, notifier), sock):
            await opened(sock)
            held = await ask(sock, {"cmd": "transcript", "text": "activa el modo auto"})
            assert held["outcome"] == "pending", held
            done = await ask(sock, {"cmd": "confirm"})
            assert done["outcome"] == "handled", done
            return await ask(sock, {"cmd": "status"})

    status = asyncio.run(scenario())
    one = {"id": ID, "name": "sesión 1", "pet": "🐳", "auto": True, "state": "idle"}
    assert status["sessions"] == [{**one, "focused": True}]


def test_a_withdrawn_tool_call_is_denied_with_its_sessions_pet(plugin: Path, sock: Path) -> None:
    async def scenario() -> Message:
        notifier = ScriptedNotifier(*[None] * 4)
        async with running(talking(plugin, ScriptedHost(None), notifier), sock):
            await opened(sock)
            watcher = await subscribed(sock)
            hook = await Client.connect(sock)
            await hook.send(tool("make"))
            _ = await until_event(watcher, "approving")
            _ = await ask(sock, {"cmd": "cancel"})
            assert (await hook.receive())["allowed"] is False
            denied = (await until_event(watcher, "denied"))[-1]
            for client in (hook, watcher):
                await client.close()
            return denied

    assert asyncio.run(scenario())["pet"] == "🐳"


class HeldAnswers:
    """Summarizes once let go, as a slow agent model would; a second question fails."""

    def __init__(self, summary: str) -> None:
        self.asked: threading.Event = threading.Event()
        self.go: threading.Event = threading.Event()
        self._summary: str = summary

    def answer(self, question: str, language: Language) -> Answer | Failure:
        if self.asked.is_set():
            pytest.fail(f"unexpected question {question!r} in {language}")
        self.asked.set()
        _ = self.go.wait(5)
        return Answer(self._summary, Trust.LOCAL)

    def explain(
        self, question: str, language: Language, earlier: Exchange | None = None
    ) -> Answer | Failure:
        pytest.fail(f"unexpected long question {question!r} in {language}: {earlier}")

    def about(self, question: str, language: Language) -> Answer | Failure:
        pytest.fail(f"unexpected question about the selection {question!r} in {language}")


def test_an_answer_is_said_as_its_session_stands_once_summarized(plugin: Path, sock: Path) -> None:
    """Focused while its answer was summarized, a session has it said, not kept unheard;
    and a turn sent meanwhile keeps it working."""
    held = HeldAnswers("Hecho.")

    async def scenario() -> tuple[Message, Message, Message]:
        notifier = ScriptedNotifier(*[None] * 8)
        build = talking(plugin, ScriptedHost(None, None), notifier)
        async with running(lambda: replace(build(), answers=held), sock):
            await opened(sock)
            await left(sock)
            watcher = await subscribed(sock)
            hook = await Client.connect(sock)
            await hook.send({"cmd": "turn_answered", "session": ID, "answer": "Hecho. Todo."})
            assert await asyncio.to_thread(held.asked.wait, 5)
            focused = await ask(sock, {"cmd": "session_focus", "session": ID})
            assert focused["outcome"] == "handled", focused
            turned = await ask(sock, {"cmd": "transcript", "text": "revisa los logs"})
            assert turned["outcome"] == "turned", turned
            held.go.set()
            reply = await hook.receive()
            answered = (await until_event(watcher, "answered"))[-1]
            status = await ask(sock, {"cmd": "status"})
            for client in (hook, watcher):
                await client.close()
            return reply, answered, status

    reply, answered, status = asyncio.run(scenario())
    assert reply == {"ok": True, "said": "Hecho."}
    assert (answered["current"], answered["background"]) == (True, False)
    one = {"id": ID, "name": "sesión 1", "pet": "🐳", "auto": False, "state": "working"}
    assert status["sessions"] == [{**one, "focused": True}]


def test_a_call_whose_hook_gave_up_is_denied_and_the_next_asked(plugin: Path, sock: Path) -> None:
    """Claude Code has applied the hook's deny: the call can no longer be confirmed."""

    async def scenario() -> list[Message]:
        notifier = ScriptedNotifier(*[None] * 6)
        async with running(talking(plugin, ScriptedHost(None), notifier), sock):
            await opened(sock)
            watcher = await subscribed(sock)
            first, second = await Client.connect(sock), await Client.connect(sock)
            await first.send(tool("rm -rf build"))
            _ = await until_event(watcher, "approving")
            await second.send(tool("make", call="call-2"))
            _ = await until_event(watcher, "sessions")
            await first.close()
            seen = await until_event(watcher, "denied")
            seen += await until_event(watcher, "approving")
            confirmed = await ask(sock, {"cmd": "transcript", "text": "confirmo"})
            assert confirmed["outcome"] == "allowed", confirmed
            assert (await second.receive())["allowed"] is True
            for client in (second, watcher):
                await client.close()
            return seen

    seen = asyncio.run(scenario())
    assert seen[-1]["detail"] == "make"
