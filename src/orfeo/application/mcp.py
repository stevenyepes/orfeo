"""An MCP plugin's tools against its pins (D-181): what `orfeo mcp tools` lists, what
`orfeo mcp pin` checks and writes, which intents a probe of the server leaves idle, and
`McpServers`, the servers the daemon and `orfeo run` call tools on.

Nothing here reads what a server says about a tool beyond its name and input schema."""

import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime

from orfeo.application.plugins import UNCHECKED, Skipped
from orfeo.application.ports import (
    Failure,
    Glance,
    McpClient,
    McpPins,
    SchemaCheck,
    SignInNeeded,
    Unreachable,
)
from orfeo.domain.catalog import Catalog, Match
from orfeo.domain.errors import SlotValueError
from orfeo.domain.intent import Intent
from orfeo.domain.items import Item
from orfeo.domain.language import Language
from orfeo.domain.mcp import (
    ERROR_LIMIT,
    Json,
    McpBinding,
    McpUndo,
    PinState,
    ToolRead,
    ToolResult,
    ToolSpec,
    argument_use,
    before_path,
    call_text,
    clean,
    cut,
    mapping_problems,
    pin_reason,
    pin_state,
    pins_problems,
    read_result,
    render_args,
    result_text,
    result_value,
    schema_hash,
    slot_samples,
    tool_arguments,
)
from orfeo.domain.needs import glance_text
from orfeo.domain.plugins import Plugin, PluginSettings, Setting
from orfeo.domain.providers import Trust
from orfeo.domain.session import Reverse
from orfeo.domain.slots import RefSlot
from orfeo.domain.trouble import PluginFault, PluginTrouble


def bound(intents: Iterable[Intent]) -> list[tuple[Intent, McpBinding]]:
    """Each of `intents` that calls a tool, with its binding, by id."""
    return sorted(
        ((intent, intent.action) for intent in intents if isinstance(intent.action, McpBinding)),
        key=lambda pair: pair[0].id,
    )


@dataclass(frozen=True, slots=True)
class ToolRow:
    """A tool for `orfeo mcp tools`: its arguments, its pin's state, and the intents
    that call it. `arguments` is empty for a tool used but not on the server."""

    name: str
    state: PinState
    arguments: tuple[str, ...] = ()
    used_by: tuple[str, ...] = ()


def tool_rows(
    live: Sequence[ToolSpec], pins: Mapping[str, str], intents: Iterable[Intent]
) -> list[ToolRow]:
    """Every tool the server lists, as the server orders them, then each tool an intent
    calls that it does not list."""
    users: dict[str, list[str]] = {}
    for intent, binding in bound(intents):
        for tool in binding.tools():
            users.setdefault(tool, []).append(intent.id)
    rows = [
        ToolRow(
            spec.name,
            pin_state(spec.name, live, pins),
            tuple(tool_arguments(spec.input_schema)),
            tuple(users.get(spec.name, ())),
        )
        for spec in live
    ]
    listed = {spec.name for spec in live}
    rows.extend(
        ToolRow(tool, PinState.MISSING, (), tuple(ids))
        for tool, ids in sorted(users.items())
        if tool not in listed
    )
    return rows


def check_mapping(
    intent: Intent, schemas: Mapping[str, Mapping[str, Json]], check: SchemaCheck
) -> list[str]:
    """What is wrong with each call `intent` makes against its tool's live input schema,
    every problem: the action's, then the read before its undo and the undo's (D-206).
    For each, the arguments' names and kinds (`mapping_problems`), then each constant
    and each listable value of a slot checked by the schema's own validator."""
    binding = intent.action
    if not isinstance(binding, McpBinding):
        return []
    problems: list[str] = []
    for where, tool, args in binding.calls():
        schema = schemas.get(tool)
        if schema is None:
            problems.append(f"{where}: tool {tool} is not on the server")
            continue
        problems.extend(_call_mapping(intent, args, schema, check, where))
    return problems


