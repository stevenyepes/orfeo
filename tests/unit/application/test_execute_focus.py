"""The focus item (D-193): the one item a listing listed, or the item last acted on,
which "léeme ese correo" acts on without naming it, said back first, for five minutes
renewed each time it is acted on."""

from dataclasses import replace
from datetime import timedelta

import pytest

from orfeo.application.execute import Acted, Answered, Asked, Executor, Failed, Ran
from orfeo.application.ports import Failure, PlanDone, PlanStep, Reply
from orfeo.domain.agent import PlanEnd
from orfeo.domain.catalog import Layer, Match
from orfeo.domain.focus import FOCUS_ITEM_WINDOW
from orfeo.domain.history import VIA_FOCUS, HistoryEntry, Outcome
from orfeo.domain.intent import Handler, Intent, Risk
from orfeo.domain.items import Item
from orfeo.domain.language import Language
from orfeo.domain.listing import Listed, Listing, Section
from orfeo.domain.providers import Trust
from orfeo.domain.session import Session
from orfeo.domain.slots import RefSlot
from tests.factories import THREAD_KIND, make_focus_item, make_item, make_reader
from tests.fakes import (
    START,
    ManualClock,
    MemoryHistory,
    ScriptedHandler,
    ScriptedNotifier,
    ScriptedRunner,
)
from tests.unit.application.test_execute import REPEAT, executor, heard
from tests.unit.application.test_execute_act import ACT, CONFIRM, PlanWatch, ScriptedPlanner

EXAMPLES = {Language.ES: ("lista los correos",), Language.EN: ("list the mail",)}
INBOX = Intent(id="mail_inbox", risk=Risk.GREEN, action=Handler("mail:inbox"), examples=EXAMPLES)
READ = make_reader()
ARCHIVE = make_reader("mail_archive", risk=Risk.YELLOW)
TRASH = make_reader("mail_trash", risk=Risk.RED)
LABEL = Intent(
    id="mail_label",
    risk=Risk.GREEN,
    action=Handler("mail:label"),
    slots={"threads": RefSlot(name="threads", kind=THREAD_KIND, multiple=True, maximum=3)},
    examples=EXAMPLES,
)
FEATURE = make_reader("demeteo_feature", kind="demeteo.feature@demeteo")
ITEM = make_item("t-81c2", "Factura de marzo")
OTHER = make_item("t-90aa", "Reunión del lunes")
TABLE = {
    "lista los correos": heard(INBOX),
    "léeme ese correo": heard(READ),
    "archiva ese correo": heard(ARCHIVE),
    "borra ese correo": heard(TRASH),
    "cómo va esa feature": heard(FEATURE),
    "confirmo": heard(CONFIRM),
    "etiqueta los dos": Match(LABEL, {"threads": ("t-81c2", "t-90aa")}, "es"),
    "archiva la reunión": heard(ACT),
    "otra vez": heard(REPEAT),
    "again": heard(REPEAT, "en"),
}


def mail(
    *handlers: tuple[str, ScriptedHandler],
    notifier: ScriptedNotifier | None = None,
    runner: ScriptedRunner | None = None,
    history: MemoryHistory | None = None,
    clock: ManualClock | None = None,
    reaches: dict[str, Trust] | None = None,
) -> Executor:
    built = executor(
        TABLE,
        notifier=notifier or ScriptedNotifier(None, None),
        runner=runner,
        history=history,
        handlers=dict(handlers),
    )
    return replace(
        built,
        clock=clock or ManualClock(),
        confirms=True,
        reaches=reaches or {},
    )


def focused_on(item: Item = ITEM, trust: Trust | None = None) -> Session:
    return Session().focused_on(make_focus_item(item, at=START, trust=trust))


