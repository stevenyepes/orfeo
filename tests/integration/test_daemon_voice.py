"""Answers said aloud in the daemon (D-096). The engine and the speaker are fakes: a
voice plays until the test finishes or cuts it."""

import asyncio
import threading
from collections.abc import Callable
from pathlib import Path
from typing import final

import pytest

from orfeo.adapters.config.toml_files import TomlConfig, TomlState
from orfeo.application.config import LiveSettings
from orfeo.application.execute import Executor
from orfeo.application.ports import ClipboardReader, Failure
from orfeo.application.voice import Narrator
from orfeo.domain.clipboard import Copied, CopiedText, Held
from orfeo.domain.language import Language
from orfeo.domain.voice import Sound
from tests.fakes import (
    HeldOutput,
    ManualClock,
    ManualScheduler,
    MemoryHistory,
    ScriptedAnswers,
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
from tests.integration.test_daemon_wake import (
    GAP,
    GREEN,
    QUESTION,
    TRIGGER,
    WAKE_ON,
    Files,
    Rig,
    settled,
    subscribed,
)

VOICE = Sound(bytes(24_000), 24_000)
NO_TIMERS = "No hay ningún temporizador."
TTS_ON = "[tts]\nenabled = true\n"


@pytest.fixture
def sock(private_runtime: Path) -> Path:
    return private_runtime / "orfeo" / "orfeo.sock"


@pytest.fixture
def plugin(tmp_path: Path) -> Path:
    plugin = tmp_path / "plugin"
    plugin.mkdir()
    return write_plugin(plugin)


def live(tmp_path: Path, config: str) -> LiveSettings:
    path = tmp_path / "config.toml"
    _ = path.write_text(config, encoding="utf-8")
    return LiveSettings(TomlConfig(path), TomlState(tmp_path / "state.toml"))


def build(
    plugin: Path,
    settings: LiveSettings,
    *,
    toasts: int = 1,
    clipboard: ClipboardReader | None = None,
    clock: ManualClock | None = None,
) -> Callable[[], Executor]:
    return factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(*[None] * toasts),
        history=MemoryHistory(),
        settings=settings,
        clipboard=clipboard,
        clock=clock,
    )


class Copies:
    """A clipboard that holds each copy in turn; one read too many fails the test."""

    def __init__(self, *copies: Copied) -> None:
        self._copies: list[Copied] = list(copies)

    def read(self) -> Copied:
        if not self._copies:
            pytest.fail("unexpected read of the clipboard")
        return self._copies.pop(0)


def voice(engine: ScriptedVoices, output: HeldOutput) -> Narrator:
    return Narrator(engine, output, tail=0)


async def playing(output: HeldOutput) -> None:
    assert await asyncio.to_thread(output.started.acquire, timeout=5), "nothing was said"


def test_an_answer_is_said_in_its_language(plugin: Path, sock: Path, tmp_path: Path) -> None:
    settings = live(tmp_path, TTS_ON)
    engine, output = ScriptedVoices(VOICE), HeldOutput(None)

    async def scenario() -> tuple[list[Message], Message, Message]:
        async with running(
            build(plugin, settings),
            sock,
            settings=settings,
            scheduler=ManualScheduler(),
            voice=voice(engine, output),
        ):
            watcher = await Client.connect(sock)
            await watcher.ask({"cmd": "subscribe"})
            _ = await ask(sock, {"cmd": "transcript", "text": "¿cuánto falta?"})
            await playing(output)
            speaking = await ask(sock, {"cmd": "status"})
            output.playbacks[0].finish()
            seen = await until_event(watcher, "speaking")
            seen += await until_event(watcher, "speaking")
            after = await ask(sock, {"cmd": "status"})
            await watcher.close()
            return seen, speaking, after

    seen, speaking, after = asyncio.run(scenario())
    assert engine.calls == [(NO_TIMERS, Language.ES, "ef_dora")]
    assert events_named(seen) == ["heard", "answered", "speaking", "speaking"]
    assert seen[-2:] == [
        {"event": "speaking", "state": "started", "lang": "es"},
        {"event": "speaking", "state": "done", "seconds": 0.5},
    ]
    assert (speaking["speaking"], after["speaking"]) == (True, False)


