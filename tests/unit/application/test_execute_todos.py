"""The to-do metas carried out (D-200): added, listed with offers, done and put off,
"más tarde" on the item in focus, and each undone. Every day and hour is the user's
zone's, so the zone is set to Bogotá's (UTC-5, no daylight saving)."""

import time
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from datetime import time as dtime

import pytest

from orfeo.application.execute import Answered, Executor, Failed, Handled
from orfeo.application.ports import Failure, ToDos
from orfeo.application.todos import StoredToDos
from orfeo.domain.catalog import Choice, Match
from orfeo.domain.dates import Every
from orfeo.domain.due import due_text
from orfeo.domain.focus import FocusItem
from orfeo.domain.history import VIA_FOCUS, VIA_OFFER
from orfeo.domain.intent import Intent, Meta, MetaKind, Risk
from orfeo.domain.items import Need, Role
from orfeo.domain.language import Language
from orfeo.domain.listing import Listed, Listing, Section, due_short
from orfeo.domain.repeats import Recurrence
from orfeo.domain.session import Added, Advanced, Completed, Postponed, Session, Stopped
from orfeo.domain.slots import DateSlot, RefSlot, SlotSpec, TextSlot
from orfeo.domain.todos import TITLE_LIMIT, TODO_ITEM_KIND, Status, ToDo, ToDoLink, list_text
from tests.factories import ITEM_ACT, SAY, VERB, make_focus_item, make_item
from tests.fakes import (
    START,
    FakeOfferLog,
    ManualClock,
    MemoryHistory,
    MemoryToDoStore,
    ScriptedNotifier,
)
from tests.unit.application.test_execute import executor, heard, meta

ES = Language.ES
BOGOTA = timezone(timedelta(hours=-5))
NOW = START.astimezone(BOGOTA)
"""Wednesday 18 November 2026, 4:00 in Bogotá."""
TOMORROW_NINE = datetime(2026, 11, 19, 9, 0, tzinfo=BOGOTA)
TEMPLATES = {Language.ES: ("x",), Language.EN: ("x",)}
DUE: dict[str, SlotSpec] = {"when": DateSlot(name="when")}
REF = RefSlot(name="todo", kind=TODO_ITEM_KIND)


def todo_intent(
    kind: MetaKind,
    slots: Mapping[str, SlotSpec],
    role: Role | None = None,
    offer: Mapping[Language, str] | None = None,
) -> Intent:
    return Intent(
        id=kind.value,
        risk=Risk.GREEN,
        action=Meta(kind),
        slots=slots,
        templates=TEMPLATES,
        optional=frozenset(DUE) & slots.keys(),
        acts_on="" if role is None else TODO_ITEM_KIND,
        role=role,
        serves=frozenset({Need.DO}) if offer else frozenset(),
        offer=offer or {},
        verb=VERB if offer else {},
        say=SAY if offer else {},
    )


ADD = todo_intent(
    MetaKind.TODO_ADD,
    {
        "title": TextSlot(name="title", max_length=TITLE_LIMIT),
        "when": DateSlot(name="when", repeat=True),
    },
)
LIST = todo_intent(MetaKind.TODO_LIST, {}, Role.LIST)
DONE = todo_intent(
    MetaKind.TODO_DONE,
    {"todo": REF},
    Role.DONE,
    {Language.ES: "Hecho: «{item}»", Language.EN: "Done: «{item}»"},
)
PUT_OFF = todo_intent(
    MetaKind.TODO_LATER,
    {"todo": REF, **DUE},
    Role.LATER,
    {Language.ES: "Mañana: «{item}»", Language.EN: "Tomorrow: «{item}»"},
)
LATER = todo_intent(MetaKind.LATER, DUE)
STOP = todo_intent(MetaKind.TODO_STOP, {"todo": REF})
UNDO = meta(MetaKind.UNDO)
CHOOSE = meta(MetaKind.CHOOSE_OPTION)
CATALOG = (ADD, LIST, DONE, PUT_OFF, LATER, STOP, UNDO, CHOOSE, ITEM_ACT)


