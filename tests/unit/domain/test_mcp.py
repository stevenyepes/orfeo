"""MCP tools as intents (D-181): the `mcp:` action, its result mapping, a plugin's
server, and the pins that keep a tool as it was reviewed."""

from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from orfeo.domain.catalog import Match
from orfeo.domain.dates import SpanQuery
from orfeo.domain.errors import ManifestError, SlotValueError
from orfeo.domain.execution import Ask, Call, Refusal, Refuse, plan
from orfeo.domain.intent import Command, Handler, Intent, Risk
from orfeo.domain.items import (
    ITEM_LABEL_LIMIT,
    ITEM_VERSION_LIMIT,
    ITEMS_LIMIT,
    Item,
    Role,
    items_problems,
)
from orfeo.domain.language import Language
from orfeo.domain.mcp import (
    READ_WORDS,
    ImportantMap,
    ItemsMap,
    Json,
    McpAuth,
    McpBinding,
    McpServer,
    NeedReader,
    PinState,
    Projection,
    ResultMap,
    TodoMap,
    TodoRead,
    ToolRead,
    ToolResult,
    ToolSpec,
    at,
    each_at,
    fill,
    pin_reason,
    pin_state,
    pins_problems,
    read_aloud,
    read_items,
    read_result,
    reply_text,
    result_text,
    result_value,
    schema_hash,
)
from orfeo.domain.providers import Trust
from orfeo.domain.slots import (
    BoolSlot,
    DateSlot,
    NumberSlot,
    RefSlot,
    SlotSpec,
    TextSlot,
)

THREADS = ItemsMap(path="[*]", id="id", label="{lastSender}: {subject}")
UNREAD = McpBinding(
    tool="list_threads",
    args={"unread": True, "limit": 20},
    result=ResultMap(
        items=THREADS,
        reply={Language.ES: "{count} hilos: {list}", Language.EN: "{count} threads: {list}"},
        empty={Language.ES: "Nada.", Language.EN: "Nothing."},
    ),
)
EXAMPLES = {Language.ES: ("¿tengo correo?",), Language.EN: ("any mail?",)}


def mcp_intent(
    binding: McpBinding,
    slots: dict[str, SlotSpec] | None = None,
    *,
    risk: Risk = Risk.GREEN,
    undo: Command | Handler | None = None,
    answers: bool = False,
) -> Intent:
    return Intent(
        id="mail_x",
        risk=risk,
        action=binding,
        slots=slots or {},
        examples=EXAMPLES,
        undo=undo,
        answers=answers,
    )


def problems_of(binding: McpBinding, slots: dict[str, SlotSpec] | None = None) -> list[str]:
    with pytest.raises(ManifestError) as caught:
        _ = mcp_intent(binding, slots)
    return list(caught.value.problems)


def test_an_mcp_intent_with_constants_and_a_result_map_is_valid() -> None:
    intent = mcp_intent(UNREAD)
    assert intent.action == UNREAD
    assert UNREAD.result.external


def test_any_kind_of_slot_may_fill_an_argument_unlike_an_argv() -> None:
    slots: dict[str, SlotSpec] = {
        "thread": RefSlot(name="thread"),
        "query": TextSlot(name="query"),
        "starred": BoolSlot(name="starred"),
        "limit": NumberSlot(name="limit", minimum=1, maximum=50),
    }
    binding = McpBinding(
        tool="search_emails",
        args={"id": "{thread}", "query": "{query}", "starred": "{starred}", "limit": "{limit}"},
    )
    assert mcp_intent(binding, slots).slots == slots


def test_every_slot_fills_exactly_one_argument_and_every_problem_is_reported() -> None:
    slots: dict[str, SlotSpec] = {
        "query": TextSlot(name="query"),
        "unused": BoolSlot(name="unused"),
    }
    binding = McpBinding(
        tool="search emails",
        args={
            "query": "{query}",
            "subject": "{query}",
            "from": "{sender}",
            "to": "mail of {query}",
            "bad name": 1,
            "deep": {"list": [1, float("inf"), "x {y}"]},
        },
    )
    assert problems_of(binding, slots) == [
        "mcp.tool: 'search emails' is not a tool name: up to 128 letters, digits, '_', '-'"
        + " and '.'",
        'mcp.args.to: a slot fills a whole argument, "{slot}", never part of one',
        "mcp.args.bad name: not an argument name",
        "mcp.args.deep.list.1: must be a finite number",
        'mcp.args.deep.list.2: a slot fills a whole argument, "{slot}", never part of one',
        "mcp.args.from: uses undeclared slot {sender}",
        "mcp: slot 'query' fills query, subject; a slot fills one argument",
        "mcp: slot 'unused' fills no argument",
    ]


