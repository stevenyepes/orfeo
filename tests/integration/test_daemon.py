"""The daemon over a real Unix socket (D-046). Commands and toasts are fakes."""

import asyncio
import signal
import socket
import stat
import subprocess
import sys
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import TypeAdapter
from typer.testing import CliRunner

from orfeo.adapters.ipc.protocol import MAX_LINE
from orfeo.adapters.ipc.server import Events, SocketUnavailableError, bind_socket, socket_path
from orfeo.application.ports import Failure
from orfeo.domain.apps import Window
from orfeo.domain.feedback import Earcon
from orfeo.domain.history import HistoryEntry, Outcome
from orfeo.domain.language import Language
from orfeo.domain.media import PlayerFault
from orfeo.entrypoints import cli
from orfeo.entrypoints.daemon import Daemon
from tests.fakes import (
    FixedWindows,
    MemoryHistory,
    RecordingPlayer,
    ScriptedNotifier,
    ScriptedRunner,
)
from tests.integration.daemon_harness import (
    MESSAGES,
    Client,
    Message,
    ask,
    events_named,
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


def build(
    plugin: Path,
    *,
    runs: Sequence[Failure | None] = (),
    toasts: Sequence[Failure | None] = (),
    history: MemoryHistory | None = None,
    window: float = 5.0,
):
    return factory(
        plugin,
        runner=ScriptedRunner(*runs),
        notifier=ScriptedNotifier(*toasts),
        history=history or MemoryHistory(),
        window=timedelta(seconds=window),
    )


# --- request / response -------------------------------------------------------------


def test_a_transcript_gets_one_response_line_and_one_history_entry(
    plugin: Path, sock: Path
) -> None:
    history = MemoryHistory()

    async def scenario() -> list[Message]:
        async with running(build(plugin, runs=[None], history=history), sock):
            client = await Client.connect(sock)
            answers = [
                await client.ask({"id": 7, "cmd": "transcript", "text": "esto es un dictado"}),
                await client.ask({"id": "g", "cmd": "transcript", "text": "test probe green"}),
            ]
            await client.close()
            return answers

    assert asyncio.run(scenario()) == [
        {"id": 7, "ok": True, "outcome": "no_match"},
        {"id": "g", "ok": True, "outcome": "ran", "intent": "probe_green", "argv": ["true"]},
    ]
    assert [(e.text, e.outcome) for e in history.entries] == [
        ("esto es un dictado", "no_match"),
        ("test probe green", "ran"),
    ]


def test_a_translation_without_audio_says_typing_is_not_ready(plugin: Path, sock: Path) -> None:
    history = MemoryHistory()

    async def scenario() -> Message:
        async with running(build(plugin, history=history), sock):
            text = "traduce al inglés buenas noches"
            return await ask(sock, {"cmd": "transcript", "text": text})

    assert asyncio.run(scenario()) == {
        "ok": True,
        "outcome": "failed",
        "intent": "translate_type",
        "detail": "typing goes where dictation goes, and audio is not ready",
    }
    assert [(e.text, e.slots) for e in history.entries] == [("traduce al inglés …", {"lang": "en"})]


def test_a_player_refusal_is_shown_in_words_and_recorded_raw(plugin: Path, sock: Path) -> None:
    history = MemoryHistory()
    raw = "playerctl: exit status 1: No player could handle this command"

    async def scenario() -> Message:
        refused = Failure(raw, PlayerFault.REFUSED)
        async with running(build(plugin, runs=[refused], history=history), sock):
            return await ask(sock, {"cmd": "transcript", "text": "siguiente canción"})

    assert asyncio.run(scenario()) == {
        "ok": True,
        "outcome": "failed",
        "intent": "next",
        "detail": "El reproductor no puede pasar a la siguiente.",
    }
    assert [e.detail for e in history.entries] == [raw]


@pytest.mark.parametrize(
    ("line", "error"),
    [
        (b"{not json\n", "not JSON"),
        (b"[1, 2]\n", "a request must be a JSON object"),
        (b'{"id": 3, "cmd": "launch"}\n', "does not match any of the expected tags"),
        (b'{"cmd": "transcript"}\n', "transcript.text: Field required"),
        (b'{"cmd": "transcript", "text": 5}\n', "transcript.text: Input should be a valid string"),
        (
            b'{"cmd": "transcript", "text": "x", "button": "yes"}\n',
            "transcript.button: Input should be a valid boolean",
        ),
        (
            b'{"cmd": "transcript", "text": "x", "button": 1}\n',
            "transcript.button: Input should be a valid boolean",
        ),
        (b'{"cmd": "status", "shell": "rm"}\n', "status.shell: Extra inputs are not permitted"),
        (b'{"cmd": "history", "limit": 0}\n', "history.limit: Input should be greater"),
    ],
)
def test_a_bad_request_gets_an_error_and_the_connection_carries_on(
    plugin: Path, sock: Path, line: bytes, error: str
) -> None:
    async def scenario() -> tuple[Message, Message]:
        async with running(build(plugin), sock):
            client = await Client.connect(sock)
            answer = await client.ask(line)
            after = await client.ask({"cmd": "status"})
            await client.close()
            return answer, after

    answer, after = asyncio.run(scenario())
    assert answer["ok"] is False
    assert error in str(answer["error"])
    assert after["ok"] is True


def test_a_bad_request_echoes_its_id_when_it_has_one(plugin: Path, sock: Path) -> None:
    async def scenario() -> Message:
        async with running(build(plugin), sock):
            return await ask(sock, b'{"id": "x1", "cmd": "launch"}\n')

    assert asyncio.run(scenario())["id"] == "x1"


def test_an_oversized_line_is_refused_and_hung_up_on(plugin: Path, sock: Path) -> None:
    async def scenario() -> tuple[Message, bytes, Message]:
        async with running(build(plugin), sock):
            client = await Client.connect(sock)
            text = "a" * MAX_LINE
            answer = await client.ask({"cmd": "transcript", "text": text})
            rest = await asyncio.wait_for(client.reader.read(), 5)
            await client.close()
            return answer, rest, await ask(sock, {"cmd": "status"})

    answer, rest, status = asyncio.run(scenario())
    assert answer == {"ok": False, "error": f"request line longer than {MAX_LINE} bytes"}
    assert rest == b""
    assert status["ok"] is True


def test_an_unexpected_error_answers_and_keeps_serving(
    plugin: Path, sock: Path, caplog: pytest.LogCaptureFixture
) -> None:
    class Exploding:
        def run(self, argv: Sequence[str]) -> Failure | None:
            raise RuntimeError(argv)

    builder = factory(
        plugin, runner=Exploding(), notifier=ScriptedNotifier(), history=MemoryHistory()
    )

    async def scenario() -> tuple[Message, Message]:
        async with running(builder, sock):
            failed = await ask(sock, {"cmd": "transcript", "text": "test probe green"})
            return failed, await ask(sock, {"cmd": "status"})

    failed, status = asyncio.run(scenario())
    assert failed == {"ok": False, "error": "internal error: RuntimeError"}
    assert status["ok"] is True
    assert "request transcript failed" in caplog.text


def test_status_history_and_nothing_to_confirm_or_cancel(plugin: Path, sock: Path) -> None:
    async def scenario() -> list[Message]:
        async with running(build(plugin, runs=[None]), sock):
            client = await Client.connect(sock)
            answers = [
                await client.ask({"cmd": "status"}),
                await client.ask({"cmd": "confirm"}),
                await client.ask({"cmd": "cancel"}),
                await client.ask({"cmd": "transcript", "text": "test probe green"}),
                await client.ask({"cmd": "history", "limit": 1}),
            ]
            await client.close()
            return answers

    status, confirm, cancel, _, history = asyncio.run(scenario())
    assert {k: status[k] for k in ("ok", "state", "pending", "undo")} == {
        "ok": True,
        "state": "idle",
        "pending": None,
        "undo": None,
    }
    assert isinstance(status["catalog"], int)
    assert status["catalog"] > 2
    assert confirm == {"ok": False, "error": "nothing to confirm"}
    assert cancel == {"ok": False, "error": "nothing to cancel"}
    (entry,) = MESSAGES.validate_python(history["entries"])
    assert (entry["text"], entry["outcome"]) == ("test probe green", "ran")


def test_history_entries_say_their_action_in_words(plugin: Path, sock: Path) -> None:
    async def scenario() -> Message:
        async with running(build(plugin, runs=[None]), sock):
            client = await Client.connect(sock)
            _ = await client.ask({"cmd": "transcript", "text": "sonda de prueba green"})
            _ = await client.ask({"cmd": "transcript", "text": "nada de nada"})
            history = await client.ask({"cmd": "history", "limit": 2})
            await client.close()
            return history

    missed, ran = MESSAGES.validate_python(asyncio.run(scenario())["entries"])
    assert ran["label"] == "sonda de prueba green"
    assert missed["outcome"] == "no_match"
    assert "label" not in missed


# --- repeating a named entry (D-146) ---------------------------------------------------


def test_a_repeat_request_repeats_an_older_entry_as_otra_vez_would(
    plugin: Path, sock: Path
) -> None:
    async def scenario() -> tuple[list[Message], list[Message]]:
        async with running(build(plugin, runs=[None, None, None]), sock):
            watcher = await Client.connect(sock)
            _ = await watcher.ask({"cmd": "subscribe"})
            client = await Client.connect(sock)
            _ = await client.ask({"cmd": "transcript", "text": "sonda de prueba green"})
            _ = await client.ask({"cmd": "transcript", "text": "sonda de prueba float"})
            _, green = MESSAGES.validate_python(
                (await client.ask({"cmd": "history", "limit": 2}))["entries"]
            )
            answers = [
                await client.ask({"cmd": "repeat", "at": green["at"]}),
                await client.ask({"cmd": "history", "limit": 1}),
                await client.ask({"cmd": "status"}),
            ]
            seen: list[Message] = []
            for _ in range(3):
                seen += await until_event(watcher, "ran")
            await client.close()
            await watcher.close()
            return answers, seen

    (repeated, history, status), seen = asyncio.run(scenario())
    assert repeated == {
        "ok": True,
        "outcome": "ran",
        "intent": "probe_green",
        "argv": ["true"],
        "via": "repeat",
    }
    (entry,) = MESSAGES.validate_python(history["entries"])
    assert (entry["intent"], entry["meta"], entry["detail"]) == (
        "repeat",
        "repeat",
        "repeat of probe_green",
    )
    assert entry["text"] == seen[-2]["text"]
    assert entry["repeatable"] is False
    # As after «otra vez»: green, which declares no undo, is now the newest action.
    assert status["undo"] is None
    assert events_named(seen[-2:]) == ["heard", "ran"]


def test_a_repeat_request_holds_an_older_red_entry_for_confirmation(
    plugin: Path, sock: Path
) -> None:
    earlier = datetime.now(UTC) - timedelta(minutes=5)
    history = MemoryHistory(
        HistoryEntry(
            at=earlier,
            text="sonda de prueba red",
            outcome=Outcome.RAN,
            intent_id="probe_red",
            language=Language.ES,
        )
    )

    async def scenario() -> list[Message]:
        async with running(build(plugin, runs=[None], toasts=[None], history=history), sock):
            client = await Client.connect(sock)
            answers = [
                await client.ask({"cmd": "transcript", "text": "sonda de prueba green"}),
                await client.ask({"cmd": "repeat", "at": earlier.isoformat()}),
                await client.ask({"cmd": "status"}),
            ]
            await client.close()
            return answers

    _, held, status = asyncio.run(scenario())
    assert (held["ok"], held["outcome"], held["intent"]) == (True, "pending", "probe_red")
    assert status["state"] == "pending"
    assert (history.entries[-1].intent_id, history.entries[-1].outcome) == (
        "repeat",
        Outcome.PENDING,
    )


@pytest.mark.parametrize(
    ("at", "error"),
    [
        ("2020-01-01T00:00:00+00:00", "no history entry at 2020-01-01T00:00:00+00:00"),
        ("2020-01-01T00:00:00", "repeat.at: Input should have timezone info"),
        ("ayer", "repeat.at: Input should be a valid datetime"),
    ],
)
def test_a_repeat_request_naming_no_entry_is_an_error(
    plugin: Path, sock: Path, at: str, error: str
) -> None:
    history = MemoryHistory()

    async def scenario() -> Message:
        async with running(build(plugin, history=history), sock):
            return await ask(sock, {"cmd": "repeat", "at": at})

    answer = asyncio.run(scenario())
    assert answer["ok"] is False
    assert error in str(answer["error"])
    assert history.entries == []


# --- confirmation over the socket ----------------------------------------------------


def test_red_waits_for_yes_and_subscribers_see_it_through(plugin: Path, sock: Path) -> None:
    async def scenario() -> tuple[list[Message], list[Message]]:
        async with running(build(plugin, runs=[None], toasts=[None, None]), sock):
            watcher = await Client.connect(sock)
            assert await watcher.ask({"cmd": "subscribe"}) == {"ok": True, "subscribed": True}
            client = await Client.connect(sock)
            answers = [
                await client.ask({"cmd": "transcript", "text": "sonda de prueba red"}),
                await client.ask({"cmd": "status"}),
                await client.ask({"cmd": "transcript", "text": "sí"}),
            ]
            seen = await until_event(watcher, "confirmed")
            await client.close()
            await watcher.close()
            # What is held reaches every subscriber too (D-216), as `inbox` events.
            return answers, [event for event in seen if event["event"] != "inbox"]

    (pending, status, ran), seen = asyncio.run(scenario())
    assert pending == {
        "ok": True,
        "outcome": "pending",
        "intent": "probe_red",
        "detail": "probe_red: true",
        "lang": "es",
        "seconds_left": pytest.approx(5.0, abs=1.0),
    }
    # The event alone adds what a UI's card shows (D-139): the action in words and argv.
    assert seen[1] == {
        "event": "pending",
        "outcome": "pending",
        "intent": "probe_red",
        "detail": "probe_red: true",
        "lang": "es",
        "seconds_left": pytest.approx(5.0, abs=1.0),
        "label": "sonda de prueba red",
        "argv": ["true"],
        "detail_is_argv": True,
    }
    assert seen[3] == {
        "event": "confirmed",
        "outcome": "ran",
        "intent": "probe_red",
        "argv": ["true"],
        "via": "confirm",
        "label": "sonda de prueba red",
        "lang": "es",
    }
    assert status["state"] == "pending"
    assert status["pending"] == {
        "intent": "probe_red",
        "action": "probe_red: true",
        "lang": "es",
        "seconds_left": pytest.approx(5.0, abs=1.0),
    }
    assert ran == {
        "ok": True,
        "outcome": "ran",
        "intent": "probe_red",
        "argv": ["true"],
        "via": "confirm",
    }
    assert events_named(seen) == ["heard", "pending", "heard", "confirmed"]


def test_app_kill_asks_saying_which_processes_and_kills_only_those(
    plugin: Path, sock: Path
) -> None:
    """The fake runner stands in for hyprctl: nothing is killed."""
    windows = FixedWindows(
        [
            Window(window_class="firefox", address="0xa1", pid=4100),
            Window(window_class="kitty", address="0xb2", pid=4200),
            Window(window_class="firefox", address="0xa3", pid=4100),
        ]
    )
    runner = ScriptedRunner(None)
    build_ = factory(
        plugin,
        runner=runner,
        notifier=ScriptedNotifier(None, None),
        history=MemoryHistory(),
        windows=windows,
    )

    async def scenario() -> list[Message]:
        async with running(build_, sock):
            client = await Client.connect(sock)
            answers = [
                await client.ask({"cmd": "transcript", "text": "kill firefox"}),
                await client.ask({"cmd": "status"}),
            ]
            assert runner.calls == []
            answers.append(await client.ask({"cmd": "transcript", "text": "confirm"}))
            await client.close()
            return answers

    pending, status, ran = asyncio.run(scenario())
    said = (
        "app_kill: Firefox: kills 1 process (pid 4100) with 2 windows, without waiting: "
        + "unsaved work is lost"
    )
    assert (pending["outcome"], pending["detail"]) == ("pending", said)
    assert status["pending"] == {
        "intent": "app_kill",
        "action": said,
        "lang": "en",
        "seconds_left": pytest.approx(5.0, abs=1.0),
    }
    kill = ["hyprctl", "dispatch", 'hl.dsp.window.kill({ window = "address:0xa1" })']
    assert (ran["outcome"], ran["argv"], ran["via"]) == ("ran", kill, "confirm")
    assert runner.calls == [tuple(kill)]


def test_confirm_and_cancel_commands_settle_a_pending_match(plugin: Path, sock: Path) -> None:
    async def scenario() -> list[Message]:
        async with running(build(plugin, runs=[None], toasts=[None, None, None, None]), sock):
            client = await Client.connect(sock)
            answers = [
                await client.ask({"cmd": "transcript", "text": "test probe red"}),
                await client.ask({"cmd": "cancel"}),
                await client.ask({"cmd": "transcript", "text": "test probe red"}),
                await client.ask({"cmd": "confirm"}),
            ]
            await client.close()
            return answers

    _, cancelled, _, confirmed = asyncio.run(scenario())
    assert cancelled == {"ok": True, "outcome": "cancelled", "intent": "probe_red"}
    assert confirmed == {"ok": True, "outcome": "ran", "intent": "probe_red", "argv": ["true"]}


def test_no_cancels_and_undo_undoes_with_their_own_events(plugin: Path, sock: Path) -> None:
    async def scenario() -> tuple[list[Message], list[Message]]:
        async with running(build(plugin, runs=[None, None], toasts=[None, None, None]), sock):
            watcher = await Client.connect(sock)
            await watcher.ask({"cmd": "subscribe"})
            client = await Client.connect(sock)
            answers = [
                await client.ask({"cmd": "transcript", "text": text})
                for text in ("test probe red", "no", "test probe float", "undo")
            ]
            seen = await until_event(watcher, "undone")
            await client.close()
            await watcher.close()
            return answers, seen

    (_, no, _, undone), seen = asyncio.run(scenario())
    assert no == {
        "ok": True,
        "outcome": "handled",
        "intent": "cancel",
        "detail": "cancelled probe_red",
    }
    assert undone == {
        "ok": True,
        "outcome": "ran",
        "intent": "probe_float",
        "argv": ["true", "off"],
        "via": "undo",
    }
    assert [e["event"] for e in seen if e["event"] not in {"heard", "inbox"}] == [
        "pending",
        "cancelled",
        "ran",
        "undone",
    ]
    # «deshaz» would undo the float just turned on, and nothing once it has (D-139).
    floated = next(e for e in seen if e["event"] == "ran")
    assert (floated["undo"], floated["label"]) == (True, "test probe float")
    assert "undo" not in seen[-1]


def test_a_pending_match_expires_on_its_own(plugin: Path, sock: Path) -> None:
    async def scenario() -> tuple[list[Message], Message]:
        async with running(build(plugin, toasts=[None, None], window=0.2), sock):
            watcher = await Client.connect(sock)
            await watcher.ask({"cmd": "subscribe"})
            await ask(sock, {"cmd": "transcript", "text": "test probe red"})
            seen = await until_event(watcher, "expired")
            status = await ask(sock, {"cmd": "status"})
            await watcher.close()
            return seen, status

    seen, status = asyncio.run(scenario())
    assert seen[-1] == {"event": "expired", "outcome": "expired", "intent": "probe_red"}
    assert status["state"] == "idle"


# --- feedback: UI presence, help, earcons (D-055) -------------------------------------


async def until_unwatched(daemon: Daemon) -> None:
    for _ in range(200):
        if not daemon.presence.watched:
            return
        await asyncio.sleep(0.01)
    pytest.fail("the UI never left")


def test_a_ui_subscriber_silences_toasts_until_it_hangs_up(plugin: Path, sock: Path) -> None:
    notifier = ScriptedNotifier(None, None)
    build_ = factory(plugin, runner=ScriptedRunner(), notifier=notifier, history=MemoryHistory())

    async def scenario() -> tuple[list[Message], list[Message], list[Message]]:
        async with running(build_, sock) as daemon:
            ui = await Client.connect(sock)
            assert await ui.ask({"cmd": "subscribe", "ui": True}) == {
                "ok": True,
                "subscribed": True,
            }
            plain = await Client.connect(sock)
            await plain.ask({"cmd": "subscribe", "ui": False})
            quiet = [
                await ask(sock, {"cmd": "transcript", "text": "sonda de prueba red"}),
                await ask(sock, {"cmd": "cancel"}),
            ]
            seen = [m for m in await until_event(ui, "cancelled") if m["event"] != "inbox"]
            await ui.close()
            await until_unwatched(daemon)
            loud = [
                await ask(sock, {"cmd": "transcript", "text": "test probe red"}),
                await ask(sock, {"cmd": "cancel"}),
            ]
            await plain.close()
            return quiet, seen, loud

    quiet, seen, loud = asyncio.run(scenario())
    assert all("warning" not in answer for answer in quiet + loud)
    assert seen[1] == {
        "event": "pending",
        "outcome": "pending",
        "intent": "probe_red",
        "detail": "probe_red: true",
        "lang": "es",
        "seconds_left": pytest.approx(5.0, abs=1.0),
        "label": "sonda de prueba red",
        "argv": ["true"],
        "detail_is_argv": True,
    }
    assert seen[2] == {"event": "cancelled", "outcome": "cancelled", "intent": "probe_red"}
    assert [summary for summary, _ in notifier.calls] == ["Confirm?", "Orfeo"]
    assert loud[0]["lang"] == "en"


def test_a_reloaded_executor_stays_quiet_while_a_ui_watches(plugin: Path, sock: Path) -> None:
    notifier = ScriptedNotifier(None)
    build_ = factory(plugin, runner=ScriptedRunner(), notifier=notifier, history=MemoryHistory())

    async def scenario() -> list[Message]:
        async with running(build_, sock):
            ui = await Client.connect(sock)
            await ui.ask({"cmd": "subscribe", "ui": True})
            reloaded = await ask(sock, {"cmd": "reload"})
            help_ = await ask(sock, {"cmd": "transcript", "text": "what can I say"})
            seen = await until_event(ui, "handled")
            await ui.close()
            return [reloaded, help_, seen[-1]]

    reloaded, help_, event = asyncio.run(scenario())
    assert reloaded["ok"] is True
    assert help_ == {
        "ok": True,
        "outcome": "handled",
        "intent": "help",
        "detail": "showed the en cheat sheet",
        "lang": "en",
    }
    assert event == {"event": "handled", **{k: v for k, v in help_.items() if k != "ok"}}
    assert notifier.calls == []


def test_help_lists_what_can_be_said_in_one_language(plugin: Path, sock: Path) -> None:
    async def scenario() -> list[Message]:
        async with running(build(plugin), sock):
            return [
                await ask(sock, {"cmd": "help"}),
                await ask(sock, {"id": 2, "cmd": "help", "lang": "en"}),
                await ask(sock, {"cmd": "help", "lang": "fr"}),
            ]

    es, en, fr = asyncio.run(scenario())
    assert es["ok"] is True
    assert es["lang"] == "es"
    intents = MESSAGES.validate_python(es["intents"])
    ids = [str(i["id"]) for i in intents]
    assert ids == sorted(ids)
    assert {"id": "probe_red", "risk": "red", "phrases": ["sonda de prueba red"]} in intents
    assert {"workspace_go", "help", "window_move_ws"} <= set(ids)
    assert all(i["phrases"] for i in intents)
    assert (en["id"], en["lang"]) == (2, "en")
    en_intents = MESSAGES.validate_python(en["intents"])
    assert {"id": "probe_red", "risk": "red", "phrases": ["test probe red"]} in en_intents
    assert fr["ok"] is False
    assert "help.lang" in str(fr["error"])


def test_events_play_their_earcons(plugin: Path, sock: Path) -> None:
    player = RecordingPlayer()

    async def scenario() -> None:
        async with running(build(plugin, runs=[None], toasts=[None, None]), sock, sounds=player):
            for text in ("test probe green", "nada de nada", "test probe red", "no"):
                _ = await ask(sock, {"cmd": "transcript", "text": text})
            _ = await ask(sock, {"cmd": "reload"})

    asyncio.run(scenario())
    assert player.played == [Earcon.SUCCESS, Earcon.TROUBLE, Earcon.QUESTION, Earcon.DROP]


# --- subscribers ---------------------------------------------------------------------


def test_a_slow_subscriber_is_cut_off_without_holding_up_anyone(plugin: Path, sock: Path) -> None:
    events = Events(backlog=2)
    rounds = 20
    text = "x" * 60_000

    async def scenario() -> tuple[list[Message], int]:
        async with running(build(plugin), sock, events):
            # A plain socket that is never read: the kernel buffers fill, then the queue.
            slow = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            slow.connect(str(sock))
            slow.sendall(b'{"cmd": "subscribe"}\n')
            fast = await Client.connect(sock)
            await fast.ask({"cmd": "subscribe"})
            received: list[Message] = []

            async def keep_up() -> None:
                while len(received) < 2 * rounds:
                    received.append(await fast.receive())

            reading = asyncio.create_task(keep_up())
            client = await Client.connect(sock)
            for _ in range(rounds):
                assert (await client.ask({"cmd": "transcript", "text": text}))["ok"] is True
            await asyncio.wait_for(reading, 5)
            subscribers = len(events)
            for each in (client, fast):
                await each.close()
            slow.close()
            return received, subscribers

    received, subscribers = asyncio.run(scenario())
    assert events_named(received) == ["heard", "no_match"] * rounds
    assert subscribers == 1


def test_a_subscriber_that_hangs_up_is_forgotten(plugin: Path, sock: Path) -> None:
    events = Events()

    async def scenario() -> list[int]:
        async with running(build(plugin), sock, events):
            watcher = await Client.connect(sock)
            await watcher.ask({"cmd": "subscribe"})
            counts = [len(events)]
            await watcher.close()
            await ask(sock, {"cmd": "transcript", "text": "bla"})
            await asyncio.sleep(0.05)
            counts.append(len(events))
            return counts

    assert asyncio.run(scenario()) == [1, 0]


# --- reload --------------------------------------------------------------------------


def test_reload_keeps_the_old_catalog_when_the_new_one_has_problems(
    plugin: Path, sock: Path
) -> None:
    async def scenario() -> list[Message]:
        async with running(build(plugin, runs=[None, None]), sock):
            (plugin / "probe_blue.yaml").write_text("id: [unclosed\n", encoding="utf-8")
            broken = await ask(sock, {"cmd": "reload"})
            still = await ask(sock, {"cmd": "transcript", "text": "test probe green"})
            write_plugin(plugin, {"probe_blue": ("green", "run: ['true']")})
            fixed = await ask(sock, {"cmd": "reload"})
            new = await ask(sock, {"cmd": "transcript", "text": "test probe blue"})
            return [broken, still, fixed, new]

    broken, still, fixed, new = asyncio.run(scenario())
    assert broken["ok"] is False
    assert broken["error"] == "the catalog has problems; keeping the one already loaded"
    problems = TypeAdapter(list[str]).validate_python(broken["problems"])
    assert any("probe_blue.yaml" in p for p in problems)
    assert still["outcome"] == "ran"
    assert fixed["ok"] is True
    assert new["intent"] == "probe_blue"


# --- the socket file -----------------------------------------------------------------


def modes(sock: Path) -> tuple[int, int]:
    return stat.S_IMODE(sock.parent.stat().st_mode), stat.S_IMODE(sock.stat().st_mode)


def test_the_socket_is_private(plugin: Path, sock: Path) -> None:
    sock.parent.mkdir(mode=0o755)
    sock.parent.chmod(0o755)

    async def scenario() -> tuple[int, int]:
        async with running(build(plugin), sock):
            return modes(sock)

    assert asyncio.run(scenario()) == (0o700, 0o600)


def test_a_stale_socket_is_replaced_and_removed_on_stop(plugin: Path, sock: Path) -> None:
    sock.parent.mkdir(mode=0o700)
    stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    stale.bind(str(sock))
    stale.close()
    assert sock.exists()

    async def scenario() -> Message:
        async with running(build(plugin), sock):
            return await ask(sock, {"cmd": "status"})

    assert asyncio.run(scenario())["ok"] is True
    assert not sock.exists()


def test_a_second_daemon_refuses_to_start(plugin: Path, sock: Path) -> None:
    async def scenario() -> Message:
        async with running(build(plugin), sock):
            with pytest.raises(SocketUnavailableError, match="already listening"):
                bind_socket(sock)
            return await ask(sock, {"cmd": "status"})

    assert asyncio.run(scenario())["ok"] is True


def test_something_else_at_the_socket_path_is_left_alone(sock: Path) -> None:
    sock.parent.mkdir(mode=0o700)
    sock.write_text("mine", encoding="utf-8")
    with pytest.raises(SocketUnavailableError, match="is not a socket"):
        bind_socket(sock)
    assert sock.read_text(encoding="utf-8") == "mine"


@pytest.mark.parametrize(
    ("environ", "error"),
    [({}, "XDG_RUNTIME_DIR is not set"), ({"XDG_RUNTIME_DIR": "run"}, "not an absolute path")],
)
def test_no_usable_runtime_dir_means_no_socket(environ: dict[str, str], error: str) -> None:
    with pytest.raises(SocketUnavailableError, match=error):
        socket_path(environ)


def test_orfeo_daemon_without_a_runtime_dir_exits_one(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("XDG_RUNTIME_DIR")
    result = CliRunner().invoke(cli.app, ["daemon"])
    assert (result.exit_code, result.stderr) == (
        1,
        "orfeo daemon: XDG_RUNTIME_DIR is not set\n",
    )


def test_orfeo_daemon_with_a_bad_catalog_exits_one(tmp_path: Path) -> None:
    (tmp_path / "broken.yaml").write_text("id: [unclosed\n", encoding="utf-8")
    result = CliRunner().invoke(cli.app, ["daemon", "--plugin", str(tmp_path)])
    assert result.exit_code == 1
    assert "unreadable" in result.stderr


def test_sigterm_stops_the_daemon_cleanly(plugin: Path, sock: Path, private_state: Path) -> None:
    """The real `orfeo daemon` process. Nothing it is sent runs a command or a toast."""
    orfeo = Path(sys.executable).with_name("orfeo")
    environ = {
        "HOME": str(private_state),
        "PATH": "/nonexistent",
        "XDG_RUNTIME_DIR": str(sock.parent.parent),
        "XDG_STATE_HOME": str(private_state),
        "XDG_DATA_HOME": str(private_state),
        "XDG_DATA_DIRS": str(private_state),
    }
    daemon = subprocess.Popen(  # noqa: S603 - our own console script
        [str(orfeo), "daemon", "--plugin", str(plugin)],
        env=environ,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    try:

        async def scenario() -> Message:
            for _ in range(100):
                if await asyncio.to_thread(sock.exists):
                    break
                await asyncio.sleep(0.05)
            return await ask(sock, {"cmd": "transcript", "text": "un dictado cualquiera"})

        assert asyncio.run(scenario()) == {"ok": True, "outcome": "no_match"}
        daemon.send_signal(signal.SIGTERM)
        assert daemon.wait(timeout=5) == 0
    finally:
        if daemon.poll() is None:
            daemon.kill()
        _, stderr = daemon.communicate()
    assert not sock.exists()
    assert b"un dictado" not in stderr
    assert list(sock.parent.iterdir()) == []


DEMO = Path(__file__).resolve().parents[2] / "contrib" / "demo-plugin"


def test_the_demo_red_intent_loads_only_as_a_plugin() -> None:
    builtin = CliRunner().invoke(cli.app, ["match", "prueba roja"])
    assert builtin.exit_code == 2
    demo = CliRunner().invoke(cli.app, ["match", "prueba roja", "--plugin", str(DEMO)])
    assert demo.exit_code == 0
    assert demo.stdout.splitlines() == [
        "intent  red_test [red] (es)",
        "layer   template",
        "argv    ['notify-send', '--app-name=Orfeo', '--', 'Orfeo', 'Red test confirmed']",
    ]