def test_a_listing_of_one_focuses_it_and_ese_correo_reads_it_said_back() -> None:
    reading = ScriptedHandler(Reply("Ana: ¿firmas el contrato?"))
    notifier, history = ScriptedNotifier(None, None), MemoryHistory()
    orfeo = mail(
        ("mail:inbox", ScriptedHandler(Reply("1 correo", items=(ITEM,)))),
        ("mail:read", reading),
        notifier=notifier,
        history=history,
    )
    listed = orfeo.run("lista los correos")
    assert listed.session.focus_item == make_focus_item(ITEM, at=START)
    read = orfeo.run("léeme ese correo", listed.session)
    done = read.execution
    assert isinstance(done, Answered)
    assert done.answer == "«Factura de marzo». Ana: ¿firmas el contrato?"
    assert (done.on, done.reached) == (ITEM, VIA_FOCUS)
    assert [found.slots for found in reading.calls] == [{"thread": "t-81c2"}]
    assert notifier.calls[-1] == (
        "léeme ese correo",
        "«Factura de marzo». Ana: ¿firmas el contrato?",
    )
    entry = history.entries[-1]
    assert (entry.intent_id, dict(entry.slots)) == ("mail_read", {"thread": "t-81c2"})
    assert (entry.detail or "").startswith(VIA_FOCUS)


def test_a_listing_of_several_or_none_leaves_the_focus() -> None:
    orfeo = mail(
        ("mail:inbox", ScriptedHandler(Reply("2", items=(ITEM, OTHER)), Reply("0"))),
    )
    session = focused_on(OTHER)
    assert orfeo.run("lista los correos", session).session.focus_item == session.focus_item
    assert orfeo.run("lista los correos", session).session.focus_item == session.focus_item


def test_a_private_listing_of_one_focuses_nothing() -> None:
    private = Reply("1 correo", toast="1", items=(ITEM,))
    orfeo = mail(("mail:inbox", ScriptedHandler(private)))
    assert orfeo.run("lista los correos").session.focus_item is None


def test_acting_on_the_focus_item_renews_it() -> None:
    clock = ManualClock()
    orfeo = mail(("mail:read", ScriptedHandler(Reply("a"), Reply("b"))), clock=clock)
    clock.advance(240)
    first = orfeo.run("léeme ese correo", focused_on())
    clock.advance(240)
    second = orfeo.run("léeme ese correo", first.session)
    assert isinstance(second.execution, Answered)
    assert second.session.focus_item == make_focus_item(ITEM, at=START + timedelta(minutes=8))


def test_with_nothing_in_focus_it_fails_saying_why() -> None:
    clock = ManualClock()
    orfeo = mail(clock=clock)
    clock.advance(FOCUS_ITEM_WINDOW.total_seconds())
    for session in (Session(), focused_on()):
        done = orfeo.run("léeme ese correo", session).execution
        assert isinstance(done, Failed)
        assert str(done.failure) == (
            "mail_read acts on the mail.thread last read or picked, and none was in the"
            + " last 5 minutes"
        )


def test_an_item_of_another_kind_or_plugin_is_never_acted_on() -> None:
    orfeo = mail()
    done = orfeo.run("cómo va esa feature", focused_on()).execution
    assert isinstance(done, Failed)
    assert str(done.failure) == "demeteo_feature acts on a demeteo.feature, not a mail.thread"
    gmail = make_item("t-1", "Factura", kind="mail.thread@gmail")
    refused = orfeo.run("léeme ese correo", focused_on(gmail))
    assert isinstance(refused.execution, Failed)
    assert str(refused.execution.failure) == (
        "mail_read acts on a mail.thread mailspring listed, not one gmail did"
    )
    assert refused.session.focus_item == focused_on(gmail).focus_item


@pytest.mark.parametrize(
    ("said", "intent_id"),
    [("archiva ese correo", "mail_archive"), ("léeme ese correo", "mail_read")],
)
def test_a_green_or_yellow_action_on_it_names_it_in_the_toast(said: str, intent_id: str) -> None:
    notifier, runner = ScriptedNotifier(None), ScriptedRunner(None)
    acting = ScriptedHandler(("mail", "act", "t-81c2"))
    orfeo = mail(("mail:read", acting), notifier=notifier, runner=runner)
    done = orfeo.run(said, focused_on()).execution
    assert isinstance(done, Ran)
    assert done.on == ITEM
    assert runner.calls == [("mail", "act", "t-81c2")]
    assert notifier.calls == [("Orfeo", f"«Factura de marzo». Ran {intent_id}")]