def test_an_mcp_intent_takes_no_undo() -> None:
    with pytest.raises(ManifestError, match="an mcp intent cannot declare an undo"):
        _ = mcp_intent(UNREAD, undo=Command(("true",)))


def test_the_result_map_reports_every_problem() -> None:
    binding = McpBinding(
        tool="t",
        result=ResultMap(
            items=ItemsMap(path="threads[*].x", id="a..b", label="{a b} }"),
            reply={Language.ES: "{count} {to name}"},
            empty={Language.ES: " ", Language.EN: "vacío"},
            answer=True,
        ),
    )
    assert problems_of(binding) == [
        "mcp.result.items.path: 'threads[*].x' is not dotted keys ending in one [*], such as"
        + " '[*]' or 'data.items[*]'",
        "mcp.result.items.id: 'a..b' is not a field, such as 'id'",
        "mcp.result.items.label: {a b} is not a field, such as {subject} or {from.name}",
        "mcp.result.items.label: a brace outside a {field} placeholder; write {{ or }}",
        "mcp.result.items.label: names no field",
        "mcp.result: answer and reply exclude each other",
        "mcp.result.reply: missing for en",
        "mcp.result.reply.es: {to name} is not a field, such as {subject} or {from.name}",
        "mcp.result.empty.es: must not be empty",
    ]


def test_count_and_list_need_items_and_empty_needs_a_reply_with_items() -> None:
    said = {Language.ES: "{count}: {list}", Language.EN: "{count}: {list}"}
    binding = McpBinding(tool="t", result=ResultMap(reply=said, empty=said))
    assert problems_of(binding) == [
        "mcp.result.empty: only with items and reply or answer, said when none is read",
        "mcp.result.reply.en: {count} needs items",
        "mcp.result.reply.en: {list} needs items",
        "mcp.result.reply.es: {count} needs items",
        "mcp.result.reply.es: {list} needs items",
        "mcp.result.empty.en: {count} needs items",
        "mcp.result.empty.en: {list} needs items",
        "mcp.result.empty.es: {count} needs items",
        "mcp.result.empty.es: {list} needs items",
    ]


def test_the_important_flag_projection_and_their_reply_report_every_problem() -> None:
    said = {Language.ES: "{count}: {list}", Language.EN: "{count}: {list}"}
    marked = {Language.ES: "{count}, {important}", Language.EN: "{important}"}
    binding = McpBinding(
        tool="t",
        result=ResultMap(
            items=ItemsMap(
                path="[*]",
                id="id",
                label="{subject}",
                kind="Mail",
                important=ImportantMap(any="categories.name", setting="a label"),
            ),
            reply={**said, Language.EN: "{important}"},
            reply_important=marked,
            text=Projection(path="messages", each="plain", html=("body",), last=0),
        ),
    )
    assert problems_of(binding) == [
        "mcp.result.items.kind: 'Mail' is not a kind: dotted lowercase names, such as"
        + " 'mail.thread'",
        "mcp.result.items.important.any: 'categories.name' is not a list's field, such as"
        + " 'categories[*].name'",
        "mcp.result.items.important.setting: 'a label' is not a setting's key",
        "mcp.result.text.path: 'messages' is not dotted keys ending in one [*], such as"
        + " 'messages[*]'",
        "mcp.result.text.each: names no field",
        "mcp.result.text.html: 'body' is not a field each names",
        "mcp.result.text.last: must be from 1 to 20",
        "mcp.result.text: only with answer, for the model to read",
        "mcp.result.text: items are read by their labels instead",
        "mcp.result.reply.en: {important} is only for reply_important and"
        + " reply_needs_important",
    ]


READER = NeedReader(version="lastMessageReceivedTimestamp")
OVERVIEW = {Language.ES: "{count}. {needs} {asking}", Language.EN: "{count}. {needs} {asking}"}


