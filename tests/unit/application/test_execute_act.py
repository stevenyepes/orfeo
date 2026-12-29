"""`act` (D-116): the agent's plan, carried out one checked step at a time, each under
its own risk, recorded, shown and undone as if it was said alone."""

from dataclasses import replace

import pytest

from orfeo.application.execute import Acted, Answered, Asked, Cancelled, Executor, Failed, Ran
from orfeo.application.ports import (
    Failure,
    LookReport,
    PlanDone,
    PlanStep,
    PlanTurn,
    PlanUnusable,
    Reply,
    StepReport,
)
from orfeo.domain.agent import MAX_ACTIONS, OBSERVATION_LIMIT, UNUSABLE, Course, PlanEnd
from orfeo.domain.catalog import Layer, Match
from orfeo.domain.execution import Refusal
from orfeo.domain.history import Outcome
from orfeo.domain.intent import Command, Handler, MetaKind, Risk
from tests.factories import make_intent
from tests.fakes import MemoryHistory, ScriptedHandler, ScriptedNotifier, ScriptedRunner
from tests.unit.application.test_execute import executor, heard, meta

ACT = meta(MetaKind.ACT)
CONFIRM, CANCEL, UNDO = meta(MetaKind.CONFIRM), meta(MetaKind.CANCEL), meta(MetaKind.UNDO)
PLAY_ARGV = ("playerctl", "play")
PLAY = make_intent(
    "play", action=Command(PLAY_ARGV), slots={}, templates={}, undo=Command(("playerctl", "pause"))
)
MOVE = make_intent()
CLOSE_ARGV = ("hyprctl", "dispatch", "killactive")
CLOSE = make_intent(
    "window_close", risk=Risk.YELLOW, action=Command(CLOSE_ARGV), slots={}, templates={}
)
REBOOT_ARGV = ("systemctl", "reboot")
REBOOT = make_intent("reboot", risk=Risk.RED, action=Command(REBOOT_ARGV), slots={}, templates={})
NOW = make_intent("now_playing", action=Handler("orfeo.media:now_playing"), slots={}, templates={})
REQUEST = "pon música y sube el volumen"


def step(intent_id: str, **slots: int | str) -> PlanStep:
    found = {i.id: i for i in (PLAY, MOVE, CLOSE, REBOOT, NOW)}[intent_id]
    return PlanStep(Match(found, slots, "es", Layer.AGENT))


class ScriptedPlanner:
    """Gives each scripted turn in order; a turn more than scripted fails the test."""

    def __init__(self, *turns: PlanTurn, budget: float | None = 30.0) -> None:
        self._turns: list[PlanTurn] = list(turns)
        self._budget: float | None = budget
        self.courses: list[Course] = []

    def budget(self) -> float | None:
        return self._budget

    def turn(self, course: Course) -> PlanTurn:
        self.courses.append(course)
        if not self._turns:
            pytest.fail(f"unexpected turn {course.turns + 1}")
        return self._turns.pop(0)


class PlanWatch:
    """Records a plan's events; `stop_after` stops it once that many steps were shown."""

    def __init__(self, stop_after: int | None = None) -> None:
        self.courses: list[Course] = []
        self.steps: list[StepReport] = []
        self.looks: list[LookReport] = []
        self._stop_after: int | None = stop_after

    def stopped(self) -> bool:
        return self._stop_after is not None and len(self.steps) >= self._stop_after

    def started(self, course: Course) -> None:
        self.courses.append(course)

    def stepped(self, report: StepReport) -> None:
        self.steps.append(report)

    def looked(self, report: LookReport) -> None:
        self.looks.append(report)


