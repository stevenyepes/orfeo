import re
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from orfeo.domain.errors import ManifestError
from orfeo.domain.intent import ITEM_NUMBER_SLOT, ITEM_ROLE_SLOT, Intent, Meta, MetaKind, Risk
from orfeo.domain.items import ITEMS_SHOWN, Item, Need, Role
from orfeo.domain.language import Language
from orfeo.domain.listing import (
    LISTING_WINDOW,
    ItemAction,
    Listed,
    Listing,
    ListingError,
    Section,
    Take,
    acts,
    due_short,
    listing_for,
    listing_made,
    pick_said,
    taken_by_number,
)
from orfeo.domain.offers import NeedsBy, offers_for
from orfeo.domain.slots import ChoiceSlot
from orfeo.domain.todos import TODO_ITEM_KIND
from tests.factories import (
    SAY,
    THREAD_KIND,
    VERB,
    make_item,
    make_offer,
    make_offer_set,
    make_reader,
)
from tests.fakes import START

PHRASES = {Language.ES: "Léeme «{item}»", Language.EN: "Read me «{item}»"}
NO_TAKES: dict[tuple[str, Role], int] = {}
READS = frozenset({Need.READ, Need.RESPOND})


def said(n: int, role: Role) -> str:
    return f"la {n} {role.value}"


def acting(
    intent_id: str = "mail_read",
    *,
    role: Role = Role.READ,
    serves: frozenset[Need] = READS,
    risk: Risk = Risk.GREEN,
    kind: str = THREAD_KIND,
    verb: dict[Language, str] | None = None,
) -> Intent:
    return replace(
        make_reader(intent_id, kind=kind, risk=risk),
        acts_on=kind,
        role=role,
        serves=serves,
        offer={} if risk is Risk.RED else PHRASES,
        verb={} if risk is Risk.RED else (verb or VERB),
        say={} if risk is Risk.RED else SAY,
    )


def listed(
    items: tuple[Item, ...],
    *intents: Intent,
    taken: dict[tuple[str, Role], int] | None = None,
    take: Take = said,
    now: datetime = START,
    language: Language = Language.ES,
) -> Listing:
    found = listing_for(
        "mail_unread",
        items,
        intents,
        taken=taken or NO_TAKES,
        language=language,
        now=now,
        take=take,
    )
    assert found is not None
    return found


def todo(item_id: str, due: datetime | None) -> Item:
    return Item(item_id, f"to-do {item_id}", TODO_ITEM_KIND, need=Need.DO, due_at=due)


def test_no_items_make_no_listing() -> None:
    found = listing_for(
        "mail_unread", (), (acting(),), taken=NO_TAKES, language=Language.ES, now=START, take=said
    )
    assert found is None


def test_items_are_numbered_from_one_up_to_the_items_shown() -> None:
    items = tuple(make_item(f"t{n}", f"Asunto {n}") for n in range(ITEMS_SHOWN + 5))
    listing = listed(items, acting())
    assert [one.n for one in listing.items] == list(range(1, ITEMS_SHOWN + 1))
    assert listing.count == ITEMS_SHOWN + 5
    assert listing.numbered(1) == listing.items[0]
    assert listing.numbered(ITEMS_SHOWN + 1) is None
    assert listing.numbered(0) is None


def test_items_with_no_need_are_one_section() -> None:
    listing = listed((make_item("a"), make_item("b")), acting())
    assert listing.sections == (Section.ALL,)


def test_mail_is_grouped_by_need_and_numbered_down_the_groups() -> None:
    items = (
        make_item("news", need=Need.NONE),
        make_item("read", need=Need.READ),
        make_item("meet", need=Need.ATTEND),
        make_item("pay", need=Need.DO),
        make_item("unknown"),
    )
    listing = listed(items, acting())
    assert [(one.n, one.item.id, one.section) for one in listing.items] == [
        (1, "meet", Section.ASKS),
        (2, "pay", Section.ASKS),
        (3, "read", Section.READ),
        (4, "news", Section.NOTICE),
        (5, "unknown", Section.NOTICE),
    ]
    assert listing.sections == (Section.ASKS, Section.READ, Section.NOTICE)


