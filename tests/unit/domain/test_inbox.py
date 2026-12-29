"""What is held for the user, by id, and when a click may confirm it (D-212); an option
picked by a click, and what was decided today (D-216)."""

from datetime import UTC, datetime, timedelta

from orfeo.domain.agent import Course
from orfeo.domain.catalog import Choice, Match
from orfeo.domain.conversation import AgentQuestion, Conversation, ToolRequest
from orfeo.domain.inbox import (
    CLICK_GRACE,
    DECIDED_LIMIT,
    Decided,
    DecidedToday,
    DecidedVia,
    Decision,
    HeldCall,
    HeldQuestion,
    Ruling,
    SignIn,
    Source,
    Unanswered,
    Unpicked,
    answerable,
    confirmable,
    find,
    held,
    ruled,
    source,
    unruled,
)
from orfeo.domain.intent import OPTION_SLOT, Meta, MetaKind, Risk
from orfeo.domain.language import Language
from orfeo.domain.pressing import ChoiceKind
from orfeo.domain.session import (
    Approve,
    Choose,
    Confirm,
    Deny,
    Interrupt,
    Pending,
    Picked,
    Proceed,
    Reject,
    Selected,
    Selecting,
    Session,
    Withdraw,
)
from orfeo.domain.slots import ChoiceSlot
from tests.factories import OPTION_VALUES, make_intent
from tests.fakes import START

RED = Match(make_intent("red_test", risk=Risk.RED), {"ws": 3}, "es")
MOVE = Match(make_intent(), {"ws": 2}, "es")
LOGS = Conversation("a1b2c3d4", "los logs", "/home/u")
BUILD = Conversation("e5f6", "the build", "/home/u")
TOUCH = ToolRequest("Bash", "touch created.txt")
LS = ToolRequest("Bash", "ls")
PICK = ToolRequest("AskUserQuestion", "…", (AgentQuestion("¿Cómo?", ("Uno", "Dos")),))
RUNNING = Session().converse(LOGS, Language.ES).converse(BUILD, Language.EN).left()
ASKED = Session().ask(RED, START)
SOON = START + CLICK_GRACE - timedelta(milliseconds=1)
GRACED = START + CLICK_GRACE


def test_everything_held_is_listed_in_the_order_said_aloud_answers_it() -> None:
    calls = RUNNING.approve(TOUCH, "call-1", START, asker=LOGS.id).approve(
        LS, "call-2", START, asker=BUILD.id
    )
    items = held(calls, ["mailspring", "demeteo", "demeteo"], START)
    assert [item.id for item in items] == [
        "session:call-1",
        "session:call-2",
        "mcp:demeteo",
        "mcp:mailspring",
    ]
    assert [source(item) for item in items] == [Source.SESSION] * 2 + [Source.MCP] * 2
    assert ASKED.pending is not None
    assert held(ASKED, (), START) == (HeldQuestion(ASKED.pending),)


def test_a_question_held_has_one_id_until_another_is_held() -> None:
    (first,) = held(ASKED, (), START)
    assert first.id == "orfeo:2026-11-18T09:00:05.000000+00:00"
    assert source(first) is Source.ORFEO
    kept = Session().still_asking(ASKED)
    assert held(kept, (), START + timedelta(seconds=1))[0].id == first.id
    again = Session().ask(RED, START + timedelta(seconds=1))
    assert held(again, (), START + timedelta(seconds=1))[0].id != first.id


def test_what_has_run_out_of_time_is_no_longer_held() -> None:
    late = START + timedelta(seconds=5)
    assert held(ASKED, (), late) == ()
    calling = RUNNING.approve(TOUCH, "call-1", START, asker=LOGS.id)
    assert held(calling, (), START + timedelta(seconds=20)) == ()


def test_an_item_is_found_by_its_whole_id_only() -> None:
    items = held(ASKED, ["demeteo"], START)
    assert find(items, "mcp:demeteo") == SignIn("demeteo")
    assert find(items, "mcp:demeteo2") is None
    assert find(items, "mcp:") is None
    assert find(items, "orfeo:") is None


def test_a_click_confirms_a_held_match_only_after_the_grace() -> None:
    (item,) = held(ASKED, (), START)
    assert confirmable(item, SOON, click=True) is Unanswered.TOO_SOON
    assert confirmable(item, GRACED, click=True) is None
    assert confirmable(item, START, click=False) is None


