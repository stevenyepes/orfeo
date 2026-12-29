"""`PactlCaptures` against a fake pactl: never the real sound server."""

import json
import sys
import textwrap
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from orfeo.adapters.audio.pactl_captures import PactlCaptures, parse_captures
from orfeo.application.ports import Failure
from orfeo.domain.capture import Capture

MIC: dict[str, object] = {
    "index": 125,
    "name": "alsa_input.usb-mic",
    "monitor_source": "",
    "properties": {},
}
MONITOR: dict[str, object] = {
    "index": 124,
    "name": "alsa_output.usb-dac.monitor",
    "monitor_source": "alsa_output.usb-dac",
    "properties": {"device.class": "monitor"},
}
SOURCES = [MIC, MONITOR]


def stream(
    source: int, properties: dict[str, str] | None = None, *, corked: bool = False
) -> dict[str, object]:
    """A source-output as pactl prints it: more fields than these, all ignored."""
    return {
        "index": 1,
        "source": source,
        "corked": corked,
        "mute": False,
        "properties": properties or {},
    }


FREERDP = stream(
    125,
    {
        "application.name": "FreeRDP",
        "node.name": "FreeRDP",
        "application.process.binary": "xfreerdp3",
    },
)


def test_streams_are_read_with_their_source_and_flags() -> None:
    streams = [
        FREERDP,
        stream(125, {"node.name": "orfeo.echo-cancel.capture", "node.virtual": "true"}),
        stream(124, {"application.name": "cava", "node.name": "cava"}, corked=True),
        stream(125, {"node.name": "pw-record"}),
        stream(7),
    ]
    assert parse_captures(json.dumps(streams), json.dumps(SOURCES)) == (
        Capture("FreeRDP", "FreeRDP", "alsa_input.usb-mic", binary="xfreerdp3"),
        Capture(
            "orfeo.echo-cancel.capture",
            "orfeo.echo-cancel.capture",
            "alsa_input.usb-mic",
            virtual=True,
        ),
        Capture("cava", "cava", "alsa_output.usb-dac.monitor", monitor=True, corked=True),
        Capture("pw-record", "pw-record", "alsa_input.usb-mic"),
        Capture("?", "", ""),
    )


def test_a_source_marked_only_by_its_device_class_is_a_monitor() -> None:
    marked = {**MONITOR, "monitor_source": ""}
    parsed = parse_captures(json.dumps([stream(124)]), json.dumps([marked]))
    assert not isinstance(parsed, Failure)
    assert [capture.monitor for capture in parsed] == [True]


@pytest.mark.parametrize(
    ("streams", "sources"),
    [("{}", "[]"), ("[]", "not json"), (json.dumps([{"source": "x"}]), "[]")],
    ids=["not-a-list", "not-json", "bad-field"],
)
def test_a_listing_not_understood_is_a_failure(streams: str, sources: str) -> None:
    assert isinstance(parse_captures(streams, sources), Failure)


# --- following the sound server -------------------------------------------------------


class Fake:
    """A pactl whose listings are files the test rewrites; `subscribe` prints the lines
    the test appends to `events`, and exits when `events` holds a line `exit`."""

    def __init__(self, directory: Path) -> None:
        self.directory: Path = directory
        self.streams: Path = directory / "streams.json"
        self.sources: Path = directory / "sources.json"
        self.events: Path = directory / "events"
        self.calls: Path = directory / "calls"
        self.program: Path = directory / "pactl"
        _ = self.streams.write_text("[]", encoding="utf-8")
        _ = self.sources.write_text(json.dumps(SOURCES), encoding="utf-8")
        _ = self.events.write_text("", encoding="utf-8")
        _ = self.program.write_text(
            textwrap.dedent(f"""\
                #!{sys.executable} -I
                import pathlib, sys, time
                d = pathlib.Path({str(directory)!r})
                with (d / "calls").open("a") as calls:
                    calls.write(" ".join(sys.argv[1:]) + "\\n")
                if sys.argv[1:] == ["subscribe"]:
                    sent = len((d / "events").read_text().splitlines())
                    while True:
                        lines = (d / "events").read_text().splitlines()
                        for line in lines[sent:]:
                            if line == "exit":
                                (d / "events").write_text("")
                                sys.exit(0)
                            print(line, flush=True)
                        sent = len(lines)
                        time.sleep(0.01)
                kind = sys.argv[-1]
                name = "streams.json" if kind == "source-outputs" else "sources.json"
                print((d / name).read_text())
            """),
            encoding="utf-8",
        )
        self.program.chmod(0o755)

    def say(self, line: str) -> None:
        with self.events.open("a", encoding="utf-8") as events:
            _ = events.write(line + "\n")

    def lists(self) -> int:
        calls = self.calls.read_text(encoding="utf-8") if self.calls.exists() else ""
        return calls.count("list source-outputs")

    def subscribes(self) -> int:
        calls = self.calls.read_text(encoding="utf-8") if self.calls.exists() else ""
        return calls.count("subscribe")