def test_todos_are_grouped_by_when_they_are_due() -> None:
    items = (
        todo("1", START - timedelta(hours=1)),
        todo("2", START + timedelta(hours=1)),
        todo("3", START + timedelta(days=1)),
        todo("4", START + timedelta(days=3)),
        todo("5", START + timedelta(days=30)),
        todo("6", None),
    )
    listing = listed(items)
    assert [one.section for one in listing.items] == [
        Section.OVER,
        Section.TODAY,
        Section.TOMORROW,
        Section.WEEK,
        Section.LATER,
        Section.UNDATED,
    ]


def test_an_item_gets_every_offerable_intent_of_its_kind_one_per_role() -> None:
    read = acting()
    later = acting("mail_later", role=Role.LATER, serves=frozenset({Need.DO}))
    other_kind = acting("feature_read", kind="demeteo.feature@demeteo")
    red = acting("mail_trash", role=Role.TRASH, risk=Risk.RED)
    worse = acting("mail_open", risk=Risk.YELLOW)
    [one] = listed((make_item(need=Need.READ),), read, later, other_kind, red, worse).items
    assert [(action.role, action.intent) for action in one.actions] == [
        (Role.READ, "mail_read"),
        (Role.LATER, "mail_later"),
    ]


def test_an_action_says_its_manifest_words_and_its_phrase() -> None:
    verb = {Language.ES: "Léelo", Language.EN: "Read"}
    [one] = listed((make_item(),), acting(verb=verb), language=Language.EN).items
    assert one.actions == (
        ItemAction(
            role=Role.READ,
            intent="mail_read",
            label="Read",
            say=SAY[Language.EN],
            take="la 1 read",
            risk=Risk.GREEN,
            suggested=True,
        ),
    )


def test_an_action_no_phrase_routes_is_left_out() -> None:
    later = acting("mail_later", role=Role.LATER, serves=frozenset({Need.DO}))

    def only_read(n: int, role: Role) -> str | None:
        return said(n, role) if role is Role.READ else None

    [one] = listed((make_item(),), acting(), later, take=only_read).items
    assert [action.role for action in one.actions] == [Role.READ]


def test_the_suggestion_serves_the_items_need_first() -> None:
    read = acting(serves=frozenset({Need.READ}))
    later = acting("mail_later", role=Role.LATER, serves=frozenset({Need.DO}))
    pay, news = listed(
        (make_item("pay", need=Need.DO), make_item("n", need=Need.READ)), read, later
    ).items
    assert pay.suggested is not None
    assert pay.suggested.role is Role.LATER
    assert [action.role for action in pay.actions] == [Role.LATER, Role.READ]
    assert news.suggested is not None
    assert news.suggested.role is Role.READ


def test_an_item_whose_need_nothing_serves_has_no_suggestion() -> None:
    read = acting(serves=frozenset({Need.READ}))
    [one] = listed((make_item(need=Need.NONE),), read).items
    assert [action.role for action in one.actions] == [Role.READ]
    assert one.suggested is None


def test_the_suggestion_is_the_role_taken_more_often_among_equals() -> None:
    serves = frozenset({Need.READ})
    read = acting(serves=serves)
    later = acting("mail_later", role=Role.LATER, serves=serves)
    item = make_item(need=Need.READ)
    [plain] = listed((item,), read, later).items
    assert plain.suggested is not None
    # Reading comes first among equals (D-206), whatever the intents' ids.
    assert plain.suggested.role is Role.READ
    [learned] = listed((item,), read, later, taken={(THREAD_KIND, Role.LATER): 2}).items
    assert learned.suggested is not None
    assert learned.suggested.role is Role.LATER


def test_the_suggestion_agrees_with_the_offer_for_the_item_offered() -> None:
    read = acting(serves=frozenset({Need.READ}))
    later = acting("mail_later", role=Role.LATER, serves=frozenset({Need.DO}))
    items = (make_item("n", need=Need.READ), make_item("pay", need=Need.DO))
    offers = offers_for(
        "mail_unread", items, (read, later), taken=NO_TAKES, language=Language.ES, at=START
    )
    assert offers is not None
    listing = listed(items, read, later)
    for offer in offers.offers:
        number = listing.number_of(offer.item)
        assert number is not None
        found = listing.numbered(number)
        assert found is not None
        assert found.suggested is not None
        assert found.suggested.role is offer.role


