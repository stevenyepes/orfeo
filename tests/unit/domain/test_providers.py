import math
from collections.abc import Callable

import pytest

from orfeo.domain.config import LAYER_DATA, Config, LayerPatch, Patch, Settings, config_from
from orfeo.domain.errors import ConfigError
from orfeo.domain.providers import (
    AGENT_TIMEOUT_SECONDS,
    VISION_TIMEOUT_SECONDS,
    DataKind,
    Fallback,
    LayerSettings,
    Privacy,
    Provider,
    ProviderKind,
    Trust,
    layer_problems,
)

LOCAL = Provider(
    name="ollama", kind=ProviderKind.OLLAMA, base_url="http://127.0.0.1:11434", trust=Trust.LOCAL
)
HOMELAB = Provider(
    name="homelab", kind=ProviderKind.OLLAMA, base_url="http://10.0.0.5:11434", trust=Trust.LAN
)
CLOUD = Provider(
    name="openrouter",
    kind=ProviderKind.OPENAI,
    base_url="https://openrouter.ai/api/v1",
    trust=Trust.CLOUD,
    api_key="secret:provider=openrouter",
)
PROVIDERS = {p.name: p for p in (LOCAL, HOMELAB, CLOUD)}


def problems(error: pytest.ExceptionInfo[ConfigError]) -> list[str]:
    return list(error.value.problems)


@pytest.mark.parametrize(
    "url", ["http://127.0.0.1:8080/v1", "http://localhost:11434", "http://[::1]:11434"]
)
def test_a_local_provider_is_on_this_machine(url: str) -> None:
    assert Provider(name="p", kind=ProviderKind.OPENAI, base_url=url, trust=Trust.LOCAL)


@pytest.mark.parametrize(
    ("url", "host"), [("http://10.0.0.5:11434", "10.0.0.5"), ("http://homelab.lan", "homelab.lan")]
)
def test_a_local_provider_elsewhere_fails_closed(url: str, host: str) -> None:
    with pytest.raises(ConfigError) as error:
        _ = Provider(name="p", kind=ProviderKind.OLLAMA, base_url=url, trust=Trust.LOCAL)
    assert problems(error) == [f"trust: 'local' needs a loopback host, not {host!r}; say 'lan'"]


@pytest.mark.parametrize(
    ("url", "problem"),
    [
        ("ftp://127.0.0.1", "base_url: 'ftp://127.0.0.1' is not an http or https URL with a host"),
        ("127.0.0.1:8080", "base_url: '127.0.0.1:8080' is not an http or https URL with a host"),
        ("https://me:pw@x.ai", "base_url: must not hold credentials; use api_key"),
        ("https://x.ai/v1?key=1", "base_url: must not have a query or fragment"),
    ],
)
def test_a_base_url_is_a_plain_http_address(url: str, problem: str) -> None:
    with pytest.raises(ConfigError) as error:
        _ = Provider(name="p", kind=ProviderKind.OPENAI, base_url=url, trust=Trust.CLOUD)
    assert problems(error) == [problem]


@pytest.mark.parametrize("key", ["env:OPENROUTER_KEY", "secret:provider=x", "secret:a=b,c=d"])
def test_an_api_key_is_a_reference(key: str) -> None:
    assert Provider(
        name="p", kind=ProviderKind.OPENAI, base_url="https://x.ai", trust=Trust.CLOUD, api_key=key
    )


def test_a_literal_api_key_is_refused_without_repeating_it() -> None:
    with pytest.raises(ConfigError) as error:
        _ = Provider(
            name="p",
            kind=ProviderKind.OPENAI,
            base_url="https://x.ai",
            trust=Trust.CLOUD,
            api_key="sk-or-v1-0123456789",
        )
    assert "sk-or" not in str(error.value)
    assert problems(error) == [
        "api_key: must be a reference, 'env:VAR' or 'secret:attribute=value',"
        + " never the key itself"
    ]


