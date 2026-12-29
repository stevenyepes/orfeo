"""The on-disk shape of a manifest. Only the shape: invariants live in the domain."""

from typing import Annotated, ClassVar, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Discriminator,
    Field,
    JsonValue,
    StrictBool,
    StrictFloat,
    StrictInt,
    Tag,
    model_validator,
)

from orfeo.domain.dates import SpanQuery
from orfeo.domain.intent import Action, Command, Handler, Intent, Meta, MetaKind, Risk
from orfeo.domain.items import ITEMS_LIMIT, Need, Role
from orfeo.domain.language import Language
from orfeo.domain.mcp import (
    TEXT_ENTRIES_LIMIT,
    ImportantMap,
    ItemsMap,
    McpBinding,
    McpCall,
    McpUndo,
    NeedMap,
    NeedReader,
    Projection,
    ResultMap,
    TodoMap,
)
from orfeo.domain.slots import (
    TEXT_MAX_LENGTH,
    BoolSlot,
    ChoiceSlot,
    DateSlot,
    DynamicSlot,
    IntSlot,
    NumberSlot,
    RefSlot,
    SlotSpec,
    TextSlot,
)


class _Strict(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True)


class _SlotDoc(_Strict):
    optional: StrictBool = False
    """A model may leave it out, though every template fills it or there is none
    (D-178)."""
    description: str = ""
    """What goes in it, for the model that fills it (D-239)."""


class IntSlotDoc(_SlotDoc):
    type: Literal["int"]
    range: tuple[int, int]


class ChoiceSlotDoc(_SlotDoc):
    """`values` work in every language; `phrases` are per language (D-036, D-042)."""

    type: Literal["choice"]
    values: Annotated[list[str] | dict[str, str], Field(min_length=1)] | None = None
    phrases: dict[Language, Annotated[dict[str, str], Field(min_length=1)]] | None = None

    @model_validator(mode="after")
    def _some_phrases(self) -> Self:
        if self.values is None and self.phrases is None:
            msg = "at least one of 'values' or 'phrases' is required"
            raise ValueError(msg)
        return self


class DynamicSlotDoc(_SlotDoc):
    type: Literal["dynamic"]
    source: str


class TextSlotDoc(_SlotDoc):
    type: Literal["text"]
    max_length: int = TEXT_MAX_LENGTH
    private: StrictBool = False
    """Words meant for someone else, kept out of every record (D-206)."""


class SpanQueryDoc(_Strict):
    """How a span is written as a tool's argument, from its dates alone (D-205)."""

    since: str
    before: str = ""


class DateSlotDoc(_SlotDoc):
    """A date, a time or both as said; with `span`, a stretch of days (D-205); with
    `repeat`, how often too (D-208)."""

    type: Literal["date"]
    span: StrictBool = False
    query: SpanQueryDoc | None = None
    repeat: StrictBool = False


class BoolSlotDoc(_SlotDoc):
    """True or false, filled by a model only (D-178)."""

    type: Literal["bool"]


class NumberSlotDoc(_SlotDoc):
    """A number that may have a fraction, filled by a model only (D-178)."""

    type: Literal["number"]
    min: StrictFloat | StrictInt | None = None
    max: StrictFloat | StrictInt | None = None


class RefSlotDoc(_SlotDoc):
    """An item of an earlier step's result, picked in a plan (D-178), of `kind` only
    (D-182). `max` is for a `multiple` one, which picks up to 50 when it is left out."""

    type: Literal["ref"]
    kind: str
    multiple: StrictBool = False
    max: StrictInt | None = None


class UndoDoc(_Strict):
    """An undo whose choice slots render through `inverse`, value to value (D-047)."""

    argv: list[str]
    inverse: Annotated[
        dict[str, Annotated[dict[str, str], Field(min_length=1)]], Field(min_length=1)
    ]


class UndoHandlerDoc(_Strict):
    """An undo a built-in handler resolves, from the match that ran (D-089)."""

    handler: str


class ImportantDoc(_Strict):
    """Which items are important: the config.toml setting whose value is looked for
    among the values at `any` (D-182)."""

    any: str
    setting: str


class NeedMapDoc(_Strict):
    """An item's need read from its `field`: the need its value maps to, else
    `otherwise` (D-194)."""

    field: str
    values: dict[str, Need]
    otherwise: Need | None = None


class ReaderDoc(_Strict):
    """Which field of an item tells when it changed, so its need is read again (D-196)."""

    version: str


class NeedReaderDoc(_Strict):
    """An item's need given by the reader where the data states none (D-196)."""

    reader: ReaderDoc


