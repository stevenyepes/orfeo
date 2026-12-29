"""The last answer read aloud on request (D-145): through the daemon's voice, whatever
`[tts]` says, under the voice's rules. The engine and the speaker are fakes that fail
on a call they were not given."""

import asyncio
from pathlib import Path

import pytest

from orfeo.domain.language import Language
from tests.fakes import HeldOutput, ManualScheduler, ScriptedVoices
from tests.integration.daemon_harness import (
    Client,
    Message,
    ask,
    events_named,
    running,
    until_event,
    write_plugin,
)
from tests.integration.test_daemon_voice import NO_TIMERS, VOICE, build, live, playing, voice
from tests.integration.test_daemon_wake import Files, Rig, settled

READ = "léela en voz alta"
WITHOUT_UI = '[tts]\nenabled = true\nwhen = "without_ui"\n'


@pytest.fixture
def sock(private_runtime: Path) -> Path:
    return private_runtime / "orfeo" / "orfeo.sock"


@pytest.fixture
def plugin(tmp_path: Path) -> Path:
    plugin = tmp_path / "plugin"
    plugin.mkdir()
    return write_plugin(plugin)


@pytest.mark.parametrize("config", ["", WITHOUT_UI])
def test_the_last_answer_is_read_aloud_on_request_whatever_tts_says(
    plugin: Path, sock: Path, tmp_path: Path, config: str
) -> None:
    settings = live(tmp_path, config)
    engine, output = ScriptedVoices(VOICE), HeldOutput(None)

    async def scenario() -> tuple[list[Message], Message]:
        async with running(
            build(plugin, settings, toasts=0),
            sock,
            settings=settings,
            scheduler=ManualScheduler(),
            voice=voice(engine, output),
        ):
            ui = await Client.connect(sock)
            await ui.ask({"cmd": "subscribe", "ui": True})
            _ = await ask(sock, {"cmd": "transcript", "text": "¿cuánto falta?"})
            read = await ask(sock, {"cmd": "transcript", "text": READ})
            await playing(output)
            output.playbacks[0].finish()
            seen = await until_event(ui, "speaking")
            seen += await until_event(ui, "speaking")
            await ui.close()
            return seen, read

    seen, read = asyncio.run(scenario())
    assert (read["ok"], read["outcome"], read["intent"]) == (True, "handled", "answer_say")
    assert engine.calls == [(NO_TIMERS, Language.ES, "ef_dora")]
    # The voice starts while the utterance is still being carried out.
    last = events_named(seen)[-3:]
    assert (last.count("handled"), last.count("speaking")) == (1, 2)
    assert [e for e in seen if e["event"] == "speaking"] == [
        {"event": "speaking", "state": "started", "lang": "es"},
        {"event": "speaking", "state": "done", "seconds": 0.5},
    ]


def test_with_no_voice_reading_aloud_fails_and_says_why(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    settings = live(tmp_path, "")

    async def scenario() -> Message:
        async with running(
            build(plugin, settings), sock, settings=settings, scheduler=ManualScheduler()
        ):
            _ = await ask(sock, {"cmd": "transcript", "text": "¿cuánto falta?"})
            return await ask(sock, {"cmd": "transcript", "text": READ})

    read = asyncio.run(scenario())
    assert (read["outcome"], read["detail"]) == ("failed", "no voice to read the answer with")


def test_with_nothing_shown_there_is_no_answer_to_read(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    settings = live(tmp_path, "")

    async def scenario() -> Message:
        async with running(
            build(plugin, settings, toasts=0),
            sock,
            settings=settings,
            voice=voice(ScriptedVoices(), HeldOutput()),
        ):
            return await ask(sock, {"cmd": "transcript", "text": "read it aloud"})

    read = asyncio.run(scenario())
    assert (read["outcome"], read["detail"]) == ("failed", "no answer to read")


def test_a_cancel_cuts_off_an_answer_read_on_request(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    settings = live(tmp_path, "")
    output = HeldOutput(None)

    async def scenario() -> tuple[Message, list[Message]]:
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
            _ = await ask(sock, {"cmd": "transcript", "text": READ})
            await playing(output)
            cancelled = await ask(sock, {"cmd": "ptt_cancel"})
            seen = await until_event(watcher, "speaking")
            seen += await until_event(watcher, "speaking")
            await watcher.close()
            return cancelled, seen

    cancelled, seen = asyncio.run(scenario())
    assert cancelled == {"ok": True, "discarded": 0, "silenced": True}
    assert seen[-1] == {"event": "speaking", "state": "stopped"}
    assert output.playbacks[0].stopped


def test_a_sessions_answer_is_read_whole_on_request(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    """Its turn's answer is said as its first sentence (D-137); asked, all of its prose."""
    settings = live(tmp_path, "")
    engine, output = ScriptedVoices(VOICE), HeldOutput(None)
    answer = "Hecho: el test pasa.\n\n```\nuv run pytest\n```\n\n- Cambié `fakes.py`"

    async def scenario() -> None:
        async with running(
            build(plugin, settings, toasts=0),
            sock,
            settings=settings,
            voice=voice(engine, output),
        ):
            request: Message = {"cmd": "turn_answered", "session": "gone", "answer": answer}
            assert (await ask(sock, request))["ok"] is True
            read = await ask(sock, {"cmd": "transcript", "text": READ})
            assert read["ok"] is True, read
            await playing(output)
            output.playbacks[0].finish()

    asyncio.run(scenario())
    assert engine.calls == [("Hecho: el test pasa. Cambié fakes.py.", Language.ES, "ef_dora")]


def test_an_answer_is_not_read_over_a_held_press(plugin: Path, sock: Path, tmp_path: Path) -> None:
    rig, files = Rig(), Files(tmp_path, "")
    settings = files.settings()

    async def scenario() -> Message:
        async with running(
            build(plugin, settings),
            sock,
            speech=rig.speech,
            settings=settings,
            scheduler=ManualScheduler(),
            voice=voice(ScriptedVoices(), HeldOutput()),
        ):
            _ = await settled(sock)
            client = await Client.connect(sock)
            _ = await ask(sock, {"cmd": "transcript", "text": "¿cuánto falta?"})
            assert (await client.ask({"cmd": "ptt_down", "mode": "command"}))["ok"] is True
            read = await ask(sock, {"cmd": "transcript", "text": READ})
            _ = await client.ask({"cmd": "ptt_cancel"})
            await client.close()
            return read

    read = asyncio.run(scenario())
    assert (read["outcome"], read["detail"]) == ("failed", "not while listening (command)")
