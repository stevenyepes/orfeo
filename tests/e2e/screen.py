"""A window to address by name for D-220's tests: the fixture on an Xvfb display of its
own, over a private accessibility bus. GTK builds no AT-SPI context on Broadway, so the
app's display cannot host it; on X11 it does.

Every process runs with a throwaway `XDG_RUNTIME_DIR` and no session bus: an AT-SPI bus
launcher writes `$XDG_RUNTIME_DIR/at-spi/bus_0`, a fixed path, and one started over the
real runtime dir takes the desktop's socket from it. So no launcher at all: a
`dbus-daemon` with at-spi2-core's own `accessibility.conf`, listening in the throwaway
dir, and `at-spi2-registryd` on it. Without a session bus GTK starts no portal either."""

import contextlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from tests.e2e.fakes import BODY, CALLS

FIXTURE = Path(__file__).with_name("fixture_window.py")
SHELL = Path(__file__).with_name("shell_window.py")
PROBE = Path(__file__).with_name("a11y_probe.py")
PAGE_PROBE = Path(__file__).with_name("page_probe.py")
X_FOCUS = Path(__file__).with_name("x_focus.py")
BROWSERS = ("zen-browser", "firefox")
BROWSER_PREFS = {
    "accessibility.force_disabled": -1,
    "app.normandy.enabled": False,
    "browser.aboutwelcome.enabled": False,
    "browser.shell.checkDefaultBrowser": False,
    "datareporting.policy.dataSubmissionEnabled": False,
    "toolkit.telemetry.enabled": False,
    "trailhead.firstrun.didSeeAboutWelcome": True,
    "zen.welcome-screen.seen": True,
    # Offline but for this machine: a proxy nothing listens on, never asked for loopback.
    "network.proxy.type": 1,
    "network.proxy.http": "127.0.0.1",
    "network.proxy.http_port": 9,
    "network.proxy.ssl": "127.0.0.1",
    "network.proxy.ssl_port": 9,
}
PAGE_SECONDS = 60.0
BUS_CONFIG = Path("/usr/share/defaults/at-spi2/accessibility.conf")
REGISTRY_DIRS = (Path("/usr/lib"), Path("/usr/libexec"), Path("/usr/lib/at-spi2-core"))
START_SECONDS = 10.0
STOP_SECONDS = 5.0
NOT_YET = 3
AT = (200, 100)
"""Where the fake `hyprctl` says the fixture's window is, so a box must be offset."""


def missing() -> str | None:
    """Why the screen rig cannot run here, or None."""
    if shutil.which("Xvfb") is None:
        return "Xvfb is not installed"
    if shutil.which("dbus-daemon") is None:
        return "dbus-daemon is not installed"
    if not BUS_CONFIG.exists():
        return f"at-spi2-core's {BUS_CONFIG} is missing"
    if _registry() is None:
        return "at-spi2-registryd is not installed"
    return None


def no_browser() -> str | None:
    """Why no page can be opened here, or None."""
    if any(shutil.which(name) for name in BROWSERS):
        return None
    return f"no browser is installed: {', '.join(BROWSERS)}"


def _program(name: str) -> str:
    found = shutil.which(name)
    assert found is not None, f"{name} is not installed"
    return found


def _registry() -> Path | None:
    return next(
        (d / "at-spi2-registryd" for d in REGISTRY_DIRS if (d / "at-spi2-registryd").exists()),
        None,
    )


