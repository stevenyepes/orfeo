"""`scene_set` (D-112): a scene switches its profile, then runs its steps, each under
its own risk."""

from collections.abc import Mapping
from dataclasses import replace

import pytest

from orfeo.application.execute import Failed, Handled
from orfeo.application.ports import Failure
from orfeo.domain.history import Outcome
from orfeo.domain.intent import Command, MetaKind, Risk
from orfeo.domain.scenes import Scene, SceneStep
from orfeo.domain.session import Session
from tests.factories import make_intent
from tests.fakes import MemoryHistory, ScriptedNotifier, ScriptedRunner
from tests.unit.application.test_execute import ScriptedControls, executor, heard, meta, recorded

SCENE_SET = meta(MetaKind.SCENE_SET)
DND_ARGV = ("dms", "ipc", "call", "notifications", "enableDoNotDisturbIndefinitely")
DND = make_intent(
    "dnd_on",
    action=Command(DND_ARGV),
    slots={},
    templates={},
    undo=Command(("dms", "ipc", "call", "notifications", "disableDoNotDisturb")),
)
TAB_CLOSE = make_intent(
    "tab_close",
    action=Command(("wtype", "-M", "ctrl", "w")),
    slots={},
    templates={},
    undo=Command(("wtype", "-M", "ctrl", "-M", "shift", "t")),
)
MOVE = make_intent()
LOCK = make_intent(
    "lock",
    risk=Risk.YELLOW,
    action=Command(("loginctl", "lock-session")),
    slots={},
    templates={},
)
REBOOT = make_intent(
    "reboot", risk=Risk.RED, action=Command(("systemctl", "reboot")), slots={}, templates={}
)
GAMING = Scene(
    name="gaming",
    profile="gaming",
    steps=(SceneStep("dnd_on"), SceneStep("window_move_ws", {"ws": 3})),
)


class FixedScenes:
    def __init__(self, *scenes: Scene) -> None:
        self._scenes: Mapping[str, Scene] = {scene.name: scene for scene in scenes}

    def scene(self, name: str) -> Scene | None:
        return self._scenes.get(name)


def scene_run(
    scene: str,
    *scenes: Scene,
    controls: ScriptedControls | None = None,
    runner: ScriptedRunner | None = None,
    notifier: ScriptedNotifier | None = None,
    history: MemoryHistory | None = None,
    language: str = "es",
    session: Session | None = None,
) -> tuple[Failed | Handled, Session]:
    found = heard(SCENE_SET, language, scene=scene)
    run = replace(
        executor(
            {"x": found},
            catalog=(DND, MOVE, LOCK, REBOOT),
            controls=controls or ScriptedControls(),
            runner=runner,
            notifier=notifier,
            history=history,
        ),
        scenes=FixedScenes(*scenes),
    )
    report = run.run("x", session)
    assert isinstance(report.execution, Failed | Handled)
    return report.execution, report.session


def test_a_scene_switches_its_profile_then_runs_each_step() -> None:
    controls, runner = ScriptedControls(None), ScriptedRunner(None, None)
    notifier, history = ScriptedNotifier(None), MemoryHistory()
    execution, _ = scene_run(
        "gaming", GAMING, controls=controls, runner=runner, notifier=notifier, history=history
    )
    assert isinstance(execution, Handled)
    assert execution.detail == "scene gaming; profile gaming; ran dnd_on, window_move_ws"
    assert controls.calls == ["profile=gaming"]
    assert runner.calls == [DND_ARGV, ("hyprctl", "dispatch", "movetoworkspace", "3")]
    assert notifier.calls == [("Orfeo", "Escena: gaming")]
    entry = recorded(history)
    assert (entry.outcome, entry.meta) == (Outcome.RAN, MetaKind.SCENE_SET)


def test_a_scene_without_a_profile_keeps_the_one_in_force() -> None:
    focus = Scene(name="focus", steps=(SceneStep("dnd_on"),))
    notifier = ScriptedNotifier(None)
    execution, _ = scene_run(
        "focus", focus, runner=ScriptedRunner(None), notifier=notifier, language="en"
    )
    assert isinstance(execution, Handled)
    assert execution.detail == "scene focus; ran dnd_on"
    assert notifier.calls == [("Orfeo", "Scene: focus")]


