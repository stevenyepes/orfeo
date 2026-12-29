from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from orfeo.domain.agent import Course
from orfeo.domain.answer import FOLLOW_UP_WINDOW, READ_AGAIN_WINDOW, Exchange, Shown
from orfeo.domain.catalog import Choice, Match
from orfeo.domain.conversation import APPROVE_WINDOW, Approving, Conversation, ToolRequest
from orfeo.domain.errors import SlotValueError
from orfeo.domain.focus import FOCUS_ITEM_WINDOW
from orfeo.domain.intent import OPTION_SLOT, Command, Handler, Meta, MetaKind, Risk
from orfeo.domain.language import Language
from orfeo.domain.listing import LISTING_WINDOW, Listed, Listing, Section
from orfeo.domain.offers import OFFER_WINDOW
from orfeo.domain.pressing import ChoiceKind
from orfeo.domain.providers import Trust
from orfeo.domain.search import Source
from orfeo.domain.session import (
    CHOICE_WINDOW,
    CONFIRM_WINDOW,
    SELECT_WINDOW,
    Added,
    Approve,
    Choose,
    Completed,
    Confirm,
    Deny,
    Interrupt,
    Kept,
    Noted,
    Pending,
    Postponed,
    Proceed,
    Reject,
    Running,
    RunState,
    Selected,
    Selecting,
    Session,
    SessionError,
    Unheard,
    Withdraw,
    undo_argv,
)
from orfeo.domain.slots import ChoiceSlot
from tests.factories import (
    OPTION_VALUES,
    TIMER_SLOTS,
    make_focus_item,
    make_intent,
    make_item,
    make_offer_set,
)
from tests.fakes import START

RED = make_intent("red_test", risk=Risk.RED)
MOVE = make_intent()
UNDOABLE = make_intent("window_float", undo=Command(("hyprctl", "dispatch", "unfloat", "{ws}")))


def meta(kind: MetaKind) -> Match:
    option = ChoiceSlot(name=OPTION_SLOT, values=OPTION_VALUES)
    intent = make_intent(
        kind.value,
        action=Meta(kind),
        slots={OPTION_SLOT: option} if kind is MetaKind.CHOOSE_OPTION else {},
        templates={Language.ES: ("x",), Language.EN: ("x",)},
    )
    return Match(intent, {}, "es")


HELD = Match(RED, {"ws": 3}, "es")
ASKED = Session().ask(HELD, START)
LATER = START + timedelta(seconds=4.9)
TOO_LATE = START + CONFIRM_WINDOW


def test_a_red_match_waits_five_seconds() -> None:
    assert ASKED.pending == Pending(HELD, START + timedelta(seconds=5))


def test_a_held_handler_keeps_the_steps_and_words_it_was_asked_with() -> None:
    steps = (("hyprctl", "dispatch", "x"),)
    asked = Session().ask(HELD, START, steps=steps, summary="Firefox: mata 1 proceso")
    assert asked.pending == Pending(HELD, TOO_LATE, steps, "Firefox: mata 1 proceso")


def test_yes_within_the_deadline_confirms_the_held_match() -> None:
    assert ASKED.respond(meta(MetaKind.CONFIRM), LATER) == Confirm(Pending(HELD, TOO_LATE))


def test_no_within_the_deadline_denies_it() -> None:
    assert isinstance(ASKED.respond(meta(MetaKind.CANCEL), LATER), Deny)


@pytest.mark.parametrize(
    "heard", [None, Match(MOVE, {"ws": 2}, "es"), meta(MetaKind.REPEAT), meta(MetaKind.UNDO)]
)
def test_anything_else_interrupts_and_is_not_proceeded_with(heard: Match | None) -> None:
    assert ASKED.respond(heard, LATER) == Interrupt(Pending(HELD, TOO_LATE))


def test_yes_after_the_deadline_is_an_ordinary_utterance() -> None:
    yes = meta(MetaKind.CONFIRM)
    assert ASKED.respond(yes, TOO_LATE) == Proceed(yes)


def test_without_anything_pending_every_utterance_proceeds() -> None:
    assert Session().respond(meta(MetaKind.CONFIRM), START) == Proceed(meta(MetaKind.CONFIRM))


def test_the_deadline_drops_the_pending_match_once() -> None:
    assert ASKED.expire(LATER) == (ASKED, None)
    expired, dropped = ASKED.expire(TOO_LATE)
    assert (expired.pending, dropped) == (None, ASKED.pending)
    assert expired.expire(TOO_LATE + timedelta(hours=1)) == (expired, None)


