"""The popout's toggles behind the daemon (D-142): the voice and the earcons switched by
voice and remembered in state.toml, the scene in force, and the microphone's source in
`status`. The engine, the speaker and the desktop commands are fakes."""

import asyncio
import tomllib
from pathlib import Path

import pytest

from orfeo.adapters.config.toml_files import TomlConfig, TomlState
from orfeo.application.config import LiveSettings
from orfeo.application.ports import Failure
from orfeo.application.voice import Narrator
from orfeo.domain.feedback import Earcon
from orfeo.domain.language import Language
from orfeo.domain.voice import Sound
from orfeo.entrypoints.daemon import Overrides
from tests.fakes import (
    HeldOutput,
    MemoryHistory,
    PushUsers,
    RecordingPlayer,
    ScriptedNotifier,
    ScriptedRunner,
    ScriptedVoices,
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
from tests.integration.test_daemon_wake import MIC, OWN, Rig, never, settled, watched

DND_ON = ("dms", "ipc", "call", "notifications", "enableDoNotDisturbIndefinitely")
PROFILES = """
[profiles.gaming]
earcons = false

[profiles.quiet]
tts.enabled = false
"""


@pytest.fixture
def sock(private_runtime: Path) -> Path:
    return private_runtime / "orfeo" / "orfeo.sock"


@pytest.fixture
def plugin(tmp_path: Path) -> Path:
    plugin = tmp_path / "plugin"
    plugin.mkdir()
    return write_plugin(plugin)


def live(tmp_path: Path, config: str = PROFILES) -> LiveSettings:
    path = tmp_path / "config.toml"
    _ = path.write_text(config, encoding="utf-8")
    return LiveSettings(TomlConfig(path), TomlState(tmp_path / "state.toml"))


def saved(tmp_path: Path) -> dict[str, object]:
    path = tmp_path / "state.toml"
    return tomllib.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


class FailingEngine:
    """A `Synthesizer` whose model is not there: every load fails, and it never speaks."""

    def __init__(self) -> None:
        self.loads: int = 0

    def synthesize(self, text: str, language: Language, voice: str) -> Sound | Failure:
        pytest.fail(f"unexpected synthesis of {text!r} in {language} by {voice}")

    def load(self) -> Failure | None:
        self.loads += 1
        return Failure("kokoro: not pulled (orfeo models pull kokoro)")


async def said(sock: Path, text: str) -> tuple[Message, list[Message], Message]:
    """The transcript's response, the events up to its outcome, and `status` after."""
    watcher = await Client.connect(sock)
    _ = await watcher.ask({"cmd": "subscribe"})
    answer = await ask(sock, {"cmd": "transcript", "text": text})
    seen = await until_event(watcher, str(answer["outcome"]))
    await watcher.close()
    return answer, seen, await ask(sock, {"cmd": "status"})


async def loaded(engine: ScriptedVoices | FailingEngine) -> None:
    for _ in range(200):
        if engine.loads:
            return
        await asyncio.sleep(0.01)
    pytest.fail("the voice was never warmed")


# --- status ----------------------------------------------------------------------------


def test_status_says_the_toggles_and_the_scenes_in_force(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    settings = live(tmp_path, '[scenes.cine]\nprofile = "gaming"\nphrases = ["cine"]\n' + PROFILES)
    build = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(),
        history=MemoryHistory(),
        settings=settings,
    )

    async def scenario() -> Message:
        async with running(build, sock, settings=settings, sounds=RecordingPlayer()):
            return await ask(sock, {"cmd": "status"})

    status = asyncio.run(scenario())
    assert (status["voice"], status["sounds"], status["sounds_forced"]) == (False, True, False)
    assert status["scenes"] == ["cine", "focus", "gaming", "work"]
    assert status["scene_phrases"] == {
        "cine": "cine",
        "focus": "concentración",
        "gaming": "juego",
        "work": "trabajo",
    }
    for absent in ("scene", "source", "source_in_use", "voice_error"):
        assert absent not in status


def test_status_names_the_configured_source_and_the_one_in_use(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig, users = Rig(), PushUsers()
    settings = live(tmp_path, '[audio]\nsource = "orfeo.echo-cancel"\n')
    build = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(),
        history=MemoryHistory(),
        settings=settings,
    )

    async def scenario() -> tuple[Message, Message]:
        async with running(
            build,
            sock,
            speech=rig.speech,
            settings=settings,
            wakeword=never,
            microphone_users=users,
        ):
            before = await settled(sock)
            await watched(users)
            users.push(OWN)
            for _ in range(200):
                after = await ask(sock, {"cmd": "status"})
                if "source_in_use" in after:
                    return before, after
                await asyncio.sleep(0.01)
            pytest.fail("the source in use never showed")

    before, after = asyncio.run(scenario())
    assert before["source"] == "orfeo.echo-cancel"
    assert "source_in_use" not in before
    assert (after["source"], after["source_in_use"]) == ("orfeo.echo-cancel", MIC)


# --- the voice -------------------------------------------------------------------------


def test_the_voice_is_turned_on_by_voice_warmed_remembered_and_published(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    settings = live(tmp_path)
    engine = ScriptedVoices()
    build = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(None),
        history=MemoryHistory(),
        settings=settings,
    )

    async def scenario() -> tuple[Message, Message, list[Message], Message]:
        async with running(
            build, sock, settings=settings, voice=Narrator(engine, HeldOutput(), tail=0)
        ):
            before = await ask(sock, {"cmd": "status"})
            answer, seen, after = await said(sock, "activa la voz")
            await loaded(engine)
            return before, answer, seen, after

    before, answer, seen, after = asyncio.run(scenario())
    assert before["voice"] is False
    assert (answer["outcome"], answer["intent"], answer["detail"]) == (
        "handled",
        "voice_on",
        "voice on",
    )
    assert {"event": "voice", "enabled": True, "via": "voice"} in seen
    assert after["voice"] is True
    assert saved(tmp_path) == {"tts": True}
    assert engine.loads == 1
    # Remembered: a daemon started afresh reads it back from state.toml.
    assert live(tmp_path).effective.settings.tts.enabled is True


def test_without_a_voice_engine_the_voice_is_not_turned_on(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    settings = live(tmp_path)
    build = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(),
        history=MemoryHistory(),
        settings=settings,
    )

    async def scenario() -> tuple[Message, list[Message], Message]:
        async with running(build, sock, settings=settings):
            return await said(sock, "turn the voice on")

    answer, seen, status = asyncio.run(scenario())
    assert answer["outcome"] == "failed"
    assert answer["detail"] == "no voice engine: this daemon has none to say answers with"
    assert "voice" not in events_named(seen)
    assert status["voice"] is False
    assert saved(tmp_path) == {}


def test_a_voice_that_fails_to_load_says_so_in_an_event_and_in_status(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    settings = live(tmp_path)
    engine = FailingEngine()
    build = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(None),
        history=MemoryHistory(),
        settings=settings,
    )

    async def scenario() -> tuple[list[Message], Message]:
        async with running(
            build, sock, settings=settings, voice=Narrator(engine, HeldOutput(), tail=0)
        ):
            watcher = await Client.connect(sock)
            _ = await watcher.ask({"cmd": "subscribe"})
            _ = await ask(sock, {"cmd": "transcript", "text": "activa la voz"})
            seen = await until_event(watcher, "voice")
            seen += await until_event(watcher, "voice")
            await watcher.close()
            return seen, await ask(sock, {"cmd": "status"})

    seen, status = asyncio.run(scenario())
    failed = [m for m in seen if m.get("event") == "voice"][-1]
    assert failed == {
        "event": "voice",
        "enabled": True,
        "state": "failed",
        "via": "voice",
        "detail": "kokoro: not pulled (orfeo models pull kokoro)",
    }
    assert status["voice_error"] == "kokoro: not pulled (orfeo models pull kokoro)"


def test_the_voice_turned_off_stops_saying_answers_and_a_profile_switch_drops_it(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    settings = live(tmp_path, "[tts]\nenabled = true\n" + PROFILES)
    engine = ScriptedVoices()
    build = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(None, None, None),
        history=MemoryHistory(),
        settings=settings,
    )

    async def scenario() -> tuple[Message, Message, Message]:
        async with running(
            build, sock, settings=settings, voice=Narrator(engine, HeldOutput(), tail=0)
        ):
            _, _, off = await said(sock, "desactiva la voz")
            _, _, back = await said(sock, "vuelve al perfil normal")
            _, _, quiet = await said(sock, "cambia al perfil quiet")
            return off, back, quiet

    off, back, quiet = asyncio.run(scenario())
    assert off["voice"] is False
    assert back["voice"] is True
    assert quiet["voice"] is False
    assert saved(tmp_path) == {"profile": "quiet"}


# --- the earcons -----------------------------------------------------------------------


def test_the_sounds_are_silenced_by_voice_and_come_back(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    settings, player = live(tmp_path), RecordingPlayer()
    build = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(None, None),
        history=MemoryHistory(),
        settings=settings,
    )

    async def scenario() -> tuple[list[Message], Message, list[Earcon], Message]:
        async with running(build, sock, settings=settings, sounds=player):
            _, seen, off = await said(sock, "silencia los sonidos")
            quiet = list(player.played)
            _, _, on = await said(sock, "turn the sounds on")
            return seen, off, quiet, on

    seen, off, quiet, on = asyncio.run(scenario())
    assert {"event": "sounds", "enabled": False, "via": "voice", "forced": False} in seen
    assert off["sounds"] is False
    # The heard event sounds nothing anyway; the outcome came after the switch, silent.
    assert quiet == []
    assert on["sounds"] is True
    assert player.played == [Earcon.SUCCESS]
    assert saved(tmp_path) == {"earcons": True}


def test_sounds_pinned_by_the_command_line_are_not_switched_by_voice(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    settings = live(tmp_path)
    build = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(),
        history=MemoryHistory(),
        settings=settings,
    )

    async def scenario() -> tuple[Message, list[Message], Message]:
        async with running(build, sock, settings=settings, overrides=Overrides(earcons=False)):
            return await said(sock, "activa los sonidos")

    answer, seen, status = asyncio.run(scenario())
    assert answer["outcome"] == "failed"
    assert answer["detail"] == "sounds are pinned off by orfeo daemon --no-sounds"
    assert "sounds" not in events_named(seen)
    assert (status["sounds"], status["sounds_forced"]) == (False, True)
    assert saved(tmp_path) == {}


def test_without_earcons_written_the_sounds_are_not_turned_on(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    settings = live(tmp_path)
    build = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(),
        history=MemoryHistory(),
        settings=settings,
    )

    async def scenario() -> tuple[Message, list[Message], Message]:
        async with running(build, sock, settings=settings):
            return await said(sock, "enciende los pitidos")

    answer, _, status = asyncio.run(scenario())
    assert answer["detail"] == "no earcons: they could not be written at start"
    assert status["sounds"] is False


# --- the scene -------------------------------------------------------------------------


def test_the_scene_applied_is_in_status_while_its_profile_is_in_force(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    settings = live(tmp_path)
    runner = ScriptedRunner(None)
    build = factory(
        plugin,
        runner=runner,
        notifier=ScriptedNotifier(None, None),
        history=MemoryHistory(),
        settings=settings,
    )

    async def scenario() -> tuple[Message, Message]:
        async with running(build, sock, settings=settings, sounds=RecordingPlayer()):
            _, _, gaming = await said(sock, "modo juego")
            _, _, left = await said(sock, "vuelve al perfil normal")
            return gaming, left

    gaming, left = asyncio.run(scenario())
    assert runner.calls == [DND_ON]
    assert (gaming["scene"], gaming["profile"]) == ("gaming", "gaming")
    assert "scene" not in left


def test_a_scene_without_a_profile_stays_until_the_profile_changes(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    settings = live(tmp_path)
    build = factory(
        plugin,
        runner=ScriptedRunner(None, None),
        notifier=ScriptedNotifier(None, None, None, None),
        history=MemoryHistory(),
        settings=settings,
    )

    async def scenario() -> tuple[Message, Message, Message, Message]:
        async with running(build, sock, settings=settings):
            _, _, focus = await said(sock, "modo concentración")
            _, _, still = await said(sock, "pon el volumen a 50")
            _, _, gone = await said(sock, "cambia al perfil gaming")
            _, _, back = await said(sock, "vuelve al perfil normal")
            return focus, still, gone, back

    focus, still, gone, back = asyncio.run(scenario())
    assert (focus["scene"], focus["profile"]) == ("focus", "default")
    assert still["scene"] == "focus"
    assert "scene" not in gone
    # Back on the profile it was applied in, it is still over: the profile changed.
    assert (back["profile"], "scene" in back) == ("default", False)


def test_a_scene_that_fails_is_not_the_scene_in_force(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    settings = live(tmp_path)
    build = factory(
        plugin,
        runner=ScriptedRunner(Failure("dms: not running")),
        notifier=ScriptedNotifier(),
        history=MemoryHistory(),
        settings=settings,
    )

    async def scenario() -> Message:
        async with running(build, sock, settings=settings):
            _, _, status = await said(sock, "gaming mode")
            return status

    status = asyncio.run(scenario())
    assert status["profile"] == "gaming"
    assert "scene" not in status
