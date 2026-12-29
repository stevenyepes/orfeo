"""The screen rig itself (D-220), before anything of Orfeo's reads it: the fixture is on
its own accessibility bus with the controls the acceptance tests name, its action
presses it, the fake `hyprctl` names it, and the desktop's own bus is never touched.
An acceptance test marked `xfail` fails for any reason; these say the rig is not one."""

import os
import subprocess
from pathlib import Path

import pytest

from tests.e2e.fakes import BODY, Programs
from tests.e2e.screen import AT, Screen, missing


def test_the_fixture_is_read_off_its_own_bus_with_every_control_the_tests_name(
    screen: Screen,
) -> None:
    found = [(one["name"], one["role"], one["actions"]) for one in screen.controls()]
    for name in ("Guardar", "Exportar PDF", "Exportar PNG", "Enviar", "Eliminar"):
        assert (name, "button", 1) in found, found
    # GTK 4 gives a check box no AT-SPI action, so G1 cannot tick one; and a button's
    # label carries the button's name with actions of its own, which a match must
    # not take for the control.
    assert ("Recordar sesión", "check box", 0) in found
    assert ("Guardar", "label", 8) in found
    assert ("Ayuda", "button", 0) in found
    box = screen.control("Guardar", "button")["box"]
    assert isinstance(box, list)
    x, y, width, height = box  # pyright: ignore[reportUnknownVariableType]
    assert (x, y) == (0, 0)
    assert width > 0
    assert height > 0


def test_a_controls_own_action_presses_it_and_is_recorded(screen: Screen) -> None:
    assert screen.pressed() == []
    screen.press("Guardar")
    screen.press("Exportar PNG")
    assert screen.pressed_at_least(2) == [{"pressed": "Guardar"}, {"pressed": "Exportar PNG"}]


def test_the_fake_hyprctl_names_the_fixture_and_refuses_anything_else(
    screen: Screen, tmp_path: Path
) -> None:
    programs = Programs.made(tmp_path / "fakes", screen.window())
    hyprctl = str(programs.bin / "hyprctl")
    told = subprocess.run(  # noqa: S603 - the fake just written
        [hyprctl, "activewindow", "-j"], capture_output=True, text=True, check=True
    )
    window = BODY.validate_json(told.stdout)
    assert (window["pid"], window["at"]) == (screen.pid, list(AT))
    refused = subprocess.run(  # noqa: S603 - the fake just written
        [hyprctl, "dispatch", "exec", "x"], capture_output=True, text=True, check=False
    )
    assert refused.returncode == 1
    assert programs.called("hyprctl") == [["activewindow", "-j"], ["dispatch", "exec", "x"]]


def test_the_desktops_accessibility_bus_is_never_touched(tmp_path: Path) -> None:
    if (why := missing()) is not None:
        pytest.skip(why)
    desktop = Path(os.environ.get("XDG_RUNTIME_DIR", "/nonexistent")) / "at-spi" / "bus_0"
    before = desktop.stat().st_ino if desktop.exists() else None
    rig = Screen(tmp_path / "screen")
    rig.start()
    try:
        assert rig.bus.startswith(f"unix:path={rig.runtime}/")
    finally:
        rig.stop()
    after = desktop.stat().st_ino if desktop.exists() else None
    assert after == before
    assert not any(rig.runtime.iterdir()), "the bus left its socket behind"