def _need_form(value: object) -> str:
    match value:
        case dict() if "reader" in value:
            return "reader"
        case dict():
            return "map"
        case _:
            return "need"


# Tagged so that a mistake in one form is reported once, not by every form tried.
type NeedDoc = Annotated[
    Annotated[Need, Tag("need")]
    | Annotated[NeedMapDoc, Tag("map")]
    | Annotated[NeedReaderDoc, Tag("reader")],
    Discriminator(_need_form),
]


class ItemsDoc(_Strict):
    """Where a tool's result lists items, which field of each is its id and what names
    it (D-178, D-181), what kind of item each is and which are important (D-182), and
    what each needs where the data says (D-194), or by the reader (D-196)."""

    path: str
    id: str
    label: str
    kind: str
    important: ImportantDoc | None = None
    need: NeedDoc | None = None


class TextDoc(_Strict):
    """What a model reads of a result: each entry at `path` as `each` fills it (D-182)."""

    path: str
    each: str
    html: list[str] = []
    last: StrictInt = TEXT_ENTRIES_LIMIT


class LinkDoc(_Strict):
    """The one field of a result's latest entry that finds its item again (D-200)."""

    path: str
    each: str
    last: StrictInt = 1


class TodoDoc(_Strict):
    """A to-do kept from the item a tool read: its title, its link, its kind (D-200)."""

    title: str
    link: LinkDoc
    kind: str


class McpResultDoc(_Strict):
    """How a tool's result is read (D-181): items, a reply, or an answer by the agent."""

    items: ItemsDoc | None = None
    reply: dict[Language, str] = {}
    reply_important: dict[Language, str] = {}
    reply_needs: dict[Language, str] = {}
    reply_needs_important: dict[Language, str] = {}
    empty: dict[Language, str] = {}
    answer: Literal["model", "read"] | None = None
    request: dict[Language, str] = {}
    text: TextDoc | None = None
    glance: TextDoc | None = None
    external: StrictBool = True
    todo: TodoDoc | None = None


class McpCallDoc(_Strict):
    """A tool called beside the action: the read before it an undo takes values from."""

    tool: str
    args: dict[str, JsonValue] = {}


class McpUndoDoc(_Strict):
    """`mcp.undo` (D-206): the tool "deshaz" calls, its arguments rendered when the
    action runs, and the read made just before it whose values they may name."""

    tool: str
    args: dict[str, JsonValue] = {}
    before: McpCallDoc | None = None

    def to_undo(self) -> McpUndo:
        before = self.before
        return McpUndo(
            tool=self.tool,
            args=self.args,
            before=None if before is None else McpCall(tool=before.tool, args=before.args),
        )


class McpDoc(_Strict):
    """`mcp:`, a tool of the plugin's MCP server (D-181): each argument a JSON constant,
    exactly `"{slot}"` or `["{slot}"]`; and maybe how it is undone (D-206)."""

    tool: str
    args: dict[str, JsonValue] = {}
    result: McpResultDoc = McpResultDoc()
    undo: McpUndoDoc | None = None

    def to_binding(self) -> McpBinding:
        result = self.result
        items = result.items
        return McpBinding(
            tool=self.tool,
            args=self.args,
            undo=None if self.undo is None else self.undo.to_undo(),
            result=ResultMap(
                items=None if items is None else _items(items),
                reply=result.reply,
                reply_important=result.reply_important,
                reply_needs=result.reply_needs,
                reply_needs_important=result.reply_needs_important,
                empty=result.empty,
                answer=result.answer is not None,
                aloud=result.answer == "read",
                request=result.request,
                text=None if result.text is None else _projection(result.text),
                glance=None if result.glance is None else _projection(result.glance),
                external=result.external,
                todo=None if result.todo is None else _todo(result.todo),
            ),
        )


def _items(doc: ItemsDoc) -> ItemsMap:
    important = doc.important
    return ItemsMap(
        path=doc.path,
        id=doc.id,
        label=doc.label,
        kind=doc.kind,
        important=None
        if important is None
        else ImportantMap(any=important.any, setting=important.setting),
        need=_need(doc.need),
    )


def _need(doc: Need | NeedMapDoc | NeedReaderDoc | None) -> Need | NeedMap | NeedReader | None:
    match doc:
        case NeedMapDoc(field=name, values=values, otherwise=otherwise):
            return NeedMap(field=name, values=values, otherwise=otherwise)
        case NeedReaderDoc(reader=reader):
            return NeedReader(version=reader.version)
        case _:
            return doc


def _todo(doc: TodoDoc) -> TodoMap:
    link = doc.link
    return TodoMap(
        title=doc.title,
        link=Projection(path=link.path, each=link.each, last=link.last),
        kind=doc.kind,
    )


