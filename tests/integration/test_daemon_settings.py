"""Orfeo's app changes the settings through the daemon (D-211): `config_get`,
`config_check`, `config_set`, `provider_models` and `secret_store` over the socket."""

import asyncio
import logging
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import cast

import pytest

from orfeo.adapters.config.toml_files import UI_HEADER, TomlConfig, TomlState, UiFragment
from orfeo.adapters.ipc.protocol import RequestError, parse_request
from orfeo.application.app_settings import AppSettings, PluginShelf, no_plugins
from orfeo.application.config import LiveSettings
from orfeo.application.execute import Executor
from orfeo.application.ports import Failure
from orfeo.domain.providers import Provider
from orfeo.entrypoints.bootstrap import declared_plugins, plugin_shelf
from orfeo.entrypoints.settings_desk import SettingsPorts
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

KEY = "sk-live-do-not-leak-0123456789"
USER = """\
earcons = true

[providers.ollama]
kind = "ollama"
base_url = "http://127.0.0.1:11434"
trust = "local"

[layers.slot]
provider = "ollama"
model = "gemma4"
"""
MINE = "earcons = false\n"
CLOUD: Message = {
    "op": "set",
    "path": "providers.cloud",
    "value": {
        "kind": "openai",
        "base_url": "https://openrouter.ai/api/v1",
        "trust": "cloud",
        "api_key": "env:OPENROUTER_KEY",
    },
}
HEAVY: Message = {
    "op": "set",
    "path": "profiles.heavy.layers.slot",
    "value": {"provider": "cloud", "model": "big"},
}


@pytest.fixture
def sock(private_runtime: Path) -> Path:
    return private_runtime / "orfeo" / "orfeo.sock"


@pytest.fixture
def plugin(tmp_path: Path) -> Path:
    plugin = tmp_path / "plugin"
    plugin.mkdir()
    return write_plugin(plugin)


class Lister:
    """Lists the models of the providers it was given, by name; any other fails the test."""

    def __init__(self, answers: dict[str, list[str] | Failure] | None = None) -> None:
        self._answers: dict[str, list[str] | Failure] = answers or {}
        self.asked: list[Provider] = []

    def models(self, provider: Provider, *, timeout: float) -> list[str] | Failure:
        assert timeout == 5.0
        if provider.name not in self._answers:
            pytest.fail(f"no models set up for {provider.name}")
        self.asked.append(provider)
        return self._answers[provider.name]


class Keeper:
    """The keyring: answers as set up, or fails the test when nothing was."""

    def __init__(self, answer: str | Failure | Exception | None = None) -> None:
        self._answer: str | Failure | Exception | None = answer
        self.kept: list[tuple[str, str]] = []

    def store(self, provider: str, secret: str) -> str | Failure:
        match self._answer:
            case None:
                pytest.fail("nothing may be stored")
            case Exception() as error:
                raise error
            case answer:
                self.kept.append((provider, secret))
                return answer


class Rig:
    def __init__(
        self,
        directory: Path,
        plugin: Path,
        lister: Lister | None = None,
        keeper: Keeper | None = None,
        shelf: PluginShelf | None = None,
    ) -> None:
        self.config: Path = directory / "config.toml"
        self.fragments: Path = directory / "conf.d"
        _ = self.config.write_text(USER, encoding="utf-8")
        self.fragments.mkdir()
        _ = (self.fragments / "10-mine.toml").write_text(MINE, encoding="utf-8")
        self.files: TomlConfig = TomlConfig(self.config)
        self.settings: LiveSettings = LiveSettings(self.files, TomlState(directory / "state.toml"))
        self.build: Callable[[], Executor] = factory(
            plugin,
            runner=ScriptedRunner(),
            notifier=ScriptedNotifier(),
            history=MemoryHistory(),
            settings=self.settings,
        )
        self.app: SettingsPorts = SettingsPorts(
            AppSettings(
                self.files,
                UiFragment(self.config),
                declared_plugins,
                lambda: self.settings.config,
                lambda: self.settings.effective.profile,
            ),
            lister or Lister(),
            keeper or Keeper(),
            no_plugins if shelf is None else shelf,
        )

    @property
    def ui(self) -> Path:
        return self.fragments / "90-ui.toml"

    def running(self, sock: Path):
        return running(
            self.build, sock, settings=self.settings, config_files=self.files, app=self.app
        )


def problems_of(answer: Message) -> list[str]:
    problems = answer["problems"]
    assert isinstance(problems, list)
    return [str(problem) for problem in cast("list[object]", problems)]


