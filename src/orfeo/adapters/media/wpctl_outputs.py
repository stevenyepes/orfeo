import re

from orfeo.adapters.execution.subprocess_runner import run_captured
from orfeo.application.ports import Failure
from orfeo.domain.outputs import Output

# "│  *   53. E2x2 Analog Surround 2.1            [vol: 0.85]"; a name may hold brackets
# of its own ("… (HDMI) [Odyssey G80SD]"), so only the trailing volume is dropped.
_SINK = re.compile(
    r"^[\s│]*(?P<default>\*)?\s*(?P<id>\d+)\.\s+(?P<name>.*?)\s*(?:\[vol: [^\]]*\])?\s*$"
)
_SECTION = re.compile(r"^\S")
_PART = re.compile(r"^[\s│]*[├└]─\s*(?P<part>[^:]+):")


class WpctlOutputs:
    """Audio sinks, from the "Audio → Sinks" part of `wpctl status`: the only list
    wpctl prints, and wpctl is already how Orfeo sets volume and mute."""

    def __init__(self, program: str = "wpctl", timeout: float = 2.0) -> None:
        self._program: str = program
        self._timeout: float = timeout

    def outputs(self) -> list[Output] | Failure:
        output = run_captured((self._program, "status"), self._timeout)
        if isinstance(output, Failure):
            return output
        return parse_sinks(output)


def parse_sinks(status: str) -> list[Output]:
    sinks: list[Output] = []
    section, part = "", ""
    for line in status.splitlines():
        if _SECTION.match(line):
            section, part = line.strip(), ""
            continue
        if found := _PART.match(line):
            part = found["part"].strip()
            continue
        if section != "Audio" or part != "Sinks":
            continue
        if sink := _SINK.match(line):
            sinks.append(Output(int(sink["id"]), sink["name"], default=bool(sink["default"])))
    return sinks