def _projection(doc: TextDoc) -> Projection:
    return Projection(path=doc.path, each=doc.each, html=tuple(doc.html), last=doc.last)


type SlotDocs = (
    IntSlotDoc
    | ChoiceSlotDoc
    | DynamicSlotDoc
    | TextSlotDoc
    | DateSlotDoc
    | BoolSlotDoc
    | NumberSlotDoc
    | RefSlotDoc
)
type SlotDoc = Annotated[SlotDocs, Field(discriminator="type")]


class ManifestDoc(_Strict):
    id: str
    risk: Risk
    slots: dict[str, SlotDoc] = {}
    templates: dict[Language, list[str]] = {}
    examples: dict[Language, list[str]] = {}
    description: str = ""
    run: list[str] | None = None
    handler: str | None = None
    meta: MetaKind | None = None
    mcp: McpDoc | None = None
    undo: list[str] | UndoDoc | UndoHandlerDoc | None = None
    answers: StrictBool = False
    this_window: StrictBool = False
    acts_on: str = ""
    role: Role | None = None
    serves: list[Need] = []
    offer: dict[Language, str] = {}
    verb: dict[Language, str] = {}
    say: dict[Language, str] = {}
    ask: dict[Language, str] = {}
    asked_by: dict[Language, list[str]] = {}

    @model_validator(mode="after")
    def _one_action(self) -> Self:
        if [self.run, self.handler, self.meta, self.mcp].count(None) != 3:
            msg = "exactly one of 'run', 'handler', 'meta' or 'mcp' is required"
            raise ValueError(msg)
        return self

    def _action(self) -> Action:
        if self.run is not None:
            return Command(tuple(self.run))
        if self.meta is not None:
            return Meta(self.meta)
        if self.mcp is not None:
            return self.mcp.to_binding()
        return Handler(self.handler or "")

    def to_intent(self) -> Intent:
        return Intent(
            id=self.id,
            risk=self.risk,
            action=self._action(),
            slots={name: slot_spec(name, doc) for name, doc in self.slots.items()},
            templates={lang: tuple(sentences) for lang, sentences in self.templates.items()},
            undo=self._undo(),
            examples={lang: tuple(said) for lang, said in self.examples.items()},
            description=self.description,
            answers=self.answers,
            this_window=self.this_window,
            optional=frozenset(name for name, doc in self.slots.items() if doc.optional),
            slot_descriptions={
                name: doc.description for name, doc in self.slots.items() if doc.description
            },
            acts_on=self.acts_on,
            role=self.role,
            serves=frozenset(self.serves),
            offer=self.offer,
            verb=self.verb,
            say=self.say,
            ask=self.ask,
            asked_by={lang: tuple(starts) for lang, starts in self.asked_by.items()},
        )

    def _undo(self) -> Command | Handler | None:
        match self.undo:
            case None:
                return None
            case UndoHandlerDoc(handler=target):
                return Handler(target)
            case UndoDoc(argv=argv, inverse=inverse):
                return Command(tuple(argv), inverse=inverse)
            case argv:
                return Command(tuple(argv))


def slot_spec(name: str, doc: SlotDocs) -> SlotSpec:  # noqa: PLR0911 - one return per slot kind
    match doc:
        case IntSlotDoc(range=(low, high)):
            return IntSlot(name=name, minimum=low, maximum=high)
        case ChoiceSlotDoc(values=values, phrases=phrases):
            return ChoiceSlot(name=name, values=_spoken(values), phrases=phrases or {})
        case DynamicSlotDoc(source=source):
            return DynamicSlot(name=name, source=source)
        case TextSlotDoc(max_length=max_length, private=private):
            return TextSlot(name=name, max_length=max_length, private=private)
        case DateSlotDoc(span=span, query=query, repeat=repeat):
            spanned = None if query is None else SpanQuery(since=query.since, before=query.before)
            return DateSlot(name=name, span=span, query=spanned, repeat=repeat)
        case BoolSlotDoc():
            return BoolSlot(name=name)
        case NumberSlotDoc(min=low, max=high):
            return NumberSlot(
                name=name,
                minimum=None if low is None else float(low),
                maximum=None if high is None else float(high),
            )
        case RefSlotDoc(kind=kind, multiple=multiple, max=most):
            fallback = ITEMS_LIMIT if multiple else 1
            return RefSlot(
                name=name,
                kind=kind,
                multiple=multiple,
                maximum=fallback if most is None else most,
            )


def _spoken(values: list[str] | dict[str, str] | None) -> dict[str, str]:
    if isinstance(values, list):
        return {value: value for value in values}
    return values or {}