def test_time_left_counts_down_and_stops_at_zero() -> None:
    pending = ASKED.pending
    assert pending is not None
    assert pending.left(START + timedelta(seconds=2)) == timedelta(seconds=3)
    assert pending.left(TOO_LATE + timedelta(seconds=9)) == timedelta(0)


def test_a_custom_window_sets_the_deadline() -> None:
    session = Session().ask(HELD, START, timedelta(milliseconds=200))
    assert session.pending == Pending(HELD, START + timedelta(milliseconds=200))


def test_settling_keeps_the_undo_memory() -> None:
    done = Match(UNDOABLE, {"ws": 1}, "es")
    session = Session().ran(done).ask(HELD, START)
    assert session.settled() == Session(undoable=done)


# --- undo memory ---------------------------------------------------------------------


def test_an_action_with_an_undo_becomes_undoable() -> None:
    done = Match(UNDOABLE, {"ws": 4}, "es")
    assert Session().ran(done).undoable == done


def test_an_action_without_an_undo_clears_the_older_one() -> None:
    done = Match(UNDOABLE, {"ws": 4}, "es")
    assert Session().ran(done).ran(Match(MOVE, {"ws": 2}, "es")).undoable is None


@pytest.mark.parametrize("kind", [MetaKind.HELP, MetaKind.MISROUTE, MetaKind.UNDO])
def test_a_meta_intent_leaves_the_undo_memory_alone(kind: MetaKind) -> None:
    done = Match(UNDOABLE, {"ws": 4}, "es")
    assert Session().ran(done).ran(meta(kind)).undoable == done


def test_undone_forgets_the_action() -> None:
    assert Session().ran(Match(UNDOABLE, {"ws": 4}, "es")).undone() == Session()


TIMER_SET = make_intent(
    "timer_set", action=Meta(MetaKind.TIMER_SET), slots=TIMER_SLOTS, templates={}
)


def test_a_timer_just_set_is_the_action_to_undo() -> None:
    done = Match(UNDOABLE, {"ws": 4}, "es")
    timed = Match(TIMER_SET, {"amount": 5, "unit": "min"}, "es")
    session = Session().ran(done).timed(timed, 3)
    assert (session.undoable, session.timer) == (timed, 3)
    assert session.undone() == Session()


def test_an_action_after_the_timer_takes_its_place() -> None:
    timed = Match(TIMER_SET, {"amount": 5, "unit": "min"}, "es")
    session = Session().timed(timed, 3).ran(Match(MOVE, {"ws": 2}, "es"))
    assert session == Session()


def test_a_timer_to_undo_needs_its_match() -> None:
    with pytest.raises(SessionError, match="needs the match"):
        _ = Session(timer=3)


def test_typed_text_is_the_action_to_undo_until_another_takes_its_place() -> None:
    typed = Match(TIMER_SET, {}, "es")
    session = Session().timed(typed, 3).rewritten(typed)
    assert (session.undoable, session.timer, session.rewrote) == (typed, None, True)
    assert session.ran(Match(MOVE, {"ws": 2}, "es")) == Session()
    assert session.timed(typed, 4).rewrote is False
    assert session.undone() == Session()


def test_typed_text_to_undo_needs_its_match() -> None:
    with pytest.raises(SessionError, match="needs the match that typed it"):
        _ = Session(rewrote=True)


def test_typed_text_and_a_timer_are_never_both_to_undo() -> None:
    with pytest.raises(SessionError, match="one undo at a time"):
        _ = Session(undoable=Match(TIMER_SET, {}, "es"), timer=3, rewrote=True)


@pytest.mark.parametrize(
    "kept", [Added(1), Completed(2), Postponed(3), Noted("notes/inbox/router.md", "ab" * 32)]
)
def test_a_kept_change_is_the_action_to_undo_until_another_takes_its_place(kept: Kept) -> None:
    keeping = Match(TIMER_SET, {}, "es")
    session = Session().timed(keeping, 3).keep(keeping, kept)
    assert (session.undoable, session.timer, session.kept) == (keeping, None, kept)
    assert session.ran(Match(MOVE, {"ws": 2}, "es")) == Session()
    assert session.timed(keeping, 4).kept is None
    assert session.rewritten(keeping).kept is None
    assert session.undone() == Session()
    assert Session().rewritten(keeping).keep(keeping, kept).rewrote is False


