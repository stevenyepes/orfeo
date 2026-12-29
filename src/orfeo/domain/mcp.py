"""Tools of MCP servers as intents (D-181): a plugin's `[mcp]` server, and the `mcp:`
action of a manifest, which calls one of its tools with arguments mapped from slots and
reads what comes back as items, a reply or text for the agent model.

A server's tools are never offered on their own: each one Orfeo calls is a manifest a
person wrote and reviewed, its risk the manifest's, and what the server says about a
tool (its description, its hints) reaches no model and decides nothing."""

import copy
import hashlib
import json
import math
import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from urllib.parse import urlsplit

from orfeo.domain.dates import DateError, query_text, read_span, span
from orfeo.domain.errors import SlotValueError
from orfeo.domain.html import html_text
from orfeo.domain.items import (
    ITEM_LABEL_LIMIT,
    ITEM_VERSION_LIMIT,
    ITEMS_LIMIT,
    Item,
    Need,
    is_qualified,
    item_id_problem,
    kind_problem,
)
from orfeo.domain.language import Language
from orfeo.domain.providers import Trust, loopback_host
from orfeo.domain.slots import (
    BoolSlot,
    ChoiceSlot,
    DateSlot,
    DynamicSlot,
    IntSlot,
    NumberSlot,
    RefSlot,
    SlotSpec,
    SlotValue,
    TextSlot,
)

type Json = bool | int | float | str | list[Json] | dict[str, Json] | None

CALL_TIMEOUT = 5.0
MAX_CALL_TIMEOUT = 30.0
"""A tool is called while the user waits for something to happen, as a handler is."""
RESULT_BYTES_LIMIT = 2 * 1024 * 1024
"""The most of a response body read: a thread with its HTML can be any size, and one
with images inline ran to 800 KiB (D-197)."""
REPLY_LIST_SHOWN = 5
"""Labels a reply's `{list}` names, the first of its items."""
ERROR_LIMIT = 120
"""The most of a tool's own error said, as of a plugin's (D-119)."""
PIN_PREFIX = "sha256:"
BEFORE = "before"
"""The key of an undo's argument that names a value read before the action (D-206)."""

_TOOL = re.compile(r"[A-Za-z0-9_.-]{1,128}")
_ARGUMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_-]{0,63}")
_KEY = r"[A-Za-z_][A-Za-z0-9_-]*"
# A field may index a list by position after its first key: `from.0.name`.
_PATH = rf"{_KEY}(?:\.(?:{_KEY}|\d+))*"
_FIELD = re.compile(_PATH)
_LIST = re.compile(rf"(?:({_PATH}))?\[\*\]")
_EACH = re.compile(rf"({_PATH})\[\*\](?:\.({_PATH}))?")
_SLOT_ARGUMENT = re.compile(r"\{([^{}]*)\}")
# Template tokens, left to right: `{{` and `}}` are literal braces, anything else in
# braces names a field. Substituted by regex, never `str.format`, whose fields reach
# attributes (`{x.__class__}`) of whatever they are given (AGENTS.md §2).
_TEMPLATE_TOKEN = re.compile(r"\{\{|\}\}|\{([^{}]*)\}")
_PIN = re.compile(r"sha256:[0-9a-f]{64}")
_ONE_FIELD = re.compile(rf"\{{{_PATH}\}}")
_SCOPE = re.compile(r"[\x21\x23-\x5b\x5d-\x7e]+")
COUNT = "count"
LIST = "list"
IMPORTANT = "important"
NEEDS = "needs"
ASKING = "asking"
LATEST = "latest"
"""A reply's own placeholders: how many items were read, the first labels, how many
of them are important, and, in `reply_needs`, the overview by need, what asks and the
newest of the rest."""
_NEEDS_FIELDS = (COUNT, IMPORTANT, LIST, NEEDS, ASKING, LATEST)
_NEEDS_IMPORTANT = "reply_needs_important"
TEXT_ENTRIES_LIMIT = 20
TEXT_ENTRY_LIMIT = 600
READ_WORDS = 120
LINK_LIMIT = 998
"""The longest link a to-do keeps: RFC 5322's longest line, so the longest Message-ID."""
"""Words of a result said as it is (`aloud`, D-189): a message read out, not a talk."""
_READ_ENTRY_LIMIT = 4000
"""A projection's entries and the characters of each: three messages of a thread fit
what a plan's model reads of a result (`LOOK_LIMIT`)."""


class McpAuth(StrEnum):
    """How Orfeo proves itself to the server: not at all, OAuth (`orfeo mcp login`), or
    a bearer token the user holds."""

    NONE = "none"
    OAUTH = "oauth"
    BEARER = "bearer"


REFUSAL_LIMIT = 120
"""The most of a refusal's words, as of a tool's own error (`ERROR_LIMIT`)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class McpRefusal:
    """A server's own refusal, told in the user's words (D-206): a tool's error whose
    text holds `contains` is said as `said` in the utterance's language, in place of
    "Mailspring couldn't do it"; Mailspring at Read Only refusing a write says how to
    allow it. The words are the plugin's, shown as its offers are."""

    contains: str
    said: Mapping[Language, str] = field(default_factory=dict[Language, str])

    def problems(self) -> list[str]:
        problems: list[str] = []
        if not self.contains.strip() or len(self.contains) > ERROR_LIMIT:
            problems.append(f"mcp.refused.contains: 1 to {ERROR_LIMIT} characters")
        if missing := sorted(set(Language) - self.said.keys()):
            problems.append(f"mcp.refused: missing for {', '.join(missing)}")
        problems.extend(
            f"mcp.refused.{language}: one line, 1 to {REFUSAL_LIMIT} characters"
            for language, words in sorted(self.said.items())
            if not words.strip() or clean(words) != words or len(words) > REFUSAL_LIMIT
        )
        return problems

    def told(self, error: str, language: Language) -> str | None:
        """What the user is told of `error`, a tool's error text as it came (JSON or
        not); None when it is not this refusal."""
        return self.said.get(language) if self.contains in clean(error) else None


