"""Push-to-talk over the real socket (D-051, D-053). The microphone, models, keyboard,
clipboard, commands and toasts are fakes."""

import asyncio
import threading
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import pytest
from typer.testing import CliRunner

from orfeo.adapters.config.toml_files import TomlConfig, TomlState
from orfeo.adapters.sound.pw_play import PwPlay
from orfeo.adapters.speech.models import ModelMissingError
from orfeo.application.config import LiveSettings
from orfeo.application.execute import Executor
from orfeo.application.listen import Speech, SpeechFactory
from orfeo.application.ports import (
    ClipboardContents,
    ClipboardStore,
    Failure,
    FocusedWindow,
    Selection,
)
from orfeo.domain.apps import Window, window_focus_argv
from orfeo.domain.autoprofile import Focus
from orfeo.domain.dictation import Key
from orfeo.domain.feedback import Earcon
from orfeo.entrypoints import bootstrap, cli
from tests.fakes import (
    FixedFocus,
    FixedWindows,
    LoudDetector,
    MemoryHistory,
    PushSource,
    RecordingPlayer,
    ScriptedClipboard,
    ScriptedClipboardStore,
    ScriptedNotifier,
    ScriptedRewriter,
    ScriptedRunner,
    ScriptedSelection,
    ScriptedTranscriber,
    ScriptedTyper,
    open_windows,
    silence,
    word,
)
from tests.integration.daemon_harness import (
    PROBES,
    Client,
    Message,
    ask,
    events_named,
    factory,
    running,
    until_event,
    write_plugin,
)
from tests.integration.test_daemon_autoprofile import Watch

GREEN = word(1)
NONSENSE = word(2)
HOLA = word(3, 0.4)
ADIOS = word(4, 0.4)
NEW_LINE = word(5, 0.4)
TRANSLATE = word(6, 0.4)
UNDO = word(7, 0.4)
EDIT = word(8, 0.4)
WRITE = word(9, 0.4)
WRITE_NOTHING = word(10, 0.4)
COPY_EDIT = word(11, 0.4)
ON_WINDOW = word(12, 0.4)
TEXTS: Mapping[bytes, str | Failure] = {
    COPY_EDIT: "Hazlo más formal y cópialo.",
    WRITE: "Orfeo, escribe Buenas, Luis, ¿cómo estás?",
    WRITE_NOTHING: "Escribe.",
    EDIT: "Hazlo más formal.",
    TRANSLATE: "Traduce al inglés: mañana llego tarde, perdona.",
    UNDO: "Deshaz.",
    GREEN: "Test probe green.",
    NONSENSE: "Esto no es ninguna orden.",
    HOLA: "Hola.",
    ADIOS: "Adiós.",
    NEW_LINE: "Nueva línea.",
    ON_WINDOW: "Test probe window.",
}
WINDOW_PROBE = {"probe_window": ("green", "run: ['true', 'window']\nthis_window: true")}
"""An intent on this window (D-166)."""


@pytest.fixture
def sock(private_runtime: Path) -> Path:
    return private_runtime / "orfeo" / "orfeo.sock"


@pytest.fixture
def plugin(tmp_path: Path) -> Path:
    return write_plugin(tmp_path)


class Rig:
    """The fake speech pieces, and the factory the daemon loads them with."""

    def __init__(
        self,
        *,
        texts: Mapping[bytes, str | Failure] = TEXTS,
        typed: Sequence[Failure | None] = (),
        copies: Sequence[Failure | None] = (),
        mic: Failure | None = None,
        windows: FocusedWindow | None = None,
        selection: Selection | None = None,
        primary: Selection | None = None,
        store: ClipboardStore | None = None,
    ) -> None:
        self.source: PushSource = PushSource(mic)
        self.detector: LoudDetector = LoudDetector()
        self.transcriber: ScriptedTranscriber = ScriptedTranscriber(texts)
        self.typer: ScriptedTyper = ScriptedTyper(*typed)
        self.clipboard: ScriptedClipboard = ScriptedClipboard(*copies)
        self.windows: FocusedWindow | None = windows
        self.selection: Selection | None = selection
        self.primary: Selection | None = primary
        self.store: ClipboardStore | None = store

    def speech(self) -> Speech:
        return Speech(
            source=self.source,
            detector=self.detector,
            transcriber=self.transcriber,
            typer=self.typer,
            clipboard=self.clipboard,
            windows=self.windows,
            selection=self.selection,
            primary=self.primary,
            store=self.store,
        )


def build(
    plugin: Path,
    *,
    runs: Sequence[Failure | None] = (),
    toasts: Sequence[Failure | None] = (),
    history: MemoryHistory | None = None,
) -> Callable[[], Executor]:
    return factory(
        plugin,
        runner=ScriptedRunner(*runs),
        notifier=ScriptedNotifier(*toasts),
        history=history or MemoryHistory(),
    )


async def audio_ready(sock: Path) -> Message:
    for _ in range(200):
        status = await ask(sock, {"cmd": "status"})
        if status["audio"] != "loading":
            return status
        await asyncio.sleep(0.01)
    pytest.fail("audio never finished loading")


async def subscribed(sock: Path) -> Client:
    watcher = await Client.connect(sock)
    assert await watcher.ask({"cmd": "subscribe"}) == {"ok": True, "subscribed": True}
    return watcher