def _call_mapping(
    intent: Intent,
    args: Mapping[str, Json],
    schema: Mapping[str, Json],
    check: SchemaCheck,
    where: str,
) -> list[str]:
    problems = mapping_problems(args, intent.slots, intent.optional, schema, where)
    if problems:
        return problems
    # Each argument alone, against the schema with nothing required: the rest of the
    # arguments are another argument's to check, and a `$ref` still finds its `$defs`.
    alone = {**schema, "required": []}
    for name, value in args.items():
        use = argument_use(value)
        if use is None:
            if before_path(value) is not None:
                # A value read before an undo is known only then, and checked then.
                continue
            values: tuple[Json, ...] = (value,)
            at_arg = f"{where}.{name}"
        else:
            slot, listed = use
            samples = slot_samples(intent.slots[slot])
            values = tuple([sample] for sample in samples) if listed else samples
            at_arg = f"{where}.{name} (slot {slot!r})"
        problems.extend(
            f"{at_arg}: {problem}"
            for sample in values
            for problem in check.problems(alone, {name: sample})
        )
    return problems


@dataclass(frozen=True, slots=True)
class Pinned:
    """The pins `orfeo mcp pin` wrote, each tool's."""

    pins: Mapping[str, str]


def pin(
    plugin: str,
    intents: Iterable[Intent],
    client: McpClient,
    store: McpPins,
    check: SchemaCheck,
) -> Pinned | list[str] | SignInNeeded | Failure:
    """Pin each tool `intents` call to its live input schema, once every intent's
    arguments fit it; otherwise every problem, each with its intent's id, and the lock
    is left as it was. A person runs this after reading the tools: what it pins is what
    a manifest was reviewed against."""
    used = bound(intents)
    if not used:
        return Failure(f"no intent of plugin {plugin!r} calls a tool: nothing to pin")
    live = client.list_tools()
    if isinstance(live, SignInNeeded | Failure):
        return live
    schemas = {spec.name: spec.input_schema for spec in live}
    problems: list[str] = []
    for intent, binding in used:
        if binding.tool not in schemas:
            problems.append(f"{intent.id}: tool {binding.tool} is not on the server")
            continue
        problems.extend(f"{intent.id}: {p}" for p in check_mapping(intent, schemas, check))
    if problems:
        return problems
    pins = {tool: schema_hash(schemas[tool]) for _, binding in used for tool in binding.tools()}
    if (failed := store.write(pins)) is not None:
        return failed
    return Pinned(pins)


def read_pins(store: McpPins) -> Mapping[str, str] | Failure:
    """The pins, or why they cannot be trusted: a lock with any bad entry is none."""
    pins = store.read()
    if isinstance(pins, Failure):
        return pins
    if problems := pins_problems(pins):
        return Failure(f"mcp.lock.json: {'; '.join(problems)}")
    return pins


def unpinned(
    unchecked: Iterable[Skipped], catalog: Catalog, pins_of: Callable[[Plugin], McpPins]
) -> list[Skipped]:
    """The intents not checked against their server, each with what its plugin's lock
    already tells without reaching it (D-181): a tool it does not pin is idle until
    `orfeo mcp pin`, and a lock that cannot be trusted says why; a pinned tool may still
    have changed on the server, so it stays unchecked."""
    locks: dict[str, Mapping[str, str] | Failure] = {}
    found: list[Skipped] = []
    for skip in unchecked:
        binding = None if skip.intent is None else catalog.get(skip.intent).action
        if not isinstance(binding, McpBinding):
            found.append(skip)
            continue
        name = skip.plugin.name
        if name not in locks:
            locks[name] = read_pins(pins_of(skip.plugin))
        pins = locks[name]
        if isinstance(pins, Failure):
            found.append(replace(skip, reason=str(pins)))
        elif (missing := next((t for t in binding.tools() if t not in pins), None)) is not None:
            why = pin_reason(name, missing, PinState.UNPINNED) or UNCHECKED
            found.append(replace(skip, reason=why))
        else:
            found.append(skip)
    return found


type Schemas = Mapping[str, Mapping[str, Json]]
"""Each tool a server lists, by name, with its input schema."""


@dataclass(frozen=True, slots=True)
class Survey:
    """A server against its pins: each intent calling a tool, by id, with why it is
    idle (D-151) or None; the live schemas, None when the server could not be listed;
    and whether it asks for a sign-in."""

    reasons: Mapping[str, str | None]
    live: Schemas | None = None
    signed_out: bool = False