def test_keep_alive_is_an_ollama_duration() -> None:
    for duration in ("-1", "30m", "90s", "1.5h"):
        assert Provider(
            name="p",
            kind=ProviderKind.OLLAMA,
            base_url="http://10.0.0.5:11434",
            trust=Trust.LAN,
            keep_alive=duration,
        )
    with pytest.raises(ConfigError) as error:
        _ = Provider(
            name="p",
            kind=ProviderKind.OPENAI,
            base_url="https://x.ai",
            trust=Trust.CLOUD,
            keep_alive="30m",
        )
    assert problems(error) == ["keep_alive: only an 'ollama' provider has one"]
    with pytest.raises(ConfigError) as error:
        _ = Provider(
            name="p",
            kind=ProviderKind.OLLAMA,
            base_url="http://127.0.0.1:11434",
            trust=Trust.LOCAL,
            keep_alive="forever",
        )
    assert problems(error) == ["keep_alive: 'forever' is not a duration such as '30m' or '-1'"]


def test_a_unit_backs_a_local_openai_provider() -> None:
    provider = Provider(
        name="agent",
        kind=ProviderKind.OPENAI,
        base_url="http://127.0.0.1:8081/v1",
        trust=Trust.LOCAL,
        unit="agent-big_2",
    )
    assert provider.unit == "agent-big_2"


@pytest.mark.parametrize("unit", ["", "Agent", "2nd", "a b", "a/b", "a@b", "a.service", "a" * 33])
def test_a_unit_is_a_plain_instance_name(unit: str) -> None:
    with pytest.raises(ConfigError) as error:
        _ = Provider(
            name="p",
            kind=ProviderKind.OPENAI,
            base_url="http://127.0.0.1:8081/v1",
            trust=Trust.LOCAL,
            unit=unit,
        )
    assert problems(error) == [
        f"unit: {unit!r} is not a unit name: up to 32 lower-case letters, digits, '-' and"
        + " '_', starting with a letter"
    ]


def test_a_unit_is_only_for_an_openai_server_on_this_machine() -> None:
    with pytest.raises(ConfigError) as error:
        _ = Provider(
            name="p",
            kind=ProviderKind.OLLAMA,
            base_url="http://10.0.0.5:11434",
            trust=Trust.LAN,
            unit="agent",
        )
    assert problems(error) == [
        "unit: only an 'openai' provider (llama-server) runs in a unit",
        "unit: a unit runs on this machine, so trust must be 'local'",
    ]


def test_a_unit_is_declared_by_one_provider_only() -> None:
    def llama(name: str, unit: str) -> Provider:
        return Provider(
            name=name,
            kind=ProviderKind.OPENAI,
            base_url="http://127.0.0.1:8081/v1",
            trust=Trust.LOCAL,
            unit=unit,
        )

    providers = {p.name: p for p in (llama("a", "agent"), llama("b", "agent"), llama("c", "c"))}
    with pytest.raises(ConfigError) as error:
        _ = config_from(Patch(), {}, providers)
    assert problems(error) == [
        "providers: unit 'agent' is declared by more than one provider: a, b"
    ]


def test_privacy_defaults_every_kind_to_local() -> None:
    privacy = Privacy()
    assert all(privacy.allows(kind, Trust.LOCAL) for kind in DataKind)
    assert not any(privacy.allows(kind, Trust.LAN) for kind in DataKind)


def test_privacy_caps_trust_kind_by_kind() -> None:
    privacy = Privacy({DataKind.TRANSCRIPT: Trust.LAN})
    assert privacy.allows(DataKind.TRANSCRIPT, Trust.LAN)
    assert not privacy.allows(DataKind.TRANSCRIPT, Trust.CLOUD)
    assert not privacy.allows(DataKind.SCREENSHOT, Trust.LAN)


