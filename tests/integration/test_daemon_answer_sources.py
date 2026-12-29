"""The panel's answer read aloud, and a short web answer's sources opened in the panel
(D-147), through the daemon: what the events carry, what is said, what is recorded.
The engine, the speaker and the web answerer are fakes that fail on a call they were
not given."""

import asyncio
from pathlib import Path

import pytest

from orfeo.application.ports import Answer
from orfeo.domain.language import Language
from orfeo.domain.providers import Trust
from tests.fakes import (
    HeldOutput,
    ManualScheduler,
    MemoryHistory,
    ScriptedNotifier,
    ScriptedRunner,
    ScriptedVoices,
)
from tests.integration.daemon_harness import (
    Client,
    Message,
    ask,
    factory,
    running,
    until_event,
    write_plugin,
)
from tests.integration.test_daemon_llm import SENT_SOURCES, SOURCES, WEATHER
from tests.integration.test_daemon_voice import VOICE, build, live, playing, voice
from tests.unit.application.test_execute_ask_web import ScriptedWebAnswers

READ_PANEL = "lee la respuesta del panel"
SEARCH = "busca en internet el tiempo en Bogotá"


@pytest.fixture
def sock(private_runtime: Path) -> Path:
    return private_runtime / "orfeo" / "orfeo.sock"


@pytest.fixture
def plugin(tmp_path: Path) -> Path:
    plugin = tmp_path / "plugin"
    plugin.mkdir()
    return write_plugin(plugin)


def test_the_panels_button_reads_the_panels_answer_after_a_newer_short_one(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    """A session's answer opens the panel; a short reply reaches the OSD after it. The
    panel's button reads the panel's, "léela en voz alta" the newer one (D-145)."""
    settings = live(tmp_path, "")
    engine, output = ScriptedVoices(VOICE), HeldOutput(None)
    answer = "Hecho: el test pasa.\n\n```\nuv run pytest\n```"

    async def scenario() -> Message:
        async with running(
            build(plugin, settings, toasts=0),
            sock,
            settings=settings,
            scheduler=ManualScheduler(),
            voice=voice(engine, output),
        ):
            ui = await Client.connect(sock)
            await ui.ask({"cmd": "subscribe", "ui": True})
            request: Message = {"cmd": "turn_answered", "session": "gone", "answer": answer}
            assert (await ask(sock, request))["ok"] is True
            short = await ask(sock, {"cmd": "transcript", "text": "¿cuánto falta?"})
            assert short["outcome"] == "answered", short
            read = await ask(sock, {"cmd": "transcript", "text": READ_PANEL})
            await playing(output)
            output.playbacks[0].finish()
            _ = await until_event(ui, "speaking")
            _ = await until_event(ui, "speaking")
            await ui.close()
            return read

    read = asyncio.run(scenario())
    assert (read["ok"], read["outcome"], read["intent"]) == (True, "handled", "answer_say_panel")
    assert engine.calls == [("Hecho: el test pasa.", Language.ES, "ef_dora")]


def test_showing_the_sources_opens_the_web_answer_in_the_panel_and_records_none(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    """The event carries the answer as the panel shows it; the response, the history
    and the earlier `answered` response carry nothing new (D-127, D-139)."""
    settings = live(tmp_path, "")
    history = MemoryHistory()
    engine, output = ScriptedVoices(VOICE), HeldOutput(None)
    build_ = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(),
        history=history,
        settings=settings,
        web=ScriptedWebAnswers(Answer(WEATHER, Trust.LAN, sources=SOURCES)),
    )

    async def scenario() -> tuple[Message, Message]:
        async with running(
            build_,
            sock,
            settings=settings,
            scheduler=ManualScheduler(),
            voice=voice(engine, output),
        ):
            ui = await Client.connect(sock)
            await ui.ask({"cmd": "subscribe", "ui": True})
            _ = await ask(sock, {"cmd": "transcript", "text": SEARCH})
            _ = await until_event(ui, "answered")
            shown = await ask(sock, {"cmd": "transcript", "text": "show me the sources"})
            [event] = [e for e in await until_event(ui, "handled") if e["event"] == "handled"]
            read = await ask(sock, {"cmd": "transcript", "text": READ_PANEL})
            assert read["outcome"] == "handled", read
            await playing(output)
            output.playbacks[0].finish()
            await ui.close()
            return shown, event

    shown, event = asyncio.run(scenario())
    assert (shown["outcome"], shown["intent"], "panel" in shown) == (
        "handled",
        "answer_sources",
        False,
    )
    assert event["panel"] == {
        "intent": "ask_web",
        "question": SEARCH,
        "answer": WEATHER,
        "lang": "es",
        "sources": SENT_SOURCES,
        "trust": "lan",
    }
    # The panel's button now reads the answer the panel shows, in its own language.
    assert engine.calls == [(WEATHER, Language.ES, "ef_dora")]
    assert [(e.intent_id, e.detail) for e in history.entries] == [
        ("ask_web", "answered"),
        ("answer_sources", "showed the sources"),
        ("answer_say_panel", "read the answer aloud"),
    ]
    recorded = repr(history.entries)
    for said in ("tiempo.example", "clima.example", "El tiempo en Bogotá", WEATHER):
        assert said not in recorded


def test_with_no_web_answer_there_are_no_sources_to_show(plugin: Path, sock: Path) -> None:
    build_ = factory(
        plugin, runner=ScriptedRunner(), notifier=ScriptedNotifier(), history=MemoryHistory()
    )

    async def scenario() -> tuple[Message, list[Message]]:
        async with running(build_, sock):
            ui = await Client.connect(sock)
            await ui.ask({"cmd": "subscribe", "ui": True})
            shown = await ask(sock, {"cmd": "transcript", "text": "muestra las fuentes"})
            seen = await until_event(ui, "failed")
            await ui.close()
            return shown, seen

    shown, seen = asyncio.run(scenario())
    assert (shown["outcome"], shown["detail"]) == ("failed", "no sources to show")
    assert all("panel" not in e for e in seen)
