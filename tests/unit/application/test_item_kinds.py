"""Kinds of item (D-182): a manifest names what its items are and what its ref slots
pick, bare; loading a plugin qualifies both with its name, so an item goes back only to
the plugin that listed it."""

from dataclasses import replace

import pytest

from orfeo.application.catalog import CatalogLoadError, load_sources
from orfeo.application.ports import SourceLoad
from orfeo.domain.errors import ManifestError
from orfeo.domain.intent import Handler, Intent, Meta, MetaKind, Risk, kinds, with_plugin
from orfeo.domain.items import Role, bare, is_qualified, kind_problem, qualified
from orfeo.domain.language import Language
from orfeo.domain.mcp import ItemsMap, McpBinding, NeedReader, Projection, ResultMap
from orfeo.domain.plugins import Plugin
from orfeo.domain.slots import RefSlot
from orfeo.domain.todos import TODO_ITEM_KIND
from tests.unit.application.test_mcp_intents import SERVER, FixedSource

MAIL = Plugin("mailspring", "/plugins/mail", (), enabled=True, mcp=SERVER)
SAID = {Language.ES: ("léelo",), Language.EN: ("read it",)}


def listing(kind: str = "mail.thread") -> Intent:
    items = ItemsMap(path="[*]", id="id", label="{subject}", kind=kind)
    return Intent(
        id="mail_unread",
        risk=Risk.GREEN,
        action=McpBinding(tool="search_mail", result=ResultMap(items=items)),
        examples=SAID,
    )


def reader(kind: str = "mail.thread") -> Intent:
    return Intent(
        id="mail_read",
        risk=Risk.GREEN,
        action=McpBinding(tool="get_thread", args={"threadId": "{thread}"}),
        slots={"thread": RefSlot(name="thread", kind=kind)},
        examples=SAID,
    )


def test_a_kind_is_dotted_lowercase_names_and_qualified_with_its_plugin() -> None:
    assert kind_problem("mail.thread") is None
    assert kind_problem("demeteo.step_run") is None
    assert kind_problem("Mail.Thread") is not None
    assert kind_problem("mail..thread") is not None
    assert kind_problem("mail.thread@mailspring") is not None
    assert qualified("mail.thread", "mailspring") == "mail.thread@mailspring"
    assert is_qualified("mail.thread@mailspring")
    assert not is_qualified("mail.thread")
    assert bare("mail.thread@mailspring") == "mail.thread"


def test_a_plugin_s_intents_load_with_their_kinds_qualified() -> None:
    loaded = load_sources([FixedSource([listing(), reader()], MAIL)]).catalog
    unread, read = loaded.get("mail_unread"), loaded.get("mail_read")
    assert isinstance(unread.action, McpBinding)
    assert unread.action.result.items is not None
    assert unread.action.result.items.kind == "mail.thread@mailspring"
    assert read.slots["thread"] == RefSlot(name="thread", kind="mail.thread@mailspring")
    assert with_plugin(reader(), "mailspring") == read


def test_a_kind_written_with_a_plugin_or_picked_but_never_listed_fails_the_load() -> None:
    with pytest.raises(CatalogLoadError) as raised:
        _ = load_sources(
            [FixedSource([listing("mail.thread@othermail"), reader("mail.message")], MAIL)]
        )
    assert [str(problem) for problem in raised.value.problems] == [
        "mail_unread: kind 'mail.thread@othermail' names a plugin; say the bare kind, such"
        + " as 'mail.thread'",
        "mail_read: picks kind 'mail.message', which no intent of its plugin lists",
    ]


def test_a_kind_that_is_not_one_is_a_manifest_problem() -> None:
    with pytest.raises(ManifestError, match="kind 'Thread!' is not a kind"):
        _ = reader("Thread!")
    with pytest.raises(ManifestError, match=r"mcp\.result\.items\.kind: 'Thread!' is not a kind"):
        _ = listing("Thread!")


def test_an_intent_of_no_plugin_keeps_its_kinds_bare() -> None:
    unowned = Intent(
        id="mail_read",
        risk=Risk.GREEN,
        action=Handler("mail:read"),
        slots={"thread": RefSlot(name="thread", kind="mail.thread")},
        examples=SAID,
    )
    with pytest.raises(CatalogLoadError, match=r"picks kind 'mail\.thread'"):
        _ = load_sources([FixedSource([unowned])], handlers=("mail:read",))


