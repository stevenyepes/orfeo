from dataclasses import dataclass
from enum import StrEnum

from orfeo.domain.catalog import Match
from orfeo.domain.intent import Command, Handler, Meta, MetaKind, Risk
from orfeo.domain.mcp import McpBinding


class Refusal(StrEnum):
    NEEDS_CONFIRMATION = "needs voice confirmation, which only the daemon can ask for"
    UNKNOWN_HANDLER = "names a handler that is not built in"


@dataclass(frozen=True, slots=True)
class Run:
    argv: tuple[str, ...]
    toast: bool


@dataclass(frozen=True, slots=True)
class Refuse:
    reason: Refusal


@dataclass(frozen=True, slots=True)
class Resolve:
    """Ask the built-in handler `target` for argv, then run it like `Run`."""

    target: str
    toast: bool


@dataclass(frozen=True, slots=True)
class Handle:
    """Let the application carry out the meta intent `kind` (D-040); no argv of its own."""

    kind: MetaKind
    toast: bool


@dataclass(frozen=True, slots=True)
class Call:
    """Call the MCP tool `binding` names, with the match's slot values (D-181)."""

    binding: McpBinding
    toast: bool


@dataclass(frozen=True, slots=True)
class Ask:
    """Hold a red match until the user confirms it (D-019). Runs nothing yet."""

    argv: tuple[str, ...] | None
    """What a declarative `run` would execute, to show in the question; None otherwise."""


type Plan = Run | Resolve | Handle | Call | Ask | Refuse


def plan(match: Match, *, can_ask: bool = False, confirmed: bool = False) -> Plan:
    """Decide what a match may do.

    A red intent runs only once `confirmed`. Unconfirmed, it is held for confirmation
    where someone can be asked (`can_ask`: the daemon), and refused otherwise (D-034):
    a one-shot `orfeo run` has no next utterance to hear the "sí" in.
    """
    intent = match.intent
    if intent.risk is Risk.RED and not confirmed:
        if not can_ask:
            return Refuse(Refusal.NEEDS_CONFIRMATION)
        action = intent.action
        return Ask(argv=action.render(match.slots) if isinstance(action, Command) else None)
    toast = intent.risk is not Risk.GREEN
    match intent.action:
        case Handler(target=target):
            return Resolve(target=target, toast=toast)
        case Meta(kind=kind):
            return Handle(kind=kind, toast=toast)
        case Command() as command:
            return Run(argv=command.render(match.slots), toast=toast)
        case McpBinding() as binding:
            return Call(binding=binding, toast=toast)
