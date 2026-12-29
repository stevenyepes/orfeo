"""Audio outputs (PipeWire sinks) and which one `audio_output_switch` picks (D-075)."""

from dataclasses import dataclass

from orfeo.domain.errors import OrfeoError


class OutputError(OrfeoError):
    """No output, or more than one, fits what was asked for."""


@dataclass(frozen=True, slots=True)
class Output:
    id: int
    name: str
    default: bool = False


def next_output(outputs: list[Output]) -> Output:
    """The output after the default one, by id, wrapping round; raises `OutputError` when
    there is nothing to switch to."""
    if len(outputs) < 2:
        raise OutputError("there is no other audio output to switch to")
    ordered = sorted(outputs, key=lambda o: o.id)
    current = next((i for i, o in enumerate(ordered) if o.default), -1)
    return ordered[(current + 1) % len(ordered)]


def named_output(outputs: list[Output], part: str) -> Output:
    """The one output whose name holds `part`, ignoring case; raises `OutputError` when
    none or several do."""
    found = [o for o in outputs if part.casefold() in o.name.casefold()]
    match found:
        case [output]:
            return output
        case []:
            raise OutputError(f"no audio output's name has {part!r}")
        case _:
            names = ", ".join(o.name for o in found)
            raise OutputError(f"{part!r} is in the name of several audio outputs: {names}")


def set_default_argv(output: Output) -> tuple[str, ...]:
    return ("wpctl", "set-default", str(output.id))
