"""A plan's step that picked items behind the daemon (D-178): asked with the items it
picked, marked `picked` on its `step` event, its answer and the status, over fakes. And
what a UI's card is told of items (D-195, D-201): the item an action was on, on events
only, and no offers."""

import asyncio
from collections.abc import Callable
from dataclasses import replace
from datetime import date, time, timedelta
from pathlib import Path

import pytest

from orfeo.application.execute import Answered, Asked, Executor, Failed, Handled, Ran
from orfeo.application.ports import Failure, Json, PlanDone, PlanLook, PlanStep
from orfeo.domain.agent import Course
from orfeo.domain.catalog import Layer, Match
from orfeo.domain.dates import Every
from orfeo.domain.intent import Command, Intent, Meta, MetaKind, Risk
from orfeo.domain.items import Item, Need, Role
from orfeo.domain.language import Language
from orfeo.domain.listing import LISTING_WINDOW, ItemAction, Listed, Listing, Section
from orfeo.domain.repeats import Recurrence
from orfeo.domain.session import Session
from orfeo.domain.slots import RefSlot
from orfeo.domain.todos import TODO_ITEM_KIND
from orfeo.entrypoints.daemon import focused_on, listing_body, outcome, ui_fields
from tests.factories import THREAD_KIND, make_item, make_offer, make_offer_set, make_reader
from tests.fakes import START, MemoryHistory, ScriptedChat, ScriptedNotifier, ScriptedRunner
from tests.integration.daemon_harness import (
    Client,
    ask,
    events_named,
    factory,
    running,
    until_event,
    write_plugin,
)
from tests.integration.test_daemon_llm import slot_of

ROUTED: Json = {"intent": "act", "alternative": "none", "language": "es"}
REQUEST = "archiva el correo de la factura"
ARCHIVE = Intent(
    id="mail_archive",
    risk=Risk.GREEN,
    action=Command(("true",)),
    slots={"thread": RefSlot(name="thread")},
    examples={Language.ES: ("archiva el correo",), Language.EN: ("archive the mail",)},
)


@pytest.fixture
def sock(private_runtime: Path) -> Path:
    return private_runtime / "orfeo" / "orfeo.sock"


@pytest.fixture
def plugin(tmp_path: Path) -> Path:
    return write_plugin(tmp_path)


class Picks:
    """A planner whose plan already listed the inbox, and picks its first item."""

    def budget(self) -> float | None:
        return 30.0

    def turn(self, course: Course) -> PlanStep | PlanLook | PlanDone | Failure:
        if course.actions:
            return PlanDone("Hecho.")
        found = Match(ARCHIVE, {"thread": "t-81c2"}, "es", Layer.AGENT)
        return PlanStep(found, picked=("thread",))


def build(plugin: Path) -> Callable[[], Executor]:
    return factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(None, None, None),
        history=MemoryHistory(),
        slot=slot_of(ScriptedChat(ROUTED)),
        planner=Picks(),
    )


def test_a_picked_step_is_asked_naming_the_item(plugin: Path, sock: Path) -> None:
    async def scenario() -> None:
        async with running(build(plugin), sock):
            client = await Client.connect(sock)
            assert (await client.ask({"cmd": "subscribe"}))["ok"]
            asked = await ask(sock, {"cmd": "transcript", "text": REQUEST})
            seen = await until_event(client, "pending")
            seen = [event for event in seen if event["event"] != "inbox"]
            assert events_named(seen) == ["heard", "planning", "step", "pending"]
            held = seen[2]
            assert (held["intent"], held["outcome"], held["picked"]) == (
                "mail_archive",
                "pending",
                True,
            )
            assert "looked" not in held
            assert (asked["outcome"], asked["picked"]) == ("pending", True)
            assert str(asked["detail"]).endswith("thread «t-81c2»")
            status = await ask(sock, {"cmd": "status"})
            match status["pending"]:
                case {"action": str() as action}:
                    assert action.endswith("thread «t-81c2»")
                case other:
                    pytest.fail(f"no pending action: {other!r}")
            assert (await ask(sock, {"cmd": "cancel"}))["ok"]
            await client.close()

    asyncio.run(scenario())


LISTING = Match(make_reader("mail_unread"), {}, "es")
READ = Match(make_reader(), {"thread": "t1"}, "es")
OFFERS = make_offer_set(
    make_offer(take="la uno"),
    make_offer(
        make_item("t2", "Alertas"),
        role=Role.ARCHIVE,
        intent="mail_archive",
        position=1,
        text="Archiva «Alertas»",
        take="la dos",
        risk=Risk.YELLOW,
    ),
)