def test_a_listing_read_by_the_reader_may_say_its_overview_by_need() -> None:
    items = ItemsMap(path="[*]", id="id", label="{subject}", kind="mail.thread", need=READER)
    said = {Language.ES: "{count}: {list}", Language.EN: "{count}: {list}"}
    binding = McpBinding(tool="t", result=ResultMap(items=items, reply=said, reply_needs=OVERVIEW))
    assert mcp_intent(binding).action == binding


def test_the_reader_and_reply_needs_report_every_problem() -> None:
    binding = McpBinding(
        tool="t",
        result=ResultMap(
            items=ItemsMap(
                path="[*]", id="id", label="{subject}", need=NeedReader(version="last seen")
            ),
            reply={Language.ES: "{needs}", Language.EN: "{latest}"},
            reply_needs={Language.ES: "{subject} {needs} {important} {list}"},
            reply_needs_important={Language.ES: "{important}", Language.EN: "{important}"},
        ),
    )
    assert problems_of(binding) == [
        "mcp.result.items.need.reader.version: 'last seen' is not a field, such as"
        + " 'lastMessageReceivedTimestamp'",
        "mcp.result.reply_needs_important: only with reply_needs and items.important, said in"
        + " reply_needs' place",
        "mcp.result.reply_needs.es: {subject} is not one of {count}, {important}, {list},"
        + " {needs}, {asking}, {latest}",
        "mcp.result.reply.en: {latest} is only for reply_needs and reply_needs_important",
        "mcp.result.reply.es: {needs} is only for reply_needs and reply_needs_important",
        "mcp.result.reply_needs: missing for en",
        "mcp.result.reply_needs.es: {important} is only for reply_important and"
        + " reply_needs_important",
    ]


def test_reply_needs_needs_a_reply_and_the_reader() -> None:
    plain = ItemsMap(path="[*]", id="id", label="{subject}")
    for result in (
        ResultMap(items=plain, reply=OVERVIEW, reply_needs=OVERVIEW),
        ResultMap(items=replace(plain, need=READER), reply_needs=OVERVIEW),
    ):
        problems = problems_of(McpBinding(tool="t", result=result))
        assert problems[0] == (
            "mcp.result.reply_needs: only with reply and items.need.reader, said in reply's place"
        )


GLANCE = Projection(path="messages[*]", each="{from.0.name}: {snippet}", last=1)
THREAD = RefSlot(name="thread", kind="mail.thread")


def reading_intent(result: ResultMap, role: Role | None = Role.READ) -> Intent:
    return replace(
        mcp_intent(McpBinding(tool="get_thread", args={"id": "{thread}"}), {"thread": THREAD}),
        action=McpBinding(tool="get_thread", args={"id": "{thread}"}, result=result),
        acts_on="mail.thread" if role else "",
        role=role,
    )


def test_an_intent_that_reads_an_item_may_give_the_reader_a_glance() -> None:
    intent = reading_intent(ResultMap(glance=GLANCE))
    assert isinstance(intent.action, McpBinding)
    assert intent.action.result.glance == GLANCE


def test_a_glance_is_only_on_an_intent_that_reads_one_item_and_reports_every_problem() -> None:
    with pytest.raises(ManifestError) as caught:
        _ = reading_intent(
            ResultMap(
                items=ItemsMap(path="[*]", id="id", label="{subject}"),
                glance=Projection(path="messages", each="plain", last=0),
            ),
            role=None,
        )
    assert list(caught.value.problems) == [
        "mcp.result.glance.path: 'messages' is not dotted keys ending in one [*], such as"
        + " 'messages[*]'",
        "mcp.result.glance.each: names no field",
        "mcp.result.glance.last: must be from 1 to 20",
        "mcp.result.glance: an item is glanced at by the intent that reads one",
        "mcp.result.glance: only for an intent of role read",
    ]


KEEPS = TodoMap(
    title="{subject}",
    link=Projection(path="messages[*]", each="{headerMessageId}", last=1),
    kind="mail.thread",
)
WHEN = DateSlot(name="when")
WHEN_OPTIONAL = frozenset({"when"})