def test_a_red_action_on_it_is_held_naming_it_and_runs_once_confirmed() -> None:
    notifier, runner, history = ScriptedNotifier(None, None), ScriptedRunner(None), MemoryHistory()
    trashing = ScriptedHandler(("mail", "trash", "t-81c2"))
    orfeo = mail(("mail:read", trashing), notifier=notifier, runner=runner, history=history)
    held = orfeo.run("borra ese correo", focused_on())
    asked = held.execution
    assert isinstance(asked, Asked)
    assert asked.picked == "thread «Factura de marzo»"
    assert runner.calls == []
    _, question = notifier.calls[0]
    assert "thread «Factura de marzo»" in question
    confirmed = orfeo.run("confirmo", held.session)
    done = confirmed.execution
    assert isinstance(done, Ran)
    assert (done.on, done.reached) == (ITEM, VIA_FOCUS)
    assert runner.calls == [("mail", "trash", "t-81c2")]
    assert (history.entries[-1].detail or "").startswith(f"{VIA_FOCUS}; confirmed mail_trash")
    assert confirmed.session.focus_item is not None


def test_the_trust_is_the_farthest_of_the_match_s_and_the_listing_s() -> None:
    orfeo = mail(("mail:read", ScriptedHandler(Reply("a"))))
    done = orfeo.run("léeme ese correo", focused_on(trust=Trust.LAN))
    answered = done.execution
    assert isinstance(answered, Answered)
    assert answered.trust is Trust.LAN
    assert answered.match.trust is Trust.LAN
    assert done.session.focus_item == make_focus_item(ITEM, at=START, trust=Trust.LAN)


def test_a_failure_on_it_leaves_the_focus_and_a_pick_of_several_clears_it() -> None:
    orfeo = mail(
        ("mail:read", ScriptedHandler(Failure("gone"))),
        ("mail:label", ScriptedHandler(("mail", "label", "t-81c2", "t-90aa"))),
        runner=ScriptedRunner(None),
    )
    failed = orfeo.run("léeme ese correo", focused_on())
    assert isinstance(failed.execution, Failed)
    assert failed.execution.on == ITEM
    assert failed.session.focus_item == focused_on().focus_item
    labelled = orfeo.run("etiqueta los dos", failed.session)
    assert isinstance(labelled.execution, Ran)
    assert labelled.session.focus_item is None


def test_a_confirmed_plan_pick_focuses_the_item_picked() -> None:
    step = Match(ARCHIVE, {"thread": "t-90aa"}, "es", Layer.AGENT, Trust.CLOUD)
    planner = ScriptedPlanner(
        PlanStep(Match(INBOX, {}, "es", Layer.AGENT)),
        PlanStep(step, Trust.CLOUD, picked=("thread",)),
        PlanDone(""),
    )
    orfeo = replace(
        mail(
            ("mail:inbox", ScriptedHandler(Reply("2", items=(ITEM, OTHER)))),
            ("mail:read", ScriptedHandler(("mail", "archive", "t-90aa"))),
            notifier=ScriptedNotifier(None, None, None, None),
            runner=ScriptedRunner(None),
            reaches={"mail:inbox": Trust.CLOUD},
        ),
        planner=planner,
        plans=PlanWatch(),
    )
    held = orfeo.run("archiva la reunión")
    assert held.session.focus_item is None
    confirmed = orfeo.run("confirmo", held.session)
    acted = confirmed.execution
    assert isinstance(acted, Acted)
    assert acted.end is PlanEnd.DONE
    assert confirmed.session.focus_item == make_focus_item(OTHER, at=START, trust=Trust.CLOUD)


def test_a_slot_said_is_never_taken_from_the_focus() -> None:
    reading = ScriptedHandler(Reply("b"))
    orfeo = mail(("mail:read", reading))
    table = {"léeme la reunión": Match(READ, {"thread": "t-90aa"}, "es")}
    orfeo = replace(orfeo, matcher=executor(table).matcher)
    done = orfeo.run("léeme la reunión", focused_on()).execution
    assert isinstance(done, Answered)
    assert (done.answer, done.on, done.reached) == ("b", None, None)
    assert [found.slots for found in reading.calls] == [{"thread": "t-90aa"}]


# --- "otra vez" on the item it acted on (D-203) ----------------------------------------


def test_again_reads_the_same_item_while_it_is_still_in_focus() -> None:
    reading = ScriptedHandler(Reply("Ana: ¿firmas?"), Reply("Ana: ¿firmas?"))
    orfeo = mail(("mail:read", reading))
    read = orfeo.run("léeme ese correo", focused_on())
    again = orfeo.run("otra vez", read.session)
    done = again.execution
    assert isinstance(done, Answered)
    assert done.answer == "«Factura de marzo». Ana: ¿firmas?"
    assert (done.on, done.reached) == (ITEM, VIA_FOCUS)
    assert [found.slots for found in reading.calls] == [{"thread": "t-81c2"}] * 2


