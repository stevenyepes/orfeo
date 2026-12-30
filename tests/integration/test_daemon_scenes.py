"""The model supervisor and scenes behind the daemon (D-112), over fakes: no model
server and no desktop command is reached."""

import asyncio
import logging
from datetime import timedelta
from pathlib import Path

import pytest

from orfeo.adapters.config.toml_files import TomlConfig, TomlState
from orfeo.application.config import LiveSettings
from orfeo.application.ports import Failure
from orfeo.application.supervisor import Swap
from tests.fakes import MemoryHistory, ScriptedChat, ScriptedNotifier, ScriptedRunner
from tests.integration.daemon_harness import Client, factory, running, write_plugin
from tests.integration.test_daemon_llm import PRIMED, slot_of

CONFIG = """
[providers.ollama]
kind = "ollama"
base_url = "http://127.0.0.1:11434"
trust = "local"

[layers.slot]
provider = "ollama"
model = "gemma4"

[profiles.gaming.layers.slot]
enabled = false
"""

DND_ON = ("dms", "ipc", "call", "notifications", "enableDoNotDisturbIndefinitely")


@pytest.fixture
def sock(private_runtime: Path) -> Path:
    return private_runtime / "orfeo" / "orfeo.sock"


@pytest.fixture
def plugin(tmp_path: Path) -> Path:
    return write_plugin(tmp_path)


def live(tmp_path: Path) -> LiveSettings:
    config = tmp_path / "config.toml"
    _ = config.write_text(CONFIG, encoding="utf-8")
    return LiveSettings(TomlConfig(config), TomlState(tmp_path / "state.toml"))


class Journal:
    """Who ran when: the supervisor's passes (with the profile in force then) and the
    warm-ups, in order."""

    def __init__(self, settings: LiveSettings) -> None:
        self._settings: LiveSettings = settings
        self.calls: list[str] = []

    def supervise(self, _only: frozenset[str] | None) -> Swap:
        self.calls.append(f"supervise {self._settings.effective.profile}")
        return Swap()

    def warm_up(self) -> Failure | None:
        self.calls.append("warm")
        return None


async def settle() -> None:
    for _ in range(50):
        await asyncio.sleep(0.01)


def test_the_supervisor_runs_before_the_warm_up_even_with_every_layer_off(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    settings = live(tmp_path)
    journal = Journal(settings)
    build = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(),
        history=MemoryHistory(),
        settings=settings,
        slot=slot_of(ScriptedChat(*[PRIMED] * 4)),
    )

    async def scenario() -> None:
        async with running(
            build,
            sock,
            settings=settings,
            warm_up=journal.warm_up,
            supervise=journal.supervise,
        ):
            await settle()
            client = await Client.connect(sock)
            for name in ("gaming", "default"):
                _ = await client.ask({"cmd": "profile", "name": name})
                await settle()
            await client.close()

    asyncio.run(scenario())
    # Gaming turns the slot layer off: nothing to warm, but its model is let go of.
    assert journal.calls == [
        "supervise default",
        "warm",
        "supervise gaming",
        "supervise default",
        "warm",
    ]


