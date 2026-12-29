"""The layer at work (D-143): `progress` is told just before each wait on a model, the
web search or the voice session, naming only the layer; never when nothing is asked."""

from collections.abc import Mapping
from dataclasses import replace

import pytest

from orfeo.application.dictate import Dictator, TextTools
from orfeo.application.execute import Acted, Answered, Failed, Turned
from orfeo.application.ports import Failure, FocusedWindow, PlanDone, PlanLook, Working
from orfeo.domain.agent import Look, PlanEnd, Target
from orfeo.domain.catalog import Choice, Match
from orfeo.domain.history import Outcome
from orfeo.domain.session import Session
from orfeo.domain.window import WindowFields
from tests.fakes import (
    FixedFocus,
    ManualClock,
    MemoryHistory,
    NoFocus,
    RecordingProgress,
    ScriptedAnswers,
    ScriptedClipboard,
    ScriptedNotifier,
    ScriptedRewriter,
    ScriptedRunner,
    ScriptedScreen,
    ScriptedTyper,
)
from tests.unit.application import test_execute_answers as answers_
from tests.unit.application import test_execute_ask_about as about
from tests.unit.application.test_dictate import MAIL, NOT_TIDIED, TERMINAL, TIDIED
from tests.unit.application.test_execute import executor, heard
from tests.unit.application.test_execute_act import ACT, PLAY, PlanWatch, ScriptedPlanner, step
from tests.unit.application.test_execute_ask_web import SAID, SUNNY, ScriptedWebAnswers
from tests.unit.application.test_execute_ask_web import executor as web_executor
from tests.unit.application.test_execute_conversation import IN_TALK, ScriptedHost, conversing
from tests.unit.application.test_execute_look import ScriptedLooker, looking
from tests.unit.application.test_execute_lookup import FOUND, LOOKUP, ScriptedWeb, looking_up

PLAYS = "pon música"
REQUEST = "busca lo que tengo seleccionado"


class CountingMatcher:
    """The slot LLM's stand-in: matches the texts it was given, and counts the asks."""

    def __init__(self, table: Mapping[str, Match | Choice]) -> None:
        self._table: Mapping[str, Match | Choice] = table
        self.calls: list[str] = []

    def ask(
        self, text: str, _window: WindowFields | None = None
    ) -> Match | Choice | Failure | None:
        self.calls.append(text)
        return self._table.get(text)


class FailingSlot:
    """The slot LLM's stand-in for a model that refused the request."""

    def __init__(self, failure: Failure) -> None:
        self._failure: Failure = failure

    def ask(self, _text: str, _window: WindowFields | None = None) -> Failure:
        return self._failure


# --- the slot LLM -----------------------------------------------------------------


def test_what_the_templates_miss_is_announced_as_the_slot_layer_then_asked() -> None:
    slot = CountingMatcher({PLAYS: heard(PLAY)})
    progress = RecordingProgress(lambda: len(slot.calls))
    built = executor({}, catalog=(PLAY,), runner=ScriptedRunner(None))
    report = replace(built, slot=slot, progress=progress).run(PLAYS)
    assert report.execution is not None
    assert slot.calls == [PLAYS]
    assert progress.seen == [(Working.SLOT, 0)]


def test_a_slot_model_that_fails_is_no_match_that_says_why() -> None:
    slot = FailingSlot(Failure("ollama: HTTP 400: the prompt is longer than the context length"))
    history = MemoryHistory()
    built = executor({}, catalog=(PLAY,), history=history)
    report = replace(built, slot=slot).run(PLAYS)
    why = Failure("slot LLM: ollama: HTTP 400: the prompt is longer than the context length")
    assert (report.execution, report.missed) == (None, why)
    assert [(e.outcome, e.detail) for e in history.entries] == [(Outcome.NO_MATCH, str(why))]


