from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone

import pytest

from orfeo.domain.catalog import Layer
from orfeo.domain.history import (
    VIA_FOCUS,
    VIA_OFFER,
    VIA_PICK,
    HistoryEntry,
    HistoryEntryError,
    Misroute,
    NotRepeatable,
    Outcome,
    Pick,
    Unrepeatable,
    to_misroute,
    to_repeat,
    was_held,
)
from orfeo.domain.intent import MetaKind
from orfeo.domain.language import Language

AT = datetime(2026, 11, 18, 9, 30, tzinfo=UTC)


def test_a_ran_entry_keeps_everything_it_was_given() -> None:
    entry = HistoryEntry(
        at=AT,
        text="mueve esto al workspace 3",
        outcome=Outcome.RAN,
        intent_id="window_move_ws",
        language=Language.ES,
        slots={"ws": 3},
        argv=("hyprctl", "dispatch", "movetoworkspace", "3"),
    )
    assert (entry.intent_id, entry.slots, entry.detail) == ("window_move_ws", {"ws": 3}, None)


def test_a_no_match_entry_needs_only_time_and_text() -> None:
    entry = HistoryEntry(at=AT, text="abre la puerta", outcome=Outcome.NO_MATCH)
    assert (entry.intent_id, entry.argv, entry.slots) == (None, None, {})


@pytest.mark.parametrize(
    "at",
    [
        datetime(2026, 11, 18, 9, 30),
        datetime(2026, 11, 18, 9, 30, tzinfo=timezone(timedelta(hours=1))),
    ],
)
def test_time_must_be_timezone_aware_utc(at: datetime) -> None:
    with pytest.raises(HistoryEntryError, match="not timezone-aware UTC"):
        HistoryEntry(at=at, text="x", outcome=Outcome.NO_MATCH)


def test_no_match_cannot_name_an_intent() -> None:
    with pytest.raises(HistoryEntryError, match="no_match entry cannot name"):
        HistoryEntry(at=AT, text="x", outcome=Outcome.NO_MATCH, intent_id="lock")


@pytest.mark.parametrize("outcome", [Outcome.RAN, Outcome.REFUSED, Outcome.FAILED])
def test_every_other_outcome_names_its_intent(outcome: Outcome) -> None:
    with pytest.raises(HistoryEntryError, match=f"a {outcome} entry must name its intent"):
        HistoryEntry(at=AT, text="x", outcome=outcome)


def test_every_problem_is_reported() -> None:
    with pytest.raises(HistoryEntryError) as caught:
        HistoryEntry(at=datetime(2026, 1, 1), text="x", outcome=Outcome.RAN)
    assert "UTC" in str(caught.value)
    assert "must name its intent" in str(caught.value)


def routed(text: str, outcome: Outcome = Outcome.RAN, meta: MetaKind | None = None) -> HistoryEntry:
    return HistoryEntry(at=AT, text=text, outcome=outcome, intent_id="x", meta=meta)


UNMATCHED = HistoryEntry(at=AT, text="bla", outcome=Outcome.NO_MATCH)


def test_repeat_takes_the_last_command_past_repeats_and_stray_speech() -> None:
    newest_first = [
        routed("otra vez", meta=MetaKind.REPEAT),
        UNMATCHED,
        routed("bueno"),
        routed("viejo"),
    ]
    assert to_repeat(newest_first) == routed("bueno")
    assert to_repeat([UNMATCHED, routed("otra vez", Outcome.FAILED, MetaKind.REPEAT)]) is None
    assert to_repeat([]) is None


# Before D-203's amendment "otra vez" reached past these to the newest action that ran,
# however old, and re-ran something the user had not just asked for.
@pytest.mark.parametrize(
    ("last", "why"),
    [
        (routed("falló", Outcome.FAILED), Unrepeatable.NOT_RUN),
        (routed("r", Outcome.REFUSED), Unrepeatable.NOT_RUN),
        (routed("reinicia", Outcome.PENDING), Unrepeatable.NOT_RUN),
        (routed("¿qué tengo pendiente?", meta=MetaKind.TODO_LIST), Unrepeatable.ABOUT_ORFEO),
        (routed("¿y qué dice ese?", meta=MetaKind.FOCUS_READ), Unrepeatable.ABOUT_ORFEO),
    ],
)
def test_a_last_command_that_cannot_be_repeated_is_never_reached_past(
    last: HistoryEntry, why: Unrepeatable
) -> None:
    newest_first = [routed("otra vez", meta=MetaKind.REPEAT), UNMATCHED, last, routed("bueno")]
    assert to_repeat(newest_first) == NotRepeatable(last, why)


