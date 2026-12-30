"""The slot LLM behind the daemon (v0.2): its matches are marked, risk still governs them,
and a model never answers a confirmation. The model is a scripted fake."""

import asyncio
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

from orfeo.adapters.config.toml_files import TomlConfig, TomlState
from orfeo.application.config import LiveSettings
from orfeo.application.execute import Executor
from orfeo.application.llm_matcher import NONE, LayerChoice, LayerModels
from orfeo.application.ports import Answer, ChatModel, Failure, Json
from orfeo.domain.catalog import Layer
from orfeo.domain.history import Outcome
from orfeo.domain.language import Language
from orfeo.domain.providers import Fallback, LayerSettings, Provider, ProviderKind, Trust
from orfeo.domain.search import Source
from orfeo.entrypoints import cli
from orfeo.entrypoints.bootstrap import Builtins
from tests.factories import OLLAMA
from tests.fakes import (
    MemoryHistory,
    RecordingPicks,
    ScriptedAnswers,
    ScriptedChat,
    ScriptedNotifier,
    ScriptedRunner,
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
from tests.integration.test_cli_run import BUILTINS
from tests.unit.application.test_execute_ask_web import ScriptedWebAnswers


@pytest.fixture
def sock(private_runtime: Path) -> Path:
    return private_runtime / "orfeo" / "orfeo.sock"


@pytest.fixture
def plugin(tmp_path: Path) -> Path:
    return write_plugin(tmp_path)


def slot_of(chat: ChatModel) -> LayerModels:
    choice = LayerChoice(LayerSettings("ollama", "gemma4"), OLLAMA)
    return LayerModels(lambda: choice, lambda _p, _m: chat)


def build(
    plugin: Path, chat: ChatModel, *, runs: int = 0, history: MemoryHistory | None = None
) -> Callable[[], Executor]:
    return factory(
        plugin,
        runner=ScriptedRunner(*([None] * runs)),
        notifier=ScriptedNotifier(*([None] * 4)),
        history=MemoryHistory() if history is None else history,
        window=timedelta(seconds=5),
        slot=slot_of(chat),
    )


async def say(sock: Path, *texts: str) -> list[Message]:
    client = await Client.connect(sock)
    try:
        return [await client.ask({"cmd": "transcript", "text": text}) for text in texts]
    finally:
        await client.close()


def test_a_slot_model_that_fails_says_why_on_the_no_match(plugin: Path, sock: Path) -> None:
    """A refused request (a prompt past the model's context) was a silent "no entendí"."""
    history = MemoryHistory()
    chat = ScriptedChat(Failure("ollama: HTTP 400: the prompt is longer than the context length"))

    async def scenario() -> tuple[Message, list[Message]]:
        async with running(build(plugin, chat, history=history), sock):
            watcher = await Client.connect(sock)
            assert (await watcher.ask({"cmd": "subscribe"}))["subscribed"] is True
            (answer,) = await say(sock, "algo que ninguna plantilla oye")
            events = await until_event(watcher, "no_match")
            await watcher.close()
            return answer, events

    answer, events = asyncio.run(scenario())
    why = "slot LLM: ollama: HTTP 400: the prompt is longer than the context length"
    assert answer == {"ok": True, "outcome": "no_match", "detail": why}
    assert events[-1]["detail"] == why
    assert [(e.outcome, e.detail) for e in history.entries] == [(Outcome.NO_MATCH, why)]


def test_a_match_the_templates_missed_runs_marked_llm(plugin: Path, sock: Path) -> None:
    history = MemoryHistory()
    chat = ScriptedChat({"intent": "probe_green", "language": "en"})

    async def scenario() -> list[Message]:
        async with running(build(plugin, chat, runs=1, history=history), sock):
            answers = await say(sock, "give the green probe a go")
            client = await Client.connect(sock)
            answers.append(await client.ask({"cmd": "history", "limit": 1}))
            await client.close()
            return answers

    ran, listed = asyncio.run(scenario())
    assert ran == {
        "ok": True,
        "outcome": "ran",
        "intent": "probe_green",
        "argv": ["true"],
        "layer": "llm",
        "trust": "local",
    }
    assert [(e.intent_id, e.layer) for e in history.entries] == [("probe_green", Layer.LLM)]
    assert listed["entries"] == [
        {
            "at": history.entries[0].at.isoformat(),
            "text": "give the green probe a go",
            "outcome": "ran",
            "intent": "probe_green",
            "argv": ["true"],
            "detail": None,
            "meta": None,
            "layer": "llm",
            "repeatable": True,
            "label": "test probe green",
        }
    ]


HOMELAB = Provider(
    name="homelab", kind=ProviderKind.OLLAMA, base_url="http://10.0.0.5:11434", trust=Trust.LAN
)


def test_an_event_names_the_trust_of_the_fallback_that_answered(plugin: Path, sock: Path) -> None:
    down = ScriptedChat(Failure("ollama: ConnectError at http://127.0.0.1:11434/api/chat"))
    lan = ScriptedChat({"intent": "probe_green", "language": "en"})
    settings = LayerSettings("ollama", "gemma4", fallback=(Fallback("homelab", "gemma4"),))
    choice = LayerChoice(settings, OLLAMA, (HOMELAB,))
    slot = LayerModels(lambda: choice, lambda provider, _: lan if provider is HOMELAB else down)
    executor = factory(
        plugin,
        runner=ScriptedRunner(None),
        notifier=ScriptedNotifier(),
        history=MemoryHistory(),
        window=timedelta(seconds=5),
        slot=slot,
    )

    async def scenario() -> list[Message]:
        async with running(executor, sock):
            return await say(sock, "give the green probe a go")

    assert asyncio.run(scenario()) == [
        {
            "ok": True,
            "outcome": "ran",
            "intent": "probe_green",
            "argv": ["true"],
            "layer": "llm",
            "trust": "lan",
        }
    ]


def test_a_template_match_never_asks_the_model(plugin: Path, sock: Path) -> None:
    async def scenario() -> list[Message]:
        async with running(build(plugin, ScriptedChat(), runs=1), sock):
            return await say(sock, "test probe green")

    assert asyncio.run(scenario()) == [
        {"ok": True, "outcome": "ran", "intent": "probe_green", "argv": ["true"]}
    ]


def test_a_red_intent_from_the_model_still_waits_for_confirmation(plugin: Path, sock: Path) -> None:
    chat = ScriptedChat({"intent": "probe_red", "language": "es"})

    async def scenario() -> list[Message]:
        async with running(build(plugin, chat, runs=1), sock):
            return await say(sock, "haz la sonda roja", "confirmo")

    asked, confirmed = asyncio.run(scenario())
    assert (asked["outcome"], asked["layer"]) == ("pending", "llm")
    assert confirmed["outcome"] == "ran"
    assert "layer" not in confirmed


def test_the_model_cannot_confirm_a_pending_red_action(plugin: Path, sock: Path) -> None:
    chat = ScriptedChat(
        {"intent": "probe_red", "language": "es"}, {"intent": "confirm", "language": "es"}
    )

    async def scenario() -> list[Message]:
        async with running(build(plugin, chat), sock):
            return await say(sock, "haz la sonda roja", "dale, venga")

    asked, answered = asyncio.run(scenario())
    assert asked["outcome"] == "pending"
    assert answered == {
        "ok": True,
        "outcome": "cancelled",
        "intent": "probe_red",
        "detail": "cancelled probe_red",
    }


SLOT_CONFIG = """
[providers.ollama]
kind = "ollama"
base_url = "http://127.0.0.1:11434"
trust = "local"

[layers.slot]
provider = "ollama"
model = "gemma4"

[profiles.gaming.layers.slot]
enabled = false

[profiles.small.layers.slot]
model = "qwen3:4b"
"""


class Warmups:
    def __init__(self) -> None:
        self.count: int = 0

    def __call__(self) -> Failure | None:
        self.count += 1
        return None


def live(tmp_path: Path) -> LiveSettings:
    config = tmp_path / "config.toml"
    _ = config.write_text(SLOT_CONFIG, encoding="utf-8")
    return LiveSettings(TomlConfig(config), TomlState(tmp_path / "state.toml"))


def test_the_model_is_warmed_at_start_and_when_the_layer_changes(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    warmups = Warmups()
    settings = live(tmp_path)

    async def settle() -> None:
        for _ in range(50):
            await asyncio.sleep(0.01)

    async def scenario() -> list[int]:
        seen: list[int] = []
        async with running(
            build(plugin, ScriptedChat(*[PRIMED] * 4)), sock, settings=settings, warm_up=warmups
        ):
            await settle()
            seen.append(warmups.count)
            client = await Client.connect(sock)
            for name in ("gaming", "small", "default"):
                _ = await client.ask({"cmd": "profile", "name": name})
                await settle()
                seen.append(warmups.count)
            await client.close()
        return seen

    # Gaming turns the layer off: nothing to load. Small and default each load theirs.
    assert asyncio.run(scenario()) == [1, 1, 2, 3]


PRIMED: Json = {"intent": NONE, "alternative": NONE, "language": "es"}


def test_the_slot_model_reads_the_catalog_before_the_first_utterance_and_when_it_changes(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    chat = ScriptedChat(*[PRIMED] * 3)
    settings = live(tmp_path)
    layer = LayerModels(
        lambda: LayerChoice(settings.effective.settings.model_layers["slot"], OLLAMA),
        lambda _p, _m: chat,
    )
    build_ = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(),
        history=MemoryHistory(),
        settings=settings,
        slot=layer,
    )

    async def settle() -> None:
        for _ in range(50):
            await asyncio.sleep(0.01)

    async def scenario() -> list[int]:
        seen: list[int] = []
        async with running(build_, sock, settings=settings, warm_up=layer.warm_up):
            await settle()
            seen.append(len(chat.calls))
            _ = await ask(sock, {"cmd": "reload"})
            await settle()
            seen.append(len(chat.calls))
            write_plugin(plugin, {"probe_blue": ("green", "run: ['true']")})
            _ = await ask(sock, {"cmd": "reload"})
            await settle()
            seen.append(len(chat.calls))
            for name in ("gaming", "default"):
                _ = await ask(sock, {"cmd": "profile", "name": name})
                await settle()
                seen.append(len(chat.calls))
        return seen

    # The same catalog is not read again; gaming, its layer off, frees the model, and the
    # way back loads it anew.
    assert asyncio.run(scenario()) == [1, 1, 2, 2, 3]
    before, after, _ = (system for system, _, _ in chat.calls)
    assert "probe_blue" not in before
    assert "probe_blue" in after


def test_a_slot_model_that_cannot_be_primed_is_logged_and_the_daemon_serves(
    plugin: Path, sock: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    chat = ScriptedChat(
        Failure("ollama: ConnectError"), {"intent": "probe_green", "language": "en"}
    )

    async def scenario() -> Message:
        build_ = build(plugin, chat, runs=1)
        async with running(build_, sock, settings=live(tmp_path), warm_up=Warmups()):
            for _ in range(50):
                await asyncio.sleep(0.01)
            (ran,) = await say(sock, "give the green probe a go")
            return ran

    assert asyncio.run(scenario())["outcome"] == "ran"
    logged = [record.getMessage() for record in caplog.records]
    assert "slot LLM not primed (start): ollama: ConnectError" in logged


def test_no_layer_means_no_warm_up(plugin: Path, sock: Path) -> None:
    def never() -> Failure | None:
        pytest.fail("warmed up without a slot layer")

    async def scenario() -> None:
        async with running(build(plugin, ScriptedChat()), sock, warm_up=never):
            await asyncio.sleep(0.05)

    asyncio.run(scenario())


# --- a choice between two readings (D-069) ---------------------------------------------

TWO_READINGS: Json = {"intent": "probe_green", "alternative": "probe_float", "language": "es"}


def test_two_readings_are_offered_and_a_pick_runs_one(plugin: Path, sock: Path) -> None:
    picks = RecordingPicks()
    build_ = factory(
        plugin,
        runner=ScriptedRunner(None),
        notifier=ScriptedNotifier(None),
        history=MemoryHistory(),
        slot=slot_of(ScriptedChat(TWO_READINGS)),
        picks=picks,
    )

    async def scenario() -> list[Message]:
        async with running(build_, sock):
            [offered] = await say(sock, "dale a la sonda")
            status = await ask(sock, {"cmd": "status"})
            [picked] = await say(sock, "la segunda")
            after = await ask(sock, {"cmd": "status"})
            return [offered, status, picked, after]

    offered, status, picked, after = asyncio.run(scenario())
    assert offered == {
        "ok": True,
        "outcome": "choice",
        "intent": "probe_green",
        "detail": "1 · probe_green   2 · probe_float",
        "options": ["probe_green", "probe_float"],
        "layer": "llm",
        "trust": "local",
        "lang": "es",
        "seconds_left": pytest.approx(8.0, abs=1),
    }
    assert status["state"] == "pending"
    assert status["pending"] == {
        "intent": "probe_green / probe_float",
        "action": "1 · probe_green   2 · probe_float",
        "lang": "es",
        "seconds_left": pytest.approx(8.0, abs=1),
        "kind": "choice",
    }
    assert picked == {
        "ok": True,
        "outcome": "ran",
        "intent": "probe_float",
        "argv": ["true", "on"],
        "via": "choose_option",
    }
    assert (after["state"], after["undo"]) == ("idle", "probe_float")
    assert [(p.chosen.text, p.chosen.intent_id, p.rejected) for p in picks.picks] == [
        ("dale a la sonda", "probe_float", "probe_green")
    ]


def test_an_unanswered_choice_expires_for_subscribers(plugin: Path, sock: Path) -> None:
    build_ = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(None, None),
        history=MemoryHistory(),
        slot=slot_of(ScriptedChat(TWO_READINGS)),
        choice_window=timedelta(seconds=0.2),
    )

    async def scenario() -> tuple[list[Message], Message]:
        async with running(build_, sock):
            watcher = await Client.connect(sock)
            await watcher.ask({"cmd": "subscribe"})
            await say(sock, "dale a la sonda")
            seen = await until_event(watcher, "expired")
            status = await ask(sock, {"cmd": "status"})
            await watcher.close()
            return seen, status

    seen, status = asyncio.run(scenario())
    assert seen[-1] == {
        "event": "expired",
        "outcome": "expired",
        "intent": "probe_green / probe_float",
        "kind": "choice",
    }
    assert status["state"] == "idle"


# --- questions (ask_general, D-070) -----------------------------------------------------

A_QUESTION: Json = {"intent": "ask_general", "alternative": "none", "language": "es"}
CANBERRA = "La capital de Australia es Canberra."


def asking(
    plugin: Path, answers: ScriptedAnswers, notifier: ScriptedNotifier, history: MemoryHistory
) -> Callable[[], Executor]:
    return factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=notifier,
        history=history,
        slot=slot_of(ScriptedChat(A_QUESTION)),
        answers=answers,
    )


def test_a_question_is_answered_in_an_event_a_ui_shows_without_a_toast(
    plugin: Path, sock: Path
) -> None:
    answers = ScriptedAnswers(CANBERRA)
    history = MemoryHistory()

    async def scenario() -> tuple[list[Message], Message]:
        async with running(asking(plugin, answers, ScriptedNotifier(), history), sock):
            ui = await Client.connect(sock)
            await ui.ask({"cmd": "subscribe", "ui": True})
            [answer] = await say(sock, "Orfeo, ¿cuál es la capital de Australia?")
            seen = await until_event(ui, "answered")
            await ui.close()
            return seen, answer

    seen, answer = asyncio.run(scenario())
    body = {
        "outcome": "answered",
        "intent": "ask_general",
        "question": "cuál es la capital de Australia?",
        "answer": CANBERRA,
        "lang": "es",
        "layer": "llm",
        "trust": "local",
    }
    assert answer == {"ok": True, **body}
    assert seen[-1] == {"event": "answered", **body}
    assert answers.calls == [("cuál es la capital de Australia?", Language.ES)]
    assert [(e.intent_id, e.detail) for e in history.entries] == [("ask_general", "answered")]


def test_without_a_ui_the_answer_is_a_toast(plugin: Path, sock: Path) -> None:
    notifier = ScriptedNotifier(None)

    async def scenario() -> list[Message]:
        build_ = asking(plugin, ScriptedAnswers(CANBERRA), notifier, MemoryHistory())
        async with running(build_, sock):
            return await say(sock, "¿cuál es la capital de Australia?")

    [answer] = asyncio.run(scenario())
    assert answer["outcome"] == "answered"
    assert notifier.calls == [("cuál es la capital de Australia?", CANBERRA)]


LONG = "Canberra fue un **compromiso** entre Sídney y Melbourne.\n\n## Historia\n\n- 1908"


def test_a_long_answer_and_its_follow_up_reach_the_ui_whole_and_marked_long(
    plugin: Path, sock: Path
) -> None:
    """D-094: the daemon keeps the last answer between utterances, in memory only."""
    answers = ScriptedAnswers(CANBERRA, explanations=[LONG, LONG + " y más"])
    history = MemoryHistory()
    build_ = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(),
        history=history,
        slot=slot_of(ScriptedChat(A_QUESTION)),
        answers=answers,
    )

    async def scenario() -> tuple[list[Message], list[Message]]:
        async with running(build_, sock):
            ui = await Client.connect(sock)
            await ui.ask({"cmd": "subscribe", "ui": True})
            said = await say(
                sock,
                "¿cuál es la capital de Australia?",
                "cuéntame más",
                "explícame en detalle la historia de Canberra",
            )
            seen = [e for e in await until_event(ui, "answered") if e.get("event") == "answered"]
            seen += [e for e in await until_event(ui, "answered") if e.get("event") == "answered"]
            seen += [e for e in await until_event(ui, "answered") if e.get("event") == "answered"]
            await ui.close()
            return said, seen

    said, seen = asyncio.run(scenario())
    first = "cuál es la capital de Australia?"
    assert [(e.get("intent"), e.get("question"), e.get("long")) for e in seen] == [
        ("ask_general", first, None),
        ("ask_more", first, True),
        ("ask_detail", "explícame en detalle la historia de Canberra", True),
    ]
    assert [e.get("answer") for e in seen] == [CANBERRA, LONG, LONG + " y más"]
    assert said[1] == {"ok": True, **{k: v for k, v in seen[1].items() if k != "event"}}
    earlier = answers.explained[0][2]
    assert earlier is not None
    assert (earlier.question, earlier.answer) == (first, CANBERRA)
    assert answers.explained[1][2] is None
    assert [e.detail for e in history.entries] == ["answered"] * 3
    assert "Sídney" not in repr(history.entries)


