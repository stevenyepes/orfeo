"""Each plan kept as an episode once it ends (D-230): exactly once, at its real end and
not while a step waits for "confirmo", and never with the words of a text slot."""

from dataclasses import replace

from orfeo.application.execute import Acted, Executor
from orfeo.application.ports import Failure, PlanDone, PlanLook, PlanStep, PlanUnusable
from orfeo.domain.agent import (
    UNUSABLE,
    EpisodeSlot,
    EpisodeStep,
    PlanEnd,
    StepKind,
    StepOutcome,
)
from orfeo.domain.catalog import Layer, Match
from orfeo.domain.language import Language
from tests.fakes import (
    START,
    MemoryHistory,
    ScriptedHandler,
    ScriptedMemory,
    ScriptedNotifier,
    ScriptedRunner,
)
from tests.unit.application.test_execute_act import (
    MOVE,
    REQUEST,
    ScriptedPlanner,
    acting,
    step,
)
from tests.unit.application.test_execute_look import REQUEST as LOOK_REQUEST
from tests.unit.application.test_execute_look import (
    SEARCH,
    SEARCH_ARGV,
    SELECTION,
    ScriptedLooker,
    looking,
)

WORDS = "receta secreta de la abuela"


def kept(executor: Executor, memory: ScriptedMemory) -> Executor:
    return replace(executor, memory=memory)


def test_a_done_plan_is_kept_once_with_each_step() -> None:
    memory = ScriptedMemory(None)
    planner = ScriptedPlanner(step("play"), step("window_move_ws", ws=3), PlanDone("Listo."))
    run = kept(
        acting(planner, runner=ScriptedRunner(None, None), notifier=ScriptedNotifier(None)),
        memory,
    )
    report = run.run(REQUEST)
    assert isinstance(report.execution, Acted)
    assert report.unrecorded is None
    (episode,) = memory.episodes
    assert (episode.request, episode.language, episode.end) == (REQUEST, Language.ES, PlanEnd.DONE)
    assert episode.at == START
    assert episode.seconds > 0
    assert episode.steps == (
        EpisodeStep(StepKind.ACTION, "play", StepOutcome.RAN),
        EpisodeStep(
            StepKind.ACTION, "window_move_ws", StepOutcome.RAN, slots=(EpisodeSlot("ws", 3),)
        ),
    )


def test_a_recovered_plan_is_kept_once_with_the_step_that_failed_and_why() -> None:
    """D-232: the failed step no longer ends the plan, and is still traced."""
    memory = ScriptedMemory(None)
    planner = ScriptedPlanner(
        step("window_move_ws", ws=3), step("window_move_ws", ws=4), PlanDone("En el 4.")
    )
    runner = ScriptedRunner(Failure("hyprctl: no"), None)
    run = kept(acting(planner, runner=runner, notifier=ScriptedNotifier(None)), memory)
    _ = run.run(REQUEST)
    (episode,) = memory.episodes
    assert episode.end is PlanEnd.DONE
    assert [(s.name, s.outcome, s.reason, s.slots) for s in episode.steps] == [
        ("window_move_ws", StepOutcome.FAILED, "hyprctl: no", (EpisodeSlot("ws", 3),)),
        ("window_move_ws", StepOutcome.RAN, None, (EpisodeSlot("ws", 4),)),
    ]


def test_a_tool_ruled_out_is_kept_as_refused_with_why_and_a_stuck_plan_once() -> None:
    memory = ScriptedMemory(None)
    planner = ScriptedPlanner(PlanUnusable(MOVE, UNUSABLE), step("play"), step("play"))
    runner = ScriptedRunner(Failure("playerctl: no"))
    run = kept(acting(planner, runner=runner, notifier=ScriptedNotifier(None)), memory)
    _ = run.run(REQUEST)
    (episode,) = memory.episodes
    assert episode.end is PlanEnd.STUCK
    assert [(s.name, s.outcome, s.reason) for s in episode.steps] == [
        ("window_move_ws", StepOutcome.REFUSED, UNUSABLE),
        ("play", StepOutcome.FAILED, "playerctl: no"),
    ]


def test_a_plan_whose_model_fails_is_kept_with_no_step() -> None:
    memory = ScriptedMemory(None)
    _ = kept(acting(ScriptedPlanner(Failure("ollama: no answer"))), memory).run(REQUEST)
    (episode,) = memory.episodes
    assert (episode.end, episode.steps) == (PlanEnd.FAILED, ())