def listing_of(*items: Item) -> Listing:
    return Listing(
        listing="mail_inbox",
        items=tuple(Listed(n, item, Section.ALL) for n, item in enumerate(items, start=1)),
        count=len(items),
        language=Language.ES,
        made=START,
        seen=START,
        trust=Trust.LAN,
    )


def test_again_finds_its_item_by_identity_in_the_open_listing_not_by_its_number() -> None:
    reading = ScriptedHandler(Reply("a"), Reply("b"))
    orfeo = mail(("mail:read", reading))
    read = orfeo.run("léeme ese correo", focused_on())
    moved = read.session.listed(listing_of(OTHER, ITEM)).focused_on(
        make_focus_item(OTHER, at=START)
    )
    again = orfeo.run("otra vez", moved)
    done = again.execution
    assert isinstance(done, Answered)
    assert done.on == ITEM
    assert done.trust is Trust.LAN
    assert [found.slots for found in reading.calls] == [{"thread": "t-81c2"}] * 2


@pytest.mark.parametrize(
    ("said", "shown"),
    [
        (
            "otra vez",
            "No lo repito: aquello sobre lo que actuó ya no está en la lista ni es lo último"
            + " que leíste o elegiste. Elígelo otra vez.",
        ),
        (
            "again",
            "Not repeated: what it acted on is no longer listed, nor the last thing you read"
            + " or picked. Pick it again.",
        ),
    ],
)
def test_again_on_an_item_no_longer_held_runs_nothing_and_says_why(said: str, shown: str) -> None:
    reading = ScriptedHandler(Reply("a"))
    history = MemoryHistory()
    orfeo = mail(("mail:read", reading), history=history)
    read = orfeo.run("léeme ese correo", focused_on())
    moved = read.session.listed(listing_of(OTHER)).focused_on(make_focus_item(OTHER, at=START))
    again = orfeo.run(said, moved).execution
    assert isinstance(again, Failed)
    assert again.shown == shown
    assert again.told == str(again.failure)
    assert str(again.failure) == (
        "cannot repeat mail_read: the mail.thread it acted on is no longer in focus or listed"
    )
    assert len(reading.calls) == 1
    assert history.entries[-1].detail == str(again.failure)


def test_again_on_a_red_action_on_a_held_item_is_held_for_confirmation() -> None:
    trashed = HistoryEntry(
        at=START - timedelta(minutes=1),
        text="borra ese correo",
        outcome=Outcome.RAN,
        intent_id="mail_trash",
        language=Language.ES,
        slots={"thread": "t-81c2"},
        detail=f"{VIA_FOCUS}; confirmed mail_trash",
    )
    notifier, runner = ScriptedNotifier(None, None), ScriptedRunner(None)
    trashing = ScriptedHandler(("mail", "trash", "t-81c2"))
    orfeo = mail(
        ("mail:read", trashing), notifier=notifier, runner=runner, history=MemoryHistory(trashed)
    )
    held = orfeo.run("otra vez", focused_on())
    asked = held.execution
    assert isinstance(asked, Asked)
    assert asked.picked == "thread «Factura de marzo»"
    assert runner.calls == []
    done = orfeo.run("confirmo", held.session).execution
    assert isinstance(done, Ran)
    assert runner.calls == [("mail", "trash", "t-81c2")]


def test_again_after_confirming_a_red_action_on_the_focus_item_holds_it_again() -> None:
    notifier, runner = ScriptedNotifier(*(None,) * 4), ScriptedRunner(None, None)
    trashing = ScriptedHandler(*(("mail", "trash", "t-81c2"),) * 2)
    orfeo = mail(("mail:read", trashing), notifier=notifier, runner=runner)
    held = orfeo.run("borra ese correo", focused_on())
    confirmed = orfeo.run("confirmo", held.session)
    again = orfeo.run("otra vez", confirmed.session)
    asked = again.execution
    assert isinstance(asked, Asked)
    assert asked.picked == "thread «Factura de marzo»"
    assert runner.calls == [("mail", "trash", "t-81c2")]
    assert isinstance(orfeo.run("confirmo", again.session).execution, Ran)
    assert runner.calls == [("mail", "trash", "t-81c2")] * 2