@dataclass(frozen=True, slots=True, kw_only=True)
class McpServer:
    """A plugin's `[mcp]` table: the Streamable HTTP endpoint its tools are called at.

    `token` names the key of the plugin's settings that holds a bearer token: a key
    its `[settings] secrets` declares, whose reference, `env:VAR` or
    `secret:attribute=value`, the user writes in config.toml and Orfeo resolves into
    memory only (D-067, D-161). The plugin never names the secret itself, which would
    let it pick any of the user's. `scopes` are what an OAuth sign-in asks for,
    exactly. `Plugin` reports these problems with its own, against its `[network]
    reaches` and its declared secrets."""

    url: str
    auth: McpAuth = McpAuth.NONE
    token: str | None = None
    scopes: tuple[str, ...] = ()
    timeout_seconds: float = CALL_TIMEOUT
    refused: McpRefusal | None = None

    def problems(self, reaches: Trust) -> list[str]:
        problems = _url_problems(self.url, reaches, sends_token=self.auth is not McpAuth.NONE)
        if self.refused is not None:
            problems.extend(self.refused.problems())
        if self.auth is McpAuth.BEARER and self.token is None:
            problems.append("mcp.token: auth 'bearer' needs one")
        if self.token is not None:
            if self.auth is not McpAuth.BEARER:
                problems.append("mcp.token: only with auth 'bearer'")
            if not re.fullmatch(_KEY, self.token):
                # Never echo the value: a token or a reference pasted in by mistake must
                # not reach a log.
                problems.append(
                    "mcp.token: must name a key of [settings] secrets, whose reference"
                    + " config.toml gives; never a reference or the token itself"
                )
        if self.auth is McpAuth.OAUTH and not self.scopes:
            problems.append("mcp.scopes: auth 'oauth' asks for at least one")
        if self.scopes and self.auth is not McpAuth.OAUTH:
            problems.append("mcp.scopes: only with auth 'oauth'")
        problems.extend(
            f"mcp.scopes: {scope!r} is not a scope: printable ASCII, no space, quote or '\\'"
            for scope in self.scopes
            if not _SCOPE.fullmatch(scope)
        )
        problems.extend(
            f"mcp.scopes: {scope!r} is listed twice"
            for scope in sorted(set(self.scopes))
            if self.scopes.count(scope) > 1
        )
        if not 0 < self.timeout_seconds <= MAX_CALL_TIMEOUT:
            problems.append(f"mcp.timeout_seconds must be over 0 and at most {MAX_CALL_TIMEOUT:g}")
        return problems


def _url_problems(url: str, reaches: Trust, *, sends_token: bool) -> list[str]:
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        return [f"mcp.url: {url!r} is not an http or https URL with a host"]
    if parts.username is not None or parts.password is not None:
        return ["mcp.url: must not hold credentials; say them with auth"]
    if parts.query or parts.fragment:
        return ["mcp.url: must not have a query or fragment"]
    here = loopback_host(parts.hostname)
    # As for a provider (D-067): whether a host is on the LAN or beyond depends on the
    # network, but one that is not this machine sends data off it.
    if reaches is Trust.LOCAL and not here:
        return [
            f"mcp.url: {parts.hostname!r} is not this machine, but network.reaches is"
            + " 'local'; say 'lan' or 'cloud'"
        ]
    if sends_token and parts.scheme == "http" and not here:
        return ["mcp.url: a token is sent only over https, or over http to this machine"]
    return []


@dataclass(frozen=True, slots=True, kw_only=True)
class ImportantMap:
    """Which items are important (D-182): those with the value of the plugin's
    `setting` in config.toml among the values at `any` (`categories[*].name`). The value
    is the user's, never the manifest's: Gmail names its marker in the account's
    language ("Importantes"). With the setting not given, no item is important."""

    any: str
    setting: str

    def problems(self) -> list[str]:
        problems: list[str] = []
        if not _EACH.fullmatch(self.any):
            problems.append(
                f"mcp.result.items.important.any: {self.any!r} is not a list's field, such"
                + " as 'categories[*].name'"
            )
        if not re.fullmatch(_KEY, self.setting):
            problems.append(
                f"mcp.result.items.important.setting: {self.setting!r} is not a setting's key"
            )
        return problems


@dataclass(frozen=True, slots=True, kw_only=True)
class NeedMap:
    """An item's need read from its data (D-194): the need its `field`'s value maps to
    in `values`, else `otherwise`; None leaves it unknown."""

    field: str
    values: Mapping[str, Need]
    otherwise: Need | None = None

    def problems(self) -> list[str]:
        problems: list[str] = []
        if not _FIELD.fullmatch(self.field):
            problems.append(
                f"mcp.result.items.need.field: {self.field!r} is not a field, such as 'status'"
            )
        if not self.values:
            problems.append("mcp.result.items.need.values: maps no value to a need")
        return problems

    def of(self, entry: Json) -> Need | None:
        value = _scalar_text(at(entry, self.field))
        return self.otherwise if value is None else self.values.get(value, self.otherwise)


@dataclass(frozen=True, slots=True, kw_only=True)
class NeedReader:
    """An item's need given by the reader (D-182), where the data states none: each
    item's `version` field tells when it changed, so a need read before is read again
    only then."""

    version: str

    def problems(self) -> list[str]:
        if not _FIELD.fullmatch(self.version):
            return [
                f"mcp.result.items.need.reader.version: {self.version!r} is not a field, such"
                + " as 'lastMessageReceivedTimestamp'"
            ]
        return []


@dataclass(frozen=True, slots=True, kw_only=True)
class ItemsMap:
    """Where a result lists things a later step may pick (D-178): `path` reaches the
    list (`[*]`, `threads[*]`, `data.items[*]`), `id` the field of each that a tool takes
    back, `label` the template that names it to people (`{lastSender}: {subject}`).
    `kind` is what each item is (D-182), bare in a manifest and qualified with its
    plugin once loaded; `important` marks the items listed first. `need` is what each
    asks of the user where the data says (D-194): the same for all, or read from a
    field; or by the reader where it does not (D-182); without it, unknown."""

    path: str
    id: str
    label: str
    kind: str = ""
    important: ImportantMap | None = None
    need: Need | NeedMap | NeedReader | None = None

    def problems(self) -> list[str]:
        problems: list[str] = []
        if self.kind and not is_qualified(self.kind) and (problem := kind_problem(self.kind)):
            problems.append(f"mcp.result.items.kind: {problem}")
        if self.important is not None:
            problems.extend(self.important.problems())
        if isinstance(self.need, NeedMap | NeedReader):
            problems.extend(self.need.problems())
        if not _LIST.fullmatch(self.path):
            problems.append(
                f"mcp.result.items.path: {self.path!r} is not dotted keys ending in one"
                + " [*], such as '[*]' or 'data.items[*]'"
            )
        if not _FIELD.fullmatch(self.id):
            problems.append(f"mcp.result.items.id: {self.id!r} is not a field, such as 'id'")
        problems.extend(
            f"mcp.result.items.label: {problem}" for problem in template_problems(self.label)
        )
        if not template_fields(self.label):
            problems.append("mcp.result.items.label: names no field")
        return problems


