"""Numbers pick listed items and verbs act on them (D-201, part 2): "la dos" makes the
item the focus item and says it back, "ábrelo" or "hecho" act on it through the
listing's action under its own risk, "muéstralos todos" shows the listing again, and
an action on an item renews the listing: to-dos listed again under a new id, any other
item marked in place under the same one."""

from dataclasses import replace

from orfeo.application.execute import Answered, Executor, Failed, Handled, Refused
from orfeo.application.ports import Reply
from orfeo.application.todos import StoredToDos
from orfeo.domain.catalog import Choice, Match
from orfeo.domain.history import VIA_FOCUS
from orfeo.domain.intent import Intent, Meta, MetaKind, Risk
from orfeo.domain.items import Need, Role
from orfeo.domain.language import Language
from orfeo.domain.listing import LISTING_WINDOW
from orfeo.domain.providers import Trust
from orfeo.domain.session import Completed, Postponed, Session
from orfeo.domain.todos import list_text
from tests.factories import FOCUS_ACT, FOCUS_READ, ITEM_ACT
from tests.fakes import (
    START,
    FakeOfferLog,
    ManualClock,
    MemoryToDoStore,
    RecordingPicks,
    ScriptedHandler,
    ScriptedNotifier,
)
from tests.unit.application.test_execute import MOVE, OPEN, executor, heard
from tests.unit.application.test_execute_listing import ITEMS, LISTED, THREAD
from tests.unit.application.test_execute_offers import CHOOSE, INBOX, LISTING, READ
from tests.unit.application.test_execute_todos import (
    ADD,
    CATALOG,
    LATER,
    LIST,
    NOW,
    TOMORROW_NINE,
    UNDO,
    bogota,
    todo,
)
from tests.unit.application.test_progress import CountingMatcher

LIST_PANEL = Intent(
    id="list_panel",
    risk=Risk.GREEN,
    action=Meta(MetaKind.LIST_PANEL),
    templates={Language.ES: ("muéstralos todos",), Language.EN: ("show them all",)},
)
__all__ = ["bogota"]
RED_READ = replace(READ, id="mail_burn", risk=Risk.RED, offer={}, verb={}, say={})


