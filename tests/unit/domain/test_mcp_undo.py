"""An MCP action's undo (D-206): another tool's call rendered from the slots and from
what a read just before the action found, never from a guess; checked as a manifest's
problems; and a server's own refusal told in the user's words."""

import pytest

from orfeo.domain.errors import ManifestError, SlotValueError
from orfeo.domain.intent import Intent, Risk
from orfeo.domain.language import Language
from orfeo.domain.mcp import Json, McpBinding, McpCall, McpRefusal, McpUndo, render_args
from orfeo.domain.slots import RefSlot, TextSlot

EXAMPLES = {Language.ES: ("archívalo",), Language.EN: ("archive it",)}
READ = McpCall(tool="get_thread", args={"threadId": "{thread}"})
BEFORE: dict[str, Json] = {
    "unread": False,
    "categories": [{"id": "all"}, {"id": None}, {"id": "inbox"}],
}


def archive(undo: McpUndo | None, *, multiple: bool = False) -> Intent:
    return Intent(
        id="mail_archive",
        risk=Risk.YELLOW,
        action=McpBinding(tool="archive_threads", args={"threadIds": ["{thread}"]}, undo=undo),
        slots={"thread": RefSlot(name="thread", multiple=multiple)},
        examples=EXAMPLES,
    )


def problems_of(undo: McpUndo | None, *, multiple: bool = False) -> tuple[str, ...]:
    with pytest.raises(ManifestError) as raised:
        _ = archive(undo, multiple=multiple)
    return raised.value.problems


def test_a_slot_in_a_list_of_one_and_values_read_before_are_rendered() -> None:
    args: dict[str, Json] = {
        "threadIds": ["{thread}"],
        "labelsToAdd": {"before": "categories[*].id"},
        "unread": {"before": "unread"},
        "limit": 1,
    }
    assert render_args(args, {"thread": "t1"}, before=BEFORE) == {
        "threadIds": ["t1"],
        "labelsToAdd": ["all", "inbox"],
        "unread": False,
        "limit": 1,
    }


@pytest.mark.parametrize(
    ("path", "before"),
    [("categories[*].id", {"categories": []}), ("unread", {}), ("unread", None)],
)
def test_a_value_not_found_before_is_an_error_never_a_guess(path: str, before: Json) -> None:
    with pytest.raises(SlotValueError) as raised:
        _ = render_args({"x": {"before": path}}, {}, before=before)
    assert str(raised.value) == f"before: nothing at {path} in what was read before"


def test_a_well_formed_undo_has_no_problems_and_its_tools_are_pinned_too() -> None:
    undo = McpUndo(
        tool="set_labels",
        args={"threadIds": ["{thread}"], "labelsToAdd": {"before": "categories[*].id"}},
        before=READ,
    )
    intent = archive(undo)
    assert isinstance(intent.action, McpBinding)
    assert intent.action.tools() == ("archive_threads", "get_thread", "set_labels")


@pytest.mark.parametrize(
    ("undo", "problem"),
    [
        (
            McpUndo(tool="set_unread", args={"unread": {"before": "unread"}}),
            "mcp.undo.args.unread: {before: …} is only for an undo's own arguments, with a before",
        ),
        (
            McpUndo(tool="set_unread", args={"unread": {"before": "a..b"}}, before=READ),
            "mcp.undo.args.unread: 'a..b' is not dotted keys, or dotted keys with one [*]",
        ),
        (
            McpUndo(tool="x", args={"id": "{other}"}),
            "mcp.undo.args.id: uses undeclared slot {other}",
        ),
        (
            McpUndo(tool="x", before=McpCall(tool="get_thread", args={"id": {"before": "unread"}})),
            "mcp.undo.before.args.id: {before: …} is only for an undo's own arguments, with a"
            + " before",
        ),
        (McpUndo(tool="no tool"), "mcp.undo.tool: 'no tool' is not a tool name"),
    ],
)
def test_an_undo_that_cannot_be_rendered_is_a_problem(undo: McpUndo, problem: str) -> None:
    assert [found for found in problems_of(undo) if found.startswith(problem)] != [], problem


def test_a_multiple_ref_is_never_sent_in_a_list_of_one() -> None:
    assert problems_of(None, multiple=True) == (
        'mcp.args.threadIds: ["{thread}"] sends one value in a list;'
        + " a multiple ref slot is a list already",
    )


def test_a_private_text_slot_is_kept_out_of_every_record() -> None:
    intent = Intent(
        id="mail_reply_draft",
        risk=Risk.YELLOW,
        action=McpBinding(tool="reply_to_thread", args={"threadId": "{thread}", "body": "{body}"}),
        slots={
            "thread": RefSlot(name="thread"),
            "body": TextSlot(name="body", private=True),
        },
        examples=EXAMPLES,
    )
    assert intent.private_slots == frozenset({"body"})


REFUSAL = McpRefusal(
    contains="Access denied: 'write' operations",
    said={Language.ES: "Ponlo en Read-Write.", Language.EN: "Set it to Read-Write."},
)


def test_a_refusal_is_told_in_the_language_heard_and_nothing_else_is() -> None:
    error = "{\"error\":\"Access denied: 'write' operations require access level 'read-write'\"}"
    assert REFUSAL.problems() == []
    assert REFUSAL.told(error, Language.EN) == "Set it to Read-Write."
    assert REFUSAL.told('{"error":"Thread not found"}', Language.ES) is None


def test_a_refusal_s_words_are_one_short_line_in_each_language() -> None:
    bad = McpRefusal(contains=" ", said={Language.ES: "dos\nlíneas"})
    assert bad.problems() == [
        "mcp.refused.contains: 1 to 120 characters",
        "mcp.refused: missing for en",
        "mcp.refused.es: one line, 1 to 120 characters",
    ]
