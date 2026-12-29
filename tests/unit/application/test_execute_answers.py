"""Long answers and follow-ups (D-094): what the executor asks, shows, keeps and records."""

from collections.abc import Mapping
from datetime import timedelta

from orfeo.application.execute import Answered, Executor, Failed, Handled
from orfeo.application.ports import Answer, Failure, IntentHandler, Reply
from orfeo.domain.answer import FOLLOW_UP_WINDOW, MAX_ANSWER_CHARS, Exchange, Shown
from orfeo.domain.catalog import Catalog, Match
from orfeo.domain.intent import Handler, Intent, Meta, MetaKind, Risk
from orfeo.domain.language import Language
from orfeo.domain.providers import Trust
from orfeo.domain.session import Session
from orfeo.domain.slots import TextSlot
from orfeo.domain.trouble import Trouble
from tests.factories import make_intent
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


def meta(kind: MetaKind, slots: Mapping[str, TextSlot] | None = None) -> Intent:
    return make_intent(
        kind.value,
        action=Meta(kind),
        slots=slots or {},
        templates={Language.ES: (f"meta {kind} es",), Language.EN: (f"meta {kind} en",)},
    )


ASK = Intent(
    id="ask_general",
    risk=Risk.GREEN,
    action=Meta(MetaKind.ASK_GENERAL),
    examples={Language.ES: ("¿cuánto es 2 más 2?",), Language.EN: ("what's 2 plus 2?",)},
)
DETAIL = meta(MetaKind.ASK_DETAIL, {"topic": TextSlot(name="topic")})
MORE = meta(MetaKind.ASK_MORE)
CLOSE = meta(MetaKind.ANSWER_CLOSE)
PLAYING = make_intent(
    "now_playing", action=Handler("orfeo.media:now_playing"), slots={}, templates={}
)

PHOTOSYNTHESIS = "explícame en detalle la fotosíntesis"
LONG = "La fotosíntesis convierte luz en azúcar.\n\n## Fases\n\n- **Luminosa**\n- Oscura"
TABLE = {
    PHOTOSYNTHESIS: Match(DETAIL, {"topic": "la fotosíntesis"}, "es"),
    "explain git rebase in detail": Match(DETAIL, {"topic": "git rebase"}, "en"),
    "cuál es la capital de Australia?": Match(ASK, {}, "es"),
    "cuéntame más": Match(MORE, {}, "es"),
    "tell me more": Match(MORE, {}, "en"),
    "cierra la respuesta": Match(CLOSE, {}, "es"),
    "qué suena": Match(PLAYING, {}, "es"),
}


def executor(
    answers: ScriptedAnswers | None,
    *,
    notifier: ScriptedNotifier | None = None,
    history: MemoryHistory | None = None,
    clock: ManualClock | None = None,
    handlers: Mapping[str, IntentHandler] | None = None,
) -> Executor:
    return Executor(
        catalog=Catalog((ASK, DETAIL, MORE, CLOSE, PLAYING)),
        matcher=TableMatcher(TABLE),
        runner=ScriptedRunner(),
        notifier=notifier or ScriptedNotifier(),
        history=history or MemoryHistory(),
        misroutes=NoMisroutes(),
        picks=NoPicks(),
        clock=clock or ManualClock(),
        handlers=handlers or {},
        confirms=True,
        answers=answers,
    )


def test_a_long_question_is_answered_at_length_marked_long_and_kept_for_a_follow_up() -> None:
    answers = ScriptedAnswers(explanations=[LONG])
    history = MemoryHistory()
    result = executor(answers, notifier=ScriptedNotifier(None), history=history).run(
        f"Orfeo, {PHOTOSYNTHESIS}"
    )
    exchange = Exchange(PHOTOSYNTHESIS, LONG, START)
    assert result.execution == Answered(
        Match(DETAIL, {"topic": "la fotosíntesis"}, "es"),
        PHOTOSYNTHESIS,
        LONG,
        trust=Trust.LOCAL,
        long=True,
        exchange=exchange,
    )
    assert answers.explained == [(PHOTOSYNTHESIS, Language.ES, None)]
    assert answers.calls == []
    shown = Shown(LONG, Language.ES, START, long=True)
    assert result.session == Session(exchange=exchange, shown=shown, panel=shown)
    [entry] = history.entries
    assert (entry.intent_id, entry.detail) == ("ask_detail", "answered")
    assert "azúcar" not in repr(entry)


