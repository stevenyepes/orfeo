"""A plan's presses behind the daemon (D-249): its question of which control and its held
press, as a UI gets them, answered by a click, dropped by Esc, and stopped once resumed."""

import asyncio
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from orfeo.application.execute import Executor
from orfeo.application.ports import Failure, PlanAsk, PlanDone, PlanLook, PlanStep, PlanTurn
from orfeo.domain.agent import Course, Look, PlanEnd, Target
from orfeo.domain.catalog import Layer, Match
from orfeo.domain.controls import Control, ControlRole
from orfeo.domain.intent import Intent
from orfeo.domain.page import Page, PageRead, PlacedControl
from orfeo.domain.pressing import ChoiceKind
from orfeo.entrypoints.daemon import Daemon
from tests.fakes import ScriptedMemory, ScriptedPresser
from tests.integration.daemon_harness import (
    MESSAGES,
    Client,
    Message,
    ask,
    running,
    until_event,
    write_plugin,
)
from tests.integration.test_daemon_act import REQUEST, Steps, build


def placed(name: str, role: ControlRole, at: int) -> PlacedControl:
    return PlacedControl(Control(name, role, actions=1, path=(0, at)))


PAGE = Page(
    "Perfiles",
    "site.example",
    "",
    (
        placed("Ana", ControlRole.LINK, 1),
        placed("Luis", ControlRole.LINK, 2),
        placed("Enviar", ControlRole.BUTTON, 3),
        placed("Seguir", ControlRole.BUTTON, 4),
    ),
    pid=42,
)
CLICKABLE = 0.6
"""Past the half second a click waits after a card shows."""


class StillPage:
    """A `PageReader` whose page never changes."""

    def now(self, request: str) -> Page | Failure:
        assert request.startswith(REQUEST)
        return PAGE

    def settle(
        self, stopped: Callable[[], bool], shows: Callable[[PageRead], bool] | None = None
    ) -> None:
        assert shows is None
        _ = stopped()


class PressSteps(Steps):
    """Looks at the page, then answers with `turn`, then ends. With `wait_for_stop`, the
    turn after it waits until the daemon says the plan was stopped."""

    def __init__(self, asks: Callable[[Intent], PlanTurn], *, wait_for_stop: bool = False) -> None:
        super().__init__()
        self._asks: Callable[[Intent], PlanTurn] = asks
        self._waits: bool = wait_for_stop
        self.press: Intent | None = None

    def turn(self, course: Course) -> PlanTurn:  # pyright: ignore[reportIncompatibleMethodOverride]
        if course.turns == 0:
            return PlanLook(Look(Target.CONTROLS))
        if course.turns == 1:
            assert self.press is not None
            return self._asks(self.press)
        deadline = time.monotonic() + 5
        while self._waits and self.daemon is not None and not self.daemon.plan_stopped():
            if time.monotonic() > deadline:
                pytest.fail("the plan was never stopped")
            time.sleep(0.01)
        return PlanDone("Hecho.")


def which(press: Intent) -> PlanTurn:
    return PlanAsk(press, ChoiceKind.PROFILE, (1, 2))


def pressing(number: int) -> Callable[[Intent], PlanTurn]:
    def turn(press: Intent) -> PlanTurn:
        name = PAGE.controls[number - 1].control.name
        return PlanStep(Match(press, {"target": name}, "es", Layer.AGENT), control=number)

    return turn


def pages(
    plugin: Path, steps: PressSteps, presser: ScriptedPresser, memory: ScriptedMemory
) -> Callable[[], Executor]:
    built = build(plugin, steps, runs=0)

    def made() -> Executor:
        executor = built()
        steps.press = executor.catalog.get("press_control")
        return replace(executor, pages=StillPage(), presser=presser, memory=memory)

    return made


@pytest.fixture
def sock(private_runtime: Path) -> Path:
    return private_runtime / "orfeo" / "orfeo.sock"


@pytest.fixture
def plugin(tmp_path: Path) -> Path:
    return write_plugin(tmp_path)


async def held(sock: Path) -> Message:
    answer = await ask(sock, {"cmd": "inbox"})
    [item] = MESSAGES.validate_python(answer["items"])
    return item