def acting(
    planner: ScriptedPlanner,
    *,
    runner: ScriptedRunner | None = None,
    notifier: ScriptedNotifier | None = None,
    history: MemoryHistory | None = None,
    watch: PlanWatch | None = None,
    confirms: bool = True,
    hands_free: bool = False,
    handlers: dict[str, ScriptedHandler] | None = None,
) -> Executor:
    table = {
        REQUEST: heard(ACT),
        "confirmo": heard(CONFIRM),
        "cancela": heard(CANCEL),
        "deshaz": heard(UNDO),
    }
    built = executor(
        table,
        catalog=(PLAY, MOVE, CLOSE, REBOOT, NOW),
        runner=runner,
        notifier=notifier,
        history=history,
        handlers=handlers or {},
    )
    return replace(
        built,
        planner=planner,
        plans=watch or PlanWatch(),
        confirms=confirms,
        hands_free=hands_free,
    )


def test_a_plan_runs_each_step_then_ends_with_the_agent_s_words() -> None:
    runner, notifier, history = ScriptedRunner(None, None), ScriptedNotifier(None), MemoryHistory()
    watch = PlanWatch()
    planner = ScriptedPlanner(step("play"), step("window_move_ws", ws=3), PlanDone("Listo."))
    report = acting(planner, runner=runner, notifier=notifier, history=history, watch=watch).run(
        REQUEST
    )
    acted = report.execution
    assert isinstance(acted, Acted)
    assert (acted.end, acted.say, len(acted.steps)) == (PlanEnd.DONE, "Listo.", 2)
    assert runner.calls == [PLAY_ARGV, ("hyprctl", "dispatch", "movetoworkspace", "3")]
    assert notifier.calls == [(REQUEST, "Listo.")]
    assert [s.match.intent.id for s in watch.steps] == ["play", "window_move_ws"]
    assert [s.index for s in watch.steps] == [1, 2]
    assert watch.courses[0].request == REQUEST


def test_the_model_reads_what_each_step_did() -> None:
    planner = ScriptedPlanner(step("play"), step("window_move_ws", ws=3), PlanDone(""))
    _ = acting(planner, runner=ScriptedRunner(None, None)).run(REQUEST)
    assert planner.courses[2].seen == ("ran play: ok", "ran window_move_ws ws=3: ok")


def test_each_step_is_its_own_history_entry_via_the_agent() -> None:
    history = MemoryHistory()
    planner = ScriptedPlanner(step("play"), PlanDone("Ya suena."))
    notifier = ScriptedNotifier(None)
    _ = acting(planner, runner=ScriptedRunner(None), notifier=notifier, history=history).run(
        REQUEST
    )
    played, asked = history.entries
    assert (played.intent_id, played.layer, played.argv) == ("play", Layer.AGENT, PLAY_ARGV)
    assert played.detail == "via agent"
    assert (asked.intent_id, asked.meta, asked.outcome) == ("act", MetaKind.ACT, Outcome.RAN)
    assert asked.detail == "plan of 1 step; done"
    assert "Ya suena" not in str(history.entries)


def test_a_reply_is_read_back_and_decides_the_next_step() -> None:
    planner = ScriptedPlanner(step("now_playing"), step("play"), PlanDone(""))
    handlers = {"orfeo.media:now_playing": ScriptedHandler(Reply("Nothing is playing."))}
    notifier = ScriptedNotifier(None)
    report = acting(planner, runner=ScriptedRunner(None), notifier=notifier, handlers=handlers).run(
        REQUEST
    )
    assert isinstance(report.execution, Acted)
    assert isinstance(report.execution.steps[0], Answered)
    assert planner.courses[1].seen == ("now_playing answered: «Nothing is playing.»",)


def test_a_private_reply_never_reaches_the_model() -> None:
    planner = ScriptedPlanner(step("now_playing"), PlanDone(""))
    handlers = {"orfeo.media:now_playing": ScriptedHandler(Reply("secreto", toast="(oculto)"))}
    _ = acting(planner, notifier=ScriptedNotifier(None), handlers=handlers).run(REQUEST)
    assert planner.courses[1].seen == ("now_playing answered (kept from the model)",)


