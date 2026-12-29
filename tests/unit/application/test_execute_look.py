"""A plan's looks (D-123): the selection or the screen read before acting, a looked
value always said back for "confirmo", and nothing read ever shown or recorded."""

import shlex
from dataclasses import replace

import pytest

from orfeo.application.execute import Acted, Asked, Executor, Ran, Refused
from orfeo.application.ports import Failure, LookReport, PlanDone, PlanLook, PlanStep
from orfeo.domain.agent import MAX_LOOKS, Look, PlanEnd, Target, pointer_refusal
from orfeo.domain.catalog import Layer, Match
from orfeo.domain.execution import Refusal
from orfeo.domain.history import Outcome
from orfeo.domain.intent import Handler, MetaKind
from orfeo.domain.language import Language
from orfeo.domain.slots import TextSlot
from tests.factories import make_intent
from tests.fakes import MemoryHistory, ScriptedHandler, ScriptedNotifier, ScriptedRunner
from tests.unit.application.test_execute import executor, heard, meta
from tests.unit.application.test_execute_act import (
    ACT,
    CANCEL,
    CONFIRM,
    PLAY,
    PLAY_ARGV,
    PlanWatch,
    ScriptedPlanner,
    step,
)

REPEAT = meta(MetaKind.REPEAT)
SEARCH = make_intent(
    "web_search",
    action=Handler("orfeo.web:search"),
    slots={"text": TextSlot(name="text")},
    templates={},
)
REQUEST = "busca lo que tengo seleccionado"
ERROR = "TypeError: x is undefined"
SEARCH_ARGV = ("xdg-open", "https://duckduckgo.com/?q=TypeError")
SCREEN = Look(Target.SCREEN, "¿qué error muestra?")
SELECTION = Look(Target.SELECTION)


class ScriptedLooker:
    """A `Looker` that gives each scripted result in turn; a look more than scripted
    fails the test."""

    def __init__(self, *results: str | Failure) -> None:
        self._results: list[str | Failure] = list(results)
        self.calls: list[tuple[Target, str]] = []

    def selection(self) -> str | Failure:
        return self._next(Target.SELECTION, "")

    def screen(self, question: str, language: Language, *, budget: float) -> str | Failure:
        assert (language, budget > 0) == (Language.ES, True)
        return self._next(Target.SCREEN, question)

    def _next(self, target: Target, question: str) -> str | Failure:
        if not self._results:
            pytest.fail(f"unexpected look at {target}")
        self.calls.append((target, question))
        return self._results.pop(0)


def looked_search(text: str = ERROR) -> PlanStep:
    return PlanStep(Match(SEARCH, {"text": text}, "es", Layer.AGENT), looked=("text",))


def looking(
    planner: ScriptedPlanner,
    looker: ScriptedLooker,
    *,
    runner: ScriptedRunner | None = None,
    notifier: ScriptedNotifier | None = None,
    history: MemoryHistory | None = None,
    watch: PlanWatch | None = None,
    handler: ScriptedHandler | None = None,
    confirms: bool = True,
    hands_free: bool = False,
) -> Executor:
    table = {
        REQUEST: heard(ACT),
        "confirmo": heard(CONFIRM),
        "cancela": heard(CANCEL),
        "otra vez": heard(REPEAT),
    }
    built = executor(
        table,
        catalog=(PLAY, SEARCH),
        runner=runner,
        notifier=notifier,
        history=history,
        handlers={"orfeo.web:search": handler or ScriptedHandler()},
    )
    return replace(
        built,
        planner=planner,
        plans=watch or PlanWatch(),
        looker=looker,
        confirms=confirms,
        hands_free=hands_free,
    )


def test_by_push_to_talk_a_look_runs_unasked_and_the_model_reads_it() -> None:
    watch = PlanWatch()
    planner = ScriptedPlanner(PlanLook(SELECTION), PlanDone("Nada que buscar."))
    looker = ScriptedLooker(ERROR)
    report = looking(planner, looker, notifier=ScriptedNotifier(None), watch=watch).run(REQUEST)
    acted = report.execution
    assert isinstance(acted, Acted)
    assert (acted.end, acted.steps, acted.looks) == (PlanEnd.DONE, (), 1)
    after = planner.courses[1]
    assert after.seen == (f"read_selection: «{ERROR}»",)
    assert (after.sources, after.looks, after.actions, after.turns) == ((ERROR,), 1, 0, 1)
    assert watch.looks == [LookReport(Target.SELECTION, "looked")]
    assert watch.steps == []