WEATHER = "Mañana, 24 °C y sol."
SOURCES = (
    Source("https://tiempo.example/bogota", "El tiempo en Bogotá"),
    Source("https://clima.example/co"),
)
SENT_SOURCES: list[Json] = [
    {"url": "https://tiempo.example/bogota", "title": "El tiempo en Bogotá"},
    {"url": "https://clima.example/co", "title": ""},
]


def test_a_web_answer_names_its_sources_and_its_follow_up_none(plugin: Path, sock: Path) -> None:
    """D-127, D-144: each result travels with the answer, link and title (empty when it
    had none), in the event and in the response; the panel lists them, the OSD not.
    What "cuéntame más" writes is not from the results, so it names none."""
    web = ScriptedWebAnswers(Answer(WEATHER, Trust.LOCAL, sources=SOURCES))
    answers = ScriptedAnswers(explanations=[WEATHER + " Más detalle."])
    history = MemoryHistory()
    build_ = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(),
        history=history,
        answers=answers,
        web=web,
    )

    async def scenario() -> list[Message]:
        async with running(build_, sock):
            ui = await Client.connect(sock)
            await ui.ask({"cmd": "subscribe", "ui": True})
            said = await say(sock, "busca en internet el tiempo en Bogotá", "cuéntame más")
            seen = [e for e in await until_event(ui, "answered") if e.get("event") == "answered"]
            seen += [e for e in await until_event(ui, "answered") if e.get("event") == "answered"]
            await ui.close()
            return [*seen, said[0]]

    first, more, response = asyncio.run(scenario())
    assert (first["intent"], first["answer"], first["sources"]) == (
        "ask_web",
        WEATHER,
        SENT_SOURCES,
    )
    assert (response["outcome"], response["sources"]) == ("answered", SENT_SOURCES)
    assert (more["intent"], more["long"], "sources" in more) == ("ask_more", True, False)
    assert web.calls == [
        ("busca en internet el tiempo en Bogotá", "el tiempo en Bogotá", Language.ES)
    ]
    assert "tiempo.example" not in repr(history.entries)