def test_a_layer_without_provider_is_off() -> None:
    assert not LayerSettings().active
    assert LayerSettings("ollama", "gemma4").active
    assert not LayerSettings("ollama", "gemma4", enabled=False).active


@pytest.mark.parametrize(
    ("layer", "problem"),
    [
        (lambda: LayerSettings("ollama"), "needs both provider and model, or neither"),
        (lambda: LayerSettings("ollama", " "), "model: must not be empty"),
        (
            lambda: LayerSettings("ollama", "m", timeout_seconds=0),
            "timeout_seconds: must be more than 0, and finite, not 0",
        ),
        (
            lambda: LayerSettings("ollama", "m", timeout_seconds=math.inf),
            "timeout_seconds: must be more than 0, and finite, not inf",
        ),
    ],
)
def test_layer_settings_are_checked(layer: Callable[[], LayerSettings], problem: str) -> None:
    with pytest.raises(ConfigError) as error:
        _ = layer()
    assert problems(error) == [problem]


def test_a_layer_must_name_a_known_provider() -> None:
    assert layer_problems(
        LayerSettings("nope", "m"), DataKind.TRANSCRIPT, PROVIDERS, Privacy()
    ) == ["provider: no provider 'nope' (known: homelab, ollama, openrouter)"]


def test_a_layer_past_the_policy_is_a_problem_even_when_turned_off() -> None:
    off = LayerSettings("homelab", "m", enabled=False)
    assert layer_problems(off, DataKind.TRANSCRIPT, PROVIDERS, Privacy()) == [
        "provider: 'homelab' is trust lan, but privacy.max_trust.transcript is local"
    ]
    lan = Privacy({DataKind.TRANSCRIPT: Trust.LAN})
    assert layer_problems(off, DataKind.TRANSCRIPT, PROVIDERS, lan) == []


@pytest.mark.parametrize(
    "model", ["deepseek-v3.1:671b-cloud", "gpt-oss:120b-cloud", "kimi:cloud", "X:1T-CLOUD"]
)
@pytest.mark.parametrize("provider", ["ollama", "homelab"])
def test_an_ollama_cloud_model_is_refused_even_when_turned_off(provider: str, model: str) -> None:
    off = LayerSettings(provider, model, enabled=False)
    everywhere = Privacy(dict.fromkeys(DataKind, Trust.CLOUD))
    assert layer_problems(off, DataKind.TRANSCRIPT, PROVIDERS, everywhere) == [
        f"model: {model!r} is an Ollama cloud model: it runs on ollama.com,"
        + f" not at {provider!r}; cloud models are refused for now (D-071)"
    ]


@pytest.mark.parametrize("model", ["gemma4", "qwen3.6:27b", "cloudy:7b", "cloud-llm:latest"])
def test_a_local_ollama_model_is_not_a_cloud_model(model: str) -> None:
    assert (
        layer_problems(LayerSettings("ollama", model), DataKind.TRANSCRIPT, PROVIDERS, Privacy())
        == []
    )


def test_a_cloud_suffix_means_nothing_to_an_openai_provider() -> None:
    cloud = Privacy({DataKind.TRANSCRIPT: Trust.CLOUD})
    layer = LayerSettings("openrouter", "vendor/model-cloud")
    assert layer_problems(layer, DataKind.TRANSCRIPT, PROVIDERS, cloud) == []


def test_the_config_rejects_a_cloud_model_in_any_profile_and_layer() -> None:
    cloud = Patch(agent=LayerPatch(model="deepseek-v3.1:671b-cloud"))
    with pytest.raises(ConfigError) as error:
        _ = config_from(
            Patch(
                slot=LayerPatch(provider="ollama", model="gemma4"),
                agent=LayerPatch(provider="ollama", model="gemma4"),
            ),
            {"heavy": cloud},
            PROVIDERS,
        )
    assert problems(error) == [
        "profiles.heavy.layers.agent.model: 'deepseek-v3.1:671b-cloud' is an Ollama cloud"
        + " model: it runs on ollama.com, not at 'ollama'; cloud models are refused for now"
        + " (D-071)"
    ]


