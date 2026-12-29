"""The profile auto-rule behind the daemon (D-117), over a fake focus watch: no
compositor and no model server is reached."""

import asyncio
from collections.abc import Callable
from pathlib import Path

import pytest

from orfeo.adapters.config.toml_files import TomlConfig, TomlState
from orfeo.application.config import LiveSettings
from orfeo.application.execute import Executor
from orfeo.application.ports import Failure
from orfeo.domain.autoprofile import Focus
from orfeo.domain.config import State
from tests.fakes import MemoryHistory, ScriptedNotifier, ScriptedRunner
from tests.integration.daemon_harness import Client, Message, ask, factory, running, write_plugin
from tests.integration.test_daemon_scenes import Journal, settle

CONFIG = """
[providers.ollama]
kind = "ollama"
base_url = "http://127.0.0.1:11434"
trust = "local"

[layers.slot]
provider = "ollama"
model = "gemma4"

[auto_profile]
profile = "gaming"
classes = ["steam_app_*"]

[profiles.gaming.layers.slot]
enabled = false
"""
GAME = Focus("steam_app_730", fullscreen=True)
BROWSER = Focus("zen", fullscreen=True)
GRACE = 0.2


class Watch:
    """A `FocusWatch` the test speaks for; it starts once and is stopped once."""

    def __init__(self, failure: Failure | None = None) -> None:
        self._failure: Failure | None = failure
        self.sink: Callable[[Focus | None], None] | None = None
        self.stopped: bool = False

    def start(self, sink: Callable[[Focus | None], None]) -> Failure | None:
        assert self.sink is None
        self.sink = sink
        return self._failure

    def stop(self) -> None:
        self.stopped = True

    def show(self, focus: Focus | None) -> None:
        assert self.sink is not None
        self.sink(focus)


@pytest.fixture
def sock(private_runtime: Path) -> Path:
    return private_runtime / "orfeo" / "orfeo.sock"


class Rig:
    def __init__(self, directory: Path) -> None:
        config = directory / "config.toml"
        _ = config.write_text(CONFIG, encoding="utf-8")
        self.state: Path = directory / "state.toml"
        self.settings: LiveSettings = LiveSettings(
            TomlConfig(config), TomlState(self.state), grace=GRACE
        )
        self.journal: Journal = Journal(self.settings)
        self.watch: Watch = Watch()
        self.build: Callable[[], Executor] = factory(
            write_plugin(directory),
            runner=ScriptedRunner(),
            notifier=ScriptedNotifier(),
            history=MemoryHistory(),
            settings=self.settings,
        )


async def profile_events(client: Client, count: int) -> list[Message]:
    seen: list[Message] = []
    while len(seen) < count:
        message = await asyncio.wait_for(client.receive(), 2.0)
        if message.get("event") == "profile":
            seen.append(message)
    return seen


def test_a_fullscreen_game_brings_its_profile_and_the_chosen_one_comes_back(
    sock: Path, tmp_path: Path
) -> None:
    rig = Rig(tmp_path)

    async def scenario() -> tuple[list[Message], Message, Message]:
        async with running(
            rig.build,
            sock,
            settings=rig.settings,
            supervise=rig.journal.supervise,
            focus_watch=rig.watch,
        ):
            await settle()
            watcher = await Client.connect(sock)
            _ = await watcher.ask({"cmd": "subscribe"})
            rig.watch.show(GAME)
            held = await profile_events(watcher, 1)
            await settle()
            status = await ask(sock, {"cmd": "status"})
            asked = await ask(sock, {"cmd": "profile"})
            rig.watch.show(BROWSER)
            back = await profile_events(watcher, 1)
            await settle()
            await watcher.close()
            return [*held, *back], status, asked

    events, status, asked = asyncio.run(scenario())
    assert events == [
        {"event": "profile", "name": "gaming", "auto": True},
        {"event": "profile", "name": "default", "auto": False},
    ]
    assert (status["profile"], status["profile_auto"]) == ("gaming", True)
    assert (asked["profile"], asked["auto"]) == ("gaming", True)
    assert rig.journal.calls == ["supervise default", "supervise gaming", "supervise default"]
    assert not rig.state.exists()
    assert rig.watch.stopped


def test_an_alt_tab_within_the_grace_keeps_the_profile(sock: Path, tmp_path: Path) -> None:
    rig = Rig(tmp_path)

    async def scenario() -> Message:
        async with running(
            rig.build,
            sock,
            settings=rig.settings,
            supervise=rig.journal.supervise,
            focus_watch=rig.watch,
        ):
            await settle()
            rig.watch.show(GAME)
            await asyncio.sleep(0.05)
            rig.watch.show(BROWSER)
            await asyncio.sleep(GRACE / 2)
            rig.watch.show(GAME)
            await asyncio.sleep(GRACE * 2)
            client = await Client.connect(sock)
            status = await client.ask({"cmd": "status"})
            await client.close()
            return status

    status = asyncio.run(scenario())
    assert status["profile"] == "gaming"
    assert rig.journal.calls == ["supervise default", "supervise gaming"]


def test_a_manual_switch_wins_until_the_window_goes(sock: Path, tmp_path: Path) -> None:
    rig = Rig(tmp_path)

    async def scenario() -> list[str]:
        profiles: list[str] = []
        async with running(
            rig.build,
            sock,
            settings=rig.settings,
            supervise=rig.journal.supervise,
            focus_watch=rig.watch,
        ):
            await settle()
            client = await Client.connect(sock)

            async def profile() -> None:
                status = await client.ask({"cmd": "status"})
                profiles.append(str(status["profile"]))

            rig.watch.show(GAME)
            await settle()
            await profile()
            _ = await client.ask({"cmd": "profile", "name": "default"})
            rig.watch.show(GAME)
            await settle()
            await profile()
            rig.watch.show(BROWSER)
            await asyncio.sleep(GRACE * 2)
            rig.watch.show(GAME)
            await settle()
            await profile()
            await client.close()
        return profiles

    assert asyncio.run(scenario()) == ["gaming", "default", "gaming"]
    assert rig.state.exists()
    assert TomlState(rig.state).load() == State("default")


def test_a_watch_that_cannot_start_is_logged(
    sock: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    rig = Rig(tmp_path)
    watch = Watch(Failure("no Hyprland"))

    async def scenario() -> None:
        async with running(rig.build, sock, settings=rig.settings, focus_watch=watch):
            await settle()

    asyncio.run(scenario())
    assert "will not follow the focus: no Hyprland" in caplog.text
