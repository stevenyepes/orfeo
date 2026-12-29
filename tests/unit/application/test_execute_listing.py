"""Lists you can act on (D-201): a listing numbers its items with the actions on each,
the session keeps it five minutes, and "la dos ábrela", or the button that sends it,
carries out that action on that item; the log keeps no label, id or words."""

from dataclasses import replace

from orfeo.application.execute import Answered, Executor, Failed, Handled
from orfeo.application.ports import Reply
from orfeo.domain.history import VIA_OFFER
from orfeo.domain.intent import Intent
from orfeo.domain.items import Item, Need, Role
from orfeo.domain.listing import LISTING_WINDOW, Section
from orfeo.domain.offers import Taken, Via
from orfeo.domain.providers import Trust
from orfeo.domain.session import Session
from tests.factories import ITEM_ACT
from tests.fakes import (
    START,
    FakeOfferLog,
    ManualClock,
    MemoryHistory,
    ScriptedHandler,
    ScriptedNotifier,
)
from tests.unit.application.test_execute import executor, heard
from tests.unit.application.test_execute_offers import CHOOSE, INBOX, LISTING, READ

THREAD = "mail.thread@mailspring"
ITEMS = (
    Item("t1", "Boletín", THREAD, need=Need.NONE),
    Item("t2", "Contrato", THREAD, need=Need.RESPOND, glance="Ana: ¿firmas?"),
)
LISTED = Reply("2 correos sin leer", items=ITEMS)


def mailing(
    *,
    reading: ScriptedHandler | None = None,
    log: FakeOfferLog | None = None,
    history: MemoryHistory | None = None,
    catalog: tuple[Intent, ...] = (INBOX, READ, CHOOSE, ITEM_ACT),
    clock: ManualClock | None = None,
) -> Executor:
    table = {
        LISTING: heard(INBOX),
        "la uno": heard(CHOOSE, option="1"),
        "la uno ábrela": heard(ITEM_ACT, number="1", act="read"),
        "la dos ábrela": heard(ITEM_ACT, number="2", act="read"),
        "la tres ábrela": heard(ITEM_ACT, number="3", act="read"),
        "la uno hecha": heard(ITEM_ACT, number="1", act="done"),
    }
    if ITEM_ACT not in catalog:
        table = {said: found for said, found in table.items() if found.intent is not ITEM_ACT}
    built = executor(
        table,
        catalog=catalog,
        notifier=ScriptedNotifier(None, None, None),
        history=history,
        handlers={
            "mail:inbox": ScriptedHandler(LISTED, LISTED),
            "mail:read": reading or ScriptedHandler(),
        },
    )
    return replace(
        built,
        offer_log=log or FakeOfferLog(offers=True, counts={}),
        confirms=True,
        reaches={"mail:inbox": Trust.LAN},
        clock=clock or ManualClock(),
    )


def test_a_listing_numbers_its_items_down_their_sections_with_the_phrase_for_each() -> None:
    report = mailing().run(LISTING)
    answered = report.execution
    assert isinstance(answered, Answered)
    listing = answered.listing
    assert listing is not None
    assert [(one.n, one.item.id, one.section) for one in listing.items] == [
        (1, "t2", Section.ASKS),
        (2, "t1", Section.NOTICE),
    ]
    first, second = listing.items
    [action] = first.actions
    assert (action.role, action.intent, action.take, action.suggested) == (
        Role.READ,
        "mail_read",
        "la uno ábrela",
        True,
    )
    assert [(a.take, a.suggested) for a in second.actions] == [("la dos ábrela", False)]
    assert listing.trust is Trust.LAN
    held = report.session.listing
    assert held is not None
    assert held.id == 1
    assert replace(held, id=0) == listing


def test_a_newer_listing_replaces_the_last_and_is_numbered_after_it() -> None:
    orfeo = mailing()
    first = orfeo.run(LISTING)
    second = orfeo.run(LISTING, first.session)
    held = second.session.listing
    assert held is not None
    assert held.id == 2


def test_without_the_item_act_intent_a_listing_offers_no_action() -> None:
    report = mailing(catalog=(INBOX, READ, CHOOSE)).run(LISTING)
    answered = report.execution
    assert isinstance(answered, Answered)
    assert answered.listing is not None
    assert all(not one.actions for one in answered.listing.items)


def test_the_listing_line_logs_each_item_with_no_label_or_id() -> None:
    log = FakeOfferLog(offers=True, counts={})
    _ = mailing(log=log).run(LISTING)
    [made] = log.made
    assert [(i.kind, i.need, i.section, i.roles, i.suggested) for i in made.items] == [
        (THREAD, Need.RESPOND, "asks", (Role.READ,), Role.READ),
        (THREAD, Need.NONE, "notice", (Role.READ,), None),
    ]
    assert "Contrato" not in repr(made)
    assert "t2" not in repr(made)
    assert "firmas" not in repr(made)