def keeping_intent(
    result: ResultMap,
    *,
    role: Role = Role.LATER,
    slots: dict[str, SlotSpec] | None = None,
    optional: frozenset[str] = WHEN_OPTIONAL,
) -> Intent:
    """A mail kept as a to-do (D-200), its due day a slot that fills no argument."""
    return Intent(
        id="mail_later",
        risk=Risk.YELLOW,
        action=McpBinding(tool="get_thread", args={"id": "{thread}"}, result=result),
        slots={"thread": THREAD, "when": WHEN} if slots is None else slots,
        optional=optional,
        examples=EXAMPLES,
        acts_on="mail.thread",
        role=role,
    )


def test_an_intent_of_role_later_may_keep_the_item_it_reads_as_a_to_do() -> None:
    intent = keeping_intent(ResultMap(todo=KEEPS))
    assert isinstance(intent.action, McpBinding)
    assert intent.action.result.todo == KEEPS


def test_a_to_do_map_reports_every_problem() -> None:
    bad = TodoMap(
        title="Re: {subject",
        link=Projection(path="messages", each="<{headerMessageId}>", html=("x",), last=2),
        kind="Mail",
    )
    result = ResultMap(
        todo=bad,
        items=THREADS,
        reply={Language.ES: "{count}", Language.EN: "{count}"},
        answer=True,
        text=GLANCE,
        glance=GLANCE,
    )
    with pytest.raises(ManifestError) as caught:
        _ = keeping_intent(result)
    problems = list(caught.value.problems)
    for expected in (
        "mcp.result.todo.title: a brace outside a {field} placeholder; write {{ or }}",
        "mcp.result.todo.title: names no field",
        "mcp.result.todo.link.path: 'messages' is not dotted keys ending in one [*], such as"
        + " 'messages[*]'",
        "mcp.result.todo.link.html: 'x' is not a field each names",
        "mcp.result.todo.link.each: must be one {field} and nothing else",
        "mcp.result.todo.link.html: a link is never HTML",
        "mcp.result.todo.link.last: must be 1, the latest entry's",
        "mcp.result.todo.kind: 'Mail' is not a kind: dotted lowercase names, such as"
        + " 'mail.thread'",
        *(
            f"mcp.result.todo: not with {name}; what is said is the to-do's"
            for name in ("items", "reply", "answer", "text", "glance")
        ),
        "mcp.result.todo: only for an intent of role later acting on 'Mail'",
    ):
        assert expected in problems


def test_a_to_do_is_kept_only_by_an_intent_of_role_later_its_due_slots_optional() -> None:
    with pytest.raises(ManifestError) as caught:
        _ = keeping_intent(
            ResultMap(todo=KEEPS),
            role=Role.READ,
            slots={"thread": THREAD, "when": TextSlot(name="when")},
            optional=frozenset(),
        )
    assert list(caught.value.problems) == [
        "mcp.result.todo: slot 'when' must be a date of a moment, not a span",
        "mcp.result.todo: only for an intent of role later acting on 'mail.thread'",
        "mcp.result.todo: due slot 'when' must be optional",
    ]


def test_without_a_to_do_a_due_slot_must_fill_an_argument() -> None:
    with pytest.raises(ManifestError) as caught:
        _ = keeping_intent(ResultMap())
    assert "mcp: slot 'when' fills no argument" in caught.value.problems


def test_a_result_gives_a_to_do_its_title_and_the_latest_message_s_link_only() -> None:
    value: dict[str, Json] = {
        "subject": "Contrato\nde diciembre",
        "messages": [{"headerMessageId": "<a@x>"}, {"headerMessageId": "<b@x>", "body": "…"}],
    }
    read = read_result(ResultMap(todo=KEEPS), ToolResult(structured=value), Language.ES)
    assert read == ToolRead(todo=TodoRead("Contrato de diciembre", "<b@x>"))


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ({"messages": [{"headerMessageId": "<b@x>"}]}, TodoRead(None, "<b@x>")),
        ({"subject": "  ", "messages": []}, TodoRead(None, None)),
        ({"subject": "S", "messages": [{"id": "m1"}]}, TodoRead("S", None)),
        ({"subject": "S"}, TodoRead("S", None)),
    ],
)
def test_a_result_without_a_subject_or_a_message_id_gives_none_of_it(
    value: dict[str, Json], expected: TodoRead
) -> None:
    read = read_result(ResultMap(todo=KEEPS), ToolResult(structured=value), Language.ES)
    assert read == ToolRead(todo=expected)