def survey(plugin: str, intents: Iterable[Intent], client: McpClient, store: McpPins) -> Survey:
    """`intents` against the server's `tools/list` and the pins. The whole server is idle
    when it cannot be listed or the lock read: a lock with any bad entry is none."""
    used = bound(intents)
    if not used:
        return Survey({}, {})
    ids = [intent.id for intent, _ in used]
    pins = read_pins(store)
    live = pins if isinstance(pins, Failure) else client.list_tools()
    match live:
        case SignInNeeded() as needed:
            return Survey(dict.fromkeys(ids, needed.reason), signed_out=True)
        case Failure() as failed:
            return Survey(dict.fromkeys(ids, str(failed)))
        case _:
            pinned: Mapping[str, str] = {} if isinstance(pins, Failure) else pins
            reasons = {
                intent.id: next(
                    (
                        reason
                        for tool in binding.tools()
                        if (reason := pin_reason(plugin, tool, pin_state(tool, live, pinned)))
                        is not None
                    ),
                    None,
                )
                for intent, binding in used
            }
            return Survey(reasons, {spec.name: spec.input_schema for spec in live})


def probe(
    plugin: str, intents: Iterable[Intent], client: McpClient, store: McpPins
) -> dict[str, str | None]:
    """Each intent calling a tool, by id, with why it is idle (D-151), or None when its
    tool is on the server and pinned as it is now."""
    return dict(survey(plugin, intents, client, store).reasons)


def availability(reasons: Mapping[str, str | None]) -> str:
    """A server's intents as `orfeo config check` says them: all available, or how many,
    and each idle one with why."""
    idle = {intent: reason for intent, reason in sorted(reasons.items()) if reason is not None}
    count = len(reasons)
    if not count:
        return "no intent calls a tool"
    if not idle:
        return f"available ({count} intent{'' if count == 1 else 's'})"
    why: dict[str, list[str]] = {}
    for intent, reason in idle.items():
        why.setdefault(reason, []).append(intent)
    told = "; ".join(f"{', '.join(ids)}: {reason}" for reason, ids in why.items())
    return f"{count - len(idle)} of {count} available; idle {told}"


@dataclass(frozen=True, slots=True)
class Called:
    """A tool that was called (D-181): the plugin whose server answered, the tool, and
    what its result came to."""

    plugin: Plugin
    tool: str
    read: ToolRead
    undo: Reverse | None = None
    """How "deshaz" takes it back, rendered before it ran (D-206); None without one."""

    @property
    def target(self) -> str:
        """The call as the history and a failure name it: `mcp mailspring:list_threads`."""
        return f"mcp {self.plugin.name}:{self.tool}"

    @property
    def trust(self) -> Trust | None:
        """How far the server is, when past this machine (D-134): a reply's trust."""
        reaches = self.plugin.reaches
        return None if reaches is Trust.LOCAL else reaches


@dataclass(frozen=True, slots=True)
class McpChange:
    """Which intents are idle changed. `signed_out` names each plugin that has just come
    to need a sign-in: told once, until it is signed in again."""

    signed_out: tuple[str, ...] = ()


type Connect = Callable[[Plugin, Mapping[str, Setting]], tuple[McpClient, McpPins]]
"""A client for a plugin's `[mcp]` server, given its settings in config.toml, where a
bearer token's reference is (D-161); and its pins."""
type Listener = Callable[[McpChange], None]
type Log = Callable[[str], None]


def _quiet(_message: str) -> None:
    return None


@dataclass(slots=True)
class _Host:
    """One plugin's server, as last checked. Changed only under `McpServers._lock`."""

    plugin: Plugin
    table: Mapping[str, Setting]
    client: McpClient
    pins: McpPins
    intents: tuple[Intent, ...]
    checked: bool = False
    live: Schemas | None = None
    reasons: dict[str, str | None] = field(default_factory=dict[str, str | None])
    signed_out: bool = False

    def idle(self) -> dict[str, str]:
        """Each intent that may not call its tool now, with why: all of them, unchecked."""
        found: dict[str, str] = {}
        for intent in self.intents:
            reason = self.reasons.get(intent.id, UNCHECKED) if self.checked else UNCHECKED
            if reason is not None:
                found[intent.id] = reason
        return found


