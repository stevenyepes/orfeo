""" "Otra vez" after an action an MCP tool carried out on a held item (D-203): the history
records it under the utterance that carried it out, "¿y qué dice ese?", "bórralo", a
"confirmo", without the item; the session keeps the action, in memory only, for as long
as a focus item lasts, and "otra vez" repeats it on that same item while it is held."""

from collections.abc import Mapping
from dataclasses import replace

from orfeo.application.execute import Asked, Executor, Failed, Handled
from orfeo.application.mcp import McpServers
from orfeo.application.ports import McpClient, McpPins
from orfeo.domain.catalog import Catalog, Match
from orfeo.domain.focus import FOCUS_ITEM_WINDOW, HeldAction
from orfeo.domain.history import VIA_FOCUS, HistoryEntry, Outcome
from orfeo.domain.intent import Intent, MetaKind, Risk
from orfeo.domain.items import Item, Role
from orfeo.domain.language import Language
from orfeo.domain.listing import ItemAction, Listed, Listing, Section
from orfeo.domain.mcp import Json, McpBinding, McpUndo, ToolResult, ToolSpec, schema_hash
from orfeo.domain.plugins import Plugin, Setting
from orfeo.domain.providers import Trust
from orfeo.domain.session import Reverse, Session
from orfeo.domain.slots import ChoiceSlot, RefSlot
from tests.factories import (
    FOCUS_ACT,
    FOCUS_READ,
    ITEM_ACT,
    SAY,
    THREAD_KIND,
    VERB,
    make_focus_item,
    make_item,
)
from tests.fakes import (
    START,
    FixedPins,
    ManualClock,
    MemoryHistory,
    ScriptedNotifier,
    ScriptedServer,
)
from tests.unit.application.test_execute import REPEAT, executor, heard
from tests.unit.application.test_execute_act import CONFIRM
from tests.unit.application.test_execute_mcp import MAIL, AnySchema

THREAD = {"thread": RefSlot(name="thread", kind=THREAD_KIND)}
EXAMPLES = {Language.ES: ("lee el correo",), Language.EN: ("read the email",)}
READ = Intent(
    id="mail_read",
    risk=Risk.GREEN,
    action=McpBinding(tool="read_thread", args={"id": "{thread}"}),
    slots=THREAD,
    examples=EXAMPLES,
    acts_on=THREAD_KIND,
    role=Role.READ,
    offer={Language.ES: "Léeme «{item}»", Language.EN: "Read me «{item}»"},
    verb=VERB,
    say=SAY,
)
TRASH = Intent(
    id="mail_trash",
    risk=Risk.RED,
    action=McpBinding(tool="trash_thread", args={"id": "{thread}"}),
    slots=THREAD,
    examples=EXAMPLES,
    acts_on=THREAD_KIND,
    role=Role.TRASH,
)
MARK = Intent(
    id="mail_mark_read",
    risk=Risk.GREEN,
    action=McpBinding(
        tool="mark_read",
        args={"id": "{thread}"},
        undo=McpUndo(tool="mark_unread", args={"id": "{thread}"}),
    ),
    slots=THREAD,
    examples=EXAMPLES,
    acts_on=THREAD_KIND,
    role=Role.MARK_READ,
    offer={Language.ES: "Marca «{item}» leído", Language.EN: "Mark «{item}» read"},
    verb={Language.ES: "Leído", Language.EN: "Read"},
    say={Language.ES: "márcalo", Language.EN: "mark it"},
)
ACTING = replace(
    FOCUS_ACT,
    slots={
        "act": ChoiceSlot(
            name="act",
            phrases={
                Language.ES: {"bórralo": "trash", "márcalo": "mark_read"},
                Language.EN: {"trash it": "trash", "mark it": "mark_read"},
            },
        )
    },
)
INTENTS = (READ, TRASH, MARK)
OBJECT: dict[str, Json] = {"type": "object"}
TOOLS = ("read_thread", "trash_thread", "mark_read", "mark_unread")
LIVE = [ToolSpec(name, OBJECT) for name in TOOLS]
PINS: dict[str, str] = dict.fromkeys(TOOLS, schema_hash(OBJECT))
ITEM = make_item("t-81c2", "Factura de marzo")
OTHER = make_item("t-90aa", "Reunión del lunes")
TABLE = {
    "y qué dice ese": heard(FOCUS_READ),
    "bórralo": heard(ACTING, act="trash"),
    "márcalo": heard(ACTING, act="mark_read"),
    "confirmo": heard(CONFIRM),
    "otra vez": heard(REPEAT),
    "la uno a la basura": heard(ITEM_ACT, number="1", act="trash"),
}
READ_AGAIN = ("read_thread", {"id": "t-81c2"})
TRASHED = ("trash_thread", {"id": "t-81c2"})