async def press(client: Client, rig: Rig, mode: str, *audio: bytes) -> Message:
    """Hold the key, speak `audio`, let go; return the key-up answer."""
    down = await client.ask({"cmd": "ptt_down", "mode": mode})
    assert down == {"ok": True, "audio": "listening", "mode": mode}
    for pcm in audio:
        rig.source.push(pcm)
    return await client.ask({"cmd": "ptt_up"})


# --- audio off, loading, failed -------------------------------------------------------


def test_without_speech_audio_is_off_and_push_to_talk_is_refused(plugin: Path, sock: Path) -> None:
    async def scenario() -> list[Message]:
        async with running(build(plugin), sock):
            client = await Client.connect(sock)
            answers = [
                await client.ask({"cmd": "status"}),
                await client.ask({"cmd": "ptt_down", "mode": "command"}),
                await client.ask({"cmd": "ptt_up"}),
                await client.ask({"cmd": "ptt_cancel"}),
                await client.ask({"cmd": "ptt_down", "mode": "shout"}),
            ]
            await client.close()
            return answers

    status, down, up, cancel, bad = asyncio.run(scenario())
    assert (status["audio"], status["mode"]) == ("off", None)
    assert "audio_error" not in status
    assert down == up == {"ok": False, "error": "audio is off"}
    assert cancel == {"ok": False, "error": "nothing to cancel"}
    assert bad["ok"] is False
    assert "ptt_down.mode: Input should be 'command' or 'dictation'" in str(bad["error"])


def test_transcripts_are_served_while_the_models_load(plugin: Path, sock: Path) -> None:
    rig, loaded = Rig(), threading.Event()

    def slow() -> Speech:
        assert loaded.wait(5)
        return rig.speech()

    async def scenario() -> tuple[list[Message], list[Message], Message]:
        async with running(build(plugin), sock, speech=slow):
            watcher = await subscribed(sock)
            client = await Client.connect(sock)
            answers = [
                await client.ask({"cmd": "status"}),
                await client.ask({"cmd": "ptt_down", "mode": "command"}),
                await client.ask({"cmd": "transcript", "text": "un dictado"}),
            ]
            loaded.set()
            seen = await until_event(watcher, "audio")
            status = await client.ask({"cmd": "status"})
            await client.close()
            await watcher.close()
            return answers, seen, status

    (loading, down, transcript), seen, status = asyncio.run(scenario())
    assert loading["audio"] == "loading"
    assert down == {"ok": False, "error": "audio is still loading"}
    assert transcript == {"ok": True, "outcome": "no_match"}
    assert seen[-1] == {"event": "audio", "state": "ready"}
    assert status["audio"] == "ready"
    assert rig.transcriber.warm_ups == 1
    assert rig.detector.calls == [silence(0.5)]


def test_models_that_fail_to_load_leave_audio_failed_and_the_daemon_up(
    plugin: Path, sock: Path, caplog: pytest.LogCaptureFixture
) -> None:
    def broken() -> Speech:
        raise RuntimeError("no CUDA device")

    async def scenario() -> tuple[Message, Message, Message]:
        async with running(build(plugin), sock, speech=broken):
            status = await audio_ready(sock)
            down = await ask(sock, {"cmd": "ptt_down", "mode": "dictation"})
            return status, down, await ask(sock, {"cmd": "transcript", "text": "hola"})

    status, down, transcript = asyncio.run(scenario())
    assert (status["audio"], status["audio_error"]) == ("failed", "RuntimeError: no CUDA device")
    assert down == {"ok": False, "error": "audio failed: RuntimeError: no CUDA device"}
    assert transcript["ok"] is True
    assert "speech did not load" in caplog.text


def test_a_microphone_that_will_not_start_leaves_audio_failed(plugin: Path, sock: Path) -> None:
    rig = Rig(mic=Failure("pw-record: program not found"))

    async def scenario() -> Message:
        async with running(build(plugin), sock, speech=rig.speech):
            return await audio_ready(sock)

    status = asyncio.run(scenario())
    assert (status["audio"], status["audio_error"]) == (
        "failed",
        "microphone: pw-record: program not found",
    )


def test_a_microphone_that_stopped_is_started_again(plugin: Path, sock: Path) -> None:
    rig = Rig()

    async def scenario() -> tuple[Message, int, Message]:
        async with running(build(plugin, runs=[None]), sock, speech=rig.speech):
            _ = await audio_ready(sock)
            rig.source.die()
            status = await ask(sock, {"cmd": "status"})
            starts = rig.source.starts
            rig.source.die()
            client = await Client.connect(sock)
            up = await press(client, rig, "command", GREEN)
            await client.close()
            return status, starts, up

    status, starts, up = asyncio.run(scenario())
    assert (status["audio"], starts) == ("ready", 2)
    assert (up["ok"], rig.source.starts) == (True, 3)


def test_a_microphone_that_stopped_and_will_not_start_leaves_audio_failed(
    plugin: Path, sock: Path
) -> None:
    rig = Rig()

    async def scenario() -> tuple[Message, Message]:
        async with running(build(plugin), sock, speech=rig.speech):
            _ = await audio_ready(sock)
            rig.source.die(then=Failure("pw-record: exit status 1"))
            down = await ask(sock, {"cmd": "ptt_down", "mode": "command"})
            return down, await ask(sock, {"cmd": "status"})

    down, status = asyncio.run(scenario())
    reason = "microphone stopped: pw-record: exit status 1"
    assert down == {"ok": False, "error": f"audio failed: {reason}"}
    assert (status["audio"], status["audio_error"]) == ("failed", reason)