def test_a_kept_change_to_undo_needs_its_match() -> None:
    with pytest.raises(SessionError, match="needs the match that made it"):
        _ = Session(kept=Added(1))


def test_a_kept_change_and_a_timer_are_never_both_to_undo() -> None:
    with pytest.raises(SessionError, match="one undo at a time"):
        _ = Session(undoable=Match(TIMER_SET, {}, "es"), timer=3, kept=Added(1))


def test_undo_argv_uses_the_slot_values_it_ran_with() -> None:
    assert undo_argv(Match(UNDOABLE, {"ws": 7}, "es")) == ("hyprctl", "dispatch", "unfloat", "7")
    assert undo_argv(Match(MOVE, {"ws": 7}, "es")) is None


def test_undo_argv_without_a_value_it_needs_raises() -> None:
    with pytest.raises(SlotValueError):
        undo_argv(Match(UNDOABLE, {}, "es"))


# --- the last answer, for a follow-up (D-094) -------------------------------------------


def test_the_newest_answer_is_kept_for_a_follow_up_through_other_utterances() -> None:
    first = Exchange("¿capital de Australia?", "Canberra.", START)
    second = Exchange("¿y de Nueva Zelanda?", "Wellington.", START + timedelta(minutes=1))
    session = Session().answered(first).answered(second)
    assert session.follows_up(START + timedelta(minutes=2)) == second
    later = session.ran(Match(UNDOABLE, {"ws": 2}, "es")).ask(HELD, START).settled().undone()
    assert later.follows_up(START + timedelta(minutes=2)) == second


def test_an_answer_too_old_is_none_to_follow_up() -> None:
    session = Session().answered(Exchange("¿capital?", "Canberra.", START))
    assert session.follows_up(START + FOLLOW_UP_WINDOW) is None
    assert Session().follows_up(START) is None


# --- the last answer shown, to read again (D-145) ----------------------------------------


def test_the_newest_answer_shown_is_kept_to_read_through_other_utterances() -> None:
    first = Shown("Canberra.", Language.ES, START)
    second = Shown("# Wellington", Language.EN, START + timedelta(minutes=1), long=True)
    session = Session().showed(first).showed(second)
    later = session.ran(Match(UNDOABLE, {"ws": 2}, "es")).ask(HELD, START).settled().undone()
    assert later.to_read(START + timedelta(minutes=2)) == second


def test_an_answer_shown_too_long_ago_or_forgotten_is_none_to_read() -> None:
    session = Session().showed(Shown("Canberra.", Language.ES, START))
    assert session.to_read(START + READ_AGAIN_WINDOW - timedelta(seconds=1)) is not None
    assert session.to_read(START + READ_AGAIN_WINDOW) is None
    assert session.showed(None).to_read(START) is None
    assert Session().to_read(START) is None


# --- the panel's answer and a web answer's sources (D-147) -------------------------------

SOURCED = Shown(
    "Mañana, 24 °C.",
    Language.ES,
    START,
    question="el tiempo en Bogotá",
    sources=(Source("https://tiempo.example/bogota", "El tiempo"),),
)


def test_a_long_answer_stays_the_panels_through_a_newer_short_one() -> None:
    long = Shown("# Fotosíntesis", Language.ES, START, long=True)
    short = Shown("Canberra.", Language.ES, START + timedelta(minutes=1))
    session = Session().showed(long).showed(short).showed(None)
    later = START + timedelta(minutes=2)
    assert session.to_read(later, panel=True) == long
    assert session.to_read(later) is None
    assert session.to_read(START + READ_AGAIN_WINDOW, panel=True) is None
    assert Session().showed(short).to_read(later, panel=True) is None


def test_a_web_answer_is_kept_to_cite_only_with_its_sources() -> None:
    session = Session().cited(SOURCED)
    assert session.to_cite(START + READ_AGAIN_WINDOW - timedelta(seconds=1)) == SOURCED
    assert session.to_cite(START + READ_AGAIN_WINDOW) is None
    assert session.cited(replace(SOURCED, sources=())).to_cite(START) is None
    assert session.cited(None).to_cite(START) is None


def test_a_web_answer_opened_is_the_panels_and_the_last_shown() -> None:
    long = Shown("# Fotosíntesis", Language.ES, START, long=True)
    session = Session().showed(long).cited(SOURCED).opened(SOURCED)
    assert (session.panel, session.shown, session.web) == (SOURCED, SOURCED, SOURCED)