def test_tts_is_off_by_default(plugin: Path, sock: Path, tmp_path: Path) -> None:
    settings = live(tmp_path, "")
    engine = ScriptedVoices(VOICE)

    async def scenario() -> Message:
        async with running(
            build(plugin, settings),
            sock,
            settings=settings,
            scheduler=ManualScheduler(),
            voice=voice(engine, HeldOutput(None)),
        ):
            answer = await ask(sock, {"cmd": "transcript", "text": "¿cuánto falta?"})
            await asyncio.sleep(0.1)
            return answer

    assert asyncio.run(scenario())["answer"] == NO_TIMERS
    assert engine.calls == []


def test_without_ui_says_nothing_while_a_ui_shows_the_answer(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    settings = live(tmp_path, '[tts]\nenabled = true\nwhen = "without_ui"\n')
    engine = ScriptedVoices(VOICE)

    async def scenario() -> Message:
        async with running(
            build(plugin, settings, toasts=0),
            sock,
            settings=settings,
            scheduler=ManualScheduler(),
            voice=voice(engine, HeldOutput(None)),
        ):
            ui = await Client.connect(sock)
            await ui.ask({"cmd": "subscribe", "ui": True})
            answer = await ask(sock, {"cmd": "transcript", "text": "¿cuánto falta?"})
            await asyncio.sleep(0.1)
            await ui.close()
            return answer

    assert asyncio.run(scenario())["answer"] == NO_TIMERS
    assert engine.calls == []


def test_copied_text_is_never_said_aloud(plugin: Path, sock: Path, tmp_path: Path) -> None:
    settings = live(tmp_path, TTS_ON)
    engine, output = ScriptedVoices(VOICE), HeldOutput(None)
    clipboard = Copies(CopiedText("hunter2"), Held.EMPTY)

    async def scenario() -> tuple[Message, Message]:
        async with running(
            build(plugin, settings, toasts=2, clipboard=clipboard),
            sock,
            settings=settings,
            voice=voice(engine, output),
        ):
            secret = await ask(sock, {"cmd": "transcript", "text": "¿qué tengo copiado?"})
            await asyncio.sleep(0.1)
            empty = await ask(sock, {"cmd": "transcript", "text": "¿qué tengo copiado?"})
            await playing(output)
            output.playbacks[0].finish()
            return secret, empty

    secret, empty = asyncio.run(scenario())
    assert "hunter2" in str(secret["answer"])
    assert engine.calls == [(str(empty["answer"]), Language.ES, "ef_dora")]


def test_a_timer_going_off_is_said(plugin: Path, sock: Path, tmp_path: Path) -> None:
    settings = live(tmp_path, TTS_ON + 'voices = { es = "em_alex" }\n')
    clock, scheduler = ManualClock(), ManualScheduler()
    engine, output = ScriptedVoices(VOICE), HeldOutput(None)

    async def scenario() -> None:
        async with running(
            build(plugin, settings, toasts=2, clock=clock),
            sock,
            settings=settings,
            scheduler=scheduler,
            voice=voice(engine, output),
        ):
            said = "recuérdame en 20 minutos sacar la ropa"
            _ = await ask(sock, {"cmd": "transcript", "text": said})
            clock.advance(20 * 60)
            scheduler.ring()
            await playing(output)
            output.playbacks[0].finish()

    asyncio.run(scenario())
    assert engine.calls == [("sacar la ropa", Language.ES, "em_alex")]


def test_a_cancel_cuts_the_voice_off(plugin: Path, sock: Path, tmp_path: Path) -> None:
    settings = live(tmp_path, TTS_ON)
    output = HeldOutput(None)

    async def scenario() -> tuple[Message, list[Message], Message]:
        async with running(
            build(plugin, settings),
            sock,
            settings=settings,
            scheduler=ManualScheduler(),
            voice=voice(ScriptedVoices(VOICE), output),
        ):
            watcher = await Client.connect(sock)
            await watcher.ask({"cmd": "subscribe"})
            _ = await ask(sock, {"cmd": "transcript", "text": "¿cuánto falta?"})
            await playing(output)
            cancelled = await ask(sock, {"cmd": "ptt_cancel"})
            seen = await until_event(watcher, "speaking")
            seen += await until_event(watcher, "speaking")
            again = await ask(sock, {"cmd": "ptt_cancel"})
            await watcher.close()
            return cancelled, seen, again

    cancelled, seen, again = asyncio.run(scenario())
    assert cancelled == {"ok": True, "discarded": 0, "silenced": True}
    assert seen[-1] == {"event": "speaking", "state": "stopped"}
    assert output.playbacks[0].stopped
    assert again == {"ok": False, "error": "nothing to cancel"}


def test_a_profile_without_tts_cuts_the_voice_off(plugin: Path, sock: Path, tmp_path: Path) -> None:
    settings = live(tmp_path, TTS_ON + "[profiles.gaming]\ntts.enabled = false\n")
    output = HeldOutput(None)

    async def scenario() -> None:
        async with running(
            build(plugin, settings),
            sock,
            settings=settings,
            scheduler=ManualScheduler(),
            voice=voice(ScriptedVoices(VOICE), output),
        ):
            _ = await ask(sock, {"cmd": "transcript", "text": "¿cuánto falta?"})
            await playing(output)
            assert (await ask(sock, {"cmd": "profile", "name": "gaming"}))["ok"]

    asyncio.run(scenario())
    assert output.playbacks[0].stopped


def test_a_failed_voice_is_logged_and_reported(
    plugin: Path, sock: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    settings = live(tmp_path, TTS_ON)
    broke = Failure("pw-play: program not found")

    async def scenario() -> list[Message]:
        async with running(
            build(plugin, settings),
            sock,
            settings=settings,
            scheduler=ManualScheduler(),
            voice=voice(ScriptedVoices(VOICE), HeldOutput(broke)),
        ):
            watcher = await Client.connect(sock)
            await watcher.ask({"cmd": "subscribe"})
            _ = await ask(sock, {"cmd": "transcript", "text": "¿cuánto falta?"})
            seen = await until_event(watcher, "speaking")
            seen += await until_event(watcher, "speaking")
            await watcher.close()
            return seen

    seen = asyncio.run(scenario())
    assert seen[-1] == {"event": "speaking", "state": "failed", "detail": str(broke)}
    assert "answer not said: pw-play: program not found" in caplog.text


def test_tts_on_without_an_engine_says_so_at_start(
    plugin: Path, sock: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    settings = live(tmp_path, TTS_ON)

    async def scenario() -> Message:
        async with running(build(plugin, settings), sock, settings=settings):
            return await ask(sock, {"cmd": "status"})

    assert asyncio.run(scenario())["speaking"] is False
    assert "tts is on (start), but there is no voice" in caplog.text


@final
class Unloadable(ScriptedVoices):
    def load(self) -> Failure | None:
        self.loads += 1
        return Failure("kokoro-82m-v1.0 is missing onnx/model.onnx")


@pytest.mark.parametrize("case", [(TTS_ON, 1), ("", 0)])
def test_the_voice_loads_at_start_only_when_tts_is_on(
    plugin: Path,
    sock: Path,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    case: tuple[str, int],
) -> None:
    config, loads = case
    settings = live(tmp_path, config)
    engine = Unloadable()

    async def scenario() -> None:
        async with running(
            build(plugin, settings, toasts=0),
            sock,
            settings=settings,
            voice=voice(engine, HeldOutput()),
        ):
            for _ in range(100):
                if engine.loads >= loads and "voice not loaded" in caplog.text:
                    break
                await asyncio.sleep(0.01)

    asyncio.run(scenario())
    assert engine.loads == loads
    said = "voice not loaded (start): kokoro-82m-v1.0 is missing onnx/model.onnx"
    assert (said in caplog.text) == bool(loads)


def test_an_answer_to_a_hands_free_question_is_said(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig, files = Rig(), Files(tmp_path, WAKE_ON + TTS_ON)
    settings = files.settings()
    engine, output = ScriptedVoices(VOICE), HeldOutput(None)

    async def scenario() -> list[Message]:
        async with running(
            build(plugin, settings),
            sock,
            speech=rig.speech,
            settings=settings,
            wakeword=rig.wakeword,
            scheduler=ManualScheduler(),
            voice=voice(engine, output),
        ):
            _ = await settled(sock)
            watcher = await subscribed(sock)
            rig.utter(TRIGGER, GAP, QUESTION)
            await playing(output)
            output.playbacks[0].finish()
            seen = await until_event(watcher, "speaking")
            seen += await until_event(watcher, "speaking")
            await watcher.close()
            return seen

    seen = asyncio.run(scenario())
    assert engine.calls == [(NO_TIMERS, Language.ES, "ef_dora")]
    assert seen[-1] == {"event": "speaking", "state": "done", "seconds": 0.5}


# --- the wake word does not hear Orfeo's voice ------------------------------------------


def test_the_wake_word_is_deaf_while_orfeo_speaks(plugin: Path, sock: Path, tmp_path: Path) -> None:
    rig, files = Rig(), Files(tmp_path, WAKE_ON + TTS_ON)
    settings = files.settings()
    output = HeldOutput(None)

    async def scenario() -> list[Message]:
        async with running(
            factory(
                plugin,
                runner=ScriptedRunner(None),
                notifier=ScriptedNotifier(None),
                history=MemoryHistory(),
                settings=settings,
            ),
            sock,
            speech=rig.speech,
            settings=settings,
            wakeword=rig.wakeword,
            scheduler=ManualScheduler(),
            voice=voice(ScriptedVoices(VOICE), output),
        ):
            _ = await settled(sock)
            watcher = await subscribed(sock)
            _ = await ask(sock, {"cmd": "transcript", "text": "¿cuánto falta?"})
            await playing(output)
            fed = len(rig.detector.fed)
            rig.utter(TRIGGER, GAP, GREEN)
            assert len(rig.detector.fed) == fed, "the wake word heard Orfeo speak"
            output.playbacks[0].finish()
            seen = await until_event(watcher, "speaking")
            seen += await until_event(watcher, "speaking")
            rig.utter(TRIGGER, GAP, GREEN)
            seen += await until_event(watcher, "ran")
            await watcher.close()
            return seen

    seen = asyncio.run(scenario())
    named = events_named(seen)
    assert named.index("wake") > named.index("speaking")
    assert named.count("wake") == 1


def test_a_long_answer_is_said_whole_without_its_headings(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    settings = live(tmp_path, TTS_ON)
    engine, output = ScriptedVoices(VOICE, VOICE), HeldOutput(None, None)
    long = "# Canberra\n\nCanberra se fundó en 1913. Es la capital.\n\n## Después\n\nMás texto."
    build_ = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(None),
        history=MemoryHistory(),
        settings=settings,
        answers=ScriptedAnswers(explanations=[long]),
    )

    async def scenario() -> None:
        async with running(build_, sock, settings=settings, voice=voice(engine, output)):
            said = "explícame en detalle la historia de Canberra"
            _ = await ask(sock, {"cmd": "transcript", "text": said})
            await playing(output)
            output.playbacks[0].finish()
            await playing(output)
            output.playbacks[1].finish()

    asyncio.run(scenario())
    assert engine.calls == [
        ("Canberra se fundó en 1913.", Language.ES, "ef_dora"),
        ("Es la capital. Más texto.", Language.ES, "ef_dora"),
    ]


# --- the follow-up window after a spoken answer (D-106) ---------------------------------


async def heard_hands_free(watcher: Client) -> list[Message]:
    """Events until the follow-up utterance ran, or was dropped for want of "Orfeo"."""
    seen: list[Message] = []
    while not seen or seen[-1].get("event") not in {"ran", "unaddressed"}:
        seen.append(await watcher.receive())
    return seen


def hands_free(plugin: Path, settings: LiveSettings) -> Callable[[], Executor]:
    """One green command runs and one toast is shown, no more."""
    return factory(
        plugin,
        runner=ScriptedRunner(None),
        notifier=ScriptedNotifier(None),
        history=MemoryHistory(),
        settings=settings,
    )


def test_the_follow_up_window_opens_when_the_voice_ends(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    """Making the voice takes longer than the window and the voice lasts longer still:
    none of it counts, and the follow-up said right after needs no wake word."""
    rig, files = Rig(), Files(tmp_path, WAKE_ON + TTS_ON)
    settings = files.settings()
    gate, output = threading.Event(), HeldOutput(None)

    async def scenario() -> tuple[list[Message], list[Message]]:
        async with running(
            hands_free(plugin, settings),
            sock,
            speech=rig.speech,
            settings=settings,
            wakeword=rig.wakeword,
            scheduler=ManualScheduler(),
            voice=voice(ScriptedVoices(VOICE, gate=gate), output),
        ):
            _ = await settled(sock)
            watcher = await subscribed(sock)
            rig.utter(TRIGGER, GAP, QUESTION)
            before = await until_event(watcher, "speaking")
            rig.speak(silence(5.0))
            gate.set()
            await playing(output)
            rig.speak(silence(6.0))
            output.playbacks[0].finish()
            before += await until_event(watcher, "speaking")
            before += await until_event(watcher, "follow_up")
            rig.utter(GREEN)
            after = await heard_hands_free(watcher)
            await watcher.close()
            return before, after

    before, after = asyncio.run(scenario())
    named = events_named(before)
    assert named.count("follow_up") == 1
    assert named.index("follow_up") > named.index("speaking") + 1
    assert before[-1] == {"event": "follow_up", "open": True, "seconds": 4.0}
    assert events_named(after)[-1] == "ran"


def test_without_tts_the_follow_up_window_opens_at_the_answer(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig, files = Rig(), Files(tmp_path, WAKE_ON)
    settings = files.settings()

    async def scenario() -> tuple[list[Message], Message, list[Message]]:
        async with running(
            hands_free(plugin, settings),
            sock,
            speech=rig.speech,
            settings=settings,
            wakeword=rig.wakeword,
            scheduler=ManualScheduler(),
            voice=voice(ScriptedVoices(), HeldOutput()),
        ):
            _ = await settled(sock)
            watcher = await subscribed(sock)
            rig.utter(TRIGGER, GAP, QUESTION)
            before = await until_event(watcher, "follow_up")
            status = await ask(sock, {"cmd": "status"})
            rig.speak(silence(3.0))
            rig.utter(GREEN)
            after = await heard_hands_free(watcher)
            await watcher.close()
            return before, status, after

    before, status, after = asyncio.run(scenario())
    assert "speaking" not in events_named(before)
    assert before[-1] == {"event": "follow_up", "open": True, "seconds": 4.0}
    assert status["wake_word"] == "following"
    assert events_named(after)[-1] == "ran"


def test_a_press_cutting_the_answer_off_opens_no_window(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig, files = Rig(), Files(tmp_path, WAKE_ON + TTS_ON)
    settings = files.settings()
    output = HeldOutput(None)

    async def scenario() -> tuple[list[Message], Message]:
        async with running(
            hands_free(plugin, settings),
            sock,
            speech=rig.speech,
            settings=settings,
            wakeword=rig.wakeword,
            scheduler=ManualScheduler(),
            voice=voice(ScriptedVoices(VOICE), output),
        ):
            _ = await settled(sock)
            watcher = await subscribed(sock)
            client = await Client.connect(sock)
            rig.utter(TRIGGER, GAP, QUESTION)
            await playing(output)
            assert (await client.ask({"cmd": "ptt_down", "mode": "command"}))["ok"] is True
            seen = await until_event(watcher, "speaking")
            seen += await until_event(watcher, "speaking")
            rig.speak(GAP, GREEN)
            _ = await client.ask({"cmd": "ptt_up"})
            seen += await until_event(watcher, "ran")
            rig.speak(silence(1.0))
            status = await client.ask({"cmd": "status"})
            await client.close()
            await watcher.close()
            return seen, status

    seen, status = asyncio.run(scenario())
    assert {"event": "speaking", "state": "stopped"} in seen
    assert "follow_up" not in events_named(seen)
    assert status["wake_word"] == "asleep"
