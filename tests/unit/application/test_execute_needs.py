"""A listing whose needs the reader reads (D-196): each item glanced at through its
plugin's read intent and read for its need, the overview by need said when every item
read has one, offers made for what the items ask; never in a plan's step, and exactly
as before without a reader."""

import json
import logging
from collections.abc import Mapping
from dataclasses import replace

import pytest

from orfeo.application.chain import ModelChain
from orfeo.application.execute import Acted, Answered, Executor
from orfeo.application.mcp import McpServers
from orfeo.application.ports import McpClient, McpPins, PlanDone, Working
from orfeo.domain.catalog import Catalog
from orfeo.domain.intent import Intent, Risk
from orfeo.domain.items import Need, Role
from orfeo.domain.language import Language
from orfeo.domain.mcp import (
    ItemsMap,
    Json,
    McpBinding,
    NeedReader,
    Projection,
    ResultMap,
    ToolResult,
    ToolSpec,
    schema_hash,
)
from orfeo.domain.offers import NeedsBy, OffersMade
from orfeo.domain.plugins import Plugin, Setting
from orfeo.domain.slots import RefSlot
from tests.factories import ITEM_ACT, SAY, THREAD_KIND, VERB
from tests.fakes import (
    FakeOfferLog,
    FixedPins,
    MemoryHistory,
    RecordingProgress,
    ScriptedChat,
    ScriptedNotifier,
    ScriptedServer,
    chain_of,
)
from tests.unit.application.test_execute import executor, heard
from tests.unit.application.test_execute_act import ACT, PlanWatch, ScriptedPlanner
from tests.unit.application.test_execute_mcp import MAIL, AnySchema, plan_step
from tests.unit.application.test_reader import answer, reader

EXAMPLES = {Language.ES: ("¿tengo correo?",), Language.EN: ("any mail?",)}
REPLY = {Language.ES: "{count} sin leer: {list}", Language.EN: "{count} unread: {list}"}
NEEDS = {
    Language.ES: "Correos sin leer: {count}. {needs} {asking}",
    Language.EN: "Unread mail: {count}. {needs} {asking}",
}
ITEMS = ItemsMap(
    path="[*]",
    id="id",
    label="{subject}",
    kind=THREAD_KIND,
    need=NeedReader(version="lastMessageReceivedTimestamp"),
)
UNREAD = Intent(
    id="mail_unread",
    risk=Risk.GREEN,
    action=McpBinding(
        tool="search_mail",
        args={"unread": True},
        result=ResultMap(items=ITEMS, reply=REPLY, reply_needs=NEEDS),
    ),
    examples=EXAMPLES,
    acts_on=THREAD_KIND,
    role=Role.LIST,
)
READ = Intent(
    id="mail_read",
    risk=Risk.GREEN,
    action=McpBinding(
        tool="get_thread",
        args={"threadId": "{thread}"},
        result=ResultMap(
            glance=Projection(path="messages[*]", each="{from.0.name}: {snippet}", last=1)
        ),
    ),
    slots={"thread": RefSlot(name="thread", kind=THREAD_KIND)},
    examples=EXAMPLES,
    acts_on=THREAD_KIND,
    role=Role.READ,
    serves=frozenset({Need.RESPOND, Need.READ}),
    offer={Language.ES: "Léeme «{item}»", Language.EN: "Read me «{item}»"},
    verb=VERB,
    say=SAY,
)
INTENTS = (UNREAD, READ, ITEM_ACT)
OBJECT: dict[str, Json] = {"type": "object"}
LIVE = [ToolSpec("search_mail", OBJECT), ToolSpec("get_thread", OBJECT)]
PINS: dict[str, str] = dict.fromkeys(("search_mail", "get_thread"), schema_hash(OBJECT))
THREADS: list[dict[str, str]] = [
    {"id": "t1", "subject": "Boletín", "lastMessageReceivedTimestamp": "1700"},
    {"id": "t2", "subject": "Contrato", "lastMessageReceivedTimestamp": "1701"},
]
LISTED = ToolResult(texts=(json.dumps(THREADS),))
OLD_REPLY = "2 sin leer: Boletín; Contrato"