LOCK = make_intent("lock", action=Command(("loginctl", "lock-session")), slots={}, templates={})
READINGS = Choice((Match(MOVE, {"ws": 2}, "es"), Match(LOCK, {}, "es")))
OFFERED = Session().offer(READINGS, "bájalo", START)


def test_a_session_holds_one_question_at_a_time() -> None:
    with pytest.raises(SessionError):
        Session(pending=ASKED.pending, choosing=OFFERED.choosing)
    assert ASKED.offer(READINGS, "x", START).pending is None
    assert OFFERED.ask(HELD, START).choosing is None


def test_the_open_question_is_whichever_is_held() -> None:
    assert (Session().question, ASKED.question, OFFERED.question) == (
        None,
        ASKED.pending,
        OFFERED.choosing,
    )


def test_a_choice_hears_a_pick_or_a_cancel_and_sets_anything_else_aside() -> None:
    choosing = OFFERED.choosing
    assert choosing is not None
    pick, cancel, other = meta(MetaKind.CHOOSE_OPTION), meta(MetaKind.CANCEL), meta(MetaKind.HELP)
    assert OFFERED.respond(pick, START) == Choose(choosing, pick)
    assert OFFERED.respond(cancel, START) == Withdraw(choosing, cancel)
    assert OFFERED.respond(other, START) == Proceed(other)
    assert OFFERED.respond(None, START) == Proceed(None)
    assert OFFERED.respond(READINGS, START) == Proceed(READINGS)


def test_a_choice_past_its_window_hears_a_pick_as_usual() -> None:
    pick = meta(MetaKind.CHOOSE_OPTION)
    assert OFFERED.respond(pick, START + CHOICE_WINDOW) == Proceed(pick)


def test_an_expired_choice_is_dropped_and_returned() -> None:
    assert OFFERED.expire(START + CHOICE_WINDOW - timedelta(seconds=0.1)) == (OFFERED, None)
    assert OFFERED.expire(START + CHOICE_WINDOW) == (Session(), OFFERED.choosing)


def test_a_red_question_hears_a_choice_as_an_interruption() -> None:
    pending = ASKED.pending
    assert pending is not None
    assert ASKED.respond(READINGS, LATER) == Interrupt(pending)


ACT = make_intent("act", action=Meta(MetaKind.ACT), slots={}, templates={})


def test_a_held_step_keeps_its_plan_to_go_on_with() -> None:
    """D-116: the session holds the plan while its step waits for a confirmation."""
    course = Course(act=Match(ACT, {}, "es"), request="cierra y reinicia", left=12.5)
    held = Session().ask(Match(RED, {"ws": 2}, "es"), START, plan=course)
    assert held.pending is not None
    assert held.pending.plan == course
    assert held.settled().pending is None


def test_a_stopped_plan_is_remembered_until_the_next_utterance_is_heard() -> None:
    halted = Session().halt()
    assert halted.halted
    assert halted.settled().halted
    assert not halted.halt(halted=False).halted


LOGS = Conversation("a1b2c3d4", "los logs", "/home/u")
BUILD = Conversation("e5f6", "the build", "/home/u")
TOUCH = ToolRequest("Bash", "touch created.txt")
CONVERSING = Session().converse(LOGS, Language.ES)
APPROVING = CONVERSING.approve(TOUCH, "call-1", START)
HELD_CALL = Approving(TOUCH, "call-1", LOGS, START + APPROVE_WINDOW)


def test_conversing_remembers_the_conversation_and_its_language() -> None:
    assert CONVERSING.conversing == LOGS
    assert CONVERSING.conversing_language is Language.ES
    switched = CONVERSING.converse(BUILD, Language.EN)
    assert (switched.conversing, switched.conversing_language) == (BUILD, Language.EN)


def test_a_turn_changes_the_language_its_answer_is_said_in() -> None:
    heard = APPROVING.heard_in(Language.EN)
    assert (heard.conversing, heard.conversing_language) == (LOGS, Language.EN)
    assert heard.approving == HELD_CALL


def test_a_language_to_answer_in_needs_a_conversation() -> None:
    with pytest.raises(SessionError, match="needs a conversation"):
        Session().heard_in(Language.EN)


