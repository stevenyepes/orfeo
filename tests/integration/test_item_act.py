"""The phrase a listed item's button sends (D-201) is one the templates route: for every
shipped intent that may be offered, at every number a listing gives, in both
languages, "la tres hecha" reaches item_act with that number and that role. Every
take of a to-do and a mail listing routes back to its action on its item, a number
alone picks, and a verb alone, each action's `say`, acts on the item picked."""

from datetime import timedelta

import pytest

from orfeo.application.cheatsheet import said_as
from orfeo.domain.catalog import Match
from orfeo.domain.intent import ITEM_NUMBER_SLOT, ITEM_ROLE_SLOT, OPTION_SLOT, Meta, MetaKind
from orfeo.domain.items import ITEMS_SHOWN, Item, Need, Role
from orfeo.domain.language import Language
from orfeo.domain.listing import Listing, listing_for
from orfeo.domain.offers import offerable
from orfeo.domain.slots import ChoiceSlot
from orfeo.domain.todos import TODO_ITEM_KIND
from orfeo.entrypoints.bootstrap import build_assembly, build_matcher
from tests.contrib.mcp_manifests import PLUGINS
from tests.factories import THREAD_KIND
from tests.fakes import START
from tests.integration.test_cli_run import BUILTINS

ASSEMBLY = build_assembly([PLUGINS / "mailspring", PLUGINS / "demeteo"], BUILTINS, enabled=[])
CATALOG = ASSEMBLY.catalog
MATCHER = build_matcher(CATALOG, BUILTINS)
ITEM_ACT = next(intent for intent in CATALOG if intent.action == Meta(MetaKind.ITEM_ACT))
CHOOSE = next(intent for intent in CATALOG if intent.action == Meta(MetaKind.CHOOSE_OPTION))
LIST_PANEL = next(intent for intent in CATALOG if intent.action == Meta(MetaKind.LIST_PANEL))
OFFERED = sorted(
    {intent.role for intent in CATALOG if intent.role is not None and offerable(intent)}
)


def take(n: int, role: Role, language: Language) -> str:
    slots = {ITEM_NUMBER_SLOT: str(n), ITEM_ROLE_SLOT: role.value}
    phrase = said_as(Match(intent=ITEM_ACT, slots=slots, language=language.value))
    assert phrase is not None
    return phrase


def test_the_shipped_intents_offer_reading_finishing_and_putting_off() -> None:
    assert {Role.READ, Role.DONE, Role.LATER} <= set(OFFERED)


@pytest.mark.parametrize("role", OFFERED)
@pytest.mark.parametrize("language", list(Language))
def test_every_take_of_an_offered_role_routes_back_to_its_number_and_role(
    role: Role, language: Language
) -> None:
    for n in range(1, ITEMS_SHOWN + 1):
        said = take(n, role, language)
        found = MATCHER.match(said)
        assert isinstance(found, Match), said
        assert found.intent.id == "item_act", said
        assert found.slots == {ITEM_NUMBER_SLOT: str(n), ITEM_ROLE_SLOT: role.value}, said
        assert found.language == language.value


@pytest.mark.parametrize(
    ("said", "number", "role"),
    [
        ("la tres hecha", "3", "done"),
        ("La tres, hecha.", "3", "done"),
        ("la dos para mañana", "2", "later"),
        ("el número cuatro ábrelo", "4", "read"),
        ("la 12 hecha", "12", "done"),
        ("number three done", "3", "done"),
        ("number one open it", "1", "read"),
        ("pon la tres para mañana", "3", "later"),
        ("deja la dos para mañana", "2", "later"),
        ("marca la dos como hecha", "2", "done"),
        ("ábreme la dos", "2", "read"),
        ("ábreme la segunda", "2", "read"),
        ("pospón la uno", "1", "later"),
        ("la segunda hecha", "2", "done"),
        ("La tercera, para mañana.", "3", "later"),
        ("the third one done", "3", "done"),
        ("open the second one", "2", "read"),
        ("open number two", "2", "read"),
        ("mark number three done", "3", "done"),
        ("mark the first one as done", "1", "done"),
        ("move number two to tomorrow", "2", "later"),
        ("snooze item four", "4", "later"),
    ],
)
def test_a_one_go_phrase_is_heard_as_said_too(said: str, number: str, role: str) -> None:
    found = MATCHER.match(said)
    assert isinstance(found, Match)
    assert (found.intent.id, found.slots) == (
        "item_act",
        {ITEM_NUMBER_SLOT: number, ITEM_ROLE_SLOT: role},
    )