def servers(server: ScriptedServer) -> McpServers:
    def connect(plugin: Plugin, table: Mapping[str, Setting]) -> tuple[McpClient, McpPins]:
        del plugin, table
        return server, FixedPins(PINS)

    built = McpServers(connect, AnySchema())
    built.assemble(dict.fromkeys((i.id for i in INTENTS), MAIL), {}, Catalog(INTENTS))
    return built


def mail(
    server: ScriptedServer,
    *,
    clock: ManualClock | None = None,
    history: MemoryHistory | None = None,
) -> Executor:
    built = executor(
        TABLE,
        catalog=(*INTENTS, ITEM_ACT),
        notifier=ScriptedNotifier(*(None,) * 6),
        history=history or MemoryHistory(),
    )
    return replace(built, confirms=True, mcp=servers(server), clock=clock or ManualClock())


def answering(calls: int) -> ScriptedServer:
    return ScriptedServer(LIVE, answers=[ToolResult(texts=("ok",))] * calls)


def focused_on(item: Item = ITEM) -> Session:
    return Session().focused_on(make_focus_item(item, at=START))


def listing_of(*items: Item, trash: bool = False) -> Listing:
    actions = (
        (ItemAction(Role.TRASH, "mail_trash", "Borrar", "bórralo", "bórrala", Risk.RED),)
        if trash
        else ()
    )
    return Listing(
        listing="mail_inbox",
        items=tuple(Listed(n, item, Section.ALL, actions) for n, item in enumerate(items, start=1)),
        count=len(items),
        language=Language.ES,
        made=START,
        seen=START,
        trust=Trust.LAN,
    )


NOT_HELD = (
    "No lo repito: aquello sobre lo que actuó ya no está en la lista ni es lo último que"
    + " leíste o elegiste. Elígelo otra vez."
)


def test_again_after_a_tool_s_read_of_the_focus_item_reads_that_item_again() -> None:
    server, history = answering(2), MemoryHistory()
    orfeo = mail(server, history=history)
    read = orfeo.run("y qué dice ese", focused_on())
    again = orfeo.run("otra vez", read.session).execution
    assert isinstance(again, Handled)
    assert (again.on, again.reached, again.via) == (ITEM, VIA_FOCUS, heard(REPEAT))
    assert server.calls == [READ_AGAIN] * 2


def test_the_item_a_tool_read_never_reaches_the_history() -> None:
    server, history = answering(3), MemoryHistory()
    orfeo = mail(server, history=history)
    read = orfeo.run("y qué dice ese", focused_on())
    again = orfeo.run("otra vez", read.session)
    orfeo.run("otra vez", again.session)
    assert server.calls == [READ_AGAIN] * 3
    assert [entry.intent_id for entry in history.entries] == ["focus_read", "repeat", "repeat"]
    assert all(entry.slots == {} for entry in history.entries)
    assert not [entry for entry in history.entries if "t-81c2" in repr(entry)]
    assert not [entry for entry in history.entries if "Factura" in repr(entry)]


def test_again_once_a_focus_item_would_have_ended_reads_nothing_and_says_why() -> None:
    server, clock = answering(1), ManualClock()
    orfeo = mail(server, clock=clock)
    read = orfeo.run("y qué dice ese", focused_on())
    clock.advance(FOCUS_ITEM_WINDOW.total_seconds())
    # The item is in focus again, picked anew: only the action kept has run out.
    refocused = read.session.focused_on(make_focus_item(ITEM, at=clock.now()))
    again = orfeo.run("otra vez", refocused).execution
    assert isinstance(again, Failed)
    assert again.shown == NOT_HELD
    assert str(again.failure) == (
        "cannot repeat mail_read: the mail.thread it acted on is no longer in focus or listed"
    )
    assert server.calls == [READ_AGAIN]


def test_again_after_the_focus_moved_off_the_item_reads_neither() -> None:
    server = answering(1)
    orfeo = mail(server)
    read = orfeo.run("y qué dice ese", focused_on())
    moved = read.session.focused_on(make_focus_item(OTHER, at=START))
    again = orfeo.run("otra vez", moved).execution
    assert isinstance(again, Failed)
    assert again.shown == NOT_HELD
    assert server.calls == [READ_AGAIN]