@pytest.fixture(autouse=True)
def bogota(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("TZ", "America/Bogota")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def todo(
    todo_id: int = 1,
    title: str = "comprar pan",
    due: datetime | None = None,
    *,
    link: ToDoLink | None = None,
    done: bool = False,
) -> ToDo:
    made = ToDo(todo_id, title, NOW - timedelta(days=1), ES, due, link=link)
    return replace(made, status=Status.DONE, done_at=NOW) if done else made


def keeping(
    table: Mapping[str, Match | Choice],
    store: MemoryToDoStore,
    *toasts: Failure | None,
    offers: FakeOfferLog | None = None,
    history: MemoryHistory | None = None,
    todos: ToDos | None = None,
) -> tuple[Executor, ScriptedNotifier]:
    notifier = ScriptedNotifier(*toasts)
    built = executor(table, catalog=CATALOG, notifier=notifier, history=history)
    clock = ManualClock()
    return replace(
        built,
        clock=clock,
        todos=StoredToDos(clock, store) if todos is None else todos,
        confirms=True,
        offer_log=offers,
    ), notifier


def focused(item_todo: ToDo) -> Session:
    return Session().focused_on(FocusItem(item_todo.item(NOW), START))


# --- adding -------------------------------------------------------------------------


def test_a_to_do_is_added_due_when_said_and_the_time_is_said_back() -> None:
    store = MemoryToDoStore("add")
    said = heard(ADD, title="comprar leche", when="mañana a las 9")
    orfeo, notifier = keeping({"añade": said}, store, None)
    report = orfeo.run("añade")
    done = report.execution
    assert isinstance(done, Handled)
    text = "Añadido a pendientes: «comprar leche», para mañana a las 9:00"
    assert (done.said, done.kept) == (text, Added(1))
    assert done.detail == "to-do 1 added, due 2026-11-19T09:00-05:00"
    assert notifier.calls == [("Orfeo", text)]
    assert store.todos[1] == ToDo(1, "comprar leche", START, ES, TOMORROW_NINE)
    assert (report.session.undoable, report.session.kept) == (said, Added(1))


def test_a_to_do_said_with_no_time_stays_undated() -> None:
    store = MemoryToDoStore("add")
    orfeo, _ = keeping({"añade": heard(ADD, title="comprar leche")}, store, None)
    done = orfeo.run("añade").execution
    assert isinstance(done, Handled)
    assert (done.said, done.detail) == (
        "Añadido a pendientes: «comprar leche»",
        "to-do 1 added",
    )
    assert store.todos[1].due is None


@pytest.mark.parametrize(
    ("slots", "why"),
    [
        ({"when": "hoy"}, "no hour was said"),
        ({"when": "hoy a las 3 de la mañana"}, "already passed"),
        ({"when": "en 500 semanas"}, "more than 366 days away"),
        ({"when": "pagar la luz"}, "names no time"),
    ],
)
def test_a_due_time_that_cannot_be_adds_nothing(slots: dict[str, int | str], why: str) -> None:
    said = Match(ADD, {"title": "x", **slots}, "es")
    orfeo, _ = keeping({"añade": said}, MemoryToDoStore())
    done = orfeo.run("añade").execution
    assert isinstance(done, Failed)
    assert why in str(done.failure)


def test_a_store_that_fails_is_told_and_nothing_is_kept_to_undo() -> None:
    store = MemoryToDoStore("add")
    store.fail("add", Failure("cannot write todos.db: SQLITE_FULL"))
    orfeo, _ = keeping({"añade": heard(ADD, title="comprar leche")}, store)
    report = orfeo.run("añade")
    assert isinstance(report.execution, Failed)
    assert report.execution.failure == Failure("cannot write todos.db: SQLITE_FULL")
    assert report.session.kept is None


def test_with_no_to_dos_kept_every_to_do_meta_fails_saying_so() -> None:
    orfeo, _ = keeping({"añade": heard(ADD, title="x")}, MemoryToDoStore())
    done = replace(orfeo, todos=None).run("añade").execution
    assert isinstance(done, Failed)
    assert done.failure == Failure("no to-dos are kept here")


# --- listing ------------------------------------------------------------------------


def test_the_list_says_the_open_to_dos_and_offers_what_to_do_with_them() -> None:
    soon, undated = todo(1, "pagar la luz", TOMORROW_NINE), todo(2, "comprar pan")
    store = MemoryToDoStore("pending", todos=(undated, soon))
    orfeo, notifier = keeping(
        {"qué tengo pendiente": heard(LIST)},
        store,
        None,
        offers=FakeOfferLog(offers=True, counts={}),
    )
    report = orfeo.run("qué tengo pendiente")
    done = report.execution
    assert isinstance(done, Answered)
    assert done.answer == list_text((soon, undated), NOW, ES)
    assert done.items == (soon.item(NOW), undated.item(NOW))
    assert done.offers is not None
    offered = {(offer.role, offer.item.id, offer.text, offer.take) for offer in done.offers.offers}
    assert offered == {
        (Role.DONE, "1", "Hecho: «pagar la luz»", "la uno hecha"),
        (Role.LATER, "1", "Mañana: «pagar la luz»", "la uno para mañana"),
    }
    [(summary, body)] = notifier.calls
    assert summary == "qué tengo pendiente"
    lines = {f"{offer.text} · «{offer.take}»" for offer in done.offers.offers}
    assert set(body.split("\n")) == {done.answer, *lines}
    assert report.session.offers == done.offers
    # Two listed: neither is the one "ese pendiente" means (D-193).
    assert report.session.focus_item is None


def test_a_listing_sections_to_dos_by_the_day_and_hour_of_the_users_zone() -> None:
    tonight = todo(1, "pagar la luz", datetime(2026, 11, 18, 21, 0, tzinfo=BOGOTA))
    tomorrow = todo(2, "comprar pan", TOMORROW_NINE)
    store = MemoryToDoStore("pending", todos=(tonight, tomorrow))
    orfeo, _ = keeping(
        {"lista": heard(LIST)}, store, None, offers=FakeOfferLog(offers=True, counts={})
    )
    listing = orfeo.run("lista").session.listing
    assert listing is not None
    shown = [
        (
            one.item.label,
            one.section,
            one.item.due_at and due_short(one.item.due_at, listing.made, ES),
        )
        for one in listing.items
    ]
    assert shown == [
        ("pagar la luz", Section.TODAY, "21:00"),
        ("comprar pan", Section.TOMORROW, "mañana 9:00"),
    ]


def test_a_list_of_one_makes_it_the_focus_item() -> None:
    only = todo(3, "llamar a Ana")
    orfeo, _ = keeping({"lista": heard(LIST)}, MemoryToDoStore("pending", todos=(only,)), None)
    report = orfeo.run("lista")
    assert report.session.focus_item == FocusItem(only.item(NOW), START)


def test_an_empty_list_offers_nothing() -> None:
    orfeo, notifier = keeping(
        {"lista": heard(LIST)}, MemoryToDoStore("pending"), None, offers=FakeOfferLog()
    )
    done = orfeo.run("lista").execution
    assert isinstance(done, Answered)
    assert (done.answer, done.items, done.offers) == ("No tienes pendientes.", (), None)
    assert notifier.calls == [("lista", "No tienes pendientes.")]


# --- done and put off ---------------------------------------------------------------


def test_ese_pendiente_is_done_on_the_focus_item_said_back() -> None:
    pan = todo(1)
    store = MemoryToDoStore("done", "get", todos=(pan,))
    orfeo, notifier = keeping({"márcalo": heard(DONE)}, store, None)
    report = orfeo.run("márcalo", focused(pan))
    done = report.execution
    assert isinstance(done, Handled)
    assert (done.said, done.kept, done.on, done.reached) == (
        "Hecho: «comprar pan»",
        Completed(1),
        pan.item(NOW),
        VIA_FOCUS,
    )
    assert notifier.calls == [("Orfeo", "«comprar pan». Hecho: «comprar pan»")]
    assert not store.todos[1].open
    assert report.session.kept == Completed(1)


def test_a_to_do_no_longer_open_is_not_done_again() -> None:
    finished = todo(1, done=True)
    store = MemoryToDoStore("done", "get", todos=(finished,))
    orfeo, _ = keeping({"hecho": heard(DONE, todo="1")}, store)
    done = orfeo.run("hecho").execution
    assert isinstance(done, Failed)
    assert done.failure == Failure("to-do 1 is not open")


def test_a_ref_that_names_no_to_do_fails_without_asking_the_store() -> None:
    orfeo, _ = keeping({"hecho": heard(DONE, todo="t-81c2")}, MemoryToDoStore())
    done = orfeo.run("hecho").execution
    assert isinstance(done, Failed)
    assert done.failure == Failure("todo_done: no to-do was named")


def test_put_off_with_no_time_is_tomorrow_at_its_own_hour_said_back() -> None:
    store = MemoryToDoStore("get", "postpone", todos=(todo(1, due=NOW + timedelta(hours=11)),))
    orfeo, _ = keeping({"pospón": heard(PUT_OFF, todo="1")}, store, None)
    done = orfeo.run("pospón").execution
    assert isinstance(done, Handled)
    assert (done.said, done.kept) == (
        "Pospuesto para mañana a las 15:00: «comprar pan»",
        Postponed(1),
    )
    assert done.detail == "to-do 1 put off, due 2026-11-19T15:00-05:00"
    assert store.todos[1].due == TOMORROW_NINE + timedelta(hours=6)


def test_an_undated_to_do_put_off_with_no_time_is_tomorrow_at_nine() -> None:
    store = MemoryToDoStore("get", "postpone", todos=(todo(1),))
    orfeo, _ = keeping({"pospón": heard(PUT_OFF, todo="1")}, store, None)
    done = orfeo.run("pospón").execution
    assert isinstance(done, Handled)
    assert store.todos[1].due == TOMORROW_NINE


def test_put_off_to_a_time_already_past_changes_nothing() -> None:
    store = MemoryToDoStore("get")
    orfeo, _ = keeping({"pospón": heard(PUT_OFF, todo="1", when="hoy a las 0")}, store)
    done = orfeo.run("pospón").execution
    assert isinstance(done, Failed)
    assert "already passed" in str(done.failure)


def test_an_offer_is_taken_by_its_items_number_and_verb() -> None:
    pan, luz = todo(1, "comprar pan"), todo(2, "pagar la luz")
    store = MemoryToDoStore("pending", "done", "get", todos=(pan, luz))
    log = FakeOfferLog(offers=True, takes=True, counts={})
    orfeo, _ = keeping(
        {"lista": heard(LIST), "la uno hecha": heard(ITEM_ACT, number="1", act="done")},
        store,
        None,
        None,
        offers=log,
    )
    listed = orfeo.run("lista")
    assert isinstance(listed.execution, Answered)
    assert listed.execution.offers is not None
    number = next(
        n for n, offer in enumerate(listed.execution.offers.offers, 1) if offer.role is Role.DONE
    )
    taken = orfeo.run("la uno hecha", listed.session).execution
    assert isinstance(taken, Handled)
    assert (taken.kept, taken.on, taken.reached) == (Completed(1), pan.item(NOW), VIA_OFFER)
    assert not store.todos[1].open
    assert [(took.offer, took.position, took.role) for took in log.took] == [(number, 1, Role.DONE)]


# --- "más tarde" on the item in focus -------------------------------------------------


def test_mas_tarde_puts_off_the_to_do_in_focus_to_the_time_said() -> None:
    pan = todo(1)
    store = MemoryToDoStore("get", "postpone", todos=(pan,))
    orfeo, _ = keeping({"para el viernes": heard(LATER, when="el viernes")}, store, None)
    report = orfeo.run("para el viernes", focused(pan))
    done = report.execution
    assert isinstance(done, Handled)
    friday = datetime(2026, 11, 20, 9, 0, tzinfo=BOGOTA)
    assert done.match.intent is PUT_OFF
    assert done.said == f"Pospuesto para {due_text(friday, NOW, ES)}: «comprar pan»"
    assert (done.kept, done.on, done.reached) == (Postponed(1), pan.item(NOW), VIA_FOCUS)
    assert store.todos[1].due == friday
    assert report.session.kept == Postponed(1)


def test_mas_tarde_with_nothing_in_focus_fails_saying_why() -> None:
    orfeo, _ = keeping({"más tarde": heard(LATER)}, MemoryToDoStore())
    done = orfeo.run("más tarde").execution
    assert isinstance(done, Failed)
    assert done.failure == Failure(
        "later acts on the item last read or picked, and none was in the last 5 minutes"
    )
    assert done.shown == "No hay nada elegido: elige uno de la lista primero."


def test_mas_tarde_on_an_item_nothing_puts_off_fails_saying_why() -> None:
    orfeo, _ = keeping({"más tarde": heard(LATER)}, MemoryToDoStore())
    mail = Session().focused_on(make_focus_item(make_item()))
    done = orfeo.run("más tarde", mail).execution
    assert isinstance(done, Failed)
    assert done.failure == Failure("nothing puts off a mail.thread")


# --- undo -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("said", "first", "undo", "detail", "told"),
    [
        (
            heard(ADD, title="comprar pan"),
            ("add",),
            ("get", "remove"),
            "removed to-do 2",
            "Quitado: «comprar pan»",
        ),
        (
            heard(DONE, todo="1"),
            ("get", "done"),
            ("reopen",),
            "reopened to-do 1",
            "Reabierto: «renovar el pasaporte»",
        ),
        (
            heard(PUT_OFF, todo="1", when="el viernes"),
            ("get", "postpone"),
            ("unpostpone",),
            "put to-do 1 back",
            "Vuelve a su fecha: «renovar el pasaporte»",
        ),
    ],
)
def test_undo_takes_a_change_back(
    said: Match, first: tuple[str, ...], undo: tuple[str, ...], detail: str, told: str
) -> None:
    before = todo(1, "renovar el pasaporte", due=TOMORROW_NINE)
    store = MemoryToDoStore(*first, *undo, todos=(before,))
    orfeo, notifier = keeping({"x": said, "deshaz": heard(UNDO)}, store, None, None)
    changed = orfeo.run("x")
    undone = orfeo.run("deshaz", changed.session)
    done = undone.execution
    assert isinstance(done, Handled)
    assert done.detail == f"undo of {said.intent.id}: {detail}"
    assert done.told == told
    assert notifier.calls[-1] == ("Orfeo", f"Deshecho: {said.intent.id}")
    assert store.todos == {1: before}
    assert (undone.session.undoable, undone.session.kept) == (None, None)