def test_a_failed_step_goes_back_to_the_model_and_the_plan_goes_on() -> None:
    """D-232: a failure is the step's observation; the model chooses again."""
    runner = ScriptedRunner(None, Failure("hyprctl: no"), None)
    history, notifier = MemoryHistory(), ScriptedNotifier(None)
    planner = ScriptedPlanner(
        step("play"),
        step("window_move_ws", ws=3),
        step("window_move_ws", ws=4),
        PlanDone("Música puesta y ventana en el 4."),
    )
    report = acting(planner, runner=runner, notifier=notifier, history=history).run(REQUEST)
    acted = report.execution
    assert isinstance(acted, Acted)
    assert (acted.end, acted.say) == (PlanEnd.DONE, "Música puesta y ventana en el 4.")
    assert isinstance(acted.steps[1], Failed)
    assert planner.courses[2].seen[1] == "window_move_ws ws=3 failed: «hyprctl: no»"
    assert len(runner.calls) == 3
    assert notifier.calls == [(REQUEST, "Música puesta y ventana en el 4.")]
    assert (history.entries[-1].outcome, history.entries[-1].detail) == (
        Outcome.RAN,
        "plan of 3 steps; done",
    )


def test_a_failed_step_opens_no_app_and_its_failure_text_is_clipped() -> None:
    runner = ScriptedRunner(Failure("x" * 500))
    planner = ScriptedPlanner(step("window_move_ws", ws=3), PlanDone(""))
    _ = acting(planner, runner=runner).run(REQUEST)
    after = planner.courses[1]
    assert after.opened == ()
    assert len(after.seen[0]) < OBSERVATION_LIMIT + 40


def test_a_tool_the_model_cannot_fill_is_ruled_out_and_the_next_turn_asked() -> None:
    runner, watch = ScriptedRunner(None), PlanWatch()
    planner = ScriptedPlanner(PlanUnusable(MOVE, UNUSABLE), step("play"), PlanDone(""))
    report = acting(planner, runner=runner, watch=watch).run(REQUEST)
    acted = report.execution
    assert isinstance(acted, Acted)
    assert acted.end is PlanEnd.DONE
    assert runner.calls == [PLAY_ARGV]
    again = planner.courses[1]
    assert (again.turns, again.actions, again.out) == (1, 0, frozenset({"window_move_ws"}))
    assert [shown.match.intent.id for shown in watch.steps] == ["play"]


def test_a_tool_ruled_out_for_one_part_of_the_request_does_the_next_one() -> None:
    runner = ScriptedRunner(None, None)
    planner = ScriptedPlanner(
        PlanUnusable(MOVE, UNUSABLE), step("play"), step("window_move_ws", ws=3), PlanDone("")
    )
    acted = acting(planner, runner=runner).run(REQUEST).execution
    assert isinstance(acted, Acted)
    assert acted.end is PlanEnd.DONE
    assert len(runner.calls) == 2
    assert [turn.out for turn in planner.courses[1:3]] == [{"window_move_ws"}, frozenset()]


def test_a_step_that_just_failed_asked_again_ends_the_plan_stuck_saying_what_it_tried() -> None:
    runner, notifier = ScriptedRunner(Failure("hyprctl: no")), ScriptedNotifier(None)
    planner = ScriptedPlanner(step("window_move_ws", ws=3), step("window_move_ws", ws=3))
    report = acting(planner, runner=runner, notifier=notifier).run(REQUEST)
    acted = report.execution
    assert isinstance(acted, Acted)
    assert acted.end is PlanEnd.STUCK
    assert len(runner.calls) == 1
    assert acted.say.startswith("No pude terminarlo: probé «")
    assert acted.say.endswith("Lo demás quedó sin hacer.")
    assert notifier.calls == [(REQUEST, acted.say)]


def test_the_same_step_failing_twice_ends_the_plan_stuck() -> None:
    runner = ScriptedRunner(Failure("hyprctl: no"), None, Failure("hyprctl: still no"))
    planner = ScriptedPlanner(
        step("window_move_ws", ws=3), step("play"), step("window_move_ws", ws=3)
    )
    report = acting(planner, runner=runner, notifier=ScriptedNotifier(None)).run(REQUEST)
    acted = report.execution
    assert isinstance(acted, Acted)
    assert acted.end is PlanEnd.STUCK
    assert len(runner.calls) == 3
    assert "Sí hice «" in acted.say