def test_a_look_that_reads_nothing_tells_the_model_why_and_the_plan_goes_on() -> None:
    watch = PlanWatch()
    planner = ScriptedPlanner(PlanLook(SCREEN), PlanDone(""))
    looker = ScriptedLooker(Failure("no vision model: [layers.vision] is off or has no provider"))
    report = looking(planner, looker, watch=watch).run(REQUEST)
    assert isinstance(report.execution, Acted)
    assert report.execution.end is PlanEnd.DONE
    assert looker.calls == [(Target.SCREEN, "¿qué error muestra?")]
    assert planner.courses[1].seen == (
        "look_screen refused: no vision model: [layers.vision] is off or has no provider",
    )
    assert planner.courses[1].sources == ()
    assert watch.looks[0].outcome == "refused"


def test_without_a_looker_a_look_is_refused_and_the_plan_goes_on() -> None:
    planner = ScriptedPlanner(PlanLook(SELECTION), PlanDone(""))
    run = replace(looking(planner, ScriptedLooker()), looker=None)
    report = run.run(REQUEST)
    assert isinstance(report.execution, Acted)
    assert planner.courses[1].seen == ("read_selection refused: nothing can be read here",)


def test_a_look_past_max_looks_ends_the_plan_at_its_limit() -> None:
    looks = [PlanLook(SELECTION)] * (MAX_LOOKS + 1)
    looker = ScriptedLooker(*["x"] * MAX_LOOKS)
    report = looking(ScriptedPlanner(*looks), looker).run(REQUEST)
    acted = report.execution
    assert isinstance(acted, Acted)
    assert (acted.end, acted.looks) == (PlanEnd.LIMIT, MAX_LOOKS)


def test_a_looked_step_is_held_and_its_question_names_the_value() -> None:
    notifier, watch = ScriptedNotifier(None), PlanWatch()
    handler = ScriptedHandler(SEARCH_ARGV)
    planner = ScriptedPlanner(PlanLook(SELECTION), looked_search())
    run = looking(planner, ScriptedLooker(ERROR), notifier=notifier, watch=watch, handler=handler)
    report = run.run(REQUEST)
    acted = report.execution
    assert isinstance(acted, Acted)
    assert isinstance(acted.held, Asked)
    assert acted.held.looked == f"text «{ERROR}»"
    title, body = notifier.calls[0]
    assert title == "¿Confirmas?"
    assert body.startswith(
        f"Paso 1 de un plan: web_search: {shlex.join(SEARCH_ARGV)}; text «{ERROR}»"
    )
    assert (watch.steps[0].outcome, watch.steps[0].looked) == ("pending", True)
    pending = report.session.pending
    assert pending is not None
    assert pending.looked == f"text «{ERROR}»"


def test_a_confirmed_looked_step_runs_and_the_plan_goes_on() -> None:
    runner, history = ScriptedRunner(None, None), MemoryHistory()
    planner = ScriptedPlanner(
        PlanLook(SELECTION), looked_search(), step("play"), PlanDone("Buscado.")
    )
    run = looking(
        planner,
        ScriptedLooker(ERROR),
        runner=runner,
        notifier=ScriptedNotifier(None, None, None),
        history=history,
        handler=ScriptedHandler(SEARCH_ARGV),
    )
    held = run.run(REQUEST)
    report = run.run("confirmo", held.session)
    acted = report.execution
    assert isinstance(acted, Acted)
    assert (acted.end, acted.say) == (PlanEnd.DONE, "Buscado.")
    assert runner.calls == [SEARCH_ARGV, PLAY_ARGV]
    searched = next(e for e in history.entries if e.intent_id == "web_search")
    assert (searched.detail, dict(searched.slots)) == ("via agent, looked", {"text": ERROR})
    played = next(e for e in history.entries if e.intent_id == "play")
    assert played.detail == "via agent"


def test_anything_but_confirmo_drops_a_looked_step_and_the_plan() -> None:
    runner = ScriptedRunner()
    planner = ScriptedPlanner(PlanLook(SELECTION), looked_search())
    run = looking(
        planner,
        ScriptedLooker(ERROR),
        runner=runner,
        notifier=ScriptedNotifier(None, None),
        handler=ScriptedHandler(SEARCH_ARGV),
    )
    held = run.run(REQUEST)
    report = run.run("cancela", held.session)
    assert report.session.pending is None
    assert runner.calls == []


def test_without_a_daemon_a_looked_step_is_refused_and_ends_the_plan() -> None:
    planner = ScriptedPlanner(PlanLook(SELECTION), looked_search())
    report = looking(planner, ScriptedLooker(ERROR), confirms=False).run(REQUEST)
    acted = report.execution
    assert isinstance(acted, Acted)
    assert acted.end is PlanEnd.REFUSED
    assert acted.steps == (Refused(looked_search().match, Refusal.NEEDS_CONFIRMATION),)