async def subscribed(sock: Path) -> Client:
    watcher = await Client.connect(sock)
    _ = await watcher.ask({"cmd": "subscribe"})
    return watcher


async def nothing_more(watcher: Client, seconds: float = 0.3) -> None:
    with pytest.raises(TimeoutError):
        _ = await asyncio.wait_for(watcher.reader.readline(), seconds)


def test_config_get_gives_the_merged_settings_and_where_each_came_from(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig = Rig(tmp_path, plugin)

    async def scenario() -> Message:
        async with rig.running(sock):
            return await ask(sock, {"cmd": "config_get", "id": 1})

    answer = asyncio.run(scenario())
    assert answer == {
        "id": 1,
        "ok": True,
        "settings": {
            "earcons": False,
            "providers": {
                "ollama": {"kind": "ollama", "base_url": "http://127.0.0.1:11434", "trust": "local"}
            },
            "layers": {"slot": {"provider": "ollama", "model": "gemma4"}},
        },
        "profiles": ["default"],
        "files": ["config.toml", "conf.d/10-mine.toml"],
        "sources": {
            "earcons": "conf.d/10-mine.toml",
            "providers.ollama.kind": "config.toml",
            "providers.ollama.base_url": "config.toml",
            "providers.ollama.trust": "config.toml",
            "layers.slot.provider": "config.toml",
            "layers.slot.model": "config.toml",
        },
        "fragment": "conf.d/90-ui.toml",
        "app": {},
    }


def test_config_set_writes_the_app_s_fragment_and_reloads_once(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig = Rig(tmp_path, plugin)
    edit: list[Message] = [
        {"op": "set", "path": "layers.slot.model", "value": "qwen3:8b"},
        {"op": "set", "path": "profiles.gaming.layers.slot.enabled", "value": False},
    ]

    async def scenario() -> tuple[Message, list[Message], Message, Message]:
        async with rig.running(sock):
            watcher = await subscribed(sock)
            answer = await ask(sock, {"cmd": "config_set", "edit": edit})
            seen = await until_event(watcher, "reloaded")
            await nothing_more(watcher)
            await watcher.close()
            got = await ask(sock, {"cmd": "config_get"})
            profiles = await ask(sock, {"cmd": "profile"})
            return answer, seen, got, profiles

    answer, seen, got, profiles = asyncio.run(scenario())
    assert answer == {"ok": True, "catalog": answer["catalog"], "profile": "default"}
    assert seen[-1] == {
        "event": "reloaded",
        "catalog": answer["catalog"],
        "profile": "default",
        "via": "app",
    }
    written = rig.ui.read_text(encoding="utf-8")
    assert written.startswith(UI_HEADER)
    assert tomllib.loads(written) == {
        "layers": {"slot": {"model": "qwen3:8b"}},
        "profiles": {"gaming": {"layers": {"slot": {"enabled": False}}}},
    }
    assert rig.config.read_text(encoding="utf-8") == USER
    assert rig.settings.config.settings.slot.model == "qwen3:8b"
    sources = got["sources"]
    assert isinstance(sources, dict)
    assert sources["layers.slot.model"] == "conf.d/90-ui.toml"
    assert sources["layers.slot.provider"] == "config.toml"
    assert got["files"] == ["config.toml", "conf.d/10-mine.toml", "conf.d/90-ui.toml"]
    assert got["profiles"] == ["default", "gaming"]
    assert profiles["profiles"] == ["default", "gaming"]


def test_a_clear_puts_the_value_below_back_in_force(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig = Rig(tmp_path, plugin)

    async def scenario() -> Message:
        async with rig.running(sock):
            set_ = {"op": "set", "path": "layers.slot.model", "value": "qwen3:8b"}
            _ = await ask(sock, {"cmd": "config_set", "edit": [set_]})
            clear = {"op": "clear", "path": "layers.slot.model"}
            return await ask(sock, {"cmd": "config_set", "edit": [clear]})

    answer = asyncio.run(scenario())
    assert answer["ok"] is True
    assert rig.ui.read_text(encoding="utf-8") == UI_HEADER
    assert rig.settings.config.settings.slot.model == "gemma4"


def test_config_check_names_every_problem_and_writes_nothing(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig = Rig(tmp_path, plugin)
    edit: list[Message] = [
        CLOUD,
        HEAVY,
        {"op": "set", "path": "privacy.max_trust.transcript", "value": "cloud"},
    ]
    paste: Message = {"op": "set", "path": "providers.other.api_key", "value": KEY}

    async def scenario() -> tuple[Message, Message, Message]:
        async with rig.running(sock):
            checked = await ask(sock, {"cmd": "config_check", "edit": edit})
            fine = await ask(sock, {"cmd": "config_check", "edit": [CLOUD]})
            pasted = await ask(sock, {"cmd": "config_check", "edit": [paste]})
            return checked, fine, pasted

    checked, fine, pasted = asyncio.run(scenario())
    problems = problems_of(checked)
    assert checked["ok"] is True
    assert checked["valid"] is False
    assert [problem.split(":")[0] for problem in problems] == [
        "edit[2] privacy.max_trust.transcript",
        f"{rig.config} + conf.d/10-mine.toml + conf.d/90-ui.toml",
    ]
    assert "profiles.heavy.layers.slot.provider" in problems[1]
    keyed = problems_of(pasted)
    assert keyed[0].startswith("edit[0] providers.other.api_key: providers.other.api_key: a")
    assert all(KEY not in problem for problem in keyed)
    assert fine == {"ok": True, "valid": True, "problems": [], "warnings": []}
    assert not rig.ui.exists()


def test_config_set_with_a_problem_writes_and_reloads_nothing(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig = Rig(tmp_path, plugin)

    async def scenario() -> Message:
        async with rig.running(sock):
            watcher = await subscribed(sock)
            answer = await ask(sock, {"cmd": "config_set", "edit": [CLOUD, HEAVY]})
            await nothing_more(watcher)
            await watcher.close()
            return answer

    answer = asyncio.run(scenario())
    assert answer["ok"] is False
    assert answer["error"] == "the settings have problems; nothing written"
    assert answer["warnings"] == []
    assert answer["problems"]
    assert not rig.ui.exists()
    assert "cloud" not in rig.settings.config.providers


def test_provider_models_lists_a_provider_in_force_or_a_candidate(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    lister = Lister({"ollama": ["gemma4", "qwen3:8b"], "candidate": Failure("candidate: HTTP 401")})
    rig = Rig(tmp_path, plugin, lister=lister)
    candidate: Message = {
        "kind": "openai",
        "base_url": "https://openrouter.ai/api/v1",
        "trust": "cloud",
        "api_key": "secret:provider=openrouter",
    }

    async def scenario() -> list[Message]:
        async with rig.running(sock):
            return [
                await ask(sock, {"cmd": "provider_models", "provider": "ollama"}),
                await ask(sock, {"cmd": "provider_models", "candidate": candidate}),
                await ask(sock, {"cmd": "provider_models", "provider": "nope"}),
            ]

    named, probed, unknown = asyncio.run(scenario())
    assert named == {"ok": True, "provider": "ollama", "models": ["gemma4", "qwen3:8b"]}
    assert probed == {"ok": False, "error": "candidate: HTTP 401"}
    assert unknown == {"ok": False, "error": "no provider 'nope' in the settings in force"}
    assert lister.asked[1].api_key == "secret:provider=openrouter"


def test_a_local_candidate_off_this_machine_is_refused_before_any_connection(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig = Rig(tmp_path, plugin)
    remote: Message = {"kind": "ollama", "base_url": "http://10.0.0.5:11434", "trust": "local"}
    pasted: Message = {
        "kind": "openai",
        "base_url": "https://x.example/v1",
        "trust": "cloud",
        "api_key": KEY,
    }

    async def scenario() -> list[Message]:
        async with rig.running(sock):
            return [
                await ask(sock, {"cmd": "provider_models", "candidate": remote}),
                await ask(sock, {"cmd": "provider_models", "candidate": pasted}),
            ]

    refused, keyed = asyncio.run(scenario())
    assert refused == {
        "ok": False,
        "error": "the provider has problems",
        "problems": ["trust: 'local' needs a loopback host, not '10.0.0.5'; say 'lan'"],
    }
    assert keyed["ok"] is False
    assert KEY not in str(keyed)


def test_secret_store_keeps_the_key_and_gives_its_reference_only(
    plugin: Path, sock: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    keeper = Keeper("secret:provider=openrouter")
    rig = Rig(tmp_path, plugin, keeper=keeper)
    caplog.set_level(logging.DEBUG)

    async def scenario() -> tuple[Message, Message]:
        async with rig.running(sock):
            stored = await ask(sock, {"cmd": "secret_store", "name": "openrouter", "value": KEY})
            badly_named = await ask(
                sock, {"cmd": "secret_store", "name": "Open Router", "value": KEY}
            )
            return stored, badly_named

    stored, badly_named = asyncio.run(scenario())
    assert stored == {"ok": True, "reference": "secret:provider=openrouter"}
    assert keeper.kept == [("openrouter", KEY)]
    assert badly_named["ok"] is False
    assert KEY not in str(badly_named)
    assert KEY not in caplog.text
    assert not rig.ui.exists()


@pytest.mark.parametrize(
    "answer",
    [Failure("providers.x.api_key: secret-tool not found (install libsecret)"), RuntimeError("x")],
)
def test_a_key_that_cannot_be_kept_is_never_said_or_logged(
    plugin: Path,
    sock: Path,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    answer: Failure | Exception,
) -> None:
    rig = Rig(tmp_path, plugin, keeper=Keeper(answer))
    caplog.set_level(logging.DEBUG)
    lines: list[Message] = [
        {"cmd": "secret_store", "name": "x", "value": KEY},
        {"cmd": "secret_store", "name": "x", "value": KEY, "extra": True},
        {"cmd": "secret_store", "name": 3, "value": KEY},
    ]

    async def scenario() -> list[Message]:
        async with rig.running(sock):
            return [await ask(sock, line) for line in lines]

    answers = asyncio.run(scenario())
    assert all(reply["ok"] is False for reply in answers)
    assert KEY not in str(answers)
    assert KEY not in caplog.text


def test_a_secret_store_request_does_not_show_its_value() -> None:
    request = parse_request(f'{{"cmd":"secret_store","name":"x","value":"{KEY}"}}'.encode())
    assert KEY not in repr(request)
    assert KEY not in str(request)
    with pytest.raises(RequestError) as refused:
        _ = parse_request(f'{{"cmd":"secret_store","name":"x","value":"{KEY}","z":1}}'.encode())
    assert KEY not in str(refused.value)


def test_provider_models_takes_a_provider_or_a_candidate_not_both() -> None:
    for line in [
        b'{"cmd":"provider_models"}',
        b'{"cmd":"provider_models","provider":"a","candidate":'
        + b'{"kind":"ollama","base_url":"http://127.0.0.1","trust":"local"}}',
    ]:
        with pytest.raises(RequestError, match="exactly one of 'provider' and 'candidate'"):
            _ = parse_request(line)


LOOKOUT_TOML = """\
name = "lookout"

[handler]
command = ["python3", "handler.py"]

[network]
reaches = "cloud"

[settings]
secrets = ["token"]
"""
LOOKOUT_PEEK = """\
id: lookout_peek
risk: green
templates: {es: ['(echa|dale) un vistazo [ahora]'], en: ['take a look']}
handler: lookout:peek
"""


def test_plugins_lists_each_plugin_with_where_it_sends_and_what_it_hears(
    sock: Path, tmp_path: Path
) -> None:
    lookout = tmp_path / "lookout"
    lookout.mkdir()
    _ = (lookout / "plugin.toml").write_text(LOOKOUT_TOML, encoding="utf-8")
    _ = (lookout / "lookout_peek.yaml").write_text(LOOKOUT_PEEK, encoding="utf-8")
    rig = Rig(tmp_path, lookout, shelf=plugin_shelf([lookout]))

    async def scenario() -> Message:
        async with rig.running(sock):
            return await ask(sock, {"cmd": "plugins", "id": 7})

    answer = asyncio.run(scenario())
    plugins = answer["plugins"]
    assert isinstance(plugins, list)
    [found] = cast("list[Message]", plugins)
    intents = found.pop("intents")
    assert found == {
        "name": "lookout",
        "root": str(lookout.resolve()),
        "enabled": False,
        "entry": None,
        "declared": True,
        "handler": True,
        "reaches": "cloud",
        "sends": ["plugin"],
        "refused": ["plugin 'lookout' reaches cloud, but privacy.max_trust.plugin is local"],
        "secrets": ["token"],
        "mcp": None,
        "problems": [],
    }
    assert isinstance(intents, list)
    [intent] = cast("list[Message]", intents)
    assert intent["id"] == "lookout_peek"
    assert intent["phrases"] == {"es": "echa un vistazo", "en": "take a look"}
    assert isinstance(intent["idle"], str)
    assert answer["id"] == 7


def test_without_settings_to_change_the_requests_are_refused(
    plugin: Path, sock: Path, tmp_path: Path
) -> None:
    rig = Rig(tmp_path, plugin)

    async def scenario() -> list[Message]:
        async with running(rig.build, sock):
            return [
                await ask(sock, {"cmd": "config_get"}),
                await ask(sock, {"cmd": "config_set", "edit": []}),
                await ask(sock, {"cmd": "plugins"}),
            ]

    for answer in asyncio.run(scenario()):
        assert answer == {"ok": False, "error": "this daemon has no settings to change"}