def test_a_microphone_that_is_gone_says_so_and_is_back_once_plugged_in(
    plugin: Path, sock: Path
) -> None:
    rig = Rig()

    async def scenario() -> tuple[list[Message], Message, Message, list[Message]]:
        async with running(build(plugin, runs=[None]), sock, speech=rig.speech):
            _ = await audio_ready(sock)
            watcher = await subscribed(sock)
            rig.source.unplugged = True
            rig.source.die()
            gone = [await ask(sock, {"cmd": "status"}) for _ in range(2)]
            down = await ask(sock, {"cmd": "ptt_down", "mode": "command"})
            rig.source.unplugged = False
            back = await ask(sock, {"cmd": "status"})
            client = await Client.connect(sock)
            _ = await press(client, rig, "command", GREEN)
            seen = await until_event(watcher, "ran")
            await client.close()
            await watcher.close()
            return gone, down, back, seen

    gone, down, back, seen = asyncio.run(scenario())
    reason = "microphone stopped: nothing to record from (see `wpctl status`)"
    assert [(s["audio"], s["audio_error"]) for s in gone] == [("failed", reason)] * 2
    assert down == {"ok": False, "error": f"audio failed: {reason}"}
    assert back["audio"] == "ready"
    assert "audio_error" not in back
    # Told once each way, however often it was asked.
    assert [e["state"] for e in seen if e["event"] == "audio"] == ["failed", "ready"]


# --- command presses --------------------------------------------------------------------