def test_leaving_keeps_every_agent_running_and_the_call_asked() -> None:
    """D-169: session mode ends; the agents and their calls go on."""
    left = APPROVING.left()
    assert (left.conversing, left.conversing_language) == (None, None)
    assert [one.conversation for one in left.running] == [LOGS]
    assert left.approving == HELD_CALL


def test_switching_conversation_keeps_the_first_running_and_its_call() -> None:
    switched = APPROVING.converse(BUILD, Language.EN)
    assert switched.conversing == BUILD
    assert [one.conversation for one in switched.running] == [LOGS, BUILD]
    assert switched.of(LOGS.id) == Running(LOGS, Language.ES)
    assert switched.approving == HELD_CALL


def test_sessions_found_running_join_in_the_background_unfocused() -> None:
    """A daemon started again finds its agents still running: they run on, no focus."""
    adopted = Session().adopted((LOGS, BUILD), Language.ES)
    assert adopted.running == (Running(LOGS, Language.ES), Running(BUILD, Language.ES))
    assert adopted.conversing is None


def test_a_session_found_running_takes_nothing_from_one_already_running() -> None:
    demeteo = Conversation("f7", "demeteo", "/home/u/demeteo", project="demeteo")
    rival = Conversation("f8", "otra", "/home/u/demeteo", project="demeteo")
    before = Session().converse(LOGS, Language.EN).converse(demeteo, Language.EN)
    adopted = before.adopted((LOGS, rival, BUILD), Language.ES)
    assert adopted.running == (*before.running, Running(BUILD, Language.ES))
    assert adopted.focus == demeteo.id


def test_a_tool_call_waits_twenty_seconds_for_confirmo() -> None:
    assert APPROVING.approving == HELD_CALL
    assert APPROVING.question is None


def test_a_tool_call_needs_a_conversation() -> None:
    with pytest.raises(SessionError, match="needs a conversation"):
        Session().approve(TOUCH, "call-1", START)
    with pytest.raises(SessionError, match="needs a conversation"):
        CONVERSING.approve(TOUCH, "call-1", START, asker=BUILD.id)


def test_a_tool_call_takes_the_place_of_any_open_question() -> None:
    asked = CONVERSING.ask(HELD, START)
    offered = asked.offer(READINGS, "x", START)
    for before in (asked, offered):
        after = before.approve(TOUCH, "call-1", START)
        assert (after.pending, after.choosing) == (None, None)
        assert after.approving == HELD_CALL


def test_a_question_takes_the_place_of_every_held_call() -> None:
    queued = APPROVING.approve(TOUCH, "call-2", START)
    assert queued.ask(HELD, START).approvals == ()
    assert queued.offer(READINGS, "x", START).approvals == ()


def test_settling_the_open_question_leaves_the_held_calls() -> None:
    assert APPROVING.settled().approving == HELD_CALL


@pytest.mark.parametrize(
    "other",
    [{"pending": ASKED.pending}, {"choosing": OFFERED.choosing}],
)
def test_a_held_call_is_one_question_with_the_others(other: dict[str, object]) -> None:
    with pytest.raises(SessionError, match="one question at a time"):
        Session(
            running=(Running(LOGS, Language.ES),),
            approvals=(HELD_CALL,),
            **other,  # pyright: ignore[reportArgumentType]
        )


def test_a_conversation_runs_once() -> None:
    with pytest.raises(SessionError, match="runs once"):
        Session(running=(Running(LOGS, Language.ES), Running(LOGS, Language.EN)))


def test_the_focus_needs_a_running_conversation() -> None:
    with pytest.raises(SessionError, match="focus needs a running"):
        Session(running=(Running(LOGS, Language.ES),), focus=BUILD.id)


def test_a_held_call_belongs_to_a_running_conversation() -> None:
    with pytest.raises(SessionError, match="the conversation that asked"):
        Session(running=(Running(BUILD, Language.EN),), approvals=(HELD_CALL,))


@pytest.mark.parametrize(
    "approvals",
    [
        (replace(HELD_CALL, deadline=None),),
        (HELD_CALL, replace(HELD_CALL, call="call-2")),
    ],
)
def test_only_the_first_held_call_is_asked(approvals: tuple[Approving, ...]) -> None:
    with pytest.raises(SessionError, match="only the first"):
        Session(running=(Running(LOGS, Language.ES),), approvals=approvals)