def test_a_number_and_a_role_carry_out_that_action_on_that_item_and_log_it() -> None:
    log = FakeOfferLog(offers=True, takes=True, counts={})
    reading = ScriptedHandler(Reply("Ana: ¿firmas el contrato?"))
    history, clock = MemoryHistory(), ManualClock()
    orfeo = mailing(reading=reading, log=log, history=history, clock=clock)
    listed = orfeo.run(LISTING)
    listing = listed.session.listing
    assert listing is not None
    clock.advance(4 * 60)
    later = clock.now()
    taken = orfeo.run("la uno ábrela", listed.session)
    done = taken.execution
    assert isinstance(done, Answered)
    assert [call.slots for call in reading.calls] == [{"thread": "t2"}]
    assert reading.calls[0].trust is Trust.LAN
    assert done.on == ITEMS[1]
    assert done.reached == VIA_OFFER
    assert done.spoken == "«Contrato». Ana: ¿firmas el contrato?"
    assert log.took == [
        Taken(
            at=later,
            offered_at=listing.made,
            offer=None,
            via=Via.VOICE,
            role=Role.READ,
            kind=THREAD,
            position=1,
            suggested=True,
        )
    ]
    renewed = taken.session.listing
    assert renewed is not None
    assert renewed.seen == later
    assert renewed.id == listing.id
    assert history.entries[-1].intent_id == "mail_read"
    focus = taken.session.focus_item
    assert focus is not None
    assert focus.item == ITEMS[1]


def test_an_action_not_suggested_is_logged_so_and_a_button_as_pressed() -> None:
    log = FakeOfferLog(offers=True, takes=True, counts={})
    orfeo = mailing(reading=ScriptedHandler(Reply("Boletín de noviembre")), log=log)
    listed = orfeo.run(LISTING)
    _ = replace(orfeo, button=True).run("la dos ábrela", listed.session)
    [took] = log.took
    assert (took.position, took.suggested, took.via, took.offer) == (2, False, Via.BUTTON, None)


def test_an_item_past_the_listing_fails_saying_so() -> None:
    orfeo = mailing()
    listed = orfeo.run(LISTING)
    report = orfeo.run("la tres ábrela", listed.session)
    assert isinstance(report.execution, Failed)
    assert report.execution.told == "the list has no item 3"
    assert report.execution.shown == "La lista solo tiene 2."


def test_a_role_the_listing_offered_none_of_fails_saying_so() -> None:
    orfeo = mailing()
    listed = orfeo.run(LISTING)
    report = orfeo.run("la uno hecha", listed.session)
    assert isinstance(report.execution, Failed)
    assert report.execution.told == "nothing does done on item 1"
    assert report.execution.shown == "Eso no se puede hacer con este elemento."


def test_a_listing_past_its_window_is_no_longer_acted_on() -> None:
    orfeo = mailing()
    listed = orfeo.run(LISTING)
    held = listed.session.listing
    assert held is not None
    old = replace(held, seen=START - LISTING_WINDOW)
    report = orfeo.run("la uno ábrela", replace(listed.session, listing=old))
    assert isinstance(report.execution, Failed)
    assert report.execution.told == "no list was shown in the last 5 minutes"


def test_a_button_acts_on_the_listing_it_was_built_from_past_its_window_and_renews_it() -> None:
    log = FakeOfferLog(offers=True, takes=True, counts={})
    clock = ManualClock()
    orfeo = mailing(reading=ScriptedHandler(Reply("Boletín de noviembre")), log=log, clock=clock)
    listed = orfeo.run(LISTING)
    held = listed.session.listing
    assert held is not None
    clock.advance(LISTING_WINDOW.total_seconds())
    pressed = replace(orfeo, button=True, shown=held.id)
    report = pressed.run("la dos ábrela", listed.session)
    assert isinstance(report.execution, Answered)
    assert report.execution.on == ITEMS[0]
    assert [(took.position, took.via) for took in log.took] == [(2, Via.BUTTON)]
    assert report.session.open_listing(clock.now()) is not None
    picked = pressed.run("la uno", listed.session)
    assert isinstance(picked.execution, Handled)
    assert picked.execution.on == ITEMS[1]
    assert picked.session.open_listing(clock.now()) is not None


def test_a_button_built_from_a_listing_since_replaced_fails_saying_so() -> None:
    orfeo = mailing()
    first = orfeo.run(LISTING)
    second = orfeo.run(LISTING, first.session)
    pressed = replace(orfeo, button=True, shown=1)
    for said in ("la uno ábrela", "la uno"):
        report = pressed.run(said, second.session)
        assert isinstance(report.execution, Failed)
        assert report.execution.told == "list 1 was replaced by a newer one"
        assert report.execution.shown == "Esa lista ya cambió: usa la nueva."


def test_with_no_listing_a_number_and_a_role_fail_saying_so() -> None:
    report = mailing().run("la uno ábrela", Session())
    assert isinstance(report.execution, Failed)
    assert report.execution.told == "no list was shown in the last 5 minutes"