def test_an_item_s_version_is_short_and_printable() -> None:
    items = (
        Item("t1", "a", version="1" * (ITEM_VERSION_LIMIT + 1)),
        Item("t2", "b", version="1\n2"),
    )
    assert items_problems(items) == [
        f"items.0.version: longer than {ITEM_VERSION_LIMIT} characters",
        "items.1.version: must not hold control characters",
    ]


def test_reply_important_needs_a_reply_and_items_marked_important() -> None:
    said = {Language.ES: "{count}", Language.EN: "{count}"}
    items = ItemsMap(path="[*]", id="id", label="{subject}")
    binding = McpBinding(tool="t", result=ResultMap(items=items, reply_important=said))
    assert problems_of(binding) == [
        "mcp.result.reply_important: only with reply and items.important, said in reply's place"
    ]


def test_a_field_indexes_a_list_by_position() -> None:
    senders: list[Json] = [{"name": "Ana"}, {"name": "Luis"}]
    entry: Json = {"from": senders, "tags": [{"n": "a"}, {"n": 2}]}
    assert at(entry, "from.0.name") == "Ana"
    assert at(entry, "from.1.name") == "Luis"
    assert at(entry, "from.2.name") is None
    assert at(entry, "from.x") is None
    assert each_at(entry, "tags[*].n") == ["a", 2]
    assert each_at(entry, "from[*]") == senders
    assert each_at(entry, "missing[*].n") == []


@pytest.mark.parametrize("path", ["[*]", "threads[*]", "data.items[*]"])
def test_an_items_path_is_dotted_keys_ending_in_one_list(path: str) -> None:
    items = ItemsMap(path=path, id="id", label="{subject}")
    assert ItemsMap.problems(items) == []


@pytest.mark.parametrize("path", ["", "threads", "[*][*]", "a[*].b[*]", ".a[*]", "a.[*]"])
def test_any_other_items_path_is_a_problem(path: str) -> None:
    assert ItemsMap(path=path, id="id", label="{subject}").problems() != []


def test_an_mcp_intent_that_replies_or_has_the_model_answer_may_answer_questions() -> None:
    assert mcp_intent(UNREAD, answers=True).answers
    answered = McpBinding(tool="email_stats", result=ResultMap(answer=True))
    assert mcp_intent(answered, answers=True).answers
    with pytest.raises(ManifestError, match="or an mcp intent that replies"):
        _ = mcp_intent(McpBinding(tool="email_stats"), answers=True)


def test_render_keeps_constants_and_gives_each_slot_its_json_value() -> None:
    binding = McpBinding(
        tool="t",
        args={
            "nested": {"a": [1]},
            "ids": "{thread}",
            "limit": "{limit}",
            "ratio": "{ratio}",
            "flag": "{flag}",
        },
    )
    rendered = binding.render({"thread": ("a", "b"), "limit": 20.0, "ratio": 2.5, "flag": False})
    assert rendered == {
        "nested": {"a": [1]},
        "ids": ["a", "b"],
        "limit": 20,
        "ratio": 2.5,
        "flag": False,
    }
    assert isinstance(rendered["limit"], int)
    nested = rendered["nested"]
    assert isinstance(nested, dict)
    nested["a"] = []
    assert binding.args["nested"] == {"a": [1]}


def test_an_optional_slot_not_given_leaves_its_argument_out_and_a_required_one_fails() -> None:
    binding = McpBinding(tool="t", args={"q": "{q}", "unread": True})
    assert binding.render({}, optional={"q"}) == {"unread": True}
    with pytest.raises(SlotValueError, match="q: no value for a slot the tool needs"):
        _ = binding.render({})


SINCE = SpanQuery(since='in:inbox since:"{hours} hours ago"', before=' before:"{hours} hours ago"')
DATED = McpBinding(tool="search_mail", args={"query": "{when}", "limit": 50})
FRIDAY = datetime(2026, 12, 4, 10, 30, tzinfo=ZoneInfo("America/Bogota"))


def test_a_span_fills_its_argument_written_from_its_dates_never_its_words() -> None:
    slots: dict[str, SlotSpec] = {"when": DateSlot(name="when", span=True, query=SINCE)}
    intent = mcp_intent(DATED, slots)
    rendered = DATED.render({"when": "ayer"}, slots=intent.slots, now=FRIDAY)
    assert rendered == {"query": 'in:inbox since:"35 hours ago" before:"10 hours ago"', "limit": 50}
    assert DATED.render({"when": "desde el lunes"}, slots=intent.slots, now=FRIDAY) == {
        "query": 'in:inbox since:"107 hours ago"',
        "limit": 50,
    }


