"""The MCP servers the daemon calls tools on (D-181): each intent idle until its server
is checked against the pins, a call validated against the tool's live schema first, and
a server that cannot be reached, or asks for a sign-in, leaving its intents idle."""

import json
from collections.abc import Mapping

from orfeo.application.mcp import Called, McpChange, McpServers, availability
from orfeo.application.plugins import UNCHECKED
from orfeo.application.ports import Failure, McpClient, McpPins, SignInNeeded, Unreachable
from orfeo.domain.catalog import Catalog, Match
from orfeo.domain.intent import Intent, Risk
from orfeo.domain.items import Item, Role
from orfeo.domain.language import Language
from orfeo.domain.mcp import (
    ImportantMap,
    ItemsMap,
    Json,
    McpBinding,
    McpServer,
    Projection,
    ResultMap,
    ToolResult,
    ToolSpec,
    schema_hash,
)
from orfeo.domain.plugins import Plugin, Setting
from orfeo.domain.providers import Trust
from orfeo.domain.slots import IntSlot, RefSlot, TextSlot
from orfeo.domain.trouble import PluginFault, PluginTrouble
from tests.fakes import FixedPins, ScriptedServer

LIST_SCHEMA: dict[str, Json] = {
    "type": "object",
    "properties": {"unread": {"type": "boolean"}, "limit": {"type": "integer", "maximum": 20}},
}
SEARCH_SCHEMA: dict[str, Json] = {
    "type": "object",
    "properties": {"query": {"type": "string"}},
    "required": ["query"],
}
LIVE = [ToolSpec("list_threads", LIST_SCHEMA), ToolSpec("search_emails", SEARCH_SCHEMA)]
PINS = {"list_threads": schema_hash(LIST_SCHEMA), "search_emails": schema_hash(SEARCH_SCHEMA)}
EXAMPLES = {Language.ES: ("¿tengo correo?",), Language.EN: ("any mail?",)}
REPLY = {Language.ES: "{count} hilos: {list}", Language.EN: "{count} threads: {list}"}
UNREAD = Intent(
    id="mail_unread",
    risk=Risk.GREEN,
    action=McpBinding(
        tool="list_threads",
        args={"unread": True, "limit": "{count}"},
        result=ResultMap(items=ItemsMap(path="[*]", id="id", label="{subject}"), reply=REPLY),
    ),
    slots={"count": IntSlot(name="count", minimum=1, maximum=50)},
    examples=EXAMPLES,
)
SEARCH = Intent(
    id="mail_search",
    risk=Risk.GREEN,
    action=McpBinding(tool="search_emails", args={"query": "{query}"}),
    slots={"query": TextSlot(name="query")},
    examples=EXAMPLES,
)
CATALOG = Catalog([UNREAD, SEARCH])
MAIL = Plugin(
    "mailspring",
    "/plugins/mail",
    (),
    enabled=True,
    mcp=McpServer(url="http://127.0.0.1:2525/mcp"),
    reaches=Trust.LAN,
)
BOTH = {"mail_unread": MAIL, "mail_search": MAIL}
THREADS: list[Json] = [{"id": "t1", "subject": "Factura"}, {"id": "t2", "subject": "Reunión"}]
SIGN_IN = SignInNeeded("mailspring")


class Check:
    """A schema check that only knows `maximum`; every other schema passes."""

    def problems(self, schema: Mapping[str, Json], instance: Json) -> list[str]:
        properties = schema.get("properties")
        if not isinstance(properties, dict) or not isinstance(instance, dict):
            return []
        found: list[str] = []
        for name, value in instance.items():
            spec = properties.get(name)
            top = spec.get("maximum") if isinstance(spec, dict) else None
            if isinstance(top, int) and isinstance(value, int) and value > top:
                found.append(f"{name}: {value} is greater than the maximum of {top}")
        return found