def test_undo_of_a_to_do_changed_since_fails_and_is_spent() -> None:
    store = MemoryToDoStore("done", "get", "reopen", todos=(todo(1),))
    orfeo, _ = keeping({"hecho": heard(DONE, todo="1"), "deshaz": heard(UNDO)}, store, None)
    changed = orfeo.run("hecho")
    store.todos[1] = todo(1)
    undone = orfeo.run("deshaz", changed.session)
    assert isinstance(undone.execution, Failed)
    assert undone.execution.failure == Failure("to-do 1 has changed since")
    assert undone.execution.shown == "Cambió desde entonces: no se deshizo."
    assert undone.session.kept is None


def test_undo_tells_a_store_that_fails() -> None:
    store = MemoryToDoStore("add", "get", "remove")
    store.fail("remove", Failure("cannot open todos.db: SQLITE_BUSY"))
    orfeo, _ = keeping({"añade": heard(ADD, title="x"), "deshaz": heard(UNDO)}, store, None)
    undone = orfeo.run("deshaz", orfeo.run("añade").session)
    assert isinstance(undone.execution, Failed)
    assert undone.execution.failure == Failure("cannot open todos.db: SQLITE_BUSY")


def test_a_mails_to_do_is_said_as_a_mails() -> None:
    link = ToDoLink("mail.thread", "mailspring", "<a@b>", "t-1")
    mail = todo(1, "Contrato de diciembre", link=link)
    store = MemoryToDoStore("done", "get", todos=(mail,))
    orfeo, _ = keeping({"hecho": heard(DONE, todo="1")}, store, None)
    done = orfeo.run("hecho").execution
    assert isinstance(done, Handled)
    assert done.said == "Hecho: el correo «Contrato de diciembre»"
    assert "Contrato" not in done.detail