def test_the_config_rejects_a_slot_layer_the_policy_forbids_in_any_profile() -> None:
    to_cloud = Patch(slot=LayerPatch(provider="openrouter", model="x"))
    with pytest.raises(ConfigError) as error:
        _ = config_from(
            Patch(slot=LayerPatch(provider="homelab", model="m")),
            {"gaming": to_cloud},
            PROVIDERS,
            Privacy({DataKind.TRANSCRIPT: Trust.LAN}),
        )
    assert problems(error) == [
        "profiles.gaming.layers.slot.provider: 'openrouter' is trust cloud,"
        + " but privacy.max_trust.transcript is lan"
    ]


def test_a_profile_patches_the_slot_layer() -> None:
    config = config_from(
        Patch(slot=LayerPatch(provider="ollama", model="gemma4", timeout_seconds=2.0)),
        {"gaming": Patch(slot=LayerPatch(enabled=False))},
        PROVIDERS,
    )
    gaming = config.profiles["gaming"].apply(config.settings).slot
    assert gaming == LayerSettings("ollama", "gemma4", timeout_seconds=2.0, enabled=False)


def test_a_provider_is_keyed_by_its_name() -> None:
    with pytest.raises(ConfigError) as error:
        _ = Config(Settings(), providers={"other": LOCAL})
    assert problems(error) == ["providers.other: name does not match the table, 'ollama'"]


def test_the_agent_layer_is_off_by_default_and_waits_longer_than_the_slot_layer() -> None:
    agent = Settings().agent
    assert (agent.active, agent.timeout_seconds) == (False, AGENT_TIMEOUT_SECONDS)
    assert Settings().slot.timeout_seconds < AGENT_TIMEOUT_SECONDS


def test_the_agent_layer_sends_the_transcript_so_the_policy_caps_it() -> None:
    with pytest.raises(ConfigError) as error:
        _ = config_from(
            Patch(agent=LayerPatch(provider="homelab", model="m")),
            {"heavy": Patch(agent=LayerPatch(provider="openrouter", model="x", enabled=False))},
            PROVIDERS,
            Privacy(
                {
                    DataKind.TRANSCRIPT: Trust.LAN,
                    DataKind.CLIPBOARD: Trust.CLOUD,
                    DataKind.DESKTOP: Trust.CLOUD,
                    DataKind.SCREENSHOT: Trust.CLOUD,
                    DataKind.SEARCH: Trust.CLOUD,
                }
            ),
        )
    assert problems(error) == [
        "profiles.heavy.layers.agent.provider: 'openrouter' is trust cloud,"
        + " but privacy.max_trust.transcript is lan"
    ]


def test_the_agent_layer_is_sent_the_selection_so_the_clipboard_cap_holds_it_too() -> None:
    with pytest.raises(ConfigError) as error:
        _ = config_from(
            Patch(agent=LayerPatch(provider="homelab", model="m")),
            {"heavy": Patch(agent=LayerPatch(fallback=(Fallback("openrouter", "x"),)))},
            PROVIDERS,
            Privacy(
                {
                    DataKind.TRANSCRIPT: Trust.CLOUD,
                    DataKind.CLIPBOARD: Trust.LAN,
                    DataKind.DESKTOP: Trust.CLOUD,
                    DataKind.SCREENSHOT: Trust.CLOUD,
                    DataKind.SEARCH: Trust.CLOUD,
                }
            ),
        )
    assert problems(error) == [
        "profiles.heavy.layers.agent.fallback: 'openrouter:x': 'openrouter' is trust cloud,"
        + " but privacy.max_trust.clipboard is lan"
    ]