@dataclass(frozen=True, slots=True, kw_only=True)
class TodoMap:
    """A to-do kept from the one item a tool read (D-200): `title` names it, a template
    of the result's fields (`{subject}`); `link` is the field that finds the item again
    outside the app, one value of the result's latest entry (a message's
    `{headerMessageId}`); `kind` is the bare kind of the item it came from. The title is
    someone else's text, taken only from the tool's result, never from a slot."""

    title: str
    link: Projection
    kind: str

    def problems(self) -> list[str]:
        problems: list[str] = []
        problems.extend(f"mcp.result.todo.title: {p}" for p in template_problems(self.title))
        if not template_fields(self.title):
            problems.append("mcp.result.todo.title: names no field")
        problems.extend(self.link.problems("mcp.result.todo.link"))
        if not _ONE_FIELD.fullmatch(self.link.each):
            problems.append("mcp.result.todo.link.each: must be one {field} and nothing else")
        if self.link.html:
            problems.append("mcp.result.todo.link.html: a link is never HTML")
        if self.link.last != 1:
            problems.append("mcp.result.todo.link.last: must be 1, the latest entry's")
        if (problem := kind_problem(self.kind)) is not None:
            problems.append(f"mcp.result.todo.kind: {problem}")
        return problems


@dataclass(frozen=True, slots=True)
class TodoRead:
    """What a result gave a to-do: its title and its link, None where it gave none."""

    title: str | None
    link: str | None


def todo_read(spec: TodoMap, value: Json) -> TodoRead:
    title = fill(spec.title, value)
    link = projected(spec.link, value, LINK_LIMIT)
    return TodoRead(title if title and title.strip() else None, link)


@dataclass(frozen=True, slots=True, kw_only=True)
class ResultMap:
    """How a tool's result reaches the user and the agent.

    `reply` is said per language, with `{count}` and `{list}` (the first labels) when
    there are `items`, and fields of the result; `empty` in its place when no item was
    read. `answer` hands the result's text to the agent model, which answers the
    request from it, as `ask_web` answers from snippets (D-127). `external` says the
    result holds text a third party wrote (a mail, a page): a plan step on it is a look
    (D-123), so a value read there fills a later slot only once confirmed aloud. It is
    true unless a manifest says otherwise, failing closed.

    `request` is what the agent answers from the result in place of what was heard,
    per language: "resúmeme los correos de ayer" asked of yesterday's subjects had the
    model look for a date the data never states, the search having applied it.

    `reply_important` is said in `reply`'s place when an item is important, with
    `{important}` their count (D-182). `text` is what a model reads of the result in
    place of its raw text (D-182): a thread's sender, date and words, not its first
    characters of JSON and HTML.

    `reply_needs` is said in the place of both when the reader has given a need to
    every item it reads, with `{needs}` the overview by need, `{asking}` what asks
    something and `{latest}` the newest of the rest (D-182, D-199);
    `reply_needs_important` in its place when an item is important. `glance` is what
    the reader reads of an item, through the intent that reads one: how its latest
    message begins (D-198), never the agent's projection."""

    items: ItemsMap | None = None
    reply: Mapping[Language, str] = field(default_factory=dict[Language, str])
    reply_important: Mapping[Language, str] = field(default_factory=dict[Language, str])
    reply_needs: Mapping[Language, str] = field(default_factory=dict[Language, str])
    reply_needs_important: Mapping[Language, str] = field(default_factory=dict[Language, str])
    empty: Mapping[Language, str] = field(default_factory=dict[Language, str])
    answer: bool = False
    aloud: bool = False
    """With `answer`: the projected `text` is the answer itself, said as written up to
    `READ_WORDS`, with no model between ("léeme el correo", D-189)."""
    request: Mapping[Language, str] = field(default_factory=dict[Language, str])
    text: Projection | None = None
    glance: Projection | None = None
    external: bool = True
    todo: TodoMap | None = None
    """The to-do a tool's read of one item keeps (D-200): what is said is the to-do's,
    so it comes with no items, reply, answer, text or glance."""

    def _todo_problems(self) -> list[str]:
        if self.todo is None:
            return []
        problems = self.todo.problems()
        others = (
            ("items", self.items is not None),
            ("reply", bool(self.reply)),
            ("empty", bool(self.empty)),
            ("answer", self.answer),
            ("text", self.text is not None),
            ("glance", self.glance is not None),
        )
        problems.extend(
            f"mcp.result.todo: not with {name}; what is said is the to-do's"
            for name, given in others
            if given
        )
        return problems

    def _glance_problems(self) -> list[str]:
        if self.glance is None:
            return []
        problems = self.glance.problems("mcp.result.glance")
        if self.items is not None:
            problems.append("mcp.result.glance: an item is glanced at by the intent that reads one")
        return problems

    def _needs_problems(self) -> list[str]:
        problems: list[str] = []
        if self.reply_needs and not (
            self.reply and self.items is not None and isinstance(self.items.need, NeedReader)
        ):
            problems.append(
                "mcp.result.reply_needs: only with reply and items.need.reader, said in"
                + " reply's place"
            )
        if self.reply_needs_important and not (
            self.reply_needs and self.items is not None and self.items.important is not None
        ):
            problems.append(
                "mcp.result.reply_needs_important: only with reply_needs and items.important,"
                + " said in reply_needs' place"
            )
        allowed = ", ".join(f"{{{name}}}" for name in _NEEDS_FIELDS)
        problems.extend(
            f"mcp.result.{key}.{language}: {{{name}}} is not one of {allowed}"
            for key, said in (
                ("reply_needs", self.reply_needs),
                ("reply_needs_important", self.reply_needs_important),
            )
            for language, text in sorted(said.items())
            for name in template_fields(text)
            if name not in _NEEDS_FIELDS
        )
        return problems

    def _text_problems(self) -> list[str]:
        problems: list[str] = []
        if self.aloud and (self.text is None or self.request):
            problems.append("mcp.result: answer read needs text, and no request")
        if self.text is not None:
            problems.extend(self.text.problems())
            if not self.answer:
                problems.append("mcp.result.text: only with answer, for the model to read")
            if self.items is not None:
                problems.append("mcp.result.text: items are read by their labels instead")
        return problems

    def problems(self) -> list[str]:
        problems = [] if self.items is None else self.items.problems()
        problems.extend(self._text_problems())
        problems.extend(self._glance_problems())
        problems.extend(self._needs_problems())
        problems.extend(self._todo_problems())
        if self.reply_important and not (
            self.reply and self.items is not None and self.items.important is not None
        ):
            problems.append(
                "mcp.result.reply_important: only with reply and items.important, said in"
                + " reply's place"
            )
        if self.answer and self.reply:
            problems.append("mcp.result: answer and reply exclude each other")
        if self.empty and not ((self.reply or self.answer) and self.items):
            problems.append(
                "mcp.result.empty: only with items and reply or answer, said when none is read"
            )
        if self.request and not self.answer:
            problems.append("mcp.result.request: only with answer, which it is asked of")
        if self.request and (missing := sorted(set(Language) - self.request.keys())):
            problems.append(f"mcp.result.request: missing for {', '.join(missing)}")
        problems.extend(
            f"mcp.result.request.{language}: must not be empty"
            for language, text in sorted(self.request.items())
            if not text.strip()
        )
        for key, said in (
            ("reply", self.reply),
            ("reply_important", self.reply_important),
            ("reply_needs", self.reply_needs),
            ("reply_needs_important", self.reply_needs_important),
            ("empty", self.empty),
        ):
            if said and (missing := sorted(set(Language) - said.keys())):
                problems.append(f"mcp.result.{key}: missing for {', '.join(missing)}")
            for language, text in sorted(said.items()):
                where = f"mcp.result.{key}.{language}"
                if not text.strip():
                    problems.append(f"{where}: must not be empty")
                problems.extend(f"{where}: {problem}" for problem in template_problems(text))
                problems.extend(
                    f"{where}: {{{name}}} needs items"
                    for name in template_fields(text)
                    if name in {COUNT, LIST} and self.items is None
                )
                problems.extend(
                    f"{where}: {{{IMPORTANT}}} is only for reply_important and"
                    + " reply_needs_important"
                    for name in template_fields(text)
                    if name == IMPORTANT and key not in {"reply_important", _NEEDS_IMPORTANT}
                )
                problems.extend(
                    f"{where}: {{{name}}} is only for reply_needs and reply_needs_important"
                    for name in template_fields(text)
                    if name in {NEEDS, ASKING, LATEST}
                    and key not in {"reply_needs", _NEEDS_IMPORTANT}
                )
        return problems


