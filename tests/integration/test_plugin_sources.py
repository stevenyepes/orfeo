"""A plugin's reply with `sources` (D-154): checked strictly, then carried as a web
answer's are, to the `answered` event and "muestra las fuentes"."""

from pathlib import Path

import pytest

from orfeo.adapters.plugins.schema import SOURCES_LIMIT
from orfeo.application.execute import Answered, Executor, Handled
from orfeo.application.ports import Reply
from orfeo.domain.catalog import Catalog, Match
from orfeo.domain.intent import Handler, Intent, Risk
from orfeo.domain.language import Language
from orfeo.domain.providers import Trust
from orfeo.domain.search import Source
from orfeo.domain.session import Session
from tests.fakes import (
    ManualClock,
    MemoryHistory,
    NoMisroutes,
    NoPicks,
    ScriptedHandler,
    ScriptedNotifier,
    ScriptedRunner,
    TableMatcher,
)
from tests.integration.test_plugins import BAD, MATCH, answering
from tests.unit.application.test_execute_answer_sources import SHOW, SOURCES

TRM = {"url": "https://www.banrep.gov.co/es/trm", "title": "TRM · Banco de la República"}


def test_a_reply_carries_its_sources_title_and_all(tmp_path: Path) -> None:
    answer = {"reply": "3.630,89 pesos", "sources": [TRM, {"url": "http://rates.example"}]}
    assert answering(tmp_path, answer).resolve(MATCH) == Reply(
        "3.630,89 pesos",
        sources=(
            Source("https://www.banrep.gov.co/es/trm", "TRM · Banco de la República"),
            Source("http://rates.example", ""),
        ),
    )


@pytest.mark.parametrize(
    ("answer", "problems"),
    [
        ({"argv": ["true"], "sources": [TRM]}, ["sources: only with reply"]),
        (
            {"reply": "x", "sources": [TRM] * (SOURCES_LIMIT + 1)},
            [f"sources: more than {SOURCES_LIMIT}"],
        ),
        (
            {"reply": "x", "sources": [{"url": "file:///etc/passwd"}, {"url": "https://a b"}]},
            [
                "sources.0.url: 'file:///etc/passwd' is not an http or https link",
                "sources.1.url: 'https://a b' must not hold spaces or control characters",
            ],
        ),
        (
            {"reply": "x", "sources": [{"url": "https://a.example/" + "x" * 2000}]},
            ["sources.0.url: longer than 2000 characters"],
        ),
        (
            {"reply": "x", "sources": [{"url": "https://a.example", "title": "t" * 301}]},
            ["sources.0.title: longer than 300 characters"],
        ),
        (
            {"reply": "x", "sources": [{"title": "no link", "icon": "x"}]},
            ["sources.0.url: Field required", "sources.0.icon: Extra inputs are not permitted"],
        ),
        ({"reply": "x", "sources": ["https://a.example"]}, ["sources.0: Input should be"]),
    ],
)
def test_bad_sources_make_no_answer_and_every_problem_is_logged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, answer: object, problems: list[str]
) -> None:
    assert answering(tmp_path, answer).resolve(MATCH) == BAD
    for problem in problems:
        assert problem in caplog.text


RATE = Intent(
    id="currency_rate",
    risk=Risk.GREEN,
    action=Handler("currency:rate"),
    templates={Language.ES: ("a cómo está el dólar",), Language.EN: ("dollar rate",)},
)
ASKED = "a cómo está el dólar"
LINKS = (Source(TRM["url"], TRM["title"]),)


def executor(handler: ScriptedHandler, clock: ManualClock) -> Executor:
    return Executor(
        catalog=Catalog((RATE, SOURCES)),
        matcher=TableMatcher({ASKED: Match(RATE, {}, "es"), SHOW: Match(SOURCES, {}, "es")}),
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(None),
        history=MemoryHistory(),
        misroutes=NoMisroutes(),
        picks=NoPicks(),
        clock=clock,
        handlers={"currency:rate": handler},
        reaches={"currency:rate": Trust.CLOUD},
        confirms=True,
    )


def test_a_plugin_s_sources_reach_the_answer_and_open_in_the_panel() -> None:
    clock = ManualClock()
    orfeo = executor(ScriptedHandler(Reply("3.630,89 pesos", sources=LINKS)), clock)
    answered = orfeo.run(ASKED, Session())
    assert isinstance(answered.execution, Answered)
    assert (answered.execution.sources, answered.execution.trust) == (LINKS, Trust.CLOUD)
    cited = answered.session.web
    assert cited is not None
    assert (cited.intent, cited.sources, cited.trust) == ("currency_rate", LINKS, Trust.CLOUD)
    clock.advance(10)
    shown = orfeo.run(SHOW, answered.session)
    assert shown.execution == Handled(Match(SOURCES, {}, "es"), "showed the sources")
    assert shown.session.panel is not None
    assert shown.session.panel.intent == "currency_rate"


def test_a_plugin_s_reply_without_sources_cites_nothing() -> None:
    orfeo = executor(ScriptedHandler(Reply("3.630,89 pesos")), ManualClock())
    answered = orfeo.run(ASKED, Session())
    assert isinstance(answered.execution, Answered)
    assert answered.execution.sources == ()
    assert answered.session.web is None
