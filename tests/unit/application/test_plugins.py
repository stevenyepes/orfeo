import json
from collections.abc import Mapping

import pytest

from orfeo.application.plugins import (
    Keyed,
    NotAllowed,
    NotEnabled,
    Skipped,
    plugin_handlers,
    request,
)
from orfeo.application.ports import Failure, IntentHandler, Reply
from orfeo.domain.catalog import Layer, Match
from orfeo.domain.intent import Handler
from orfeo.domain.plugins import Plugin, Setting
from orfeo.domain.providers import DataKind, Privacy, Trust
from orfeo.domain.slots import IntSlot, TextSlot
from tests.factories import make_intent

DEMO = Plugin("demo", "/plugins/demo", ("python3", "handler.py"), enabled=True)
IDLE = Plugin("idle", "/plugins/idle", ("python3", "handler.py"))
NOTE = make_intent(
    "demo_note",
    action=Handler("demo:note"),
    slots={"n": IntSlot(name="n", minimum=1, maximum=9), "text": TextSlot(name="text")},
    templates={},
)


def test_the_request_is_the_match_and_the_handler_asked() -> None:
    match = Match(NOTE, {"n": 3, "text": "café con leche"}, "es", Layer.LLM)
    assert json.loads(request(match, "demo:note", {})) == {
        "protocol": 1,
        "handler": "demo:note",
        "intent": "demo_note",
        "lang": "es",
        "layer": "llm",
        "slots": {"n": 3, "text": "café con leche"},
        "settings": {},
    }


def test_the_request_carries_the_plugin_s_own_settings() -> None:
    settings: dict[str, Setting] = {"city": "Bogotá", "units": {"wind": "km/h"}}
    sent = request(Match(NOTE, {}, "es"), "demo:note", settings)
    assert json.loads(sent)["settings"] == {"city": "Bogotá", "units": {"wind": "km/h"}}


def test_a_plugin_that_is_not_enabled_fails_with_a_clear_message() -> None:
    resolved = NotEnabled(IDLE, "idle:x").resolve(Match(NOTE, {}, "en"))
    assert resolved == Failure("handler not enabled: plugin 'idle' is not in [plugins] enabled")


class Spawned:
    def __init__(self, plugin: Plugin, target: str, settings: Mapping[str, Setting]) -> None:
        self.plugin: Plugin = plugin
        self.target: str = target
        self.settings: Mapping[str, Setting] = settings

    def resolve(self, match: Match) -> Failure:
        pytest.fail(f"unexpected resolve of {match.intent.id}")


def spawn(plugin: Plugin, target: str, settings: Mapping[str, Setting]) -> IntentHandler:
    if not plugin.enabled:
        pytest.fail(f"spawned {target} of a plugin that is not enabled")
    return Spawned(plugin, target, settings)


def test_only_an_enabled_plugin_gets_a_process_and_the_rest_are_skipped() -> None:
    served = {"idle:b": IDLE, "demo:a": DEMO, "idle:a": IDLE}
    found = plugin_handlers(served, spawn, Privacy())
    assert list(found.handlers) == ["demo:a", "idle:a", "idle:b"]
    spawned = found.handlers["demo:a"]
    assert isinstance(spawned, Spawned)
    assert (spawned.plugin, spawned.target) == (DEMO, "demo:a")
    assert found.handlers["idle:a"] == NotEnabled(IDLE, "idle:a")
    unlisted = "/plugins/idle is not in [plugins] enabled"
    assert found.skipped == [Skipped("idle:a", IDLE, unlisted), Skipped("idle:b", IDLE, unlisted)]
    assert found.reaches == {}


WEATHER = Plugin(
    "weather", "/plugins/weather", ("python3", "h.py"), enabled=True, reaches=Trust.CLOUD
)
REFUSED = "plugin 'weather' reaches cloud, but privacy.max_trust.plugin is local"


def test_a_cloud_plugin_is_refused_under_the_default_policy() -> None:
    found = plugin_handlers({"weather:now": WEATHER}, spawn_none, Privacy())
    assert found.handlers == {"weather:now": NotAllowed(WEATHER, "weather:now", REFUSED)}
    assert found.skipped == [Skipped("weather:now", WEATHER, REFUSED)]
    assert found.reaches == {}
    resolved = found.handlers["weather:now"].resolve(Match(NOTE, {}, "es"))
    assert resolved == Failure(f"handler not allowed: {REFUSED}")


def spawn_none(plugin: Plugin, target: str, settings: Mapping[str, Setting]) -> IntentHandler:
    del settings
    pytest.fail(f"spawned {target} of {plugin.name}, which the policy refuses")


def test_a_cloud_plugin_runs_once_max_trust_plugin_is_raised() -> None:
    found = plugin_handlers(
        {"weather:now": WEATHER}, spawn, Privacy({DataKind.PLUGIN: Trust.CLOUD})
    )
    assert isinstance(found.handlers["weather:now"], Spawned)
    assert found.skipped == []
    assert found.reaches == {"weather:now": Trust.CLOUD}


def test_every_kind_a_plugin_sends_past_its_cap_is_named() -> None:
    reader = Plugin(
        "reader",
        "/plugins/reader",
        ("python3", "h.py"),
        enabled=True,
        reaches=Trust.LAN,
        sends=(DataKind.CLIPBOARD, DataKind.SCREENSHOT),
    )
    found = plugin_handlers({"reader:x": reader}, spawn_none, Privacy({DataKind.PLUGIN: Trust.LAN}))
    reason = (
        "plugin 'reader' reaches lan, but privacy.max_trust.clipboard is local;"
        + " plugin 'reader' reaches lan, but privacy.max_trust.screenshot is local"
    )
    assert found.skipped == [Skipped("reader:x", reader, reason)]


