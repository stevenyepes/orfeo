"""The last answer said again on request (D-145): what the executor keeps, says and records."""

from collections.abc import Mapping
from dataclasses import replace

import pytest

from orfeo.application.execute import Executor, Failed, Handled
from orfeo.application.ports import Failure, IntentHandler, Reply
from orfeo.domain.answer import READ_AGAIN_WINDOW, Shown
from orfeo.domain.catalog import Catalog, Match
from orfeo.domain.intent import MetaKind
from orfeo.domain.language import Language
from orfeo.domain.session import Session
from tests.fakes import (
    START,
    ManualClock,
    MemoryHistory,
    NoMisroutes,
    NoPicks,
    ScriptedAnswers,
    ScriptedHandler,
    ScriptedNotifier,
    ScriptedRunner,
    TableMatcher,
)
from tests.unit.application.test_execute_answers import (
    ASK,
    DETAIL,
    LONG,
    PHOTOSYNTHESIS,
    PLAYING,
    TABLE,
    meta,
)
from tests.unit.application.test_execute_conversation import TALK

SAY = meta(MetaKind.ANSWER_SAY)
READ = "léela en voz alta"
READ_EN = "read it aloud"
CAPITAL = "cuál es la capital de Australia?"


class ScriptedVoice:
    """A `ReadAloud` that gives each scripted result in turn; one call too many fails."""

    def __init__(self, *results: Failure | None) -> None:
        self._results: list[Failure | None] = list(results)
        self.calls: list[tuple[str, Language]] = []

    def read_aloud(self, text: str, language: Language) -> Failure | None:
        if not self._results:
            pytest.fail(f"unexpected reading of {text!r}")
        self.calls.append((text, language))
        return self._results.pop(0)


def executor(
    answers: ScriptedAnswers,
    voice: ScriptedVoice | None,
    *,
    clock: ManualClock | None = None,
    history: MemoryHistory | None = None,
    handlers: Mapping[str, IntentHandler] | None = None,
    toasts: int = 1,
) -> Executor:
    return Executor(
        catalog=Catalog((ASK, DETAIL, PLAYING, SAY)),
        matcher=TableMatcher({**TABLE, READ: Match(SAY, {}, "es"), READ_EN: Match(SAY, {}, "en")}),
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(*[None] * toasts),
        history=history or MemoryHistory(),
        misroutes=NoMisroutes(),
        picks=NoPicks(),
        clock=clock or ManualClock(),
        handlers=handlers or {},
        confirms=True,
        answers=answers,
        voice=voice,
    )


def test_a_long_answer_is_read_again_as_prose_in_its_own_language() -> None:
    voice, history = ScriptedVoice(None), MemoryHistory()
    orfeo = executor(ScriptedAnswers(explanations=[LONG]), voice, history=history)
    answered = orfeo.run(PHOTOSYNTHESIS)
    result = orfeo.run(READ_EN, answered.session)
    assert result.execution == Handled(Match(SAY, {}, "en"), "read the answer aloud")
    assert voice.calls == [
        ("La fotosíntesis convierte luz en azúcar. Luminosa. Oscura.", Language.ES)
    ]
    assert result.session == answered.session
    entry = history.entries[-1]
    assert (entry.intent_id, entry.detail) == ("answer_say", "read the answer aloud")
    assert "fotosíntesis" not in repr(entry)


def test_a_short_answer_is_kept_as_shown() -> None:
    orfeo = executor(ScriptedAnswers("Canberra."), ScriptedVoice())
    answered = orfeo.run(CAPITAL)
    assert answered.session.shown == Shown("Canberra.", Language.ES, START)


def test_with_no_answer_kept_nothing_is_read() -> None:
    voice = ScriptedVoice()
    result = executor(ScriptedAnswers(), voice).run(READ)
    failure = Failure("no answer to read")
    assert result.execution == Failed(Match(SAY, {}, "es"), None, failure)
    assert isinstance(result.execution, Failed)
    assert result.execution.shown == "No hay ninguna respuesta que leer."
    assert voice.calls == []


def test_an_answer_too_old_is_not_read() -> None:
    clock, voice = ManualClock(), ScriptedVoice()
    orfeo = executor(ScriptedAnswers("Canberra."), voice, clock=clock)
    answered = orfeo.run(CAPITAL)
    clock.advance(READ_AGAIN_WINDOW.total_seconds())
    result = orfeo.run(READ, answered.session)
    assert result.execution == Failed(Match(SAY, {}, "es"), None, Failure("no answer to read"))
    assert voice.calls == []


def test_a_private_reply_forgets_the_answer_before_it() -> None:
    """Copied text is never said (D-096): neither is the answer it replaced on screen."""
    copied = ScriptedHandler(Reply("hunter2", toast="(copied text)"))
    voice = ScriptedVoice()
    orfeo = executor(
        ScriptedAnswers("Canberra."),
        voice,
        handlers={"orfeo.media:now_playing": copied},
        toasts=2,
    )
    answered = orfeo.run(CAPITAL)
    replied = orfeo.run("qué suena", answered.session)
    assert replied.session.shown is None
    result = orfeo.run(READ, replied.session)
    assert isinstance(result.execution, Failed)
    assert voice.calls == []


def test_a_handlers_reply_is_kept_to_read_again() -> None:
    playing = ScriptedHandler(Reply("Suena: Song"))
    orfeo = executor(
        ScriptedAnswers(), ScriptedVoice(), handlers={"orfeo.media:now_playing": playing}
    )
    replied = orfeo.run("qué suena")
    assert replied.session.shown == Shown("Suena: Song", Language.ES, START)


def test_without_the_daemons_voice_reading_fails_and_says_so() -> None:
    orfeo = executor(ScriptedAnswers("Canberra."), None)
    answered = orfeo.run(CAPITAL)
    result = orfeo.run(READ, answered.session)
    failure = Failure("no voice: answers are said by the daemon")
    assert result.execution == Failed(Match(SAY, {}, "es"), None, failure)


def test_a_voice_that_cannot_speak_now_is_a_failure() -> None:
    held = Failure("not while dictation is latched")
    orfeo = executor(ScriptedAnswers("Canberra."), ScriptedVoice(held))
    answered = orfeo.run(CAPITAL)
    result = orfeo.run(READ, answered.session)
    assert result.execution == Failed(Match(SAY, {}, "es"), None, held)


def test_a_long_answer_with_no_prose_has_nothing_to_read() -> None:
    session = Session(shown=Shown("## Tabla\n\n| a | b |", Language.ES, START, long=True))
    voice = ScriptedVoice()
    result = executor(ScriptedAnswers(), voice).run(READ, session)
    assert result.execution == Failed(Match(SAY, {}, "es"), None, Failure("no answer to read"))
    assert voice.calls == []


def test_in_a_voice_session_reading_aloud_is_orfeos_not_a_turn() -> None:
    """The panel's button says the phrase in a session too: Claude must not get it."""
    voice = ScriptedVoice(None)
    orfeo = executor(ScriptedAnswers(), voice)
    orfeo = replace(orfeo, templates=TableMatcher({READ: Match(SAY, {}, "es")}))
    shown = Shown("Hecho: el test pasa.", Language.ES, START, long=True)
    session = Session(shown=shown).converse(TALK, Language.ES)
    result = orfeo.run(READ, session)
    assert result.execution == Handled(Match(SAY, {}, "es"), "read the answer aloud")
    assert voice.calls == [("Hecho: el test pasa.", Language.ES)]
    assert result.session.conversing == TALK