def test_a_slot_model_that_finds_nothing_is_a_plain_no_match() -> None:
    report = replace(executor({}, catalog=(PLAY,)), slot=CountingMatcher({})).run(PLAYS)
    assert (report.execution, report.missed) == (None, None)


def test_a_template_match_never_reaches_the_slot_layer_nor_announces_it() -> None:
    slot, progress = CountingMatcher({}), RecordingProgress()
    built = executor({PLAYS: heard(PLAY)}, runner=ScriptedRunner(None))
    _ = replace(built, slot=slot, progress=progress).run(PLAYS)
    assert (slot.calls, progress.seen) == ([], [])


def test_without_a_slot_layer_a_miss_announces_nothing() -> None:
    progress = RecordingProgress()
    report = replace(executor({}), progress=progress).run(PLAYS)
    assert (report.execution, progress.seen) == (None, [])


# --- questions --------------------------------------------------------------------


def test_a_question_announces_the_agent_before_it_is_asked() -> None:
    asked = ScriptedAnswers("Canberra.")
    progress = RecordingProgress(lambda: len(asked.calls))
    built = answers_.executor(asked, notifier=ScriptedNotifier(None))
    report = replace(built, progress=progress).run("cuál es la capital de Australia?")
    assert isinstance(report.execution, Answered)
    assert progress.seen == [(Working.AGENT, 0)]


def test_a_long_answer_and_tell_me_more_each_announce_the_agent() -> None:
    asked = ScriptedAnswers(explanations=["Larga.", "Más larga."])
    progress = RecordingProgress(lambda: len(asked.explained))
    notifier = ScriptedNotifier(None, None)
    built = replace(answers_.executor(asked, notifier=notifier), progress=progress)
    first = built.run(answers_.PHOTOSYNTHESIS)
    _ = built.run("cuéntame más", first.session)
    assert progress.seen == [(Working.AGENT, 0), (Working.AGENT, 1)]


def test_a_question_with_no_agent_model_announces_nothing() -> None:
    progress = RecordingProgress()
    built = replace(answers_.executor(None), progress=progress)
    report = built.run("cuál es la capital de Australia?")
    assert isinstance(report.execution, Failed)
    assert progress.seen == []


def test_a_question_about_the_selection_announces_the_agent() -> None:
    asked = ScriptedAnswers(abouts=["Una contraseña."])
    progress = RecordingProgress(lambda: len(asked.asked_about))
    _ = replace(about.executor(answers=asked), progress=progress).run(about.MEANS)
    assert progress.seen == [(Working.AGENT, 0)]


def test_a_question_about_the_screen_announces_the_vision_layer() -> None:
    screen = ScriptedScreen("Un error de sintaxis.")
    progress = RecordingProgress(lambda: len(screen.calls))
    _ = replace(about.executor(screen=screen), progress=progress).run(about.ERROR)
    assert progress.seen == [(Working.VISION, 0)]


def test_a_web_question_announces_the_search() -> None:
    web = ScriptedWebAnswers(SUNNY)
    progress = RecordingProgress(lambda: len(web.calls))
    built = replace(web_executor(web, notifier=ScriptedNotifier(None)), progress=progress)
    _ = built.run(SAID)
    assert progress.seen == [(Working.SEARCH, 0)]


# --- plans ------------------------------------------------------------------------


def test_a_plan_announces_the_agent_each_turn_and_the_vision_layer_for_a_screen_look() -> None:
    planner = ScriptedPlanner(
        PlanLook(Look(Target.SCREEN, "¿qué error muestra?")),
        PlanLook(Look(Target.SELECTION)),
        PlanDone(""),
    )
    looker = ScriptedLooker("TypeError", "x")
    progress = RecordingProgress(lambda: len(planner.courses) * 10 + len(looker.calls))
    report = replace(looking(planner, looker), progress=progress).run(REQUEST)
    assert isinstance(report.execution, Acted)
    assert report.execution.end is PlanEnd.DONE
    # The selection is read, not thought about: it names no layer.
    assert progress.seen == [
        (Working.AGENT, 0),
        (Working.VISION, 10),
        (Working.AGENT, 11),
        (Working.AGENT, 22),
    ]


