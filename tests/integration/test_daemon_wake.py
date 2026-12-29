"""Hands-free listening, profiles and live settings over the real socket (D-061). The
microphone, models, wake word detector, keyboard, commands and toasts are fakes;
config.toml and state.toml are real files in a temp dir."""

import asyncio
import logging
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path

import pytest
from typer.testing import CliRunner

from orfeo.adapters.config.toml_files import TomlConfig, TomlState
from orfeo.application.config import LiveSettings
from orfeo.application.execute import Executor
from orfeo.application.listen import Speech
from orfeo.application.ports import Failure, WakeWordDetector
from orfeo.domain.apps import window_focus_argv
from orfeo.domain.audio import Device
from orfeo.domain.autoprofile import Focus
from orfeo.domain.capture import Capture
from orfeo.domain.feedback import Earcon
from orfeo.entrypoints import cli
from orfeo.entrypoints.daemon import Overrides
from tests.fakes import (
    FixedFocus,
    FixedWindows,
    LoudDetector,
    MemoryHistory,
    PushSource,
    PushUsers,
    RecordingPlayer,
    ScriptedClipboard,
    ScriptedNotifier,
    ScriptedRunner,
    ScriptedTranscriber,
    ScriptedTyper,
    TriggerDetector,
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
from tests.integration.test_daemon_ptt import watching

TRIGGER = word(201, 0.1)
"""What the fake detector hears as the wake word."""
GAP = silence(0.3)
GREEN, RED, NONSENSE, HELLO, CONFIRM, MORE, NAME, QUESTION, MISHEARD = (
    word(n, 0.3) for n in (1, 2, 3, 4, 5, 6, 7, 8, 9)
)
REBOOT, POWEROFF = word(10, 0.3), word(11, 0.3)
ON_WINDOW = word(12, 0.3)
TEXTS: Mapping[bytes, str | Failure] = {
    TRIGGER + GAP + REBOOT: "Orfeo, reinicia el equipo.",
    TRIGGER + GAP + POWEROFF: "Hey Jarvis, shut down the computer.",
    TRIGGER + GAP + GREEN: "Orfeo, test probe green.",
    TRIGGER + GAP + RED: "Hey Jarvis, test probe red.",
    TRIGGER + GAP + NONSENSE: "Y entonces le dije que no.",
    TRIGGER + GAP + HELLO: "Orfeo, escribe hola mundo.",
    TRIGGER + GAP + MORE: "Orfeo, esto no es ninguna orden.",
    TRIGGER + GAP + NAME: "Hey Jarvis.",
    TRIGGER + GAP + QUESTION: "Orfeo, ¿cuánto falta?",
    TRIGGER + GAP + MISHEARD: "Or fair play.",
    TRIGGER + GAP + ON_WINDOW: "Orfeo, test probe window.",
    ON_WINDOW: "Test probe window.",
    CONFIRM: "Confirmo.",
    GREEN: "Test probe green.",
}
WAKE_ON = '[wake_word]\nenabled = true\nmodel = "fake"\n'
PROFILES = """
[profiles.gaming]
wake_word.enabled = false
earcons = false

[profiles.cpu]
stt.device = "cpu"
"""


@pytest.fixture
def sock(private_runtime: Path) -> Path:
    return private_runtime / "orfeo" / "orfeo.sock"


@pytest.fixture
def plugin(tmp_path: Path) -> Path:
    plugin = tmp_path / "plugin"
    plugin.mkdir()
    return write_plugin(plugin)


class Files:
    """config.toml and state.toml in a temp dir, and live settings over them."""

    def __init__(self, directory: Path, config: str = "") -> None:
        self.config: Path = directory / "config.toml"
        self.state: Path = directory / "state.toml"
        _ = self.config.write_text(config, encoding="utf-8")

    def settings(self) -> LiveSettings:
        return LiveSettings(TomlConfig(self.config), TomlState(self.state))


class Rig:
    def __init__(self, *, typed: Sequence[Failure | None] = ()) -> None:
        self.source: PushSource = PushSource()
        self.vad: LoudDetector = LoudDetector()
        self.transcriber: ScriptedTranscriber = ScriptedTranscriber(TEXTS)
        self.typer: ScriptedTyper = ScriptedTyper(*typed)
        self.detector: TriggerDetector = TriggerDetector()
        self.models: list[str] = []

    def speech(self) -> Speech:
        return Speech(
            source=self.source,
            detector=self.vad,
            transcriber=self.transcriber,
            typer=self.typer,
            clipboard=ScriptedClipboard(),
        )

    def wakeword(self, model: str) -> WakeWordDetector:
        self.models.append(model)
        return self.detector

    def speak(self, *audio: bytes) -> None:
        """Push audio as a microphone does: 0.1 s chunks."""
        pcm = b"".join(audio)
        for start in range(0, len(pcm), 3200):
            self.source.push(pcm[start : start + 3200])

    def utter(self, *audio: bytes) -> None:
        """Speak, then stay quiet long enough for the utterance to end."""
        self.speak(*audio, silence(1.0))


def never(model: str) -> WakeWordDetector:
    pytest.fail(f"loaded the wake word model {model!r}")


def build(
    plugin: Path,
    settings: LiveSettings,
    *,
    runs: Sequence[Failure | None] = (),
    toasts: Sequence[Failure | None] = (),
) -> Callable[[], Executor]:
    return factory(
        plugin,
        runner=ScriptedRunner(*runs),
        notifier=ScriptedNotifier(*toasts),
        history=MemoryHistory(),
        settings=settings,
    )


async def subscribed(sock: Path) -> Client:
    watcher = await Client.connect(sock)
    assert await watcher.ask({"cmd": "subscribe"}) == {"ok": True, "subscribed": True}
    return watcher


async def watched(users: PushUsers) -> None:
    for _ in range(200):
        if users.watching:
            return
        await asyncio.sleep(0.01)
    pytest.fail("the microphone's users were never watched")


async def settled(sock: Path, key: str = "wake_word") -> Message:
    """Status once neither audio nor the wake word is loading."""
    for _ in range(200):
        status = await ask(sock, {"cmd": "status"})
        if status["audio"] != "loading" and status[key] != "loading":
            return status
        await asyncio.sleep(0.01)
    pytest.fail("never finished loading")


MIC = "alsa_input.usb-mic"
CALL = Capture("Discord", "Discord", MIC, binary="Discord")
REMOTE = Capture("FreeRDP", "FreeRDP", MIC, binary="xfreerdp3")
OWN = Capture("Orfeo", "orfeo", MIC)


# --- hands-free commands ----------------------------------------------------------------


def test_a_wake_word_then_a_command_runs_it_and_opens_a_follow_up(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig, files = Rig(), Files(tmp_path, WAKE_ON)
    settings = files.settings()

    async def scenario() -> tuple[Message, list[Message], Message]:
        async with running(
            build(plugin, settings, runs=[None, None]),
            sock,
            speech=rig.speech,
            settings=settings,
            wakeword=rig.wakeword,
        ):
            ready = await settled(sock)
            watcher = await subscribed(sock)
            rig.utter(TRIGGER, GAP, GREEN)
            seen = await until_event(watcher, "follow_up")
            following = await ask(sock, {"cmd": "status"})
            rig.utter(GREEN)
            seen += await until_event(watcher, "ran")
            seen += await until_event(watcher, "follow_up")
            await watcher.close()
            return ready, seen, following

    ready, seen, following = asyncio.run(scenario())
    assert (ready["wake_word"], ready["profile"]) == ("asleep", "default")
    assert "wake_error" not in ready
    assert rig.models == ["fake"]
    assert events_named(seen) == [
        "wake",
        "transcribing",
        "heard",
        "ran",
        "follow_up",
        "transcribing",
        "heard",
        "ran",
        "follow_up",
    ]
    assert seen[1] == {"event": "transcribing", "mode": "wake", "seconds": 0.85}
    assert seen[2] == {"event": "heard", "text": "test probe green."}
    assert seen[4] == {"event": "follow_up", "open": True, "seconds": 4.0}
    assert following["wake_word"] == "following"


def test_a_red_intent_said_hands_free_still_waits_for_confirmation(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig, files = Rig(), Files(tmp_path, WAKE_ON)
    settings = files.settings()
    runner = ScriptedRunner(None)

    async def scenario() -> list[Message]:
        executor = factory(
            plugin,
            runner=runner,
            notifier=ScriptedNotifier(None, None),
            history=MemoryHistory(),
            settings=settings,
        )
        async with running(
            executor, sock, speech=rig.speech, settings=settings, wakeword=rig.wakeword
        ):
            _ = await settled(sock)
            watcher = await subscribed(sock)
            rig.utter(TRIGGER, GAP, RED)
            seen = await until_event(watcher, "follow_up")
            assert runner.calls == []
            rig.utter(CONFIRM)
            seen += await until_event(watcher, "confirmed")
            await watcher.close()
            return seen

    seen = asyncio.run(scenario())
    assert next(m for m in seen if m.get("event") == "pending")["intent"] == "probe_red"
    assert runner.calls == [("true",)]


def test_a_shipped_red_intent_said_hands_free_runs_only_once_confirmed(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    """A wake-word "reinicia el equipo" is held; anything but "confirmo" drops it, and
    only a confirmation runs it. The runner is a fake: nothing reboots."""
    rig, files = Rig(), Files(tmp_path, WAKE_ON)
    settings = files.settings()
    runner = ScriptedRunner(None)

    async def scenario() -> tuple[list[Message], list[Message], list[Message]]:
        executor = factory(
            plugin,
            runner=runner,
            notifier=ScriptedNotifier(None, None, None, None, None, None),
            history=MemoryHistory(),
            settings=settings,
        )
        async with running(
            executor, sock, speech=rig.speech, settings=settings, wakeword=rig.wakeword
        ):
            _ = await settled(sock)
            watcher = await subscribed(sock)
            rig.utter(TRIGGER, GAP, REBOOT)
            asked = await until_event(watcher, "follow_up")
            rig.utter(TRIGGER, GAP, NONSENSE)
            dropped = await until_event(watcher, "follow_up")
            assert runner.calls == []
            rig.utter(TRIGGER, GAP, POWEROFF)
            confirmed = await until_event(watcher, "follow_up")
            assert runner.calls == []
            rig.utter(CONFIRM)
            confirmed += await until_event(watcher, "confirmed")
            await watcher.close()
            return asked, dropped, confirmed

    asked, dropped, confirmed = asyncio.run(scenario())
    pending = next(m for m in asked if m.get("event") == "pending")
    assert (pending["intent"], pending["detail"]) == ("reboot", "reboot: systemctl reboot")
    assert next(m for m in dropped if m.get("event") == "cancelled")["intent"] == "reboot"
    assert next(m for m in confirmed if m.get("event") == "pending")["intent"] == "poweroff"
    assert runner.calls == [("systemctl", "poweroff")]


def test_an_utterance_without_the_wake_phrase_is_dropped_without_a_word(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig, files = Rig(), Files(tmp_path, WAKE_ON)
    settings = files.settings()

    async def scenario() -> tuple[list[Message], Message]:
        async with running(
            build(plugin, settings),
            sock,
            speech=rig.speech,
            settings=settings,
            wakeword=rig.wakeword,
        ):
            _ = await settled(sock)
            watcher = await subscribed(sock)
            rig.utter(TRIGGER, GAP, NONSENSE)
            seen = await until_event(watcher, "unaddressed")
            status = await ask(sock, {"cmd": "status"})
            await watcher.close()
            return seen, status

    seen, status = asyncio.run(scenario())
    assert events_named(seen) == ["wake", "transcribing", "unaddressed"]
    assert seen[-1] == {"event": "unaddressed", "reason": "no wake phrase"}
    assert "Y entonces" not in str(seen)
    assert status["wake_word"] == "asleep"


def test_a_dropped_utterance_logs_only_a_near_miss_of_the_wake_phrase(
    plugin: Path, sock: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    rig, files = Rig(), Files(tmp_path, WAKE_ON)
    settings = files.settings()

    async def scenario() -> None:
        async with running(
            build(plugin, settings),
            sock,
            speech=rig.speech,
            settings=settings,
            wakeword=rig.wakeword,
        ):
            _ = await settled(sock)
            watcher = await subscribed(sock)
            rig.utter(TRIGGER, GAP, NONSENSE)
            _ = await until_event(watcher, "unaddressed")
            rig.utter(TRIGGER, GAP, MISHEARD)
            _ = await until_event(watcher, "unaddressed")
            await watcher.close()

    with caplog.at_level(logging.INFO, logger="orfeo"):
        asyncio.run(scenario())
    assert "'or fair'" in caplog.text
    assert "play" not in caplog.text
    assert "entonces" not in caplog.text


def test_only_the_wake_phrase_says_it_was_heard_and_opens_a_follow_up(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig, files = Rig(), Files(tmp_path, WAKE_ON)
    settings = files.settings()

    async def scenario() -> list[Message]:
        async with running(
            build(plugin, settings),
            sock,
            speech=rig.speech,
            settings=settings,
            wakeword=rig.wakeword,
        ):
            _ = await settled(sock)
            watcher = await subscribed(sock)
            rig.utter(TRIGGER, GAP, NAME)
            seen = await until_event(watcher, "follow_up")
            await watcher.close()
            return seen

    seen = asyncio.run(scenario())
    assert events_named(seen) == ["wake", "transcribing", "addressed", "follow_up"]
    assert seen[2] == {"event": "addressed"}


def test_an_unknown_command_after_the_wake_word_is_not_understood(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig, files = Rig(), Files(tmp_path, WAKE_ON)
    settings = files.settings()
    notifier = ScriptedNotifier(None)

    async def scenario() -> list[Message]:
        executor = factory(
            plugin, runner=ScriptedRunner(), notifier=notifier, history=MemoryHistory()
        )
        async with running(
            executor, sock, speech=rig.speech, settings=settings, wakeword=rig.wakeword
        ):
            _ = await settled(sock)
            watcher = await subscribed(sock)
            rig.utter(TRIGGER, GAP, MORE)
            seen = await until_event(watcher, "follow_up")
            await watcher.close()
            return seen

    seen = asyncio.run(scenario())
    assert {"event": "no_match", "outcome": "no_match", "text": "esto no es ninguna orden."} in seen
    assert notifier.calls == [("No entendí", "«esto no es ninguna orden.»")]


def test_a_dictation_prefix_types_the_rest(plugin: Path, sock: Path, tmp_path: Path) -> None:
    rig, files = Rig(typed=[None]), Files(tmp_path, WAKE_ON)
    settings = files.settings()

    async def scenario() -> list[Message]:
        async with running(
            build(plugin, settings),
            sock,
            speech=rig.speech,
            settings=settings,
            wakeword=rig.wakeword,
        ):
            _ = await settled(sock)
            watcher = await subscribed(sock)
            rig.utter(TRIGGER, GAP, HELLO)
            seen = await until_event(watcher, "typed")
            await watcher.close()
            return seen

    seen = asyncio.run(scenario())
    assert seen[-1] == {"event": "typed", "outcome": "typed", "text": "hola mundo."}
    assert rig.typer.calls == ["hola mundo."]


def test_cancel_drops_a_hands_free_utterance_not_yet_carried_out(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig, files = Rig(), Files(tmp_path, WAKE_ON)
    settings = files.settings()
    gate = threading.Event()
    transcribe = rig.transcriber.transcribe

    def gated(pcm: bytes) -> str | Failure:
        if pcm.strip(b"\0"):
            assert gate.wait(5)
        return transcribe(pcm)

    def speech() -> Speech:
        return replace(rig.speech(), transcriber=Gated(gated))

    async def scenario() -> tuple[Message, list[Message], Message]:
        async with running(
            build(plugin, settings), sock, speech=speech, settings=settings, wakeword=rig.wakeword
        ):
            _ = await settled(sock)
            watcher = await subscribed(sock)
            rig.utter(TRIGGER, GAP, GREEN)
            _ = await until_event(watcher, "transcribing")
            cancelled = await ask(sock, {"cmd": "ptt_cancel"})
            seen = await until_event(watcher, "discarded")
            gate.set()
            status: Message = {}
            for _ in range(200):
                status = await ask(sock, {"cmd": "status"})
                if status["wake_word"] == "asleep":
                    break
                await asyncio.sleep(0.01)
            await watcher.close()
            return cancelled, seen, status

    cancelled, seen, status = asyncio.run(scenario())
    assert cancelled == {"ok": True, "discarded": 1}
    assert seen == [{"event": "discarded", "mode": "wake"}]
    assert status["wake_word"] == "asleep"


def test_a_wake_names_the_focused_windows_class_as_its_target(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    """D-143: the window as the order starts, for the OSD; the auto-rule is untouched."""
    rig, files, watch = Rig(), Files(tmp_path, WAKE_ON), Watch()
    settings = files.settings()

    async def scenario() -> tuple[list[Message], Message]:
        async with running(
            build(plugin, settings, runs=[None]),
            sock,
            speech=rig.speech,
            settings=settings,
            wakeword=rig.wakeword,
            focus_watch=watch,
        ):
            _ = await settled(sock)
            await watching(watch)
            watcher = await subscribed(sock)
            watch.show(Focus("firefox", fullscreen=True))
            rig.utter(TRIGGER, GAP, GREEN)
            seen = await until_event(watcher, "ran")
            status = await ask(sock, {"cmd": "status"})
            await watcher.close()
            return seen, status

    seen, status = asyncio.run(scenario())
    assert seen[0] == {"event": "wake", "target": "firefox"}
    assert (status["profile"], status["profile_auto"]) == ("default", False)


def test_a_wake_and_a_follow_up_act_on_the_window_focused_as_each_began(
    sock: Path, tmp_path: Path
) -> None:
    """D-166: the window at the wake, then the one as the follow-up was said, each focused
    again because the focus is elsewhere by the time it runs."""
    rig, files, watch = Rig(), Files(tmp_path, WAKE_ON), Watch()
    settings = files.settings()
    kitty, zen, foot = open_windows("kitty", "zen", "foot")
    plugin = tmp_path / "plugin"
    plugin.mkdir()
    window = {"probe_window": ("green", "run: ['true', 'window']\nthis_window: true")}
    runner = ScriptedRunner(None, None, None, None)
    executor = factory(
        write_plugin(plugin, PROBES | window),
        runner=runner,
        notifier=ScriptedNotifier(),
        history=MemoryHistory(),
        settings=settings,
        focus=FixedFocus(zen),
        windows=FixedWindows([zen, kitty, foot]),
    )

    async def scenario() -> None:
        async with running(
            executor,
            sock,
            speech=rig.speech,
            settings=settings,
            wakeword=rig.wakeword,
            focus_watch=watch,
        ):
            _ = await settled(sock)
            await watching(watch)
            watcher = await subscribed(sock)
            watch.show(Focus("kitty", fullscreen=False, address=kitty.address))
            rig.utter(TRIGGER, GAP, ON_WINDOW)
            _ = await until_event(watcher, "follow_up")
            watch.show(Focus("foot", fullscreen=False, address=foot.address))
            rig.utter(ON_WINDOW)
            _ = await until_event(watcher, "ran")
            await watcher.close()

    asyncio.run(scenario())
    assert runner.calls == [
        window_focus_argv(kitty),
        ("true", "window"),
        window_focus_argv(foot),
        ("true", "window"),
    ]


class Gated:
    def __init__(self, transcribe: Callable[[bytes], str | Failure]) -> None:
        self.transcribe: Callable[[bytes], str | Failure] = transcribe


def test_a_press_takes_the_microphone_from_the_wake_word(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig, files = Rig(), Files(tmp_path, WAKE_ON)
    settings = files.settings()

    async def scenario() -> tuple[list[Message], Message]:
        async with running(
            build(plugin, settings, runs=[None]),
            sock,
            speech=rig.speech,
            settings=settings,
            wakeword=rig.wakeword,
        ):
            _ = await settled(sock)
            watcher = await subscribed(sock)
            client = await Client.connect(sock)
            rig.speak(TRIGGER, GAP)
            seen = await until_event(watcher, "wake")
            assert (await client.ask({"cmd": "ptt_down", "mode": "command"}))["ok"] is True
            pressed = await client.ask({"cmd": "status"})
            rig.speak(GREEN)
            _ = await client.ask({"cmd": "ptt_up"})
            seen += await until_event(watcher, "ran")
            rig.speak(silence(1.0))
            status = await client.ask({"cmd": "status"})
            rig.speak(TRIGGER)
            seen += await until_event(watcher, "wake")
            await client.close()
            await watcher.close()
            return seen, pressed | {"after": status["wake_word"]}

    seen, status = asyncio.run(scenario())
    assert events_named(seen) == ["wake", "listening", "transcribing", "heard", "ran", "wake"]
    assert seen[2]["mode"] == "command"
    assert (status["wake_word"], status["after"]) == ("asleep", "asleep")


def test_latched_dictation_takes_the_microphone_and_types_even_the_wake_phrase(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig, files = Rig(typed=[None]), Files(tmp_path, WAKE_ON)
    settings = files.settings()

    async def scenario() -> tuple[list[Message], Message]:
        async with running(
            build(plugin, settings, runs=[None]),
            sock,
            speech=rig.speech,
            settings=settings,
            wakeword=rig.wakeword,
        ):
            _ = await settled(sock)
            watcher = await subscribed(sock)
            assert (await ask(sock, {"cmd": "latch"}))["latched"] is True
            rig.utter(TRIGGER, GAP, GREEN)
            seen = await until_event(watcher, "typed")
            latched = await ask(sock, {"cmd": "status"})
            assert (await ask(sock, {"cmd": "latch"}))["latched"] is False
            rig.utter(TRIGGER, GAP, GREEN)
            seen += await until_event(watcher, "ran")
            await watcher.close()
            return seen, latched

    seen, latched = asyncio.run(scenario())
    assert events_named(seen)[:4] == ["latched", "transcribing", "typed", "unlatched"]
    assert seen[1]["mode"] == "latched"
    assert rig.typer.calls == ["Orfeo, test probe green."]
    assert (latched["mode"], latched["wake_word"]) == ("latched", "asleep")
    assert events_named(seen)[4:6] == ["wake", "transcribing"]


def test_woken_but_nothing_said_gives_up(plugin: Path, sock: Path, tmp_path: Path) -> None:
    rig, files = Rig(), Files(tmp_path, WAKE_ON)
    settings = files.settings()
    sounds = RecordingPlayer()

    async def scenario() -> tuple[Message, list[Message], Message]:
        async with running(
            build(plugin, settings),
            sock,
            speech=rig.speech,
            settings=settings,
            wakeword=rig.wakeword,
            sounds=sounds,
        ):
            _ = await settled(sock)
            watcher = await subscribed(sock)
            rig.speak(TRIGGER)
            _ = await until_event(watcher, "wake")
            listening = await ask(sock, {"cmd": "status"})
            rig.speak(silence(3.5))
            seen = await until_event(watcher, "gave_up")
            after = await ask(sock, {"cmd": "status"})
            await watcher.close()
            return listening, seen, after

    listening, seen, after = asyncio.run(scenario())
    assert (listening["wake_word"], after["wake_word"]) == ("listening", "asleep")
    assert seen == [{"event": "gave_up"}]
    assert sounds.played == [Earcon.WAKE, Earcon.DROP]


def test_the_follow_up_window_closes_after_silence(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig, files = Rig(), Files(tmp_path, WAKE_ON)
    settings = files.settings()

    async def scenario() -> tuple[Message, list[Message]]:
        async with running(
            build(plugin, settings, runs=[None]),
            sock,
            speech=rig.speech,
            settings=settings,
            wakeword=rig.wakeword,
        ):
            _ = await settled(sock)
            watcher = await subscribed(sock)
            rig.utter(TRIGGER, GAP, GREEN)
            _ = await until_event(watcher, "follow_up")
            rig.speak(silence(4.5))
            seen = await until_event(watcher, "follow_up")
            status = await ask(sock, {"cmd": "status"})
            await watcher.close()
            return status, seen

    status, seen = asyncio.run(scenario())
    assert seen == [{"event": "follow_up", "open": False}]
    assert status["wake_word"] == "asleep"


# --- the wake word's own state -----------------------------------------------------------


def test_off_by_default_and_no_model_is_loaded(plugin: Path, sock: Path, tmp_path: Path) -> None:
    rig, files = Rig(), Files(tmp_path)
    settings = files.settings()

    async def scenario() -> Message:
        async with running(
            build(plugin, settings), sock, speech=rig.speech, settings=settings, wakeword=never
        ):
            status = await settled(sock)
            rig.speak(TRIGGER)
            return status

    status = asyncio.run(scenario())
    assert (status["audio"], status["wake_word"]) == ("ready", "off")
    assert rig.detector.fed == []


def test_a_wake_model_that_does_not_load_leaves_push_to_talk_working(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig, files = Rig(), Files(tmp_path, WAKE_ON)
    settings = files.settings()

    def broken(model: str) -> WakeWordDetector:
        msg = f"no stock wake word {model!r}"
        raise ValueError(msg)

    async def scenario() -> tuple[Message, list[Message]]:
        async with running(
            build(plugin, settings, runs=[None]),
            sock,
            speech=rig.speech,
            settings=settings,
            wakeword=broken,
        ):
            status = await settled(sock)
            watcher = await subscribed(sock)
            client = await Client.connect(sock)
            _ = await client.ask({"cmd": "ptt_down", "mode": "command"})
            rig.speak(GREEN)
            _ = await client.ask({"cmd": "ptt_up"})
            seen = await until_event(watcher, "ran")
            await client.close()
            await watcher.close()
            return status, seen

    status, seen = asyncio.run(scenario())
    assert status["wake_word"] == "failed"
    assert status["wake_error"] == "ValueError: no stock wake word 'fake'"
    assert status["audio"] == "ready"
    assert seen[-1]["intent"] == "probe_green"


def test_a_wake_word_that_breaks_while_listening_fails_alone(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig, files = Rig(), Files(tmp_path, WAKE_ON)
    settings = files.settings()

    class Exploding(TriggerDetector):
        def feed(self, pcm: bytes) -> Sequence[float]:  # noqa: ARG002 - fails whatever it gets
            raise RuntimeError("onnxruntime fell over")

    def exploding(model: str) -> WakeWordDetector:
        rig.models.append(model)
        return Exploding()

    async def scenario() -> tuple[list[Message], Message]:
        async with running(
            build(plugin, settings), sock, speech=rig.speech, settings=settings, wakeword=exploding
        ):
            _ = await settled(sock)
            watcher = await subscribed(sock)
            rig.speak(TRIGGER)
            seen = await until_event(watcher, "wake_word")
            status = await ask(sock, {"cmd": "status"}) | {"mic": rig.source.running}
            await watcher.close()
            return seen, status

    seen, status = asyncio.run(scenario())
    assert seen[-1] == {
        "event": "wake_word",
        "state": "failed",
        "enabled": True,
        "via": "audio",
        "detail": "RuntimeError: onnxruntime fell over",
    }
    assert (status["audio"], status["wake_word"], status["mic"]) == ("ready", "failed", True)


def test_without_audio_an_enabled_wake_word_has_failed(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    files = Files(tmp_path, WAKE_ON)
    settings = files.settings()

    async def scenario() -> Message:
        async with running(build(plugin, settings), sock, settings=settings, wakeword=never):
            return await ask(sock, {"cmd": "status"})

    status = asyncio.run(scenario())
    assert (status["wake_word"], status["wake_error"]) == ("failed", "audio is off")


def test_without_audio_the_wake_word_is_not_turned_on_by_voice(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    files = Files(tmp_path)
    settings = files.settings()

    async def scenario() -> tuple[Message, Message]:
        async with running(build(plugin, settings), sock, settings=settings, wakeword=never):
            on = await ask(sock, {"cmd": "transcript", "text": "activa la palabra de activación"})
            return on, await ask(sock, {"cmd": "status"})

    on, status = asyncio.run(scenario())
    assert (on["outcome"], on["detail"]) == ("failed", "no microphone: audio is off")
    assert status["wake_word"] == "off"
    assert not files.state.exists()


# --- switches by voice, by request and by reload ------------------------------------------


def test_the_wake_word_is_turned_on_and_off_by_voice_and_remembered(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig, files = Rig(), Files(tmp_path)
    settings = files.settings()

    async def scenario() -> tuple[list[Message], list[Message], str]:
        async with running(
            build(plugin, settings, toasts=[None, None, None]),
            sock,
            speech=rig.speech,
            settings=settings,
            wakeword=rig.wakeword,
        ):
            _ = await settled(sock)
            watcher = await subscribed(sock)
            on = await ask(sock, {"cmd": "transcript", "text": "activa la palabra de activación"})
            seen = await until_event(watcher, "handled")
            status = await settled(sock)
            saved = files.state.read_text(encoding="utf-8")
            off = await ask(sock, {"cmd": "transcript", "text": "stop listening"})
            seen += await until_event(watcher, "handled")
            saved += files.state.read_text(encoding="utf-8")
            fed = len(rig.detector.fed)
            rig.speak(TRIGGER, silence(0.5))
            assert len(rig.detector.fed) == fed
            _ = await ask(sock, {"cmd": "transcript", "text": "start listening"})
            again = await ask(sock, {"cmd": "status"})
            rig.speak(TRIGGER)
            seen += await until_event(watcher, "wake")
            await watcher.close()
            return [on, off, status, again], seen, saved

    (on, off, status, again), seen, saved = asyncio.run(scenario())
    assert (on["outcome"], on["detail"], off["detail"]) == (
        "handled",
        "wake word on",
        "wake word off",
    )
    assert status["wake_word"] == "asleep"
    assert saved.count("wake_word = ") == 2
    assert saved.index("wake_word = true") < saved.index("wake_word = false")
    wake_events = [m for m in seen if m.get("event") == "wake_word"]
    assert [(m["state"], m["via"]) for m in wake_events] == [
        ("loading", "voice"),
        ("asleep", "voice"),
        ("off", "voice"),
        ("asleep", "voice"),
    ]
    assert again["wake_word"] == "asleep"
    assert rig.models == ["hey_jarvis"]


def test_a_profile_switch_turns_off_a_wake_word_turned_on_by_voice(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig, files = Rig(), Files(tmp_path, PROFILES)
    settings = files.settings()
    sounds = RecordingPlayer()

    async def scenario() -> tuple[Message, list[Message], Message]:
        async with running(
            build(plugin, settings, toasts=[None, None]),
            sock,
            speech=rig.speech,
            settings=settings,
            wakeword=rig.wakeword,
            sounds=sounds,
        ):
            _ = await settled(sock)
            _ = await ask(sock, {"cmd": "transcript", "text": "enciende la escucha"})
            _ = await settled(sock)
            watcher = await subscribed(sock)
            switched = await ask(sock, {"cmd": "transcript", "text": "cambia al perfil gaming"})
            seen = await until_event(watcher, "handled")
            sounds.played.clear()
            _ = await ask(sock, {"cmd": "transcript", "text": "un dictado"})
            status = await ask(sock, {"cmd": "status"})
            await watcher.close()
            return switched, seen, status

    switched, seen, status = asyncio.run(scenario())
    assert switched["detail"] == "profile gaming"
    assert {"event": "profile", "name": "gaming", "auto": False} in seen
    assert {"event": "wake_word", "state": "off", "enabled": False, "via": "profile"} in seen
    assert (status["profile"], status["wake_word"]) == ("gaming", "off")
    assert files.state.read_text(encoding="utf-8").splitlines()[1:] == ['profile = "gaming"']
    assert sounds.played == []


def test_profiles_switch_by_request_and_name_what_waits_for_a_restart(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig, files = Rig(), Files(tmp_path, PROFILES)
    settings = files.settings()

    async def scenario() -> list[Message]:
        async with running(
            build(plugin, settings), sock, speech=rig.speech, settings=settings, wakeword=never
        ):
            _ = await settled(sock)
            return [
                await ask(sock, {"cmd": "profile"}),
                await ask(sock, {"cmd": "profile", "name": "cpu"}),
                await ask(sock, {"cmd": "profile", "name": "office"}),
                await ask(sock, {"cmd": "status"}),
            ]

    shown, cpu, unknown, status = asyncio.run(scenario())
    assert shown == {
        "ok": True,
        "profile": "default",
        "auto": False,
        "profiles": ["default", "cpu", "gaming"],
    }
    assert cpu == {
        "ok": True,
        "profile": "cpu",
        "auto": False,
        "profiles": ["default", "cpu", "gaming"],
        "restart": ["stt.device"],
    }
    assert unknown == {
        "ok": False,
        "error": "no profile 'office' in the config (known: default, cpu, gaming)",
    }
    assert status["profile"] == "cpu"


def test_chat_classes_a_profile_adds_wait_for_a_restart(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig, files = Rig(), Files(tmp_path, '[profiles.work]\ndictation.chat.classes = ["Beeper"]\n')
    settings = files.settings()

    async def scenario() -> Message:
        async with running(
            build(plugin, settings), sock, speech=rig.speech, settings=settings, wakeword=never
        ):
            _ = await settled(sock)
            return await ask(sock, {"cmd": "profile", "name": "work"})

    assert asyncio.run(scenario())["restart"] == ["dictation.chat.classes"]


def test_a_device_given_on_the_command_line_needs_no_restart(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig, files = Rig(), Files(tmp_path, PROFILES)
    settings = files.settings()

    async def scenario() -> Message:
        async with running(
            build(plugin, settings),
            sock,
            speech=rig.speech,
            settings=settings,
            overrides=Overrides(device=Device.CUDA),
        ):
            _ = await settled(sock)
            return await ask(sock, {"cmd": "profile", "name": "cpu"})

    assert "restart" not in asyncio.run(scenario())


def test_earcons_follow_the_profile_unless_the_command_line_says(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    files = Files(tmp_path, PROFILES)
    settings = files.settings()
    quiet, forced = RecordingPlayer(), RecordingPlayer()

    async def scenario(player: RecordingPlayer, overrides: Overrides) -> None:
        async with running(
            build(plugin, settings), sock, settings=settings, sounds=player, overrides=overrides
        ):
            _ = await ask(sock, {"cmd": "profile", "name": "gaming"})
            _ = await ask(sock, {"cmd": "transcript", "text": "un dictado"})
            _ = await ask(sock, {"cmd": "profile", "name": "default"})

    asyncio.run(scenario(quiet, Overrides()))
    asyncio.run(scenario(forced, Overrides(earcons=True)))
    assert quiet.played == []
    assert forced.played == [Earcon.TROUBLE]


def test_reload_applies_a_new_config_and_refuses_a_broken_one(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig, files = Rig(), Files(tmp_path)
    settings = files.settings()

    async def scenario() -> tuple[Message, Message, Message, list[Message]]:
        async with running(
            build(plugin, settings),
            sock,
            speech=rig.speech,
            settings=settings,
            wakeword=rig.wakeword,
        ):
            _ = await settled(sock)
            watcher = await subscribed(sock)
            _ = files.config.write_text("earcons = 1\n", encoding="utf-8")
            broken = await ask(sock, {"cmd": "reload"})
            kept = await ask(sock, {"cmd": "status"})
            _ = files.config.write_text(WAKE_ON + PROFILES, encoding="utf-8")
            reloaded = await ask(sock, {"cmd": "reload"})
            seen = await until_event(watcher, "reloaded")
            await watcher.close()
            return broken, kept, reloaded, seen

    broken, kept, reloaded, seen = asyncio.run(scenario())
    assert broken == {
        "ok": False,
        "error": "config.toml has problems; keeping the settings in force",
        "problems": [f"{files.config}: earcons: Input should be a valid boolean"],
    }
    assert kept["wake_word"] == "off"
    assert reloaded["ok"] is True
    assert reloaded["profile"] == "default"
    assert {"event": "wake_word", "state": "loading", "enabled": True, "via": "reload"} in seen
    assert rig.models == ["fake"]


def test_reload_names_a_profile_that_is_gone(plugin: Path, sock: Path, tmp_path: Path) -> None:
    files = Files(tmp_path, PROFILES)
    _ = files.state.write_text('profile = "gaming"\n', encoding="utf-8")
    settings = files.settings()

    async def scenario() -> Message:
        async with running(build(plugin, settings), sock, settings=settings):
            _ = files.config.write_text("", encoding="utf-8")
            return await ask(sock, {"cmd": "reload"})

    reloaded = asyncio.run(scenario())
    assert reloaded["profile"] == "default"
    assert reloaded["warnings"] == [
        "profile 'gaming' is not in the config (known: default); using default"
    ]


def test_a_profile_added_by_reload_can_be_named_by_voice(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    files = Files(tmp_path)
    settings = files.settings()

    async def scenario() -> tuple[Message, Message]:
        async with running(build(plugin, settings, toasts=[None]), sock, settings=settings):
            before = await ask(sock, {"cmd": "transcript", "text": "perfil gaming"})
            _ = files.config.write_text(PROFILES, encoding="utf-8")
            _ = await ask(sock, {"cmd": "reload"})
            after = await ask(sock, {"cmd": "transcript", "text": "perfil gaming"})
            return before, after

    before, after = asyncio.run(scenario())
    assert before == {"ok": True, "outcome": "no_match"}
    assert (after["outcome"], after["detail"]) == ("handled", "profile gaming")


# --- orfeo profile ------------------------------------------------------------------------


def test_orfeo_profile_shows_and_switches_through_the_daemon(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    files = Files(tmp_path, PROFILES)
    settings = files.settings()

    async def scenario() -> list[tuple[int, str, str]]:
        async with running(build(plugin, settings), sock, settings=settings):
            results: list[tuple[int, str, str]] = []
            for args in (["profile"], ["profile", "gaming"], ["profile", "office"]):
                result = await asyncio.to_thread(CliRunner().invoke, cli.app, args)
                results.append((result.exit_code, result.stdout, result.stderr))
            return results

    shown, gaming, office = asyncio.run(scenario())
    assert shown == (0, "* default\n  cpu\n  gaming\n", "")
    assert gaming == (0, "  default\n  cpu\n* gaming\n", "")
    assert office[0] == 1
    assert "no profile 'office' in the config" in office[2]


def test_orfeo_profile_without_a_daemon_says_so() -> None:
    result = CliRunner().invoke(cli.app, ["profile"])
    assert result.exit_code == 1
    assert "the daemon is not running" in result.stderr


def test_the_profile_request_needs_settings(plugin: Path, sock: Path) -> None:
    async def scenario() -> Message:
        executor = factory(
            plugin, runner=ScriptedRunner(), notifier=ScriptedNotifier(), history=MemoryHistory()
        )
        async with running(executor, sock):
            return await ask(sock, {"cmd": "profile"})

    assert asyncio.run(scenario()) == {
        "ok": False,
        "error": "this daemon runs without config.toml settings",
    }


# --- another app holds the microphone (D-109) -----------------------------------------


def wake_states(seen: Sequence[Message]) -> list[tuple[object, object, object]]:
    return [
        (m["state"], m["via"], m.get("paused_by")) for m in seen if m.get("event") == "wake_word"
    ]


def test_another_app_recording_pauses_the_wake_word_until_it_stops(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig, files, users = Rig(), Files(tmp_path, WAKE_ON), PushUsers()
    settings = files.settings()

    async def scenario() -> tuple[list[Message], Message, list[Message]]:
        async with running(
            build(plugin, settings),
            sock,
            speech=rig.speech,
            settings=settings,
            wakeword=rig.wakeword,
            microphone_users=users,
        ):
            _ = await settled(sock)
            watcher = await subscribed(sock)
            users.push(OWN, CALL)
            seen = await until_event(watcher, "wake_word")
            paused = await ask(sock, {"cmd": "status"})
            fed = len(rig.detector.fed)
            rig.speak(TRIGGER, silence(0.5))
            assert len(rig.detector.fed) == fed
            users.push(OWN, CALL)
            users.push(OWN)
            seen += await until_event(watcher, "wake_word")
            rig.speak(TRIGGER)
            seen += await until_event(watcher, "wake")
            await watcher.close()
            return seen, paused, [await ask(sock, {"cmd": "status"})]

    seen, paused, (resumed,) = asyncio.run(scenario())
    assert wake_states(seen) == [
        ("paused", "microphone", ["Discord"]),
        ("asleep", "microphone", None),
    ]
    assert (paused["wake_word"], paused["wake_paused_by"]) == ("paused", ["Discord"])
    assert "wake_error" not in paused
    assert "wake_paused_by" not in resumed
    assert users.stopped


def test_push_to_talk_still_works_while_the_wake_word_is_paused(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig, files, users = Rig(), Files(tmp_path, WAKE_ON), PushUsers()
    settings = files.settings()

    async def scenario() -> list[Message]:
        async with running(
            build(plugin, settings, runs=[None]),
            sock,
            speech=rig.speech,
            settings=settings,
            wakeword=rig.wakeword,
            microphone_users=users,
        ):
            _ = await settled(sock)
            watcher = await subscribed(sock)
            users.push(CALL)
            seen = await until_event(watcher, "wake_word")
            assert (await ask(sock, {"cmd": "ptt_down", "mode": "command"}))["ok"]
            rig.speak(GREEN)
            assert (await ask(sock, {"cmd": "ptt_up"}))["ok"]
            seen += await until_event(watcher, "ran")
            await watcher.close()
            return seen

    assert events_named(asyncio.run(scenario()))[-1] == "ran"


def test_ignored_apps_and_pause_for_apps_off_leave_the_wake_word_listening(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig, users = Rig(), PushUsers()
    files = Files(tmp_path, WAKE_ON + 'ignore_apps = ["XFREERDP3"]\n')
    settings = files.settings()

    async def scenario() -> tuple[Message, Message, list[Message]]:
        async with running(
            build(plugin, settings),
            sock,
            speech=rig.speech,
            settings=settings,
            wakeword=rig.wakeword,
            microphone_users=users,
        ):
            _ = await settled(sock)
            watcher = await subscribed(sock)
            users.push(OWN, REMOTE)
            ignored = await ask(sock, {"cmd": "status"})
            users.push(OWN, REMOTE, CALL)
            seen = await until_event(watcher, "wake_word")
            _ = files.config.write_text(WAKE_ON + "pause_for_apps = false\n", encoding="utf-8")
            assert (await ask(sock, {"cmd": "reload"}))["ok"]
            seen += await until_event(watcher, "wake_word")
            off = await ask(sock, {"cmd": "status"})
            await watcher.close()
            return ignored, off, seen

    ignored, off, seen = asyncio.run(scenario())
    assert ignored["wake_word"] == "asleep"
    assert off["wake_word"] == "asleep"
    assert wake_states(seen) == [
        ("paused", "microphone", ["Discord"]),
        ("asleep", "reload", None),
    ]


def test_an_app_recording_does_not_retry_a_wake_model_that_failed(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig, files, users = Rig(), Files(tmp_path, WAKE_ON), PushUsers()
    settings = files.settings()
    loads: list[str] = []

    def broken(model: str) -> WakeWordDetector:
        loads.append(model)
        msg = f"no stock wake word {model!r}"
        raise ValueError(msg)

    async def scenario() -> Message:
        async with running(
            build(plugin, settings),
            sock,
            speech=rig.speech,
            settings=settings,
            wakeword=broken,
            microphone_users=users,
        ):
            _ = await settled(sock)
            users.push(CALL)
            users.push()
            for _ in range(20):
                await asyncio.sleep(0.01)
            return await ask(sock, {"cmd": "status"})

    status = asyncio.run(scenario())
    assert status["wake_word"] == "failed"
    assert loads == ["fake"]


def test_an_app_recording_while_the_wake_word_is_off_changes_nothing(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig, files, users = Rig(), Files(tmp_path), PushUsers()
    settings = files.settings()

    async def scenario() -> Message:
        async with running(
            build(plugin, settings),
            sock,
            speech=rig.speech,
            settings=settings,
            wakeword=never,
            microphone_users=users,
        ):
            _ = await settled(sock)
            await watched(users)
            users.push(CALL)
            return await ask(sock, {"cmd": "status"})

    status = asyncio.run(scenario())
    assert status["wake_word"] == "off"
    assert "wake_paused_by" not in status


def test_a_watch_that_does_not_start_leaves_the_wake_word_listening(
    plugin: Path, sock: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    rig, files = Rig(), Files(tmp_path, WAKE_ON)
    users = PushUsers(Failure("pactl: program not found"))
    settings = files.settings()

    async def scenario() -> Message:
        async with running(
            build(plugin, settings),
            sock,
            speech=rig.speech,
            settings=settings,
            wakeword=rig.wakeword,
            microphone_users=users,
        ):
            return await settled(sock)

    with caplog.at_level(logging.WARNING):
        status = asyncio.run(scenario())
    assert status["wake_word"] == "asleep"
    assert "will not pause for other apps: pactl: program not found" in caplog.text


def test_the_microphone_on_another_source_than_the_config_names_is_logged(
    plugin: Path, sock: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    rig, users = Rig(), PushUsers()
    files = Files(tmp_path, '[audio]\nsource = "orfeo.echo-cancel"\n')
    settings = files.settings()

    async def scenario() -> Message:
        async with running(
            build(plugin, settings),
            sock,
            speech=rig.speech,
            settings=settings,
            wakeword=never,
            microphone_users=users,
        ):
            _ = await settled(sock)
            await watched(users)
            users.push(OWN)
            users.push(OWN, CALL)
            _ = await ask(sock, {"cmd": "status"})
            _ = files.config.write_text('[audio]\nsource = "other"\n', encoding="utf-8")
            return await ask(sock, {"cmd": "reload"})

    with caplog.at_level(logging.INFO):
        reloaded = asyncio.run(scenario())
    warned = [r for r in caplog.records if "not orfeo.echo-cancel" in r.getMessage()]
    assert len(warned) == 1
    assert f"records from {MIC}, not orfeo.echo-cancel ([audio] source)" in warned[0].getMessage()
    assert reloaded["restart"] == ["audio.source"]