def test_a_plan_s_question_is_a_choice_a_click_answers(plugin: Path, sock: Path) -> None:
    presser, memory = ScriptedPresser(None), ScriptedMemory(None, choices=())

    async def scenario() -> None:
        async with running(pages(plugin, PressSteps(which), presser, memory), sock):
            client = await Client.connect(sock)
            assert (await client.ask({"cmd": "subscribe"}))["ok"]
            _ = await ask(sock, {"cmd": "transcript", "text": REQUEST})
            shown = (await until_event(client, "choice"))[-1]
            assert (shown["options"], shown["lang"]) == (["Ana", "Luis"], "es")
            assert shown["detail"] == "1 · Ana   2 · Luis"
            assert shown["ask"] == "¿Cuál: 1 Ana, 2 Luis?"
            left = shown["seconds_left"]
            assert isinstance(left, float)
            assert left > 55
            item = await held(sock)
            assert (item["kind"], item["options"]) == ("choice", ["Ana", "Luis"])
            status = await ask(sock, {"cmd": "status"})
            waiting = status["pending"]
            assert isinstance(waiting, dict)
            assert (waiting["kind"], waiting["intent"]) == ("choice", "press_control")
            await asyncio.sleep(CLICKABLE)
            click: Message = {"cmd": "confirm", "held": item["id"], "click": True, "option": 2}
            answer = await ask(sock, click)
            assert (answer["outcome"], answer["reason"]) == ("plan_done", "done")
            await client.close()

    asyncio.run(scenario())
    assert [control.name for control in presser.calls] == ["Luis"]
    assert [kept.name for kept in memory.kept.values()] == ["Luis"]


@pytest.mark.parametrize(
    "dropped_by",
    [{"cmd": "cancel"}, {"cmd": "transcript", "text": "sonda de prueba green"}],
)
def test_a_plan_s_question_dropped_ends_the_plan_and_keeps_its_episode(
    plugin: Path, sock: Path, dropped_by: Message
) -> None:
    memory = ScriptedMemory(None, choices=())

    async def scenario() -> None:
        async with running(pages(plugin, PressSteps(which), ScriptedPresser(), memory), sock):
            client = await Client.connect(sock)
            assert (await client.ask({"cmd": "subscribe"}))["ok"]
            _ = await ask(sock, {"cmd": "transcript", "text": REQUEST})
            _ = await until_event(client, "choice")
            _ = await ask(sock, dropped_by)
            done = (await until_event(client, "plan_done"))[-1]
            assert done["reason"] == "denied"
            await client.close()

    asyncio.run(scenario())
    [episode] = memory.episodes
    assert episode.end is PlanEnd.DENIED


@pytest.mark.parametrize(("number", "red"), [(3, True), (4, False)])
def test_only_a_press_that_ends_its_plan_is_shown_red(
    plugin: Path, sock: Path, number: int, red: bool
) -> None:
    steps, memory = PressSteps(pressing(number)), ScriptedMemory(None)

    async def scenario() -> None:
        async with running(pages(plugin, steps, ScriptedPresser(), memory), sock):
            client = await Client.connect(sock)
            assert (await client.ask({"cmd": "subscribe"}))["ok"]
            _ = await ask(sock, {"cmd": "transcript", "text": REQUEST})
            seen = await until_event(client, "pending")
            assert (seen[-1].get("risk") == "red") is red
            assert PAGE.controls[number - 1].control.name in str(seen[-1]["ask"])
            step = next(event for event in seen if event["event"] == "step")
            assert PAGE.controls[number - 1].control.name not in str(step)
            assert ((await held(sock))["risk"] == "red") is red
            assert (await ask(sock, {"cmd": "cancel"}))["ok"]
            await client.close()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "answered_by", [{"cmd": "transcript", "text": "confirmo"}, {"cmd": "confirm"}]
)
def test_esc_stops_a_plan_that_went_on_after_a_confirmation(
    plugin: Path, sock: Path, answered_by: Message
) -> None:
    steps = PressSteps(pressing(4), wait_for_stop=True)
    presser, memory = ScriptedPresser(None), ScriptedMemory(None)

    async def scenario() -> None:
        async with running(pages(plugin, steps, presser, memory), sock) as daemon:
            running_daemon: Daemon = daemon
            steps.daemon = running_daemon
            client = await Client.connect(sock)
            assert (await client.ask({"cmd": "subscribe"}))["ok"]
            _ = await ask(sock, {"cmd": "transcript", "text": REQUEST})
            _ = await until_event(client, "pending")
            talking = await Client.connect(sock)
            await talking.send(answered_by)
            _ = await until_event(client, "step")
            assert (await ask(sock, {"cmd": "cancel"}))["ok"]
            assert (await talking.receive())["reason"] == "cancelled"
            await talking.close()
            await client.close()

    asyncio.run(scenario())
    assert len(presser.calls) == 1