def test_history_names_a_to_do_by_its_id_never_its_title() -> None:
    history = MemoryHistory()
    store = MemoryToDoStore("done", "get", todos=(todo(1, "secreto"),))
    orfeo, _ = keeping({"hecho": heard(DONE, todo="1")}, store, None, history=history)
    _ = orfeo.run("hecho")
    entries: Sequence[object] = history.entries
    assert entries
    assert "secreto" not in repr(entries)


# --- a date said (D-205) -----------------------------------------------------------


def test_a_day_said_with_a_listed_items_number_puts_it_off_to_that_day() -> None:
    pan = todo(1)
    store = MemoryToDoStore("pending", "get", "postpone", todos=(pan,))
    said = heard(ITEM_ACT, number="1", when="para el viernes")
    orfeo, _ = keeping(
        {"lista": heard(LIST), "pon la uno para el viernes": said},
        store,
        None,
        None,
        offers=FakeOfferLog(offers=True, takes=True, counts={}),
    )
    listed = orfeo.run("lista")
    taken = orfeo.run("pon la uno para el viernes", listed.session).execution
    assert isinstance(taken, Handled)
    assert (taken.match.intent, taken.kept) == (PUT_OFF, Postponed(1))
    assert store.todos[1].due == datetime(2026, 11, 20, 9, 0, tzinfo=BOGOTA)