def servers(
    server: ScriptedServer,
    pins: Mapping[str, str] | Failure = PINS,
    log: list[str] | None = None,
) -> tuple[McpServers, list[McpChange]]:
    connected: list[Plugin] = []

    def connect(plugin: Plugin, table: Mapping[str, Setting]) -> tuple[McpClient, McpPins]:
        assert table == {}
        connected.append(plugin)
        assert len(connected) == 1, "connected twice"
        return server, FixedPins(pins)

    built = McpServers(connect, Check(), log=(log if log is not None else []).append)
    changes: list[McpChange] = []
    built.listen(changes.append)
    built.assemble(BOTH, {}, CATALOG)
    return built, changes


def unread(count: int = 5) -> Match:
    return Match(UNREAD, {"count": count}, "es")


def test_every_intent_is_idle_until_its_server_is_checked() -> None:
    built, _ = servers(ScriptedServer())
    assert built.idle() == {"mail_unread": UNCHECKED, "mail_search": UNCHECKED}
    assert built.waiting()


def test_a_probe_finding_every_tool_pinned_leaves_none_idle_and_says_so() -> None:
    log: list[str] = []
    built, changes = servers(ScriptedServer(LIVE), log=log)
    assert built.probe()
    assert built.idle() == {}
    assert not built.waiting()
    assert changes == [McpChange()]
    assert log == ["mcp mailspring: available (2 intents)"]
    assert not built.probe()
    assert changes == [McpChange()]


def test_a_tool_unpinned_or_changed_leaves_its_intent_idle_with_why() -> None:
    changed: dict[str, Json] = {**LIST_SCHEMA, "required": ["limit"]}
    live = [ToolSpec("list_threads", changed), ToolSpec("search_emails", SEARCH_SCHEMA)]
    built, _ = servers(ScriptedServer(live), {"list_threads": PINS["list_threads"]})
    _ = built.probe()
    assert built.idle() == {
        "mail_unread": "tool list_threads changed since pinned: review it, then orfeo mcp pin"
        + " mailspring",
        "mail_search": "not pinned: run orfeo mcp pin mailspring",
    }


def test_an_idle_only_probe_skips_a_server_with_nothing_idle() -> None:
    server = ScriptedServer(LIVE)
    built, _ = servers(server)
    _ = built.probe()
    assert not built.probe(idle_only=True)
    assert server.lists == 1


def test_a_call_sends_the_rendered_arguments_and_reads_the_result() -> None:
    server = ScriptedServer(LIVE, answers=[ToolResult(texts=(json.dumps(THREADS),))])
    built, _ = servers(server)
    _ = built.probe()
    called = built.call(unread(3))
    assert isinstance(called, Called)
    assert server.calls == [("list_threads", {"unread": True, "limit": 3})]
    assert called.read.items == (Item("t1", "Factura"), Item("t2", "Reunión"))
    assert called.read.said == "2 hilos: Factura; Reunión"
    assert (called.target, called.trust) == ("mcp mailspring:list_threads", Trust.LAN)


def test_a_tool_changed_since_the_last_check_is_never_called() -> None:
    changed: dict[str, Json] = {**LIST_SCHEMA, "required": ["limit"]}
    server = ScriptedServer(LIVE, [ToolSpec("list_threads", changed), *LIVE[1:]])
    built, changes = servers(server)
    _ = built.probe()
    assert built.call(unread()) == Failure(
        "mcp mailspring:list_threads: tool list_threads changed since pinned: review it,"
        + " then orfeo mcp pin mailspring"
    )
    assert server.calls == []
    assert set(built.idle()) == {"mail_unread"}
    assert changes == [McpChange(), McpChange()]


def test_a_pin_taken_out_of_the_lock_since_the_last_check_stops_its_calls() -> None:
    pins = FixedPins(PINS)
    built = McpServers(lambda _plugin, _table: (ScriptedServer(LIVE), pins), Check())
    built.assemble(BOTH, {}, CATALOG)
    _ = built.probe()
    pins.pins = {"search_emails": PINS["search_emails"]}
    assert built.call(unread()) == Failure(
        "mcp mailspring:list_threads: not pinned: run orfeo mcp pin mailspring"
    )