def test_a_listing_lasts_its_window_and_is_renewed_when_acted_on() -> None:
    listing = listed((make_item(),), acting())
    assert listing.current(START + LISTING_WINDOW - timedelta(seconds=1))
    assert not listing.current(START + LISTING_WINDOW)
    renewed = listing.renewed(START + LISTING_WINDOW)
    assert renewed.current(START + LISTING_WINDOW * 2 - timedelta(seconds=1))
    assert renewed.made == START


def test_a_listing_finds_an_items_number_by_id_and_kind() -> None:
    listing = listed((make_item("a", need=Need.NONE), make_item("b", need=Need.DO)), acting())
    assert listing.number_of(make_item("b")) == 1
    assert listing.number_of(make_item("a")) == 2
    assert listing.number_of(make_item("b", kind="mail.thread@gmail")) is None


def test_a_listing_lists_alike_only_the_same_items_in_the_same_sections() -> None:
    a, b = todo("1", None), todo("2", None)
    shown = listed((a, b), acting())
    later = listed((a, b), acting(), now=START + timedelta(minutes=3))
    assert shown.lists_alike(replace(later, id=4, seen=START + LISTING_WINDOW))
    assert shown.lists_alike(shown.marked(1, Role.READ, START))
    assert not shown.lists_alike(listed((a,), acting()))
    assert not shown.lists_alike(listed((b, a), acting()))
    assert not shown.lists_alike(replace(shown, count=3))
    assert not shown.lists_alike(listed((a, todo("2", START)), acting()))
    assert not shown.lists_alike(listed((a, replace(b, label="to-do dos")), acting()))


def test_a_listing_emptied_numbers_nothing_and_keeps_what_it_was_a_listing_of() -> None:
    shown = replace(listed((todo("1", None), todo("2", None)), acting()), id=3)
    later = START + timedelta(minutes=7)
    emptied = shown.emptied(later)
    assert (emptied.items, emptied.count, emptied.sections) == ((), 0, ())
    assert (emptied.listing, emptied.id, emptied.seen) == (shown.listing, 3, later)
    assert emptied.numbered(1) is None
    assert not shown.lists_alike(emptied)
    assert emptied.lists_alike(shown.emptied(START))


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ({"count": 0}, "count is at least the items numbered"),
        ({"id": -1}, "id must not be negative"),
    ],
)
def test_a_listing_reports_what_breaks_it(change: dict[str, object], problem: str) -> None:
    listing = listed((make_item(),), acting())
    with pytest.raises(ListingError, match=problem):
        _ = replace(listing, **change)


def test_a_listing_numbers_its_items_in_order_down_the_sections() -> None:
    first = Listed(1, make_item("a"), Section.NOTICE)
    second = Listed(2, make_item("b"), Section.ASKS)
    with pytest.raises(ListingError, match="down the sections"):
        _ = Listing(
            listing="x",
            items=(first, second),
            count=2,
            language=Language.ES,
            made=START,
            seen=START,
        )
    with pytest.raises(ListingError, match="numbered from 1"):
        _ = Listing(
            listing="x",
            items=(replace(first, n=2),),
            count=1,
            language=Language.ES,
            made=START,
            seen=START,
        )


def test_an_item_has_one_action_per_role_and_one_suggestion() -> None:
    action = ItemAction(Role.READ, "a", "Ábrelo", "ábrelo", "la 1 ábrela", Risk.GREEN, True)
    with pytest.raises(ListingError, match="one action per role"):
        _ = Listed(
            1, make_item(), Section.ALL, (action, replace(action, intent="b", suggested=False))
        )
    with pytest.raises(ListingError, match="at most one action suggested"):
        _ = Listed(1, make_item(), Section.ALL, (action, replace(action, role=Role.LATER)))


