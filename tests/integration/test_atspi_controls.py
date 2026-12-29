"""`AtspiControls` up to the tree, against a stub hyprctl: what it refuses before it
reads any accessibility bus. The walk itself runs in `tests/e2e/test_screen.py`, on a
bus of its own; never the desktop's."""

import sys
from pathlib import Path

import pytest

from orfeo.adapters.desktop import atspi_tree
from orfeo.adapters.desktop.atspi_controls import AtspiControls
from orfeo.application.ports import Failure
from orfeo.domain.controls import Bounds
from orfeo.domain.page import PageRead

HYPRCTL = """#!{python}
import sys
if sys.argv[1:] == ["activewindow", "-j"]:
    sys.stdout.write({answer!r}); sys.exit(0)
sys.exit(9)
"""


def controls(tmp_path: Path, answer: str) -> AtspiControls:
    path = tmp_path / "hyprctl"
    _ = path.write_text(HYPRCTL.format(python=sys.executable, answer=answer), encoding="utf-8")
    path.chmod(0o755)
    return AtspiControls(str(path))


@pytest.mark.parametrize(
    ("answer", "why"),
    [
        ("{}", "no window has the focus"),
        ('{"pid": -1, "at": [0, 0], "size": [10, 10]}', "no window has the focus"),
        ('{"pid": true, "at": [0, 0], "size": [10, 10]}', "no window has the focus"),
        ('{"pid": 7, "at": [0, 0]}', "no window has the focus"),
        ('{"pid": 7, "at": [0, 0], "size": [0, 10]}', "is not a region"),
        ("not json", "unreadable active window"),
    ],
)
def test_no_usable_focused_window_is_a_failure_before_any_bus(
    tmp_path: Path, answer: str, why: str
) -> None:
    seen = controls(tmp_path, answer).read()
    assert isinstance(seen, Failure)
    assert why in seen.message


def test_a_hyprctl_that_fails_is_a_failure(tmp_path: Path) -> None:
    seen = AtspiControls(str(tmp_path / "missing")).read()
    assert isinstance(seen, Failure)


def test_a_page_is_refused_as_the_controls_are(tmp_path: Path) -> None:
    reader = controls(tmp_path, "{}")
    assert reader.read_page() == reader.read()


def test_a_page_is_read_of_the_window_hyprland_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def read_page(pid: int, title: str, bounds: Bounds) -> PageRead:
        assert bounds == Bounds()
        return PageRead(title, (), pid=pid)

    monkeypatch.setattr(atspi_tree, "read_page", read_page)
    answer = '{"pid": 7, "at": [0, 0], "size": [10, 10], "title": "Cine"}'
    assert controls(tmp_path, answer).read_page() == PageRead("Cine", (), pid=7)