def test_a_server_never_checked_is_checked_at_its_first_call() -> None:
    server = ScriptedServer(LIVE, answers=[ToolResult(texts=("[]",))])
    built, changes = servers(server)
    assert isinstance(built.call(unread()), Called)
    assert server.lists == 1
    assert changes == [McpChange()]


def test_arguments_that_do_not_fit_the_live_schema_are_never_sent() -> None:
    built, _ = servers(ScriptedServer(LIVE))
    _ = built.probe()
    assert built.call(unread(30)) == Failure(
        "mcp mailspring:list_threads: the arguments do not fit the tool:"
        + " limit: 30 is greater than the maximum of 20"
    )
    assert built.describe(unread(30)) == built.call(unread(30))


def test_an_idle_intent_is_never_called_and_says_why() -> None:
    built, _ = servers(ScriptedServer(LIVE), {"search_emails": PINS["search_emails"]})
    _ = built.probe()
    assert built.call(unread()) == Failure(
        "mcp mailspring:list_threads: not pinned: run orfeo mcp pin mailspring"
    )


def test_a_server_that_cannot_be_reached_mid_call_leaves_all_its_intents_idle() -> None:
    gone = Unreachable("mcp mailspring: cannot reach http://127.0.0.1:2525/mcp")
    log: list[str] = []
    built, changes = servers(ScriptedServer(LIVE, answers=[gone]), log=log)
    _ = built.probe()
    assert built.call(unread()) == gone
    assert built.idle() == {"mail_unread": str(gone), "mail_search": str(gone)}
    assert changes == [McpChange(), McpChange()]
    assert log[-1] == f"mcp mailspring: idle mail_search, mail_unread: {gone}"


def test_a_call_that_failed_with_an_answer_leaves_its_server_as_it_was() -> None:
    refused = Failure("mcp mailspring: unknown tool")
    built, changes = servers(ScriptedServer(LIVE, answers=[refused]))
    _ = built.probe()
    assert built.call(unread()) == refused
    assert built.idle() == {}
    assert changes == [McpChange()]


def test_a_sign_in_asked_for_is_told_once_until_signed_in_again() -> None:
    server = ScriptedServer(LIVE, LIVE, SIGN_IN, SIGN_IN, LIVE, SIGN_IN, answers=[SIGN_IN])
    built, changes = servers(server)
    _ = built.probe()
    assert built.call(unread()) == Failure("needs sign-in: orfeo mcp login mailspring")
    assert built.idle() == dict.fromkeys(["mail_unread", "mail_search"], SIGN_IN.reason)
    assert built.signed_out() == ("mailspring",)
    assert changes[-1] == McpChange(("mailspring",))
    assert not built.probe(idle_only=True)
    assert not built.probe(idle_only=True)
    assert changes[-1] == McpChange(("mailspring",))
    assert built.probe(idle_only=True)
    assert built.idle() == {}
    assert built.signed_out() == ()
    assert built.probe()
    assert changes == [
        McpChange(),
        McpChange(("mailspring",)),
        McpChange(),
        McpChange(("mailspring",)),
    ]


def test_a_tool_s_error_and_an_unreadable_result_are_failures_naming_the_tool() -> None:
    errored = ToolResult(texts=("Mailspring is not running",), is_error=True)
    odd = ToolResult({"threads": THREADS})
    built, _ = servers(ScriptedServer(LIVE, answers=[errored, odd]))
    _ = built.probe()
    assert built.call(unread()) == Failure(
        "mcp mailspring:list_threads: the tool failed: Mailspring is not running"
    )
    assert built.call(unread()) == Failure(
        "mcp mailspring:list_threads: the result has no list at [*]"
    )


