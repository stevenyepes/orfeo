"""`GrimScreen` against stub programs; never the real hyprctl or grim."""

import sys
from pathlib import Path

from orfeo.adapters.desktop.grim_screen import GrimScreen
from orfeo.application.ports import Failure

PNG = b"\x89PNG\r\n\x1a\nimage"

# Answers `hyprctl <what> -j` from a JSON file per query; anything else exits 9.
HYPRCTL = """#!{python}
import sys
from pathlib import Path
answers = {answers!r}
args = sys.argv[1:]
if len(args) == 2 and args[1] == "-j" and args[0] in answers:
    sys.stdout.write(answers[args[0]]); sys.exit(0)
sys.exit(9)
"""

# Writes the PNG to stdout for the one argv it expects, and logs each argv it gets.
GRIM = """#!{python}
import sys
from pathlib import Path
with open({log!r}, "a") as log:
    log.write(" ".join(sys.argv[1:]) + "\\n")
if sys.argv[1:] == {expected!r}:
    sys.stdout.buffer.write({png!r}); sys.exit(0)
sys.stderr.write("unexpected argv\\n"); sys.exit(3)
"""


def program(path: Path, text: str) -> str:
    _ = path.write_text(text, encoding="utf-8")
    path.chmod(0o755)
    return str(path)


def screen(tmp_path: Path, answers: dict[str, str], expected: list[str]) -> GrimScreen:
    hyprctl = program(tmp_path / "hyprctl", HYPRCTL.format(python=sys.executable, answers=answers))
    grim = program(
        tmp_path / "grim",
        GRIM.format(
            python=sys.executable, log=str(tmp_path / "grim.log"), expected=expected, png=PNG
        ),
    )
    return GrimScreen(hyprctl, grim)


def grim_calls(tmp_path: Path) -> list[str]:
    log = tmp_path / "grim.log"
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


def test_the_focused_window_is_captured_by_its_region(tmp_path: Path) -> None:
    window = '{"class": "kitty", "address": "0x1", "at": [1930, 52], "size": [1260, 1370]}'
    expected = ["-t", "png", "-s", "1", "-g", "1930,52 1260x1370", "-"]
    assert screen(tmp_path, {"activewindow": window}, expected).capture() == PNG


def test_without_a_focused_window_the_output_in_focus_is_captured(tmp_path: Path) -> None:
    answers = {"activewindow": "{}", "activeworkspace": '{"id": 3, "monitor": "DP-2"}'}
    expected = ["-t", "png", "-s", "1", "-o", "DP-2", "-"]
    assert screen(tmp_path, answers, expected).capture() == PNG


def test_an_output_name_that_could_be_an_option_captures_nothing(tmp_path: Path) -> None:
    answers = {"activewindow": "{}", "activeworkspace": '{"monitor": "-c"}'}
    assert screen(tmp_path, answers, []).capture() == Failure(
        "no window has the focus, and the output in focus is not known"
    )
    assert grim_calls(tmp_path) == []


def test_an_unreadable_window_is_a_failure_and_nothing_is_captured(tmp_path: Path) -> None:
    failure = screen(tmp_path, {"activewindow": "not json"}, []).capture()
    assert isinstance(failure, Failure)
    assert "unreadable activewindow" in failure.message
    assert grim_calls(tmp_path) == []


def test_a_failing_grim_says_why(tmp_path: Path) -> None:
    window = '{"at": [0, 0], "size": [10, 10]}'
    failure = screen(tmp_path, {"activewindow": window}, ["other"]).capture()
    assert failure == Failure(f"{tmp_path / 'grim'}: exit status 3: unexpected argv")