@dataclass(frozen=True, slots=True, kw_only=True)
class Projection:
    """What a model reads of a result (D-182): each entry at `path` (`messages[*]`)
    as `each` fills it, the last `last` of them, one per line; the fields `html` names
    turned to plain text first. A field missing or null is left empty, and an entry
    with none of its fields is left out (D-186)."""

    path: str
    each: str
    html: tuple[str, ...] = ()
    last: int = TEXT_ENTRIES_LIMIT

    def problems(self, where: str = "mcp.result.text") -> list[str]:
        problems: list[str] = []
        if not _LIST.fullmatch(self.path):
            problems.append(
                f"{where}.path: {self.path!r} is not dotted keys ending in one [*],"
                + " such as 'messages[*]'"
            )
        problems.extend(f"{where}.each: {p}" for p in template_problems(self.each))
        named = template_fields(self.each)
        if not named:
            problems.append(f"{where}.each: names no field")
        problems.extend(
            f"{where}.html: {name!r} is not a field each names"
            for name in self.html
            if name not in named
        )
        if not 1 <= self.last <= TEXT_ENTRIES_LIMIT:
            problems.append(f"{where}.last: must be from 1 to {TEXT_ENTRIES_LIMIT}")
        return problems


@dataclass(frozen=True, slots=True, kw_only=True)
class McpCall:
    """A call of a tool made beside an intent's own (D-206): the read before it whose
    result an undo takes values from. Its arguments are as an action's are."""

    tool: str
    args: Mapping[str, Json] = field(default_factory=dict[str, Json])

    def problems(self, where: str) -> list[str]:
        return _call_problems(self.tool, self.args, where)


@dataclass(frozen=True, slots=True, kw_only=True)
class McpUndo:
    """How "deshaz" takes an MCP action back (D-206): another tool of the same server,
    called with arguments rendered when the action runs, from the same slots, constants
    and, with `before`, what a read made just before the action gave: an argument
    `{before: path}` is the value at `path` in that result, a dotted path or one with
    `[*]` (`categories[*].id`), so the undo restores what was there, not a guess. The
    action runs only once its undo could be rendered and fits its tool."""

    tool: str
    args: Mapping[str, Json] = field(default_factory=dict[str, Json])
    before: McpCall | None = None

    def problems(self) -> list[str]:
        problems = _call_problems(self.tool, self.args, "mcp.undo", before=self.before is not None)
        if self.before is not None:
            problems.extend(self.before.problems("mcp.undo.before"))
        return problems


@dataclass(frozen=True, slots=True, kw_only=True)
class McpBinding:
    """An intent's `mcp:` action: the tool its plugin's server is asked to call, each
    argument a JSON constant, exactly `"{slot}"`, one slot of the intent, whole, or
    `["{slot}"]`, that slot's one value sent as a list of one (a thread's id where the
    tool takes `threadIds`); and how its result is read, and how it is undone. A slot
    never fills part of a string: arguments are JSON, so no quoting is needed, and none
    is attempted. `Intent` reports its problems with its own, which include that every
    slot fills exactly one argument."""

    tool: str
    args: Mapping[str, Json] = field(default_factory=dict[str, Json])
    result: ResultMap = field(default_factory=ResultMap)
    undo: McpUndo | None = None

    def problems(self) -> list[str]:
        problems = _call_problems(self.tool, self.args, "mcp")
        problems.extend(self.result.problems())
        if self.undo is not None:
            problems.extend(self.undo.problems())
        return problems

    def tools(self) -> tuple[str, ...]:
        """Every tool it calls: its own, then the read before it and its undo's (D-206),
        each of which must be pinned for it to run."""
        undo = self.undo
        if undo is None:
            return (self.tool,)
        before = () if undo.before is None else (undo.before.tool,)
        return tuple(dict.fromkeys((self.tool, *before, undo.tool)))

    def calls(self) -> tuple[tuple[str, str, Mapping[str, Json]], ...]:
        """Each call it makes, where its arguments are in the manifest, its tool and its
        arguments: what `orfeo mcp pin` checks against each tool's schema."""
        found: list[tuple[str, str, Mapping[str, Json]]] = [("mcp.args", self.tool, self.args)]
        if self.undo is not None:
            if self.undo.before is not None:
                before = self.undo.before
                found.append(("mcp.undo.before.args", before.tool, before.args))
            found.append(("mcp.undo.args", self.undo.tool, self.undo.args))
        return tuple(found)

    def slot_arguments(self) -> dict[str, list[str]]:
        """Each slot an argument names, and the arguments that name it."""
        used: dict[str, list[str]] = {}
        for name, value in self.args.items():
            if (use := argument_use(value)) is not None:
                used.setdefault(use[0], []).append(name)
        return used

    def render(
        self,
        values: Mapping[str, SlotValue],
        *,
        optional: Collection[str] = (),
        slots: Mapping[str, SlotSpec] | None = None,
        now: datetime | None = None,
    ) -> dict[str, Json]:
        """The arguments the tool is called with: each constant as written, each slot's
        value as JSON; a span's as its `query` writes its dates from `now` (D-205),
        never its words. An optional slot not given leaves its argument out; any other
        slot without a value is an error, as an argv's is."""
        return render_args(self.args, values, optional=optional, slots=slots, now=now)


