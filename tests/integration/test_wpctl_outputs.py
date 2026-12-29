"""`WpctlOutputs` against a stub program; never the real wpctl."""

from pathlib import Path

from orfeo.adapters.media.wpctl_outputs import WpctlOutputs, parse_sinks
from orfeo.application.ports import Failure
from orfeo.domain.outputs import Output

STATUS = "\n".join(
    [
        "PipeWire 'pipewire-0' [1.4.9, user@host, cookie:1]",
        " └─ Clients:",
        "        33. WirePlumber                         [1.4.9, user@host, pid:1]",
        "",
        "Audio",
        " ├─ Devices:",
        " │      44. E2x2                                [alsa]",
        " │      45. GB203 High Definition Audio Controller [alsa]",
        " │  ",
        " ├─ Sinks:",
        " │  *   53. E2x2 Analog Surround 2.1            [vol: 0.85]",
        " │      55. GB203 High Definition Audio Controller Digital Stereo (HDMI)"
        + " [Odyssey G80SD] [vol: 0.95 MUTED]",
        " │  ",
        " ├─ Sources:",
        " │  *   54. E2x2 Analog Surround 2.1            [vol: 1.00]",
        " │  ",
        " ├─ Filters:",
        " │  ",
        " └─ Streams:",
        "        89. Zen",
        "             92. output_FR       > E2x2:playback_FR\t[active]",
        "",
        "Video",
        " ├─ Devices:",
        " │      60. Webcam                              [v4l2]",
        " │  ",
        " ├─ Sinks:",
        " │      62. Not audio",
        " │  ",
        " └─ Streams:",
        "",
        "Settings",
        " └─ Default Configured Devices:",
        "         0. Audio/Sink    alsa_output.usb-E2x2.analog-surround-21",
        "",
    ]
)

SINKS = [
    Output(53, "E2x2 Analog Surround 2.1", default=True),
    Output(55, "GB203 High Definition Audio Controller Digital Stereo (HDMI) [Odyssey G80SD]"),
]


def test_only_the_audio_sinks_are_outputs_and_the_default_is_marked() -> None:
    assert parse_sinks(STATUS) == SINKS


def test_nothing_listed_is_no_output() -> None:
    assert parse_sinks("Audio\n ├─ Sinks:\n │\n └─ Streams:\n") == []


def stub(tmp_path: Path, stdout: str, status: int = 0) -> str:
    out = tmp_path / "out.txt"
    _ = out.write_text(stdout, encoding="utf-8")
    program = tmp_path / "wpctl"
    script = f"#!/bin/sh\n[ \"$1\" = status ] || exit 9\ncat '{out}'\nexit {status}\n"
    _ = program.write_text(script, encoding="utf-8")
    program.chmod(0o755)
    return str(program)


def test_the_outputs_come_from_wpctl_status(tmp_path: Path) -> None:
    assert WpctlOutputs(stub(tmp_path, STATUS)).outputs() == SINKS


def test_a_failing_wpctl_is_a_failure(tmp_path: Path) -> None:
    outputs = WpctlOutputs(stub(tmp_path, "", status=1)).outputs()
    assert outputs == Failure(f"{tmp_path / 'wpctl'}: exit status 1")
