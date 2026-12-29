"""An MCP plugin's tools against its pins (D-181): the rows `orfeo mcp tools` shows,
`orfeo mcp pin` writing a lock only when every intent fits its tool, and the probe that
leaves an intent idle whose tool is unpinned, changed or missing."""

import json
from collections.abc import Callable, Mapping, Sequence

import pytest

from orfeo.application.mcp import (
    Pinned,
    ToolRow,
    check_mapping,
    pin,
    probe,
    read_pins,
    tool_rows,
    unpinned,
)
from orfeo.application.plugins import UNCHECKED, Skipped
from orfeo.application.ports import Failure, McpPins, SignInNeeded
from orfeo.domain.catalog import Catalog
from orfeo.domain.intent import Intent, Risk
from orfeo.domain.language import Language
from orfeo.domain.mcp import (
    Json,
    McpBinding,
    McpServer,
    PinState,
    ToolResult,
    ToolSpec,
    schema_hash,
)
from orfeo.domain.plugins import Plugin
from orfeo.domain.slots import ChoiceSlot, IntSlot, RefSlot, SlotSpec

LIST_SCHEMA: dict[str, Json] = {
    "type": "object",
    "properties": {"limit": {"type": "integer", "maximum": 50}, "folder": {"type": "string"}},
}
READ_SCHEMA: dict[str, Json] = {
    "type": "object",
    "properties": {"id": {"type": "string"}},
    "required": ["id"],
}
LIVE = [
    ToolSpec("list_threads", LIST_SCHEMA),
    ToolSpec("read_thread", READ_SCHEMA),
    ToolSpec("list_contacts", {"type": "object"}),
]
EXAMPLES = {Language.ES: ("¿tengo correo?",), Language.EN: ("any mail?",)}


def mcp_intent(
    intent_id: str, binding: McpBinding, slots: Mapping[str, SlotSpec] | None = None
) -> Intent:
    return Intent(
        id=intent_id, risk=Risk.GREEN, action=binding, slots=slots or {}, examples=EXAMPLES
    )


UNREAD = mcp_intent(
    "mail_unread",
    McpBinding(tool="list_threads", args={"limit": "{count}", "folder": "{folder}"}),
    {
        "count": IntSlot(name="count", minimum=1, maximum=20),
        "folder": ChoiceSlot(name="folder", values={"recibidos": "inbox"}),
    },
)
READ = mcp_intent(
    "mail_read",
    McpBinding(tool="read_thread", args={"id": "{thread}"}),
    {"thread": RefSlot(name="thread")},
)
PINS = {"list_threads": schema_hash(LIST_SCHEMA), "read_thread": schema_hash(READ_SCHEMA)}


class Server:
    """A server that lists `tools`, or answers `listed` instead; it is never called."""

    def __init__(self, listed: Sequence[ToolSpec] | SignInNeeded | Failure) -> None:
        self.listed: Sequence[ToolSpec] | SignInNeeded | Failure = listed
        self.lists: int = 0

    def list_tools(self) -> Sequence[ToolSpec] | SignInNeeded | Failure:
        self.lists += 1
        return self.listed

    def call_tool(
        self, name: str, arguments: Mapping[str, Json]
    ) -> ToolResult | SignInNeeded | Failure:
        raise AssertionError(f"called {name} with {arguments}")


class Lock:
    def __init__(self, pins: Mapping[str, str] | Failure | None = None) -> None:
        self.pins: Mapping[str, str] | Failure = {} if pins is None else pins
        self.written: list[Mapping[str, str]] = []
        self.fails: Failure | None = None

    def read(self) -> Mapping[str, str] | Failure:
        return self.pins

    def write(self, pins: Mapping[str, str]) -> Failure | None:
        if self.fails is not None:
            return self.fails
        self.written.append(dict(pins))
        return None


class Check:
    """A schema validator that knows its answer for each argument it is shown, and
    fails on any other."""

    def __init__(self, answers: Mapping[str, list[str]]) -> None:
        self.answers: Mapping[str, list[str]] = answers
        self.shown: list[str] = []

    def problems(self, schema: Mapping[str, Json], instance: Json) -> list[str]:
        assert schema.get("required") == []
        key = json.dumps(instance, sort_keys=True)
        self.shown.append(key)
        if key not in self.answers:
            raise AssertionError(f"checked {key}")
        return self.answers[key]