def test_entries_skipped_are_counted_in_the_log() -> None:
    entries = [*THREADS, {"subject": "sin id"}]
    log: list[str] = []
    server = ScriptedServer(LIVE, answers=[ToolResult(texts=(json.dumps(entries),))])
    built, _ = servers(server, log=log)
    _ = built.probe()
    _ = built.call(unread())
    assert log[-1] == "mcp mailspring:list_threads: skipped 1 entry"


def test_a_missing_value_or_an_unknown_intent_is_said_before_any_call() -> None:
    built, _ = servers(ScriptedServer(LIVE))
    _ = built.probe()
    assert built.call(Match(SEARCH, {}, "es")) == Failure(
        "mcp mailspring:search_emails: query: no value for a slot the tool needs"
    )
    other = Intent(
        id="mail_other",
        risk=Risk.GREEN,
        action=McpBinding(tool="list_folders"),
        examples=EXAMPLES,
    )
    assert built.call(Match(other, {}, "es")) == Failure(
        "mcp list_folders: no server is known for mail_other"
    )


def test_an_intent_skipped_at_assembly_says_why_when_heard() -> None:
    built, _ = servers(ScriptedServer(LIVE))
    built.assemble({}, {"mail_unread": "/plugins/mail is not in [plugins] enabled"}, CATALOG)
    assert built.call(unread()) == Failure(
        "mcp list_threads: /plugins/mail is not in [plugins] enabled"
    )
    assert built.idle() == {}


def test_a_new_build_with_the_same_plugin_keeps_what_was_checked() -> None:
    built, _ = servers(ScriptedServer(LIVE))
    _ = built.probe()
    built.assemble(BOTH, {}, Catalog([UNREAD, SEARCH]))
    assert built.idle() == {}
    built.assemble({"mail_unread": MAIL}, {}, CATALOG)
    assert built.idle() == {"mail_unread": UNCHECKED}


def test_a_describe_states_the_call_a_confirmation_names() -> None:
    built, _ = servers(ScriptedServer(LIVE))
    _ = built.probe()
    found = Match(SEARCH, {"query": "factura de octubre"}, "es")
    assert built.describe(found) == "mailspring search_emails: query «factura de octubre»"


def test_availability_says_how_many_may_call_and_why_the_rest_may_not() -> None:
    assert availability({}) == "no intent calls a tool"
    assert availability({"a": None}) == "available (1 intent)"
    assert availability({"a": None, "b": None}) == "available (2 intents)"
    assert availability({"a": None, "b": "not pinned", "c": "not pinned", "d": "gone"}) == (
        "1 of 4 available; idle b, c: not pinned; d: gone"
    )


def test_a_sign_in_is_not_told_again_after_a_check_that_reached_nothing() -> None:
    gone = Unreachable("mcp mailspring: cannot reach http://127.0.0.1:2525/mcp")
    built, changes = servers(ScriptedServer(SIGN_IN, gone, SIGN_IN))
    assert built.probe()
    assert built.probe()
    assert built.idle() == {"mail_unread": str(gone), "mail_search": str(gone)}
    assert built.signed_out() == ("mailspring",)
    assert built.probe()
    assert changes == [McpChange(("mailspring",)), McpChange(), McpChange()]


def test_a_plugin_whose_settings_changed_gets_a_client_given_them() -> None:
    given: list[Mapping[str, Setting]] = []

    def connect(plugin: Plugin, table: Mapping[str, Setting]) -> tuple[McpClient, McpPins]:
        del plugin
        given.append(table)
        return ScriptedServer(LIVE), FixedPins(PINS)

    built = McpServers(connect, Check())
    built.assemble(BOTH, {}, CATALOG, {"mailspring": {"api_token": "env:A"}})
    built.assemble(BOTH, {}, CATALOG, {"mailspring": {"api_token": "env:A"}})
    built.assemble(BOTH, {}, CATALOG, {"mailspring": {"api_token": "env:B"}})
    assert given == [{"api_token": "env:A"}, {"api_token": "env:B"}]