FRIDAY_THREE = datetime(2026, 11, 20, 15, 0, tzinfo=BOGOTA)


@pytest.mark.parametrize(
    ("said", "told"),
    [
        (
            heard(PUT_OFF, todo="1", when="el viernes"),
            f"Pospuesto para {due_text(FRIDAY_THREE, NOW, ES)}: «comprar pan»",
        ),
        (
            heard(PUT_OFF, "en", todo="1", when="friday"),
            f"Put off until {due_text(FRIDAY_THREE, NOW, Language.EN)}: “comprar pan”",
        ),
    ],
)
def test_a_day_said_alone_keeps_the_to_dos_own_hour(said: Match, told: str) -> None:
    store = MemoryToDoStore("get", "postpone", todos=(todo(1, due=NOW + timedelta(hours=11)),))
    orfeo, _ = keeping({"muévelo": said}, store, None)
    done = orfeo.run("muévelo").execution
    assert isinstance(done, Handled)
    assert (done.said, done.kept) == (told, Postponed(1))
    assert store.todos[1].due == FRIDAY_THREE


@pytest.mark.parametrize(
    ("language", "when", "due"),
    [
        ("es", "el viernes a las 5", datetime(2026, 11, 20, 17, 0, tzinfo=BOGOTA)),
        ("en", "friday at 8 am", datetime(2026, 11, 20, 8, 0, tzinfo=BOGOTA)),
        # "Hoy" names no hour; the to-do's own, still to come today, is enough.
        ("es", "hoy", datetime(2026, 11, 18, 15, 0, tzinfo=BOGOTA)),
        ("en", "today", datetime(2026, 11, 18, 15, 0, tzinfo=BOGOTA)),
    ],
)
def test_an_hour_said_wins_over_the_to_dos_own(language: str, when: str, due: datetime) -> None:
    store = MemoryToDoStore(
        "get", "postpone", todos=(todo(1, due=NOW + timedelta(days=1, hours=11)),)
    )
    orfeo, _ = keeping({"muévelo": heard(PUT_OFF, language, todo="1", when=when)}, store, None)
    assert isinstance(orfeo.run("muévelo").execution, Handled)
    assert store.todos[1].due == due


