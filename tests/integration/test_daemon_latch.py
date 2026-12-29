"""Latched dictation over the real socket (D-064). The microphone, models, keyboard,
clipboard, commands and toasts are fakes."""

import asyncio
import threading
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import pytest
from typer.testing import CliRunner

from orfeo.adapters.ipc.protocol import Json, PttCancelRequest
from orfeo.application.execute import Executor
from orfeo.application.listen import Speech
from orfeo.application.ports import Failure
from orfeo.domain.audio import Span
from orfeo.domain.dictation import Key
from orfeo.domain.feedback import Earcon
from orfeo.entrypoints import cli
from tests.fakes import (
    Exact,
    LoudDetector,
    MemoryHistory,
    PushSource,
    RecordingPlayer,
    ScriptedClipboard,
    ScriptedNotifier,
    ScriptedRunner,
    ScriptedTranscriber,
    ScriptedTyper,
    silence,
    word,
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

HOLA, ADIOS, NEW_LINE, END, GREEN = (word(n, 0.4) for n in (1, 2, 3, 4, 5))
START, SEND = (word(n, 0.4) for n in (7, 8))
TEXTS: Mapping[bytes, str | Failure] = {
    START: "Comienza el dictado.",
    SEND: "Envía.",
    HOLA: "Hola.",
    ADIOS: "Adiós.",
    NEW_LINE: "Nueva línea.",
    END: "Fin del dictado.",
    GREEN: "Test probe green.",
}
PAUSE = silence(0.8)
"""Longer than the 0.7 s that ends a segment."""


@pytest.fixture
def sock(private_runtime: Path) -> Path:
    return private_runtime / "orfeo" / "orfeo.sock"


@pytest.fixture
def plugin(tmp_path: Path) -> Path:
    return write_plugin(tmp_path)


class Rig:
    def __init__(self, *, typed: Sequence[Failure | None] = ()) -> None:
        self.source: PushSource = PushSource()
        self.detector: LoudDetector = LoudDetector()
        self.transcriber: ScriptedTranscriber = ScriptedTranscriber(TEXTS)
        self.typer: ScriptedTyper = ScriptedTyper(*typed)

    def speech(self) -> Speech:
        return Speech(
            source=self.source,
            detector=self.detector,
            transcriber=self.transcriber,
            typer=self.typer,
            clipboard=ScriptedClipboard(),
        )

    def speak(self, *audio: bytes) -> None:
        """Push audio as a microphone does: 0.1 s chunks."""
        pcm = b"".join(audio)
        for start in range(0, len(pcm), 3200):
            self.source.push(pcm[start : start + 3200])


def build(
    plugin: Path, *, runs: Sequence[Failure | None] = (), history: MemoryHistory | None = None
) -> Callable[[], Executor]:
    return factory(
        plugin,
        runner=ScriptedRunner(*runs),
        notifier=ScriptedNotifier(),
        history=history or MemoryHistory(),
    )


async def ready(sock: Path) -> None:
    for _ in range(200):
        if (await ask(sock, {"cmd": "status"}))["audio"] != "loading":
            return
        await asyncio.sleep(0.01)
    pytest.fail("audio never finished loading")


async def subscribed(sock: Path) -> Client:
    watcher = await Client.connect(sock)
    assert await watcher.ask({"cmd": "subscribe"}) == {"ok": True, "subscribed": True}
    return watcher


async def tap(client: Client, mode: str = "dictation") -> tuple[Message, Message]:
    return (
        await client.ask({"cmd": "ptt_down", "mode": mode}),
        await client.ask({"cmd": "ptt_up"}),
    )


async def until_events(watcher: Client, name: str, count: int) -> list[Message]:
    seen: list[Message] = []
    for _ in range(count):
        seen += await until_event(watcher, name)
    return seen


LATCHED = {"ok": True, "latched": True, "mode": "dictation", "idle_seconds": 8.0}


# --- latching and unlatching ------------------------------------------------------------


def test_a_double_tap_latches_and_every_sentence_is_typed_until_a_tap(
    plugin: Path, sock: Path
) -> None:
    rig, history, player = Rig(typed=[None, None, None]), MemoryHistory(), RecordingPlayer()

    async def scenario() -> tuple[list[Message], Message, list[Message]]:
        async with running(build(plugin, history=history), sock, speech=rig.speech, sounds=player):
            await ready(sock)
            watcher = await subscribed(sock)
            client = await Client.connect(sock)
            answers = [*await tap(client), *await tap(client)]
            status = await client.ask({"cmd": "status"})
            rig.speak(silence(0.3), HOLA, PAUSE, NEW_LINE, PAUSE, ADIOS, PAUSE)
            seen = await until_events(watcher, "typed", 3)
            answers += [*await tap(client)]
            seen += await until_event(watcher, "unlatched")
            answers.append(await client.ask({"cmd": "status"}))
            await client.close()
            await watcher.close()
            return answers, status, seen

    answers, status, seen = asyncio.run(scenario())
    assert answers[:6] == [
        {"ok": True, "audio": "listening", "mode": "dictation"},
        {"ok": True, "mode": "dictation", "tap": True},
        LATCHED,
        {"ok": True, "latched": True},
        {"ok": True, "latched": False},
        {"ok": True, "latched": False},
    ]
    assert (status["mode"], status["audio"]) == ("latched", "listening")
    assert (answers[6]["mode"], answers[6]["audio"]) == (None, "ready")
    assert events_named(seen) == [
        "listening",
        "tapped",
        "latched",
        *("transcribing", "transcribing", "transcribing", "typed", "typed", "typed"),
        "unlatched",
    ]
    assert seen[2] == {"event": "latched", "mode": "dictation", "idle_seconds": 8.0}
    assert seen[3] == {"event": "transcribing", "mode": "latched", "seconds": 0.7}
    assert seen[6] == {"event": "typed", "outcome": "typed", "text": "Hola.", "mode": "latched"}
    assert seen[-1] == {"event": "unlatched", "reason": "tap"}
    assert rig.typer.calls == ["Hola.", (Key.RETURN, 1), "Adiós."]
    assert len(rig.transcriber.heard) == 3  # the taps never were
    assert history.entries == []
    assert player.played == [Earcon.LISTEN, Earcon.LATCH, Earcon.UNLATCH]


def test_a_lone_dictation_tap_is_never_heard(plugin: Path, sock: Path) -> None:
    rig = Rig()

    async def scenario() -> list[Message]:
        async with running(build(plugin), sock, speech=rig.speech):
            await ready(sock)
            watcher = await subscribed(sock)
            client = await Client.connect(sock)
            _ = await client.ask({"cmd": "ptt_down", "mode": "dictation"})
            rig.speak(word(9, 0.2))  # a click: the transcriber would fail the test
            _ = await client.ask({"cmd": "ptt_up"})
            seen = await until_event(watcher, "tapped")
            rig.speak(silence(0.5))
            second = await tap(client)
            await client.close()
            await watcher.close()
            return [*seen, *second]

    seen = asyncio.run(scenario())
    assert seen[:2] == [
        {"event": "listening", "mode": "dictation"},
        {"event": "tapped", "mode": "dictation"},
    ]
    assert seen[2] == {"ok": True, "audio": "listening", "mode": "dictation"}
    assert seen[3] == {"ok": True, "mode": "dictation", "tap": True}
    assert rig.detector.calls == [silence(0.5)]  # only the warm-up


def test_a_tap_keeps_what_was_being_said_and_the_latch_request_toggles(
    plugin: Path, sock: Path
) -> None:
    rig = Rig(typed=[None])

    async def scenario() -> tuple[list[Message], list[Message]]:
        async with running(build(plugin), sock, speech=rig.speech):
            await ready(sock)
            watcher = await subscribed(sock)
            client = await Client.connect(sock)
            answers = [await client.ask({"cmd": "latch"})]
            answers.append(await client.ask({"cmd": "latch", "mode": "dictation"}))
            answers.append(await client.ask({"cmd": "latch"}))
            rig.speak(silence(0.5), HOLA)
            answers += [*await tap(client, "dictation")]
            seen = await until_event(watcher, "typed")
            await client.close()
            await watcher.close()
            return answers, seen

    answers, seen = asyncio.run(scenario())
    assert answers == [
        LATCHED,
        {"ok": True, "latched": False},
        LATCHED,
        {"ok": True, "latched": False},
        {"ok": True, "latched": False},
    ]
    assert events_named(seen) == [
        *("latched", "unlatched", "latched", "unlatched"),
        *("transcribing", "typed"),
    ]
    assert rig.typer.calls == ["Hola."]


def test_the_end_phrase_ends_the_latch_and_nothing_after_it_is_typed(
    plugin: Path, sock: Path
) -> None:
    rig = Rig(typed=[None])

    async def scenario() -> list[Message]:
        async with running(build(plugin), sock, speech=rig.speech):
            await ready(sock)
            watcher = await subscribed(sock)
            assert await ask(sock, {"cmd": "latch"}) == LATCHED
            rig.speak(silence(0.3), HOLA, PAUSE, END, PAUSE, ADIOS, PAUSE)
            seen = await until_event(watcher, "unlatched")
            seen += await until_event(watcher, "discarded")
            status = await ask(sock, {"cmd": "status"})
            await watcher.close()
            return [*seen, status]

    *seen, status = asyncio.run(scenario())
    assert events_named(seen) == [
        "latched",
        *("transcribing", "transcribing", "transcribing", "typed"),
        "unlatched",
        "discarded",
    ]
    assert seen[-2:] == [
        {"event": "unlatched", "reason": "phrase"},
        {"event": "discarded", "mode": "latched"},
    ]
    assert rig.typer.calls == ["Hola."]
    assert [pcm.strip(b"\0") for pcm in rig.transcriber.heard] == [HOLA, END]
    assert status["mode"] is None


def test_cancel_ends_the_latch_and_drops_what_was_not_typed(plugin: Path, sock: Path) -> None:
    gate = threading.Event()

    class Slow(ScriptedTranscriber):
        def transcribe(self, pcm: bytes) -> str | Failure:
            if pcm.strip(b"\0"):
                assert gate.wait(5)
            return super().transcribe(pcm)

    rig = Rig()
    rig.transcriber = Slow(TEXTS)

    async def scenario() -> tuple[Message, list[Message]]:
        async with running(build(plugin), sock, speech=rig.speech):
            await ready(sock)
            watcher = await subscribed(sock)
            client = await Client.connect(sock)
            _ = await client.ask({"cmd": "latch"})
            rig.speak(silence(0.3), HOLA, PAUSE, ADIOS, PAUSE, GREEN)
            seen = await until_events(watcher, "transcribing", 2)
            cancel = await client.ask({"cmd": "ptt_cancel"})
            gate.set()
            rig.speak(silence(0.5))
            # Clips are handled in order: once this one is, the ones before it are too.
            _ = await client.ask({"cmd": "ptt_down", "mode": "command"})
            rig.speak(silence(0.1))
            _ = await client.ask({"cmd": "ptt_up"})
            seen += await until_event(watcher, "silence")
            await client.close()
            await watcher.close()
            return cancel, seen

    cancel, seen = asyncio.run(scenario())
    assert cancel == {"ok": True, "discarded": 2}
    assert events_named(seen) == [
        *("latched", "transcribing", "transcribing", "unlatched", "discarded", "discarded"),
        *("listening", "transcribing", "silence"),
    ]
    assert seen[3] == {"event": "unlatched", "reason": "cancel"}
    assert seen[4] == {"event": "discarded", "mode": "latched"}
    assert len(rig.transcriber.heard) == 1  # the first was already being transcribed
    assert rig.typer.calls == []


def test_it_ends_by_itself_after_the_idle_wait(plugin: Path, sock: Path) -> None:
    rig = Rig()

    async def scenario() -> list[Message]:
        async with running(build(plugin), sock, speech=rig.speech):
            await ready(sock)
            watcher = await subscribed(sock)
            _ = await ask(sock, {"cmd": "latch"})
            rig.speak(silence(8.0))
            seen = await until_event(watcher, "unlatched")
            await watcher.close()
            return seen

    assert asyncio.run(scenario())[-1] == {"event": "unlatched", "reason": "idle"}


def test_a_command_press_ends_the_latch_and_only_it_runs_a_command(
    plugin: Path, sock: Path
) -> None:
    rig, history = Rig(typed=[None]), MemoryHistory()

    async def scenario() -> list[Message]:
        async with running(build(plugin, runs=[None], history=history), sock, speech=rig.speech):
            await ready(sock)
            watcher = await subscribed(sock)
            client = await Client.connect(sock)
            _ = await client.ask({"cmd": "latch"})
            rig.speak(silence(0.3), GREEN, PAUSE)
            seen = await until_event(watcher, "typed")
            down = await client.ask({"cmd": "ptt_down", "mode": "command"})
            rig.speak(GREEN)
            _ = await client.ask({"cmd": "ptt_up"})
            seen += await until_event(watcher, "ran")
            await client.close()
            await watcher.close()
            return [down, *seen]

    down, *seen = asyncio.run(scenario())
    assert down == {"ok": True, "audio": "listening", "mode": "command"}
    assert events_named(seen) == [
        *("latched", "transcribing", "typed"),
        *("unlatched", "listening", "transcribing", "heard", "ran"),
    ]
    assert seen[3] == {"event": "unlatched", "reason": "command"}
    assert rig.typer.calls == ["Test probe green."]
    assert [entry.text for entry in history.entries] == ["Test probe green."]


def test_latching_needs_audio_and_no_press_held(plugin: Path, sock: Path) -> None:
    rig = Rig()

    async def scenario() -> tuple[Message, Message]:
        async with running(build(plugin), sock):
            off = await ask(sock, {"cmd": "latch"})
        async with running(build(plugin), sock, speech=rig.speech):
            await ready(sock)
            client = await Client.connect(sock)
            _ = await client.ask({"cmd": "ptt_down", "mode": "command"})
            held = await client.ask({"cmd": "latch"})
            await client.close()
        return off, held

    off, held = asyncio.run(scenario())
    assert off == {"ok": False, "error": "audio is off"}
    assert held == {"ok": False, "error": "already listening (command)"}


def test_a_latch_that_breaks_ends_and_says_why(plugin: Path, sock: Path) -> None:
    class Broken(LoudDetector):
        def __init__(self) -> None:
            super().__init__()
            self.broken: bool = False

        def speech(self, pcm: bytes) -> Sequence[Span]:
            if self.broken:
                raise RuntimeError("VAD crashed")
            return super().speech(pcm)

    rig, broken = Rig(), Broken()
    rig.detector = broken

    async def scenario() -> list[Message]:
        async with running(build(plugin), sock, speech=rig.speech):
            await ready(sock)
            watcher = await subscribed(sock)
            _ = await ask(sock, {"cmd": "latch"})
            broken.broken = True
            rig.speak(silence(0.1))
            seen = await until_event(watcher, "error")
            seen.append(await ask(sock, {"cmd": "status"}))
            await watcher.close()
            return seen

    seen = asyncio.run(scenario())
    assert seen[1:3] == [
        {"event": "unlatched", "reason": "error"},
        {"event": "error", "mode": "latched", "detail": "RuntimeError: VAD crashed"},
    ]
    assert seen[3]["mode"] is None


def test_orfeo_latch_toggles_it(plugin: Path, sock: Path) -> None:
    rig = Rig()

    async def scenario() -> list[tuple[int, str]]:
        async with running(build(plugin), sock, speech=rig.speech):
            await ready(sock)
            results: list[tuple[int, str]] = []
            for _ in range(2):
                result = await asyncio.to_thread(CliRunner().invoke, cli.app, ["latch"])
                results.append((result.exit_code, result.stdout))
            return results

    assert asyncio.run(scenario()) == [
        (0, "dictating until a tap or 8.0 s without speech\n"),
        (0, "dictation unlatched\n"),
    ]


def test_orfeo_latch_without_a_daemon_says_so() -> None:
    result = CliRunner().invoke(cli.app, ["latch"])
    assert result.exit_code == 1
    assert "the daemon is not running" in result.stderr


def test_a_segment_cut_just_before_a_cancel_is_dropped_too(plugin: Path, sock: Path) -> None:
    rig = Rig()

    async def scenario() -> tuple[dict[str, Json], list[Message]]:
        async with running(build(plugin), sock, speech=rig.speech) as daemon:
            await ready(sock)
            watcher = await subscribed(sock)
            client = await Client.connect(sock)
            _ = await client.ask({"cmd": "latch"})
            # The segment reaches the loop only after the cancel, which runs at once.
            rig.speak(silence(0.3), HOLA, PAUSE)
            cancel = await daemon.handle(PttCancelRequest(cmd="ptt_cancel"))
            rig.speak(silence(0.5))
            _ = await client.ask({"cmd": "ptt_down", "mode": "command"})
            rig.speak(silence(0.1))
            _ = await client.ask({"cmd": "ptt_up"})
            seen = await until_event(watcher, "silence")
            await client.close()
            await watcher.close()
            return cancel, seen

    cancel, seen = asyncio.run(scenario())
    assert cancel == {"ok": True, "discarded": 0}
    assert events_named(seen) == ["latched", "unlatched", "listening", "transcribing", "silence"]
    assert rig.transcriber.heard == []


def test_a_microphone_that_fails_ends_the_latch(plugin: Path, sock: Path) -> None:
    rig = Rig()

    async def scenario() -> list[Message]:
        async with running(build(plugin), sock, speech=rig.speech):
            await ready(sock)
            watcher = await subscribed(sock)
            _ = await ask(sock, {"cmd": "latch"})
            rig.source.die(then=Failure("pw-record: exit status 1"))
            status = await ask(sock, {"cmd": "status"})
            seen = await until_event(watcher, "audio")
            await watcher.close()
            return [*seen, status]

    *seen, status = asyncio.run(scenario())
    assert events_named(seen) == ["latched", "unlatched", "audio"]
    assert seen[1] == {"event": "unlatched", "reason": "error"}
    assert (status["mode"], status["audio"]) == (None, "failed")


def test_a_segment_with_no_words_and_an_end_phrase_after_a_tap_type_nothing(
    plugin: Path, sock: Path
) -> None:
    gate = threading.Event()

    class Slow(ScriptedTranscriber):
        def transcribe(self, pcm: bytes) -> str | Failure:
            if pcm.strip(b"\0"):
                assert gate.wait(5)
            return super().transcribe(pcm)

    blank = word(6, 0.4)
    rig = Rig()
    rig.transcriber = Slow({**TEXTS, blank: " "})

    async def scenario() -> list[Message]:
        async with running(build(plugin), sock, speech=rig.speech):
            await ready(sock)
            watcher = await subscribed(sock)
            client = await Client.connect(sock)
            _ = await client.ask({"cmd": "latch"})
            rig.speak(silence(0.3), blank, PAUSE, END, PAUSE)
            seen = await until_events(watcher, "transcribing", 2)
            _ = await tap(client)
            gate.set()
            seen += await until_event(watcher, "discarded")
            await client.close()
            await watcher.close()
            return seen

    seen = asyncio.run(scenario())
    assert events_named(seen) == [
        *("latched", "transcribing", "transcribing", "unlatched", "silence", "discarded"),
    ]
    assert seen[4:] == [
        {"event": "silence", "mode": "latched"},
        {"event": "discarded", "mode": "latched"},
    ]
    assert rig.typer.calls == []


# --- latched by voice, sent by voice (D-104) --------------------------------------------


def test_a_command_press_latches_dictation_and_envia_sends_without_ending_it(
    plugin: Path, sock: Path
) -> None:
    rig, history = Rig(typed=[None, None]), MemoryHistory()

    async def scenario() -> tuple[list[Message], Message]:
        async with running(build(plugin, history=history), sock, speech=rig.speech):
            await ready(sock)
            watcher = await subscribed(sock)
            client = await Client.connect(sock)
            down = await client.ask({"cmd": "ptt_down", "mode": "command"})
            assert down["ok"]
            rig.speak(START)
            _ = await client.ask({"cmd": "ptt_up"})
            seen = await until_event(watcher, "handled")
            rig.speak(silence(0.3), HOLA, PAUSE, SEND, PAUSE)
            seen += await until_events(watcher, "typed", 2)
            status = await client.ask({"cmd": "status"})
            await client.close()
            await watcher.close()
            return seen, status

    seen, status = asyncio.run(scenario())
    assert events_named(seen) == [
        *("listening", "transcribing", "heard", "latched", "handled"),
        *("transcribing", "transcribing", "typed", "typed"),
    ]
    assert seen[3] == {"event": "latched", "mode": "dictation", "idle_seconds": 8.0}
    assert seen[4]["intent"] == "dictate_start"
    assert seen[-1] == {
        "event": "typed",
        "outcome": "typed",
        "key": "Return",
        "times": 1,
        "send": True,
        "mode": "latched",
    }
    assert rig.typer.calls == ["Hola.", Exact(Key.RETURN)]
    assert status["mode"] == "latched"
    assert [entry.text for entry in history.entries] == ["Comienza el dictado."]


def test_dictate_start_without_audio_says_why(plugin: Path, sock: Path) -> None:
    async def scenario() -> Message:
        async with running(build(plugin), sock):
            return await ask(sock, {"cmd": "transcript", "text": "comienza el dictado"})

    answer = asyncio.run(scenario())
    assert (answer["outcome"], answer["intent"]) == ("failed", "dictate_start")
    assert answer["detail"] == "audio is off"