def test_a_scene_switches_the_profile_runs_its_steps_and_the_supervisor_follows(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    settings = live(tmp_path)
    journal = Journal(settings)
    runner, history = ScriptedRunner(None), MemoryHistory()
    build = factory(
        plugin,
        runner=runner,
        notifier=ScriptedNotifier(None),
        history=history,
        window=timedelta(seconds=5),
        settings=settings,
    )

    async def scenario() -> list[dict[str, object]]:
        async with running(build, sock, settings=settings, supervise=journal.supervise):
            await settle()
            client = await Client.connect(sock)
            answer = await client.ask({"cmd": "transcript", "text": "modo juego"})
            await settle()
            status = await client.ask({"cmd": "status"})
            await client.close()
            return [answer, status]

    answer, status = asyncio.run(scenario())
    assert answer["ok"] is True
    assert answer["intent"] == "scene_set"
    assert answer["detail"] == "scene gaming; profile gaming; ran dnd_on"
    assert runner.calls == [DND_ON]
    assert status["profile"] == "gaming"
    assert journal.calls == ["supervise default", "supervise gaming"]


def test_a_scene_whose_step_failed_still_leaves_its_profile_in_force(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    settings = live(tmp_path)
    journal = Journal(settings)
    build = factory(
        plugin,
        runner=ScriptedRunner(Failure("dms: not running")),
        notifier=ScriptedNotifier(),
        history=MemoryHistory(),
        settings=settings,
    )

    async def scenario() -> list[dict[str, object]]:
        async with running(build, sock, settings=settings, supervise=journal.supervise):
            await settle()
            client = await Client.connect(sock)
            answer = await client.ask({"cmd": "transcript", "text": "gaming mode"})
            await settle()
            status = await client.ask({"cmd": "status"})
            await client.close()
            return [answer, status]

    answer, status = asyncio.run(scenario())
    assert answer["outcome"] == "failed"
    assert status["profile"] == "gaming"
    assert journal.calls == ["supervise default", "supervise gaming"]


def test_the_units_a_pass_started_and_stopped_are_logged(
    plugin: Path, sock: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="orfeo.entrypoints.daemon")
    settings = live(tmp_path)
    swap = Swap(
        problems=("orfeo-llm@eyes: started, but not ready within 90s: HTTP 503",),
        stopped=("orfeo-llm@agent",),
        started=("orfeo-llm@slot", "orfeo-llm@eyes"),
    )
    build = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(),
        history=MemoryHistory(),
        settings=settings,
    )

    async def scenario() -> None:
        async with running(build, sock, settings=settings, supervise=lambda _: swap):
            await settle()

    asyncio.run(scenario())
    logged = [record.getMessage() for record in caplog.records]
    assert "model servers stopped (start): orfeo-llm@agent" in logged
    assert "model servers started (start): orfeo-llm@slot, orfeo-llm@eyes" in logged
    assert (
        "model supervisor (start): orfeo-llm@eyes: started, but not ready within 90s: HTTP 503"
        in logged
    )


DOWN = Swap(
    problems=("ollama: ollama: ConnectError at http://127.0.0.1:11434/api/ps",),
    unreachable=("ollama",),
)


class Waiting:
    """A supervisor whose server answers once it has been asked `down_for` more times:
    each pass is kept with the profile in force and what it was limited to. Only
    `ollama` is ever retried; any other pass on some providers fails the test."""

    def __init__(self, settings: LiveSettings, down_for: int) -> None:
        self._settings: LiveSettings = settings
        self._down_for: int = down_for
        self.calls: list[str] = []

    def supervise(self, only: frozenset[str] | None) -> Swap:
        profile = self._settings.effective.profile
        if only is not None and only != frozenset({"ollama"}):
            pytest.fail(f"unexpected pass on {sorted(only)}")
        self.calls.append(f"{profile} {'all' if only is None else 'ollama'}")
        if profile == "gaming":
            return Swap()
        if self._down_for > 0:
            self._down_for -= 1
            return DOWN
        return Swap(loaded=("ollama:gemma4:latest",))

    def warm_up(self) -> Failure | None:
        self.calls.append("warm")
        return None


def test_a_server_not_reached_at_start_is_tried_again_until_it_answers(
    plugin: Path, sock: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="orfeo.entrypoints.daemon")
    settings = live(tmp_path)
    waiting = Waiting(settings, down_for=3)
    build = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(),
        history=MemoryHistory(),
        settings=settings,
        slot=slot_of(ScriptedChat(*[PRIMED] * 4)),
    )

    async def scenario() -> None:
        async with running(
            build,
            sock,
            settings=settings,
            warm_up=waiting.warm_up,
            supervise=waiting.supervise,
            models_retry=0.01,
            models_retry_most=0.02,
        ):
            await settle()

    asyncio.run(scenario())
    assert waiting.calls == [
        "default all",
        "warm",
        "default ollama",
        "default ollama",
        "default ollama",
        "warm",
    ]
    logged = [record.getMessage() for record in caplog.records]
    assert [line for line in logged if "ollama" in line] == [
        "model supervisor (start): ollama: ollama: ConnectError at http://127.0.0.1:11434/api/ps",
        "waiting for ollama to answer; trying again from 0.01s to every 0.02s",
        "ollama answers now",
        "models loaded (retry): ollama:gemma4:latest",
    ]


def test_a_pass_that_failed_for_another_reason_is_not_tried_again(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    settings = live(tmp_path)
    calls: list[frozenset[str] | None] = []

    def supervise(only: frozenset[str] | None) -> Swap:
        calls.append(only)
        return Swap(problems=("ollama:gemma4:latest: HTTP 404: model not found",))

    build = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(),
        history=MemoryHistory(),
        settings=settings,
    )

    async def scenario() -> None:
        async with running(build, sock, settings=settings, supervise=supervise, models_retry=0.01):
            await settle()

    asyncio.run(scenario())
    assert calls == [None]


def test_a_switch_while_waiting_waits_only_for_what_the_new_profile_uses(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    settings = live(tmp_path)
    waiting = Waiting(settings, down_for=1_000)
    build = factory(
        plugin,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(),
        history=MemoryHistory(),
        settings=settings,
    )

    async def scenario() -> int:
        async with running(
            build,
            sock,
            settings=settings,
            supervise=waiting.supervise,
            models_retry=0.01,
            models_retry_most=0.01,
        ):
            await settle()
            client = await Client.connect(sock)
            _ = await client.ask({"cmd": "profile", "name": "gaming"})
            await settle()
            switched = waiting.calls.index("gaming all")
            await settle()
            await client.close()
            return switched

    switched = asyncio.run(scenario())
    assert waiting.calls[0] == "default all"
    assert "default ollama" in waiting.calls[1:switched]
    assert waiting.calls[switched:] == ["gaming all"]