class BuiltinSource:
    def __init__(self, intents: list[Intent]) -> None:
        self._load: SourceLoad = SourceLoad(intents, (), builtin=True)

    def load(self) -> SourceLoad:
        return self._load


TODO_REF = RefSlot(name="todo", kind="todo.item")


def todo_list() -> Intent:
    return Intent(
        id="todo_list",
        risk=Risk.GREEN,
        action=Meta(MetaKind.TODO_LIST),
        examples=SAID,
        acts_on="todo.item",
        role=Role.LIST,
    )


def todo_done() -> Intent:
    return Intent(
        id="todo_done",
        risk=Risk.GREEN,
        action=Meta(MetaKind.TODO_DONE),
        slots={"todo": TODO_REF},
        examples=SAID,
        acts_on="todo.item",
        role=Role.DONE,
    )


def test_built_in_intents_load_with_their_kinds_qualified_orfeo() -> None:
    catalog = load_sources([BuiltinSource([todo_list(), todo_done()])]).catalog
    assert catalog.get("todo_list").acts_on == TODO_ITEM_KIND
    done = catalog.get("todo_done")
    assert done.acts_on == TODO_ITEM_KIND
    assert done.slots["todo"] == RefSlot(name="todo", kind="todo.item@orfeo")
    assert kinds(catalog.get("todo_list")) == (frozenset({TODO_ITEM_KIND}), frozenset())


def test_a_built_in_pick_of_a_kind_no_built_in_lists_fails_the_load() -> None:
    with pytest.raises(CatalogLoadError) as raised:
        _ = load_sources([BuiltinSource([todo_done()])])
    assert [str(problem) for problem in raised.value.problems] == [
        "todo_done: picks kind 'todo.item', which no intent of its plugin lists"
    ]


def test_a_plugin_s_item_never_reaches_a_built_in_intent() -> None:
    mail_done = replace(
        todo_done(),
        slots={"todo": RefSlot(name="todo", kind="mail.thread")},
        id="mail_done",
        action=Handler("mail:done"),
        acts_on="",
        role=None,
    )
    catalog = load_sources(
        [BuiltinSource([todo_list(), todo_done()]), FixedSource([listing(), mail_done], MAIL)],
        handlers=("mail:done",),
    ).catalog
    assert catalog.get("todo_done").slots["todo"] != catalog.get("mail_done").slots["todo"]
    assert catalog.get("mail_done").slots["todo"] == RefSlot(
        name="todo", kind="mail.thread@mailspring"
    )


def read_by_reader() -> Intent:
    items = ItemsMap(
        path="[*]",
        id="id",
        label="{subject}",
        kind="mail.thread",
        need=NeedReader(version="lastMessageReceivedTimestamp"),
    )
    return replace(listing(), action=McpBinding(tool="search_mail", result=ResultMap(items=items)))


def glancing(kind: str = "mail.thread") -> Intent:
    glance = Projection(path="messages[*]", each="{from.0.name}: {snippet}", last=1)
    return replace(
        reader(kind),
        action=McpBinding(
            tool="get_thread", args={"threadId": "{thread}"}, result=ResultMap(glance=glance)
        ),
        acts_on=kind,
        role=Role.READ,
    )


def test_a_listing_whose_needs_the_reader_reads_loads_beside_an_intent_that_glances() -> None:
    loaded = load_sources([FixedSource([read_by_reader(), glancing()], MAIL)]).catalog
    assert "mail_unread" in loaded


def test_a_listing_whose_needs_the_reader_reads_with_nothing_to_glance_fails_the_load() -> None:
    no_glance = replace(reader(), acts_on="mail.thread", role=Role.READ)
    with pytest.raises(CatalogLoadError) as raised:
        _ = load_sources([FixedSource([read_by_reader(), no_glance], MAIL)])
    assert [str(problem) for problem in raised.value.problems] == [
        "mail_unread: its needs are the reader's, but no intent of its plugin reads a"
        + " 'mail.thread' with a glance"
    ]
