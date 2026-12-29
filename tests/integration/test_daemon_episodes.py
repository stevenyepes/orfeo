"""Episodes behind the daemon (D-230): a plan whose held step is never confirmed is
kept once, as denied, where the daemon says it ended."""

import asyncio
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from orfeo.application.execute import Executor
from orfeo.domain.agent import EpisodeStep, PlanEnd, StepKind, StepOutcome
from tests.fakes import ScriptedMemory
from tests.integration.daemon_harness import Client, ask, running, until_event, write_plugin
from tests.integration.test_daemon_act import REQUEST, Steps, build


@pytest.fixture
def sock(private_runtime: Path) -> Path:
    return private_runtime / "orfeo" / "orfeo.sock"


@pytest.fixture
def plugin(tmp_path: Path) -> Path:
    return write_plugin(tmp_path)


def remembering(made: Callable[[], Executor], memory: ScriptedMemory) -> Callable[[], Executor]:
    return lambda: replace(made(), memory=memory)


def test_a_held_step_cancelled_keeps_the_plan_as_denied(plugin: Path, sock: Path) -> None:
    memory = ScriptedMemory(None)
    steps = Steps("probe_green", "probe_red")

    async def scenario() -> None:
        async with running(remembering(build(plugin, steps, runs=1), memory), sock):
            client = await Client.connect(sock)
            assert (await client.ask({"cmd": "subscribe"}))["ok"]
            asked = await ask(sock, {"cmd": "transcript", "text": REQUEST})
            assert asked["outcome"] == "pending"
            assert memory.episodes == []
            assert (await ask(sock, {"cmd": "cancel"}))["ok"]
            seen = await until_event(client, "plan_done")
            assert seen[-1]["reason"] == "denied"
            await client.close()

    asyncio.run(scenario())
    (episode,) = memory.episodes
    assert (episode.request, episode.end) == (REQUEST, PlanEnd.DENIED)
    assert episode.steps == (
        EpisodeStep(StepKind.ACTION, "probe_green", StepOutcome.RAN),
        EpisodeStep(StepKind.ACTION, "probe_red", StepOutcome.DENIED, held=True),
    )


def test_a_new_plan_asked_over_a_held_step_runs_nothing_and_keeps_the_held_one_denied(
    plugin: Path, sock: Path
) -> None:
    """Anything said over a held step drops it and runs nothing (D-019), a new plan's
    request too: no second plan starts, and the held one is kept once, as denied."""
    memory = ScriptedMemory(None)
    steps = Steps("probe_green", "probe_red")

    async def scenario() -> None:
        async with running(remembering(build(plugin, steps, runs=1), memory), sock):
            client = await Client.connect(sock)
            assert (await client.ask({"cmd": "subscribe"}))["ok"]
            asked = await ask(sock, {"cmd": "transcript", "text": REQUEST})
            assert asked["outcome"] == "pending"
            _ = await until_event(client, "pending")
            again = await ask(sock, {"cmd": "transcript", "text": REQUEST})
            assert again["outcome"] == "cancelled"
            seen = await until_event(client, "plan_done")
            await client.close()
            named = [(e["event"], e.get("reason")) for e in seen if e["event"] != "inbox"]
            assert named == [("heard", None), ("plan_done", "denied")]

    asyncio.run(scenario())
    (episode,) = memory.episodes
    assert (episode.request, episode.end) == (REQUEST, PlanEnd.DENIED)
    assert episode.steps[-1] == EpisodeStep(
        StepKind.ACTION, "probe_red", StepOutcome.DENIED, held=True
    )