def test_a_question_without_an_agent_model_fails_and_says_why(plugin: Path, sock: Path) -> None:
    async def scenario() -> list[Message]:
        async with running(build(plugin, ScriptedChat(A_QUESTION)), sock):
            return await say(sock, "¿cuál es la capital de Australia?")

    assert asyncio.run(scenario()) == [
        {
            "ok": True,
            "outcome": "failed",
            "intent": "ask_general",
            "detail": "no agent model: set [layers.agent]",
            "layer": "llm",
            "trust": "local",
        }
    ]


AGENT_CONFIG = """
[providers.ollama]
kind = "ollama"
base_url = "http://127.0.0.1:11434"
trust = "local"

[layers.agent]
provider = "ollama"
model = "qwen3.6"

[profiles.gaming.layers.agent]
enabled = false
"""


LAYERS_CONFIG = """
[providers.ollama]
kind = "ollama"
base_url = "http://127.0.0.1:11434"
trust = "local"

[providers.homelab]
kind = "ollama"
base_url = "http://10.0.0.5:11434"
trust = "lan"

[privacy.max_trust]
transcript = "lan"
clipboard = "lan"
desktop = "lan"
screenshot = "lan"
search = "lan"

[layers.slot]
provider = "ollama"
model = "gemma4"
fallback = ["homelab:qwen3:14b"]

[layers.agent]
provider = "homelab"
model = "qwen3:14b"

[layers.text]
provider = "ollama"
model = "gemma4"

[layers.vision]
provider = "ollama"
model = "qwen2.5vl"

[profiles.gaming.layers.slot]
enabled = false

[profiles.gaming.layers.vision]
enabled = false
"""