def test_a_click_on_a_call_counts_from_when_it_was_asked_not_queued() -> None:
    calls = RUNNING.approve(TOUCH, "call-1", START, asker=LOGS.id).approve(
        LS, "call-2", START, asker=BUILD.id
    )
    queued = HeldCall(calls.approvals[1])
    assert confirmable(queued, GRACED, click=True) is None
    later = START + timedelta(seconds=3)
    asked = calls.ruled(later)
    (promoted,) = held(asked, (), later)
    assert confirmable(promoted, later + CLICK_GRACE / 2, click=True) is Unanswered.TOO_SOON
    assert confirmable(promoted, later + CLICK_GRACE, click=True) is None


def test_a_click_with_no_known_hold_time_is_too_soon() -> None:
    bare = HeldQuestion(Pending(RED, START + timedelta(seconds=5)))
    assert confirmable(bare, GRACED, click=True) is Unanswered.TOO_SOON
    assert confirmable(bare, GRACED, click=False) is None


def test_what_a_number_answers_or_a_sign_in_is_never_confirmed() -> None:
    choosing = Session().offer(Choice((RED, MOVE)), "algo", START)
    (choice,) = held(choosing, (), START)
    assert confirmable(choice, GRACED, click=False) is Unanswered.CHOICE
    picking = RUNNING.approve(PICK, "call-1", START, asker=LOGS.id)
    (question,) = held(picking, (), START)
    assert confirmable(question, GRACED, click=False) is Unanswered.OPTIONS
    assert confirmable(SignIn("demeteo"), GRACED, click=False) is Unanswered.SIGN_IN


# --- an option by click, and what was decided today (D-216) ------------------------

CHOOSING = Session().offer(Choice((RED, MOVE)), "algo", START)
PICKING = RUNNING.approve(PICK, "call-1", START, asker=LOGS.id)


def test_a_click_picks_an_option_of_a_choice_or_the_question_asked() -> None:
    (choice,) = held(CHOOSING, (), START)
    assert answerable(choice, 2, GRACED, asked=False) is None
    (question,) = held(PICKING, (), START)
    assert answerable(question, 1, GRACED, asked=True) is None


def test_an_option_click_waits_the_grace_as_a_confirm_does() -> None:
    (choice,) = held(CHOOSING, (), START)
    assert answerable(choice, 1, SOON, asked=False) is Unanswered.TOO_SOON
    (question,) = held(PICKING, (), START)
    assert answerable(question, 1, SOON, asked=True) is Unanswered.TOO_SOON


def test_an_option_must_name_one_of_the_item_s() -> None:
    (choice,) = held(CHOOSING, (), START)
    assert answerable(choice, 3, GRACED, asked=False) is Unpicked.NO_SUCH_OPTION
    assert answerable(choice, 0, GRACED, asked=False) is Unpicked.NO_SUCH_OPTION
    (question,) = held(PICKING, (), START)
    assert answerable(question, 3, GRACED, asked=True) is Unpicked.NO_SUCH_OPTION


def test_what_has_no_options_or_waits_its_turn_is_not_picked() -> None:
    (red,) = held(ASKED, (), START)
    assert answerable(red, 1, GRACED, asked=False) is Unpicked.NO_OPTIONS
    calling = RUNNING.approve(TOUCH, "call-1", START, asker=LOGS.id)
    (call,) = held(calling, (), START)
    assert answerable(call, 1, GRACED, asked=True) is Unpicked.NO_OPTIONS
    (question,) = held(PICKING, (), START)
    assert answerable(question, 1, GRACED, asked=False) is Unpicked.QUEUED
    assert answerable(SignIn("demeteo"), 1, GRACED, asked=False) is Unanswered.SIGN_IN


CONFIRM = make_intent("confirm", action=Meta(MetaKind.CONFIRM), slots={}, templates={})
CHOOSE = make_intent(
    "choose_option",
    action=Meta(MetaKind.CHOOSE_OPTION),
    slots={OPTION_SLOT: ChoiceSlot(name=OPTION_SLOT, values=OPTION_VALUES)},
    templates={},
)


def said(number: str) -> Match:
    return Match(CHOOSE, {OPTION_SLOT: number}, "es")


