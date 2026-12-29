"""`act` behind the daemon (D-116): a plan's events, its stop and its held steps, over
fakes: the slot LLM routes to `act`, a scripted planner chooses the steps."""

import asyncio
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from orfeo.application.execute import Executor
from orfeo.application.ports import Failure, Json, PlanDone, PlanStep
from orfeo.domain.agent import Course
from orfeo.domain.catalog import Layer, Match
from orfeo.domain.feedback import Earcon
from orfeo.entrypoints.daemon import Daemon
from tests.fakes import (
    MemoryHistory,
    RecordingPlayer,
    ScriptedChat,
    ScriptedNotifier,
    ScriptedRunner,
)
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
REQUEST = "haz la prueba verde y luego la roja"


@pytest.fixture
def sock(private_runtime: Path) -> Path:
    return private_runtime / "orfeo" / "orfeo.sock"


@pytest.fixture
def plugin(tmp_path: Path) -> Path:
    return write_plugin(tmp_path)


class Steps:
    """A planner that answers with the probe intents named, in order, then `done`. With
    `wait_for_stop`, the second turn waits until the daemon says the plan was stopped,
    as a slow model would."""

    def __init__(self, *names: str, wait_for_stop: bool = False) -> None:
        self._names: list[str] = list(names)
        self._wait: bool = wait_for_stop
        self.daemon: Daemon | None = None
        self.catalog: dict[str, Match] = {}

    def budget(self) -> float | None:
        return 30.0

    def turn(self, course: Course) -> PlanStep | PlanDone | Failure:
        if self._wait and course.turns == 1:
            deadline = time.monotonic() + 5
            while self.daemon is not None and not self.daemon.plan_stopped():
                if time.monotonic() > deadline:
                    pytest.fail("the plan was never stopped")
                time.sleep(0.01)
        if not self._names:
            return PlanDone("Hecho.")
        return PlanStep(self.catalog[self._names.pop(0)])


class GivesUp(Steps):
    def turn(self, course: Course) -> PlanStep | PlanDone | Failure:
        assert course.request == REQUEST
        return PlanDone("Nada lo hace.", cannot=True)


def build(
    plugin: Path,
    steps: Steps,
    *,
    runs: int,
    notes: int = 4,
    runner: ScriptedRunner | None = None,
) -> Callable[[], Executor]:
    built = factory(
        plugin,
        runner=runner or ScriptedRunner(*([None] * runs)),
        notifier=ScriptedNotifier(*([None] * notes)),
        history=MemoryHistory(),
        slot=slot_of(ScriptedChat(*([ROUTED] * 3))),
        planner=steps,
    )

    def made() -> Executor:
        executor = built()
        steps.catalog = {
            intent.id: Match(intent, {}, "es", Layer.AGENT)
            for intent in executor.catalog
            if intent.id.startswith("probe_")
        }
        return executor

    return made


def test_a_plan_shows_its_start_each_step_and_its_end(plugin: Path, sock: Path) -> None:
    steps = Steps("probe_green", "probe_float")

    async def scenario() -> None:
        async with running(build(plugin, steps, runs=2), sock):
            client = await Client.connect(sock)
            assert (await client.ask({"cmd": "subscribe"}))["ok"]
            answer = await ask(sock, {"cmd": "transcript", "text": REQUEST})
            seen = await until_event(client, "plan_done")
            await client.close()
            assert answer["outcome"] == "plan_done"
            assert events_named(seen) == ["heard", "planning", "step", "step", "plan_done"]
            planning, first, second, done = seen[1:]
            assert planning["budget"] == 30.0
            assert (first["index"], first["intent"], first["outcome"]) == (1, "probe_green", "ran")
            assert first["argv"] == ["true"]
            assert first["label"] == "sonda de prueba green"
            assert second["intent"] == "probe_float"
            assert (done["reason"], done["say"], done["steps"]) == ("done", "Hecho.", 2)

    asyncio.run(scenario())