@pytest.mark.parametrize(
    ("value", "now", "problem"),
    [
        ("ayer", None, "when: a span is written from the time now, not given"),
        ("mañana", FRIDAY, "when: that span has not begun yet"),
        ("pagar la luz", FRIDAY, "when: only a span with a query fills an argument"),
    ],
)
def test_a_span_that_cannot_be_written_fills_nothing(
    value: str, now: datetime | None, problem: str
) -> None:
    slots: dict[str, SlotSpec] = {"when": DateSlot(name="when", span=True, query=SINCE)}
    with pytest.raises(SlotValueError, match=problem):
        _ = DATED.render({"when": value}, slots=slots, now=now)


@pytest.mark.parametrize("slot", [DateSlot(name="when"), DateSlot(name="when", span=True)])
def test_a_date_fills_an_argument_only_as_a_span_with_a_query(slot: DateSlot) -> None:
    assert problems_of(DATED, {"when": slot}) == [
        "mcp: date slot 'when' fills an argument only as a span with a query"
    ]


def test_a_red_mcp_intent_is_asked_about_and_refused_without_a_voice() -> None:
    found = Match(mcp_intent(UNREAD, risk=Risk.RED), {}, "es")
    assert plan(found) == Refuse(Refusal.NEEDS_CONFIRMATION)
    assert plan(found, can_ask=True) == Ask(argv=None)
    assert plan(found, confirmed=True) == Call(UNREAD, toast=True)
    assert plan(Match(mcp_intent(UNREAD), {}, "es")) == Call(UNREAD, toast=False)


def test_fill_substitutes_fields_by_regex_and_never_reaches_attributes() -> None:
    value: Json = {"from": {"name": "Ana\u200b\nRuiz"}, "n": 3.0, "ok": True, "x": 2.5}
    assert fill("{from.name} {{n}} {n} {ok} {x}", value) == "Ana Ruiz {n} 3 true 2.5"
    assert fill("{from.__class__}", value) is None
    assert fill("{from}", value) is None
    assert fill("{missing}", value) is None
    assert fill("{count}", value, {"count": "7"}) == "7"


def test_read_items_skips_what_cannot_be_an_item_and_counts_it() -> None:
    entries: Json = [
        {"id": "t1", "lastSender": "Ana", "subject": "Factura"},
        {"id": 42, "lastSender": "Luis", "subject": "Hola"},
        {"id": "t1", "lastSender": "Ana", "subject": "again"},
        {"lastSender": "No id", "subject": "x"},
        {"id": True, "lastSender": "Bool", "subject": "x"},
        {"id": "t3", "subject": "no sender"},
        {"id": "bad\nid", "lastSender": "x", "subject": "y"},
        {"id": "x" * 201, "lastSender": "x", "subject": "y"},
        "not an object",
    ]
    read = read_items(THREADS, entries)
    assert read is not None
    assert read.items == (Item("t1", "Ana: Factura"), Item("42", "Luis: Hola"))
    assert (read.skipped, read.cut) == (7, 0)


def test_read_items_follows_the_path_and_finds_no_list_elsewhere() -> None:
    spec = ItemsMap(path="data.threads[*]", id="id", label="{subject}")
    value: Json = {"data": {"threads": [{"id": "a", "subject": "S"}]}}
    read = read_items(spec, value)
    assert read is not None
    assert read.items == (Item("a", "S"),)
    assert read_items(spec, {"data": {"threads": {"id": "a"}}}) is None
    assert read_items(THREADS, "plain text") is None


def test_read_items_holds_d_178_limits_cleans_and_cuts_labels() -> None:
    entries: Json = [
        {"id": f"t{n}", "lastSender": "\u202eAna\x07", "subject": "s" * 200} for n in range(60)
    ]
    read = read_items(THREADS, entries)
    assert read is not None
    assert len(read.items) == ITEMS_LIMIT
    assert (read.skipped, read.cut) == (0, 10)
    assert len(read.items[0].label) == ITEM_LABEL_LIMIT
    assert read.items[0].label.startswith("Ana: sss")
    assert read.items[0].label.endswith("…")
    assert items_problems(read.items) == []


