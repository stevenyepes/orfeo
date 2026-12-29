import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType

from orfeo.application.ports import (
    Failure,
    Fill,
    IntentHandler,
    IntentMatcher,
    Press,
    Reply,
    Steps,
)
from orfeo.domain.catalog import Choice, Match
from orfeo.domain.controls import filled_detail, press_summary
from orfeo.domain.errors import SlotValueError
from orfeo.domain.focus import ref_slot
from orfeo.domain.intent import Command, Handler, Meta, MetaKind
from orfeo.domain.items import bare
from orfeo.domain.mcp import McpBinding
from orfeo.domain.transcript import command_text

NO_HANDLERS: Mapping[str, IntentHandler] = MappingProxyType({})


@dataclass(frozen=True, slots=True)
class Interpretation:
    match: Match
    argv: tuple[str, ...] | None
    """What would run, or None when a handler could not resolve it."""
    failure: Failure | None = None
    """Why a handler could not resolve the match."""
    meta: MetaKind | None = None
    """Set for a meta intent, which Orfeo carries out itself and which has no argv."""
    reply: str | None = None
    """What a handler that only tells something would show (D-073)."""
    before: tuple[tuple[str, ...], ...] = ()
    """What would run ahead of `argv`, in order, for a handler's `Steps` (D-087)."""
    note: str | None = None
    """What was asked that it would not do (D-135)."""
    call: str | None = None
    """The MCP tool an intent would call and its arguments as JSON (D-181): never
    called, since a call may act."""


@dataclass(frozen=True, slots=True)
class Alternatives:
    """Two readings of a transcript: the daemon would ask "¿cuál?" (D-069)."""

    options: tuple[Interpretation, Interpretation]


def interpret(
    text: str,
    matcher: IntentMatcher,
    *,
    handlers: Mapping[str, IntentHandler] = NO_HANDLERS,
    now: datetime | None = None,
) -> Interpretation | Alternatives | None:
    """Resolve a transcript to what would run, without running it.

    A handler is asked for its argv: resolving only reads state (e.g. open windows).
    `now`, in the user's zone, writes a span's dates into a tool's arguments (D-205).
    """
    found = matcher.match(command_text(text))
    if found is None:
        return None
    if isinstance(found, Choice):
        first, second = found.options
        return Alternatives((_interpret(first, handlers, now), _interpret(second, handlers, now)))
    return _interpret(found, handlers, now)


def preview(text: str, templates: IntentMatcher) -> Interpretation | None:
    """What the templates make of `text` as it is typed (D-212): `interpret` without a
    model and without a handler, since resolving one reads the desktop, too slow for
    every key. A declarative command is rendered; a handler's match has no argv. A
    `Choice` only a model offers, so it is no preview."""
    found = templates.match(command_text(text))
    if not isinstance(found, Match):
        return None
    if isinstance(found.intent.action, Handler):
        return Interpretation(match=found, argv=None)
    return _interpret(found, NO_HANDLERS, None)


def _interpret(
    match: Match, handlers: Mapping[str, IntentHandler], now: datetime | None
) -> Interpretation:
    match match.intent.action:
        case Command() as command:
            return Interpretation(match=match, argv=command.render(match.slots))
        case Meta(kind=MetaKind.FOCUS_READ):
            note = "reads the item last read or picked; with none, the slot LLM hears it (D-203)"
            return Interpretation(match=match, argv=None, meta=MetaKind.FOCUS_READ, note=note)
        case Meta(kind=kind):
            return Interpretation(match=match, argv=None, meta=kind)
        case McpBinding() as binding:
            return _call(match, binding, now)
        case Handler(target=target):
            handler = handlers.get(target)
            if handler is None:
                return Interpretation(match, None, Failure(f"no built-in handler {target!r}"))
            return _resolved(match, target, handler)


def _call(match: Match, binding: McpBinding, now: datetime | None) -> Interpretation:
    optional, note = match.intent.optional, None
    if (ref := ref_slot(match.intent)) is not None and ref.name not in match.slots:
        optional = optional | {ref.name}
        note = f"{ref.name}: the {bare(ref.kind)} last read or picked (D-193)"
    try:
        arguments = binding.render(
            match.slots, optional=optional, slots=match.intent.slots, now=now
        )
    except SlotValueError as error:
        return Interpretation(match, None, Failure(str(error)))
    return Interpretation(
        match,
        None,
        note=note,
        call=f"{binding.tool} {json.dumps(arguments, ensure_ascii=False)}",
    )


def _resolved(match: Match, target: str, handler: IntentHandler) -> Interpretation:  # noqa: PLR0911 - one return per kind of resolution
    match handler.resolve(match):
        case Failure() as failure:
            return Interpretation(match, None, failure)
        case Reply(text=text):
            return Interpretation(match, None, reply=text)
        case Press(control=control):
            return Interpretation(
                match, None, note=f"would {press_summary(control)}; pressed nothing"
            )
        case Fill(target=field, append=append):
            would = filled_detail(field, appended=append)
            return Interpretation(match, None, note=f"would have {would}; typed nothing")
        case Steps(argvs=(*before, last), note=note):
            return Interpretation(match, last, before=tuple(before), note=note)
        case Steps():
            return Interpretation(match, None, Failure(f"{target}: resolved to no command"))
        case argv:
            return Interpretation(match, argv)
