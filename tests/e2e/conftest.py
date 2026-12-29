"""The real app against the real daemon, per test: a fake Ollama, a PATH of fakes, a
daemon process over throwaway directories, and the app's window on the Broadway display
`tests/app/conftest.py` starts (imported, not duplicated). Each test ends by checking
that the daemon stopped cleanly, logged no traceback, and was asked nothing the fake
Ollama was not set up for, and that the app raised nothing."""

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.app.conftest import DISPLAY

# Re-exported, so the session's display fixture applies here as it does in tests/app.
from tests.app.conftest import gtk_display as gtk_display  # noqa: PLC0414

if isinstance(DISPLAY, str):
    pytest.skip(DISPLAY, allow_module_level=True)

from tests.e2e.fakes import FakeOllama, Programs
from tests.e2e.harness import App, DaemonProcess, Dirs, made_dirs
from tests.e2e.screen import Screen, missing


@dataclass(frozen=True, slots=True)
class Rig:
    dirs: Dirs
    ollama: FakeOllama
    programs: Programs
    daemon: DaemonProcess
    app: App


@pytest.fixture
def ollama() -> Iterator[FakeOllama]:
    fake = FakeOllama()
    fake.start()
    yield fake
    fake.stop()


@pytest.fixture
def screen(tmp_path: Path) -> Iterator[Screen]:
    """The fixture window on Xvfb over a private accessibility bus (D-220)."""
    if (why := missing()) is not None:
        pytest.skip(why)
    rig = Screen(tmp_path / "screen")
    rig.start()
    yield rig
    rig.stop()


@pytest.fixture
def rig(tmp_path: Path, private_runtime: Path, ollama: FakeOllama) -> Iterator[Rig]:
    yield from screen_rigged(tmp_path, private_runtime, ollama, None)


@pytest.fixture
def screen_rig(
    tmp_path: Path, private_runtime: Path, ollama: FakeOllama, screen: Screen
) -> Iterator[Rig]:
    """The rig, its daemon on the screen's bus and its `hyprctl` naming the fixture."""
    yield from screen_rigged(tmp_path, private_runtime, ollama, screen)


def screen_rigged(
    tmp_path: Path, private_runtime: Path, ollama: FakeOllama, screen: Screen | None
) -> Iterator[Rig]:
    """A rig whose daemon reads `screen`'s window as the focused one, when given."""
    dirs = made_dirs(tmp_path / "orfeo", private_runtime, ollama)
    window = None if screen is None else screen.window()
    programs = Programs.made(tmp_path / "fakes", window, None if screen is None else screen.keys)
    extra = None if screen is None else {"AT_SPI_BUS_ADDRESS": screen.bus}
    daemon = DaemonProcess(dirs, programs, extra)
    daemon.start()
    app: App | None = None
    try:
        app = App(dirs.socket)
        yield Rig(dirs, ollama, programs, daemon, app)
    finally:
        if app is not None:
            app.close()
        daemon.stop()
    log = daemon.log()
    assert "Traceback" not in log, log
    assert all(code == 0 for code in daemon.exits), (daemon.exits, log)
    assert not ollama.unexpected, ollama.unexpected
    assert app is not None
    assert not app.errors, app.errors