def _call_problems(
    tool: str, args: Mapping[str, Json], where: str, *, before: bool = False
) -> list[str]:
    """What is wrong with a call's tool name and arguments; `before`, that an argument
    may name a value of the read made before it."""
    problems: list[str] = []
    if not _TOOL.fullmatch(tool):
        problems.append(
            f"{where}.tool: {tool!r} is not a tool name: up to 128 letters, digits,"
            + " '_', '-' and '.'"
        )
    for name, value in args.items():
        at_arg = f"{where}.args.{name}"
        if not _ARGUMENT.fullmatch(name):
            problems.append(f"{at_arg}: not an argument name")
        if argument_use(value) is not None:
            continue
        if (path := before_path(value)) is not None:
            if not before:
                problems.append(
                    f"{at_arg}: {{{BEFORE}: …}} is only for an undo's own arguments,"
                    + " with a before"
                )
            elif not (_FIELD.fullmatch(path) or _EACH.fullmatch(path)):
                problems.append(
                    f"{at_arg}: {path!r} is not dotted keys, or dotted keys with one [*]"
                )
            continue
        problems.extend(f"{at_arg}{problem}" for problem in _constant_problems(value))
    return problems


def render_args(  # noqa: PLR0913 - the arguments, the values, and what renders them
    args: Mapping[str, Json],
    values: Mapping[str, SlotValue],
    *,
    optional: Collection[str] = (),
    slots: Mapping[str, SlotSpec] | None = None,
    now: datetime | None = None,
    before: Json = None,
) -> dict[str, Json]:
    """`args` rendered: each constant as written, each slot's value as JSON (in a list
    of one for `["{slot}"]`), a span's written from `now` (D-205), and each `{before:
    path}` the value at `path` in `before`, what was read before the action (D-206). An
    optional slot not given leaves its argument out; any other slot without a value, or
    a path that finds nothing, is an error."""
    arguments: dict[str, Json] = {}
    for name, value in args.items():
        use = argument_use(value)
        if use is None:
            path = before_path(value)
            arguments[name] = copy.deepcopy(value) if path is None else _before_value(before, path)
            continue
        slot, listed = use
        spec = None if slots is None else slots.get(slot)
        if slot not in values:
            if slot not in optional:
                raise SlotValueError(f"{slot}: no value for a slot the tool needs")
            continue
        found = (
            written(spec, values[slot], now)
            if isinstance(spec, DateSlot)
            else slot_json(values[slot])
        )
        arguments[name] = [found] if listed else found
    return arguments


def _before_value(before: Json, path: str) -> Json:
    """The value at `path` in what was read before (D-206): a list at one with `[*]`,
    its empty entries left out. Nothing there is an error: an undo is never rendered
    from a guess."""
    if _EACH.fullmatch(path):
        found: Json = [value for value in each_at(before, path) if value is not None]
    else:
        found = at(before, path)
    if found is None or found == []:
        raise SlotValueError(f"{BEFORE}: nothing at {path} in what was read before")
    return found


def written(spec: DateSlot, value: SlotValue, now: datetime | None) -> str:
    """A span slot's value as its query writes it, from the days its words name at `now`
    (D-205); `SlotValueError` when it cannot be."""
    said = read_span(value) if isinstance(value, str) else None
    if spec.query is None or said is None:
        raise SlotValueError(f"{spec.name}: only a span with a query fills an argument")
    if now is None:
        raise SlotValueError(f"{spec.name}: a span is written from the time now, not given")
    try:
        return query_text(spec.query, span(said, now), now)
    except DateError as error:
        raise SlotValueError(f"{spec.name}: {error}") from error


def argument_slot(value: Json) -> str | None:
    """The slot an argument names, when it is exactly `"{slot}"`."""
    if isinstance(value, str) and (found := _SLOT_ARGUMENT.fullmatch(value)):
        return found.group(1)
    return None


def argument_use(value: Json) -> tuple[str, bool] | None:
    """The slot an argument names and whether its value goes in a list of one: exactly
    `"{slot}"`, or `["{slot}"]` (D-206)."""
    if (slot := argument_slot(value)) is not None:
        return slot, False
    if isinstance(value, list) and len(value) == 1 and (slot := argument_slot(value[0])):
        return slot, True
    return None


def before_path(value: Json) -> str | None:
    """The path an undo's argument names in what was read before, when it is exactly
    `{before: path}` (D-206)."""
    if not isinstance(value, dict) or set(value) != {BEFORE}:
        return None
    path = value[BEFORE]
    return path if isinstance(path, str) else None


def _constant_problems(value: Json) -> list[str]:
    """What is wrong with a constant argument, each with where in it: a number JSON
    cannot carry, or a slot's placeholder, which fills only a whole argument."""
    match value:
        case float() if not math.isfinite(value):
            return [": must be a finite number"]
        case str() if _SLOT_ARGUMENT.search(value):
            return [': a slot fills a whole argument, "{slot}", never part of one']
        case list():
            return [f".{n}{p}" for n, item in enumerate(value) for p in _constant_problems(item)]
        case dict():
            return [f".{k}{p}" for k, item in value.items() for p in _constant_problems(item)]
        case _:
            return []


def slot_json(value: SlotValue) -> Json:
    """A slot's value as a tool argument: a whole number without its `.0`, which a
    schema's `integer` may refuse, and a ref slot's ids as a list (D-178)."""
    match value:
        case tuple():
            return list(value)
        case float() if value.is_integer():
            return int(value)
        case _:
            return value


def template_problems(template: str) -> list[str]:
    """What is wrong with a label or reply template: a placeholder that names no field,
    or a brace outside one (`{{` and `}}` are literal)."""
    problems = [
        f"{{{name}}} is not a field, such as {{subject}} or {{from.name}}"
        for name in _template_names(template)
        if not _FIELD.fullmatch(name)
    ]
    rest = _TEMPLATE_TOKEN.sub("", template)
    if "{" in rest or "}" in rest:
        problems.append("a brace outside a {field} placeholder; write {{ or }}")
    return problems