def test_nothing_a_look_read_reaches_the_history_but_the_confirmed_value() -> None:
    history = MemoryHistory()
    selection = "secreto de la selección y TypeError"
    planner = ScriptedPlanner(PlanLook(SELECTION), PlanLook(SCREEN), PlanDone("Visto."))
    looker = ScriptedLooker(selection, 'Muestra "otro secreto".')
    _ = looking(planner, looker, history=history, notifier=ScriptedNotifier(None)).run(REQUEST)
    [entry] = history.entries
    assert (entry.outcome, entry.detail) == (Outcome.RAN, "plan of 0 steps, 2 looks; done")
    assert "secreto" not in repr(history.entries)


def test_hands_free_a_look_is_asked_before_it_reads_anything() -> None:
    notifier, watch = ScriptedNotifier(None), PlanWatch()
    looker = ScriptedLooker()
    run = looking(
        ScriptedPlanner(PlanLook(SCREEN)), looker, notifier=notifier, watch=watch, hands_free=True
    )
    report = run.run(REQUEST)
    acted = report.execution
    assert isinstance(acted, Acted)
    assert isinstance(acted.held, Asked)
    assert acted.held.look is Target.SCREEN
    assert looker.calls == []
    assert notifier.calls[0][0] == "¿Miro la pantalla?"
    pending = report.session.pending
    assert pending is not None
    assert pending.plan is not None
    assert pending.plan.waiting == SCREEN
    assert watch.looks == [LookReport(Target.SCREEN, "pending")]


def test_hands_free_a_confirmed_look_reads_and_the_plan_goes_on() -> None:
    looker = ScriptedLooker('Dice "ENOENT".')
    planner = ScriptedPlanner(PlanLook(SCREEN), PlanDone("Es ENOENT."))
    run = looking(planner, looker, notifier=ScriptedNotifier(None, None), hands_free=True)
    held = run.run(REQUEST)
    report = run.run("confirmo", held.session)
    acted = report.execution
    assert isinstance(acted, Acted)
    assert (acted.end, acted.say, acted.looks) == (PlanEnd.DONE, "Es ENOENT.", 1)
    assert planner.courses[1].sources == ("ENOENT",)
    assert planner.courses[1].waiting is None


def test_hands_free_a_look_not_confirmed_reads_nothing() -> None:
    looker = ScriptedLooker()
    run = looking(
        ScriptedPlanner(PlanLook(SELECTION)),
        looker,
        notifier=ScriptedNotifier(None, None),
        hands_free=True,
    )
    held = run.run(REQUEST)
    report = run.run("cancela", held.session)
    assert report.session.pending is None
    assert looker.calls == []


def test_a_tap_confirms_a_held_look_too() -> None:
    looker = ScriptedLooker("texto")
    planner = ScriptedPlanner(PlanLook(SELECTION), PlanDone(""))
    run = looking(planner, looker, notifier=ScriptedNotifier(None, None), hands_free=True)
    held = run.run(REQUEST)
    done, _ = run.confirm(held.session)
    assert isinstance(done, Acted)
    assert done.end is PlanEnd.DONE
    assert looker.calls == [(Target.SELECTION, "")]


def test_otra_vez_repeats_a_looked_step_unasked_by_push_to_talk() -> None:
    runner, history = ScriptedRunner(None, None), MemoryHistory()
    planner = ScriptedPlanner(PlanLook(SELECTION), looked_search(), PlanDone(""))
    handler = ScriptedHandler(SEARCH_ARGV, SEARCH_ARGV)
    run = looking(
        planner,
        ScriptedLooker(ERROR),
        runner=runner,
        notifier=ScriptedNotifier(None, None, None),
        history=history,
        handler=handler,
    )
    held = run.run(REQUEST)
    went = run.run("confirmo", held.session)
    again = run.run("otra vez", went.session)
    assert isinstance(again.execution, Ran)
    assert runner.calls == [SEARCH_ARGV, SEARCH_ARGV]