def thread_of(sender: str, snippet: str) -> ToolResult:
    message: Json = {"from": [{"name": sender}], "snippet": snippet}
    return ToolResult({"messages": [message]})


GLANCES = [thread_of("Boletín", "Novedades de la semana"), thread_of("Ana", "¿Firmas?")]


def servers(server: ScriptedServer) -> McpServers:
    def connect(plugin: Plugin, table: Mapping[str, Setting]) -> tuple[McpClient, McpPins]:
        del plugin, table
        return server, FixedPins(PINS)

    built = McpServers(connect, AnySchema())
    built.assemble(dict.fromkeys((i.id for i in INTENTS), MAIL), {}, Catalog(INTENTS))
    return built


def listing(
    server: ScriptedServer,
    chain: ModelChain | None,
    *,
    log: FakeOfferLog | None = None,
    progress: RecordingProgress | None = None,
    with_reader: bool = True,
    planner: ScriptedPlanner | None = None,
) -> Executor:
    built = executor(
        {"x": heard(UNREAD), "lee y resume": heard(ACT)},
        catalog=(*INTENTS, ACT),
        notifier=ScriptedNotifier(None),
    )
    return replace(
        built,
        mcp=servers(server),
        reader=reader(chain) if with_reader else None,
        offer_log=log or FakeOfferLog(offers=True, counts={}),
        progress=progress,
        planner=planner,
    )


def test_a_listing_read_whole_says_its_overview_and_offers_what_asks() -> None:
    server = ScriptedServer(LIVE, answers=[LISTED, *GLANCES])
    chat = ScriptedChat(answer(Need.NONE), answer(Need.RESPOND))
    log, progress = FakeOfferLog(offers=True, counts={}), RecordingProgress(lambda: len(chat.calls))
    done = listing(server, chain_of(chat), log=log, progress=progress).run("x").execution
    assert isinstance(done, Answered)
    assert done.answer == (
        "Correos sin leer: 2. 1 te pide algo; el otro es un aviso. Te piden algo: «Contrato»."
    )
    assert [item.need for item in done.items] == [Need.NONE, Need.RESPOND]
    assert done.offers is not None
    [offer] = done.offers.offers
    assert (offer.intent, offer.item.id) == ("mail_read", "t2")
    assert done.offers.needs_by is NeedsBy.READER
    assert progress.seen == [(Working.READER, 0)]
    assert [call[0] for call in server.calls] == ["search_mail", "get_thread", "get_thread"]
    assert [item.glance for item in done.items] == [
        "Boletín: Novedades de la semana",
        "Ana: ¿Firmas?",
    ]
    assert [replace(made, items=()) for made in log.made] == [
        OffersMade(
            at=done.offers.at,
            listing="mail_unread",
            language=Language.ES,
            needs=((Need.NONE, False), (Need.RESPOND, False)),
            offers=((Role.READ, "mail_read", THREAD_KIND, 1, Risk.GREEN),),
            needs_by=NeedsBy.READER,
        )
    ]