def test_the_same_words_said_twice_are_two_commands() -> None:
    failed = routed("sube el volumen", Outcome.FAILED)
    newest_first = [failed, routed("sube el volumen")]
    assert to_repeat(newest_first) == NotRepeatable(failed, Unrepeatable.NOT_RUN)


REBOOT = HistoryEntry(
    at=AT,
    text="reinicia",
    outcome=Outcome.PENDING,
    intent_id="reboot",
    slots={"in": 5},
    detail="awaiting confirmation",
)


def answer(text: str, meta: MetaKind, detail: str) -> HistoryEntry:
    return HistoryEntry(
        at=AT,
        text=text,
        outcome=Outcome.RAN,
        intent_id=meta.value,
        meta=meta,
        argv=("systemctl", "reboot"),
        detail=detail,
    )


def test_a_confirmation_stands_for_the_held_action_it_ran() -> None:
    newest_first = [answer("sí", MetaKind.CONFIRM, "confirmed reboot"), REBOOT, routed("bueno")]
    assert to_repeat(newest_first) == replace(
        REBOOT, outcome=Outcome.RAN, argv=("systemctl", "reboot"), detail="confirmed reboot"
    )


def test_a_confirmed_repeat_stands_for_what_it_repeated() -> None:
    confirmed = answer("sí", MetaKind.CONFIRM, "confirmed reboot")
    held_again = replace(
        routed("otra vez", Outcome.PENDING, MetaKind.REPEAT),
        detail="repeat of reboot; awaiting confirmation",
    )
    again = to_repeat([confirmed, held_again, confirmed, REBOOT])
    assert isinstance(again, HistoryEntry)
    assert (again.intent_id, dict(again.slots), again.outcome) == ("reboot", {"in": 5}, "ran")


def test_again_after_an_undo_does_the_action_it_undid_again() -> None:
    moved = replace(routed("mueve al 2"), intent_id="window_move_ws")
    undone = answer("deshaz", MetaKind.UNDO, "undo of window_move_ws")
    assert to_repeat([undone, UNMATCHED, moved]) == moved
    other = answer("deshaz", MetaKind.UNDO, "undo of app_open")
    assert to_repeat([other, moved]) == NotRepeatable(other, Unrepeatable.ABOUT_ORFEO)


def test_a_confirmed_action_on_a_held_item_is_repeated_on_that_item() -> None:
    trash = replace(REBOOT, intent_id="mail_trash", slots={"thread": "t-81c2"})
    confirmed = answer("confirmo", MetaKind.CONFIRM, f"{VIA_FOCUS}; confirmed mail_trash")
    again = to_repeat([confirmed, trash])
    assert isinstance(again, HistoryEntry)
    assert (again.intent_id, dict(again.slots)) == ("mail_trash", {"thread": "t-81c2"})
    assert was_held(again)


def test_a_confirmation_of_nothing_held_is_about_orfeo() -> None:
    allowed = answer("sí", MetaKind.CONFIRM, "allowed Bash of session 1")
    assert to_repeat([allowed, routed("bueno")]) == NotRepeatable(allowed, Unrepeatable.ABOUT_ORFEO)


@pytest.mark.parametrize(
    "cancel",
    [
        answer("no", MetaKind.CANCEL, "cancelled reboot"),
        HistoryEntry(
            at=AT,
            text="bla",
            outcome=Outcome.NO_MATCH,
            detail="cancelled pending reboot; ran nothing",
        ),
        replace(
            routed("otra vez", Outcome.REFUSED, MetaKind.REPEAT),
            detail="cancelled pending reboot; ran nothing",
        ),
    ],
)
def test_a_cancelled_action_is_not_repeated(cancel: HistoryEntry) -> None:
    newest_first = [cancel, REBOOT, routed("bueno")]
    assert to_repeat(newest_first) == NotRepeatable(cancel, Unrepeatable.CANCELLED)


def test_misroute_takes_the_newest_routed_entry_whatever_its_outcome() -> None:
    newest_first = [
        routed("eso no", meta=MetaKind.MISROUTE),
        UNMATCHED,
        routed("r", Outcome.REFUSED),
    ]
    assert to_misroute(newest_first) == routed("r", Outcome.REFUSED)
    assert to_misroute([UNMATCHED, routed("ayuda", meta=MetaKind.HELP)]) is None


def test_a_no_match_entry_cannot_be_meta() -> None:
    with pytest.raises(HistoryEntryError, match="cannot be a meta intent"):
        HistoryEntry(at=AT, text="x", outcome=Outcome.NO_MATCH, meta=MetaKind.HELP)