def test_without_a_ui_the_toast_holds_only_the_start_of_a_long_answer() -> None:
    long = "Rebase replays commits.\n\n" + "- one more detail about it\n" * 80
    notifier = ScriptedNotifier(None)
    _ = executor(ScriptedAnswers(explanations=[long]), notifier=notifier).run(
        "explain git rebase in detail"
    )
    [(summary, body)] = notifier.calls
    glance, note = body.split("\n")
    assert summary == "explain git rebase in detail"
    assert glance.startswith("Rebase replays commits. one more detail about it")
    assert len(glance) <= MAX_ANSWER_CHARS
    assert note == f"(A {len(long)}-character answer: all of it in Orfeo's panel.)"


def test_tell_me_more_expands_the_last_answer_under_its_question() -> None:
    answers = ScriptedAnswers("Canberra.", explanations=[LONG])
    clock = ManualClock()
    orfeo = executor(answers, notifier=ScriptedNotifier(None, None), clock=clock)
    asked = orfeo.run("cuál es la capital de Australia?")
    clock.advance(60)
    result = orfeo.run("cuéntame más", asked.session)
    earlier = Exchange("cuál es la capital de Australia?", "Canberra.", START)
    assert answers.explained == [("cuéntame más", Language.ES, earlier)]
    assert isinstance(result.execution, Answered)
    assert (result.execution.question, result.execution.long) == (earlier.question, True)
    later = Exchange(earlier.question, LONG, START + timedelta(seconds=60))
    assert result.session.exchange == later


def test_tell_me_more_without_a_recent_answer_fails_and_asks_nothing() -> None:
    answers = ScriptedAnswers("Canberra.")
    clock = ManualClock()
    orfeo = executor(answers, notifier=ScriptedNotifier(None), clock=clock)
    asked = orfeo.run("cuál es la capital de Australia?")
    clock.advance(FOLLOW_UP_WINDOW.total_seconds())
    stale = orfeo.run("tell me more", asked.session).execution
    fresh = orfeo.run("tell me more").execution
    failure = Failure("no recent answer to say more about")
    assert stale == fresh == Failed(Match(MORE, {}, "en"), None, failure)
    assert isinstance(stale, Failed)
    assert stale.shown == "There's no recent answer to say more about."
    assert answers.explained == []


def test_a_handlers_reply_is_never_kept_for_a_follow_up() -> None:
    """A reply may hold the clipboard (D-079): it must never reach the agent model."""
    playing = ScriptedHandler(Reply("Suena: Song"))
    orfeo = executor(
        ScriptedAnswers(),
        notifier=ScriptedNotifier(None),
        handlers={"orfeo.media:now_playing": playing},
    )
    replied = orfeo.run("qué suena")
    assert isinstance(replied.execution, Answered)
    assert replied.execution.exchange is None
    assert replied.session.exchange is None
    result = orfeo.run("cuéntame más", replied.session)
    assert isinstance(result.execution, Failed)


def test_a_long_question_without_an_agent_model_fails_and_says_so() -> None:
    result = executor(None).run(PHOTOSYNTHESIS)
    failure = Failure("no agent model: set [layers.agent]")
    assert result.execution == Failed(TABLE[PHOTOSYNTHESIS], None, failure)


def test_a_failed_long_answer_shows_nothing_and_keeps_no_exchange() -> None:
    timeout = Failure("ollama: no answer from gemma4 within 45s", told=Trouble.MODEL_DOWN)
    result = executor(ScriptedAnswers(explanations=[timeout])).run(PHOTOSYNTHESIS)
    assert result.execution == Failed(TABLE[PHOTOSYNTHESIS], None, timeout)
    assert isinstance(result.execution, Failed)
    assert result.execution.told == "ollama: no answer from gemma4 within 45s"
    assert result.execution.shown == "El modelo no responde."
    assert result.session == Session()


def test_closing_the_answer_is_handled_and_keeps_the_answer_for_a_follow_up() -> None:
    orfeo = executor(ScriptedAnswers(explanations=[LONG]), notifier=ScriptedNotifier(None))
    answered = orfeo.run(PHOTOSYNTHESIS)
    result = orfeo.run("cierra la respuesta", answered.session)
    assert result.execution == Handled(Match(CLOSE, {}, "es"), "closed the answer")
    assert result.session == answered.session


def test_a_long_answer_from_a_fallback_carries_its_trust() -> None:
    answers = ScriptedAnswers(explanations=[Answer(LONG, Trust.LAN)])
    result = executor(answers, notifier=ScriptedNotifier(None)).run(f"Orfeo, {PHOTOSYNTHESIS}")
    assert isinstance(result.execution, Answered)
    assert result.execution.trust is Trust.LAN