def template_fields(template: str) -> list[str]:
    return [name for name in _template_names(template) if _FIELD.fullmatch(name)]


def _template_names(template: str) -> list[str]:
    return [m.group(1) for m in _TEMPLATE_TOKEN.finditer(template) if m.group(1) is not None]


def at(value: Json, path: str) -> Json:
    """The value at a dotted `path` in `value`; None where nothing is."""
    found = value
    for key in path.split("."):
        match found:
            case dict():
                found = found.get(key)
            case list() if key.isdigit():
                found = found[int(key)] if int(key) < len(found) else None
            case _:
                return None
    return found


def each_at(value: Json, path: str) -> list[Json]:
    """The values at `path` with one `[*]` (`categories[*].name`) in `value`: the field
    after it of each entry of the list before it; none where no list is there."""
    found = _EACH.fullmatch(path)
    if found is None:
        return []
    entries = at(value, found.group(1))
    if not isinstance(entries, list):
        return []
    rest = found.group(2)
    return [entry if rest is None else at(entry, rest) for entry in entries]


def fill(
    template: str,
    value: Json,
    extra: Mapping[str, str] | None = None,
    *,
    partial: bool = False,
) -> str | None:
    """`template` with each `{field}` replaced by that field of `value` (or `extra`'s,
    first), as text on one line; None when a field is missing or is not a plain value,
    a list or an object, which no sentence can hold. With `partial`, such a field is
    left empty instead, and None only when no field has text: a mail's sender without
    a display name is still a message to read (D-186)."""
    extra = {} if extra is None else extra
    missing = False
    found_any = False

    def substitute(found: re.Match[str]) -> str:
        nonlocal missing, found_any
        name = found.group(1)
        if name is None:
            return found.group(0)[0]
        if name in extra:
            return extra[name]
        text = _scalar_text(at(value, name))
        if text is None:
            missing = True
            return ""
        found_any = found_any or bool(text.strip())
        return text

    filled = _TEMPLATE_TOKEN.sub(substitute, template)
    if partial:
        return filled if found_any else None
    return None if missing else filled


def _scalar_text(value: Json) -> str | None:
    match value:
        case bool():
            return "true" if value else "false"
        case float() if value.is_integer():
            return str(int(value))
        case int() | float():
            return str(value)
        case str():
            return clean(value)
        case _:
            return None


def clean(text: str) -> str:
    """`text` on one line, without control or format characters: what a third party
    wrote, shown where Orfeo's own text is."""
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())


def cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else f"{text[: limit - 1]}…"


@dataclass(frozen=True, slots=True)
class ReadItems:
    """The items a result lists, as D-178 holds them: `skipped` counts the entries
    without a usable id or label, or with an id read before, `cut` those past
    `ITEMS_LIMIT`."""

    items: tuple[Item, ...]
    skipped: int = 0
    cut: int = 0


def read_items(spec: ItemsMap, value: Json, important: str | None = None) -> ReadItems | None:
    """The items at `spec.path` in `value`, or None when no list is there. Each takes
    its id from `spec.id`, a string or a whole number, and its label from `spec.label`,
    cleaned and cut to `ITEM_LABEL_LIMIT`; one lacking either is skipped, not a failure,
    since a server's list may hold anything. Each is of `spec.kind`; one whose values
    at `spec.important.any` hold `important` is important. They stay in the server's
    order, newest first for mail: "el primero" is the top one the user sees, and the
    important ones are only marked (D-192)."""
    found = _LIST.fullmatch(spec.path)
    prefix = None if found is None else found.group(1)
    entries = value if prefix is None else at(value, prefix)
    if not isinstance(entries, list):
        return None
    read: list[Item] = []
    seen: set[str] = set()
    skipped = 0
    for entry in entries:
        item = _item(spec, entry, important)
        if item is None or item.id in seen:
            skipped += 1
            continue
        seen.add(item.id)
        read.append(item)
    items = tuple(read[:ITEMS_LIMIT])
    return ReadItems(items, skipped, len(entries) - skipped - len(items))


def _flagged(spec: ItemsMap, entry: Json, important: str | None) -> bool:
    if spec.important is None or not important:
        return False
    wanted = important.casefold()
    return any(
        isinstance(found, str) and found.casefold() == wanted
        for found in each_at(entry, spec.important.any)
    )


def _item(spec: ItemsMap, entry: Json, important: str | None = None) -> Item | None:
    match at(entry, spec.id):
        case bool():
            return None
        case int() as number:
            key = str(number)
        case str() as text:
            key = text
        case _:
            return None
    label = fill(spec.label, entry)
    if item_id_problem(key) is not None or label is None or not clean(label):
        return None
    match spec.need:
        case NeedMap():
            need, version = spec.need.of(entry), ""
        case NeedReader():
            need, version = None, _version(at(entry, spec.need.version))
        case _:
            need, version = spec.need, ""
    return Item(
        key,
        cut(clean(label), ITEM_LABEL_LIMIT),
        spec.kind,
        important=_flagged(spec, entry, important),
        need=need,
        version=version,
    )


def _version(value: Json) -> str:
    """An item's version as its data gives it; empty when it gives none fit to compare,
    which a cut one would not be."""
    text = _scalar_text(value)
    return "" if text is None or len(text) > ITEM_VERSION_LIMIT else text


def reply_text(
    result: ResultMap, language: Language, value: Json, items: Sequence[Item] = ()
) -> str | None:
    """What the user is told of a result: the reply in `language`, or `empty` when the
    result listed no item; None when there is no reply or a field it names is missing."""
    if not result.reply:
        return None
    if result.items is not None and not items and result.empty:
        return result.empty[language]
    labels = "; ".join(item.label for item in items[:REPLY_LIST_SHOWN])
    marked = sum(item.important for item in items)
    said = result.reply_important if marked and result.reply_important else result.reply
    extra = {COUNT: str(len(items)), LIST: labels, IMPORTANT: str(marked)}
    return fill(said[language], value, extra)


def projected(spec: Projection, value: Json, limit: int = TEXT_ENTRY_LIMIT) -> str | None:
    """`value` as `spec` projects it, one entry per line, each cut to `limit`
    characters; None when no list is at its path or no entry has its fields."""
    found = _LIST.fullmatch(spec.path)
    prefix = None if found is None else found.group(1)
    entries = value if prefix is None else at(value, prefix)
    if not isinstance(entries, list):
        return None
    lines: list[str] = []
    # From the newest back, so a long thread's earlier HTML is never turned to text.
    for entry in reversed(entries):
        line = fill(spec.each, _unhtml(entry, spec.html), partial=True)
        # A field left empty at the start leaves its separator: ": text" (D-186).
        if line is not None and (line := clean(line).lstrip(" ,:;")):
            lines.append(cut(line, limit))
            if len(lines) == spec.last:
                break
    return "\n".join(reversed(lines)) if lines else None