class Seen:
    def __init__(self) -> None:
        self.lists: list[tuple[Capture, ...]] = []

    def __call__(self, captures: tuple[Capture, ...]) -> None:
        self.lists.append(captures)


def wait_for(condition: Callable[[], bool], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            pytest.fail("timed out waiting for the fake pactl")
        time.sleep(0.01)


@pytest.fixture
def fake(tmp_path: Path) -> Fake:
    return Fake(tmp_path)


@pytest.fixture
def watch(fake: Fake) -> Iterator[PactlCaptures]:
    """Stopped after the test, whatever the test left running."""
    captures = PactlCaptures(str(fake.program), retry=0.05)
    yield captures
    captures.stop()


def test_lists_at_start_and_again_when_a_recording_stream_changes(
    fake: Fake, watch: PactlCaptures
) -> None:
    seen = Seen()
    assert watch.start(seen) is None
    wait_for(lambda: len(seen.lists) == 1)
    assert seen.lists[0] == ()
    _ = fake.streams.write_text(json.dumps([FREERDP]), encoding="utf-8")
    fake.say("Event 'new' on source-output #161")
    wait_for(lambda: len(seen.lists) == 2)
    assert [c.app for c in seen.lists[1]] == ["FreeRDP"]


def test_events_about_anything_but_sources_list_nothing(fake: Fake, watch: PactlCaptures) -> None:
    seen = Seen()
    assert watch.start(seen) is None
    wait_for(lambda: len(seen.lists) == 1)
    fake.say("Event 'new' on client #305")
    fake.say("Event 'change' on card #123")
    fake.say("Event 'change' on sink-input #12")
    time.sleep(0.2)
    assert fake.lists() == 1
    fake.say("Event 'change' on source #125")
    wait_for(lambda: len(seen.lists) == 2)


def test_follows_again_when_subscribe_ends(
    fake: Fake, watch: PactlCaptures, caplog: pytest.LogCaptureFixture
) -> None:
    seen = Seen()
    assert watch.start(seen) is None
    wait_for(lambda: len(seen.lists) == 1)
    fake.say("exit")
    wait_for(lambda: len(seen.lists) == 2)
    assert fake.subscribes() == 2
    assert "subscribe ended; following again" in caplog.text


def test_stop_ends_subscribe_and_the_sink_hears_no_more(fake: Fake, watch: PactlCaptures) -> None:
    seen = Seen()
    assert watch.start(seen) is None
    wait_for(lambda: len(seen.lists) == 1)
    watch.stop()
    fake.say("Event 'new' on source-output #1")
    time.sleep(0.1)
    assert len(seen.lists) == 1
    assert fake.subscribes() == 1


def test_a_sink_that_raises_does_not_end_the_watch(
    fake: Fake, watch: PactlCaptures, caplog: pytest.LogCaptureFixture
) -> None:
    seen = Seen()

    def sink(captures: tuple[Capture, ...]) -> None:
        seen(captures)
        if len(seen.lists) == 1:
            raise RuntimeError("boom")

    assert watch.start(sink) is None
    wait_for(lambda: len(seen.lists) == 1)
    fake.say("Event 'remove' on source-output #1")
    wait_for(lambda: len(seen.lists) == 2)
    assert "sink failed" in caplog.text


def test_a_listing_that_fails_is_logged_and_the_watch_goes_on(
    fake: Fake, watch: PactlCaptures, caplog: pytest.LogCaptureFixture
) -> None:
    _ = fake.streams.write_text("garbage", encoding="utf-8")
    seen = Seen()
    assert watch.start(seen) is None
    wait_for(lambda: "cannot list the microphone's users" in caplog.text)
    _ = fake.streams.write_text("[]", encoding="utf-8")
    fake.say("Event 'new' on source-output #1")
    wait_for(lambda: len(seen.lists) == 1)


def test_a_missing_pactl_is_a_failure(tmp_path: Path) -> None:
    watch = PactlCaptures(str(tmp_path / "no-pactl"))
    assert watch.start(Seen()) == Failure(f"{tmp_path / 'no-pactl'}: program not found")


def test_a_second_start_is_refused(watch: PactlCaptures) -> None:
    assert watch.start(Seen()) is None
    assert isinstance(watch.start(Seen()), Failure)