def test_a_held_step_keeps_nothing_until_it_is_confirmed_then_one_episode() -> None:
    memory = ScriptedMemory(None)
    planner = ScriptedPlanner(step("play"), step("reboot"))
    run = kept(
        acting(planner, runner=ScriptedRunner(None, None), notifier=ScriptedNotifier(None, None)),
        memory,
    )
    held = run.run(REQUEST)
    assert isinstance(held.execution, Acted)
    assert held.execution.end is None
    assert memory.episodes == []
    report = run.run("confirmo", held.session)
    assert isinstance(report.execution, Acted)
    (episode,) = memory.episodes
    assert episode.end is PlanEnd.DONE
    assert episode.steps == (
        EpisodeStep(StepKind.ACTION, "play", StepOutcome.RAN),
        EpisodeStep(StepKind.ACTION, "reboot", StepOutcome.RAN, held=True),
    )


def test_a_yellow_step_confirmed_hands_free_lets_the_plan_go_on_to_one_episode() -> None:
    memory = ScriptedMemory(None)
    planner = ScriptedPlanner(step("window_close"), step("play"), PlanDone(""))
    run = kept(
        acting(
            planner,
            runner=ScriptedRunner(None, None),
            notifier=ScriptedNotifier(None, None),
            hands_free=True,
        ),
        memory,
    )
    held = run.run(REQUEST)
    assert memory.episodes == []
    _ = run.run("confirmo", held.session)
    (episode,) = memory.episodes
    assert [(s.name, s.held) for s in episode.steps] == [("window_close", True), ("play", False)]
    assert episode.end is PlanEnd.DONE


def test_a_held_step_dropped_is_kept_as_denied() -> None:
    memory = ScriptedMemory(None)
    planner = ScriptedPlanner(step("play"), step("reboot"))
    run = kept(
        acting(planner, runner=ScriptedRunner(None), notifier=ScriptedNotifier(None)), memory
    )
    held = run.run(REQUEST)
    pending = held.session.pending
    assert pending is not None
    assert run.plan_dropped(pending) is None
    (episode,) = memory.episodes
    assert episode.end is PlanEnd.DENIED
    assert episode.steps[-1] == EpisodeStep(
        StepKind.ACTION, "reboot", StepOutcome.DENIED, held=True
    )


def test_a_text_slot_keeps_only_its_length() -> None:
    memory = ScriptedMemory(None)
    searched = PlanStep(Match(SEARCH, {"text": WORDS}, "es", Layer.AGENT))
    run = looking(
        ScriptedPlanner(searched, PlanDone("")),
        ScriptedLooker(),
        runner=ScriptedRunner(None),
        handler=ScriptedHandler(SEARCH_ARGV),
    )
    _ = kept(run, memory).run(LOOK_REQUEST)
    (episode,) = memory.episodes
    assert episode.steps == (
        EpisodeStep(
            StepKind.ACTION,
            "web_search",
            StepOutcome.RAN,
            slots=(EpisodeSlot("text", length=len(WORDS)),),
        ),
    )
    assert WORDS not in repr(episode)


def test_a_look_keeps_its_source_and_length_never_what_it_read() -> None:
    memory = ScriptedMemory(None)
    planner = ScriptedPlanner(PlanLook(SELECTION), PlanDone(""))
    _ = kept(looking(planner, ScriptedLooker(WORDS)), memory).run(LOOK_REQUEST)
    (episode,) = memory.episodes
    assert episode.steps == (
        EpisodeStep(StepKind.LOOK, "read_selection", StepOutcome.LOOKED, read=len(WORDS)),
    )
    assert WORDS not in repr(episode)


def test_a_look_held_and_dropped_is_kept_as_denied() -> None:
    memory = ScriptedMemory(None)
    run = looking(
        ScriptedPlanner(PlanLook(SELECTION)),
        ScriptedLooker(),
        notifier=ScriptedNotifier(None),
        hands_free=True,
    )
    held = kept(run, memory).run(LOOK_REQUEST)
    assert memory.episodes == []
    pending = held.session.pending
    assert pending is not None
    assert kept(run, memory).plan_dropped(pending) is None
    (episode,) = memory.episodes
    assert episode.steps == (EpisodeStep(StepKind.LOOK, "read_selection", StepOutcome.DENIED),)


def test_an_episode_not_kept_is_said_and_the_plan_stands() -> None:
    memory = ScriptedMemory(Failure("cannot keep an episode in memory.db: SQLITE_FULL"))
    history = MemoryHistory()
    planner = ScriptedPlanner(step("play"), PlanDone(""))
    report = kept(acting(planner, runner=ScriptedRunner(None), history=history), memory).run(
        REQUEST
    )
    acted = report.execution
    assert isinstance(acted, Acted)
    assert acted.end is PlanEnd.DONE
    assert str(report.unrecorded) == (
        "plan not kept: cannot keep an episode in memory.db: SQLITE_FULL"
    )
    assert [entry.intent_id for entry in history.entries] == ["play", "act"]


def test_without_a_memory_nothing_is_kept_and_nothing_fails() -> None:
    planner = ScriptedPlanner(step("play"), PlanDone(""))
    report = acting(planner, runner=ScriptedRunner(None)).run(REQUEST)
    assert report.unrecorded is None