def test_a_failed_step_mid_plan_shows_as_a_step_and_the_plan_ends_once(
    plugin: Path, sock: Path
) -> None:
    """D-232: the plan goes on past a failed step; only `plan_done` ends its card, with
    no trouble earcon for a plan that recovered."""
    steps = Steps("probe_green", "probe_float")
    player = RecordingPlayer()
    failing_first = ScriptedRunner(Failure("probe: no"), None)

    async def scenario() -> None:
        async with running(build(plugin, steps, runs=2, runner=failing_first), sock, sounds=player):
            client = await Client.connect(sock)
            assert (await client.ask({"cmd": "subscribe"}))["ok"]
            answer = await ask(sock, {"cmd": "transcript", "text": REQUEST})
            seen = await until_event(client, "plan_done")
            await client.close()
            assert (answer["outcome"], answer["reason"]) == ("plan_done", "done")
            assert events_named(seen) == ["heard", "planning", "step", "step", "plan_done"]
            _, first, second, done = seen[1:]
            assert (first["index"], first["intent"], first["outcome"]) == (
                1,
                "probe_green",
                "failed",
            )
            assert first["detail"] == "probe: no"
            assert (second["index"], second["outcome"]) == (2, "ran")
            assert (done["reason"], done["say"], done["steps"]) == ("done", "Hecho.", 2)

    asyncio.run(scenario())
    assert player.played == [Earcon.SUCCESS]


def test_a_plan_that_cannot_says_so_with_the_trouble_earcon(plugin: Path, sock: Path) -> None:
    """D-246."""
    player = RecordingPlayer()

    async def scenario() -> None:
        async with running(build(plugin, GivesUp(), runs=0), sock, sounds=player):
            client = await Client.connect(sock)
            assert (await client.ask({"cmd": "subscribe"}))["ok"]
            answer = await ask(sock, {"cmd": "transcript", "text": REQUEST})
            done = (await until_event(client, "plan_done"))[-1]
            await client.close()
            assert (answer["outcome"], answer["reason"]) == ("plan_done", "cannot")
            assert (done["reason"], done["say"], done["steps"]) == ("cannot", "Nada lo hace.", 0)

    asyncio.run(scenario())
    assert player.played == [Earcon.TROUBLE]


def test_esc_stops_a_plan_between_its_turns(plugin: Path, sock: Path) -> None:
    steps = Steps("probe_green", "probe_float", wait_for_stop=True)

    async def scenario() -> None:
        async with running(build(plugin, steps, runs=1), sock) as daemon:
            steps.daemon = daemon
            client = await Client.connect(sock)
            assert (await client.ask({"cmd": "subscribe"}))["ok"]
            talking = await Client.connect(sock)
            await talking.send({"cmd": "transcript", "text": REQUEST})
            _ = await until_event(client, "step")
            cancelled = await ask(sock, {"cmd": "cancel"})
            assert cancelled["ok"]
            seen = await until_event(client, "plan_done")
            assert seen[-1]["reason"] == "cancelled"
            assert (await talking.receive())["reason"] == "cancelled"
            await talking.close()
            await client.close()

    asyncio.run(scenario())


def test_a_red_step_is_asked_with_its_plan_and_a_cancel_ends_both(plugin: Path, sock: Path) -> None:
    steps = Steps("probe_green", "probe_red")

    async def scenario() -> None:
        async with running(build(plugin, steps, runs=1), sock):
            client = await Client.connect(sock)
            assert (await client.ask({"cmd": "subscribe"}))["ok"]
            asked = await ask(sock, {"cmd": "transcript", "text": REQUEST})
            assert (asked["outcome"], asked["intent"]) == ("pending", "probe_red")
            assert asked["plan"] == "Paso 2 de un plan; ya hecho: probe_green"
            status = await ask(sock, {"cmd": "status"})
            assert status["pending"] == {
                "intent": "probe_red",
                "action": "probe_red: true",
                "lang": "es",
                "seconds_left": pytest.approx(5.0, abs=1.0),
                "plan": "Paso 2 de un plan; ya hecho: probe_green",
            }
            assert (await ask(sock, {"cmd": "cancel"}))["ok"]
            seen = await until_event(client, "plan_done")
            assert "cancelled" in events_named(seen)
            assert seen[-1]["reason"] == "denied"
            await client.close()

    asyncio.run(scenario())