def test_a_command_press_runs_like_a_transcript_pre_roll_included(plugin: Path, sock: Path) -> None:
    rig, history = Rig(), MemoryHistory()
    first, rest = GREEN[: len(GREEN) // 2], GREEN[len(GREEN) // 2 :]

    async def scenario() -> tuple[Message, Message, list[Message], Message]:
        async with running(build(plugin, runs=[None], history=history), sock, speech=rig.speech):
            _ = await audio_ready(sock)
            watcher = await subscribed(sock)
            client = await Client.connect(sock)
            # Speech starts before the key is down: the pre-roll catches it.
            rig.source.push(silence(1) + first)
            down = await client.ask({"cmd": "ptt_down", "mode": "command"})
            status = await client.ask({"cmd": "status"})
            rig.source.push(rest + silence(0.5))
            up = await client.ask({"cmd": "ptt_up"})
            seen = await until_event(watcher, "ran")
            await client.close()
            await watcher.close()
            return down, status, seen, up

    down, status, seen, up = asyncio.run(scenario())
    assert down == {"ok": True, "audio": "listening", "mode": "command"}
    assert (status["audio"], status["mode"]) == ("listening", "command")
    assert up == {"ok": True, "mode": "command", "seconds": pytest.approx(0.9, abs=0.01)}
    assert events_named(seen) == ["listening", "transcribing", "heard", "ran"]
    assert seen[2] == {"event": "heard", "text": "Test probe green."}
    assert [(e.text, e.outcome) for e in history.entries] == [("Test probe green.", "ran")]
    assert rig.source.stopped


def test_a_command_nobody_understood_is_shown_not_typed(plugin: Path, sock: Path) -> None:
    rig = Rig()
    notifier = ScriptedNotifier(None)

    async def scenario() -> list[Message]:
        build_ = factory(
            plugin, runner=ScriptedRunner(), notifier=notifier, history=MemoryHistory()
        )
        async with running(build_, sock, speech=rig.speech):
            _ = await audio_ready(sock)
            watcher = await subscribed(sock)
            client = await Client.connect(sock)
            _ = await press(client, rig, "command", NONSENSE)
            seen = await until_event(watcher, "no_match")
            for _ in range(200):  # the toast follows the event
                if notifier.calls:
                    break
                await asyncio.sleep(0.01)
            await client.close()
            await watcher.close()
            return seen

    seen = asyncio.run(scenario())
    assert events_named(seen) == ["listening", "transcribing", "heard", "no_match"]
    assert notifier.calls == [("No entendí", "«Esto no es ninguna orden.»")]
    assert rig.typer.calls == []


def test_a_press_without_speech_is_silence_and_is_not_recorded(plugin: Path, sock: Path) -> None:
    rig, history = Rig(), MemoryHistory()

    async def scenario() -> tuple[Message, list[Message]]:
        async with running(build(plugin, history=history), sock, speech=rig.speech):
            _ = await audio_ready(sock)
            watcher = await subscribed(sock)
            client = await Client.connect(sock)
            up = await press(client, rig, "command", silence(0.3))
            seen = await until_event(watcher, "silence")
            await client.close()
            await watcher.close()
            return up, seen

    up, seen = asyncio.run(scenario())
    assert up == {"ok": True, "mode": "command", "seconds": pytest.approx(0.3, abs=0.01)}
    assert seen[-1] == {"event": "silence", "mode": "command"}
    assert rig.transcriber.heard == []
    assert history.entries == []


def test_a_transcription_failure_is_toasted(plugin: Path, sock: Path) -> None:
    rig = Rig(texts={GREEN: Failure("onnxruntime: out of memory")})

    async def scenario() -> list[Message]:
        async with running(build(plugin, toasts=[None]), sock, speech=rig.speech):
            _ = await audio_ready(sock)
            watcher = await subscribed(sock)
            client = await Client.connect(sock)
            _ = await press(client, rig, "command", GREEN)
            seen = await until_event(watcher, "unheard")
            await client.close()
            await watcher.close()
            return seen

    assert asyncio.run(scenario())[-1] == {
        "event": "unheard",
        "mode": "command",
        "detail": "onnxruntime: out of memory",
    }


async def watching(watch: Watch) -> None:
    for _ in range(200):
        if watch.sink is not None:
            return
        await asyncio.sleep(0.01)
    pytest.fail("the focus watch never started")


def test_a_press_names_the_focused_windows_class_as_its_target(plugin: Path, sock: Path) -> None:
    """D-143: shown, not acted on; with no settings at all, the watch still runs."""
    rig, watch = Rig(), Watch()

    async def scenario() -> list[Message]:
        async with running(
            build(plugin, runs=[None, None]), sock, speech=rig.speech, focus_watch=watch
        ):
            _ = await audio_ready(sock)
            await watching(watch)
            watcher = await subscribed(sock)
            client = await Client.connect(sock)
            watch.show(Focus("kitty", fullscreen=False))
            _ = await press(client, rig, "command", GREEN)
            seen = await until_event(watcher, "ran")
            watch.show(None)
            _ = await press(client, rig, "command", GREEN)
            seen += await until_event(watcher, "ran")
            await client.close()
            await watcher.close()
            return seen

    listening = [m for m in asyncio.run(scenario()) if m.get("event") == "listening"]
    assert listening == [
        {"event": "listening", "mode": "command", "target": "kitty"},
        {"event": "listening", "mode": "command"},
    ]


def test_a_press_acts_on_the_window_focused_at_the_press(tmp_path: Path, sock: Path) -> None:
    """D-166: the focus moved while the key was held; the intent goes back to it."""
    rig, watch, runner = Rig(), Watch(), ScriptedRunner(None, None)
    kitty, zen = open_windows("kitty", "zen")
    plugin = write_plugin(tmp_path, PROBES | WINDOW_PROBE)
    executor = factory(
        plugin,
        runner=runner,
        notifier=ScriptedNotifier(),
        history=MemoryHistory(),
        focus=FixedFocus(zen),
        windows=FixedWindows([zen, kitty]),
    )

    async def scenario() -> None:
        async with running(executor, sock, speech=rig.speech, focus_watch=watch):
            _ = await audio_ready(sock)
            await watching(watch)
            watcher = await subscribed(sock)
            client = await Client.connect(sock)
            watch.show(Focus("kitty", fullscreen=False, address=kitty.address))
            _ = await client.ask({"cmd": "ptt_down", "mode": "command"})
            rig.source.push(ON_WINDOW)
            watch.show(Focus("zen", fullscreen=False, address=zen.address))
            _ = await client.ask({"cmd": "ptt_up"})
            _ = await until_event(watcher, "ran")
            await client.close()
            await watcher.close()

    asyncio.run(scenario())
    assert runner.calls == [window_focus_argv(kitty), ("true", "window")]


def test_a_ui_alone_sees_the_level_while_a_press_is_held_at_most_20_a_second(
    plugin: Path, sock: Path
) -> None:
    """D-139: a level per 50 ms of a chunk, one event per chunk at most every 50 ms."""
    rig = Rig()

    async def scenario() -> tuple[list[Message], list[Message]]:
        async with running(build(plugin, runs=[None]), sock, speech=rig.speech):
            _ = await audio_ready(sock)
            ui = await Client.connect(sock)
            await ui.ask({"cmd": "subscribe", "ui": True})
            plain = await subscribed(sock)
            client = await Client.connect(sock)
            rig.source.push(silence(1))
            _ = await press(client, rig, "command", silence(0.1) + GREEN, silence(0.5))
            seen = await until_event(ui, "ran")
            heard = await until_event(plain, "ran")
            for each in (client, ui, plain):
                await each.close()
            return seen, heard

    seen, heard = asyncio.run(scenario())
    assert events_named(seen) == ["listening", "level", "transcribing", "heard", "ran"]
    assert seen[1] == {"event": "level", "levels": [0.0, 0.0, *[0.298] * 4]}
    assert "level" not in events_named(heard)


def test_with_a_ui_watching_presses_end_in_events_not_toasts(plugin: Path, sock: Path) -> None:
    """Toasts the UI replaces: «No entendí», a failed transcription, a dictation copied."""
    rig = Rig(
        texts={**TEXTS, GREEN: Failure("onnxruntime: out of memory")},
        typed=[Failure("wtype: exit status 1")],
        copies=[None],
    )
    player = RecordingPlayer()

    async def scenario() -> list[Message]:
        async with running(build(plugin), sock, speech=rig.speech, sounds=player):
            _ = await audio_ready(sock)
            ui = await Client.connect(sock)
            await ui.ask({"cmd": "subscribe", "ui": True})
            client = await Client.connect(sock)
            _ = await press(client, rig, "command", NONSENSE)
            seen = await until_event(ui, "no_match")
            _ = await press(client, rig, "command", GREEN)
            seen += await until_event(ui, "unheard")
            _ = await press(client, rig, "dictation", HOLA)
            seen += await until_event(ui, "typed")
            await client.close()
            await ui.close()
            return seen

    seen = asyncio.run(scenario())
    finals = [m for m in seen if m["event"] in {"no_match", "unheard", "typed"}]
    assert finals == [
        {"event": "no_match", "outcome": "no_match", "text": "Esto no es ninguna orden."},
        {"event": "unheard", "mode": "command", "detail": "onnxruntime: out of memory"},
        {"event": "typed", "outcome": "copied", "text": "Hola.", "detail": "wtype: exit status 1"},
    ]
    assert player.played == [
        *(Earcon.LISTEN, Earcon.RELEASE, Earcon.TROUBLE),
        *(Earcon.LISTEN, Earcon.RELEASE, Earcon.TROUBLE),
        *(Earcon.LISTEN, Earcon.RELEASE, Earcon.TROUBLE),
    ]


# --- dictation presses ------------------------------------------------------------------


def test_dictation_is_typed_not_run_and_not_recorded(plugin: Path, sock: Path) -> None:
    rig, history = Rig(typed=[None, None, None]), MemoryHistory()

    async def scenario() -> list[Message]:
        async with running(build(plugin, history=history), sock, speech=rig.speech):
            _ = await audio_ready(sock)
            watcher = await subscribed(sock)
            client = await Client.connect(sock)
            seen: list[Message] = []
            for audio in (HOLA, NEW_LINE, ADIOS):
                _ = await press(client, rig, "dictation", audio)
                seen += await until_event(watcher, "typed")
            await client.close()
            await watcher.close()
            return seen

    seen = asyncio.run(scenario())
    assert [m for m in seen if m["event"] == "typed"] == [
        {"event": "typed", "outcome": "typed", "text": "Hola."},
        {"event": "typed", "outcome": "typed", "key": "Return", "times": 1},
        {"event": "typed", "outcome": "typed", "text": "Adiós."},
    ]
    assert "heard" not in events_named(seen)
    assert rig.typer.calls == ["Hola.", (Key.RETURN, 1), "Adiós."]
    assert history.entries == []


def test_a_command_press_that_starts_with_escribe_is_typed_not_run_and_not_recorded(
    plugin: Path, sock: Path
) -> None:
    rig, history = Rig(typed=[None]), MemoryHistory()

    async def scenario() -> list[Message]:
        async with running(build(plugin, history=history), sock, speech=rig.speech):
            _ = await audio_ready(sock)
            watcher = await subscribed(sock)
            client = await Client.connect(sock)
            _ = await press(client, rig, "command", WRITE)
            seen = await until_event(watcher, "typed")
            _ = await press(client, rig, "command", WRITE_NOTHING)
            seen += await until_event(watcher, "typed")
            await client.close()
            await watcher.close()
            return seen

    seen = asyncio.run(scenario())
    assert events_named(seen) == [
        *("listening", "transcribing", "typed"),
        *("listening", "transcribing", "typed"),
    ]
    assert seen[2] == {"event": "typed", "outcome": "typed", "text": "Buenas, Luis, ¿cómo estás?"}
    assert seen[5] == {"event": "typed", "outcome": "nothing_to_type"}
    assert rig.typer.calls == ["Buenas, Luis, ¿cómo estás?"]
    assert history.entries == []


def test_dictation_that_cannot_be_typed_is_copied(plugin: Path, sock: Path) -> None:
    rig = Rig(typed=[Failure("wtype: exit status 1")], copies=[None])

    async def scenario() -> list[Message]:
        async with running(build(plugin, toasts=[None]), sock, speech=rig.speech):
            _ = await audio_ready(sock)
            watcher = await subscribed(sock)
            client = await Client.connect(sock)
            _ = await press(client, rig, "dictation", HOLA)
            seen = await until_event(watcher, "typed")
            await client.close()
            await watcher.close()
            return seen

    assert asyncio.run(scenario())[-1] == {
        "event": "typed",
        "outcome": "copied",
        "text": "Hola.",
        "detail": "wtype: exit status 1",
    }
    assert rig.clipboard.calls == ["Hola."]


TIDYING = """
[providers.ollama]
kind = "ollama"
base_url = "http://127.0.0.1:11434"
trust = "local"

[layers.text]
provider = "ollama"
model = "gemma4"

[dictation.clean]
classes = ["thunderbird"]

[profiles.gaming]
layers.text.enabled = false
"""


def tidying_settings(tmp_path: Path) -> LiveSettings:
    config = tmp_path / "config.toml"
    _ = config.write_text(TIDYING, encoding="utf-8")
    return LiveSettings(TomlConfig(config), TomlState(tmp_path / "state.toml"))


def test_dictation_into_a_listed_window_is_tidied_and_says_when_it_was_not(
    plugin: Path, sock: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    mail = FixedFocus(Window(window_class="Thunderbird", address="0x1"))
    rig, history = Rig(typed=[None, None, None], windows=mail), MemoryHistory()
    timeout = Failure("ollama: no answer from gemma4 within 6s")
    rewriter = ScriptedRewriter("Hola, Marta.", timeout)
    settings = tidying_settings(tmp_path)

    async def scenario() -> list[Message]:
        async with running(
            build(plugin, history=history),
            sock,
            speech=rig.speech,
            settings=settings,
            rewriter=rewriter,
        ):
            _ = await audio_ready(sock)
            watcher = await subscribed(sock)
            client = await Client.connect(sock)
            seen: list[Message] = []
            for audio in (HOLA, ADIOS):
                _ = await press(client, rig, "dictation", audio)
                seen += await until_event(watcher, "typed")
            assert (await client.ask({"cmd": "profile", "name": "gaming"}))["ok"] is True
            _ = await press(client, rig, "dictation", HOLA)
            seen += await until_event(watcher, "typed")
            await client.close()
            await watcher.close()
            return seen

    seen = asyncio.run(scenario())
    assert [m for m in seen if m["event"] == "typed"] == [
        {"event": "typed", "outcome": "typed", "text": "Hola, Marta.", "tidy": "done"},
        {
            "event": "typed",
            "outcome": "typed",
            "text": " Adiós.",
            "tidy": "failed",
            "detail": str(timeout),
        },
        # The gaming profile turns the text layer off: typed as said, not even tried.
        {"event": "typed", "outcome": "typed", "text": " Hola."},
    ]
    assert rewriter.calls == [("tidy", "Hola."), ("tidy", "Adiós.")]
    assert mail.calls == 2
    assert f"dictation typed as said, not tidied: {timeout}" in caplog.text
    # The words go to the user's own socket and window, never to the log or history.
    assert "Adiós" not in caplog.text
    assert "Hola" not in caplog.text
    assert history.entries == []


class ExplodingTyper:
    def type(self, text: str) -> Failure | None:
        raise RuntimeError(f"typing broke after {len(text)} characters")

    def press(
        self, key: Key, times: int = 1, *, shift: bool = False, exact: bool = False
    ) -> Failure | None:
        del exact
        raise RuntimeError(f"cannot press {key} {times} times (shift {shift})")


def test_a_press_that_crashes_reports_it_and_the_next_one_works(
    plugin: Path, sock: Path, caplog: pytest.LogCaptureFixture
) -> None:
    rig = Rig()

    def speech() -> Speech:
        pieces = rig.speech()
        return Speech(
            source=pieces.source,
            detector=pieces.detector,
            transcriber=pieces.transcriber,
            typer=ExplodingTyper(),
            clipboard=pieces.clipboard,
        )

    async def scenario() -> list[Message]:
        async with running(build(plugin, runs=[None]), sock, speech=speech):
            _ = await audio_ready(sock)
            watcher = await subscribed(sock)
            client = await Client.connect(sock)
            _ = await press(client, rig, "dictation", HOLA)
            seen = await until_event(watcher, "error")
            _ = await press(client, rig, "command", GREEN)
            seen += await until_event(watcher, "ran")
            await client.close()
            await watcher.close()
            return seen

    seen = asyncio.run(scenario())
    assert {"event": "error", "mode": "dictation", "detail": "internal error: RuntimeError"} in seen
    assert "a dictation utterance failed" in caplog.text


# --- press bookkeeping ------------------------------------------------------------------


def test_one_press_at_a_time_and_up_without_down_is_refused(plugin: Path, sock: Path) -> None:
    rig = Rig()

    async def scenario() -> list[Message]:
        async with running(build(plugin), sock, speech=rig.speech):
            _ = await audio_ready(sock)
            client = await Client.connect(sock)
            answers = [
                await client.ask({"cmd": "ptt_up"}),
                await client.ask({"cmd": "ptt_down", "mode": "command"}),
                await client.ask({"cmd": "ptt_down", "mode": "dictation"}),
                await client.ask({"cmd": "ptt_cancel"}),
                await client.ask({"cmd": "ptt_up"}),
                await client.ask({"cmd": "ptt_cancel"}),
            ]
            await client.close()
            return answers

    up, down, again, cancel, late_up, nothing = asyncio.run(scenario())
    assert up == late_up == {"ok": False, "error": "not listening"}
    assert down["ok"] is True
    assert again == {"ok": False, "error": "already listening (command)"}
    assert cancel == {"ok": True, "discarded": 1}
    assert nothing == {"ok": False, "error": "nothing to cancel"}
    assert rig.detector.calls == [silence(0.5)]  # only the warm-up


def test_a_stuck_key_is_released_for_the_user(plugin: Path, sock: Path) -> None:
    rig = Rig()

    async def scenario() -> tuple[list[Message], Message]:
        async with running(build(plugin, runs=[None]), sock, speech=rig.speech, max_press=0.2):
            _ = await audio_ready(sock)
            watcher = await subscribed(sock)
            client = await Client.connect(sock)
            _ = await client.ask({"cmd": "ptt_down", "mode": "command"})
            rig.source.push(GREEN)
            seen = await until_event(watcher, "ran")
            up = await client.ask({"cmd": "ptt_up"})
            await client.close()
            await watcher.close()
            return seen, up

    seen, up = asyncio.run(scenario())
    assert seen[1] == {"event": "transcribing", "mode": "command", "seconds": 0.2, "limit": True}
    assert up == {"ok": False, "error": "not listening"}


def test_cancel_drops_clips_still_waiting_for_transcription(plugin: Path, sock: Path) -> None:
    gate = threading.Event()

    class Slow(ScriptedTranscriber):
        def transcribe(self, pcm: bytes) -> str | Failure:
            if pcm.strip(b"\0"):
                assert gate.wait(5)
            return super().transcribe(pcm)

    # Were the clips not dropped, the command would run and the dictation be typed.
    rig = Rig(typed=[None])
    rig.transcriber = Slow(TEXTS)
    history = MemoryHistory()

    async def scenario() -> tuple[Message, list[Message]]:
        async with running(build(plugin, runs=[None], history=history), sock, speech=rig.speech):
            _ = await audio_ready(sock)
            watcher = await subscribed(sock)
            client = await Client.connect(sock)
            _ = await press(client, rig, "command", GREEN)
            _ = await press(client, rig, "dictation", HOLA)
            cancel = await client.ask({"cmd": "ptt_cancel"})
            gate.set()
            # Clips are handled in order: once this one is, the two before it are too.
            _ = await press(client, rig, "command", silence(0.1))
            seen = await until_event(watcher, "silence")
            await client.close()
            await watcher.close()
            return cancel, seen

    cancel, seen = asyncio.run(scenario())
    assert cancel == {"ok": True, "discarded": 2}
    assert [m for m in seen if m["event"] == "discarded"] == [
        {"event": "discarded", "mode": "command"},
        {"event": "discarded", "mode": "dictation"},
    ]
    assert "heard" not in events_named(seen)
    assert len(rig.transcriber.heard) == 1  # the first was already being transcribed
    assert history.entries == []
    assert rig.typer.calls == []


# --- orfeo daemon -----------------------------------------------------------------------


@pytest.mark.parametrize(("flags", "audio"), [([], True), (["--no-audio"], False)])
def test_orfeo_daemon_loads_speech_unless_told_not_to(
    monkeypatch: pytest.MonkeyPatch, flags: list[str], audio: bool
) -> None:
    rig = Rig()
    given: list[object] = []

    async def fake_run(*args: object, **_: object) -> None:
        given.append(args[2])

    def factory(*_: object) -> SpeechFactory:
        return rig.speech

    monkeypatch.setattr(cli, "speech_factory", factory)
    monkeypatch.setattr(cli, "run_daemon", fake_run)
    result = CliRunner().invoke(cli.app, ["daemon", *flags])
    assert result.exit_code == 0
    assert given == [rig.speech if audio else None]


@pytest.mark.parametrize(("flags", "sounds"), [([], True), (["--no-sounds"], False)])
def test_orfeo_daemon_plays_earcons_unless_told_not_to(
    monkeypatch: pytest.MonkeyPatch, private_cache: Path, flags: list[str], sounds: bool
) -> None:
    given: list[object] = []

    async def fake_run(*args: object, **_: object) -> None:
        given.append(args[3])

    monkeypatch.setattr(cli, "run_daemon", fake_run)
    result = CliRunner().invoke(cli.app, ["daemon", "--no-audio", *flags])
    assert result.exit_code == 0
    assert isinstance(given[0], PwPlay) is sounds
    assert (private_cache / "orfeo" / "sounds" / "listen.wav").is_file() is sounds


def test_orfeo_daemon_runs_without_earcons_it_cannot_write(
    monkeypatch: pytest.MonkeyPatch, private_cache: Path, caplog: pytest.LogCaptureFixture
) -> None:
    given: list[object] = []

    async def fake_run(*args: object, **_: object) -> None:
        given.append(args[3])

    _ = (private_cache / "orfeo").write_text("in the way", encoding="utf-8")
    monkeypatch.setattr(cli, "run_daemon", fake_run)
    result = CliRunner().invoke(cli.app, ["daemon", "--no-audio"])
    assert result.exit_code == 0
    assert given == [None]
    assert any("earcons off" in r.getMessage() for r in caplog.records)


def test_speech_factory_names_models_pull_when_a_model_is_missing() -> None:
    load = bootstrap.speech_factory()
    with pytest.raises(ModelMissingError, match="orfeo models pull"):
        _ = load()


def test_speech_types_per_window_and_copies_with_wl_copy() -> None:
    rig = Rig()
    speech = bootstrap.build_speech(rig.source, rig.detector, rig.transcriber)
    assert (type(speech.typer).__name__, type(speech.clipboard).__name__) == (
        "WindowTyper",
        "WlCopy",
    )


def test_a_translation_is_typed_and_taken_back_and_its_words_reach_no_record(
    plugin: Path, sock: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    rig, history = Rig(typed=[None, None]), MemoryHistory()
    rewriter = ScriptedRewriter("I'll be late tomorrow, sorry.")
    notifier = ScriptedNotifier(None)
    runner = ScriptedRunner()
    build_executor = factory(plugin, runner=runner, notifier=notifier, history=history)

    async def scenario() -> list[Message]:
        async with running(
            build_executor,
            sock,
            speech=rig.speech,
            settings=tidying_settings(tmp_path),
            rewriter=rewriter,
        ):
            _ = await audio_ready(sock)
            watcher = await subscribed(sock)
            client = await Client.connect(sock)
            seen: list[Message] = []
            for audio, done in ((TRANSLATE, "handled"), (UNDO, "undone")):
                _ = await press(client, rig, "command", audio)
                seen += await until_event(watcher, done)
            await client.close()
            await watcher.close()
            return seen

    seen = asyncio.run(scenario())
    outcomes = [m for m in seen if m["event"] in {"handled", "undone"}]
    assert [(m["event"], m["intent"]) for m in outcomes] == [
        ("handled", "translate_type"),
        ("undone", "undo"),
    ]
    assert rewriter.calls == [("translate", "mañana llego tarde, perdona", "en")]
    typed = "I'll be late tomorrow, sorry."
    assert rig.typer.calls == [typed, (Key.BACKSPACE, len(typed))]
    # What was said to be typed, and what was typed, reach no record of any kind: not
    # the history, the log, a program's argv or a toast.
    records = [
        repr(history.entries),
        caplog.text,
        repr(runner.calls),
        repr(notifier.calls),
        repr(outcomes),
    ]
    for record in records:
        for words in ("mañana", "llego", "perdona", "be late", "sorry"):
            assert words not in record, (words, record)
    assert [e.intent_id for e in history.entries] == ["translate_type", "undo"]
    assert history.entries[0].slots == {"lang": "en"}
    assert notifier.calls == [("Orfeo", "Deshecho: translate_type")]


def test_a_selection_is_rewritten_and_put_back_and_neither_text_reaches_a_record(
    plugin: Path, sock: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    selected, formal = "oye pásame el informe", "¿Podría enviarme el informe, por favor?"
    rig = Rig(typed=[None, None, None], selection=ScriptedSelection(selected))
    history, runner, notifier = MemoryHistory(), ScriptedRunner(), ScriptedNotifier(None, None)
    rewriter = ScriptedRewriter(formal)
    build_executor = factory(plugin, runner=runner, notifier=notifier, history=history)

    async def scenario() -> list[Message]:
        async with running(
            build_executor,
            sock,
            speech=rig.speech,
            settings=tidying_settings(tmp_path),
            rewriter=rewriter,
        ):
            _ = await audio_ready(sock)
            watcher = await subscribed(sock)
            client = await Client.connect(sock)
            seen: list[Message] = []
            for audio, done in ((EDIT, "handled"), (UNDO, "undone")):
                _ = await press(client, rig, "command", audio)
                seen += await until_event(watcher, done)
            await client.close()
            await watcher.close()
            return seen

    seen = asyncio.run(scenario())
    outcomes = [m for m in seen if m["event"] in {"handled", "undone"}]
    assert [(m["event"], m["intent"]) for m in outcomes] == [
        ("handled", "dictate_edit"),
        ("undone", "undo"),
    ]
    assert rewriter.calls == [("edit", selected, "Hazlo más formal.")]
    assert rig.typer.calls == [formal, (Key.BACKSPACE, len(formal)), selected]
    assert notifier.calls == [("Orfeo", "Ran dictate_edit"), ("Orfeo", "Deshecho: dictate_edit")]
    records = [
        repr(history.entries),
        caplog.text,
        repr(runner.calls),
        repr(notifier.calls),
        repr(outcomes),
    ]
    for record in records:
        for words in ("pásame", "informe", "Podría"):
            assert words not in record, (words, record)


def test_speech_rewrites_the_primary_selection_typed_over_or_copied() -> None:
    rig = Rig()
    speech = bootstrap.build_speech(rig.source, rig.detector, rig.transcriber)
    assert (type(speech.primary).__name__, type(speech.store).__name__) == (
        "PrimarySelection",
        "WlClipboardStore",
    )
    # Typed over, it is the same primary selection, where typing replaces it (D-125).
    assert type(speech.selection).__name__ == "ReplacedSelection"


def test_a_selection_rewritten_to_the_clipboard_is_put_back_and_reaches_no_record(
    plugin: Path, sock: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """D-125: nothing typed; "deshaz" puts the clipboard back; neither text is recorded."""
    selected, formal = "oye pásame el informe", "¿Podría enviarme el informe, por favor?"
    theirs = ClipboardContents("text/plain", "una contraseña copiada".encode())
    store = ScriptedClipboardStore(
        theirs, ClipboardContents("text/plain", formal.encode()), puts=(None,)
    )
    primary = ScriptedSelection(selected)
    rig = Rig(copies=[None], selection=ScriptedSelection(), primary=primary, store=store)
    history, runner, notifier = MemoryHistory(), ScriptedRunner(), ScriptedNotifier(None, None)
    rewriter = ScriptedRewriter(formal)
    build_executor = factory(plugin, runner=runner, notifier=notifier, history=history)

    async def scenario() -> list[Message]:
        async with running(
            build_executor,
            sock,
            speech=rig.speech,
            settings=tidying_settings(tmp_path),
            rewriter=rewriter,
        ):
            _ = await audio_ready(sock)
            watcher = await subscribed(sock)
            client = await Client.connect(sock)
            seen: list[Message] = []
            for audio, done in ((COPY_EDIT, "handled"), (UNDO, "undone")):
                _ = await press(client, rig, "command", audio)
                seen += await until_event(watcher, done)
            await client.close()
            await watcher.close()
            return seen

    seen = asyncio.run(scenario())
    outcomes = [m for m in seen if m["event"] in {"handled", "undone"}]
    assert [(m["event"], m["intent"]) for m in outcomes] == [
        ("handled", "dictate_edit"),
        ("undone", "undo"),
    ]
    # The tail is where the rewrite goes, not part of the instruction.
    assert rewriter.calls == [("edit", selected, "Hazlo más formal")]
    assert (rig.typer.calls, rig.clipboard.calls) == ([], [formal])
    assert store.calls == [("save",), ("save",), ("restore", theirs)]
    assert notifier.calls == [
        ("Orfeo", "Copiado al portapapeles: dictate_edit"),
        ("Orfeo", "Deshecho: dictate_edit"),
    ]
    records = [
        repr(history.entries),
        caplog.text,
        repr(runner.calls),
        repr(notifier.calls),
        repr(seen),
    ]
    for record in records:
        for words in ("pásame", "informe", "Podría", "contraseña"):
            assert words not in record, (words, record)