def test_today_at_the_to_dos_own_hour_gone_by_changes_nothing() -> None:
    store = MemoryToDoStore("get", todos=(todo(1, due=NOW - timedelta(hours=2)),))
    orfeo, _ = keeping({"para hoy": heard(PUT_OFF, todo="1", when="hoy")}, store)
    done = orfeo.run("para hoy").execution
    assert isinstance(done, Failed)
    assert "already passed" in str(done.failure)


def test_a_store_that_fails_reading_the_to_do_puts_nothing_off() -> None:
    store = MemoryToDoStore("get", todos=(todo(1, due=NOW + timedelta(hours=11)),))
    store.fail("get", Failure("the to-do store is locked"))
    orfeo, _ = keeping({"muévelo": heard(PUT_OFF, todo="1", when="el viernes")}, store)
    done = orfeo.run("muévelo").execution
    assert isinstance(done, Failed)
    assert done.failure == Failure("the to-do store is locked")


def test_a_listed_to_do_put_off_to_a_day_keeps_its_own_hour() -> None:
    pan = todo(1, due=NOW + timedelta(hours=11))
    store = MemoryToDoStore("pending", "get", "postpone", todos=(pan,))
    said = heard(ITEM_ACT, "en", number="1", when="friday")
    orfeo, _ = keeping(
        {"list": heard(LIST, "en"), "move number one to friday": said},
        store,
        None,
        None,
        offers=FakeOfferLog(offers=True, takes=True, counts={}),
    )
    listed = orfeo.run("list")
    taken = orfeo.run("move number one to friday", listed.session).execution
    assert isinstance(taken, Handled)
    assert (taken.match.intent, taken.kept) == (PUT_OFF, Postponed(1))
    assert store.todos[1].due == FRIDAY_THREE


def test_mas_tarde_to_a_day_keeps_the_focus_to_dos_own_hour() -> None:
    pan = todo(1, due=NOW + timedelta(hours=11))
    store = MemoryToDoStore("get", "postpone", todos=(pan,))
    orfeo, _ = keeping({"para el viernes": heard(LATER, when="el viernes")}, store, None)
    done = orfeo.run("para el viernes", focused(pan)).execution
    assert isinstance(done, Handled)
    assert store.todos[1].due == FRIDAY_THREE


@pytest.mark.parametrize(
    ("typed", "title", "due"),
    [
        ("pagar la luz el 20", "pagar la luz", datetime(2026, 11, 20, 9, 0, tzinfo=BOGOTA)),
        (
            "llamar a Ana mañana a las 3",
            "llamar a Ana",
            datetime(2026, 11, 19, 15, 0, tzinfo=BOGOTA),
        ),
        # A date that binds to the title, or names no time to come, is the title's.
        ("ver la película del viernes", "ver la película del viernes", None),
        ("comprar pan hoy", "comprar pan hoy", None),
        ("comprar pan", "comprar pan", None),
    ],
)
def test_a_typed_to_do_is_due_at_the_date_that_ends_it(
    typed: str, title: str, due: datetime | None
) -> None:
    store = MemoryToDoStore("add")
    orfeo, _ = keeping({}, store)
    added = orfeo.add_typed(typed, None, Session())
    assert not isinstance(added, Failure)
    assert (added.todo.title, added.todo.due) == (title, due)


def test_a_typed_to_do_with_a_date_is_undone_until_it_is_put_off() -> None:
    store = MemoryToDoStore("add", "get", "remove")
    orfeo, _ = keeping({}, store)
    first = orfeo.add_typed("pagar la luz el 20", None, Session())
    assert not isinstance(first, Failure)
    undone = orfeo.undo_typed(first.todo.id, first.session)
    assert not isinstance(undone, Failure)
    assert store.todos == {}
    second = orfeo.add_typed("llamar a Ana mañana a las 3", None, undone.session)
    assert not isinstance(second, Failure)
    store.todos[2] = replace(store.todos[2], due=datetime(2026, 11, 20, 9, 0, tzinfo=BOGOTA))
    refused = orfeo.undo_typed(2, second.session)
    assert refused == Failure("to-do 2 has changed since")
    assert list(store.todos) == [2]