def test_a_listing_said_again_shows_the_kept_glances_and_records_none_of_them(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    server = ScriptedServer(LIVE, answers=[LISTED, *GLANCES, LISTED])
    chat = ScriptedChat(answer(Need.NONE), answer(Need.RESPOND))
    log = FakeOfferLog(offers=True, counts={})
    notifier = ScriptedNotifier(None, None)
    orfeo = replace(listing(server, chain_of(chat), log=log), notifier=notifier)
    _ = orfeo.run("x")
    again = orfeo.run("x").execution
    assert isinstance(again, Answered)
    assert [item.glance for item in again.items] == [
        "Boletín: Novedades de la semana",
        "Ana: ¿Firmas?",
    ]
    assert [call[0] for call in server.calls] == [
        "search_mail",
        "get_thread",
        "get_thread",
        "search_mail",
    ]
    assert len(chat.calls) == 2
    assert isinstance(orfeo.history, MemoryHistory)
    records = repr((orfeo.history.entries, log.made, notifier.calls, caplog.text))
    assert "Novedades" not in records
    assert "Firmas" not in records


def test_a_listing_read_in_part_says_its_old_reply_with_the_needs_it_got() -> None:
    server = ScriptedServer(LIVE, answers=[LISTED, *GLANCES])
    chat = ScriptedChat({"need": "urgent", "due": "none"}, answer(Need.RESPOND))
    done = listing(server, chain_of(chat)).run("x").execution
    assert isinstance(done, Answered)
    assert done.answer == OLD_REPLY
    assert [item.need for item in done.items] == [None, Need.RESPOND]
    assert done.offers is not None
    assert done.offers.offers[0].item.id == "t2"
    assert done.offers.needs_by is NeedsBy.READER


def test_without_a_reader_a_listing_is_said_and_offered_as_before() -> None:
    server = ScriptedServer(LIVE, answers=[LISTED])
    log = FakeOfferLog(offers=True, counts={})
    progress = RecordingProgress()
    orfeo = listing(server, None, log=log, progress=progress, with_reader=False)
    done = orfeo.run("x").execution
    assert isinstance(done, Answered)
    assert done.answer == OLD_REPLY
    assert [item.need for item in done.items] == [None, None]
    assert done.offers is not None
    assert done.offers.offers[0].item.id == "t1"
    assert done.offers.needs_by is NeedsBy.DATA
    assert [made.needs_by for made in log.made] == [NeedsBy.DATA]
    assert progress.seen == []
    assert server.lists == 1


def test_with_the_reader_layer_off_nothing_is_glanced_at() -> None:
    server = ScriptedServer(LIVE, answers=[LISTED])
    progress = RecordingProgress()
    done = listing(server, None, progress=progress).run("x").execution
    assert isinstance(done, Answered)
    assert done.answer == OLD_REPLY
    assert done.offers is not None
    assert done.offers.needs_by is NeedsBy.DATA
    assert (progress.seen, server.lists) == ([], 1)


def test_a_read_intent_its_server_cannot_check_leaves_the_listing_as_before() -> None:
    server = ScriptedServer(LIVE, [ToolSpec("search_mail", OBJECT)], answers=[LISTED])
    done = listing(server, chain_of(ScriptedChat())).run("x").execution
    assert isinstance(done, Answered)
    assert done.answer == OLD_REPLY
    assert done.offers is not None
    assert done.offers.needs_by is NeedsBy.DATA


def test_a_plan_s_step_never_asks_the_reader() -> None:
    server = ScriptedServer(LIVE, answers=[LISTED])
    planner = ScriptedPlanner(plan_step(UNREAD), PlanDone(""))
    progress = RecordingProgress()
    orfeo = replace(
        listing(server, chain_of(ScriptedChat()), progress=progress, planner=planner),
        notifier=ScriptedNotifier(None, None),
        plans=PlanWatch(),
    )
    acted = orfeo.run("lee y resume").execution
    assert isinstance(acted, Acted)
    assert [call[0] for call in server.calls] == ["search_mail"]
    assert all(working is not Working.READER for working, _ in progress.seen)
    assert [item.need for item in planner.courses[1].items] == [None, None]


def test_a_listing_the_reader_read_nothing_of_is_logged_as_the_data_s() -> None:
    server = ScriptedServer(LIVE, answers=[LISTED, *GLANCES])
    chat = ScriptedChat({"need": "urgent", "due": "none"}, {"need": "later", "due": "none"})
    done = listing(server, chain_of(chat)).run("x").execution
    assert isinstance(done, Answered)
    assert done.answer == OLD_REPLY
    assert done.offers is not None
    assert done.offers.needs_by is NeedsBy.DATA