def test_a_held_call_expires_at_its_deadline_and_is_returned() -> None:
    early = START + APPROVE_WINDOW - timedelta(seconds=1)
    assert APPROVING.expire_approval(early) == (APPROVING, None)
    session, dropped = APPROVING.expire_approval(START + APPROVE_WINDOW)
    assert dropped == HELD_CALL
    assert session.approving is None
    assert session.conversing == LOGS
    assert CONVERSING.expire_approval(START) == (CONVERSING, None)


def test_confirmo_approves_the_held_call() -> None:
    yes = meta(MetaKind.CONFIRM)
    assert APPROVING.respond(yes, LATER) == Approve(HELD_CALL, yes)


@pytest.mark.parametrize(
    "heard",
    [meta(MetaKind.CANCEL), Match(MOVE, {"ws": 2}, "es"), meta(MetaKind.REPEAT)],
)
def test_anything_else_said_rejects_the_held_call(heard: Match) -> None:
    assert APPROVING.respond(heard, LATER) == Reject(HELD_CALL, heard)


@pytest.mark.parametrize("heard", [None, READINGS])
def test_an_unclear_utterance_rejects_it_with_nothing_heard(heard: Choice | None) -> None:
    assert APPROVING.respond(heard, LATER) == Reject(HELD_CALL, None)


def test_confirmo_after_the_deadline_is_an_ordinary_utterance() -> None:
    yes = meta(MetaKind.CONFIRM)
    assert APPROVING.respond(yes, START + APPROVE_WINDOW) == Proceed(yes)


# --- several sessions at once (D-169) ---------------------------------------------------

BOTH = CONVERSING.converse(BUILD, Language.EN).converse(LOGS, Language.ES)
FROM_BUILD = BOTH.approve(TOUCH, "call-b", START, asker=BUILD.id)
LS = ToolRequest("Bash", "ls")
QUEUED = FROM_BUILD.approve(LS, "call-l", START + timedelta(seconds=3))


def test_a_background_conversation_asks_without_taking_the_focus() -> None:
    assert FROM_BUILD.conversing == LOGS
    assert FROM_BUILD.approving == Approving(TOUCH, "call-b", BUILD, START + APPROVE_WINDOW)


def test_calls_queue_and_only_the_first_is_asked() -> None:
    assert QUEUED.approving == FROM_BUILD.approving
    assert QUEUED.approvals[1] == Approving(LS, "call-l", LOGS, None)


def test_the_next_call_is_asked_with_a_window_of_its_own_once_one_is_ruled() -> None:
    later = START + timedelta(seconds=7)
    ruled = QUEUED.ruled(later)
    assert ruled.approving == Approving(LS, "call-l", LOGS, later + APPROVE_WINDOW)
    assert ruled.ruled(later).approvals == ()


def test_an_expired_call_is_returned_and_the_next_asked_from_then() -> None:
    late = START + APPROVE_WINDOW
    session, dropped = QUEUED.expire_approval(late)
    assert dropped == FROM_BUILD.approving
    assert session.approving == Approving(LS, "call-l", LOGS, late + APPROVE_WINDOW)


def test_a_turn_changes_only_the_focused_conversations_language() -> None:
    heard = BOTH.heard_in(Language.EN)
    assert heard.of(LOGS.id) == Running(LOGS, Language.EN)
    assert heard.of(BUILD.id) == Running(BUILD, Language.EN)
    assert BOTH.heard_in(Language.EN).heard_in(Language.ES).of(BUILD.id) == Running(
        BUILD, Language.EN
    )


def test_a_closed_conversation_runs_no_more_and_its_calls_go() -> None:
    later = START + timedelta(seconds=5)
    closed = QUEUED.closed(BUILD.id, later)
    assert [one.conversation for one in closed.running] == [LOGS]
    assert closed.approving == Approving(LS, "call-l", LOGS, later + APPROVE_WINDOW)
    assert closed.conversing == LOGS
    focused_gone = QUEUED.closed(LOGS.id, later)
    assert focused_gone.conversing is None
    assert focused_gone.approvals == (FROM_BUILD.approving,)


def test_a_background_answer_is_kept_unheard_until_marked_heard() -> None:
    unheard = Unheard("Los tests pasan.", "Pasan.", START)
    kept = BOTH.unheard(BUILD.id, unheard)
    assert kept.of(BUILD.id) == Running(BUILD, Language.EN, unheard)
    assert kept.converse(BUILD, Language.ES).of(BUILD.id) == Running(BUILD, Language.ES, unheard)
    assert kept.unheard(BUILD.id, None).of(BUILD.id) == Running(BUILD, Language.EN)