def test_a_misroute_quotes_a_routed_non_meta_entry() -> None:
    assert Misroute(at=AT, entry=routed("abre firefox")).entry.text == "abre firefox"


@pytest.mark.parametrize(
    ("at", "entry", "problem"),
    [
        (AT.replace(tzinfo=None), routed("x"), "not timezone-aware UTC"),
        (AT, UNMATCHED, "only an utterance that matched an intent"),
        (AT, routed("otra vez", meta=MetaKind.REPEAT), "not a routing example"),
    ],
)
def test_a_misroute_rejects_what_is_not_a_routing_example(
    at: datetime, entry: HistoryEntry, problem: str
) -> None:
    with pytest.raises(HistoryEntryError, match=problem):
        Misroute(at=at, entry=entry)


def test_a_no_match_entry_was_resolved_by_no_layer() -> None:
    with pytest.raises(HistoryEntryError, match="a no_match entry was resolved by no layer"):
        _ = HistoryEntry(at=AT, text="x", outcome=Outcome.NO_MATCH, layer=Layer.LLM)


def test_a_pick_labels_the_chosen_reading_against_the_rejected_one() -> None:
    pick = Pick(at=AT, chosen=routed("bájalo"), rejected="volume_step")
    assert (pick.chosen.intent_id, pick.rejected) == ("x", "volume_step")


def test_a_pick_reports_every_problem() -> None:
    with pytest.raises(HistoryEntryError) as raised:
        Pick(at=AT.replace(tzinfo=None), chosen=UNMATCHED, rejected="x")
    assert "not timezone-aware UTC" in str(raised.value)
    assert "a pick names the intent chosen" in str(raised.value)


def test_a_pick_cannot_choose_what_it_rejects() -> None:
    with pytest.raises(HistoryEntryError, match="x cannot be both chosen and rejected"):
        Pick(at=AT, chosen=routed("bájalo"), rejected="x")


def step(text: str) -> HistoryEntry:
    """A step of the agent's plan (D-116), recorded under the plan's request."""
    return HistoryEntry(at=AT, text=text, outcome=Outcome.RAN, intent_id="play", layer=Layer.AGENT)


def test_eso_no_after_a_plan_labels_the_act_utterance_not_its_steps() -> None:
    act = routed("pon música y sube el volumen", meta=MetaKind.ACT)
    newest_first = [step("pon música y sube el volumen"), act, routed("viejo")]
    assert to_misroute(newest_first) == act
    assert Misroute(at=AT, entry=act).entry == act


def test_a_step_of_a_plan_is_no_routing_example() -> None:
    with pytest.raises(HistoryEntryError, match="a step of the agent's plan is not a routing"):
        _ = Misroute(at=AT, entry=step("x"))


def test_otra_vez_after_a_plan_repeats_its_last_step() -> None:
    newest_first = [routed("haz dos cosas", meta=MetaKind.ACT), step("haz dos cosas")]
    assert to_repeat(newest_first) == step("haz dos cosas")


def test_otra_vez_after_a_plan_never_reaches_past_its_steps() -> None:
    failed = replace(step("haz dos cosas"), outcome=Outcome.FAILED)
    act = routed("haz dos cosas", Outcome.FAILED, MetaKind.ACT)
    newest_first = [act, failed, routed("bueno")]
    assert to_repeat(newest_first) == NotRepeatable(act, Unrepeatable.NOT_RUN)


def test_a_confirmed_plan_step_is_its_last_step() -> None:
    confirmed = answer("confirmo", MetaKind.CONFIRM, "confirmed act; plan of 1 step; done")
    held = routed("haz dos cosas", Outcome.PENDING, MetaKind.ACT)
    newest_first = [confirmed, step("haz dos cosas"), held, step("haz dos cosas")]
    assert to_repeat(newest_first) == step("haz dos cosas")


def test_only_a_plan_s_entry_takes_the_steps_before_it() -> None:
    helped = routed("ayuda", meta=MetaKind.HELP)
    assert to_repeat([helped, step("x")]) == NotRepeatable(helped, Unrepeatable.ABOUT_ORFEO)


@pytest.mark.parametrize(
    ("detail", "held"),
    [
        (VIA_FOCUS, True),
        (f"{VIA_OFFER}; answered", True),
        (f"{VIA_PICK}; ran", False),
        ("answered", False),
        (None, False),
    ],
)
def test_an_entry_acted_on_a_held_item_through_the_focus_or_an_offer(
    detail: str | None, held: bool
) -> None:
    entry = HistoryEntry(at=AT, text="x", outcome=Outcome.RAN, intent_id="mail_read", detail=detail)
    assert was_held(entry) is held