def test_two_tools_failing_alike_end_the_plan_stuck() -> None:
    runner = ScriptedRunner(Failure("dbus: down"), Failure("DBus:  down"))
    planner = ScriptedPlanner(step("play"), step("window_move_ws", ws=3))
    report = acting(planner, runner=runner, notifier=ScriptedNotifier(None)).run(REQUEST)
    assert isinstance(report.execution, Acted)
    assert report.execution.end is PlanEnd.STUCK


def test_a_step_that_failed_runs_again_once_another_step_mended_why() -> None:
    """A headset connected once it is paired: the same step after a different one."""
    runner = ScriptedRunner(Failure("not paired"), None, None)
    planner = ScriptedPlanner(
        step("window_move_ws", ws=3), step("play"), step("window_move_ws", ws=3), PlanDone("")
    )
    report = acting(planner, runner=runner).run(REQUEST)
    assert isinstance(report.execution, Acted)
    assert report.execution.end is PlanEnd.DONE
    assert len(runner.calls) == 3


def test_a_failed_step_counts_toward_the_actions_of_a_plan() -> None:
    """It reached the desktop, and may have changed it before it failed."""
    turns = [step("window_move_ws", ws=n) for n in range(1, MAX_ACTIONS + 2)]
    runner = ScriptedRunner(*[Failure(f"no {n}") for n in range(MAX_ACTIONS)])
    report = acting(ScriptedPlanner(*turns), runner=runner).run(REQUEST)
    assert isinstance(report.execution, Acted)
    assert report.execution.end is PlanEnd.LIMIT
    assert len(runner.calls) == MAX_ACTIONS


def test_a_stuck_plan_says_why_in_the_user_s_words_when_orfeo_knows_them() -> None:
    told = Failure("playerctl: No players found", said="No hay ningún reproductor abierto.")
    runner = ScriptedRunner(told)
    planner = ScriptedPlanner(step("play"), step("play"))
    report = acting(planner, runner=runner, notifier=ScriptedNotifier(None)).run(REQUEST)
    assert isinstance(report.execution, Acted)
    assert "y falló: No hay ningún reproductor abierto." in report.execution.say


def test_a_model_that_fails_ends_the_plan_and_says_why() -> None:
    history = MemoryHistory()
    planner = ScriptedPlanner(Failure("ollama: no answer"))
    report = acting(planner, history=history).run(REQUEST)
    assert isinstance(report.execution, Acted)
    assert (report.execution.end, report.execution.failure) == (
        PlanEnd.FAILED,
        Failure("ollama: no answer"),
    )
    assert history.entries[-1].outcome is Outcome.FAILED
    assert history.entries[-1].detail == "plan of 0 steps; failed: ollama: no answer"


def test_the_same_step_twice_in_a_row_ends_the_plan_done() -> None:
    """D-239: it was done, once; doing it again is not a plan's next step."""
    planner = ScriptedPlanner(step("window_move_ws", ws=3), step("window_move_ws", ws=3))
    runner = ScriptedRunner(None)
    report = acting(planner, runner=runner).run(REQUEST)
    assert isinstance(report.execution, Acted)
    assert report.execution.end is PlanEnd.DONE
    assert len(runner.calls) == 1


def test_an_action_asked_again_after_another_step_is_done_once() -> None:
    """D-239: the same action, the same slots, never runs twice in one plan."""
    planner = ScriptedPlanner(
        step("window_move_ws", ws=3), step("play"), step("window_move_ws", ws=3)
    )
    runner = ScriptedRunner(None, None)
    report = acting(planner, runner=runner).run(REQUEST)
    assert isinstance(report.execution, Acted)
    assert report.execution.end is PlanEnd.DONE
    assert len(runner.calls) == 2


def test_an_action_with_other_slots_runs_again() -> None:
    planner = ScriptedPlanner(
        step("window_move_ws", ws=3), step("play"), step("window_move_ws", ws=4), PlanDone("Listo.")
    )
    runner = ScriptedRunner(None, None, None)
    report = acting(planner, runner=runner, notifier=ScriptedNotifier(None)).run(REQUEST)
    assert isinstance(report.execution, Acted)
    assert len(runner.calls) == 3