def test_offers_reach_no_card_and_the_item_only_the_card() -> None:
    listed = Answered(LISTING, "correos sin leer", "Tienes 2 correos.", offers=OFFERS)
    read = Answered(READ, "la uno", "Hola…", on=make_item())
    assert {"offers", "offers_seconds"}.isdisjoint(ui_fields(listed, Session()))
    assert {"offers", "offers_seconds", "item"}.isdisjoint(outcome(listed) | outcome(read))
    assert ui_fields(Answered(LISTING, "correos", "Ninguno."), Session()) == {}


def test_an_action_on_an_item_names_it_by_its_label() -> None:
    item = make_item("t-81c2", "Factura de octubre")
    acted = (
        Ran(READ, ("true",), on=item),
        Handled(READ, "hecho", on=item),
        Failed(READ, None, Failure("sin red"), on=item),
        Answered(READ, "la uno", "Hola…", on=item),
    )
    assert [ui_fields(done, Session()).get("item") for done in acted] == ["Factura de octubre"] * 4
    assert "item" not in ui_fields(Ran(READ, ("true",)), Session())


def test_a_red_card_is_told_when_its_detail_only_repeats_the_call() -> None:
    logout = Match(make_reader("logout", risk=Risk.RED), {}, "en")
    argv = ("hyprctl", "dispatch", "hl.dsp.exit()")
    asked = Asked(logout, argv)
    assert outcome(asked)["detail"] == "logout: hyprctl dispatch 'hl.dsp.exit()'"
    assert ui_fields(asked, Session())["detail_is_argv"] is True
    summary = replace(asked, summary="logs you out")
    assert "detail_is_argv" not in ui_fields(summary, Session())
    picked = replace(asked, picked="thread «Contrato»")
    assert "detail_is_argv" not in ui_fields(picked, Session())


def test_a_red_action_s_question_in_words_reaches_the_card_only() -> None:
    trash = Match(make_reader("mail_trash", risk=Risk.RED), {"thread": "t1"}, "es")
    summary = 'mailspring trash_threads: threadIds ["t1"]'
    asked = Asked(trash, None, summary=summary, ask="¿Mandar «Contrato» a la papelera?")
    assert ui_fields(asked, Session())["ask"] == "¿Mandar «Contrato» a la papelera?"
    assert "ask" not in outcome(asked)
    assert outcome(asked)["detail"] == f"mail_trash: {summary}"
    assert "ask" not in ui_fields(replace(asked, ask=None), Session())


def test_a_failure_says_in_the_users_words_what_went_wrong_and_keeps_its_detail() -> None:
    gone = Failure("list 4 was replaced by a newer one", said="Esa lista ya cambió: usa la nueva.")
    english = replace(READ, language="en")
    told = (
        Failed(READ, None, gone),
        Failed(english, None, Failure("the list has 4 items, not 9", said="The list has only 4.")),
        Failed(READ, None, Failure("sin red")),
        Failed(english, None, Failure("sin red")),
    )
    assert [(ui_fields(f, Session())["say"], ui_fields(f, Session())["lang"]) for f in told] == [
        ("Esa lista ya cambió: usa la nueva.", "es"),
        ("The list has only 4.", "en"),
        ("No se pudo hacer.", "es"),
        ("That didn't work.", "en"),
    ]
    assert outcome(told[0])["detail"] == "list 4 was replaced by a newer one"
    assert "say" not in outcome(told[0])


def test_an_undo_says_what_it_took_back_on_the_card_only() -> None:
    undo = Match(Intent(id="undo", risk=Risk.GREEN, action=Meta(MetaKind.UNDO)), {}, "es")
    undone = Handled(undo, "undo of todo_done: reopened to-do 4", told="Reabierto: «pasaporte»")
    assert ui_fields(undone, Session())["say"] == "Reabierto: «pasaporte»"
    assert "say" not in outcome(undone)
    assert "say" not in ui_fields(Handled(undo, "hecho"), Session())


TODO = Item(
    "7", "Pagar el arriendo", TODO_ITEM_KIND, need=Need.DO, due_at=START + timedelta(hours=1)
)
MAIL = Item("t2", "Contrato", THREAD_KIND, need=Need.RESPOND, glance="Ana: ¿firmas?")
DONE = ItemAction(Role.DONE, "todo_done", "Hecho", "hecho", "la uno hecha", Risk.GREEN, True)
LISTED = Listing(
    listing="todo_list",
    items=(
        Listed(1, TODO, Section.TODAY, (DONE,), pick="la uno"),
        Listed(2, MAIL, Section.ASKS, pick="la dos"),
    ),
    count=7,
    language=Language.ES,
    made=START,
    seen=START,
    panel="muéstralos todos",
)


