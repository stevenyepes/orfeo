import re
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta

import pytest

from orfeo.domain.errors import ManifestError
from orfeo.domain.intent import Intent, Risk, qualified_problems, with_plugin
from orfeo.domain.items import Item, Need, Role
from orfeo.domain.language import Language
from orfeo.domain.offers import (
    OFFER_WINDOW,
    OFFERS_LIMIT,
    NeedsBy,
    OfferError,
    OffersMade,
    offer_text,
    offers_for,
    offers_made,
)
from orfeo.domain.providers import Trust
from orfeo.domain.slots import ChoiceSlot, RefSlot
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
SERVES = frozenset({Need.READ, Need.RESPOND})
NOTHING: frozenset[Need] = frozenset()
NO_SLOTS: frozenset[str] = frozenset()


def test_offers_last_their_window() -> None:
    offers = make_offer_set(at=START)
    assert offers.current(START + OFFER_WINDOW - timedelta(seconds=1))
    assert not offers.current(START + OFFER_WINDOW)


def test_an_offer_is_numbered_from_one() -> None:
    first, second = make_offer(), make_offer(role=Role.REFRESH)
    offers = make_offer_set(first, second)
    assert offers.numbered(1) == first
    assert offers.numbered(2) == second
    assert offers.numbered(0) is None
    assert offers.numbered(3) is None


def test_an_offer_set_holds_one_to_the_limit() -> None:
    with pytest.raises(OfferError, match="1 to 3"):
        _ = make_offer_set(*[make_offer()] * (OFFERS_LIMIT + 1))
    with pytest.raises(OfferError, match="1 to 3"):
        _ = replace(make_offer_set(), offers=())
    assert len(make_offer_set(*[make_offer()] * OFFERS_LIMIT).offers) == OFFERS_LIMIT


def acting(
    intent_id: str = "mail_read",
    *,
    role: Role = Role.READ,
    serves: frozenset[Need] = SERVES,
    risk: Risk = Risk.GREEN,
    kind: str = THREAD_KIND,
) -> Intent:
    phrases = {} if risk is Risk.RED else PHRASES
    return replace(
        make_reader(intent_id, kind=kind, risk=risk),
        acts_on=kind,
        role=role,
        serves=serves,
        offer=phrases,
        verb=VERB if phrases else {},
        say=SAY if phrases else {},
    )


def offered(
    items: tuple[Item, ...],
    *intents: Intent,
    taken: dict[tuple[str, Role], int] | None = None,
    language: Language = Language.ES,
) -> list[tuple[str, str, int]]:
    """Each offer made as its intent, its item's id and the item's position."""
    offers = offers_for(
        "mail_unread", items, intents, taken=taken or {}, language=language, at=START
    )
    return [] if offers is None else [(o.intent, o.item.id, o.position) for o in offers.offers]


def test_a_listing_offers_an_intent_of_its_kind_on_the_first_item_it_serves() -> None:
    items = (
        make_item("t1", need=Need.NONE),
        make_item("t2", need=Need.RESPOND),
        make_item("t3", need=Need.READ),
    )
    assert offered(items, acting()) == [("mail_read", "t2", 1)]


def test_an_item_of_unknown_need_is_offered_when_none_is_served() -> None:
    items = (make_item("t1", need=Need.NONE), make_item("t2"), make_item("t3"))
    assert offered(items, acting()) == [("mail_read", "t2", 1)]
    assert offered((make_item("t1", need=Need.NONE),), acting()) == []


def test_among_the_items_served_what_waits_on_the_user_is_offered_first() -> None:
    items = (
        make_item("t1", need=Need.READ),
        make_item("t2", need=Need.ATTEND),
        make_item("t3", need=Need.RESPOND),
        make_item("t4", need=Need.DECIDE),
    )
    everything = frozenset(Need)
    assert offered(items, acting(serves=everything)) == [("mail_read", "t3", 2)]
    assert offered(items[:2], acting(serves=everything)) == [("mail_read", "t2", 1)]
    assert offered(items[3:] + items[:2], acting(serves=everything)) == [("mail_read", "t4", 0)]


def test_a_need_served_first_goes_before_the_important_flag_then_the_position() -> None:
    items = (
        make_item("t1", need=Need.READ, important=True),
        make_item("t2", need=Need.DO),
        make_item("t3", need=Need.DO, important=True),
        make_item("t4", need=Need.DO, important=True),
    )
    assert offered(items, acting(serves=frozenset(Need))) == [("mail_read", "t3", 2)]


def test_the_important_items_are_targeted_first_in_the_server_s_order() -> None:
    items = (make_item("t1"), make_item("t2", important=True), make_item("t3", important=True))
    assert offered(items, acting()) == [("mail_read", "t2", 1)]


def test_no_role_fits_no_offer_is_made() -> None:
    assert offered((make_item(),)) == []
    listing = replace(
        acting(), role=Role.LIST, offer={}, verb={}, say={}, serves=frozenset(), slots={}
    )
    assert offered((make_item(),), listing) == []