def test_a_plan_does_at_most_four_things() -> None:
    turns = [step("window_move_ws", ws=n) for n in range(1, MAX_ACTIONS + 2)]
    runner = ScriptedRunner(*[None] * MAX_ACTIONS)
    report = acting(ScriptedPlanner(*turns), runner=runner).run(REQUEST)
    assert isinstance(report.execution, Acted)
    assert report.execution.end is PlanEnd.LIMIT
    assert len(runner.calls) == MAX_ACTIONS


def test_a_plan_whose_time_is_out_asks_no_more() -> None:
    """The stepping clock moves a second per reading: a 1.2 s plan has one turn."""
    planner = ScriptedPlanner(step("play"), budget=1.2)
    report = acting(planner, runner=ScriptedRunner(None)).run(REQUEST)
    assert isinstance(report.execution, Acted)
    assert report.execution.end is PlanEnd.BUDGET
    assert len(planner.courses) == 1


def test_a_stopped_plan_ends_between_steps_and_a_cancel_after_it_has_done_its_job() -> None:
    watch = PlanWatch(stop_after=1)
    planner = ScriptedPlanner(step("play"))
    run = acting(planner, runner=ScriptedRunner(None), watch=watch)
    report = run.run(REQUEST)
    assert isinstance(report.execution, Acted)
    assert report.execution.end is PlanEnd.CANCELLED
    assert report.session.halted
    assert len(planner.courses) == 1
    cancelled = run.run("cancela", report.session)
    assert cancelled.execution is not None
    assert not isinstance(cancelled.execution, Failed)
    assert not cancelled.session.halted


def test_a_red_step_waits_for_confirmation_and_states_its_plan() -> None:
    notifier = ScriptedNotifier(None)
    planner = ScriptedPlanner(step("play"), step("reboot"))
    run = acting(planner, runner=ScriptedRunner(None), notifier=notifier)
    report = run.run(REQUEST)
    acted = report.execution
    assert isinstance(acted, Acted)
    assert acted.end is None
    assert isinstance(acted.held, Asked)
    assert acted.held.plan == "Paso 2 de un plan; ya hecho: play"
    pending = report.session.pending
    assert pending is not None
    assert pending.plan is not None
    assert pending.plan.done == ("play",)
    title, body = notifier.calls[0]
    assert "Paso 2 de un plan; ya hecho: play: reboot: systemctl reboot" in body
    assert title == "¿Confirmas?"


def test_a_confirmed_red_step_runs_and_ends_the_plan() -> None:
    runner, history = ScriptedRunner(None, None), MemoryHistory()
    planner = ScriptedPlanner(step("play"), step("reboot"))
    run = acting(planner, runner=runner, notifier=ScriptedNotifier(None, None), history=history)
    held = run.run(REQUEST)
    report = run.run("confirmo", held.session)
    acted = report.execution
    assert isinstance(acted, Acted)
    assert (acted.end, acted.via) == (PlanEnd.DONE, heard(CONFIRM))
    assert runner.calls == [PLAY_ARGV, REBOOT_ARGV]
    assert report.session.pending is None
    rebooted = history.entries[-2]
    assert (rebooted.intent_id, rebooted.layer, rebooted.argv) == (
        "reboot",
        Layer.AGENT,
        REBOOT_ARGV,
    )


def test_the_wait_for_a_confirmation_costs_the_plan_no_time() -> None:
    planner = ScriptedPlanner(step("reboot"), budget=30.0)
    report = acting(planner, notifier=ScriptedNotifier(None)).run(REQUEST)
    pending = report.session.pending
    assert pending is not None
    assert pending.plan is not None
    left = pending.plan.left
    assert left == 29.0


def test_anything_but_confirmo_drops_the_held_step_and_the_plan() -> None:
    runner = ScriptedRunner()
    planner = ScriptedPlanner(step("reboot"))
    run = acting(planner, runner=runner, notifier=ScriptedNotifier(None, None))
    held = run.run(REQUEST)
    report = run.run("pon música y sube el volumen", held.session)
    assert isinstance(report.execution, Cancelled)
    assert report.session.pending is None
    assert runner.calls == []