FITS: dict[str, list[str]] = {
    '{"limit": 1}': [],
    '{"limit": 20}': [],
    '{"folder": "inbox"}': [],
}


def test_the_rows_show_each_tool_s_pin_arguments_and_users_then_the_missing() -> None:
    gone = mcp_intent("mail_gone", McpBinding(tool="delete_thread"))
    changed = {**PINS, "list_threads": schema_hash({"type": "object"})}
    assert tool_rows(LIVE, changed, [UNREAD, READ, gone]) == [
        ToolRow("list_threads", PinState.CHANGED, ("limit?", "folder?"), ("mail_unread",)),
        ToolRow("read_thread", PinState.PINNED, ("id",), ("mail_read",)),
        ToolRow("list_contacts", PinState.UNPINNED, (), ()),
        ToolRow("delete_thread", PinState.MISSING, (), ("mail_gone",)),
    ]


def test_pin_checks_every_value_it_can_list_then_writes_each_used_tool() -> None:
    lock = Lock()
    check = Check(FITS)
    pinned = pin("mailspring", [UNREAD, READ], Server(LIVE), lock, check)
    assert pinned == Pinned(PINS)
    assert lock.written == [PINS]
    assert check.shown == ['{"limit": 1}', '{"limit": 20}', '{"folder": "inbox"}']


def test_pin_reports_every_problem_of_every_intent_and_writes_nothing() -> None:
    lock = Lock(PINS)
    wide = mcp_intent(
        "mail_wide",
        McpBinding(tool="list_threads", args={"limit": "{count}", "folder": 3}),
        {"count": IntSlot(name="count", minimum=1, maximum=80)},
    )
    gone = mcp_intent("mail_gone", McpBinding(tool="delete_thread"))
    unread = mcp_intent("mail_unread", McpBinding(tool="read_thread", args={"x": 1}))
    check = Check(
        {
            '{"limit": 1}': [],
            '{"limit": 80}': ["limit: 80 is greater than the maximum of 50"],
            '{"folder": 3}': ["folder: 3 is not of type 'string'"],
        }
    )
    found = pin("mailspring", [wide, gone, unread], Server(LIVE), lock, check)
    assert found == [
        "mail_gone: tool delete_thread is not on the server",
        "mail_unread: mcp.args.x: the tool takes no argument 'x'",
        "mail_unread: mcp.args: the tool requires 'id', which no argument gives",
        "mail_wide: mcp.args.limit (slot 'count'): limit: 80 is greater than the maximum of 50",
        "mail_wide: mcp.args.folder: folder: 3 is not of type 'string'",
    ]
    assert lock.written == []


def test_values_are_not_checked_while_names_or_kinds_are_wrong() -> None:
    wrong = mcp_intent("mail_x", McpBinding(tool="list_threads", args={"limit": "inbox", "y": 1}))
    assert check_mapping(wrong, {"list_threads": LIST_SCHEMA}, Check({})) == [
        "mcp.args.y: the tool takes no argument 'y'"
    ]


@pytest.mark.parametrize(
    "listed", [SignInNeeded("mailspring"), Failure("mcp mailspring: cannot reach it")]
)
def test_pin_without_the_live_list_writes_nothing(listed: SignInNeeded | Failure) -> None:
    lock = Lock()
    assert pin("mailspring", [UNREAD], Server(listed), lock, Check({})) == listed
    assert lock.written == []


def test_pin_with_nothing_to_pin_asks_the_server_nothing() -> None:
    server = Server(LIVE)
    found = pin("mailspring", [], server, Lock(), Check({}))
    assert found == Failure("no intent of plugin 'mailspring' calls a tool: nothing to pin")
    assert server.lists == 0


def test_a_lock_that_cannot_be_written_is_the_failure() -> None:
    lock = Lock()
    lock.fails = Failure("cannot write mcp.lock.json: read-only")
    assert pin("mailspring", [READ], Server(LIVE), lock, Check({})) == lock.fails