def test_reply_text_says_the_count_and_the_first_labels_or_empty() -> None:
    items = tuple(Item(f"t{n}", f"L{n}") for n in range(7))
    result = UNREAD.result
    assert reply_text(result, Language.EN, [], items) == "7 threads: L0; L1; L2; L3; L4"
    assert reply_text(result, Language.ES, [], ()) == "Nada."
    plain = ResultMap(reply={Language.ES: "Saldo {balance}", Language.EN: "Balance {balance}"})
    assert reply_text(plain, Language.EN, {"balance": 12.5}) == "Balance 12.5"
    assert reply_text(plain, Language.EN, {"other": 1}) is None
    assert reply_text(ResultMap(answer=True), Language.EN, {"balance": 1}) is None


def test_the_result_value_is_structured_else_text_as_json_else_text() -> None:
    assert result_value(ToolResult({"a": 1}, ('[{"b": 2}]',))) == {"a": 1}
    assert result_value(ToolResult(None, ('[{"b": 2}]', "more"))) == [{"b": 2}]
    assert result_value(ToolResult(None, ("not json",))) == "not json"
    assert result_value(ToolResult()) is None


def test_the_result_text_is_its_text_blocks_else_its_structured_json() -> None:
    assert result_text(ToolResult({"a": "é"}, ("one", "two"))) == "one\ntwo"
    assert result_text(ToolResult({"a": "é"})) == '{"a": "é"}'
    assert result_text(ToolResult()) == ""


def test_a_schema_hash_is_canonical_whatever_the_order() -> None:
    one: dict[str, Json] = {"type": "object", "properties": {"id": {"type": "string"}}}
    two: dict[str, Json] = {"properties": {"id": {"type": "string"}}, "type": "object"}
    assert schema_hash(one) == schema_hash(two)
    assert schema_hash(one).startswith("sha256:")
    assert len(schema_hash(one)) == len("sha256:") + 64
    assert schema_hash(one) != schema_hash({"type": "object"})


def test_pins_problems_names_every_bad_entry() -> None:
    good = schema_hash({})
    assert pins_problems({"list_threads": good}) == []
    assert pins_problems({"bad name": good, "t": "md5:x"}) == [
        "'bad name' is not a tool name",
        "t: 'md5:x' is not 'sha256:' and 64 hex digits",
    ]


def test_a_tool_is_pinned_changed_unpinned_or_missing() -> None:
    schema: dict[str, Json] = {"type": "object"}
    live = [ToolSpec("list_threads", schema)]
    pinned = {"list_threads": schema_hash(schema)}
    assert pin_state("list_threads", live, pinned) is PinState.PINNED
    assert pin_state("list_threads", live, {}) is PinState.UNPINNED
    assert pin_state("list_threads", live, {"list_threads": schema_hash({})}) is PinState.CHANGED
    assert pin_state("read_thread", live, pinned) is PinState.MISSING
    assert pin_reason("mailspring", "list_threads", PinState.PINNED) is None
    assert pin_reason("mailspring", "x", PinState.UNPINNED) == (
        "not pinned: run orfeo mcp pin mailspring"
    )
    assert pin_reason("mailspring", "list_threads", PinState.CHANGED) == (
        "tool list_threads changed since pinned: review it, then orfeo mcp pin mailspring"
    )
    assert (
        pin_reason("m", "read_thread", PinState.MISSING) == "tool read_thread is not on the server"
    )


def test_a_server_on_this_machine_with_no_auth_is_fine() -> None:
    assert McpServer(url="http://127.0.0.1:2525/mcp").problems(Trust.LOCAL) == []
    oauth = McpServer(url="http://localhost:8765/mcp", auth=McpAuth.OAUTH, scopes=("read",))
    assert oauth.problems(Trust.LOCAL) == []


def test_a_server_reports_every_problem_and_never_echoes_a_token() -> None:
    server = McpServer(
        url="http://127.0.0.1/mcp",
        token="sk.live.123",  # noqa: S106 - a token written in place of a key's name
        scopes=("read", "read", "a b"),
        timeout_seconds=31,
    )
    problems = server.problems(Trust.LOCAL)
    assert problems == [
        "mcp.token: only with auth 'bearer'",
        "mcp.token: must name a key of [settings] secrets, whose reference config.toml gives;"
        + " never a reference or the token itself",
        "mcp.scopes: only with auth 'oauth'",
        "mcp.scopes: 'a b' is not a scope: printable ASCII, no space, quote or '\\'",
        "mcp.scopes: 'read' is listed twice",
        "mcp.timeout_seconds must be over 0 and at most 30",
    ]
    assert not any("sk.live" in problem for problem in problems)