def test_the_log_keeps_of_each_item_no_id_label_or_glance() -> None:
    read = acting(serves=frozenset({Need.READ}))
    secret = Item(
        "id-7", "Contrato secreto", THREAD_KIND, important=True, need=Need.READ, glance="Ana: hola"
    )
    listing = replace(listed((secret,), read), needs_by=NeedsBy.READER)
    made = listing_made(listing, None)
    assert made.offers == ()
    assert made.needs == ((Need.READ, True),)
    assert made.needs_by is NeedsBy.READER
    [item] = made.items
    assert (item.kind, item.need, item.important, item.section) == (
        THREAD_KIND,
        Need.READ,
        True,
        "read",
    )
    assert (item.roles, item.suggested) == ((Role.READ,), Role.READ)
    assert "id-7" not in repr(made)
    assert "secreto" not in repr(made)
    assert "hola" not in repr(made)


def test_a_listing_with_offers_logs_both() -> None:
    read = acting(serves=frozenset({Need.READ}))
    items = (make_item(need=Need.READ),)
    offers = offers_for(
        "mail_unread", items, (read,), taken=NO_TAKES, language=Language.ES, at=START
    )
    assert offers is not None
    made = listing_made(listed(items, read), offers)
    assert len(made.offers) == 1
    assert len(made.items) == 1


def test_a_listing_nothing_acts_on_is_not_logged() -> None:
    assert not acts(listed((make_item(),)))
    assert acts(listed((make_item(),), acting()))


@pytest.mark.parametrize(
    ("due", "language", "short"),
    [
        (START + timedelta(hours=1), Language.ES, "10:00"),
        (START + timedelta(days=1, minutes=30), Language.ES, "mañana 9:30"),
        (START + timedelta(days=1, minutes=30), Language.EN, "tomorrow 9:30"),
        (START - timedelta(days=1), Language.ES, "ayer 9:00"),
        (START - timedelta(days=1), Language.EN, "yesterday 9:00"),
        (START + timedelta(days=2), Language.ES, "vie 9:00"),
        (START + timedelta(days=2), Language.EN, "Fri 9:00"),
        (START + timedelta(days=20), Language.ES, "8 dic"),
        (START + timedelta(days=20), Language.EN, "Dec 8"),
        (START + timedelta(days=60), Language.ES, "17 ene 2027"),
    ],
)
def test_a_due_time_is_short_under_its_heading(
    due: datetime, language: Language, short: str
) -> None:
    assert due_short(due, START, language) == short


NUMBERS = ChoiceSlot(name=ITEM_NUMBER_SLOT, values={str(n): str(n) for n in range(1, 21)})
ROLES = ChoiceSlot(name=ITEM_ROLE_SLOT, values={"hecha": "done", "ábrela": "read"})


def item_act(risk: Risk = Risk.GREEN, **slots: ChoiceSlot) -> Intent:
    return Intent(
        id="item_act",
        risk=risk,
        action=Meta(MetaKind.ITEM_ACT),
        slots={ITEM_NUMBER_SLOT: NUMBERS, ITEM_ROLE_SLOT: ROLES, **slots},
    )


def test_item_act_reads_a_number_and_a_role() -> None:
    assert item_act().id == "item_act"


@pytest.mark.parametrize(
    ("build", "problem"),
    [
        (
            lambda: item_act(number=replace(NUMBERS, values={"1": "1", "2": "2"})),
            "needs choice slot 'number' of values 1 to 20",
        ),
        (
            lambda: item_act(act=replace(ROLES, values={"lista": "list", "x": "fly"})),
            "has values that are no acting role: fly, list",
        ),
        (lambda: item_act(Risk.RED), "meta item_act cannot be red"),
    ],
)
def test_every_item_act_problem_is_reported(build: Callable[[], Intent], problem: str) -> None:
    with pytest.raises(ManifestError, match=re.escape(problem)):
        _ = build()


def focus_act(risk: Risk = Risk.GREEN, **slots: ChoiceSlot) -> Intent:
    return Intent(
        id="focus_act",
        risk=risk,
        action=Meta(MetaKind.FOCUS_ACT),
        slots={ITEM_ROLE_SLOT: ROLES, **slots},
    )


