"""The app's widgets on a display of their own: GTK's Broadway backend, which draws to
no screen, served by a `gtk4-broadwayd` started here. GTK opens its display once, when
it is first imported, so this is done as the directory's tests are collected, before
any of them imports GTK. Without PyGObject (the `app` extra) or `gtk4-broadwayd`, they
are skipped: the logic they drive is tested without GTK under `tests/unit/app`."""

import contextlib
import importlib.util
import os
import shutil
import socket
import subprocess
import tempfile
import time
import warnings
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

START_SECONDS = 5.0


@dataclass(frozen=True, slots=True)
class Display:
    server: subprocess.Popen[bytes]
    runtime: Path


def _free_display() -> int | None:
    """A display whose HTTP port (8080 + n) nobody listens on."""
    for display in range(40, 100):
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", 8080 + display))
            except OSError:
                continue
            return display
    return None


def _start() -> Display | str:
    """The display GTK is opened on, or why there is none."""
    if importlib.util.find_spec("gi") is None:
        return "PyGObject (the `app` extra) is not installed"
    broadwayd = shutil.which("gtk4-broadwayd")
    if broadwayd is None:
        return "gtk4-broadwayd is not installed"
    if (display := _free_display()) is None:
        return "no free Broadway display"
    runtime = Path(tempfile.mkdtemp(prefix="orfeo-gtk-"))
    server = subprocess.Popen(  # noqa: S603 - a fixed program found on PATH
        [broadwayd, "--address", "127.0.0.1", f":{display}"],
        env={**os.environ, "XDG_RUNTIME_DIR": str(runtime)},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + START_SECONDS
    while not any(runtime.glob("broadway*.socket")):
        if time.monotonic() > deadline or server.poll() is not None:
            _stop(Display(server, runtime))
            return "gtk4-broadwayd did not start"
        time.sleep(0.02)
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("GDK_BACKEND", "broadway")
        patch.setenv("BROADWAY_DISPLAY", f":{display}")
        patch.setenv("XDG_RUNTIME_DIR", str(runtime))
        patch.setenv("GSETTINGS_BACKEND", "memory")
        # GTK reads the user's `gtk-4.0/gtk.css` from here, once: an empty directory, so
        # no test sees the machine's own theme.
        patch.setenv("XDG_CONFIG_HOME", str(runtime / "config"))
        with warnings.catch_warnings():
            # PyGObject's asyncio support names asyncio's deprecated policy classes on
            # import (Python 3.14); importing it here keeps that out of the tests.
            warnings.simplefilter("ignore", DeprecationWarning)
            import gi.events  # noqa: F401, PLC0415  # pyright: ignore[reportUnusedImport]

            from orfeo.entrypoints.app.ui.gtk import Adw  # noqa: PLC0415

            Adw.init()
    return Display(server, runtime)


def _stop(display: Display) -> None:
    display.server.terminate()
    with contextlib.suppress(subprocess.TimeoutExpired):
        _ = display.server.wait(timeout=5)
    shutil.rmtree(display.runtime, ignore_errors=True)


DISPLAY: Display | str = _start()


@pytest.fixture(scope="session", autouse=True)
def gtk_display() -> Iterator[None]:
    if isinstance(DISPLAY, str):
        pytest.skip(DISPLAY)
    yield
    _stop(DISPLAY)