class McpServers:
    """The MCP servers of the enabled, allowed plugins, and which of their intents may
    call a tool now (D-181). Thread-safe: probes and calls run in worker threads, each
    reaching a server outside the lock.

    It outlives an executor: `assemble` is told the intents of each build, and keeps
    what it knows of a plugin whose `plugin.toml` and intents are as they were. An
    intent is idle until its server is checked; `probe` checks them, and a call finding
    its server unreachable, or asking for a sign-in, makes all of that server's intents
    idle. Either tells `listen`'s listener, so the daemon builds its catalog anew."""

    def __init__(self, connect: Connect, check: SchemaCheck, *, log: Log = _quiet) -> None:
        self._connect: Connect = connect
        self._check: SchemaCheck = check
        self._log: Log = log
        self._lock: threading.Lock = threading.Lock()
        self._hosts: dict[str, _Host] = {}
        self._skipped: dict[str, str] = {}
        self._listener: Listener | None = None

    def listen(self, listener: Listener | None) -> None:
        self._listener = listener

    def assemble(
        self,
        callable_: Mapping[str, Plugin],
        skipped: Mapping[str, str],
        catalog: Catalog,
        settings: PluginSettings | None = None,
    ) -> None:
        """The intents a new build may call, by id with their plugin, and why each of the
        rest may not (`skipped`), which a call says; `settings` each plugin's table in
        config.toml, which its client is given."""
        settings = {} if settings is None else settings
        grouped: dict[str, tuple[Plugin, list[Intent]]] = {}
        for intent_id, plugin in sorted(callable_.items()):
            grouped.setdefault(plugin.name, (plugin, []))[1].append(catalog.get(intent_id))
        with self._lock:
            hosts: dict[str, _Host] = {}
            for name, (plugin, intents) in grouped.items():
                old = self._hosts.get(name)
                table = settings.get(name, {})
                same = old is not None and old.plugin == plugin and old.table == table
                if old is not None and same and old.intents == tuple(intents):
                    hosts[name] = old
                elif old is not None and same:
                    hosts[name] = _Host(plugin, table, old.client, old.pins, tuple(intents))
                else:
                    client, pins = self._connect(plugin, table)
                    hosts[name] = _Host(plugin, table, client, pins, tuple(intents))
            self._hosts = hosts
            self._skipped = dict(skipped)

    def idle(self) -> dict[str, str]:
        """Each intent that may not call its tool now, by id, with why (D-151)."""
        with self._lock:
            return {
                intent: reason
                for host in self._hosts.values()
                for intent, reason in host.idle().items()
            }

    def signed_out(self) -> tuple[str, ...]:
        """Each plugin whose server asks for a sign-in, by name (D-204): from the call or
        check that found it so, until a check succeeds."""
        with self._lock:
            return tuple(sorted(name for name, host in self._hosts.items() if host.signed_out))

    def waiting(self) -> bool:
        """Whether any server has an intent idle: a probe may change that."""
        with self._lock:
            return any(host.idle() for host in self._hosts.values())

    def probe(self, *, idle_only: bool = False) -> bool:
        """Check each server, or each with an intent idle, against its pins; whether any
        intent's availability changed."""
        with self._lock:
            hosts = [host for host in self._hosts.values() if not idle_only or host.idle()]
        changed = [self._probe(host) for host in hosts]
        return any(changed)

    def _probe(self, host: _Host) -> bool:
        found = survey(host.plugin.name, host.intents, host.client, host.pins)
        return self._settle(host, found)

    def _settle(self, host: _Host, found: Survey) -> bool:
        name = host.plugin.name
        with self._lock:
            if self._hosts.get(name) is not host:
                return False
            before = host.idle()
            host.checked, host.live, host.reasons = True, found.live, dict(found.reasons)
            news = found.signed_out and not host.signed_out
            # A sign-in is told again only after a check that succeeded: one that could
            # not reach the server says nothing of the token.
            if found.signed_out or found.live is not None:
                host.signed_out = found.signed_out
            after = host.idle()
        if before == after and not news:
            return False
        self._told(name, after, len(host.intents))
        listener = self._listener
        if listener is not None:
            listener(McpChange((name,) if news else ()))
        return True

    def _told(self, name: str, idle: Mapping[str, str], count: int) -> None:
        if not idle:
            self._log(f"mcp {name}: available ({count} intent{'' if count == 1 else 's'})")
            return
        for reason in sorted(set(idle.values())):
            ids = sorted(intent for intent, why in idle.items() if why == reason)
            self._log(f"mcp {name}: idle {', '.join(ids)}: {reason}")

    def describe(self, found: Match, *, now: datetime | None = None) -> str | Failure:
        """The call `found` would make, as its confirmation states it: plugin, tool and
        every argument (D-181); or why it could not be made now, so nothing is asked.
        `now`, in the user's zone, writes a span's dates (D-205)."""
        prepared = self._prepare(found, now)
        if isinstance(prepared, Failure):
            return prepared
        return call_text(prepared.host.plugin.name, prepared.binding.tool, prepared.arguments)

    def call(self, found: Match, *, now: datetime | None = None) -> Called | Failure:
        """Call the tool `found`'s intent names with its slot values, once its server
        has been checked against its pins again now and the arguments fit the tool's
        live schema; what its result came to, or why there is none. `now`, in the
        user's zone, writes a span's dates (D-205). An intent with an undo has it
        rendered first, from what a read before it gives, and fitted to its tool: one
        that could not be undone is not done (D-206)."""
        prepared = self._prepare(found, now)
        if isinstance(prepared, Failure):
            return prepared
        host, binding, target = prepared.host, prepared.binding, prepared.target
        language = Language(found.language)
        undo = None
        if binding.undo is not None:
            undo = self._undo_of(found, prepared, binding.undo, now)
            if isinstance(undo, Failure):
                return undo
        result = self._called(host, binding.tool, prepared.arguments)
        if isinstance(result, Failure):
            return result
        read = read_result(binding.result, result, language, host.table)
        if read.failure is not None:
            return _failed(host, target, read.failure, result, language)
        if read.skipped:
            self._log(f"{target}: skipped {read.skipped} entr{'y' if read.skipped == 1 else 'ies'}")
        return Called(host.plugin, binding.tool, read, undo)

    def _undo_of(
        self, found: Match, prepared: _Prepared, undo: McpUndo, now: datetime | None
    ) -> Reverse | Failure:
        """The undo of `found`'s call, rendered from its slots and what the read before
        it gives, and fitted to its tool's live schema; or why it cannot be, in which
        case nothing is done (D-206)."""
        host, intent = prepared.host, found.intent
        language = Language(found.language)
        target = f"mcp {host.plugin.name}:{undo.tool}"
        before: Json = None
        try:
            if undo.before is not None:
                read = undo.before
                arguments = render_args(
                    read.args, found.slots, optional=intent.optional, slots=intent.slots, now=now
                )
                looked = f"mcp {host.plugin.name}:{read.tool}"
                if problems := self._check.problems(prepared.schemas[read.tool], arguments):
                    return Failure(f"{looked}: the arguments do not fit the tool: {problems[0]}")
                result = self._called(host, read.tool, arguments)
                if isinstance(result, Failure):
                    return result
                if result.is_error:
                    said = cut(clean(result_text(result)), ERROR_LIMIT)
                    return _failed(host, looked, f"the tool failed: {said}", result, language)
                before = result_value(result)
            arguments = render_args(
                undo.args,
                found.slots,
                optional=intent.optional,
                slots=intent.slots,
                now=now,
                before=before,
            )
        except SlotValueError as error:
            return Failure(
                f"{target}: no undo, so nothing was done: {error}",
                told=_trouble(host, PluginFault.FAILED),
            )
        if problems := self._check.problems(prepared.schemas[undo.tool], arguments):
            return Failure(
                f"{target}: no undo, so nothing was done: the arguments do not fit the tool:"
                + f" {problems[0]}",
                told=_trouble(host, PluginFault.FAILED),
            )
        return Reverse(host.plugin.name, undo.tool, arguments)

    def reverse(self, undo: Reverse, language: Language) -> str | Failure:
        """Make an undo rendered when its action ran (D-206), once its server has been
        checked again now and its tool is pinned as it is now: the call as the history
        names it, or why it was not made."""
        target = f"mcp {undo.plugin}:{undo.tool}"
        with self._lock:
            host = self._hosts.get(undo.plugin)
        if host is None:
            return Failure(f"{target}: the plugin is not enabled now")
        schema = self._pinned_now(host, undo.tool, target)
        if isinstance(schema, Failure):
            return schema
        if problems := self._check.problems(schema, dict(undo.arguments)):
            return Failure(f"{target}: the arguments do not fit the tool: {problems[0]}")
        result = self._called(host, undo.tool, undo.arguments)
        if isinstance(result, Failure):
            return result
        if result.is_error:
            said = cut(clean(result_text(result)), ERROR_LIMIT)
            return _failed(host, target, f"the tool failed: {said}", result, language)
        return target

    def _pinned_now(self, host: _Host, tool: str, target: str) -> Mapping[str, Json] | Failure:
        """`tool`'s live schema once its server is checked again, if it is pinned as it
        is now; else why it may not be called."""
        _ = self._probe(host)
        pins = read_pins(host.pins)
        with self._lock:
            schema = None if host.live is None else host.live.get(tool)
            lost = host.live is None
        if isinstance(pins, Failure):
            return Failure(f"{target}: {pins}", told=_trouble(host, PluginFault.UNAVAILABLE))
        if schema is None:
            fault = PluginFault.NOT_RESPONDING if lost else PluginFault.UNAVAILABLE
            why = UNCHECKED if lost else f"tool {tool} is not on the server"
            return Failure(f"{target}: {why}", told=_trouble(host, fault))
        if pins.get(tool) != schema_hash(schema):
            state = PinState.CHANGED if tool in pins else PinState.UNPINNED
            why = pin_reason(host.plugin.name, tool, state) or UNCHECKED
            return Failure(f"{target}: {why}", told=_trouble(host, PluginFault.UNAVAILABLE))
        return schema

    def _prepare(self, found: Match, now: datetime | None) -> _Prepared | Failure:
        """The server, tool and arguments of `found`'s call, checked against the tool's
        live schema; or why it may not be made."""
        intent = found.intent
        binding = intent.action
        if not isinstance(binding, McpBinding):
            return Failure(f"{intent.id} calls no MCP tool")
        checked = self._checked(intent, binding)
        if isinstance(checked, Failure):
            return checked
        host, schemas = checked
        target = f"mcp {host.plugin.name}:{binding.tool}"
        try:
            arguments = binding.render(
                found.slots, optional=intent.optional, slots=intent.slots, now=now
            )
        except SlotValueError as error:
            return Failure(f"{target}: {error}")
        if problems := self._check.problems(schemas[binding.tool], arguments):
            return Failure(f"{target}: the arguments do not fit the tool: {problems[0]}")
        return _Prepared(host, binding, arguments, target, schemas)

    def _checked(self, intent: Intent, binding: McpBinding) -> tuple[_Host, Schemas] | Failure:
        """`intent`'s server, checked against its pins again now, and the live input
        schema of each tool it calls; or why it may not be called."""
        with self._lock:
            skipped = self._skipped.get(intent.id)
            host = next(
                (h for h in self._hosts.values() if any(i.id == intent.id for i in h.intents)),
                None,
            )
        if skipped is not None:
            return Failure(f"mcp {binding.tool}: {skipped}")
        if host is None:
            return Failure(f"mcp {binding.tool}: no server is known for {intent.id}")
        # Checked at every call, not only as last probed: a tool changed on the server,
        # or a pin changed in the lock, since then leaves the intent idle (D-181).
        _ = self._probe(host)
        return self._ready(host, intent, binding)

    def _ready(
        self, host: _Host, intent: Intent, binding: McpBinding
    ) -> tuple[_Host, Schemas] | Failure:
        with self._lock:
            reason = host.idle().get(intent.id)
            live: Schemas = {} if host.live is None else host.live
            schemas = {tool: live[tool] for tool in binding.tools() if tool in live}
            # Idle as a server lost (it could not be listed) or signed out, or for a tool
            # changed or unpinned: what the user is told differs, not the detail.
            fault = (
                PluginFault.SIGN_IN
                if host.signed_out
                else PluginFault.NOT_RESPONDING
                if host.live is None
                else PluginFault.UNAVAILABLE
            )
        if reason is not None or len(schemas) != len(binding.tools()):
            return Failure(
                f"mcp {host.plugin.name}:{binding.tool}: {reason or UNCHECKED}",
                told=_trouble(host, fault),
            )
        return host, schemas

    def _called(
        self, host: _Host, tool: str, arguments: Mapping[str, Json]
    ) -> ToolResult | Failure:
        """What calling `tool` gave; a server found unreachable, or asking for a sign-in,
        leaves all of its intents idle."""
        result = host.client.call_tool(tool, arguments)
        match result:
            case SignInNeeded() as needed:
                _ = self._settle(host, _lost(host, needed.reason, signed_out=True))
                return Failure(needed.reason, told=_trouble(host, PluginFault.SIGN_IN))
            case Unreachable() as unreachable:
                _ = self._settle(host, _lost(host, str(unreachable)))
                return replace(unreachable, told=_trouble(host, PluginFault.NOT_RESPONDING))
            case Failure() as failure:
                # A timeout the client told as such; any other answer was a failure.
                if failure.told is None:
                    return replace(failure, told=_trouble(host, PluginFault.FAILED))
                return failure
            case ToolResult():
                return result

    def glancer(self, intent: Intent) -> Glance | Failure:
        """What the reader reads of each item `intent` reads (D-196): its server checked
        against the pins once, here, for every item of a listing; then, per item, its
        tool called with the item's id in the intent's ref slot, and the result's
        `glance` projected, empty when nothing fills it. An item of another kind, an
        intent gone idle since or a call that fails fail that item alone."""
        binding = intent.action
        if not isinstance(binding, McpBinding) or binding.result.glance is None:
            return Failure(f"{intent.id} has no glance")
        refs = [
            (name, spec)
            for name, spec in intent.slots.items()
            if isinstance(spec, RefSlot) and not spec.multiple
        ]
        if len(refs) != 1:
            return Failure(f"{intent.id} names no single item")
        slot, spec = refs[0]
        checked = self._checked(intent, binding)
        if isinstance(checked, Failure):
            return checked
        host = checked[0]
        target = f"mcp {host.plugin.name}:{binding.tool}"

        def glance(item: Item) -> str | Failure:
            if item.kind != spec.kind:
                return Failure(f"{target}: an item of kind {item.kind!r} is not {spec.kind!r}")
            ready = self._ready(host, intent, binding)
            if isinstance(ready, Failure):
                return ready
            try:
                arguments = binding.render({slot: item.id}, optional=intent.optional)
            except SlotValueError as error:
                return Failure(f"{target}: {error}")
            if problems := self._check.problems(ready[1][binding.tool], arguments):
                return Failure(f"{target}: the arguments do not fit the tool: {problems[0]}")
            result = self._called(host, binding.tool, arguments)
            if isinstance(result, Failure):
                return result
            text = glance_text(binding.result, result)
            return Failure(f"{target}: the result failed") if text is None else text

        return glance


@dataclass(frozen=True, slots=True)
class _Prepared:
    host: _Host
    binding: McpBinding
    arguments: Mapping[str, Json]
    target: str
    schemas: Schemas


def _failed(
    host: _Host, target: str, failure: str, result: ToolResult, language: Language
) -> Failure:
    """A call whose result failed, told as the plugin words its server's own refusal
    when it is one (D-206), else as that plugin could not do it."""
    refused = None if host.plugin.mcp is None else host.plugin.mcp.refused
    said = None
    if refused is not None and result.is_error:
        said = refused.told(result_text(result), language)
    return Failure(f"{target}: {failure}", said=said or "", told=_trouble(host, PluginFault.FAILED))


def _trouble(host: _Host, fault: PluginFault) -> PluginTrouble:
    return PluginTrouble(host.plugin.name, fault)


def _lost(host: _Host, reason: str, *, signed_out: bool = False) -> Survey:
    """What a call that found its server gone, or asking for a sign-in, leaves: every
    intent of it idle until a probe reaches it again."""
    return Survey(dict.fromkeys((i.id for i in host.intents), reason), signed_out=signed_out)