def _unhtml(entry: Json, fields: Sequence[str]) -> Json:
    """`entry` with each of `fields` that is a string turned from HTML to plain text."""
    if not fields or not isinstance(entry, dict):
        return entry
    changed = copy.deepcopy(entry)
    for name in fields:
        *parents, last = name.split(".")
        holder = at(changed, ".".join(parents)) if parents else changed
        if isinstance(holder, dict) and isinstance(text := holder.get(last), str):
            holder[last] = html_text(text)
    return changed


@dataclass(frozen=True, slots=True)
class ToolRead:
    """What a tool's result came to, as its manifest reads it (D-181): the items it
    lists, what the user is told (`said`), its whole text for a model to read, the
    entries skipped for lacking an id or a label; or why it is a failure. `todo` is
    what a result gave the to-do its manifest keeps (D-200), and then nothing else is."""

    items: tuple[Item, ...] = ()
    said: str | None = None
    text: str = ""
    skipped: int = 0
    failure: str | None = None
    todo: TodoRead | None = None


def read_result(
    result: ResultMap,
    called: ToolResult,
    language: Language,
    settings: Mapping[str, object] | None = None,
) -> ToolRead:
    """`called` read as `result` maps it. A result the server marks as an error fails
    with its first words; so does one without the list `items` names, or a field the
    reply names: the server's answer is not what the manifest was written for. Items
    without a reply are told by their first labels.

    With `items`, an `answer: model` result is read by its labels, numbered, not its
    raw text: a listing's ids and metadata would fill the model's share before a
    handful of entries had been read. None read, `empty` is said instead. With `text`,
    the model reads its projection, and a result it cannot project fails.

    `settings` is the plugin's table in config.toml, where `items.important` finds
    the value that marks an item (D-182)."""
    if called.is_error:
        said = cut(clean(result_text(called)), ERROR_LIMIT)
        return ToolRead(failure=f"the tool failed: {said}" if said else "the tool failed")
    value = result_value(called)
    if result.todo is not None:
        return ToolRead(todo=todo_read(result.todo, value))
    return _read_value(result, called, value, language, settings or {})


def _read_value(
    result: ResultMap,
    called: ToolResult,
    value: Json,
    language: Language,
    settings: Mapping[str, object],
) -> ToolRead:
    items: tuple[Item, ...] = ()
    skipped = 0
    if result.items is not None:
        found = read_items(result.items, value, _important(result.items, settings))
        if found is None:
            return ToolRead(failure=f"the result has no list at {result.items.path}")
        items, skipped = found.items, found.skipped
    said: str | None = None
    if result.reply:
        said = reply_text(result, language, value, items)
        if said is None:
            return ToolRead(failure="the result lacks a field its reply names")
    elif items and not result.answer:
        said = "; ".join(item.label for item in items[:REPLY_LIST_SHOWN])
    elif result.answer and result.items is not None:
        if not items and result.empty:
            said = result.empty[language]
        labels = "\n".join(f"{n}. {item.label}" for n, item in enumerate(items, start=1))
        return ToolRead(items, said, labels, skipped)
    if result.text is not None:
        return _projected_read(result.text, value, said, aloud=result.aloud)
    return ToolRead(items, said, result_text(called), skipped)


def read_aloud(text: str) -> str:
    """`text` as said aloud: its first `READ_WORDS` words, "…" where it goes on."""
    words = text.split()
    return " ".join(words) if len(words) <= READ_WORDS else " ".join(words[:READ_WORDS]) + "…"


def _projected_read(spec: Projection, value: Json, said: str | None, *, aloud: bool) -> ToolRead:
    text = projected(spec, value, _READ_ENTRY_LIMIT if aloud else TEXT_ENTRY_LIMIT)
    if text is not None:
        return ToolRead((), read_aloud(text) if aloud else said, text)
    found = _LIST.fullmatch(spec.path)
    prefix = None if found is None else found.group(1)
    if not isinstance(value if prefix is None else at(value, prefix), list):
        return ToolRead(failure=f"the result has no list at {spec.path}")
    return ToolRead(failure="no entry of the result has the fields its text names")


def _important(spec: ItemsMap, settings: Mapping[str, object]) -> str | None:
    if spec.important is None:
        return None
    found = settings.get(spec.important.setting)
    return found.strip() if isinstance(found, str) and found.strip() else None


def call_text(plugin: str, tool: str, arguments: Mapping[str, Json]) -> str:
    """A call as a confirmation states it, whole (D-181): `demeteo start_feature: title
    «Exportar CSV», budget 20`. Text goes in «», on one line; anything else as JSON."""
    said = ", ".join(f"{name} {_argument_text(value)}" for name, value in arguments.items())
    return f"{plugin} {tool}: {said}" if said else f"{plugin} {tool}"


def _argument_text(value: Json) -> str:
    if isinstance(value, str):
        return f"«{clean(value)}»"
    return clean(json.dumps(value, ensure_ascii=False))


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """A tool as a server's `tools/list` gives it: its name and the JSON schema of its
    arguments. Its description is never kept: no model reads what a server wrote."""

    name: str
    input_schema: Mapping[str, Json]


@dataclass(frozen=True, slots=True)
class ToolResult:
    """What a `tools/call` gave: its `structuredContent`, the text of its text content
    blocks in order, and whether the server says the call failed."""

    structured: Mapping[str, Json] | None = None
    texts: tuple[str, ...] = ()
    is_error: bool = False


def result_value(result: ToolResult) -> Json:
    """Where a result's data is: `structuredContent` when there is one, else the first
    text block parsed as JSON, else that text as it is (only an `answer` or a plain
    reply can use it then); None for a result with neither."""
    if result.structured is not None:
        return dict(result.structured)
    if not result.texts:
        return None
    try:
        parsed: Json = json.loads(result.texts[0])  # pyright: ignore[reportAny]
    except ValueError:
        return result.texts[0]
    return parsed


def result_text(result: ToolResult) -> str:
    """A result as text, for a model to read or for its first characters to say why it
    failed: its text blocks, else its structured content as JSON."""
    if result.texts:
        return "\n".join(result.texts)
    if result.structured is None:
        return ""
    return json.dumps(result.structured, ensure_ascii=False)