# --- to-dos that repeat (D-208) ---------------------------------------------------------

TUESDAY_EIGHT = datetime(2026, 11, 24, 8, 0, tzinfo=BOGOTA)
"""The first Tuesday after `NOW`, at eight."""
WEEKLY = Recurrence(Every.WEEKS, 1, dtime(8), TUESDAY_EIGHT.date(), frozenset({1}))


def weekly(todo_id: int = 1, due: datetime = TUESDAY_EIGHT, *, rung: bool = False) -> ToDo:
    return ToDo(
        todo_id, "sacar la basura", NOW - timedelta(days=1), ES, due, rung=rung, repeat=WEEKLY
    )


def test_a_to_do_said_with_how_often_comes_back_from_its_first_time() -> None:
    store = MemoryToDoStore("add")
    said = heard(ADD, title="sacar la basura", when="cada martes a las 8")
    orfeo, notifier = keeping({"añade": said}, store, None)
    done = orfeo.run("añade").execution
    assert isinstance(done, Handled)
    text = (
        "Añadido a pendientes: «sacar la basura», cada martes a las 8:00; la primera vez,"
        + " el martes 24 a las 8:00"
    )
    assert (done.said, done.kept) == (text, Added(1))
    assert done.detail == "to-do 1 added, due 2026-11-24T08:00-05:00, repeats"
    assert notifier.calls == [("Orfeo", text)]
    assert store.todos[1] == replace(weekly(), created=START)


def test_done_on_a_to_do_that_repeats_moves_it_to_its_next_time_and_undo_puts_it_back() -> None:
    before = weekly(rung=True, due=TUESDAY_EIGHT - timedelta(weeks=2))
    store = MemoryToDoStore("get", "advance", "unadvance", todos=(before,))
    orfeo, _ = keeping({"hecho": heard(DONE, todo="1"), "deshaz": heard(UNDO)}, store, None, None)
    changed = orfeo.run("hecho")
    done = changed.execution
    assert isinstance(done, Handled)
    assert done.said == "Hecho: «sacar la basura». La próxima vez, el martes 24 a las 8:00"
    assert done.detail == "to-do 1 done this time, due 2026-11-24T08:00-05:00"
    assert (done.kept, store.todos[1]) == (Advanced(1), weekly())
    undone = orfeo.run("deshaz", changed.session)
    assert isinstance(undone.execution, Handled)
    assert undone.execution.told == "Vuelve a su fecha: «sacar la basura»"
    assert store.todos == {1: before}


def test_a_time_done_early_moves_it_past_the_time_it_was_due() -> None:
    store = MemoryToDoStore("get", "advance", todos=(weekly(),))
    orfeo, _ = keeping({"hecho": heard(DONE, todo="1")}, store, None)
    _ = orfeo.run("hecho")
    assert store.todos[1].due == TUESDAY_EIGHT + timedelta(weeks=1)


def test_a_time_put_off_moves_only_that_time() -> None:
    wednesday = TUESDAY_EIGHT + timedelta(days=1, hours=7)
    store = MemoryToDoStore("get", "postpone", "advance", todos=(weekly(),))
    orfeo, _ = keeping(
        {
            "pospón": heard(PUT_OFF, todo="1", when="el 25 a las 3"),
            "hecho": heard(DONE, todo="1"),
        },
        store,
        None,
        None,
    )
    _ = orfeo.run("pospón")
    assert store.todos[1].due == wednesday
    _ = orfeo.run("hecho")
    assert store.todos[1].due == TUESDAY_EIGHT + timedelta(weeks=1)


def test_stopping_a_to_do_that_repeats_closes_it_and_undo_opens_it_again() -> None:
    store = MemoryToDoStore("get", "stop", "reopen", todos=(weekly(),))
    orfeo, _ = keeping({"ya no": heard(STOP, todo="1"), "deshaz": heard(UNDO)}, store, None, None)
    changed = orfeo.run("ya no")
    done = changed.execution
    assert isinstance(done, Handled)
    assert (done.said, done.detail, done.kept) == (
        "Ya no se repite: «sacar la basura»",
        "to-do 1 stopped",
        Stopped(1),
    )
    assert store.todos[1].stopped
    assert not store.todos[1].open
    undone = orfeo.run("deshaz", changed.session)
    assert isinstance(undone.execution, Handled)
    assert undone.execution.told == "Reabierto: «sacar la basura»"
    assert store.todos == {1: weekly()}