def test_a_plans_lookup_announces_the_search() -> None:
    planner = ScriptedPlanner(PlanLook(LOOKUP), PlanDone(""))
    web = ScriptedWeb(FOUND)
    progress = RecordingProgress(lambda: len(web.queries))
    built = replace(looking_up(planner, web), progress=progress)
    _ = built.run("busca la web oficial de Hyprland y ábrela")
    assert progress.seen == [(Working.AGENT, 0), (Working.SEARCH, 0), (Working.AGENT, 1)]


def test_a_plan_step_runs_without_announcing_anything_of_its_own() -> None:
    planner = ScriptedPlanner(step("play"), PlanDone(""))
    progress = RecordingProgress()
    built = executor({REQUEST: heard(ACT)}, catalog=(PLAY,), runner=ScriptedRunner(None))
    _ = replace(built, planner=planner, plans=PlanWatch(), progress=progress).run(REQUEST)
    assert [working for working, _ in progress.seen] == [Working.AGENT, Working.AGENT]


# --- the voice session ------------------------------------------------------------


def test_a_turn_in_the_session_announces_the_session_not_the_slot_layer() -> None:
    host = ScriptedHost(None)
    slot = CountingMatcher({})
    progress = RecordingProgress(lambda: len(host.calls))
    talk = replace(conversing({}, host), slot=slot, progress=progress)
    report = talk.run("revisa los logs del sistema", IN_TALK)
    assert isinstance(report.execution, Turned)
    assert progress.seen == [(Working.SESSION, 0)]
    assert slot.calls == []


def test_outside_a_session_the_turn_is_not_announced() -> None:
    progress = RecordingProgress()
    _ = replace(conversing({}, ScriptedHost()), progress=progress).run("hola", Session())
    assert progress.seen == []


# --- the text model ---------------------------------------------------------------


def tidier(
    typer: ScriptedTyper,
    rewriter: ScriptedRewriter,
    windows: FocusedWindow,
    progress: RecordingProgress,
    classes: frozenset[str] = TIDIED,
) -> Dictator:
    tools = TextTools(rewriter, windows, lambda: classes, progress=progress)
    return Dictator(typer, ScriptedClipboard(), ScriptedNotifier(), ManualClock(), text=tools)


def test_a_tidied_dictation_announces_the_text_layer() -> None:
    rewriter = ScriptedRewriter("Hola Marta.")
    progress = RecordingProgress(lambda: len(rewriter.calls))
    _ = tidier(ScriptedTyper(None), rewriter, FixedFocus(MAIL), progress).dictate("Eh, hola.")
    assert progress.seen == [(Working.TEXT, 0)]


@pytest.mark.parametrize(
    ("windows", "classes"), [(FixedFocus(TERMINAL), TIDIED), (NoFocus(), NOT_TIDIED)]
)
def test_a_dictation_typed_as_said_announces_nothing(
    windows: FocusedWindow, classes: frozenset[str]
) -> None:
    progress = RecordingProgress()
    typer, rewriter = ScriptedTyper(None), ScriptedRewriter()
    _ = tidier(typer, rewriter, windows, progress, classes).dictate("eh ls")
    assert progress.seen == []


def test_a_translation_and_a_rewrite_each_announce_the_text_layer() -> None:
    rewriter = ScriptedRewriter("Hi.", "Hello.")
    progress = RecordingProgress(lambda: len(rewriter.calls))
    typer = ScriptedTyper(None, None, None)
    dictating = tidier(typer, rewriter, NoFocus(), progress, NOT_TIDIED)
    _ = dictating.translate("hola", "en")
    _ = dictating.edit("más formal")
    assert progress.seen == [(Working.TEXT, 0), (Working.TEXT, 1)]
