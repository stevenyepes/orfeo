"""Who else is recording from a microphone (D-109): the wake word pauses while another
app holds one, since a call or a voice chat is speech not meant for Orfeo."""

from collections.abc import Iterable
from dataclasses import dataclass

MICROPHONE_NODE = "orfeo"
"""The PipeWire node name of Orfeo's own microphone stream, so it can tell itself apart."""


@dataclass(frozen=True, slots=True)
class Capture:
    """One stream recording from a source, as the sound server lists it."""

    app: str
    """The application's name, or the stream's node name when it gives none."""
    node: str
    source: str
    """The name of the source it records from."""
    binary: str = ""
    virtual: bool = False
    """A stream the sound server's own modules make (an echo canceller, a loopback)."""
    monitor: bool = False
    """It records what an output plays, not a microphone."""
    corked: bool = False
    """Paused: holding the stream open without taking audio."""


def holders(captures: Iterable[Capture], ignore: Iterable[str] = ()) -> tuple[str, ...]:
    """The apps recording from a microphone besides Orfeo, sorted, each once. `ignore`
    names apps (by name or binary, any case) that never count, such as a remote desktop
    that holds the microphone for as long as it is open."""
    ignored = {name.strip().casefold() for name in ignore if name.strip()}
    found = {
        capture.app
        for capture in captures
        if not (capture.virtual or capture.monitor or capture.corked)
        and capture.node != MICROPHONE_NODE
        and capture.app.casefold() not in ignored
        and capture.binary.casefold() not in ignored
    }
    return tuple(sorted(found, key=str.casefold))


def own_source(captures: Iterable[Capture]) -> str | None:
    """The source Orfeo's microphone stream records from, if it is listed."""
    return next((c.source for c in captures if c.node == MICROPHONE_NODE), None)