def test_a_listing_is_numbered_for_the_card_with_its_actions_and_sections() -> None:
    session = Session().listed(LISTED)
    shown = ui_fields(Answered(LISTING, "pendientes", "Tienes 7.", listing=LISTED), session)
    assert shown["listing"] == {
        "id": 1,
        "intent": "todo_list",
        "lang": "es",
        "count": 7,
        "seconds": 300,
        "panel": "muéstralos todos",
        "sections": [{"key": "today", "label": "Hoy"}, {"key": "asks", "label": "Te piden algo"}],
        "items": [
            {
                "n": 1,
                "label": "Pagar el arriendo",
                "kind": TODO_ITEM_KIND,
                "section": "today",
                "need": "do",
                "important": False,
                "due": "10:00",
                "from": None,
                "origin": None,
                "repeat": None,
                "glance": None,
                "acted": None,
                "pick": "la uno",
                "actions": [
                    {
                        "role": "done",
                        "label": "Hecho",
                        "say": "hecho",
                        "take": "la uno hecha",
                        "risk": "green",
                        "suggested": True,
                    }
                ],
            },
            {
                "n": 2,
                "label": "Contrato",
                "kind": THREAD_KIND,
                "section": "asks",
                "need": "respond",
                "important": False,
                "due": None,
                "from": None,
                "origin": None,
                "repeat": None,
                "glance": "Ana: ¿firmas?",
                "acted": None,
                "pick": "la dos",
                "actions": [],
            },
        ],
    }


def test_a_to_do_kept_from_a_mail_says_so_for_the_panel_s_tab() -> None:
    kept = replace(TODO, origin="mail.thread")
    body = listing_body(replace(LISTED, items=(Listed(1, kept, Section.TODAY),)))
    match body["items"]:
        case [{"origin": "mail.thread"}]:
            pass
        case other:
            pytest.fail(f"unexpected items {other!r}")


def test_a_to_do_that_comes_back_says_how_often_in_the_listing_s_language() -> None:
    weekly = Recurrence(Every.WEEKS, 1, time(8), date(2026, 11, 24), frozenset({1}))
    kept = replace(TODO, repeat=weekly)
    body = listing_body(replace(LISTED, items=(Listed(1, kept, Section.TODAY),)))
    match body["items"]:
        case [{"repeat": "cada martes", "due": "10:00"}]:
            pass
        case other:
            pytest.fail(f"unexpected items {other!r}")


def test_a_listing_not_held_by_the_session_has_no_id_yet() -> None:
    shown = ui_fields(Answered(LISTING, "pendientes", "Tienes 7.", listing=LISTED), Session())
    match shown["listing"]:
        case {"id": 0}:
            pass
        case other:
            pytest.fail(f"unexpected listing {other!r}")


def test_a_listing_and_its_glances_are_for_the_card_not_the_response() -> None:
    listed = Answered(LISTING, "pendientes", "Tienes 7.", listing=LISTED)
    assert "listing" not in outcome(listed)
    assert "¿firmas?" not in repr(outcome(listed))


def test_an_item_acted_on_is_marked_for_the_card() -> None:
    body = listing_body(LISTED.marked(2, Role.READ, START))
    match body["items"]:
        case [{"acted": None}, {"acted": "read"}]:
            pass
        case other:
            pytest.fail(f"unexpected items {other!r}")


def test_the_item_picked_is_focused_only_while_the_open_listing_numbers_it() -> None:
    session = Session().listed(LISTED)
    picked = Handled(LISTING, "picked item 2", on=MAIL)
    assert focused_on(picked, session, START) == {"listing": 1, "n": 2}
    gone = Item("t9", "Otro", THREAD_KIND)
    assert focused_on(Handled(LISTING, "x", on=gone), session, START) is None
    assert focused_on(Failed(LISTING, None, Failure("x"), on=MAIL), session, START) is None
    assert focused_on(picked, session, START + LISTING_WINDOW) is None
    assert focused_on(picked, Session(), START) is None


def test_the_panel_is_opened_with_the_listing_only_by_list_panel() -> None:
    session = Session().listed(LISTED)
    panel = Intent(
        id="list_panel",
        risk=Risk.GREEN,
        action=Meta(MetaKind.LIST_PANEL),
        templates={Language.ES: ("x",), Language.EN: ("x",)},
    )
    shown = ui_fields(Handled(Match(panel, {}, "es"), "showed list 1 in the panel"), session)
    match shown["panel"]:
        case {"kind": "list", "listing": {"id": 1, "intent": "todo_list"}}:
            pass
        case other:
            pytest.fail(f"unexpected panel {other!r}")
    assert "panel" not in ui_fields(Handled(Match(panel, {}, "es"), "x"), Session())


def test_what_a_handler_noted_about_how_it_ran_is_in_the_outcome() -> None:
    noted = Ran(READ, ("xdg-open", "https://www.netflix.com/"), note="Abrí www.netflix.com.")
    assert outcome(noted)["note"] == "Abrí www.netflix.com."
    assert "note" not in outcome(Ran(READ, ("true",)))