def test_the_agent_layer_is_sent_what_its_tools_report_so_the_desktop_cap_holds_it() -> None:
    """D-116: `act` reads back window titles and what is playing; a provider past
    `max_trust.desktop` fails the config, in every profile and fallback, even off."""
    with pytest.raises(ConfigError) as error:
        _ = config_from(
            Patch(agent=LayerPatch(provider="homelab", model="m", enabled=False)),
            {"heavy": Patch(agent=LayerPatch(fallback=(Fallback("openrouter", "x"),)))},
            PROVIDERS,
            Privacy(
                {
                    DataKind.TRANSCRIPT: Trust.CLOUD,
                    DataKind.CLIPBOARD: Trust.CLOUD,
                    DataKind.SCREENSHOT: Trust.CLOUD,
                    DataKind.SEARCH: Trust.CLOUD,
                }
            ),
        )
    assert problems(error) == [
        "layers.agent.provider: 'homelab' is trust lan, but privacy.max_trust.desktop is local",
        "profiles.heavy.layers.agent.provider: 'homelab' is trust lan,"
        + " but privacy.max_trust.desktop is local",
        "profiles.heavy.layers.agent.fallback: 'openrouter:x': 'openrouter' is trust cloud,"
        + " but privacy.max_trust.desktop is local",
    ]


def test_the_agent_layer_reads_what_its_looks_saw_so_the_screenshot_cap_holds_it() -> None:
    """D-123: a plan's look at the screen reads back the vision model's account of a
    screenshot; a provider past `max_trust.screenshot` fails the config, even off."""
    with pytest.raises(ConfigError) as error:
        _ = config_from(
            Patch(agent=LayerPatch(provider="homelab", model="m", enabled=False)),
            {},
            PROVIDERS,
            Privacy(
                {
                    DataKind.TRANSCRIPT: Trust.CLOUD,
                    DataKind.CLIPBOARD: Trust.CLOUD,
                    DataKind.DESKTOP: Trust.CLOUD,
                    DataKind.SEARCH: Trust.CLOUD,
                }
            ),
        )
    assert problems(error) == [
        "layers.agent.provider: 'homelab' is trust lan, but privacy.max_trust.screenshot is local"
    ]


def test_the_desktop_cap_is_local_unless_the_config_says_otherwise() -> None:
    assert Privacy().max_trust[DataKind.DESKTOP] is Trust.LOCAL


def test_the_vision_layer_is_off_by_default_and_waits_longer_than_the_agent() -> None:
    vision = Settings().vision
    assert (vision.active, vision.timeout_seconds) == (False, VISION_TIMEOUT_SECONDS)
    assert AGENT_TIMEOUT_SECONDS < VISION_TIMEOUT_SECONDS


def test_the_vision_layer_is_held_to_the_screenshot_cap_in_every_profile_and_fallback() -> None:
    with pytest.raises(ConfigError) as error:
        _ = config_from(
            Patch(vision=LayerPatch(provider="homelab", model="v", enabled=False)),
            {
                "heavy": Patch(
                    vision=LayerPatch(provider="ollama", fallback=(Fallback("openrouter", "x"),))
                )
            },
            PROVIDERS,
            Privacy({DataKind.TRANSCRIPT: Trust.CLOUD}),
        )
    assert problems(error) == [
        "layers.vision.provider: 'homelab' is trust lan, but privacy.max_trust.screenshot is local",
        "profiles.heavy.layers.vision.fallback: 'openrouter:x': 'openrouter' is trust cloud,"
        + " but privacy.max_trust.screenshot is local",
    ]


def test_the_vision_layer_sends_the_question_so_the_transcript_cap_holds_it_too() -> None:
    with pytest.raises(ConfigError) as error:
        _ = config_from(
            Patch(vision=LayerPatch(provider="homelab", model="v")),
            {},
            PROVIDERS,
            Privacy({DataKind.SCREENSHOT: Trust.LAN}),
        )
    assert problems(error) == [
        "layers.vision.provider: 'homelab' is trust lan, but privacy.max_trust.transcript is local"
    ]