@pytest.mark.parametrize(
    ("said", "number"),
    [
        ("la tres", "3"),
        ("el tres", "3"),
        ("número tres", "3"),
        ("la segunda", "2"),
        ("la 12", "12"),
        ("the third one", "3"),
        ("number seven", "7"),
    ],
)
def test_a_number_alone_picks_by_choose_option(said: str, number: str) -> None:
    found = MATCHER.match(said)
    assert isinstance(found, Match)
    assert (found.intent.id, found.slots) == ("choose_option", {"option": number})


def test_every_acting_role_can_be_said_in_both_languages() -> None:
    act = ITEM_ACT.slots[ITEM_ROLE_SLOT]
    assert isinstance(act, ChoiceSlot)
    for language in Language:
        said = set(act.spoken(language).values())
        assert said == {role.value for role in Role if role is not Role.LIST}, language


def test_the_buttons_say_the_words_of_their_manifests() -> None:
    done = CATALOG.get("todo_done")
    assert (done.verb[Language.ES], done.say[Language.ES]) == ("Hecho", "hecho")
    read = CATALOG.get("mail_read")
    assert (read.verb[Language.EN], read.say[Language.EN]) == ("Open", "open it")
    assert take(3, Role.DONE, Language.ES) == "la tres hecha"
    assert take(1, Role.READ, Language.EN) == "number one open it"


def listing_of(items: tuple[Item, ...], language: Language) -> Listing:
    def phrase(n: int, role: Role) -> str | None:
        slots = {ITEM_NUMBER_SLOT: str(n), ITEM_ROLE_SLOT: role.value}
        return said_as(Match(intent=ITEM_ACT, slots=slots, language=language.value))

    def pick(n: int) -> str | None:
        return said_as(Match(intent=CHOOSE, slots={OPTION_SLOT: str(n)}, language=language.value))

    found = listing_for(
        "listing",
        items,
        list(CATALOG),
        taken={},
        language=language,
        now=START,
        take=phrase,
        pick=pick,
        panel=said_as(Match(intent=LIST_PANEL, slots={}, language=language.value)),
    )
    assert found is not None
    return found


TODOS = tuple(
    Item(str(n), f"pendiente {n}", TODO_ITEM_KIND, due_at=START + timedelta(hours=n))
    for n in range(1, ITEMS_SHOWN + 1)
)
THREADS = tuple(
    Item(f"t{n}", f"correo {n}", THREAD_KIND, need=(Need.RESPOND, Need.READ, None)[n % 3])
    for n in range(1, ITEMS_SHOWN + 1)
)


@pytest.mark.parametrize("items", [TODOS, THREADS], ids=["todos", "mail"])
@pytest.mark.parametrize("language", list(Language))
def test_every_take_of_a_listing_routes_to_its_action_on_its_item(
    items: tuple[Item, ...], language: Language
) -> None:
    listing = listing_of(items, language)
    takes = [(listed, action) for listed in listing.items for action in listed.actions]
    assert len(takes) >= ITEMS_SHOWN
    for listed, action in takes:
        found = MATCHER.match(action.take)
        assert isinstance(found, Match), action.take
        assert found.intent.id == "item_act", action.take
        number, role = found.slots[ITEM_NUMBER_SLOT], found.slots[ITEM_ROLE_SLOT]
        assert isinstance(number, str)
        assert isinstance(role, str)
        routed = listing.numbered(int(number))
        assert routed is not None
        assert routed.item == listed.item, action.take
        reached = routed.action(Role(role))
        assert reached is not None
        assert reached.intent == action.intent, action.take


@pytest.mark.parametrize("items", [TODOS, THREADS], ids=["todos", "mail"])
@pytest.mark.parametrize("language", list(Language))
def test_a_row_pressed_picks_its_item_and_the_footer_shows_them_all(
    items: tuple[Item, ...], language: Language
) -> None:
    listing = listing_of(items, language)
    for listed in listing.items:
        assert listed.pick is not None
        found = MATCHER.match(listed.pick)
        assert isinstance(found, Match), listed.pick
        assert (found.intent.id, found.slots) == (
            "choose_option",
            {OPTION_SLOT: str(listed.n)},
        ), listed.pick
    assert listing.panel is not None
    found = MATCHER.match(listing.panel)
    assert isinstance(found, Match)
    assert found.intent.id == "list_panel"


def test_a_pick_is_said_as_the_card_hints_it() -> None:
    assert [listing_of(TODOS, language).items[2].pick for language in Language] == [
        "la tres",
        "number three",
    ]


