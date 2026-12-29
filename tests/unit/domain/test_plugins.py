from dataclasses import replace

import pytest

from orfeo.domain.errors import PluginError
from orfeo.domain.mcp import McpAuth, McpServer
from orfeo.domain.plugins import Plugin, plugin_refusals
from orfeo.domain.providers import DataKind, Privacy, Trust


def test_a_plugin_reports_every_problem_at_once() -> None:
    with pytest.raises(PluginError) as caught:
        _ = Plugin("Demo-1", "/p", (), timeout_seconds=0)
    assert caught.value.problems == (
        "name 'Demo-1' must be lowercase letters, digits and '_'",
        "handler.command must name a program, or [mcp] a server",
        "handler.timeout_seconds must be over 0 and at most 30",
    )


def test_the_built_in_prefix_is_no_plugin_s_name() -> None:
    with pytest.raises(PluginError, match="'orfeo' is the built-in handlers'"):
        _ = Plugin("orfeo", "/p", ("python3", "h.py"))


@pytest.mark.parametrize("command", [("python3", ""), ("python3", "h\0.py")])
def test_every_part_of_the_command_is_a_real_argument(command: tuple[str, ...]) -> None:
    with pytest.raises(PluginError, match="non-empty, without NUL"):
        _ = Plugin("demo", "/p", command)


def test_a_timeout_over_the_cap_is_refused() -> None:
    with pytest.raises(PluginError, match="at most 30"):
        _ = Plugin("demo", "/p", ("python3",), timeout_seconds=31)


@pytest.mark.parametrize(
    ("target", "owned"),
    [
        ("demo:greet", True),
        ("demo.tools:greet", True),
        ("demolition:greet", False),
        ("other.demo:greet", False),
        ("orfeo.apps:open", False),
    ],
)
def test_a_plugin_owns_the_targets_under_its_name(target: str, owned: bool) -> None:
    assert Plugin("demo", "/p", ("python3",)).owns(target) is owned


def test_a_plugin_that_declares_nothing_reaches_only_this_machine() -> None:
    plugin = Plugin("demo", "/p", ("python3",), enabled=True)
    assert (plugin.reaches, plugin.kinds) == (Trust.LOCAL, (DataKind.PLUGIN,))
    assert plugin_refusals(plugin, Privacy()) == []


def test_the_match_is_always_sent_and_a_kind_listed_twice_is_a_problem() -> None:
    plugin = Plugin("demo", "/p", ("python3",), sends=(DataKind.PLUGIN, DataKind.CLIPBOARD))
    assert plugin.kinds == (DataKind.PLUGIN, DataKind.CLIPBOARD)
    with pytest.raises(PluginError) as caught:
        _ = Plugin(
            "Demo",
            "/p",
            ("python3",),
            sends=(DataKind.CLIPBOARD, DataKind.CLIPBOARD, DataKind.AUDIO, DataKind.AUDIO),
        )
    assert caught.value.problems == (
        "name 'Demo' must be lowercase letters, digits and '_'",
        "network.sends: 'audio' is listed twice",
        "network.sends: 'clipboard' is listed twice",
    )


@pytest.mark.parametrize(
    ("reaches", "cap", "refused"),
    [
        (Trust.LOCAL, Trust.LOCAL, False),
        (Trust.LAN, Trust.LOCAL, True),
        (Trust.LAN, Trust.LAN, False),
        (Trust.CLOUD, Trust.LAN, True),
        (Trust.CLOUD, Trust.CLOUD, False),
    ],
)
def test_a_plugin_is_held_to_max_trust_plugin(reaches: Trust, cap: Trust, refused: bool) -> None:
    plugin = Plugin("demo", "/p", ("python3",), reaches=reaches)
    found = plugin_refusals(plugin, Privacy({DataKind.PLUGIN: cap}))
    expected = [f"plugin 'demo' reaches {reaches}, but privacy.max_trust.plugin is {cap}"]
    assert found == (expected if refused else [])


def test_other_caps_do_not_allow_a_plugin() -> None:
    """D-127's reasoning: a search engine or a cloud model allowed is not every
    plugin's service allowed."""
    others = Privacy({kind: Trust.CLOUD for kind in DataKind if kind is not DataKind.PLUGIN})
    plugin = Plugin("demo", "/p", ("python3",), reaches=Trust.CLOUD)
    assert plugin_refusals(plugin, others) == [
        "plugin 'demo' reaches cloud, but privacy.max_trust.plugin is local"
    ]


def test_a_bearer_token_is_a_secret_the_plugin_declares_and_never_one_it_names() -> None:
    """D-161: a plugin says which key holds its secret; the reference, and so which of
    the user's secrets it is, is config.toml's to say."""
    server = McpServer(url="http://127.0.0.1/mcp", auth=McpAuth.BEARER, token="api_token")  # noqa: S106
    assert Plugin("mail", "/p", (), secrets=("api_token",), mcp=server).mcp == server
    with pytest.raises(PluginError) as caught:
        _ = Plugin("mail", "/p", (), mcp=replace(server, token="sk-live-123"))  # noqa: S106
    assert caught.value.problems == ("mcp.token: names no key [settings] secrets declares",)
    with pytest.raises(PluginError) as caught:
        _ = Plugin("mail", "/p", (), mcp=replace(server, token="secret:service=openai"))  # noqa: S106
    assert caught.value.problems == (
        "mcp.token: must name a key of [settings] secrets, whose reference config.toml gives;"
        + " never a reference or the token itself",
    )