def mailing(
    *,
    reading: ScriptedHandler | None = None,
    log: FakeOfferLog | None = None,
    clock: ManualClock | None = None,
    catalog: tuple[Intent, ...] = (
        INBOX,
        READ,
        CHOOSE,
        ITEM_ACT,
        FOCUS_ACT,
        FOCUS_READ,
        LIST_PANEL,
    ),
    toasts: int = 3,
) -> Executor:
    table = {
        LISTING: heard(INBOX),
        "la uno": heard(CHOOSE, option="1"),
        "la dos": heard(CHOOSE, option="2"),
        "la tres": heard(CHOOSE, option="3"),
        "ábrelo": heard(FOCUS_ACT, act="read"),
        "hecho": heard(FOCUS_ACT, act="done"),
        "y qué dice ese": heard(FOCUS_READ),
        "la dos ábrela": heard(ITEM_ACT, number="2", act="read"),
        "muéstralos todos": heard(LIST_PANEL),
        "añade sal": heard(ADD, title="sal"),
    }
    built = executor(
        {said: found for said, found in table.items() if found.intent in catalog},
        catalog=catalog,
        notifier=ScriptedNotifier(*(None,) * toasts),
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


# --- a number picks an item -----------------------------------------------------------


def test_a_listing_says_how_to_pick_each_item_and_show_them_all() -> None:
    answered = mailing().run(LISTING).execution
    assert isinstance(answered, Answered)
    listing = answered.listing
    assert listing is not None
    assert [one.pick for one in listing.items] == ["uno", "dos"]
    assert listing.panel == "muéstralos todos"


def test_without_a_pick_or_panel_intent_a_listing_names_no_such_phrase() -> None:
    answered = mailing(catalog=(INBOX, READ, ITEM_ACT, FOCUS_ACT)).run(LISTING).execution
    assert isinstance(answered, Answered)
    listing = answered.listing
    assert listing is not None
    assert [one.pick for one in listing.items] == [None, None]
    assert listing.panel is None


def test_a_number_picks_its_item_says_it_back_and_runs_nothing() -> None:
    reading, clock = ScriptedHandler(), ManualClock()
    orfeo = mailing(reading=reading, clock=clock)
    listed = orfeo.run(LISTING)
    clock.advance(4 * 60)
    report = orfeo.run("la uno", listed.session)
    picked = report.execution
    assert isinstance(picked, Handled)
    assert (picked.on, picked.said, picked.detail) == (
        ITEMS[1],
        "«Contrato». ¿Ábrelo?",
        "picked item 1",
    )
    assert picked.match.trust is Trust.LAN
    assert reading.calls == []
    focus = report.session.focus_item
    assert focus is not None
    assert (focus.item, focus.trust) == (ITEMS[1], Trust.LAN)
    listing = report.session.listing
    assert listing is not None
    assert (listing.id, listing.seen) == (1, clock.now())
    assert report.relisted is None


def test_a_pick_takes_nothing_from_the_log() -> None:
    log = FakeOfferLog(offers=True, counts={})
    orfeo = mailing(log=log)
    listed = orfeo.run(LISTING)
    report = orfeo.run("la dos", listed.session)
    assert isinstance(report.execution, Handled)
    assert log.took == []


def test_a_number_past_the_listing_fails_saying_how_many_it_has() -> None:
    orfeo = mailing()
    listed = orfeo.run(LISTING)
    report = orfeo.run("la tres", listed.session)
    assert isinstance(report.execution, Failed)
    assert report.execution.told == "the list has 2 items, not 3"
    assert report.execution.shown == "La lista solo tiene 2."
    assert report.session.focus_item is None


def test_a_number_after_the_listing_s_window_picks_nothing() -> None:
    orfeo = mailing()
    listed = orfeo.run(LISTING)
    held = listed.session.listing
    assert held is not None
    old = replace(listed.session, listing=replace(held, seen=START - LISTING_WINDOW))
    report = orfeo.run("la uno", old)
    assert isinstance(report.execution, Failed)
    assert report.execution.told == (
        "no choice is open, and no list was shown in the last 5 minutes"
    )
    assert report.execution.shown == "No hay ninguna lista abierta."


def test_an_open_choice_takes_the_number_before_the_listing() -> None:
    orfeo = replace(mailing(), picks=RecordingPicks())
    listed = orfeo.run(LISTING)
    choice = Choice((heard(MOVE, ws=2), heard(OPEN, app="firefox")))
    session = listed.session.offer(choice, "mueve firefox", START)
    report = orfeo.run("la dos", session)
    assert isinstance(report.execution, Refused)
    assert report.execution.match.intent is OPEN
    assert report.session.focus_item is None


# --- a verb acts on the item picked ----------------------------------------------------


def test_a_verb_acts_on_the_picked_item_and_marks_it_in_place() -> None:
    log = FakeOfferLog(offers=True, takes=True, counts={})
    reading = ScriptedHandler(Reply("Ana: ¿firmas el contrato?"))
    orfeo = mailing(reading=reading, log=log)
    listed = orfeo.run(LISTING)
    picked = orfeo.run("la uno", listed.session)
    report = orfeo.run("ábrelo", picked.session)
    done = report.execution
    assert isinstance(done, Answered)
    assert [call.slots for call in reading.calls] == [{"thread": "t2"}]
    assert reading.calls[0].trust is Trust.LAN
    assert (done.on, done.reached) == (ITEMS[1], VIA_FOCUS)
    assert done.answer == "«Contrato». Ana: ¿firmas el contrato?"
    [took] = log.took
    assert (took.role, took.position, took.suggested, took.offer) == (Role.READ, 1, True, 1)
    marked = report.relisted
    assert marked is not None
    assert report.session.listing == marked
    assert [(one.n, one.acted) for one in marked.items] == [(1, Role.READ), (2, None)]
    assert marked.id == 1


def test_a_one_go_action_on_an_item_marks_it_in_place_too() -> None:
    log = FakeOfferLog(offers=True, takes=True, counts={})
    orfeo = mailing(reading=ScriptedHandler(Reply("Boletín de noviembre")), log=log)
    listed = orfeo.run(LISTING)
    report = orfeo.run("la dos ábrela", listed.session)
    marked = report.relisted
    assert marked is not None
    assert [one.acted for one in marked.items] == [None, Role.READ]


def test_a_verb_with_no_item_in_focus_fails_saying_why() -> None:
    report = mailing().run("ábrelo", Session())
    assert isinstance(report.execution, Failed)
    assert report.execution.told == (
        "focus_act acts on the item last read or picked, and none was in the last 5 minutes"
    )
    assert report.execution.shown == "No hay nada elegido: elige uno de la lista primero."


def test_a_verb_nothing_does_on_the_item_fails_naming_its_kind() -> None:
    orfeo = mailing()
    listed = orfeo.run(LISTING)
    picked = orfeo.run("la uno", listed.session)
    report = orfeo.run("hecho", picked.session)
    assert isinstance(report.execution, Failed)
    assert report.execution.told == "nothing does done on a mail.thread"


def test_a_verb_never_reaches_a_red_intent() -> None:
    orfeo = mailing(catalog=(INBOX, RED_READ, CHOOSE, ITEM_ACT, FOCUS_ACT))
    listed = orfeo.run(LISTING)
    picked = orfeo.run("la uno", listed.session)
    report = orfeo.run("ábrelo", picked.session)
    assert isinstance(report.execution, Failed)
    assert report.execution.told == "nothing does read on a mail.thread"
    assert report.execution.shown == "Eso no se puede hacer con este elemento."
    assert report.session.pending is None


def test_a_verb_outside_any_listing_acts_by_the_intent_of_its_role() -> None:
    reading = ScriptedHandler(Reply("Boletín de noviembre"))
    orfeo = mailing(reading=reading)
    listed = orfeo.run(LISTING)
    picked = orfeo.run("la dos", listed.session)
    alone = replace(picked.session, listing=None)
    report = orfeo.run("ábrelo", alone)
    assert isinstance(report.execution, Answered)
    assert [call.slots for call in reading.calls] == [{"thread": "t1"}]
    assert report.relisted is None


# --- a question pointing at the picked item (D-203) -----------------------------------


def test_a_question_pointing_at_the_picked_item_reads_it_said_back() -> None:
    log = FakeOfferLog(offers=True, takes=True, counts={})
    reading = ScriptedHandler(Reply("Ana: ¿firmas el contrato?"))
    orfeo = mailing(reading=reading, log=log)
    listed = orfeo.run(LISTING)
    picked = orfeo.run("la uno", listed.session)
    report = orfeo.run("y qué dice ese", picked.session)
    done = report.execution
    assert isinstance(done, Answered)
    assert [call.slots for call in reading.calls] == [{"thread": "t2"}]
    assert (done.on, done.reached) == (ITEMS[1], VIA_FOCUS)
    assert done.answer == "«Contrato». Ana: ¿firmas el contrato?"
    [took] = log.took
    assert (took.role, took.position) == (Role.READ, 1)


def test_with_nothing_in_focus_a_question_pointing_is_the_slot_llm_s_as_before() -> None:
    slot = CountingMatcher({"y qué dice ese": heard(INBOX)})
    reading = ScriptedHandler()
    orfeo = replace(mailing(reading=reading), slot=slot)
    report = orfeo.run("y qué dice ese", Session())
    assert isinstance(report.execution, Answered)
    assert report.execution.match.intent == INBOX
    assert slot.calls == ["y qué dice ese"]
    assert reading.calls == []
    assert mailing().run("y qué dice ese", Session()).execution is None


def test_with_an_item_in_focus_the_slot_llm_is_not_asked() -> None:
    slot = CountingMatcher({})
    log = FakeOfferLog(offers=True, takes=True, counts={})
    reading = ScriptedHandler(Reply("Boletín de noviembre"))
    orfeo = replace(mailing(reading=reading, log=log), slot=slot)
    listed = orfeo.run(LISTING)
    picked = orfeo.run("la dos", listed.session)
    assert isinstance(orfeo.run("y qué dice ese", picked.session).execution, Answered)
    assert slot.calls == []


# --- the listing in the panel ----------------------------------------------------------


def test_showing_the_listing_in_the_panel_renews_its_numbers() -> None:
    clock = ManualClock()
    orfeo = mailing(clock=clock)
    listed = orfeo.run(LISTING)
    clock.advance(4 * 60)
    report = orfeo.run("muéstralos todos", listed.session)
    assert isinstance(report.execution, Handled)
    assert report.execution.detail == "showed list 1 in the panel"
    listing = report.session.listing
    assert listing is not None
    assert listing.seen == clock.now()
    assert report.relisted is None


def test_with_no_listing_the_panel_has_nothing_to_show() -> None:
    report = mailing().run("muéstralos todos", Session())
    assert isinstance(report.execution, Failed)
    assert report.execution.told == "no list was shown in the last 5 minutes"
    assert report.execution.shown == "No hay ninguna lista abierta."


# --- to-dos listed again ---------------------------------------------------------------

TODO_PICK = {
    "lista": heard(LIST),
    "la uno": heard(CHOOSE, option="1"),
    "hecho": heard(FOCUS_ACT, act="done"),
    "mañana": heard(LATER),
    "la uno hecha": heard(ITEM_ACT, number="1", act="done"),
    "la dos": heard(CHOOSE, option="2"),
    "deshaz": heard(UNDO),
    "añade sal": heard(ADD, title="sal"),
    "muéstralos todos": heard(LIST_PANEL),
}


def todos(store: MemoryToDoStore, log: FakeOfferLog | None = None, toasts: int = 4) -> Executor:
    built = executor(
        TODO_PICK,
        catalog=(*CATALOG, FOCUS_ACT, LIST_PANEL),
        notifier=ScriptedNotifier(*(None,) * toasts),
    )
    clock = ManualClock()
    return replace(
        built,
        clock=clock,
        todos=StoredToDos(clock, store),
        confirms=True,
        offer_log=log or FakeOfferLog(offers=True, takes=True, counts={}),
    )


def test_a_to_do_done_from_its_listing_lists_the_rest_again_under_a_new_id() -> None:
    pan, luz = todo(1, "comprar pan"), todo(2, "pagar la luz")
    store = MemoryToDoStore("pending", "done", "get", todos=(pan, luz))
    orfeo = todos(store)
    listed = orfeo.run("lista")
    assert isinstance(listed.execution, Answered)
    assert listed.execution.answer == list_text((pan, luz), NOW, Language.ES)
    picked = orfeo.run("la uno", listed.session)
    report = orfeo.run("hecho", picked.session)
    done = report.execution
    assert isinstance(done, Handled)
    assert done.kept == Completed(1)
    again = report.relisted
    assert again is not None
    assert again.id == 2
    assert [(one.n, one.item.label) for one in again.items] == [(1, "pagar la luz")]
    assert report.session.listing == again


def test_a_to_do_put_off_from_its_listing_is_listed_again_with_its_new_time() -> None:
    pan, luz = todo(1, "comprar pan"), todo(2, "pagar la luz")
    store = MemoryToDoStore("pending", "get", "postpone", todos=(pan, luz))
    log = FakeOfferLog(offers=True, takes=True, counts={})
    orfeo = todos(store, log)
    listed = orfeo.run("lista")
    picked = orfeo.run("la uno", listed.session)
    report = orfeo.run("mañana", picked.session)
    done = report.execution
    assert isinstance(done, Handled)
    assert done.kept == Postponed(1)
    again = report.relisted
    assert again is not None
    assert [(one.item.label, one.item.due_at) for one in again.items] == [
        ("comprar pan", TOMORROW_NINE),
        ("pagar la luz", None),
    ]
    [took] = log.took
    assert (took.role, took.position) == (Role.LATER, 1)


def test_the_last_to_do_done_leaves_the_listing_empty_under_a_new_id() -> None:
    pan = todo(1, "comprar pan")
    store = MemoryToDoStore("pending", "done", "get", todos=(pan,))
    orfeo = todos(store)
    listed = orfeo.run("lista")
    report = orfeo.run("la uno hecha", listed.session)
    emptied = report.relisted
    assert emptied is not None
    assert (emptied.id, emptied.items, emptied.count) == (2, (), 0)


def test_a_listed_item_s_need_is_kept_when_marked() -> None:
    log = FakeOfferLog(offers=True, takes=True, counts={})
    orfeo = mailing(reading=ScriptedHandler(Reply("Ana")), log=log)
    listed = orfeo.run(LISTING)
    report = orfeo.run("la dos ábrela", listed.session)
    marked = report.relisted
    assert marked is not None
    assert [one.item.need for one in marked.items] == [Need.RESPOND, Need.NONE]
    assert {one.item.kind for one in marked.items} == {THREAD}


def test_a_match_with_no_listing_changes_none() -> None:
    report = mailing().run(LISTING, Session())
    assert report.relisted is None
    assert isinstance(report.execution, Answered)
    assert isinstance(report.execution.match, Match)


def test_undoing_a_to_do_done_from_its_listing_lists_it_again_under_a_new_id() -> None:
    pan, luz = todo(1, "comprar pan"), todo(2, "pagar la luz")
    store = MemoryToDoStore("pending", "done", "get", "reopen", todos=(pan, luz))
    orfeo = todos(store)
    listed = orfeo.run("lista")
    done = orfeo.run("la uno hecha", listed.session)
    report = orfeo.run("deshaz", done.session)
    assert isinstance(report.execution, Handled)
    assert report.execution.detail == "undo of todo_done: reopened to-do 1"
    again = report.relisted
    assert again is not None
    assert again.id == 3
    assert [one.item.label for one in again.items] == ["comprar pan", "pagar la luz"]
    assert report.session.listing == again
    picked = orfeo.run("la dos", report.session)
    assert isinstance(picked.execution, Handled)
    assert picked.execution.on == luz.item(NOW)
    stale = replace(orfeo, button=True, shown=2).run("la uno hecha", report.session)
    assert isinstance(stale.execution, Failed)
    assert stale.execution.told == "list 2 was replaced by a newer one"
    assert store.todos[1].open


def test_undoing_a_to_do_put_off_from_its_listing_lists_it_again_with_its_old_time() -> None:
    pan, luz = todo(1, "comprar pan"), todo(2, "pagar la luz")
    store = MemoryToDoStore("pending", "get", "postpone", "unpostpone", todos=(pan, luz))
    orfeo = todos(store)
    listed = orfeo.run("lista")
    picked = orfeo.run("la uno", listed.session)
    put_off = orfeo.run("mañana", picked.session)
    report = orfeo.run("deshaz", put_off.session)
    again = report.relisted
    assert again is not None
    assert again.id == 3
    assert [(one.item.label, one.item.due_at) for one in again.items] == [
        ("comprar pan", None),
        ("pagar la luz", None),
    ]


def test_a_to_do_added_by_voice_lists_the_open_to_dos_again() -> None:
    pan = todo(1, "comprar pan")
    store = MemoryToDoStore("pending", "add", "get", "remove", todos=(pan,))
    orfeo = todos(store)
    listed = orfeo.run("lista")
    report = orfeo.run("añade sal", listed.session)
    again = report.relisted
    assert again is not None
    assert (again.id, [one.item.label for one in again.items]) == (2, ["comprar pan", "sal"])
    undone = orfeo.run("deshaz", report.session)
    back = undone.relisted
    assert back is not None
    assert (back.id, [one.item.label for one in back.items]) == (3, ["comprar pan"])


def test_a_to_do_added_with_a_mail_listing_open_leaves_that_listing() -> None:
    clock = ManualClock()
    store = MemoryToDoStore("add")
    orfeo = replace(
        mailing(clock=clock, catalog=(INBOX, READ, CHOOSE, ITEM_ACT, FOCUS_ACT, ADD)),
        todos=StoredToDos(clock, store),
    )
    listed = orfeo.run(LISTING)
    report = orfeo.run("añade sal", listed.session)
    assert isinstance(report.execution, Handled)
    assert report.relisted is None
    assert report.session.listing == listed.session.listing


def test_the_panel_shows_the_to_dos_as_they_are_now_under_a_new_id() -> None:
    pan, luz = todo(1, "comprar pan"), todo(2, "pagar la luz")
    store = MemoryToDoStore("pending", todos=(pan,))
    orfeo = todos(store)
    listed = orfeo.run("lista")
    store.todos[2] = luz
    report = orfeo.run("muéstralos todos", listed.session)
    assert isinstance(report.execution, Handled)
    assert report.execution.detail == "showed list 2 in the panel"
    again = report.relisted
    assert again is not None
    assert report.session.listing == again
    assert (again.id, [one.item.label for one in again.items]) == (
        2,
        ["comprar pan", "pagar la luz"],
    )
    stale = replace(orfeo, button=True, shown=1).run("la uno", report.session)
    assert isinstance(stale.execution, Failed)
    assert stale.execution.told == "list 1 was replaced by a newer one"


def test_the_panel_keeps_a_to_do_listing_that_has_not_changed() -> None:
    store = MemoryToDoStore("pending", todos=(todo(1, "comprar pan"),))
    orfeo = todos(store)
    listed = orfeo.run("lista")
    report = orfeo.run("muéstralos todos", listed.session)
    assert isinstance(report.execution, Handled)
    assert report.execution.detail == "showed list 1 in the panel"
    assert report.relisted is None
    listing = report.session.listing
    assert listing is not None
    assert listing.id == 1


def test_a_voice_change_past_the_window_lists_the_to_dos_again_for_the_panel() -> None:
    pan = todo(1, "comprar pan")
    store = MemoryToDoStore("pending", "add", todos=(pan,))
    orfeo = todos(store)
    listed = orfeo.run("lista")
    assert isinstance(orfeo.clock, ManualClock)
    orfeo.clock.advance(LISTING_WINDOW.total_seconds() + 60)
    report = orfeo.run("añade sal", listed.session)
    again = report.relisted
    assert again is not None
    assert (again.id, [one.item.label for one in again.items]) == (2, ["comprar pan", "sal"])
    assert report.session.listing == again
    # Words still reach no listing past its window: the panel's buttons do.
    spoken = orfeo.run("la uno", report.session)
    assert isinstance(spoken.execution, Failed)
    assert spoken.execution.told == "no choice is open, and no list was shown in the last 5 minutes"
    pressed = replace(orfeo, button=True, shown=2).run("la dos", report.session)
    assert isinstance(pressed.execution, Handled)
    assert pressed.execution.detail == "picked item 2"
    stale = replace(orfeo, button=True, shown=1).run("la uno", report.session)
    assert isinstance(stale.execution, Failed)
    assert stale.execution.told == "list 1 was replaced by a newer one"


def test_a_voice_change_past_the_window_leaves_a_mail_listing_as_it_was() -> None:
    clock = ManualClock()
    store = MemoryToDoStore("add")
    orfeo = replace(
        mailing(clock=clock, catalog=(INBOX, READ, CHOOSE, ITEM_ACT, FOCUS_ACT, ADD)),
        todos=StoredToDos(clock, store),
    )
    listed = orfeo.run(LISTING)
    clock.advance(LISTING_WINDOW.total_seconds() + 60)
    report = orfeo.run("añade sal", listed.session)
    assert report.relisted is None
    assert report.session.listing == listed.session.listing


def test_undoing_the_add_of_the_only_open_to_do_lists_none() -> None:
    pan = todo(1, "comprar pan")
    store = MemoryToDoStore("pending", "done", "add", "get", "remove", todos=(pan,))
    orfeo = todos(store, toasts=6)
    listed = orfeo.run("lista")
    done = orfeo.run("la uno hecha", listed.session)
    added = orfeo.run("añade sal", done.session)
    assert added.relisted is not None
    assert [one.item.label for one in added.relisted.items] == ["sal"]
    report = orfeo.run("deshaz", added.session)
    assert isinstance(report.execution, Handled)
    emptied = report.relisted
    assert emptied is not None
    assert added.relisted.id < emptied.id
    assert (emptied.items, emptied.count) == ((), 0)
    assert report.session.listing == emptied
    picked = orfeo.run("la uno", report.session)
    assert isinstance(picked.execution, Failed)
    assert picked.execution.shown == "La lista está vacía."
    back = orfeo.run("añade sal", report.session)
    assert back.relisted is not None
    assert [one.item.label for one in back.relisted.items] == ["sal"]