def test_an_ollama_cloud_model_is_refused_for_the_vision_layer() -> None:
    with pytest.raises(ConfigError) as error:
        _ = config_from(
            Patch(vision=LayerPatch(provider="ollama", model="qwen3-vl:235b-cloud")), {}, PROVIDERS
        )
    assert problems(error) == [
        "layers.vision.model: 'qwen3-vl:235b-cloud' is an Ollama cloud model: it runs on"
        + " ollama.com, not at 'ollama'; cloud models are refused for now (D-071)"
    ]


def test_a_profile_patches_the_vision_layer() -> None:
    config = config_from(
        Patch(vision=LayerPatch(provider="ollama", model="gemma4")),
        {"gaming": Patch(vision=LayerPatch(enabled=False, timeout_seconds=9.0))},
        PROVIDERS,
    )
    gaming = config.profiles["gaming"].apply(config.settings).vision
    assert gaming == LayerSettings("ollama", "gemma4", timeout_seconds=9.0, enabled=False)


def test_the_reader_layer_is_off_by_default() -> None:
    assert not Settings().reader.active
    assert LAYER_DATA["reader"] == (DataKind.DESKTOP,)


def test_the_reader_layer_is_local_only_even_where_the_desktop_cap_allows_the_cloud() -> None:
    with pytest.raises(ConfigError) as error:
        _ = config_from(
            Patch(reader=LayerPatch(provider="homelab", model="r", enabled=False)),
            {"heavy": Patch(reader=LayerPatch(provider="openrouter", model="x"))},
            PROVIDERS,
            Privacy(dict.fromkeys(Privacy().max_trust, Trust.CLOUD)),
        )
    assert problems(error) == [
        "layers.reader.provider: 'homelab' is trust lan;"
        + " the reader reads mail you did not ask to hear: local only (D-196)",
        "profiles.heavy.layers.reader.provider: 'openrouter' is trust cloud;"
        + " the reader reads mail you did not ask to hear: local only (D-196)",
    ]


def test_a_reader_fallback_off_the_machine_is_refused_too() -> None:
    with pytest.raises(ConfigError) as error:
        _ = config_from(
            Patch(
                reader=LayerPatch(
                    provider="ollama",
                    model="gemma4",
                    fallback=(Fallback("ollama", "qwen3:4b"), Fallback("homelab", "q")),
                )
            ),
            {},
            PROVIDERS,
            Privacy({DataKind.DESKTOP: Trust.LAN}),
        )
    assert problems(error) == [
        "layers.reader.fallback: 'homelab:q': 'homelab' is trust lan;"
        + " the reader reads mail you did not ask to hear: local only (D-196)"
    ]


def test_the_reader_layer_is_held_to_the_desktop_cap() -> None:
    with pytest.raises(ConfigError) as error:
        _ = config_from(
            Patch(reader=LayerPatch(provider="homelab", model="r")),
            {},
            PROVIDERS,
            Privacy({DataKind.TRANSCRIPT: Trust.LAN}),
        )
    assert problems(error) == [
        "layers.reader.provider: 'homelab' is trust lan, but privacy.max_trust.desktop is local",
        "layers.reader.provider: 'homelab' is trust lan;"
        + " the reader reads mail you did not ask to hear: local only (D-196)",
    ]


def test_a_profile_can_turn_the_reader_off_and_it_may_share_the_slots_model() -> None:
    config = config_from(
        Patch(slot=LayerPatch("ollama", "gemma4"), reader=LayerPatch("ollama", "gemma4")),
        {"gaming": Patch(reader=LayerPatch(enabled=False))},
        PROVIDERS,
    )
    assert config.settings.reader.active
    reader, slot = config.settings.model_layers["reader"], config.settings.slot
    assert (reader.provider, reader.model) == (slot.provider, slot.model)
    assert (slot.timeout_seconds, reader.timeout_seconds) == (6.0, 3.0)
    gaming = config.profiles["gaming"].apply(config.settings).reader
    assert gaming == LayerSettings("ollama", "gemma4", enabled=False)