@dataclass(slots=True)
class Screen:
    """Xvfb, the bus, the registry and the fixture, started in that order and stopped
    in the reverse; `record` is what the fixture was pressed with."""

    root: Path
    program: Path = FIXTURE
    locale: str = "es_ES.UTF-8"
    display: str = ""
    bus: str = ""
    pid: int = 0
    _processes: list[subprocess.Popen[bytes]] = field(default_factory=list[subprocess.Popen[bytes]])
    _bus_pid: int = 0

    @property
    def runtime(self) -> Path:
        return self.root / "runtime"

    @property
    def record(self) -> Path:
        return self.root / "pressed.jsonl"

    @property
    def keys(self) -> Path:
        """Where the fake `wtype` writes the keystrokes the fixture types (D-226)."""
        return self.root / "keys.jsonl"

    @property
    def log(self) -> Path:
        return self.root / "screen.log"

    def environ(self) -> dict[str, str]:
        """What every process of the rig, the daemon included, is given for the bus."""
        return {
            "AT_SPI_BUS_ADDRESS": self.bus,
            "XDG_RUNTIME_DIR": str(self.runtime),
            "DBUS_SESSION_BUS_ADDRESS": f"unix:path={self.root / 'no-bus'}",
        }

    def start(self) -> None:
        self.runtime.mkdir(parents=True, mode=0o700)
        (self.root / "config").mkdir()
        try:
            self._start_display()
            self._start_bus()
            self._spawn([str(_registry())], self.environ())
            self._start_fixture()
            self._wait_registered()
        except BaseException:
            self.stop()
            raise

    def _start_display(self) -> None:
        read, write = os.pipe()
        try:
            self._spawn(
                [
                    "Xvfb",
                    "-displayfd",
                    str(write),
                    "-nolisten",
                    "tcp",
                    "-screen",
                    "0",
                    "1280x800x24",
                ],
                {},
                pass_fds=(write,),
            )
            os.close(write)
            write = -1
            number = b""
            deadline = time.monotonic() + START_SECONDS
            while not number.endswith(b"\n"):
                if time.monotonic() > deadline:
                    msg = f"Xvfb gave no display:\n{self.output()}"
                    raise AssertionError(msg)
                chunk = os.read(read, 16)
                if not chunk:
                    msg = f"Xvfb exited:\n{self.output()}"
                    raise AssertionError(msg)
                number += chunk
            self.display = f":{number.decode().strip()}"
        finally:
            os.close(read)
            if write != -1:
                os.close(write)

    def _start_bus(self) -> None:
        printed = subprocess.run(  # noqa: S603 - a fixed program, resolved on PATH
            [
                _program("dbus-daemon"),
                f"--config-file={BUS_CONFIG}",
                f"--address=unix:dir={self.runtime}",
                "--print-address=1",
                "--print-pid=1",
                "--fork",
                "--nopidfile",
            ],
            env=self._base({}),
            capture_output=True,
            check=True,
            timeout=START_SECONDS,
        ).stdout.decode()
        address, pid = printed.split()[:2]
        self.bus, self._bus_pid = address, int(pid)

    def _start_fixture(self) -> None:
        env = self.environ() | {
            "DISPLAY": self.display,
            "GDK_BACKEND": "x11",
            "GDK_DEBUG": "no-portals",
            "GSK_RENDERER": "cairo",
            "XDG_CONFIG_HOME": str(self.root / "config"),
        }
        ready = self.root / "ready"
        fixture = self._spawn(
            [sys.executable, "-I", str(self.program), str(self.record), str(ready), str(self.keys)],
            env,
        )
        deadline = time.monotonic() + START_SECONDS
        while not ready.exists():
            if fixture.poll() is not None or time.monotonic() > deadline:
                msg = f"the fixture window did not show:\n{self.output()}"
                raise AssertionError(msg)
            time.sleep(0.05)
        self.pid = fixture.pid

    def _wait_registered(self) -> None:
        deadline = time.monotonic() + START_SECONDS
        while (code := self._probe([]).returncode) == NOT_YET:
            if time.monotonic() > deadline:
                msg = f"the fixture never reached the accessibility bus:\n{self.output()}"
                raise AssertionError(msg)
            time.sleep(0.1)
        assert code == 0, self.output()

    def controls(self) -> list[dict[str, object]]:
        """The fixture's named controls as the probe reads them off the bus."""
        done = self._probe([])
        assert done.returncode == 0, done.stderr
        return CALLS.validate_json(done.stdout)

    def control(self, name: str, role: str) -> dict[str, object]:
        found = [one for one in self.controls() if (one["name"], one["role"]) == (name, role)]
        assert len(found) == 1, (name, role, found)
        return found[0]

    def press(self, name: str) -> None:
        """The named control's own action, run through the bus as a reader would."""
        done = self._probe(["--press", name])
        assert done.returncode == 0, done.stderr

    def browse(self, url: str) -> None:
        """Open `url` in the browser installed here, with a profile of its own."""
        program = next(path for name in BROWSERS if (path := shutil.which(name)))
        profile = self.root / "profile"
        profile.mkdir()
        prefs = "".join(
            f"user_pref({json.dumps(name)}, {json.dumps(value)});\n"
            for name, value in BROWSER_PREFS.items()
        )
        _ = (profile / "user.js").write_text(prefs, encoding="utf-8")
        _ = self._spawn(
            [program, "--no-remote", "--profile", str(profile), url],
            self.environ()
            | {
                "DISPLAY": self.display,
                "GDK_BACKEND": "x11",
                "GDK_DEBUG": "no-portals",
                "GNOME_ACCESSIBILITY": "1",
                "MOZ_ENABLE_WAYLAND": "0",
            },
        )
        if Path(program).name == "firefox":
            focused = subprocess.run(  # noqa: S603 - this checkout's own script
                [sys.executable, str(X_FOCUS), self.display, "Mozilla Firefox"],
                capture_output=True,
                text=True,
                check=False,
                timeout=PAGE_SECONDS,
            )
            assert focused.returncode == 0, focused.stderr + self.output()

    def pages(self, *args: str) -> list[str]:
        """What `page_probe.py` prints, one text for each page it was told."""
        done = subprocess.run(  # noqa: S603 - this checkout's own probe
            [sys.executable, str(PAGE_PROBE), *args],
            env=self._base(self.environ()),
            capture_output=True,
            text=True,
            check=False,
            timeout=PAGE_SECONDS,
        )
        assert done.returncode == 0, done.stderr + self.output()
        return done.stdout.split("---\n")

    def pressed_at_least(
        self, count: int, within: float = START_SECONDS
    ) -> list[dict[str, object]]:
        """What the fixture recorded, once it has `count` entries: it writes after the
        action's call returns, from its own loop."""
        deadline = time.monotonic() + within
        while len(found := self.pressed()) < count and time.monotonic() < deadline:
            time.sleep(0.02)
        return found

    def pressed(self) -> list[dict[str, object]]:
        if not self.record.exists():
            return []
        lines = self.record.read_text(encoding="utf-8").splitlines()
        return [BODY.validate_json(line) for line in lines if line]

    def window(self) -> dict[str, object]:
        """What the fake `hyprctl activewindow -j` answers: the fixture, at `AT`."""
        return {
            "address": "0xf1c7",
            "at": list(AT),
            "size": [640, 260],
            "pid": self.pid,
            "class": "orfeo-fixture",
            "title": "Fixture",
            "workspace": {"id": 1, "name": "1"},
            "floating": False,
            "fullscreen": 0,
        }

    def _probe(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603 - this checkout's own probe
            [sys.executable, "-I", str(PROBE), str(self.pid), *args],
            env=self._base(self.environ()),
            capture_output=True,
            text=True,
            check=False,
            timeout=START_SECONDS,
        )

    def _base(self, extra: dict[str, str]) -> dict[str, str]:
        return {
            "PATH": os.environ.get("PATH", "/usr/bin"),
            "HOME": str(self.root),
            "LANG": self.locale,
            "XDG_RUNTIME_DIR": str(self.runtime),
        } | extra

    def _spawn(
        self,
        argv: list[str],
        extra: dict[str, str],
        *,
        pass_fds: tuple[int, ...] = (),
    ) -> subprocess.Popen[bytes]:
        log = self.log.open("ab")
        try:
            process = subprocess.Popen(  # noqa: S603 - fixed programs and this checkout's fixture
                argv,
                env=self._base(extra),
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                pass_fds=pass_fds,
            )
        finally:
            log.close()
        self._processes.append(process)
        return process

    def stop(self) -> None:
        for process in reversed(self._processes):
            if process.poll() is None:
                process.terminate()
                try:
                    _ = process.wait(timeout=STOP_SECONDS)
                except subprocess.TimeoutExpired:
                    process.kill()
                    _ = process.wait()
        self._processes.clear()
        if self._bus_pid:
            with contextlib.suppress(ProcessLookupError):
                os.kill(self._bus_pid, signal.SIGTERM)
            self._bus_pid = 0

    def output(self) -> str:
        return self.log.read_text(encoding="utf-8", errors="replace") if self.log.exists() else ""