def test_a_button_leaves_the_calls_as_its_session_has_them() -> None:
    later = START + timedelta(seconds=5)
    closed = QUEUED.closed(BUILD.id, later)
    assert closed.still_asking(QUEUED) == closed
    assert QUEUED.settled().still_asking(ASKED) == QUEUED
    assert BOTH.still_asking(ASKED).pending == ASKED.pending


def test_a_sessions_state_says_whether_it_waits_works_or_has_an_answer_unheard() -> None:
    assert BOTH.state(BUILD.id) is RunState.IDLE
    assert BOTH.state("gone") is None
    working = BOTH.working(BUILD.id)
    assert working.state(BUILD.id) is RunState.WORKING
    assert working.state(LOGS.id) is RunState.IDLE
    unheard = working.working(BUILD.id, busy=False).unheard(
        BUILD.id, Unheard("Hecho.", "Hecho.", START)
    )
    assert unheard.state(BUILD.id) is RunState.UNREAD
    assert unheard.working(BUILD.id).state(BUILD.id) is RunState.WORKING
    waiting = working.approve(TOUCH, "call-b", START, asker=BUILD.id)
    assert waiting.state(BUILD.id) is RunState.WAITING
    assert waiting.state(LOGS.id) is RunState.IDLE


def test_a_turn_for_a_conversation_gone_changes_nothing() -> None:
    assert BOTH.working("gone") == BOTH


def test_a_background_turn_sets_its_own_language_not_the_focused_ones() -> None:
    heard = BOTH.heard_in(Language.ES, BUILD.id)
    assert heard.of(BUILD.id) == Running(BUILD, Language.ES)
    assert heard.conversing_language is Language.ES
    assert BOTH.heard_in(Language.EN).conversing_language is Language.EN
    with pytest.raises(SessionError, match="needs a conversation"):
        BOTH.heard_in(Language.EN, "gone")


def test_focusing_a_working_conversation_leaves_it_working() -> None:
    working = BOTH.working(BUILD.id)
    assert working.converse(BUILD, Language.ES).state(BUILD.id) is RunState.WORKING
    restarted = working.converse(replace(BUILD, auto=True), Language.ES)
    assert restarted.state(BUILD.id) is RunState.IDLE


def test_a_call_given_up_on_goes_and_the_next_is_asked_if_it_was() -> None:
    later = START + timedelta(seconds=9)
    assert QUEUED.abandoned("call-l", later) == FROM_BUILD
    asked_gone = QUEUED.abandoned("call-b", later)
    assert asked_gone.approvals == (Approving(LS, "call-l", LOGS, later + APPROVE_WINDOW),)
    assert QUEUED.abandoned("gone", later) == QUEUED


def test_the_focus_item_is_kept_while_current() -> None:
    focused = make_focus_item(at=START)
    session = Session().focused_on(focused)
    assert session.in_focus(START) == focused
    assert session.in_focus(START + FOCUS_ITEM_WINDOW) is None
    assert session.focused_on(None).in_focus(START) is None


def test_offers_are_kept_while_current_and_replaced_by_the_next() -> None:
    offers, newer = make_offer_set(at=START), make_offer_set(listing="mail_recent", at=START)
    session = Session().offered(offers)
    assert session.open_offers(START) == offers
    assert session.open_offers(START + OFFER_WINDOW) is None
    assert session.offered(newer).open_offers(START) == newer
    assert session.offered(None).open_offers(START) is None


def test_a_question_drops_the_offers() -> None:
    session = Session().offered(make_offer_set())
    assert session.ask(HELD, START).offers is None
    assert session.offer(READINGS, "bájalo", START).offers is None


def test_a_number_names_a_choice_or_offers_never_both() -> None:
    with pytest.raises(SessionError, match="not both"):
        _ = OFFERED.offered(make_offer_set())


def test_a_button_keeps_its_offers_unless_a_choice_is_restored() -> None:
    offers = make_offer_set()
    listed = Session().offered(offers)
    assert listed.still_asking(ASKED).offers == offers
    restored = listed.still_asking(OFFERED)
    assert (restored.choosing, restored.offers) == (OFFERED.choosing, None)


def a_listing(made: datetime = START) -> Listing:
    return Listing(
        listing="todo_list",
        items=(Listed(1, make_item(), Section.ALL),),
        count=1,
        language=Language.ES,
        made=made,
        seen=made,
    )