def schema_hash(schema: Mapping[str, Json]) -> str:
    """A tool's input schema pinned (D-181): the SHA-256 of its canonical JSON, keys
    sorted and no spaces, so the same schema hashes the same however a server orders
    or spaces it."""
    canonical = json.dumps(schema, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return f"{PIN_PREFIX}{hashlib.sha256(canonical.encode()).hexdigest()}"


def pins_problems(pins: Mapping[str, str]) -> list[str]:
    """What is wrong with an `mcp.lock.json`, every problem: a key that is no tool's
    name, a value that is no `sha256:` pin."""
    problems: list[str] = []
    for tool, pin in sorted(pins.items()):
        if not _TOOL.fullmatch(tool):
            problems.append(f"{tool!r} is not a tool name")
        if not _PIN.fullmatch(pin):
            problems.append(f"{tool}: {pin!r} is not 'sha256:' and 64 hex digits")
    return problems


class PinState(StrEnum):
    """A used tool against its pin and the server's list."""

    PINNED = "pinned"
    CHANGED = "changed"
    UNPINNED = "unpinned"
    MISSING = "missing"


def pin_state(tool: str, live: Iterable[ToolSpec], pins: Mapping[str, str]) -> PinState:
    spec = next((spec for spec in live if spec.name == tool), None)
    if spec is None:
        return PinState.MISSING
    if tool not in pins:
        return PinState.UNPINNED
    if pins[tool] != schema_hash(spec.input_schema):
        return PinState.CHANGED
    return PinState.PINNED


def pin_reason(plugin: str, tool: str, state: PinState) -> str | None:
    """Why an intent calling `tool` is idle (D-151), or None when it may run."""
    match state:
        case PinState.PINNED:
            return None
        case PinState.CHANGED:
            return f"tool {tool} changed since pinned: review it, then orfeo mcp pin {plugin}"
        case PinState.UNPINNED:
            return f"not pinned: run orfeo mcp pin {plugin}"
        case PinState.MISSING:
            return f"tool {tool} is not on the server"


def tool_arguments(schema: Mapping[str, Json]) -> list[str]:
    """A tool's arguments as its schema names them, an optional one with `?` after it
    (`id`, `limit?`), for a person to read: never a model (D-181)."""
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        return []
    required = _required(schema)
    return [name if name in required else f"{name}?" for name in properties]


def _required(schema: Mapping[str, Json]) -> set[str]:
    required = schema.get("required")
    if not isinstance(required, list):
        return set()
    return {name for name in required if isinstance(name, str)}


def mapping_problems(
    args: Mapping[str, Json],
    slots: Mapping[str, SlotSpec],
    optional: Collection[str],
    schema: Mapping[str, Json],
    where: str = "mcp.args",
) -> list[str]:
    """What is wrong with a call's arguments (`where` in the manifest) against its
    tool's input schema, every problem: an argument the tool does not take, one it
    requires that nothing gives or an optional slot may leave out, and a slot whose kind
    of value the argument does not take. The values themselves (a constant, an int
    slot's range, a choice's values) are checked with the schema's own validator,
    outside the domain (`slot_samples`); a value read before an undo, only at the call."""
    if schema.get("type", "object") != "object":
        return [f"{where}: the tool's input schema is not an object"]
    properties = schema.get("properties")
    properties = properties if isinstance(properties, dict) else {}
    problems: list[str] = []
    for name, value in args.items():
        if name not in properties:
            problems.append(f"{where}.{name}: the tool takes no argument {name!r}")
            continue
        use = argument_use(value)
        if use is None or use[0] not in slots:
            continue
        slot, listed = use
        given = "array" if listed else slot_type(slots[slot])
        taken = admitted_types(properties[name], schema)
        if taken is not None and not (given in taken or (given == "integer" and "number" in taken)):
            problems.append(
                f"{where}.{name}: slot {slot!r} gives {given}, the tool takes"
                + f" {' or '.join(sorted(taken))}"
            )
    for name in sorted(_required(schema)):
        if name not in args:
            problems.append(f"{where}: the tool requires {name!r}, which no argument gives")
        elif (use := argument_use(args[name])) is not None and use[0] in optional:
            problems.append(
                f"{where}.{name}: the tool requires it, but slot {use[0]!r} is optional"
            )
    return problems


def slot_type(slot: SlotSpec) -> str:
    """The JSON type of a slot's value as an argument (`slot_json`)."""
    match slot:
        case IntSlot():
            return "integer"
        case NumberSlot():
            return "number"
        case BoolSlot():
            return "boolean"
        case RefSlot(multiple=True):
            return "array"
        case ChoiceSlot() | DynamicSlot() | TextSlot() | DateSlot() | RefSlot():
            return "string"


_REF_DEPTH = 8
_REF_PREFIXES = ("#/$defs/", "#/definitions/")


def admitted_types(prop: Json, root: Mapping[str, Json], depth: int = 0) -> frozenset[str] | None:
    """The JSON types an argument's schema admits, followed through a local `$ref` and
    `anyOf` / `oneOf`; None where that cannot be told, which is never a problem."""
    if not isinstance(prop, dict) or depth > _REF_DEPTH:
        return None
    found: frozenset[str] | None = None
    match prop:
        case {"$ref": str() as ref} if ref.startswith(_REF_PREFIXES):
            section, _, name = ref[2:].partition("/")
            found = admitted_types(at(dict(root), f"{section}.{name}"), root, depth + 1)
        case {"type": str() as kind}:
            found = frozenset({kind})
        case {"type": list() as kinds}:
            found = frozenset(_strings(kinds))
        case {"anyOf": list() as branches} | {"oneOf": list() as branches}:
            each = [admitted_types(branch, root, depth + 1) for branch in branches]
            if each and all(kinds is not None for kinds in each):
                found = frozenset[str]().union(*(kinds for kinds in each if kinds is not None))
        case _:
            pass
    return found


def _strings(values: list[Json]) -> list[str]:
    return [value for value in values if isinstance(value, str)]


def slot_samples(slot: SlotSpec) -> tuple[Json, ...]:
    """Values a slot may give, to check against the schema where they can be listed: an
    int slot's ends, every choice, both booleans, a number slot's bounds. A text,
    dynamic or ref slot's values cannot be listed, so its kind alone is checked
    (`mapping_problems`)."""
    match slot:
        case IntSlot(minimum=low, maximum=high):
            return (low, high)
        case ChoiceSlot():
            return tuple(sorted(slot.allowed()))
        case BoolSlot():
            return (True, False)
        case NumberSlot(minimum=low, maximum=high):
            return tuple(slot_json(bound) for bound in (low, high) if bound is not None)
        case DynamicSlot() | TextSlot() | DateSlot() | RefSlot():
            return ()