def test_a_yellow_step_is_toasted_as_if_said_alone() -> None:
    away = Scene(name="away", steps=(SceneStep("lock"),))
    notifier = ScriptedNotifier(None, None)
    execution, _ = scene_run("away", away, runner=ScriptedRunner(None), notifier=notifier)
    assert isinstance(execution, Handled)
    assert notifier.calls == [("Orfeo", "Ran lock"), ("Orfeo", "Escena: away")]


def test_a_step_that_cannot_run_stops_the_scene_before_anything_changes() -> None:
    """ScriptedControls() and ScriptedRunner() fail the test on any call."""
    bad = Scene(name="bad", profile="gaming", steps=(SceneStep("dnd_on"), SceneStep("reboot")))
    execution, _ = scene_run("bad", bad)
    assert execution == Failed(
        heard(SCENE_SET, scene="bad"),
        None,
        Failure("scene bad: reboot: a scene runs no red intent; it needs a confirmation"),
    )


def test_a_failed_step_is_reported_and_the_others_still_run() -> None:
    controls = ScriptedControls(None)
    runner = ScriptedRunner(Failure("dms: not running"), None)
    execution, _ = scene_run("gaming", GAMING, controls=controls, runner=runner)
    assert isinstance(execution, Failed)
    assert execution.failure == Failure("scene gaming: dnd_on: dms: not running")
    assert len(runner.calls) == 2
    assert controls.calls == ["profile=gaming"]


CLOSED_TAB = Session(undoable=heard(TAB_CLOSE))
"""The user closed a tab, which "deshaz" would reopen, before saying the scene."""


def test_the_newest_step_a_scene_ran_is_what_undo_undoes() -> None:
    focus = Scene(name="focus", steps=(SceneStep("dnd_on"),))
    _, session = scene_run(
        "focus",
        focus,
        runner=ScriptedRunner(None),
        notifier=ScriptedNotifier(None),
        session=CLOSED_TAB,
    )
    assert session == Session(undoable=heard(DND))


def test_a_scene_whose_last_step_has_no_undo_leaves_nothing_to_undo() -> None:
    _, session = scene_run(
        "gaming",
        GAMING,
        controls=ScriptedControls(None),
        runner=ScriptedRunner(None, None),
        notifier=ScriptedNotifier(None),
        session=CLOSED_TAB,
    )
    assert session == Session()


def test_a_scene_that_failed_partway_still_spends_the_older_undo() -> None:
    focus = Scene(name="focus", steps=(SceneStep("dnd_on"), SceneStep("window_move_ws", {"ws": 3})))
    runner = ScriptedRunner(None, Failure("hyprctl: no window"))
    _, session = scene_run("focus", focus, runner=runner, session=CLOSED_TAB)
    assert session == Session(undoable=heard(DND))


def test_a_scene_that_changed_nothing_keeps_the_older_undo() -> None:
    _, session = scene_run("cine", GAMING, session=CLOSED_TAB)
    assert session == CLOSED_TAB


def test_a_profile_the_controls_refuse_runs_no_step() -> None:
    controls = ScriptedControls(Failure("cannot save state.toml"))
    execution, _ = scene_run("gaming", GAMING, controls=controls)
    assert execution == Failed(
        heard(SCENE_SET, scene="gaming"), None, Failure("cannot save state.toml")
    )


def test_an_unknown_scene_fails() -> None:
    execution, _ = scene_run("cine", GAMING)
    assert execution == Failed(heard(SCENE_SET, scene="cine"), None, Failure("no scene 'cine'"))


@pytest.mark.parametrize("controls", [True, False])
def test_without_the_daemon_a_scene_fails_and_says_why(*, controls: bool) -> None:
    """Scenes without controls, or controls without scenes."""
    found = heard(SCENE_SET, scene="gaming")
    run = executor({"x": found}, controls=ScriptedControls() if controls else None)
    if not controls:
        run = replace(run, scenes=FixedScenes(GAMING))
    execution = run.run("x").execution
    assert execution == Failed(found, None, Failure("scene_set needs the daemon (orfeo daemon)"))