def test_a_red_intent_is_never_offered() -> None:
    assert offered((make_item(),), acting(risk=Risk.RED)) == []


def test_an_intent_of_another_plugin_or_kind_is_never_offered() -> None:
    other = acting(kind="mail.thread@thunderbird")
    step = acting("demeteo_failure", kind="demeteo.step@demeteo")
    assert offered((make_item(),), other, step) == []


def test_an_intent_with_another_slot_to_fill_or_no_phrase_is_never_offered() -> None:
    folder = ChoiceSlot(name="folder", values={"inbox": "inbox"})
    reader = acting()
    filling = replace(reader, slots={**reader.slots, "folder": folder})
    assert offered((make_item(),), filling) == []
    optional = replace(filling, optional=frozenset({"folder"}))
    assert offered((make_item(),), optional) == [("mail_read", "t1", 0)]
    assert offered((make_item(),), replace(reader, offer={}, verb={}, say={})) == []


def test_one_offer_per_role_and_at_most_three() -> None:
    roles = (Role.READ, Role.STAR, Role.ARCHIVE, Role.MARK_READ)
    intents = [acting(f"mail_{role}", role=role) for role in roles]
    second_reader = acting("mail_read_again")
    found = offered((make_item(),), *intents, second_reader)
    assert len(found) == OFFERS_LIMIT
    assert len({intent for intent, _, _ in found}) == OFFERS_LIMIT
    assert "mail_read_again" not in {intent for intent, _, _ in found}


def test_offers_rank_by_need_served_then_risk_then_times_taken() -> None:
    items = (make_item("t1", need=Need.RESPOND), make_item("t2"))
    unknown = (make_item("t1"),)
    served = acting("mail_reply", role=Role.REPLY_DRAFT, serves=frozenset({Need.RESPOND}))
    unserved = acting("mail_star", role=Role.STAR, serves=frozenset({Need.READ}))
    assert offered(items, unserved, served) == [("mail_reply", "t1", 0), ("mail_star", "t2", 1)]
    yellow = acting("mail_archive", role=Role.ARCHIVE, risk=Risk.YELLOW)
    green = acting("mail_star", role=Role.STAR)
    assert [found for found, _, _ in offered(unknown, yellow, green)] == [
        "mail_star",
        "mail_archive",
    ]
    taken = {(THREAD_KIND, Role.ARCHIVE): 1, (THREAD_KIND, Role.STAR): 3}
    green_archive = acting("mail_archive", role=Role.ARCHIVE)
    assert [found for found, _, _ in offered(unknown, green, green_archive, taken=taken)] == [
        "mail_star",
        "mail_archive",
    ]


def test_an_offer_names_its_item_in_the_listing_s_language_and_how_to_take_it() -> None:
    offers = offers_for(
        "mail_unread",
        (make_item(label="Factura  de\noctubre"),),
        (acting(),),
        taken={},
        language=Language.EN,
        at=START,
        trust=Trust.LAN,
        takes=("one", "two", "three"),
    )
    assert offers is not None
    [offer] = offers.offers
    assert (offer.text, offer.take, offer.risk) == (
        "Read me «Factura de octubre»",
        "one",
        Risk.GREEN,
    )
    assert (offers.listing, offers.language, offers.trust) == (
        "mail_unread",
        Language.EN,
        Trust.LAN,
    )


def test_a_label_fills_the_phrase_by_regex_never_by_format() -> None:
    assert offer_text("Léeme «{item}»", "{0.__class__} \\1 {item}") == (
        "Léeme «{0.__class__} \\1 {item}»"
    )


def test_the_log_keeps_no_id_label_or_utterance() -> None:
    items = (make_item("t-secret", "Contrato con Ana", need=Need.RESPOND, important=True),)
    offers = offers_for("mail_unread", items, (acting(),), taken={}, language=Language.ES, at=START)
    assert offers is not None
    assert offers_made(offers) == OffersMade(
        at=START,
        listing="mail_unread",
        language=Language.ES,
        needs=((Need.RESPOND, True),),
        offers=((Role.READ, "mail_read", THREAD_KIND, 0, Risk.GREEN),),
    )


def test_the_log_says_whether_the_reader_gave_the_needs() -> None:
    items = (make_item(need=Need.RESPOND),)
    data = offers_for("mail_unread", items, (acting(),), taken={}, language=Language.ES, at=START)
    reader = offers_for(
        "mail_unread",
        items,
        (acting(),),
        taken={},
        language=Language.ES,
        at=START,
        needs_by=NeedsBy.READER,
    )
    assert data is not None
    assert reader is not None
    assert offers_made(data).needs_by is NeedsBy.DATA
    assert offers_made(reader).needs_by is NeedsBy.READER


