"""Offers after a listing (D-194): made from the intents declared for its items' kind,
shown in the listing's toast, taken by their item's number and verb (D-201), by voice
or button, and logged without a label, an id or the words said."""

from dataclasses import replace

from orfeo.application.execute import Answered, Executor, Failed, Ran
from orfeo.application.ports import Reply
from orfeo.domain.history import VIA_OFFER
from orfeo.domain.intent import Handler, Intent, MetaKind, Risk
from orfeo.domain.items import Item, Need, Role
from orfeo.domain.language import Language
from orfeo.domain.offers import OffersMade, Taken, Via
from orfeo.domain.providers import Trust
from orfeo.domain.session import Session
from orfeo.domain.slots import ChoiceSlot
from tests.factories import (
    ITEM_ACT,
    OPTION_VALUES,
    SAY,
    THREAD_KIND,
    VERB,
    make_offer,
    make_offer_set,
    make_reader,
)
from tests.fakes import (
    START,
    FakeOfferLog,
    MemoryHistory,
    ScriptedHandler,
    ScriptedNotifier,
    ScriptedRunner,
)
from tests.unit.application.test_execute import executor, heard, meta

EXAMPLES = {Language.ES: ("¿tengo correos?",), Language.EN: ("do I have mail?",)}
INBOX = Intent(
    id="mail_unread",
    risk=Risk.GREEN,
    action=Handler("mail:inbox"),
    examples=EXAMPLES,
    acts_on=THREAD_KIND,
    role=Role.LIST,
)
READ = replace(
    make_reader(),
    acts_on=THREAD_KIND,
    role=Role.READ,
    serves=frozenset({Need.RESPOND, Need.READ}),
    offer={Language.ES: "Léeme «{item}»", Language.EN: "Read me «{item}»"},
    verb=VERB,
    say=SAY,
)
CHOOSE = replace(
    meta(MetaKind.CHOOSE_OPTION),
    slots={"option": ChoiceSlot(name="option", values=OPTION_VALUES)},
    templates={Language.ES: ("[la] {option}",), Language.EN: ("[the] {option}",)},
)
ITEMS = (
    Item("t1", "Boletín", THREAD_KIND, need=Need.NONE),
    Item("t2", "Contrato", THREAD_KIND),
)
LISTED = Reply("2 correos sin leer", items=ITEMS)
LISTING = "tengo correos"


def mailing(
    *,
    listing: ScriptedHandler | None = None,
    reading: ScriptedHandler | None = None,
    notifier: ScriptedNotifier | None = None,
    log: FakeOfferLog | None = None,
    history: MemoryHistory | None = None,
    runner: ScriptedRunner | None = None,
    catalog: tuple[Intent, ...] = (INBOX, READ, CHOOSE, ITEM_ACT),
) -> Executor:
    table = {
        LISTING: heard(INBOX),
        "la uno": heard(CHOOSE, option="1"),
        "la dos ábrela": heard(ITEM_ACT, number="2", act="read"),
    }
    if ITEM_ACT not in catalog:
        table = {said: found for said, found in table.items() if found.intent is not ITEM_ACT}
    built = executor(
        table,
        catalog=catalog,
        notifier=notifier or ScriptedNotifier(None),
        history=history,
        runner=runner,
        handlers={
            "mail:inbox": listing or ScriptedHandler(LISTED),
            "mail:read": reading or ScriptedHandler(),
        },
    )
    return replace(
        built,
        offer_log=log or FakeOfferLog(offers=True, counts={}),
        confirms=True,
        reaches={"mail:inbox": Trust.LAN},
    )


def test_a_listing_offers_what_its_items_need_in_its_toast_and_its_session() -> None:
    notifier, log = ScriptedNotifier(None), FakeOfferLog(offers=True, counts={})
    report = mailing(notifier=notifier, log=log).run(LISTING)
    answered = report.execution
    assert isinstance(answered, Answered)
    assert answered.offers is not None
    [offer] = answered.offers.offers
    assert (offer.intent, offer.item.id, offer.text, offer.take) == (
        "mail_read",
        "t2",
        "Léeme «Contrato»",
        "la dos ábrela",
    )
    assert answered.offers.trust is Trust.LAN
    assert report.session.offers == answered.offers
    assert notifier.calls == [
        ("tengo correos", "2 correos sin leer\nLéeme «Contrato» · «la dos ábrela»")
    ]
    assert [replace(made, items=()) for made in log.made] == [
        OffersMade(
            at=answered.offers.at,
            listing="mail_unread",
            language=Language.ES,
            needs=((Need.NONE, False), (None, False)),
            offers=((Role.READ, "mail_read", THREAD_KIND, 1, Risk.GREEN),),
        )
    ]
    assert report.unrecorded is None