def test_the_shipped_listings_act_on_to_dos_and_mail() -> None:
    roles = {
        (listed.item.kind, action.role, action.intent)
        for items in (TODOS, THREADS)
        for listed in listing_of(items, Language.ES).items
        for action in listed.actions
    }
    assert {
        (TODO_ITEM_KIND, Role.DONE, "todo_done"),
        (TODO_ITEM_KIND, Role.LATER, "todo_later"),
        (THREAD_KIND, Role.READ, "mail_read"),
        (THREAD_KIND, Role.LATER, "mail_later"),
    } <= roles


@pytest.mark.parametrize("language", list(Language))
def test_every_word_said_after_a_pick_acts_on_the_item_by_its_role(language: Language) -> None:
    for intent in CATALOG:
        if intent.role is None or not offerable(intent):
            continue
        found = MATCHER.match(intent.say[language])
        assert isinstance(found, Match), intent.say[language]
        if intent.role is Role.LATER:
            assert found.intent.id == "later", intent.say[language]
        else:
            assert (found.intent.id, found.slots) == (
                "focus_act",
                {ITEM_ROLE_SLOT: intent.role.value},
            ), intent.say[language]


@pytest.mark.parametrize(
    ("said", "intent_id", "role"),
    [
        ("hecho", "focus_act", "done"),
        ("hecha", "focus_act", "done"),
        ("ya está hecho", "focus_act", "done"),
        ("ábrelo", "focus_act", "read"),
        ("ábrela", "focus_act", "read"),
        ("explícalo", "focus_act", "explain"),
        ("actualízala", "focus_act", "refresh"),
        ("done", "focus_act", "done"),
        ("open it", "focus_act", "read"),
        ("explain it", "focus_act", "explain"),
        ("refresh it", "focus_act", "refresh"),
        ("mañana", "later", None),
        ("para mañana", "later", None),
        ("pospón", "later", None),
        ("más tarde", "later", None),
        ("tomorrow", "later", None),
        ("later", "later", None),
        ("léelo", "answer_say", None),
        ("muéstralos todos", "list_panel", None),
        ("muéstralas todas", "list_panel", None),
        ("ábrelos en el panel", "list_panel", None),
        ("show them all", "list_panel", None),
        ("show me all of them", "list_panel", None),
        ("open them in the panel", "list_panel", None),
    ],
)
def test_a_verb_alone_and_the_panel_are_heard_as_said(
    said: str, intent_id: str, role: str | None
) -> None:
    found = MATCHER.match(said)
    assert isinstance(found, Match), said
    assert found.intent.id == intent_id, said
    if role is not None:
        assert found.slots == {ITEM_ROLE_SLOT: role}


def test_pospon_with_a_day_puts_off_to_that_day() -> None:
    found = MATCHER.match("pospónla para el viernes")
    assert isinstance(found, Match)
    assert (found.intent.id, found.slots) == ("later", {"when": "para el viernes"})


@pytest.mark.parametrize(
    ("said", "intent_id"),
    [
        ("¿y qué dice ese?", "focus_read"),
        ("qué dice esa", "focus_read"),
        ("y de qué trata ese", "focus_read"),
        ("¿de qué trata?", "focus_read"),
        ("what does it say?", "focus_read"),
        ("and what does that say", "focus_read"),
        ("what's it about", "focus_read"),
        ("what is that one about", "focus_read"),
        ("¿qué dice ese correo?", "mail_read"),
        ("what does that email say", "mail_read"),
        ("¿qué dice la pantalla?", "ask_screen"),
        ("what does this error say", "ask_screen"),
        ("what does the screen say", "ask_screen"),
        ("de qué trata lo seleccionado", "ask_selection"),
        ("what is the selected text about", "ask_selection"),
        ("léelo", "answer_say"),
        ("tell me more about it", "ask_more"),
    ],
)
def test_a_question_pointing_at_the_focus_item_reads_it_and_takes_no_other_phrase(
    said: str, intent_id: str
) -> None:
    found = MATCHER.match(said)
    assert isinstance(found, Match), said
    assert found.intent.id == intent_id, said
    if intent_id == "focus_read":
        assert found.slots == {}


@pytest.mark.parametrize("said", ["¿qué dice?", "qué dice lo seleccionado", "eso", "what's that"])
def test_a_question_that_points_at_nothing_is_left_to_the_slot_llm(said: str) -> None:
    assert MATCHER.match(said) is None
