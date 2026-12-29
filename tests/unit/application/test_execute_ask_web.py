"""`ask_web` (D-127): a question answered from one web search, its links kept with the
answer, never with what "cuéntame más" writes from memory; neither query nor results
recorded."""

from datetime import timedelta

import pytest

from orfeo.application.execute import Answered, Executor, Failed
from orfeo.application.ports import Answer, Failure
from orfeo.domain.answer import Exchange
from orfeo.domain.catalog import Catalog, Match
from orfeo.domain.intent import Intent, Meta, MetaKind, Risk
from orfeo.domain.language import Language
from orfeo.domain.providers import Trust
from orfeo.domain.search import Source
from orfeo.domain.slots import TextSlot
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
from tests.unit.application.test_execute_answers import MORE

WEB = Intent(
    id="ask_web",
    risk=Risk.GREEN,
    action=Meta(MetaKind.ASK_WEB),
    slots={"query": TextSlot(name="query")},
    examples={Language.ES: ("¿qué tiempo hace?",), Language.EN: ("weather tomorrow?",)},
)
SAID = "busca en internet el tiempo en Bogotá"
ASKED = "who won the game last night?"
TABLE = {
    SAID: Match(WEB, {"query": "el tiempo en Bogotá"}, "es"),
    ASKED: Match(WEB, {}, "en"),
    "cuéntame más": Match(MORE, {}, "es"),
}
LINKS = (Source("https://tiempo.example/bogota", "El tiempo"),)
SUNNY = Answer("Mañana, 24 °C y sol.", Trust.LAN, sources=LINKS)


class ScriptedWebAnswers:
    """A `WebAnswerer` that gives each scripted answer in turn; a question too many fails
    the test."""

    def __init__(self, *answers: Answer | Failure) -> None:
        self._answers: list[Answer | Failure] = list(answers)
        self.calls: list[tuple[str, str, Language]] = []

    def answer(self, question: str, query: str, language: Language) -> Answer | Failure:
        if not self._answers:
            pytest.fail(f"unexpected web question {question!r}")
        self.calls.append((question, query, language))
        return self._answers.pop(0)


def executor(
    web: ScriptedWebAnswers | None,
    *,
    answers: ScriptedAnswers | None = None,
    notifier: ScriptedNotifier | None = None,
    history: MemoryHistory | None = None,
    clock: ManualClock | None = None,
) -> Executor:
    return Executor(
        catalog=Catalog((WEB, MORE)),
        matcher=TableMatcher(TABLE),
        runner=ScriptedRunner(),
        notifier=notifier or ScriptedNotifier(),
        history=history or MemoryHistory(),
        misroutes=NoMisroutes(),
        picks=NoPicks(),
        clock=clock or ManualClock(),
        handlers={},
        confirms=True,
        answers=answers,
        web=web,
    )


def test_a_web_question_is_answered_with_its_links_and_kept_for_a_follow_up() -> None:
    web, history = ScriptedWebAnswers(SUNNY), MemoryHistory()
    result = executor(web, notifier=ScriptedNotifier(None), history=history).run(f"Orfeo, {SAID}")
    exchange = Exchange(SAID, SUNNY.text, START)
    assert result.execution == Answered(
        TABLE[SAID], SAID, SUNNY.text, trust=Trust.LAN, exchange=exchange, sources=LINKS
    )
    assert web.calls == [(SAID, "el tiempo en Bogotá", Language.ES)]
    assert result.session.exchange == exchange
    [entry] = history.entries
    assert (entry.intent_id, entry.detail) == ("ask_web", "answered")
    assert "24 °C" not in repr(entry)
    assert "tiempo.example" not in repr(entry)


def test_a_question_the_slot_llm_routed_is_searched_for_whole() -> None:
    web = ScriptedWebAnswers(Answer("The Tigers, 3-1.", Trust.LOCAL))
    _ = executor(web, notifier=ScriptedNotifier(None)).run(ASKED)
    assert web.calls == [(ASKED, ASKED, Language.EN)]


def test_tell_me_more_on_a_web_answer_names_no_links() -> None:
    """The long answer is written from the short one, not from the results: no page
    is named as where it came from."""
    longer = "Mañana: 24 °C, sol por la mañana y lluvia por la tarde."
    answers = ScriptedAnswers(explanations=[longer])
    clock = ManualClock()
    orfeo = executor(
        ScriptedWebAnswers(SUNNY),
        answers=answers,
        notifier=ScriptedNotifier(None, None),
        clock=clock,
    )
    asked = orfeo.run(SAID)
    clock.advance(30)
    result = orfeo.run("cuéntame más", asked.session)
    assert isinstance(result.execution, Answered)
    assert (result.execution.long, result.execution.sources) == (True, ())
    assert answers.explained == [("cuéntame más", Language.ES, Exchange(SAID, SUNNY.text, START))]
    assert result.session.exchange == Exchange(SAID, longer, START + timedelta(seconds=30))


def test_without_web_lookups_a_web_question_fails_and_says_why() -> None:
    result = executor(None).run(SAID)
    assert result.execution == Failed(
        TABLE[SAID], None, Failure("no web lookups: set [layers.agent] and [search]")
    )


def test_a_failed_lookup_shows_nothing_and_keeps_no_exchange() -> None:
    failure = Failure("searxng: HTTP 502")
    result = executor(ScriptedWebAnswers(failure)).run(SAID)
    assert result.execution == Failed(TABLE[SAID], None, failure)
    assert result.session.exchange is None
