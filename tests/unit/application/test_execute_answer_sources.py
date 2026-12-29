"""The panel's answer read aloud, and a short web answer's sources opened in the panel
(D-147): what the executor keeps, reads, opens and records."""

from dataclasses import replace
from datetime import timedelta

from orfeo.application.execute import Executor, Failed, Handled
from orfeo.application.ports import Answer, Failure
from orfeo.domain.answer import READ_AGAIN_WINDOW, Shown
from orfeo.domain.catalog import Catalog, Match
from orfeo.domain.intent import MetaKind
from orfeo.domain.language import Language
from orfeo.domain.providers import Trust
from orfeo.domain.session import Session
from tests.fakes import (
    START,
    ManualClock,
    MemoryHistory,
    NoMisroutes,
    NoPicks,
    ScriptedAnswers,
    ScriptedNotifier,
    ScriptedRunner,
    TableMatcher,
)
from tests.unit.application.test_execute_answer_say import (
    CAPITAL,
    READ,
    SAY,
    ScriptedVoice,
)
from tests.unit.application.test_execute_answers import (
    ASK,
    DETAIL,
    LONG,
    PHOTOSYNTHESIS,
    TABLE,
    meta,
)
from tests.unit.application.test_execute_ask_web import LINKS, SAID, SUNNY, WEB, ScriptedWebAnswers
from tests.unit.application.test_execute_conversation import TALK

SAY_PANEL = meta(MetaKind.ANSWER_SAY_PANEL)
SOURCES = meta(MetaKind.ANSWER_SOURCES)
READ_PANEL = "lee la respuesta del panel"
SHOW = "muestra las fuentes"
SHOW_EN = "show me the sources"
SAID_QUESTION = "busca en internet el tiempo en Bogotá"
WORDS = {
    **TABLE,
    READ: Match(SAY, {}, "es"),
    READ_PANEL: Match(SAY_PANEL, {}, "es"),
    SHOW: Match(SOURCES, {}, "es"),
    SHOW_EN: Match(SOURCES, {}, "en"),
    SAID: Match(WEB, {"query": "el tiempo en Bogotá"}, "es"),
}


def executor(
    *,
    answers: ScriptedAnswers | None = None,
    web: ScriptedWebAnswers | None = None,
    voice: ScriptedVoice | None = None,
    clock: ManualClock | None = None,
    history: MemoryHistory | None = None,
    toasts: int = 0,
) -> Executor:
    return Executor(
        catalog=Catalog((ASK, DETAIL, SAY, SAY_PANEL, SOURCES, WEB)),
        matcher=TableMatcher(WORDS),
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(*[None] * toasts),
        history=history or MemoryHistory(),
        misroutes=NoMisroutes(),
        picks=NoPicks(),
        clock=clock or ManualClock(),
        handlers={},
        confirms=True,
        answers=answers or ScriptedAnswers(),
        web=web,
        voice=voice or ScriptedVoice(),
    )


# --- the panel's answer read aloud ---------------------------------------------------


def test_the_panels_button_reads_the_panels_answer_after_a_newer_short_one() -> None:
    voice = ScriptedVoice(None, None)
    orfeo = executor(
        answers=ScriptedAnswers("Canberra.", explanations=[LONG]), voice=voice, toasts=2
    )
    long = orfeo.run(PHOTOSYNTHESIS)
    short = orfeo.run(CAPITAL, long.session)
    panel = orfeo.run(READ_PANEL, short.session)
    assert panel.execution == Handled(Match(SAY_PANEL, {}, "es"), "read the answer aloud")
    spoken = orfeo.run(READ, panel.session)
    assert spoken.execution == Handled(Match(SAY, {}, "es"), "read the answer aloud")
    assert voice.calls == [
        ("La fotosíntesis convierte luz en azúcar. Luminosa. Oscura.", Language.ES),
        ("Canberra.", Language.ES),
    ]


def test_with_nothing_in_the_panel_its_button_reads_nothing() -> None:
    """A short answer only went to the OSD: the panel's button does not read it."""
    voice = ScriptedVoice()
    orfeo = executor(answers=ScriptedAnswers("Canberra."), voice=voice, toasts=1)
    short = orfeo.run(CAPITAL)
    result = orfeo.run(READ_PANEL, short.session)
    failure = Failure("no answer to read")
    assert result.execution == Failed(Match(SAY_PANEL, {}, "es"), None, failure)
    assert voice.calls == []


def test_a_panels_answer_too_old_is_not_read() -> None:
    clock, voice = ManualClock(), ScriptedVoice()
    orfeo = executor(
        answers=ScriptedAnswers(explanations=[LONG]), voice=voice, clock=clock, toasts=1
    )
    long = orfeo.run(PHOTOSYNTHESIS)
    clock.advance(READ_AGAIN_WINDOW.total_seconds())
    result = orfeo.run(READ_PANEL, long.session)
    assert isinstance(result.execution, Failed)
    assert voice.calls == []


