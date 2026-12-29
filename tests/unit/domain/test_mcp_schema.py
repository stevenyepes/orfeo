"""An intent's arguments against its tool's input schema (D-181): what `orfeo mcp pin`
checks of names and kinds before any value, and the values it can list."""

import pytest

from orfeo.domain.mcp import (
    Json,
    McpBinding,
    admitted_types,
    mapping_problems,
    slot_samples,
    slot_type,
    tool_arguments,
)
from orfeo.domain.slots import (
    BoolSlot,
    ChoiceSlot,
    DynamicSlot,
    IntSlot,
    NumberSlot,
    RefSlot,
    SlotSpec,
    TextSlot,
)

LIST_THREADS: dict[str, Json] = {
    "type": "object",
    "properties": {
        "folder": {"type": "string"},
        "unread": {"anyOf": [{"type": "boolean"}, {"type": "null"}]},
        "limit": {"type": "integer", "maximum": 50},
        "id": {"$ref": "#/$defs/Id"},
        "ids": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["id"],
    "$defs": {"Id": {"type": "string"}},
}
SLOTS: dict[str, SlotSpec] = {
    "thread": RefSlot(name="thread"),
    "count": IntSlot(name="count", minimum=1, maximum=20),
    "unread": BoolSlot(name="unread"),
}


def test_an_intent_fitting_its_tool_has_no_problem() -> None:
    binding = McpBinding(
        tool="list_threads",
        args={"id": "{thread}", "limit": "{count}", "unread": "{unread}", "folder": "inbox"},
    )
    assert mapping_problems(binding.args, SLOTS, {"unread"}, LIST_THREADS) == []


def test_every_mismatch_with_the_schema_is_reported() -> None:
    binding = McpBinding(
        tool="list_threads",
        args={"limit": "{unread}", "folder": "{count}", "flagged": True, "ids": "{thread}"},
    )
    assert mapping_problems(binding.args, SLOTS, set(), LIST_THREADS) == [
        "mcp.args.limit: slot 'unread' gives boolean, the tool takes integer",
        "mcp.args.folder: slot 'count' gives integer, the tool takes string",
        "mcp.args.flagged: the tool takes no argument 'flagged'",
        "mcp.args.ids: slot 'thread' gives string, the tool takes array",
        "mcp.args: the tool requires 'id', which no argument gives",
    ]


def test_a_required_argument_may_not_come_from_an_optional_slot() -> None:
    binding = McpBinding(tool="read_thread", args={"id": "{thread}"})
    assert mapping_problems(binding.args, SLOTS, {"thread"}, LIST_THREADS) == [
        "mcp.args.id: the tool requires it, but slot 'thread' is optional"
    ]


def test_a_schema_that_is_not_an_object_takes_no_argument() -> None:
    binding = McpBinding(tool="x")
    assert mapping_problems(binding.args, {}, set(), {"type": "array"}) == [
        "mcp.args: the tool's input schema is not an object"
    ]


def test_an_int_slot_fits_a_number_argument_and_a_number_slot_no_integer() -> None:
    schema: dict[str, Json] = {
        "properties": {"amount": {"type": "number"}, "count": {"type": "integer"}}
    }
    slots: dict[str, SlotSpec] = {
        "n": IntSlot(name="n", minimum=0, maximum=9),
        "x": NumberSlot(name="x"),
    }
    fits = McpBinding(tool="t", args={"amount": "{n}", "count": "{x}"})
    assert mapping_problems(fits.args, slots, set(), schema) == [
        "mcp.args.count: slot 'x' gives number, the tool takes integer"
    ]


def test_a_slot_in_a_list_of_one_gives_an_array() -> None:
    # A thread picked alone, sent where the tool takes a list of ids (D-206).
    listed: dict[str, Json] = {"id": "{thread}", "ids": ["{thread}"]}
    assert mapping_problems(listed, SLOTS, set(), LIST_THREADS) == []
    assert mapping_problems({"id": ["{thread}"]}, SLOTS, set(), LIST_THREADS) == [
        "mcp.args.id: slot 'thread' gives array, the tool takes string"
    ]


def test_a_value_read_before_an_undo_is_checked_by_name_only_until_the_call() -> None:
    where = "mcp.undo.args"
    read: dict[str, Json] = {"id": "{thread}", "ids": {"before": "categories[*].id"}}
    assert mapping_problems(read, SLOTS, set(), LIST_THREADS, where) == []
    assert mapping_problems({"flagged": {"before": "x"}}, SLOTS, set(), LIST_THREADS, where) == [
        "mcp.undo.args.flagged: the tool takes no argument 'flagged'",
        "mcp.undo.args: the tool requires 'id', which no argument gives",
    ]


@pytest.mark.parametrize(
    ("prop", "types"),
    [
        ({"type": "string"}, {"string"}),
        ({"type": ["string", "null", 3]}, {"string", "null"}),
        ({"anyOf": [{"type": "integer"}, {"$ref": "#/$defs/Id"}]}, {"integer", "string"}),
        ({"oneOf": [{"type": "integer"}, {"enum": ["a"]}]}, None),
        ({"anyOf": []}, None),
        ({"$ref": "#/definitions/Id"}, {"string"}),
        ({"$ref": "https://example.com/id.json"}, None),
        ({"$ref": "#/$defs/Missing"}, None),
        ({}, None),
        ("not a schema", None),
    ],
)
def test_admitted_types_follow_local_references_and_unions(
    prop: Json, types: set[str] | None
) -> None:
    root: dict[str, Json] = {
        "$defs": {"Id": {"type": "string"}},
        "definitions": {"Id": {"type": "string"}},
    }
    assert admitted_types(prop, root) == (None if types is None else frozenset(types))


def test_a_reference_that_loops_is_not_followed_forever() -> None:
    root: dict[str, Json] = {"$defs": {"Loop": {"$ref": "#/$defs/Loop"}}}
    assert admitted_types({"$ref": "#/$defs/Loop"}, root) is None


def test_each_slot_kind_has_its_json_type() -> None:
    assert [
        slot_type(slot)
        for slot in (
            IntSlot(name="a", minimum=0, maximum=1),
            NumberSlot(name="b"),
            BoolSlot(name="c"),
            RefSlot(name="d"),
            RefSlot(name="e", multiple=True, maximum=3),
            TextSlot(name="f"),
            ChoiceSlot(name="g", values={"uno": "one"}),
            DynamicSlot(name="h", source="apps"),
        )
    ] == ["integer", "number", "boolean", "string", "array", "string", "string", "string"]


def test_the_values_a_slot_may_give_are_listed_where_they_can_be() -> None:
    assert slot_samples(IntSlot(name="a", minimum=1, maximum=20)) == (1, 20)
    folders = ChoiceSlot(name="b", values={"recibidos": "inbox", "enviados": "sent"})
    assert slot_samples(folders) == ("inbox", "sent")
    assert slot_samples(BoolSlot(name="c")) == (True, False)
    assert slot_samples(NumberSlot(name="d", minimum=0.0, maximum=2.5)) == (0, 2.5)
    assert slot_samples(NumberSlot(name="e")) == ()
    assert slot_samples(TextSlot(name="f")) == ()
    assert slot_samples(RefSlot(name="g")) == ()
    assert slot_samples(DynamicSlot(name="h", source="apps")) == ()


def test_a_tool_s_arguments_are_named_with_the_optional_ones_marked() -> None:
    assert tool_arguments(LIST_THREADS) == ["folder?", "unread?", "limit?", "id", "ids?"]
    assert tool_arguments({"type": "object"}) == []
    assert tool_arguments({"properties": {"a": {}}, "required": "a"}) == ["a?"]
