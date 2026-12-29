"""`HyprlandFocus` against a fake event socket and a fake hyprctl: never the real
compositor."""

import json
import socket
import sys
import textwrap
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from orfeo.adapters.desktop.hyprland_focus import HyprlandFocus, event_socket, parse_focus
from orfeo.application.ports import Failure
from orfeo.domain.autoprofile import Focus

GAME: dict[str, object] = {"class": "steam_app_730", "fullscreen": 2, "fullscreenClient": 2}
BROWSER: dict[str, object] = {"class": "zen", "fullscreen": 0, "fullscreenClient": 0}


@pytest.mark.parametrize(
    ("client", "focus"),
    [
        (GAME, Focus("steam_app_730", fullscreen=True)),
        (BROWSER, Focus("zen", fullscreen=False)),
        ({"class": "zen", "fullscreen": 1}, Focus("zen", fullscreen=False)),
        ({"class": "zen", "fullscreen": 3}, Focus("zen", fullscreen=True)),
        ({"class": "old", "fullscreen": True, "fullscreenMode": 0}, Focus("old", fullscreen=True)),
        ({"class": "old", "fullscreen": True, "fullscreenMode": 1}, Focus("old", fullscreen=False)),
        ({"class": "old", "fullscreen": False}, Focus("old", fullscreen=False)),
        ({"class": "bare"}, Focus("bare", fullscreen=False)),
        ({}, None),
        ({"class": ""}, None),
    ],
    ids=[
        "fullscreen",
        "tiled",
        "maximized",
        "maximized-fullscreen",
        "old-fullscreen",
        "old-maximized",
        "old-tiled",
        "no-flag",
        "no-window",
        "no-class",
    ],
)
def test_the_active_window_is_read_as_a_focus(client: object, focus: Focus | None) -> None:
    assert parse_focus(json.dumps(client)) == focus


@pytest.mark.parametrize(
    ("address", "kept"),
    [("0x55d1a2b3", "0x55d1a2b3"), ('0x1"}) os.exit(', None), (7, None)],
    ids=["hex", "not-hex", "not-a-string"],
)
def test_the_active_window_keeps_an_address_lua_may_be_given(
    address: object, kept: str | None
) -> None:
    """D-166: the address names the window an utterance acts on; any other is dropped."""
    client = {"class": "kitty", "address": address}
    assert parse_focus(json.dumps(client)) == Focus("kitty", fullscreen=False, address=kept)


@pytest.mark.parametrize("output", ["not json", "[]"])
def test_an_active_window_not_understood_is_a_failure(output: str) -> None:
    assert isinstance(parse_focus(output), Failure)


def test_the_event_socket_is_under_the_runtime_dir() -> None:
    environ = {"XDG_RUNTIME_DIR": "/run/user/1000", "HYPRLAND_INSTANCE_SIGNATURE": "abc"}
    assert event_socket(environ) == Path("/run/user/1000/hypr/abc/.socket2.sock")
    assert event_socket({"XDG_RUNTIME_DIR": "/run/user/1000"}) is None
    assert event_socket({"HYPRLAND_INSTANCE_SIGNATURE": "abc"}) is None


# --- following Hyprland ---------------------------------------------------------------


class Hyprland:
    """An event socket the test writes events to, and a hyprctl that prints the
    `active.json` the test rewrites."""

    def __init__(self, directory: Path) -> None:
        self.directory: Path = directory
        self.path: Path = directory / ".socket2.sock"
        self.active: Path = directory / "active.json"
        self.calls: Path = directory / "calls"
        self.program: Path = directory / "hyprctl"
        self.show(BROWSER)
        _ = self.program.write_text(
            textwrap.dedent(f"""\
                #!{sys.executable} -I
                import pathlib, sys
                d = pathlib.Path({str(directory)!r})
                with (d / "calls").open("a") as calls:
                    calls.write(" ".join(sys.argv[1:]) + "\\n")
                print((d / "active.json").read_text())
            """),
            encoding="utf-8",
        )
        self.program.chmod(0o755)
        self._server: socket.socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._server.bind(str(self.path))
        self._server.listen()
        self._clients: list[socket.socket] = []
        self._lock: threading.Lock = threading.Lock()
        self._accepting: threading.Thread = threading.Thread(target=self._accept, daemon=True)
        self._accepting.start()

    def _accept(self) -> None:
        while True:
            try:
                client = self._server.accept()[0]
            except OSError:
                return
            with self._lock:
                self._clients.append(client)

    def connections(self) -> int:
        with self._lock:
            return len(self._clients)

    def show(self, client: object) -> None:
        _ = self.active.write_text(json.dumps(client), encoding="utf-8")

    def say(self, *events: str) -> None:
        data = "".join(f"{event}\n" for event in events).encode()
        with self._lock:
            client = self._clients[-1]
        client.sendall(data)

    def drop(self) -> None:
        with self._lock:
            client = self._clients[-1]
        client.close()

    def hung_up(self) -> bool:
        """Whether the watch closed its end of the socket."""
        with self._lock:
            client = self._clients[-1]
        client.settimeout(1.0)
        return client.recv(1) == b""

    def looks(self) -> int:
        calls = self.calls.read_text(encoding="utf-8") if self.calls.exists() else ""
        return calls.count("activewindow -j")

    def close(self) -> None:
        self._server.close()
        with self._lock:
            for client in self._clients:
                client.close()