def test_an_utterance_s_answer_names_the_item_it_decided() -> None:
    pending = ASKED.pending
    choosing = CHOOSING.choosing
    approving = PICKING.approving
    assert pending is not None
    assert choosing is not None
    assert approving is not None
    yes = Match(CONFIRM, {}, "es")
    voice = DecidedVia.VOICE
    asked_id, choice_id, call_id = (
        HeldQuestion(pending).id,
        HeldQuestion(choosing).id,
        HeldCall(approving).id,
    )
    assert ruled(Confirm(pending), voice) == (asked_id, Ruling(Decision.CONFIRMED, voice))
    assert ruled(Deny(pending), voice) == (asked_id, Ruling(Decision.DENIED, voice))
    assert ruled(Interrupt(pending), voice) == (asked_id, Ruling(Decision.DENIED, voice))
    assert ruled(Choose(choosing, said("2")), DecidedVia.CLICK) == (
        choice_id,
        Ruling(Decision.ANSWERED, DecidedVia.CLICK, 2),
    )
    assert ruled(Withdraw(choosing, yes), voice) == (choice_id, Ruling(Decision.DENIED, voice))
    assert ruled(Approve(approving, yes), DecidedVia.TYPED) == (
        call_id,
        Ruling(Decision.CONFIRMED, DecidedVia.TYPED),
    )
    assert ruled(Reject(approving, None), voice) == (call_id, Ruling(Decision.DENIED, voice))
    assert ruled(Picked(approving, said("1"), "Uno"), voice) == (
        call_id,
        Ruling(Decision.ANSWERED, voice, 1),
    )
    assert ruled(Proceed(yes), voice) is None


def test_an_item_gone_with_no_word_ran_out_of_time_or_was_dropped() -> None:
    expires = START + timedelta(seconds=5)
    assert unruled(expires, expires) == Ruling(Decision.EXPIRED)
    assert unruled(expires, expires - timedelta(seconds=1)) == Ruling(Decision.DROPPED)
    assert unruled(None, expires) == Ruling(Decision.DROPPED)


def decided(at: datetime, held_id: str = "orfeo:x") -> Decided:
    return Decided(
        id=held_id,
        source=Source.ORFEO,
        kind="confirm",
        title="Reiniciar",
        detail="systemctl reboot",
        ruling=Ruling(Decision.DENIED, DecidedVia.CLICK),
        at=at,
    )


MORNING = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)


def test_decided_items_are_kept_newest_first_for_the_day() -> None:
    first = decided(MORNING, "orfeo:a")
    second = decided(MORNING + timedelta(hours=1), "session:b")
    kept = DecidedToday().kept([first]).kept([second])
    assert kept.today(MORNING + timedelta(hours=2)) == (second, first)
    assert kept.today(MORNING + timedelta(days=1)) == ()


def test_a_new_day_drops_the_day_before_and_the_list_is_capped() -> None:
    yesterday = DecidedToday().kept([decided(MORNING - timedelta(days=1))])
    today = yesterday.kept([decided(MORNING)])
    assert [one.at for one in today.items] == [MORNING]
    many = DecidedToday().kept(
        decided(MORNING + timedelta(seconds=n), f"orfeo:{n}") for n in range(DECIDED_LIMIT + 5)
    )
    assert len(many.items) == DECIDED_LIMIT
    assert many.items[0].id == f"orfeo:{DECIDED_LIMIT + 4}"
    assert DecidedToday().kept([]) == DecidedToday()


PLAN = Course(act=MOVE, request="abre el perfil", left=30)
WHICH = Selecting(
    MOVE, PLAN, ChoiceKind.PROFILE, (1, 2), ("Ana", "Luis"), START, START + timedelta(seconds=60)
)


def test_a_plan_s_question_is_clicked_by_option_after_the_grace_and_never_confirmed() -> None:
    item = HeldQuestion(WHICH)
    assert confirmable(item, GRACED, click=True) is Unanswered.CHOICE
    assert answerable(item, 1, SOON, asked=False) is Unanswered.TOO_SOON
    assert answerable(item, 3, GRACED, asked=False) is Unpicked.NO_SUCH_OPTION
    assert answerable(item, 2, GRACED, asked=False) is None


def test_the_answer_to_a_plan_s_question_is_ruled_with_its_option() -> None:
    asked = Session().select(WHICH)
    assert held(asked, [], START) == (HeldQuestion(WHICH),)
    answered = ruled(Selected(WHICH, MOVE, 2), DecidedVia.VOICE)
    assert answered == (
        HeldQuestion(WHICH).id,
        Ruling(Decision.ANSWERED, DecidedVia.VOICE, 2),
    )