def test_a_lock_with_a_bad_entry_is_no_lock() -> None:
    assert read_pins(Lock({"list_threads": "md5:1"})) == Failure(
        "mcp.lock.json: list_threads: 'md5:1' is not 'sha256:' and 64 hex digits"
    )
    assert read_pins(Lock(Failure("x is not JSON"))) == Failure("x is not JSON")
    assert read_pins(Lock(PINS)) == PINS


def test_the_probe_leaves_idle_what_is_unpinned_changed_or_missing() -> None:
    gone = mcp_intent("mail_gone", McpBinding(tool="delete_thread"))
    changed = {"list_threads": schema_hash({"type": "object"})}
    assert probe("mailspring", [UNREAD, READ, gone], Server(LIVE), Lock(changed)) == {
        "mail_unread": (
            "tool list_threads changed since pinned: review it, then orfeo mcp pin mailspring"
        ),
        "mail_read": "not pinned: run orfeo mcp pin mailspring",
        "mail_gone": "tool delete_thread is not on the server",
    }
    assert probe("mailspring", [UNREAD, READ], Server(LIVE), Lock(PINS)) == {
        "mail_unread": None,
        "mail_read": None,
    }


@pytest.mark.parametrize(
    ("listed", "reason"),
    [
        (SignInNeeded("demeteo"), "needs sign-in: orfeo mcp login demeteo"),
        (Failure("mcp demeteo: cannot reach it"), "mcp demeteo: cannot reach it"),
    ],
)
def test_a_server_that_cannot_be_listed_idles_all_its_intents(
    listed: SignInNeeded | Failure, reason: str
) -> None:
    assert probe("demeteo", [UNREAD, READ], Server(listed), Lock(PINS)) == {
        "mail_read": reason,
        "mail_unread": reason,
    }


def test_a_bad_lock_idles_every_intent_without_asking_the_server() -> None:
    server = Server(LIVE)
    found = probe("mailspring", [READ], server, Lock(Failure("mcp.lock.json is not JSON")))
    assert found == {"mail_read": "mcp.lock.json is not JSON"}
    assert server.lists == 0
    assert probe("mailspring", [], server, Lock()) == {}


MAIL = Plugin(
    "mailspring", "/plugins/mail", (), enabled=True, mcp=McpServer(url="http://127.0.0.1:2525/mcp")
)
OTHER = Plugin(
    "other", "/plugins/other", (), enabled=True, mcp=McpServer(url="http://127.0.0.1:9/mcp")
)


def unchecked(intent_id: str, plugin: Plugin = MAIL) -> Skipped:
    return Skipped(f"mcp {plugin.name}:tool", plugin, UNCHECKED, intent_id)


def locks(by_root: Mapping[str, Lock]) -> Callable[[Plugin], McpPins]:
    """Each plugin's lock by its root; one not set up fails the test."""

    def pins_of(plugin: Plugin) -> McpPins:
        if plugin.root not in by_root:
            raise AssertionError(f"read the lock of {plugin.root}")
        return by_root[plugin.root]

    return pins_of


def test_without_the_server_an_unpinned_tool_says_to_pin_it_and_a_pinned_one_is_unchecked() -> None:
    lock = Lock({"read_thread": PINS["read_thread"]})
    catalog = Catalog([UNREAD, READ])
    found = unpinned(
        [unchecked("mail_unread"), unchecked("mail_read"), Skipped("mail:x", MAIL, "other")],
        catalog,
        locks({MAIL.root: lock}),
    )
    assert [(skip.intent, skip.reason) for skip in found] == [
        ("mail_unread", "not pinned: run orfeo mcp pin mailspring"),
        ("mail_read", UNCHECKED),
        (None, "other"),
    ]


def test_without_the_server_a_lock_that_cannot_be_trusted_says_why() -> None:
    catalog = Catalog([UNREAD, READ])
    found = unpinned(
        [unchecked("mail_unread"), unchecked("mail_read", OTHER)],
        catalog,
        locks({MAIL.root: Lock({"list_threads": "md5:1"}), OTHER.root: Lock(PINS)}),
    )
    assert [(skip.intent, skip.reason) for skip in found] == [
        ("mail_unread", "mcp.lock.json: list_threads: 'md5:1' is not 'sha256:' and 64 hex digits"),
        ("mail_read", UNCHECKED),
    ]