def test_a_call_marks_items_important_by_the_plugin_s_own_setting() -> None:
    marked = ImportantMap(any="labels[*]", setting="important_label")
    items = ItemsMap(path="[*]", id="id", label="{subject}", important=marked)
    flagged = Intent(
        id="mail_flagged",
        risk=Risk.GREEN,
        action=McpBinding(tool="list_threads", result=ResultMap(items=items)),
        examples=EXAMPLES,
    )
    threads: list[Json] = [
        {"id": "t1", "subject": "Boletín", "labels": []},
        {"id": "t2", "subject": "Contrato", "labels": ["Importantes"]},
    ]
    server = ScriptedServer(LIVE, answers=[ToolResult(texts=(json.dumps(threads),))])
    built = McpServers(lambda _plugin, _table: (server, FixedPins(PINS)), Check())
    table: dict[str, Setting] = {"important_label": "Importantes"}
    built.assemble({"mail_flagged": MAIL}, {}, Catalog([flagged]), {"mailspring": table})
    called = built.call(Match(flagged, {}, "es"))
    assert isinstance(called, Called)
    assert [(item.id, item.important) for item in called.read.items] == [
        ("t1", False),
        ("t2", True),
    ]


THREAD = "mail.thread@mailspring"
THREAD_SCHEMA: dict[str, Json] = {
    "type": "object",
    "properties": {"threadId": {"type": "string"}},
    "required": ["threadId"],
}
GLANCED = Intent(
    id="mail_read",
    risk=Risk.GREEN,
    action=McpBinding(
        tool="get_thread",
        args={"threadId": "{thread}"},
        result=ResultMap(
            glance=Projection(path="messages[*]", each="{from.0.name}: {snippet}", last=1)
        ),
    ),
    slots={"thread": RefSlot(name="thread", kind=THREAD)},
    examples=EXAMPLES,
    acts_on=THREAD,
    role=Role.READ,
)
GLANCE_LIVE = [ToolSpec("get_thread", THREAD_SCHEMA)]
GLANCE_PINS = {"get_thread": schema_hash(THREAD_SCHEMA)}


def glancing(server: ScriptedServer, pins: Mapping[str, str] = GLANCE_PINS) -> McpServers:
    built = McpServers(lambda _plugin, _table: (server, FixedPins(pins)), Check())
    built.assemble({"mail_read": MAIL}, {}, Catalog([GLANCED]))
    return built


def thread_of(sender: str, snippet: str) -> ToolResult:
    message: Json = {"from": [{"name": sender}], "snippet": snippet, "body": "<p>…</p>"}
    return ToolResult({"messages": [message]})


def test_glances_probe_the_server_once_then_call_the_read_tool_per_item() -> None:
    server = ScriptedServer(
        GLANCE_LIVE,
        answers=[thread_of("Ana", "¿Firmas hoy?"), thread_of("Banco", "Su extracto")],
    )
    glance = glancing(server).glancer(GLANCED)
    assert not isinstance(glance, Failure)
    assert glance(Item("t1", "Contrato", THREAD)) == "Ana: ¿Firmas hoy?"
    assert glance(Item("t2", "Extracto", THREAD)) == "Banco: Su extracto"
    assert server.lists == 1
    assert server.calls == [("get_thread", {"threadId": "t1"}), ("get_thread", {"threadId": "t2"})]


def test_a_glance_that_fails_fails_its_item_alone() -> None:
    errored = ToolResult(texts=("no such thread",), is_error=True)
    server = ScriptedServer(GLANCE_LIVE, answers=[errored, thread_of("Ana", "Hola")])
    glance = glancing(server).glancer(GLANCED)
    assert not isinstance(glance, Failure)
    assert glance(Item("t1", "Viejo", THREAD)) == Failure(
        "mcp mailspring:get_thread: the result failed"
    )
    assert glance(Item("t2", "Nuevo", THREAD)) == "Ana: Hola"