# --- a web answer's sources ------------------------------------------------------------


def test_a_web_answer_is_kept_with_its_question_sources_and_trust() -> None:
    orfeo = executor(web=ScriptedWebAnswers(SUNNY), toasts=1)
    answered = orfeo.run(SAID)
    web = Shown(
        SUNNY.text,
        Language.ES,
        START,
        question=SAID_QUESTION,
        sources=LINKS,
        trust=Trust.LAN,
        intent="ask_web",
    )
    assert answered.session.web == web
    assert answered.session.shown == web
    assert answered.session.panel is None


def test_showing_the_sources_opens_the_web_answer_in_the_panel() -> None:
    clock, history = ManualClock(), MemoryHistory()
    orfeo = executor(web=ScriptedWebAnswers(SUNNY), clock=clock, history=history, toasts=1)
    answered = orfeo.run(SAID)
    clock.advance(30)
    result = orfeo.run(SHOW_EN, answered.session)
    assert result.execution == Handled(Match(SOURCES, {}, "en"), "showed the sources")
    web = answered.session.web
    assert web is not None
    opened = replace(web, at=START + timedelta(seconds=30))
    assert (result.session.panel, result.session.shown) == (opened, opened)
    entry = history.entries[-1]
    assert (entry.intent_id, entry.detail) == ("answer_sources", "showed the sources")
    recorded = repr(history.entries)
    for said in ("tiempo.example", "El tiempo", SUNNY.text):
        assert said not in recorded


def test_the_panels_button_then_reads_the_web_answer_it_shows() -> None:
    voice = ScriptedVoice(None)
    orfeo = executor(
        answers=ScriptedAnswers(explanations=[LONG]),
        web=ScriptedWebAnswers(SUNNY),
        voice=voice,
        toasts=2,
    )
    long = orfeo.run(PHOTOSYNTHESIS)
    answered = orfeo.run(SAID, long.session)
    shown = orfeo.run(SHOW, answered.session)
    orfeo.run(READ_PANEL, shown.session)
    assert voice.calls == [(SUNNY.text, Language.ES)]


def test_with_no_web_answer_there_are_no_sources_to_show() -> None:
    orfeo = executor(answers=ScriptedAnswers("Canberra."), toasts=1)
    short = orfeo.run(CAPITAL)
    result = orfeo.run(SHOW, short.session)
    failure = Failure("no sources to show")
    assert result.execution == Failed(Match(SOURCES, {}, "es"), None, failure)
    assert isinstance(result.execution, Failed)
    assert result.execution.shown == "No hay fuentes que mostrar."
    assert result.session.panel is None


def test_a_web_answer_with_no_sources_forgets_the_one_before() -> None:
    bare = Answer("No lo encontré.", Trust.LOCAL)
    orfeo = executor(web=ScriptedWebAnswers(SUNNY, bare), toasts=2)
    first = orfeo.run(SAID)
    second = orfeo.run(SAID, first.session)
    assert second.session.web is None
    assert isinstance(orfeo.run(SHOW, second.session).execution, Failed)


def test_a_web_answer_too_old_has_no_sources_to_show() -> None:
    clock = ManualClock()
    orfeo = executor(web=ScriptedWebAnswers(SUNNY), clock=clock, toasts=1)
    answered = orfeo.run(SAID)
    clock.advance(READ_AGAIN_WINDOW.total_seconds())
    assert isinstance(orfeo.run(SHOW, answered.session).execution, Failed)


def test_in_a_voice_session_the_sources_and_the_panels_answer_are_orfeos() -> None:
    """The panel's button and the OSD's phrase in a session: Claude must not get them."""
    voice = ScriptedVoice(None)
    orfeo = executor(voice=voice)
    words = TableMatcher({SHOW: Match(SOURCES, {}, "es"), READ_PANEL: Match(SAY_PANEL, {}, "es")})
    orfeo = replace(orfeo, templates=words)
    web = Shown(SUNNY.text, Language.ES, START, sources=LINKS)
    session = Session(web=web).converse(TALK, Language.ES)
    shown = orfeo.run(SHOW, session)
    assert shown.execution == Handled(Match(SOURCES, {}, "es"), "showed the sources")
    read = orfeo.run(READ_PANEL, shown.session)
    assert read.execution == Handled(Match(SAY_PANEL, {}, "es"), "read the answer aloud")
    assert voice.calls == [(SUNNY.text, Language.ES)]
    assert read.session.conversing == TALK