def test_otra_vez_asks_before_it_repeats_a_looked_step_hands_free() -> None:
    runner, history = ScriptedRunner(None), MemoryHistory()
    planner = ScriptedPlanner(PlanLook(SELECTION), looked_search(), PlanDone(""))
    handler = ScriptedHandler(SEARCH_ARGV, SEARCH_ARGV)
    pushed = looking(
        planner,
        ScriptedLooker(ERROR),
        runner=runner,
        notifier=ScriptedNotifier(None, None, None),
        history=history,
        handler=handler,
    )
    held = pushed.run(REQUEST)
    went = pushed.run("confirmo", held.session)
    again = replace(pushed, hands_free=True).run("otra vez", went.session)
    assert isinstance(again.execution, Asked)
    assert again.execution.via is not None
    assert runner.calls == [SEARCH_ARGV]
    pending = again.session.pending
    assert pending is not None
    assert pending.match.slots == {"text": ERROR}


def test_otra_vez_hands_free_repeats_a_step_nobody_looked_for_unasked() -> None:
    runner, history = ScriptedRunner(None, None), MemoryHistory()
    planner = ScriptedPlanner(step("play"), PlanDone(""))
    run = looking(
        planner,
        ScriptedLooker(),
        runner=runner,
        notifier=ScriptedNotifier(None, None),
        history=history,
    )
    went = run.run(REQUEST)
    again = replace(run, hands_free=True).run("otra vez", went.session)
    assert isinstance(again.execution, Ran)
    assert runner.calls == [PLAY_ARGV, PLAY_ARGV]


def said_search(text: str) -> PlanStep:
    return PlanStep(Match(SEARCH, {"text": text}, "es", Layer.AGENT))


def test_a_step_whose_text_only_points_runs_nothing_and_is_told_once() -> None:
    """D-136: seen with gemma4, "busca lo seleccionado" searched for those words. The
    step is refused before anything resolves or runs, costs no action, and the model
    reads to look first."""
    watch = PlanWatch()
    planner = ScriptedPlanner(said_search("lo seleccionado"), PlanDone(""))
    acted = looking(planner, ScriptedLooker(), watch=watch).run(REQUEST).execution
    assert isinstance(acted, Acted)
    assert (acted.end, acted.steps) == (PlanEnd.DONE, ())
    told = planner.courses[1]
    assert told.seen == (f"web_search text=lo seleccionado refused: {pointer_refusal(read=False)}",)
    assert (told.pointed, told.actions) == (True, 0)
    assert watch.steps == []


def test_after_a_read_a_step_that_only_points_is_told_to_copy_what_was_read() -> None:
    planner = ScriptedPlanner(PlanLook(SELECTION), said_search("los seleccionados"), PlanDone(""))
    acted = looking(planner, ScriptedLooker(ERROR)).run(REQUEST).execution
    assert isinstance(acted, Acted)
    assert planner.courses[2].seen[-1] == (
        f"web_search text=los seleccionados refused: {pointer_refusal(read=True)}"
    )


def test_a_step_that_points_again_ends_the_plan_with_its_reason() -> None:
    """D-136: told once; the same words again end the plan, said in the request's
    language, and still nothing runs."""
    notifier = ScriptedNotifier(None)
    planner = ScriptedPlanner(
        PlanLook(SELECTION), said_search("lo seleccionado"), said_search("lo seleccionado")
    )
    acted = looking(planner, ScriptedLooker(ERROR), notifier=notifier).run(REQUEST).execution
    assert isinstance(acted, Acted)
    assert (acted.end, acted.steps) == (PlanEnd.REFUSED, ())
    assert acted.say.startswith("No uso «lo seleccionado» como valor")
    assert acted.failure == Failure(pointer_refusal(read=True))
    assert notifier.calls == [(REQUEST, acted.say)]


def test_a_value_a_look_read_is_held_whatever_its_words() -> None:
    """The selection itself may read "esto": a looked value is what was read, and is
    still said back for "confirmo" (D-123)."""
    handler = ScriptedHandler(SEARCH_ARGV)
    planner = ScriptedPlanner(PlanLook(SELECTION), looked_search("esto"))
    run = looking(planner, ScriptedLooker("esto"), notifier=ScriptedNotifier(None), handler=handler)
    acted = run.run(REQUEST).execution
    assert isinstance(acted, Acted)
    assert isinstance(acted.held, Asked)
    assert acted.held.looked == "text «esto»"


def test_a_step_with_a_real_value_runs() -> None:
    runner = ScriptedRunner(None)
    handler = ScriptedHandler(SEARCH_ARGV)
    planner = ScriptedPlanner(said_search("recetas de pasta"), PlanDone(""))
    acted = looking(planner, ScriptedLooker(), runner=runner, handler=handler).run(REQUEST)
    assert isinstance(acted.execution, Acted)
    assert acted.execution.end is PlanEnd.DONE
    assert runner.calls == [SEARCH_ARGV]
    assert not planner.courses[1].pointed