def test_auth_needs_what_it_sends() -> None:
    bearer = McpServer(url="http://127.0.0.1/mcp", auth=McpAuth.BEARER)
    assert bearer.problems(Trust.LOCAL) == ["mcp.token: auth 'bearer' needs one"]
    keyed = McpServer(url="http://127.0.0.1/mcp", auth=McpAuth.BEARER, token="api_token")  # noqa: S106
    assert keyed.problems(Trust.LOCAL) == []
    named = McpServer(url="http://127.0.0.1/mcp", auth=McpAuth.BEARER, token="env:MAIL")  # noqa: S106
    assert named.problems(Trust.LOCAL) == [
        "mcp.token: must name a key of [settings] secrets, whose reference config.toml gives;"
        + " never a reference or the token itself"
    ]
    oauth = McpServer(url="http://127.0.0.1/mcp", auth=McpAuth.OAUTH)
    assert oauth.problems(Trust.LOCAL) == ["mcp.scopes: auth 'oauth' asks for at least one"]


@pytest.mark.parametrize(
    ("url", "reaches", "auth", "problem"),
    [
        ("ftp://127.0.0.1/mcp", Trust.LOCAL, McpAuth.NONE, "is not an http or https URL"),
        ("http://u:p@127.0.0.1/mcp", Trust.LOCAL, McpAuth.NONE, "must not hold credentials"),
        ("http://127.0.0.1/mcp?a=1", Trust.LOCAL, McpAuth.NONE, "query or fragment"),
        ("http://192.168.1.5/mcp", Trust.LOCAL, McpAuth.NONE, "'192.168.1.5' is not this machine"),
        ("http://192.168.1.5/mcp", Trust.LAN, McpAuth.OAUTH, "a token is sent only over https"),
    ],
)
def test_a_server_url_is_checked_against_where_the_plugin_reaches(
    url: str, reaches: Trust, auth: McpAuth, problem: str
) -> None:
    scopes = ("read",) if auth is McpAuth.OAUTH else ()
    problems = McpServer(url=url, auth=auth, scopes=scopes).problems(reaches)
    assert len(problems) == 1
    assert problem in problems[0]


def test_a_lan_server_without_a_token_or_over_https_is_fine() -> None:
    assert McpServer(url="http://192.168.1.5/mcp").problems(Trust.LAN) == []
    oauth = McpServer(url="https://mail.example/mcp", auth=McpAuth.OAUTH, scopes=("read",))
    assert oauth.problems(Trust.CLOUD) == []


def test_a_request_goes_only_with_answer_in_both_languages() -> None:
    asked = {Language.ES: "Resume estos correos."}
    assert ResultMap(request=asked).problems() == [
        "mcp.result.request: only with answer, which it is asked of",
        "mcp.result.request: missing for en",
    ]
    blank = {Language.ES: " ", Language.EN: "Sum these up."}
    assert ResultMap(answer=True, request=blank).problems() == [
        "mcp.result.request.es: must not be empty"
    ]
    whole = {Language.ES: "Resume estos correos.", Language.EN: "Sum these up."}
    assert ResultMap(answer=True, request=whole).problems() == []


def test_a_result_read_aloud_needs_a_text_and_no_request() -> None:
    text = Projection(path="messages[*]", each="{body}")
    right = ResultMap(answer=True, aloud=True, text=text)
    assert McpBinding(tool="get", result=right).problems() == []
    for wrong in (
        ResultMap(answer=True, aloud=True),
        ResultMap(
            answer=True,
            aloud=True,
            text=text,
            request={Language.ES: "léelo", Language.EN: "read it"},
        ),
    ):
        assert McpBinding(tool="get", result=wrong).problems() == [
            "mcp.result: answer read needs text, and no request"
        ]


def test_read_aloud_says_the_first_words_of_a_long_text() -> None:
    assert read_aloud("Hola  Ana") == "Hola Ana"
    assert read_aloud("x " * (READ_WORDS + 5)) == " ".join(["x"] * READ_WORDS) + "…"