def declared(
    *,
    acts_on: str = "",
    role: Role | None = None,
    serves: frozenset[Need] = NOTHING,
    offer: dict[Language, str] | None = None,
    risk: Risk = Risk.GREEN,
    slots: dict[str, RefSlot] | None = None,
    optional: frozenset[str] = NO_SLOTS,
) -> Intent:
    reader = make_reader(risk=risk)
    return replace(
        reader,
        acts_on=acts_on,
        role=role,
        serves=serves,
        offer=offer or {},
        verb=VERB if offer else {},
        say=SAY if offer else {},
        slots=reader.slots if slots is None else slots,
        optional=optional,
    )


@pytest.mark.parametrize(
    ("build", "problem"),
    [
        (lambda: declared(acts_on=THREAD_KIND), "acts_on and role come together"),
        (lambda: declared(role=Role.READ), "acts_on and role come together"),
        (lambda: declared(serves=frozenset({Need.DO})), "serves, offer, verb and say need a role"),
        (lambda: declared(acts_on="Mail", role=Role.LIST), "acts_on: 'Mail' is not a kind"),
        (
            lambda: declared(acts_on="mail.message@mailspring", role=Role.READ),
            "role read needs one required ref slot of kind 'mail.message@mailspring'",
        ),
        (
            lambda: declared(acts_on=THREAD_KIND, role=Role.READ, offer={Language.ES: "{item}"}),
            "offer missing for en",
        ),
        (
            lambda: declared(
                acts_on=THREAD_KIND, role=Role.READ, offer={**PHRASES, Language.ES: "Léeme"}
            ),
            "offer.es: 'Léeme' does not name {item}",
        ),
        (
            lambda: declared(
                acts_on=THREAD_KIND,
                role=Role.READ,
                offer={**PHRASES, Language.EN: "Read {item} to {who}"},
            ),
            "offer.en: 'Read {item} to {who}' names {who}; only {item} is filled",
        ),
        (
            lambda: declared(acts_on=THREAD_KIND, role=Role.READ, offer=PHRASES, risk=Risk.RED),
            "offer: a red intent is never offered",
        ),
        (
            lambda: declared(acts_on=THREAD_KIND, role=Role.LIST, offer=PHRASES),
            "role list is never offered: it takes no serves, offer, verb or say",
        ),
    ],
)
def test_every_offer_declaration_problem_is_reported(
    build: Callable[[], Intent], problem: str
) -> None:
    with pytest.raises(ManifestError, match=re.escape(problem)):
        _ = build()


def test_a_multiple_or_optional_ref_cannot_act_on_one_item() -> None:
    many = {"thread": RefSlot(name="thread", kind=THREAD_KIND, multiple=True, maximum=5)}
    with pytest.raises(ManifestError, match="picks a single item"):
        _ = declared(acts_on=THREAD_KIND, role=Role.ARCHIVE, slots=many)
    with pytest.raises(ManifestError, match="picks a single item"):
        _ = declared(acts_on=THREAD_KIND, role=Role.ARCHIVE, optional=frozenset({"thread"}))


def test_a_kind_acted_on_is_qualified_on_load_and_never_in_a_manifest() -> None:
    bare = replace(
        make_reader(kind="mail.thread"),
        acts_on="mail.thread",
        role=Role.READ,
        offer=PHRASES,
        verb=VERB,
        say=SAY,
    )
    assert qualified_problems(bare) == []
    loaded = with_plugin(bare, "mailspring")
    assert (loaded.acts_on, loaded.slots["thread"]) == (
        THREAD_KIND,
        RefSlot(name="thread", kind=THREAD_KIND),
    )
    assert qualified_problems(loaded) == [
        f"kind {THREAD_KIND!r} names a plugin; say the bare kind, such as 'mail.thread'"
    ]


def reading(**words: dict[Language, str]) -> Intent:
    return replace(declared(acts_on=THREAD_KIND, role=Role.READ, offer=PHRASES), **words)


@pytest.mark.parametrize(
    ("words", "problem"),
    [
        ({"verb": {}}, "verb missing for en, es"),
        ({"say": {Language.ES: "ábrelo"}}, "say missing for en"),
        ({"verb": {**VERB, Language.ES: " Ábrelo"}}, "verb.es: one line, no spaces around it"),
        ({"say": {**SAY, Language.EN: "open it\nnow"}}, "say.en: one line, no spaces around it"),
        ({"verb": {**VERB, Language.EN: "x" * 25}}, "verb.en: longer than 24 characters"),
        ({"say": {**SAY, Language.ES: "ábre{item}"}}, "say.es: no braces or control characters"),
    ],
)
def test_an_offered_intent_says_its_button_and_its_word_in_both_languages(
    words: dict[str, dict[Language, str]], problem: str
) -> None:
    with pytest.raises(ManifestError, match=re.escape(problem)):
        _ = reading(**words)


def test_a_button_and_its_word_come_with_an_offer() -> None:
    with pytest.raises(ManifestError, match="verb and say come with an offer"):
        _ = replace(reading(), offer={})
    with pytest.raises(ManifestError, match=re.escape("serves, offer, verb and say need a role")):
        _ = replace(make_reader(), verb=VERB)