def test_hands_free_a_yellow_step_waits_and_once_confirmed_the_plan_goes_on() -> None:
    runner = ScriptedRunner(None, None)
    notifier = ScriptedNotifier(None, None, None)
    planner = ScriptedPlanner(step("window_close"), step("play"), PlanDone("Hecho."))
    run = acting(planner, runner=runner, notifier=notifier, hands_free=True)
    held = run.run(REQUEST)
    assert isinstance(held.execution, Acted)
    assert held.execution.held is not None
    assert runner.calls == []
    report = run.run("confirmo", held.session)
    acted = report.execution
    assert isinstance(acted, Acted)
    assert (acted.end, acted.say) == (PlanEnd.DONE, "Hecho.")
    assert runner.calls == [CLOSE_ARGV, PLAY_ARGV]


def test_a_confirmed_yellow_step_that_fails_lets_the_plan_go_on() -> None:
    runner = ScriptedRunner(Failure("hyprctl: no"), None)
    notifier = ScriptedNotifier(None, None, None)
    planner = ScriptedPlanner(step("window_close"), step("play"), PlanDone("Hecho."))
    run = acting(planner, runner=runner, notifier=notifier, hands_free=True)
    held = run.run(REQUEST)
    report = run.run("confirmo", held.session)
    acted = report.execution
    assert isinstance(acted, Acted)
    assert (acted.end, acted.say) == (PlanEnd.DONE, "Hecho.")
    assert planner.courses[1].seen == ("window_close failed: «hyprctl: no»",)


def test_a_confirmed_red_step_that_fails_ends_the_plan_failed() -> None:
    runner = ScriptedRunner(Failure("systemctl: no"))
    planner = ScriptedPlanner(step("reboot"))
    run = acting(planner, runner=runner, notifier=ScriptedNotifier(None, None))
    held = run.run(REQUEST)
    report = run.run("confirmo", held.session)
    assert isinstance(report.execution, Acted)
    assert report.execution.end is PlanEnd.FAILED


def test_by_push_to_talk_a_yellow_step_runs_with_its_toast() -> None:
    runner, notifier = ScriptedRunner(None), ScriptedNotifier(None)
    planner = ScriptedPlanner(step("window_close"), PlanDone(""))
    report = acting(planner, runner=runner, notifier=notifier).run(REQUEST)
    assert isinstance(report.execution, Acted)
    assert report.execution.end is PlanEnd.DONE
    assert notifier.calls == [("Orfeo", "Ran window_close")]


def test_without_a_daemon_a_red_step_is_refused_and_ends_the_plan() -> None:
    planner = ScriptedPlanner(step("reboot"))
    report = acting(planner, confirms=False).run(REQUEST)
    acted = report.execution
    assert isinstance(acted, Acted)
    assert acted.end is PlanEnd.REFUSED
    refused = acted.steps[0]
    assert getattr(refused, "reason", None) is Refusal.NEEDS_CONFIRMATION


def test_deshaz_undoes_only_the_last_step() -> None:
    runner = ScriptedRunner(None, None, None)
    planner = ScriptedPlanner(step("window_move_ws", ws=3), step("play"), PlanDone(""))
    run = acting(planner, runner=runner, notifier=ScriptedNotifier(None))
    done = run.run(REQUEST)
    assert done.session.undoable is not None
    assert done.session.undoable.intent.id == "play"
    undone = run.run("deshaz", done.session)
    assert isinstance(undone.execution, Ran)
    assert runner.calls[-1] == ("playerctl", "pause")


def test_without_an_agent_model_act_fails() -> None:
    report = acting(ScriptedPlanner(budget=None)).run(REQUEST)
    assert report.execution == Failed(
        heard(ACT), None, Failure("no agent model: set [layers.agent]")
    )


def test_without_a_planner_act_fails() -> None:
    report = replace(acting(ScriptedPlanner()), planner=None).run(REQUEST)
    assert isinstance(report.execution, Failed)