def test_focus_act_reads_a_role_alone() -> None:
    assert focus_act().slots == {ITEM_ROLE_SLOT: ROLES}


def test_every_focus_act_problem_is_reported() -> None:
    with pytest.raises(ManifestError) as raised:
        _ = focus_act(Risk.RED, act=replace(ROLES, values={"lista": "list"}))
    assert raised.value.problems == (
        "meta focus_act cannot be red: the action it takes has its own risk",
        "meta focus_act: slot 'act' has values that are no acting role: list",
    )


def test_focus_act_needs_a_role_slot() -> None:
    with pytest.raises(ManifestError, match="meta focus_act needs choice slot 'act' of roles"):
        _ = Intent(id="focus_act", risk=Risk.GREEN, action=Meta(MetaKind.FOCUS_ACT))


def test_an_item_marked_in_place_keeps_its_number_and_the_listing_its_id() -> None:
    items = (make_item("t1", "Contrato"), make_item("t2", "Factura"))
    listing = replace(listed(items, acting()), id=4)
    later = START + timedelta(minutes=2)
    marked = listing.marked(2, Role.READ, later)
    assert [(one.n, one.item.id, one.acted) for one in marked.items] == [
        (1, "t1", None),
        (2, "t2", Role.READ),
    ]
    assert (marked.id, marked.seen, marked.made) == (4, later, START)


@pytest.mark.parametrize(
    ("language", "said_back"),
    [
        (Language.ES, "«Pagar  el arriendo». ¿Ábrelo, hecho o mañana?"),
        (Language.EN, "«Pagar  el arriendo». Open it, done or tomorrow?"),
    ],
)
def test_a_pick_says_its_item_back_with_the_words_that_act_on_it(
    language: Language, said_back: str
) -> None:
    item = make_item("t1", "Pagar\n el  arriendo")
    words = {
        Language.ES: ("ábrelo", "hecho", "mañana"),
        Language.EN: ("open it", "done", "tomorrow"),
    }
    actions = tuple(
        ItemAction(role, "x", "X", say, f"la uno {say}", Risk.GREEN)
        for role, say in zip((Role.READ, Role.DONE, Role.LATER), words[language], strict=True)
    )
    assert pick_said(Listed(1, item, Section.ALL, actions), language) == said_back.replace(
        "  ", " "
    )


def test_a_pick_of_an_item_nothing_acts_on_says_the_item_alone() -> None:
    listed_ = Listed(1, make_item("t1", "Boletín"), Section.ALL)
    assert pick_said(listed_, Language.ES) == "«Boletín»."
    one = ItemAction(Role.READ, "x", "Open", "open it", "number one open it", Risk.GREEN)
    assert pick_said(replace(listed_, actions=(one,)), Language.EN) == "«Boletín». Open it?"


def test_an_offer_is_taken_by_its_items_phrase_and_one_no_phrase_takes_is_dropped() -> None:
    contrato, boletin = make_item("t1", "Contrato"), make_item("t2", "Boletín")
    listing = listed((contrato, boletin), acting())
    read = make_offer(boletin, take="la uno")
    other = make_offer(contrato, intent="mail_peek", take="la dos")
    offers = taken_by_number(make_offer_set(read, other), listing)
    assert offers is not None
    assert [(offer.item.id, offer.take) for offer in offers.offers] == [("t2", "la 2 read")]
    assert taken_by_number(make_offer_set(other), listing) is None


def test_focus_read_names_no_role_and_is_never_red() -> None:
    reading = Intent(id="focus_read", risk=Risk.GREEN, action=Meta(MetaKind.FOCUS_READ))
    assert reading.slots == {}
    with pytest.raises(ManifestError) as raised:
        _ = replace(reading, risk=Risk.RED, slots={ITEM_ROLE_SLOT: ROLES})
    assert raised.value.problems == (
        "meta focus_read cannot be red: the action it takes has its own risk",
        "meta focus_read takes no slots: it always reads",
    )