def test_an_offer_is_taken_by_its_items_phrase_said_back_and_logged_taken() -> None:
    log = FakeOfferLog(offers=True, takes=True, counts={})
    reading = ScriptedHandler(Reply("Ana: ¿firmas el contrato?"))
    history = MemoryHistory()
    orfeo = mailing(
        reading=reading, notifier=ScriptedNotifier(None, None), log=log, history=history
    )
    listed = orfeo.run(LISTING)
    offers = listed.session.offers
    assert offers is not None
    taken = orfeo.run(offers.offers[0].take, listed.session)
    done = taken.execution
    assert isinstance(done, Answered)
    assert [call.slots for call in reading.calls] == [{"thread": "t2"}]
    assert reading.calls[0].trust is Trust.LAN
    assert done.on == ITEMS[1]
    assert done.spoken == "«Contrato». Ana: ¿firmas el contrato?"
    assert log.took == [
        Taken(
            at=log.took[0].at,
            offered_at=offers.at,
            offer=1,
            via=Via.VOICE,
            role=Role.READ,
            kind=THREAD_KIND,
            position=2,
            suggested=True,
        )
    ]
    assert taken.session.offers is None
    assert taken.unrecorded is None
    assert history.entries[-1].intent_id == "mail_read"
    assert (history.entries[-1].detail or "").startswith(VIA_OFFER)
    focus = taken.session.focus_item
    assert focus is not None
    assert focus.item == ITEMS[1]


def test_an_offer_taken_that_runs_ends_its_set_and_names_its_item() -> None:
    log, runner = FakeOfferLog(offers=True, takes=True, counts={}), ScriptedRunner(None)
    orfeo = mailing(reading=ScriptedHandler(("mail", "open", "t2")), log=log, runner=runner)
    listed = orfeo.run(LISTING)
    report = orfeo.run("la dos ábrela", listed.session)
    assert isinstance(report.execution, Ran)
    assert report.execution.on == ITEMS[1]
    assert report.execution.reached == VIA_OFFER
    assert runner.calls == [("mail", "open", "t2")]
    assert report.session.offers is None
    assert len(log.took) == 1


def test_a_button_s_phrase_is_logged_as_pressed() -> None:
    log = FakeOfferLog(offers=True, takes=True, counts={})
    orfeo = mailing(
        reading=ScriptedHandler(Reply("Ana")), notifier=ScriptedNotifier(None, None), log=log
    )
    listed = orfeo.run(LISTING)
    _ = replace(orfeo, button=True).run("la dos ábrela", listed.session)
    assert [took.via for took in log.took] == [Via.BUTTON]


def test_a_number_alone_no_longer_takes_an_offer() -> None:
    session = Session().offered(make_offer_set(make_offer(ITEMS[1]), at=START))
    report = mailing(log=FakeOfferLog()).run("la uno", session)
    assert isinstance(report.execution, Failed)
    assert report.execution.told == (
        "no choice is open, and no list was shown in the last 5 minutes"
    )
    assert report.session.offers is not None


def test_without_the_item_act_intent_nothing_is_offered() -> None:
    report = mailing(catalog=(INBOX, READ, CHOOSE), log=FakeOfferLog(offers=True, counts={})).run(
        LISTING
    )
    assert isinstance(report.execution, Answered)
    assert report.execution.offers is None


def test_an_action_whose_intent_is_gone_fails_with_why() -> None:
    listed = mailing().run(LISTING)
    gone = mailing(log=FakeOfferLog(), catalog=(INBOX, CHOOSE, ITEM_ACT))
    report = gone.run("la dos ábrela", listed.session)
    assert isinstance(report.execution, Failed)
    assert report.execution.told == "mail_read cannot run now"


def test_a_new_listing_replaces_the_offers_and_one_with_none_drops_them() -> None:
    nothing = Reply("Sin correos", items=(Item("t1", "Boletín", THREAD_KIND, need=Need.NONE),))
    log = FakeOfferLog(offers=True, counts={})
    orfeo = mailing(
        listing=ScriptedHandler(LISTED, nothing), notifier=ScriptedNotifier(None, None), log=log
    )
    first = orfeo.run(LISTING)
    assert first.session.offers is not None
    second = orfeo.run(LISTING, first.session)
    assert second.session.offers is None
    assert [made.offers != () for made in log.made] == [True, False]


def test_a_log_that_cannot_be_written_is_reported_and_the_listing_stands() -> None:
    log = FakeOfferLog(offers=True, counts={}, error=OSError(28, "No space left on device"))
    report = mailing(log=log).run(LISTING)
    assert isinstance(report.execution, Answered)
    assert report.execution.offers is not None
    assert str(report.unrecorded) == "offers not recorded: No space left on device"


def test_a_private_reply_offers_nothing() -> None:
    private = Reply("2 correos", toast="2 correos", items=ITEMS)
    report = mailing(listing=ScriptedHandler(private), log=FakeOfferLog()).run(LISTING)
    assert isinstance(report.execution, Answered)
    assert report.execution.offers is None