def test_an_item_of_another_kind_is_never_glanced_at() -> None:
    glance = glancing(ScriptedServer(GLANCE_LIVE)).glancer(GLANCED)
    assert not isinstance(glance, Failure)
    assert glance(Item("t1", "Otro", "mail.thread@gmail")) == Failure(
        "mcp mailspring:get_thread: an item of kind 'mail.thread@gmail' is not"
        + " 'mail.thread@mailspring'"
    )


def test_an_idle_read_tool_gives_no_glance_and_calls_nothing() -> None:
    server = ScriptedServer(GLANCE_LIVE)
    assert glancing(server, {}).glancer(GLANCED) == Failure(
        "mcp mailspring:get_thread: not pinned: run orfeo mcp pin mailspring"
    )
    assert server.calls == []


def test_a_server_lost_mid_listing_leaves_the_rest_unglanced_without_calling_it() -> None:
    gone = Unreachable("mcp mailspring: cannot reach http://127.0.0.1:2525/mcp")
    server = ScriptedServer(GLANCE_LIVE, answers=[gone])
    glance = glancing(server).glancer(GLANCED)
    assert not isinstance(glance, Failure)
    assert glance(Item("t1", "Uno", THREAD)) == gone
    assert glance(Item("t2", "Dos", THREAD)) == Failure(f"mcp mailspring:get_thread: {gone}")
    assert len(server.calls) == 1


def test_an_intent_with_no_glance_gives_none() -> None:
    built, _ = servers(ScriptedServer(LIVE))
    assert built.glancer(UNREAD) == Failure("mail_unread has no glance")


def told(called: object) -> PluginTrouble | None:
    assert isinstance(called, Failure)
    found = called.told
    assert found is None or isinstance(found, PluginTrouble)
    return found


def test_a_failed_call_tells_how_its_plugin_failed() -> None:
    gone = Unreachable("mcp mailspring: cannot reach http://127.0.0.1:2525/mcp")
    slow = Failure(
        "mcp mailspring: no answer within 10s",
        told=PluginTrouble("mailspring", PluginFault.NOT_RESPONDING),
    )
    refused = Failure("mcp mailspring: unknown tool")
    errored = ToolResult(texts=("Mailspring is not running",), is_error=True)
    # A probe, one listing per call, and the server gone when the fifth call lists it.
    server = ScriptedServer(*[LIVE] * 5, gone, answers=[slow, refused, errored, gone])
    built, _ = servers(server)
    _ = built.probe()
    assert told(built.call(unread())) == PluginTrouble("mailspring", PluginFault.NOT_RESPONDING)
    assert told(built.call(unread())) == PluginTrouble("mailspring", PluginFault.FAILED)
    assert told(built.call(unread())) == PluginTrouble("mailspring", PluginFault.FAILED)
    assert told(built.call(unread())) == PluginTrouble("mailspring", PluginFault.NOT_RESPONDING)
    # Idle since: no tool is called, and the server still does not answer.
    assert told(built.call(unread())) == PluginTrouble("mailspring", PluginFault.NOT_RESPONDING)


def test_an_idle_or_signed_out_plugin_tells_why_it_cannot_be_called() -> None:
    built, _ = servers(ScriptedServer(LIVE), {"search_emails": PINS["search_emails"]})
    _ = built.probe()
    assert told(built.call(unread())) == PluginTrouble("mailspring", PluginFault.UNAVAILABLE)
    signed_out, _ = servers(ScriptedServer(LIVE, SIGN_IN, answers=[SIGN_IN]))
    _ = signed_out.probe()
    assert told(signed_out.call(unread())) == PluginTrouble("mailspring", PluginFault.SIGN_IN)
    assert told(signed_out.call(unread())) == PluginTrouble("mailspring", PluginFault.SIGN_IN)
