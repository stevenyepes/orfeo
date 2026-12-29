"""The daemon's answers as the app's tests use them, and a daemon that gives them."""

import json

import pytest

from orfeo.adapters.ipc.protocol import Json
from orfeo.application.ports import Failure
from orfeo.entrypoints.app.settings_model import Snapshot

type Reply = dict[str, object] | Failure

FRAGMENT = "conf.d/90-ui.toml"

CONFIG_GET: dict[str, object] = {
    "ok": True,
    "settings": {
        "providers": {
            "ollama": {"kind": "ollama", "base_url": "http://127.0.0.1:11434", "trust": "local"},
            "cloud": {
                "kind": "openai",
                "base_url": "https://openrouter.ai/api/v1",
                "trust": "cloud",
                "api_key": "env:OPENROUTER_KEY",
            },
        },
        "layers": {
            "slot": {"provider": "ollama", "model": "gemma3", "fallback": ["cloud:big"]},
            "agent": {"provider": "ollama", "model": "qwen3", "timeout_seconds": 12.0},
        },
        "profiles": {
            "gaming": {"layers": {"slot": {"enabled": False}, "agent": {"provider": "cloud"}}}
        },
        "plugins": {
            "enabled": ["~/plugins/weather"],
            "config": {"mailspring": {"token": "secret:plugin=mailspring", "limit": 20}},
        },
    },
    "profiles": ["default", "gaming"],
    "files": ["config.toml", "conf.d/10-llm.toml", FRAGMENT],
    "sources": {
        "providers.ollama.kind": "config.toml",
        "providers.ollama.base_url": "config.toml",
        "providers.ollama.trust": "config.toml",
        "layers.slot.provider": "config.toml",
        "layers.slot.model": FRAGMENT,
        "layers.slot.fallback": "conf.d/10-llm.toml",
        "layers.agent.provider": "config.toml",
        "layers.agent.model": "config.toml",
        "layers.agent.timeout_seconds": "config.toml",
        "profiles.gaming.layers.slot.enabled": "config.toml",
        "profiles.gaming.layers.agent.provider": FRAGMENT,
        "plugins.enabled": "config.toml",
    },
    "fragment": FRAGMENT,
    "app": {
        "layers": {"slot": {"model": "gemma3"}},
        "profiles": {"gaming": {"layers": {"agent": {"provider": "cloud"}}}},
    },
}


def snapshot() -> Snapshot:
    found = Snapshot.of(CONFIG_GET)
    assert isinstance(found, Snapshot)
    return found


PLUGINS: dict[str, object] = {"ok": True, "plugins": []}
STATUS: dict[str, object] = {"ok": True, "state": "idle"}
PROFILE: dict[str, object] = {"ok": True, "profile": "default", "profiles": ["default", "gaming"]}


class Daemon:
    """Answers each request it was set up for, in order; any other fails the test."""

    def __init__(self, *script: tuple[dict[str, Json], Reply]) -> None:
        self._script: list[tuple[str, Reply]] = [(_key(asked), reply) for asked, reply in script]
        self.asked: list[dict[str, Json]] = []

    async def ask(self, request: dict[str, Json], *, within: float | None = None) -> Reply:
        del within
        self.asked.append(request)
        key = _key(request)
        for index, (expected, reply) in enumerate(self._script):
            if expected == key:
                del self._script[index]
                return reply
        pytest.fail(f"nothing set up for {request!r}")

    def done(self) -> None:
        assert self._script == [], "asked for less than was set up"


def _key(request: dict[str, Json]) -> str:
    return json.dumps(request, sort_keys=True)