def test_a_profile_patches_the_agent_layer_apart_from_the_slot_layer() -> None:
    config = config_from(
        Patch(
            slot=LayerPatch(provider="ollama", model="gemma4"),
            agent=LayerPatch(provider="ollama", model="qwen3.6"),
        ),
        {"gaming": Patch(agent=LayerPatch(enabled=False, timeout_seconds=4.0))},
        PROVIDERS,
    )
    gaming = config.profiles["gaming"].apply(config.settings)
    assert gaming.slot == config.settings.slot
    assert gaming.agent == LayerSettings("ollama", "qwen3.6", timeout_seconds=4.0, enabled=False)


def test_an_agent_layer_problem_is_named_by_its_layer() -> None:
    with pytest.raises(ConfigError) as error:
        _ = config_from(Patch(agent=LayerPatch(provider="ollama")), {}, PROVIDERS)
    assert problems(error) == ["layers.agent.needs both provider and model, or neither"]


def test_the_config_rejects_a_top_level_slot_layer_the_policy_forbids() -> None:
    with pytest.raises(ConfigError) as error:
        _ = config_from(Patch(slot=LayerPatch(provider="homelab", model="m")), {}, PROVIDERS)
    assert problems(error) == [
        "layers.slot.provider: 'homelab' is trust lan, but privacy.max_trust.transcript is local"
    ]


CLAUDE = Provider(
    name="claude",
    kind=ProviderKind.ANTHROPIC,
    base_url="https://api.anthropic.com/v1",
    trust=Trust.CLOUD,
    api_key="secret:provider=anthropic",
)


def test_an_anthropic_provider_is_cloud_with_a_key() -> None:
    """D-118: the Messages API runs at Anthropic, whatever URL fronts it."""
    with pytest.raises(ConfigError) as error:
        _ = Provider(
            name="claude",
            kind=ProviderKind.ANTHROPIC,
            base_url="https://proxy.lan/v1",
            trust=Trust.LAN,
            keep_alive="30m",
        )
    assert problems(error) == [
        "trust: an 'anthropic' provider is 'cloud', not 'lan'",
        "api_key: an 'anthropic' provider needs one",
        "keep_alive: only an 'ollama' provider has one",
    ]


def test_an_anthropic_provider_is_held_to_the_policy_like_any_other() -> None:
    layer = LayerSettings("claude", "claude-haiku-5-5", enabled=False)
    providers = {"claude": CLAUDE}
    assert layer_problems(layer, DataKind.SCREENSHOT, providers, Privacy()) == [
        "provider: 'claude' is trust cloud, but privacy.max_trust.screenshot is local"
    ]
    cloud = Privacy({DataKind.SCREENSHOT: Trust.CLOUD})
    assert layer_problems(layer, DataKind.SCREENSHOT, providers, cloud) == []


def test_num_ctx_is_an_ollama_context_within_bounds() -> None:
    assert Provider(
        name="p",
        kind=ProviderKind.OLLAMA,
        base_url="http://127.0.0.1:11434",
        trust=Trust.LOCAL,
        num_ctx=8192,
    )
    with pytest.raises(ConfigError) as error:
        _ = Provider(
            name="p",
            kind=ProviderKind.OPENAI,
            base_url="https://x.ai",
            trust=Trust.CLOUD,
            num_ctx=8192,
        )
    assert problems(error) == ["num_ctx: only an 'ollama' provider has one"]
    for tokens in (0, 511, 1_048_577):
        with pytest.raises(ConfigError) as error:
            _ = Provider(
                name="p",
                kind=ProviderKind.OLLAMA,
                base_url="http://127.0.0.1:11434",
                trust=Trust.LOCAL,
                num_ctx=tokens,
            )
        assert problems(error) == [f"num_ctx: {tokens} is not between 512 and 1048576 tokens"]