def test_again_reads_the_item_it_read_while_the_open_listing_still_numbers_it() -> None:
    server = answering(2)
    orfeo = mail(server)
    read = orfeo.run("y qué dice ese", focused_on())
    moved = read.session.listed(listing_of(OTHER, ITEM)).focused_on(
        make_focus_item(OTHER, at=START)
    )
    again = orfeo.run("otra vez", moved).execution
    assert isinstance(again, Handled)
    assert again.on == ITEM
    assert server.calls == [READ_AGAIN] * 2


def test_again_after_a_lost_session_says_it_was_for_orfeo_as_before() -> None:
    server = answering(1)
    orfeo = mail(server)
    orfeo.run("y qué dice ese", focused_on())
    again = orfeo.run("otra vez", focused_on()).execution
    assert isinstance(again, Failed)
    assert again.shown == "No puedo repetir eso: era algo para Orfeo."
    assert server.calls == [READ_AGAIN]


def test_again_on_a_red_tool_call_on_the_focus_item_asks_again_before_it_runs() -> None:
    server = answering(2)
    orfeo = mail(server)
    session = Session().listed(listing_of(ITEM, trash=True)).focused_on(make_focus_item(ITEM))
    held = orfeo.run("bórralo", session)
    assert isinstance(held.execution, Asked)
    confirmed = orfeo.run("confirmo", held.session)
    assert isinstance(confirmed.execution, Handled)
    assert server.calls == [TRASHED]
    again = orfeo.run("otra vez", confirmed.session)
    asked = again.execution
    assert isinstance(asked, Asked)
    assert asked.picked == "thread «Factura de marzo»"
    assert server.calls == [TRASHED]
    assert isinstance(orfeo.run("confirmo", again.session).execution, Handled)
    assert server.calls == [TRASHED] * 2


def test_again_on_a_red_tool_call_picked_by_number_asks_again_before_it_runs() -> None:
    server = answering(2)
    orfeo = mail(server)
    held = orfeo.run("la uno a la basura", Session().listed(listing_of(ITEM, trash=True)))
    asked = held.execution
    assert isinstance(asked, Asked)
    assert asked.picked == "thread «Factura de marzo»"
    confirmed = orfeo.run("confirmo", held.session)
    done = confirmed.execution
    assert isinstance(done, Handled)
    assert done.on == ITEM
    assert server.calls == [TRASHED]
    again = orfeo.run("otra vez", confirmed.session)
    assert isinstance(again.execution, Asked)
    assert server.calls == [TRASHED]
    assert isinstance(orfeo.run("confirmo", again.session).execution, Handled)
    assert server.calls == [TRASHED] * 2


def test_a_held_action_is_kept_by_the_session_alone() -> None:
    orfeo = mail(answering(1))
    read = orfeo.run("y qué dice ese", focused_on())
    kept = read.session.held_action
    assert kept is not None
    assert kept.match == Match(READ, {"thread": "t-81c2"}, "es", trust=kept.match.trust)
    assert kept.at == START


def test_again_never_repeats_a_kept_action_another_command_came_after() -> None:
    archived = HistoryEntry(
        at=START,
        text="archívalo",
        outcome=Outcome.RAN,
        intent_id="focus_act",
        language=Language.ES,
        detail=f"{VIA_FOCUS}; via mail_archive; called mcp mailspring:archive_thread",
        meta=MetaKind.FOCUS_ACT,
    )
    server = ScriptedServer(LIVE)
    orfeo = mail(server, history=MemoryHistory(archived))
    kept = HeldAction(Match(READ, {"thread": "t-81c2"}, "es"), START)
    again = orfeo.run("otra vez", focused_on().acted_held(kept)).execution
    assert isinstance(again, Failed)
    assert again.shown == "No puedo repetir eso: era algo para Orfeo."
    assert server.calls == []


def test_again_on_a_tool_s_write_through_a_verb_keeps_its_undo_for_deshaz() -> None:
    server = answering(2)
    orfeo = mail(server)
    marked = orfeo.run("márcalo", focused_on())
    assert isinstance(marked.execution, Handled)
    again = orfeo.run("otra vez", marked.session)
    done = again.execution
    assert isinstance(done, Handled)
    assert (done.on, done.via) == (ITEM, heard(REPEAT))
    assert server.calls == [("mark_read", {"id": "t-81c2"})] * 2
    assert again.session.kept == Reverse("mailspring", "mark_unread", {"id": "t-81c2"})
