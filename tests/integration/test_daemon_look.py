"""A plan's looks behind the daemon (D-123): the `step` event of a look, which never
carries what it read, and a looked step asked with its value, over fakes."""

import asyncio
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from orfeo.application.execute import Executor
from orfeo.application.ports import Failure, Json, PlanDone, PlanLook, PlanStep
from orfeo.domain.agent import Course, Look, Target
from orfeo.domain.catalog import Layer, Match
from orfeo.domain.language import Language
from tests.fakes import MemoryHistory, ScriptedChat, ScriptedNotifier, ScriptedRunner
from tests.integration.daemon_harness import (
    Client,
    ask,
    events_named,
    factory,
    running,
    until_event,
    write_plugin,
)
from tests.integration.test_daemon_llm import slot_of

ROUTED: Json = {"intent": "act", "alternative": "none", "language": "es"}
REQUEST = "toma lo seleccionado y haz la prueba"
ERROR = "TypeError: x is undefined"


@pytest.fixture
def sock(private_runtime: Path) -> Path:
    return private_runtime / "orfeo" / "orfeo.sock"


@pytest.fixture
def plugin(tmp_path: Path) -> Path:
    return write_plugin(tmp_path)


class Looks:
    """A planner that looks at the selection, then searches for what it read."""

    def __init__(self) -> None:
        self.search: Match | None = None

    def budget(self) -> float | None:
        return 30.0

    def turn(self, course: Course) -> PlanStep | PlanLook | PlanDone | Failure:
        if not course.looks:
            return PlanLook(Look(Target.SELECTION))
        if not course.actions and self.search is not None:
            return PlanStep(self.search, looked=("query",))
        return PlanDone("Hecho.")


class Selected:
    """A `Looker` with a selection; it never looks at the screen."""

    def selection(self) -> str | Failure:
        return f"Uncaught {ERROR}"

    def screen(self, question: str, language: Language, *, budget: float) -> str | Failure:
        pytest.fail(f"unexpected look at the screen: {question!r} {language} {budget}")


def build(plugin: Path, planner: Looks, *, hands_free: bool = False) -> Callable[[], Executor]:
    built = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(None, None, None),
        history=MemoryHistory(),
        slot=slot_of(ScriptedChat(ROUTED)),
        planner=planner,
    )

    def made() -> Executor:
        executor = built()
        search = executor.catalog.get("web_search")
        planner.search = Match(search, {"query": ERROR}, "es", Layer.AGENT)
        return replace(executor, looker=Selected(), hands_free=hands_free)

    return made


def test_a_look_is_a_step_event_without_what_it_read(plugin: Path, sock: Path) -> None:
    async def scenario() -> None:
        async with running(build(plugin, Looks()), sock):
            client = await Client.connect(sock)
            assert (await client.ask({"cmd": "subscribe"}))["ok"]
            asked = await ask(sock, {"cmd": "transcript", "text": REQUEST})
            seen = await until_event(client, "pending")
            seen = [event for event in seen if event["event"] != "inbox"]
            assert events_named(seen) == ["heard", "planning", "step", "step", "pending"]
            look, held = seen[2], seen[3]
            assert look == {
                "event": "step",
                "kind": "look",
                "target": "selection",
                "outcome": "looked",
            }
            assert (held["kind"], held["intent"], held["outcome"]) == (
                "action",
                "web_search",
                "pending",
            )
            assert held["looked"] is True
            assert (asked["outcome"], asked["looked"]) == ("pending", True)
            assert str(asked["detail"]).endswith(f"query «{ERROR}»")
            status = await ask(sock, {"cmd": "status"})
            match status["pending"]:
                case {"action": str() as action}:
                    assert action.endswith(f"query «{ERROR}»")
                case other:
                    pytest.fail(f"no pending action: {other!r}")
            assert (await ask(sock, {"cmd": "cancel"}))["ok"]
            await client.close()

    asyncio.run(scenario())


def test_hands_free_a_look_is_asked_first(plugin: Path, sock: Path) -> None:
    async def scenario() -> None:
        async with running(build(plugin, Looks(), hands_free=True), sock):
            client = await Client.connect(sock)
            assert (await client.ask({"cmd": "subscribe"}))["ok"]
            asked = await ask(sock, {"cmd": "transcript", "text": REQUEST})
            assert (asked["outcome"], asked["intent"], asked["look"]) == (
                "pending",
                "act",
                "selection",
            )
            assert asked["detail"] == "¿Leo lo seleccionado?"
            seen = await until_event(client, "pending")
            assert seen[2] == {
                "event": "step",
                "kind": "look",
                "target": "selection",
                "outcome": "pending",
            }
            status = await ask(sock, {"cmd": "status"})
            pending = status["pending"]
            assert isinstance(pending, dict)
            assert pending["action"] == "¿Leo lo seleccionado?"
            assert (await ask(sock, {"cmd": "cancel"}))["ok"]
            done = await until_event(client, "plan_done")
            assert done[-1]["reason"] == "denied"
            await client.close()

    asyncio.run(scenario())
