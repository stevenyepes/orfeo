"""`[plugins.config.<name>]` (D-153): plain data a plugin is given, and a secret only
as a reference under a key its `plugin.toml` declares (D-161)."""

import math

import pytest

from orfeo.domain.config import Config
from orfeo.domain.errors import ConfigError, PluginError
from orfeo.domain.plugins import Plugin, Setting, secret_problems, settings_problems


def test_plain_data_has_no_problem() -> None:
    table: dict[str, Setting] = {
        "city": "Bogotá",
        "days": 3,
        "margin": 0.5,
        "metric": True,
        "pairs": ["USD/COP", "EUR/COP"],
        "units": {"wind": "km/h", "steps": [1, 2]},
    }
    assert settings_problems({"weather": table}) == []


@pytest.mark.parametrize("said", ["secret:service=x", "env:KEY", "secret:a=b,c=d"])
def test_a_top_level_reference_loads_for_the_plugin_to_declare(said: str) -> None:
    assert settings_problems({"stocks": {"api_key": said}}) == []


@pytest.mark.parametrize("said", ["  Secret:a=b", "ENV:KEY", "secret:", "env:1X", "secret:a"])
def test_a_malformed_top_level_reference_is_refused_without_its_value(said: str) -> None:
    assert settings_problems({"stocks": {"api_key": said}}) == [
        "plugins.config.stocks.api_key: must be a reference, 'env:VAR' or"
        + " 'secret:attribute=value', never the secret itself"
    ]


def test_a_string_that_only_mentions_a_secret_is_plain_data() -> None:
    assert settings_problems({"weather": {"note": "keep secret: yes"}}) == []


NESTED = "a plugin is given a secret only as a top-level key's value"


def test_every_problem_is_reported_at_any_depth() -> None:
    table: dict[str, Setting] = {
        "keys": ["ok", "env:A"],
        "nested": {"deep": {"x": "secret:a=b"}},
        "bad": math.inf,
        "worse": math.nan,
    }
    assert settings_problems({"weather": table, "Bad-Name": {}, "orfeo": {}}) == [
        f"plugins.config.weather.keys.1: {NESTED}",
        f"plugins.config.weather.nested.deep.x: {NESTED}",
        "plugins.config.weather.bad: must be a finite number",
        "plugins.config.weather.worse: must be a finite number",
        "plugins.config.Bad-Name: 'Bad-Name' is not a plugin's name",
        "plugins.config.orfeo: 'orfeo' is not a plugin's name",
    ]


def test_a_config_with_a_nested_secret_for_a_plugin_does_not_load() -> None:
    with pytest.raises(ConfigError) as raised:
        _ = Config(plugin_settings={"weather": {"key": ["env:WEATHER_KEY"]}})
    assert raised.value.problems == (f"plugins.config.weather.key.0: {NESTED}",)


STOCKS = Plugin("stocks", "/p/stocks", ("python3", "h.py"), secrets=("api_key",))


def test_a_declared_key_holding_a_reference_has_no_problem() -> None:
    table: dict[str, Setting] = {"api_key": "secret:service=orfeo,plugin=stocks", "n": 1}
    assert secret_problems(STOCKS, table) == []
    assert secret_problems(STOCKS, {}) == []


@pytest.mark.parametrize("written", ["sk-live-123", 42, ["secret:a=b"], {"k": "env:A"}])
def test_a_declared_key_holding_anything_but_a_reference_is_refused_unsaid(
    written: Setting,
) -> None:
    problems = secret_problems(STOCKS, {"api_key": written})
    assert problems == [
        "plugins.config.stocks.api_key: holds a secret, so must be a reference,"
        + " 'env:VAR' or 'secret:attribute=value', never the secret itself"
    ]
    assert "sk-live" not in problems[0]


def test_a_reference_under_a_key_the_plugin_does_not_declare_is_refused() -> None:
    table: dict[str, Setting] = {"token": "env:TOKEN", "api_key": "env:KEY"}
    assert secret_problems(STOCKS, table) == [
        "plugins.config.stocks.token: a plugin is given a secret only under a key its"
        + " plugin.toml declares in [settings] secrets"
    ]
    plain = Plugin("weather", "/p/weather", ("python3", "h.py"))
    assert secret_problems(plain, {"api_key": "env:KEY"}) == [
        "plugins.config.weather.api_key: a plugin is given a secret only under a key its"
        + " plugin.toml declares in [settings] secrets"
    ]


def test_a_plugin_s_secret_keys_are_checked() -> None:
    with pytest.raises(PluginError) as raised:
        _ = Plugin("s", "/p", ("x",), secrets=("api_key", "a.b", "", "api_key"))
    assert raised.value.problems == (
        "settings.secrets: 'a.b' is not a setting's key: letters, digits, '_' and '-'",
        "settings.secrets: '' is not a setting's key: letters, digits, '_' and '-'",
        "settings.secrets: 'api_key' is listed twice",
    )
