"""Hot reload (D-113): an edit to config.toml or conf.d/*.toml reloads by itself."""

import asyncio
from collections.abc import Callable
from pathlib import Path

import pytest

from orfeo.adapters.config.toml_files import TomlConfig, TomlState
from orfeo.application.config import LiveSettings
from orfeo.application.execute import Executor
from tests.fakes import MemoryHistory, ScriptedNotifier, ScriptedRunner
from tests.integration.daemon_harness import (
    Client,
    Message,
    ask,
    factory,
    running,
    until_event,
    write_plugin,
)

BROKEN = "earcons = 1\n"
GAMING = "[profiles.gaming]\nearcons = false\n"


@pytest.fixture
def sock(private_runtime: Path) -> Path:
    return private_runtime / "orfeo" / "orfeo.sock"


@pytest.fixture
def plugin(tmp_path: Path) -> Path:
    plugin = tmp_path / "plugin"
    plugin.mkdir()
    return write_plugin(plugin)


class Rig:
    def __init__(self, directory: Path, plugin: Path, *toasts: None) -> None:
        self.config: Path = directory / "config.toml"
        self.fragments: Path = directory / "conf.d"
        _ = self.config.write_text("earcons = true\n", encoding="utf-8")
        self.files: TomlConfig = TomlConfig(self.config)
        self.settings: LiveSettings = LiveSettings(self.files, TomlState(directory / "state.toml"))
        self.notifier: ScriptedNotifier = ScriptedNotifier(*toasts)
        self.build: Callable[[], Executor] = factory(
            plugin,
            runner=ScriptedRunner(),
            notifier=self.notifier,
            history=MemoryHistory(),
            settings=self.settings,
        )

    def fragment(self, name: str, text: str) -> None:
        self.fragments.mkdir(exist_ok=True)
        _ = (self.fragments / name).write_text(text, encoding="utf-8")


async def subscribed(sock: Path, *, ui: bool = False) -> Client:
    watcher = await Client.connect(sock)
    request: Message = {"cmd": "subscribe", "ui": True} if ui else {"cmd": "subscribe"}
    _ = await watcher.ask(request)
    return watcher


async def nothing_more(watcher: Client, seconds: float = 0.3) -> None:
    with pytest.raises(TimeoutError):
        _ = await asyncio.wait_for(watcher.reader.readline(), seconds)


def test_a_new_conf_d_file_reloads_by_itself(plugin: Path, sock: Path, tmp_path: Path) -> None:
    rig = Rig(tmp_path, plugin)

    async def scenario() -> tuple[list[Message], Message]:
        async with running(rig.build, sock, settings=rig.settings, config_files=rig.files):
            watcher = await subscribed(sock)
            rig.fragment("10-gaming.toml", GAMING)
            seen = await until_event(watcher, "reloaded")
            profiles = await ask(sock, {"cmd": "profile"})
            await watcher.close()
            return seen, profiles

    seen, profiles = asyncio.run(scenario())
    reloaded = seen[-1]
    assert reloaded == {
        "event": "reloaded",
        "catalog": reloaded["catalog"],
        "profile": "default",
        "via": "watch",
    }
    assert profiles["profiles"] == ["default", "gaming"]


def test_a_broken_edit_keeps_the_settings_and_says_every_problem(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig = Rig(tmp_path, plugin, None)

    async def scenario() -> tuple[Message, Message, Message]:
        async with running(rig.build, sock, settings=rig.settings, config_files=rig.files):
            watcher = await subscribed(sock)
            rig.fragment("10-gaming.toml", GAMING + "[stt]\ndevice = 'tpu'\n")
            _ = rig.config.write_text(BROKEN, encoding="utf-8")
            failed = (await until_event(watcher, "reload_failed"))[-1]
            kept = await ask(sock, {"cmd": "profile"})
            _ = rig.config.write_text("earcons = false\n", encoding="utf-8")
            rig.fragment("10-gaming.toml", GAMING)
            fixed = (await until_event(watcher, "reloaded"))[-1]
            await watcher.close()
            return failed, kept, fixed

    failed, kept, fixed = asyncio.run(scenario())
    where = f"{rig.config} + conf.d/10-gaming.toml"
    problems = [
        f"{where}: stt.device: Input should be 'cuda' or 'cpu'",
        f"{where}: earcons: Input should be a valid boolean",
    ]
    assert failed == {
        "event": "reload_failed",
        "error": "config.toml has problems; keeping the settings in force",
        "problems": problems,
        "via": "watch",
    }
    assert kept["profiles"] == ["default"]
    assert fixed["via"] == "watch"
    assert rig.notifier.calls == [
        ("Orfeo", "\n".join(["config.toml has problems; keeping the settings in force", *problems]))
    ]
    assert rig.settings.effective.settings.earcons is False


def test_a_broken_edit_is_not_a_toast_while_a_ui_watches(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig = Rig(tmp_path, plugin, None)

    async def scenario() -> Message:
        async with running(rig.build, sock, settings=rig.settings, config_files=rig.files):
            ui = await subscribed(sock, ui=True)
            _ = rig.config.write_text(BROKEN, encoding="utf-8")
            failed = (await until_event(ui, "reload_failed"))[-1]
            await nothing_more(ui, 0.1)
            await ui.close()
            return failed

    failed = asyncio.run(scenario())
    assert failed["via"] == "watch"
    assert rig.notifier.calls == []


def test_a_burst_of_saves_reloads_once(plugin: Path, sock: Path, tmp_path: Path) -> None:
    rig = Rig(tmp_path, plugin)

    async def scenario() -> list[Message]:
        async with running(
            rig.build, sock, settings=rig.settings, config_files=rig.files, quiet=0.15
        ):
            watcher = await subscribed(sock)
            for text in ("earcons = \n", "earcons = fa\n", "earcons = false\n"):
                _ = rig.config.write_text(text, encoding="utf-8")
                await asyncio.sleep(0.03)
            rig.fragment("10-gaming.toml", GAMING)
            seen = await until_event(watcher, "reloaded")
            await nothing_more(watcher)
            await watcher.close()
            return seen

    seen = asyncio.run(scenario())
    assert [m["event"] for m in seen if m["event"] in {"reloaded", "reload_failed"}] == ["reloaded"]
    assert rig.settings.names == ("default", "gaming")


def test_without_config_files_nothing_is_watched(plugin: Path, sock: Path, tmp_path: Path) -> None:
    rig = Rig(tmp_path, plugin)

    async def scenario() -> None:
        async with running(rig.build, sock, settings=rig.settings):
            watcher = await subscribed(sock)
            _ = rig.config.write_text(BROKEN, encoding="utf-8")
            await nothing_more(watcher)
            await watcher.close()

    asyncio.run(scenario())
    assert rig.settings.effective.settings.earcons is True


def test_a_reload_request_that_fails_says_so_to_watchers_without_a_toast(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig = Rig(tmp_path, plugin, None)

    async def scenario() -> tuple[Message, Message]:
        async with running(rig.build, sock, settings=rig.settings):
            watcher = await subscribed(sock)
            _ = rig.config.write_text(BROKEN, encoding="utf-8")
            answer = await ask(sock, {"cmd": "reload"})
            failed = (await until_event(watcher, "reload_failed"))[-1]
            await watcher.close()
            return answer, failed

    answer, failed = asyncio.run(scenario())
    assert answer["ok"] is False
    assert failed["via"] == "request"
    assert failed["problems"] == answer["problems"]
    assert rig.notifier.calls == []
