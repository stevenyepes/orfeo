"""Questions about the selection and the screen (D-111): what the executor reads, asks,
shows and records, and that neither the selection nor the answer reaches the history."""

from orfeo.application.ask import AgentAnswerer
from orfeo.application.execute import Answered, Executor, Failed
from orfeo.application.ports import Answer, Failure, QuestionAnswerer
from orfeo.domain.answer import Exchange, Shown
from orfeo.domain.catalog import Catalog, Match
from orfeo.domain.intent import Intent, Meta, MetaKind
from orfeo.domain.language import Language
from orfeo.domain.providers import Trust
from orfeo.domain.session import Session
from tests.factories import make_intent
from tests.fakes import (
    START,
    FixedSelection,
    ManualClock,
    MemoryHistory,
    NoMisroutes,
    NoPicks,
    ScriptedAnswers,
    ScriptedChat,
    ScriptedNotifier,
    ScriptedRunner,
    ScriptedScreen,
    TableMatcher,
    chain_of,
)


def meta(kind: MetaKind) -> Intent:
    return make_intent(
        kind.value,
        action=Meta(kind),
        slots={},
        templates={Language.ES: (f"meta {kind} es",), Language.EN: (f"meta {kind} en",)},
    )


SELECTION = meta(MetaKind.ASK_SELECTION)
SCREEN = meta(MetaKind.ASK_SCREEN)
MORE = meta(MetaKind.ASK_MORE)
MEANS = "qué significa esto"
ERROR = "what does this error say"
TABLE = {
    MEANS: Match(SELECTION, {}, "es"),
    ERROR: Match(SCREEN, {}, "en"),
    "cuéntame más": Match(MORE, {}, "es"),
}
SELECTED = "la contraseña del wifi es hunter2"


def executor(
    *,
    answers: QuestionAnswerer | None = None,
    screen: ScriptedScreen | None = None,
    notifier: ScriptedNotifier | None = None,
    history: MemoryHistory | None = None,
) -> Executor:
    return Executor(
        catalog=Catalog((SELECTION, SCREEN, MORE)),
        matcher=TableMatcher(TABLE),
        runner=ScriptedRunner(),
        notifier=notifier or ScriptedNotifier(None),
        history=history or MemoryHistory(),
        misroutes=NoMisroutes(),
        picks=NoPicks(),
        clock=ManualClock(),
        confirms=True,
        answers=answers,
        screen=screen,
    )


def test_the_selection_goes_to_the_agent_beside_the_question_and_never_to_the_history() -> None:
    answer = "Es una contraseña: no la compartas."
    chat = ScriptedChat({"answer": answer})
    chain = chain_of(chat)
    answers = AgentAnswerer(lambda: chain, ManualClock(), FixedSelection(SELECTED))
    history, notifier = MemoryHistory(), ScriptedNotifier(None)
    result = executor(answers=answers, history=history, notifier=notifier).run(f"Orfeo, {MEANS}")
    exchange = Exchange(MEANS, answer, START)
    assert result.execution == Answered(
        Match(SELECTION, {}, "es"), MEANS, answer, trust=Trust.LOCAL, exchange=exchange
    )
    [(_, sent, _)] = chat.calls
    assert SELECTED in sent
    assert MEANS in sent
    assert result.session == Session(exchange=exchange, shown=Shown(answer, Language.ES, START))
    assert notifier.calls == [(MEANS, answer)]
    [entry] = history.entries
    assert (entry.intent_id, entry.detail) == ("ask_selection", "answered")
    assert "hunter2" not in repr(entry)
    assert "compartas" not in repr(entry)


def test_a_question_about_the_selection_is_asked_in_the_language_heard() -> None:
    answers = ScriptedAnswers(abouts=["Significa algo."])
    _ = executor(answers=answers).run(MEANS)
    assert answers.asked_about == [(MEANS, Language.ES)]
    assert answers.calls == []


def test_without_an_agent_model_a_question_about_the_selection_fails_and_says_so() -> None:
    result = executor().run(MEANS)
    assert result.execution == Failed(
        Match(SELECTION, {}, "es"), None, Failure("no agent model: set [layers.agent]")
    )


def test_a_failed_answer_about_the_selection_is_a_failure() -> None:
    nothing = Failure("nothing is selected to ask about")
    result = executor(answers=ScriptedAnswers(abouts=[nothing])).run(MEANS)
    assert result.execution == Failed(Match(SELECTION, {}, "es"), None, nothing)


def test_a_question_about_the_screen_is_answered_by_the_vision_model() -> None:
    screen = ScriptedScreen(Answer("A missing import on line 3.", Trust.LAN))
    history = MemoryHistory()
    result = executor(screen=screen, history=history).run(ERROR)
    answer = "A missing import on line 3."
    assert result.execution == Answered(Match(SCREEN, {}, "en"), ERROR, answer, trust=Trust.LAN)
    assert screen.calls == [(ERROR, Language.EN)]
    [entry] = history.entries
    assert (entry.intent_id, entry.detail) == ("ask_screen", "answered")
    assert "import" not in repr(entry)


def test_without_a_vision_model_a_question_about_the_screen_fails_and_says_so() -> None:
    result = executor().run(ERROR)
    assert result.execution == Failed(
        Match(SCREEN, {}, "en"), None, Failure("no vision model: set [layers.vision]")
    )


def test_a_failed_answer_about_the_screen_is_a_failure() -> None:
    failure = Failure("the screen could not be captured: grim: exit status 1")
    result = executor(screen=ScriptedScreen(failure)).run(ERROR)
    assert result.execution == Failed(Match(SCREEN, {}, "en"), None, failure)


def test_a_screen_answer_is_never_expanded_by_the_agent_and_ends_the_last_exchange() -> None:
    """The agent layer is not held to max_trust.screenshot, so what the vision model read
    off the screen never reaches it; nor does "cuéntame más" expand an older answer."""
    screen = ScriptedScreen(Answer("The token on screen is abc123.", Trust.LOCAL))
    answers = ScriptedAnswers()
    orfeo = executor(screen=screen, answers=answers)
    earlier = Session(exchange=Exchange("la capital de Australia", "Canberra.", START))
    seen = orfeo.run(ERROR, earlier)
    assert seen.session == Session(
        shown=Shown("The token on screen is abc123.", Language.EN, START)
    )
    result = orfeo.run("cuéntame más", seen.session)
    assert result.execution == Failed(
        Match(MORE, {}, "es"), None, Failure("no recent answer to say more about")
    )
    assert answers.explained == []


def test_a_long_screen_answer_opens_the_panel_and_still_sets_no_exchange() -> None:
    """D-115: a long answer about the screen goes to the panel like `ask_detail`, its
    start in the toast, and "cuéntame más" still cannot carry it to the agent."""
    text = "The preconditions:\n\n- the user is logged in\n- the cart is not empty"
    screen = ScriptedScreen(Answer(text, Trust.LOCAL, long=True))
    notifier = ScriptedNotifier(None)
    earlier = Session(exchange=Exchange("la capital de Australia", "Canberra.", START))
    result = executor(screen=screen, notifier=notifier).run(ERROR, earlier)
    assert result.execution == Answered(
        Match(SCREEN, {}, "en"), ERROR, text, trust=Trust.LOCAL, long=True
    )
    shown = Shown(text, Language.EN, START, long=True)
    assert result.session == Session(shown=shown, panel=shown)
    [(title, body)] = notifier.calls
    assert title == ERROR
    assert body.startswith("The preconditions: the user is logged in the cart is not empty")
    assert "all of it in Orfeo's panel" in body