def test_status_names_each_layer_in_force_with_its_trust(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    config = tmp_path / "config.toml"
    _ = config.write_text(LAYERS_CONFIG, encoding="utf-8")
    settings = LiveSettings(TomlConfig(config), TomlState(tmp_path / "state.toml"))

    async def scenario() -> list[Message]:
        async with running(
            build(plugin, ScriptedChat(*[PRIMED] * 4)), sock, settings=settings, warm_up=Warmups()
        ):
            before = await ask(sock, {"cmd": "status"})
            _ = await ask(sock, {"cmd": "profile", "name": "gaming"})
            after = await ask(sock, {"cmd": "status"})
            return [before, after]

    before, after = asyncio.run(scenario())
    agent = {"model": "qwen3:14b", "trust": "lan"}
    local = {"model": "gemma4", "trust": "local"}
    fallback = [{"provider": "homelab", "model": "qwen3:14b", "trust": "lan"}]
    slot = {**local, "fallback": fallback}
    vision = {"model": "qwen2.5vl", "trust": "local"}
    assert before["layers"] == {"slot": slot, "agent": agent, "text": local, "vision": vision}
    assert after["layers"] == {"agent": agent, "text": local}


def test_status_without_model_layers_names_none(plugin: Path, sock: Path) -> None:
    async def scenario() -> Message:
        async with running(build(plugin, ScriptedChat()), sock):
            return await ask(sock, {"cmd": "status"})

    assert asyncio.run(scenario())["layers"] == {}


@pytest.mark.parametrize("layer", ["agent", "text", "reader"])
def test_an_agent_text_or_reader_layer_alone_is_warmed_and_rewarmed_when_it_changes(
    plugin: Path, sock: Path, tmp_path: Path, layer: str
) -> None:
    warmups = Warmups()
    config = tmp_path / "config.toml"
    _ = config.write_text(AGENT_CONFIG.replace("agent", layer), encoding="utf-8")
    settings = LiveSettings(TomlConfig(config), TomlState(tmp_path / "state.toml"))

    async def settle() -> None:
        for _ in range(50):
            await asyncio.sleep(0.01)

    async def scenario() -> list[int]:
        seen: list[int] = []
        async with running(
            build(plugin, ScriptedChat(*[PRIMED] * 4)), sock, settings=settings, warm_up=warmups
        ):
            await settle()
            seen.append(warmups.count)
            client = await Client.connect(sock)
            for name in ("gaming", "default"):
                _ = await client.ask({"cmd": "profile", "name": name})
                await settle()
                seen.append(warmups.count)
            await client.close()
        return seen

    assert asyncio.run(scenario()) == [1, 1, 2]


# --- the layer at work (D-143) ----------------------------------------------------


def test_a_ui_alone_hears_the_slot_layer_think_with_its_trust(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    chat = ScriptedChat({"intent": "probe_green", "language": "en"})

    async def scenario() -> tuple[list[Message], list[Message]]:
        async with running(build(plugin, chat, runs=1), sock, settings=live(tmp_path)):
            ui = await Client.connect(sock)
            await ui.ask({"cmd": "subscribe", "ui": True})
            plain = await Client.connect(sock)
            await plain.ask({"cmd": "subscribe"})
            _ = await say(sock, "give the green probe a go")
            seen, heard = await until_event(ui, "ran"), await until_event(plain, "ran")
            await ui.close()
            await plain.close()
            return seen, heard

    seen, heard = asyncio.run(scenario())
    assert [m.get("event") for m in seen] == ["heard", "thinking", "ran"]
    assert seen[1] == {"event": "thinking", "layer": "slot", "trust": "local"}
    assert [m.get("event") for m in heard] == ["heard", "ran"]


def test_a_layer_the_settings_have_off_is_never_said_to_think(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    """The agent's answerer is built whatever the profile; only the settings in force
    say whether it is a layer at all."""
    built = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(),
        history=MemoryHistory(),
        slot=slot_of(ScriptedChat(A_QUESTION)),
        answers=ScriptedAnswers(CANBERRA),
    )

    async def scenario() -> list[Message]:
        async with running(built, sock, settings=live(tmp_path)):
            ui = await Client.connect(sock)
            await ui.ask({"cmd": "subscribe", "ui": True})
            _ = await say(sock, "Orfeo, ¿cuál es la capital de Australia?")
            seen = await until_event(ui, "answered")
            await ui.close()
            return seen

    seen = asyncio.run(scenario())
    assert [(m.get("event"), m.get("layer")) for m in seen] == [
        ("heard", None),
        ("thinking", "slot"),
        ("answered", "llm"),
    ]


# --- the reader (D-196) -----------------------------------------------------------


def test_the_daemon_builds_one_reader_its_reloads_share_and_warms_the_reader_model(
    plugin: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    chat = ScriptedChat()
    on = LayerChoice(LayerSettings("ollama", "gemma4"), OLLAMA)
    off = LayerModels(lambda: LayerChoice(LayerSettings(), None), lambda _p, _m: chat)
    reader = LayerModels(lambda: on, lambda _p, _m: chat)
    models = cli.Models(off, off, off, off, reader)

    def models_of(_effective: Callable[[], object]) -> cli.Models:
        return models

    def builtins(**_: object) -> Builtins:
        return BUILTINS

    monkeypatch.setattr(cli, "_models_of", models_of)
    monkeypatch.setattr(cli, "build_builtins", builtins)
    built: list[Executor] = []

    async def run(
        build: Callable[[], Executor],
        *_: object,
        warm_up: Callable[[], Failure | None],
        **_kwargs: object,
    ) -> None:
        built.extend((build(), build()))
        assert warm_up() is None

    monkeypatch.setattr(cli, "run_daemon", run)
    flags = ["--no-audio", "--no-sounds", "--plugin", str(plugin)]
    assert CliRunner().invoke(cli.app, ["daemon", *flags]).exit_code == 0
    first, second = built
    assert first is not second
    assert first.reader is not None
    assert first.reader is second.reader
    assert first.reader.on
    assert chat.warmed == 1


READER_CONFIG = """
[providers.ollama]
kind = "ollama"
base_url = "http://127.0.0.1:11434"
trust = "local"

[layers.reader]
provider = "ollama"
model = "gemma4"

[profiles.gaming.layers.reader]
enabled = false
"""


def test_status_names_the_reader_layer_in_force(plugin: Path, sock: Path, tmp_path: Path) -> None:
    config = tmp_path / "config.toml"
    _ = config.write_text(READER_CONFIG, encoding="utf-8")
    settings = LiveSettings(TomlConfig(config), TomlState(tmp_path / "state.toml"))

    async def scenario() -> list[Message]:
        async with running(
            build(plugin, ScriptedChat(*[PRIMED] * 4)), sock, settings=settings, warm_up=Warmups()
        ):
            before = await ask(sock, {"cmd": "status"})
            _ = await ask(sock, {"cmd": "profile", "name": "gaming"})
            after = await ask(sock, {"cmd": "status"})
            return [before, after]

    before, after = asyncio.run(scenario())
    assert before["layers"] == {"reader": {"model": "gemma4", "trust": "local"}}
    assert after["layers"] == {}