class Seen:
    def __init__(self) -> None:
        self.focus: list[Focus | None] = []

    def __call__(self, focus: Focus | None) -> None:
        self.focus.append(focus)


def wait_for(condition: Callable[[], bool], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            pytest.fail("timed out waiting for the fake Hyprland")
        time.sleep(0.01)


@pytest.fixture
def hyprland(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Hyprland]:
    # A short directory: a Unix socket's path holds at most 107 bytes.
    fake = Hyprland(tmp_path_factory.mktemp("h"))
    yield fake
    fake.close()


@pytest.fixture
def watch(hyprland: Hyprland) -> Iterator[HyprlandFocus]:
    """Stopped after the test, whatever the test left running."""
    focus = HyprlandFocus(hyprland.path, str(hyprland.program), retry=0.05)
    yield focus
    focus.stop()


def test_the_focus_is_sent_at_start_and_when_an_event_changes_it(
    hyprland: Hyprland, watch: HyprlandFocus
) -> None:
    seen = Seen()
    assert watch.start(seen) is None
    wait_for(lambda: len(seen.focus) == 1)
    assert seen.focus == [Focus("zen", fullscreen=False)]
    wait_for(lambda: hyprland.connections() == 1)
    hyprland.show(GAME)
    hyprland.say("activewindow>>steam_app_730,Counter-Strike 2", "activewindowv2>>55b770d339a0")
    wait_for(lambda: len(seen.focus) == 2)
    assert seen.focus[1] == Focus("steam_app_730", fullscreen=True)


def test_events_that_move_no_focus_look_at_nothing(
    hyprland: Hyprland, watch: HyprlandFocus
) -> None:
    seen = Seen()
    assert watch.start(seen) is None
    wait_for(lambda: len(seen.focus) == 1)
    wait_for(lambda: hyprland.connections() == 1)
    hyprland.say("windowtitle>>55b770d339a0", "windowtitlev2>>55b770d339a0,YouTube")
    time.sleep(0.2)
    assert hyprland.looks() == 1
    hyprland.show(GAME)
    hyprland.say("fullscreen>>1")
    wait_for(lambda: len(seen.focus) == 2)


def test_a_focus_seen_again_is_not_sent_again(hyprland: Hyprland, watch: HyprlandFocus) -> None:
    seen = Seen()
    assert watch.start(seen) is None
    wait_for(lambda: len(seen.focus) == 1)
    wait_for(lambda: hyprland.connections() == 1)
    hyprland.say("workspacev2>>2,2")
    wait_for(lambda: hyprland.looks() == 2)
    hyprland.show({})
    hyprland.say("closewindow>>55b770d339a0")
    wait_for(lambda: len(seen.focus) == 2)
    assert seen.focus == [Focus("zen", fullscreen=False), None]


def test_connects_again_when_hyprland_closes_the_socket(
    hyprland: Hyprland, watch: HyprlandFocus
) -> None:
    seen = Seen()
    assert watch.start(seen) is None
    wait_for(lambda: len(seen.focus) == 1)
    wait_for(lambda: hyprland.connections() == 1)
    hyprland.show(GAME)
    hyprland.drop()
    wait_for(lambda: len(seen.focus) == 2)
    assert hyprland.connections() == 2
    assert seen.focus[1] == Focus("steam_app_730", fullscreen=True)


def test_a_look_that_fails_is_logged_and_the_watch_goes_on(
    hyprland: Hyprland, watch: HyprlandFocus, caplog: pytest.LogCaptureFixture
) -> None:
    _ = hyprland.active.write_text("garbage", encoding="utf-8")
    seen = Seen()
    assert watch.start(seen) is None
    wait_for(lambda: "cannot tell the focused window" in caplog.text)
    wait_for(lambda: hyprland.connections() == 1)
    hyprland.show(GAME)
    hyprland.say("fullscreen>>1")
    wait_for(lambda: len(seen.focus) == 1)


def test_a_sink_that_raises_does_not_end_the_watch(
    hyprland: Hyprland, watch: HyprlandFocus, caplog: pytest.LogCaptureFixture
) -> None:
    seen = Seen()

    def sink(focus: Focus | None) -> None:
        seen(focus)
        if len(seen.focus) == 1:
            raise RuntimeError("boom")

    assert watch.start(sink) is None
    wait_for(lambda: len(seen.focus) == 1)
    wait_for(lambda: hyprland.connections() == 1)
    hyprland.show(GAME)
    hyprland.say("activewindowv2>>1")
    wait_for(lambda: len(seen.focus) == 2)
    assert "sink failed" in caplog.text


def test_stop_ends_the_watch_and_the_sink_hears_no_more(
    hyprland: Hyprland, watch: HyprlandFocus
) -> None:
    seen = Seen()
    assert watch.start(seen) is None
    wait_for(lambda: len(seen.focus) == 1)
    wait_for(lambda: hyprland.connections() == 1)
    watch.stop()
    assert hyprland.hung_up()
    assert len(seen.focus) == 1


def test_a_missing_event_socket_is_a_failure(tmp_path: Path) -> None:
    watch = HyprlandFocus(tmp_path / "none.sock")
    failure = watch.start(Seen())
    assert isinstance(failure, Failure)
    assert str(tmp_path / "none.sock") in str(failure)


def test_a_second_start_is_refused(watch: HyprlandFocus) -> None:
    assert watch.start(Seen()) is None
    assert watch.start(Seen()) == Failure("already watching the focused window")