def test_a_plugin_not_enabled_is_named_so_whatever_it_reaches() -> None:
    idle = Plugin("idle", "/plugins/idle", ("python3",), reaches=Trust.CLOUD)
    found = plugin_handlers({"idle:x": idle}, spawn_none, Privacy())
    assert found.skipped == [Skipped("idle:x", idle, "/plugins/idle is not in [plugins] enabled")]


def test_each_enabled_plugin_is_given_its_own_settings_and_no_other_s() -> None:
    other = Plugin("other", "/plugins/other", ("python3", "h.py"), enabled=True)
    settings: dict[str, dict[str, Setting]] = {
        "demo": {"key": 1},
        "idle": {"never": "sent"},
        "absent": {"x": True},
    }
    served = {"demo:a": DEMO, "other:a": other, "idle:a": IDLE}
    found = plugin_handlers(served, spawn, Privacy(), settings)
    demo, rest = found.handlers["demo:a"], found.handlers["other:a"]
    assert isinstance(demo, Spawned)
    assert isinstance(rest, Spawned)
    assert (demo.settings, rest.settings) == ({"key": 1}, {})
    assert found.handlers["idle:a"] == NotEnabled(IDLE, "idle:a")


STOCKS = Plugin(
    "stocks",
    "/plugins/stocks",
    ("python3", "h.py"),
    enabled=True,
    reaches=Trust.CLOUD,
    secrets=("api_key",),
)
CLOUD = Privacy({DataKind.PLUGIN: Trust.CLOUD})
KEY = "secret:service=orfeo,plugin=stocks"


class Keyring:
    """Resolves only the references it was given; any other is a test failure."""

    def __init__(self, secrets: Mapping[str, str | Failure]) -> None:
        self.secrets: Mapping[str, str | Failure] = secrets
        self.asked: list[tuple[str, str]] = []

    def __call__(self, reference: str, what: str) -> str | Failure:
        self.asked.append((reference, what))
        if reference not in self.secrets:
            pytest.fail(f"resolved an unexpected reference {reference!r}")
        return self.secrets[reference]


class Answering:
    def __init__(self, settings: Mapping[str, Setting]) -> None:
        self.settings: Mapping[str, Setting] = settings

    def resolve(self, match: Match) -> Reply:
        del match
        return Reply(json.dumps(dict(self.settings)))


def answering(plugin: Plugin, target: str, settings: Mapping[str, Setting]) -> IntentHandler:
    del plugin, target
    return Answering(settings)


def test_a_declared_secret_is_resolved_once_and_given_to_the_plugin() -> None:
    keyring = Keyring({KEY: "tw-123"})
    settings: dict[str, dict[str, Setting]] = {"stocks": {"api_key": KEY, "n": 2}}
    served = {"stocks:quote": STOCKS, "stocks:other": STOCKS}
    found = plugin_handlers(served, answering, CLOUD, settings, resolve=keyring)
    assert keyring.asked == []
    for target in served:
        said = found.handlers[target].resolve(Match(NOTE, {}, "es"))
        assert said == Reply('{"api_key": "tw-123", "n": 2}')
    assert keyring.asked == [(KEY, "plugins.config.stocks.api_key")]
    assert settings["stocks"]["api_key"] == KEY
    assert found.reaches == {"stocks:other": Trust.CLOUD, "stocks:quote": Trust.CLOUD}


def test_an_unavailable_secret_fails_without_spawning_and_is_tried_again() -> None:
    keyring = Keyring({KEY: Failure("plugins.config.stocks.api_key: keyring locked")})
    settings: dict[str, dict[str, Setting]] = {"stocks": {"api_key": KEY}}
    found = plugin_handlers({"stocks:q": STOCKS}, spawn_none, CLOUD, settings, resolve=keyring)
    handler = found.handlers["stocks:q"]
    assert handler.resolve(Match(NOTE, {}, "es")) == Failure("plugin stocks: secret unavailable")
    assert found.skipped == []
    keyring.secrets = {KEY: "tw-123"}
    assert isinstance(handler, Keyed)
    assert handler.secrets.settings() == {"api_key": "tw-123"}
    assert len(keyring.asked) == 2


def test_a_plugin_without_its_secret_set_is_spawned_without_resolving() -> None:
    keyring = Keyring({})
    found = plugin_handlers({"stocks:q": STOCKS}, spawn, CLOUD, {"stocks": {}}, resolve=keyring)
    assert isinstance(found.handlers["stocks:q"], Spawned)


def test_a_secret_where_the_plugin_declares_none_refuses_the_plugin() -> None:
    keyring = Keyring({})
    settings: dict[str, dict[str, Setting]] = {
        "stocks": {"api_key": "tw-literal", "token": "env:TOKEN"}
    }
    found = plugin_handlers({"stocks:q": STOCKS}, spawn_none, CLOUD, settings, resolve=keyring)
    reason = (
        "plugins.config.stocks.api_key: holds a secret, so must be a reference, 'env:VAR' or"
        + " 'secret:attribute=value', never the secret itself; plugins.config.stocks.token:"
        + " a plugin is given a secret only under a key its plugin.toml declares in"
        + " [settings] secrets"
    )
    assert found.skipped == [Skipped("stocks:q", STOCKS, reason)]
    failure = found.handlers["stocks:q"].resolve(Match(NOTE, {}, "es"))
    assert isinstance(failure, Failure)
    assert "tw-literal" not in failure.message
    assert found.reaches == {}