def test_stopping_a_to_do_that_does_not_repeat_says_so() -> None:
    store = MemoryToDoStore("get", todos=(todo(1),))
    orfeo, _ = keeping({"ya no": heard(STOP, todo="1")}, store)
    done = orfeo.run("ya no").execution
    assert isinstance(done, Failed)
    assert done.failure == Failure("to-do 1 does not repeat")
    assert done.shown == "Ese pendiente no se repite."


def test_stopping_reaches_the_focus_item() -> None:
    store = MemoryToDoStore("get", "stop", todos=(weekly(),))
    orfeo, _ = keeping({"ya no me lo recuerdes": heard(STOP)}, store, None)
    done = orfeo.run("ya no me lo recuerdes", focused(weekly())).execution
    assert isinstance(done, Handled)
    assert done.on is not None
    assert store.todos[1].stopped


def test_a_list_says_how_often_each_comes_back() -> None:
    assert list_text([weekly()], NOW, ES) == (
        "Tienes un pendiente: «sacar la basura» (el martes 24 a las 8:00, cada martes)."
    )
    assert weekly().item(NOW).repeat == WEEKLY


def test_a_typed_to_do_comes_back_as_its_end_says() -> None:
    store = MemoryToDoStore("add")
    orfeo, _ = keeping({}, store)
    added = orfeo.add_typed("sacar la basura cada martes a las 8", None, Session())
    assert not isinstance(added, Failure)
    assert (added.todo.title, added.todo.due, added.todo.repeat) == (
        "sacar la basura",
        TUESDAY_EIGHT,
        WEEKLY,
    )


# --- the app's to-dos, listed with no word said (D-214) ---------------------------------


def test_the_app_s_to_dos_are_kept_as_the_last_listing_out_of_reach_of_words() -> None:
    tonight = todo(1, "pagar la luz", datetime(2026, 11, 18, 21, 0, tzinfo=BOGOTA))
    store = MemoryToDoStore("pending", todos=(tonight, todo(2, "comprar pan")))
    orfeo, notifier = keeping({}, store)
    shown = orfeo.todos_listed(ES, Session())
    assert not isinstance(shown, Failure)
    assert shown.relisted
    assert (shown.listing.id, shown.listing.listing) == (1, "todo_list")
    assert [one.item.label for one in shown.listing.items] == ["pagar la luz", "comprar pan"]
    assert shown.session.listing == shown.listing
    # Nobody heard it: "la uno" said reaches no number of it, a button naming it does.
    assert shown.session.open_listing(START) is None
    assert notifier.calls == []


def test_the_app_s_to_dos_leave_a_listing_the_voice_still_has_open() -> None:
    store = MemoryToDoStore("pending", todos=(todo(1, "comprar pan"),))
    orfeo, _ = keeping({}, store)
    mail = make_item()
    other = Listing(
        listing="mail_unread",
        items=(Listed(1, mail, Section.ALL),),
        count=1,
        language=ES,
        made=START,
        seen=START,
    )
    before = Session().listed(other)
    shown = orfeo.todos_listed(ES, before)
    assert not isinstance(shown, Failure)
    assert (shown.listing.id, shown.relisted, shown.session) == (0, False, before)
    clock = ManualClock()
    clock.advance(6 * 60)
    kept = replace(orfeo, clock=clock).todos_listed(ES, before)
    assert not isinstance(kept, Failure)
    assert (kept.listing.id, kept.relisted) == (2, True)


def test_the_app_s_to_dos_unchanged_keep_the_listing_and_its_id() -> None:
    store = MemoryToDoStore("pending", todos=(todo(1, "comprar pan"),))
    offers = FakeOfferLog(offers=True, counts={})
    orfeo, _ = keeping({"lista": heard(LIST)}, store, None, offers=offers)
    said = orfeo.run("lista").session
    shown = orfeo.todos_listed(ES, said)
    assert not isinstance(shown, Failure)
    assert (shown.listing, shown.relisted, shown.session) == (said.listing, False, said)
    store.todos[2] = todo(2, "pagar la luz")
    later = ManualClock()
    later.advance(60)
    again = replace(orfeo, clock=later).todos_listed(ES, said)
    assert not isinstance(again, Failure)
    assert (again.listing.id, again.relisted, again.listing.count) == (2, True, 2)
    assert said.listing is not None
    # Listed again as the to-dos changed, it keeps the age the voice gave it.
    assert again.listing.seen == said.listing.seen


def test_no_to_dos_are_an_empty_listing_and_none_kept_a_failure() -> None:
    orfeo, _ = keeping({}, MemoryToDoStore("pending"))
    shown = orfeo.todos_listed(ES, Session())
    assert not isinstance(shown, Failure)
    assert (shown.listing.count, shown.listing.items, shown.listing.id) == (0, (), 1)
    assert replace(orfeo, todos=None).todos_listed(ES, Session()) == Failure(
        "no to-dos are kept here"
    )