def test_each_listing_kept_is_numbered_after_the_last() -> None:
    first = Session().listed(a_listing())
    second = first.listed(a_listing(START + timedelta(seconds=5)))
    assert (first.listing and first.listing.id, second.listing and second.listing.id) == (1, 2)


def test_a_listing_is_open_for_its_window_and_renewed_when_acted_on() -> None:
    session = Session().listed(a_listing())
    late = START + LISTING_WINDOW
    assert session.open_listing(late - timedelta(seconds=1)) is not None
    assert session.open_listing(late) is None
    assert session.listing is not None
    renewed = session.remarked(session.listing.renewed(late))
    assert renewed.open_listing(late) is not None
    assert renewed.listing is not None
    assert renewed.listing.id == 1


def test_a_listing_outlives_a_question_and_its_offers() -> None:
    session = Session().listed(a_listing()).offered(make_offer_set())
    asked = session.ask(Match(make_intent("reboot", risk=Risk.RED), {}, "es"), START)
    assert asked.offers is None
    assert asked.listing == session.listing


def test_an_item_is_held_by_its_identity_while_in_focus_or_listed() -> None:
    focused, listed = make_item("t9", "Reunión"), make_item()
    trusted = replace(a_listing(), trust=Trust.LAN)
    session = Session().listed(trusted).focused_on(make_focus_item(focused, at=START))
    assert session.holding(focused.kind, "t9", START) == make_focus_item(focused, at=START)
    later = START + timedelta(minutes=1)
    assert session.holding(listed.kind, listed.id, later) == make_focus_item(
        listed, at=later, trust=Trust.LAN
    )
    assert session.holding("mail.thread@gmail", listed.id, START) is None
    assert session.holding(listed.kind, "t2", START) is None
    assert session.holding(listed.kind, listed.id, START + LISTING_WINDOW) is None
    assert Session().holding(listed.kind, listed.id, START) is None


SELECT_MATCH = Match(
    make_intent("press_control", action=Handler("orfeo.screen:press"), slots={}, templates={}),
    {},
    "es",
)
WHICH = Selecting(
    SELECT_MATCH,
    Course(act=SELECT_MATCH, request="abre el perfil", left=30),
    ChoiceKind.PROFILE,
    (4, 7),
    ("Ana", "Luis"),
    START,
    START + SELECT_WINDOW,
)
CHOOSING_META = make_intent(
    "choose_option",
    action=Meta(MetaKind.CHOOSE_OPTION),
    slots={OPTION_SLOT: ChoiceSlot(name=OPTION_SLOT, values=OPTION_VALUES)},
    templates={},
)


@pytest.mark.parametrize(("option", "chosen"), [("1", True), ("2", True), ("3", False)])
def test_only_an_option_a_plan_offered_answers_its_question(option: str, chosen: bool) -> None:
    number = Match(CHOOSING_META, {OPTION_SLOT: option}, "es")
    answer = Session().select(WHICH).respond(number, START)
    assert answer == (Selected(WHICH, number, int(option)) if chosen else Interrupt(WHICH))


def test_a_plan_s_question_is_dropped_by_anything_else_and_gone_once_expired() -> None:
    asked = Session().select(WHICH)
    assert asked.respond(None, START) == Interrupt(WHICH)
    assert asked.respond(SELECT_MATCH, START) == Interrupt(WHICH)
    assert asked.respond(SELECT_MATCH, WHICH.deadline) == Proceed(SELECT_MATCH)
    assert (asked.question, asked.settled().question) == (WHICH, None)


def test_a_question_replaces_the_one_before_it() -> None:
    asked = Session().ask(SELECT_MATCH, START).select(WHICH)
    assert (asked.pending, asked.selecting) == (None, WHICH)
    assert asked.ask(SELECT_MATCH, START).selecting is None
    with pytest.raises(SessionError):
        _ = replace(asked, pending=Session().ask(SELECT_MATCH, START).pending)


def test_a_plan_s_question_needs_a_name_for_each_control_and_no_more_than_five() -> None:
    with pytest.raises(SessionError):
        _ = replace(WHICH, controls=(4,))
    with pytest.raises(SessionError):
        _ = replace(WHICH, controls=(), names=())
    with pytest.raises(SessionError):
        _ = replace(WHICH, controls=tuple(range(6)), names=("x",) * 6)


def test_the_names_a_question_offers_are_in_no_repr() -> None:
    assert "Luis" not in repr(Session().select(WHICH))
