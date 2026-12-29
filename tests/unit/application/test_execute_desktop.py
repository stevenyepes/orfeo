"""A plan sees the desktop between its steps (D-241)."""

from collections.abc import Callable
from dataclasses import replace

import pytest

from orfeo.application.ports import PlanDone, PlanStep
from orfeo.domain.agent import launches
from orfeo.domain.catalog import Layer, Match
from orfeo.domain.desktop import Desktop, OpenWindow
from orfeo.domain.intent import Handler
from tests.factories import make_intent
from tests.fakes import ScriptedHandler, ScriptedRunner
from tests.unit.application.test_execute_act import REQUEST, ScriptedPlanner, acting, step

ONE = Desktop(OpenWindow("kitty", "1", "~"))
TWO = Desktop(OpenWindow("zen", "3", "Netflix"))
OPEN = make_intent("app_open", action=Handler("orfeo.apps:open"), slots={}, templates={})


class Desktops:
    """Each desktop in turn, and what was waited for."""

    def __init__(self, *desktops: Desktop | None) -> None:
        self._desktops: list[Desktop | None] = list(desktops)
        self.settled: list[Desktop | None] = []

    def now(self) -> Desktop | None:
        return self._desktops.pop(0)

    def settle_sound(self, stopped: Callable[[], bool]) -> None:
        pytest.fail(f"waited for a player: {stopped()}")

    def settle(self, before: Desktop | None, stopped: Callable[[], bool]) -> None:
        assert not stopped()
        self.settled.append(before)


def test_each_turn_sees_the_desktop_as_it_is_then() -> None:
    planner = ScriptedPlanner(step("play"), PlanDone(""))
    desktops = Desktops(ONE, TWO)
    _ = replace(acting(planner, runner=ScriptedRunner(None)), desktop=desktops).run(REQUEST)
    assert [course.desktop for course in planner.courses] == [ONE, TWO]
    assert desktops.settled == []


def test_a_desktop_that_cannot_be_read_leaves_the_plan_as_it_was() -> None:
    planner = ScriptedPlanner(PlanDone(""))
    _ = replace(acting(planner), desktop=Desktops(None)).run(REQUEST)
    assert planner.courses[0].desktop is None


def test_only_a_step_that_starts_something_is_waited_for() -> None:
    opens = Match(OPEN, {}, "es", Layer.AGENT)
    assert launches(opens, [("gtk-launch", "zen")])
    assert not launches(opens, [("hyprctl", "dispatch", "focuswindow")])
    assert not launches(step("play").match, [("playerctl", "play")])


def test_a_launch_is_waited_for_before_the_next_turn() -> None:
    planner = ScriptedPlanner(PlanStep(Match(OPEN, {}, "es", Layer.AGENT)), PlanDone(""))
    desktops = Desktops(ONE, TWO)
    handlers = {"orfeo.apps:open": ScriptedHandler(("gtk-launch", "zen"))}
    built = acting(planner, runner=ScriptedRunner(None), handlers=handlers)
    _ = replace(built, desktop=desktops).run(REQUEST)
    assert desktops.settled == [ONE]
