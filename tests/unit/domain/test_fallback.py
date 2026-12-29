"""Fallback chains (D-095): how a `fallback` entry is written, and that every entry is
held to the privacy policy like the layer's own provider."""

import pytest

from orfeo.domain.config import LayerPatch, Patch, config_from
from orfeo.domain.errors import ConfigError
from orfeo.domain.providers import (
    DataKind,
    Fallback,
    LayerSettings,
    Privacy,
    Provider,
    ProviderKind,
    Trust,
    farthest,
    layer_problems,
    parse_fallback,
    try_order,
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
)
PROVIDERS = {p.name: p for p in (LOCAL, HOMELAB, CLOUD)}
LAN_TRANSCRIPT = Privacy({DataKind.TRANSCRIPT: Trust.LAN})


def problems(error: pytest.ExceptionInfo[ConfigError]) -> list[str]:
    return list(error.value.problems)


def chain(*entries: str) -> tuple[Fallback, ...]:
    return tuple(parse_fallback(entry) for entry in entries)


@pytest.mark.parametrize(
    ("entry", "parsed"),
    [
        ("homelab:qwen3:14b", Fallback("homelab", "qwen3:14b")),
        (" homelab : gemma4 ", Fallback("homelab", "gemma4")),
        ("homelab", Fallback("homelab", "")),
        (":gemma4", Fallback("", "gemma4")),
    ],
)
def test_a_fallback_is_split_at_its_first_colon(entry: str, parsed: Fallback) -> None:
    assert parse_fallback(entry) == parsed


def test_a_layer_chain_is_its_own_provider_then_each_fallback() -> None:
    layer = LayerSettings("ollama", "gemma4", fallback=chain("homelab:qwen3:14b"))
    assert [str(entry) for entry in layer.chain] == ["ollama:gemma4", "homelab:qwen3:14b"]
    assert LayerSettings().chain == ()


def test_every_badly_written_fallback_is_reported() -> None:
    with pytest.raises(ConfigError) as error:
        _ = LayerSettings(
            "ollama",
            "gemma4",
            fallback=chain("homelab", ":m", "ollama:gemma4", "homelab:x", "homelab:x"),
        )
    assert problems(error) == [
        "fallback: 'homelab:' is not 'provider:model'",
        "fallback: ':m' is not 'provider:model'",
        "fallback: 'ollama:gemma4' is the layer's own provider and model",
        "fallback: 'homelab:x' is listed twice",
    ]


def test_a_fallback_needs_a_provider_to_fall_back_from() -> None:
    with pytest.raises(ConfigError) as error:
        _ = LayerSettings(fallback=chain("homelab:x"))
    assert problems(error) == ["fallback: a layer with no provider has nothing to fall back from"]


def test_every_fallback_is_held_to_the_policy_like_the_provider_even_when_off() -> None:
    layer = LayerSettings(
        "ollama",
        "gemma4",
        enabled=False,
        fallback=chain("homelab:qwen3:14b", "openrouter:x", "homelab:gpt-oss:120b-cloud", "gone:m"),
    )
    assert layer_problems(layer, DataKind.TRANSCRIPT, PROVIDERS, LAN_TRANSCRIPT) == [
        "fallback: 'openrouter:x': 'openrouter' is trust cloud,"
        + " but privacy.max_trust.transcript is lan",
        "fallback: 'homelab:gpt-oss:120b-cloud': 'gpt-oss:120b-cloud' is an Ollama cloud"
        + " model: it runs on ollama.com, not at 'homelab'; cloud models are refused for now"
        + " (D-071)",
        "fallback: 'gone:m': no provider 'gone' (known: homelab, ollama, openrouter)",
    ]


def test_a_fallback_the_policy_allows_is_no_problem() -> None:
    layer = LayerSettings("ollama", "gemma4", fallback=chain("homelab:qwen3:14b"))
    assert layer_problems(layer, DataKind.TRANSCRIPT, PROVIDERS, LAN_TRANSCRIPT) == []
    assert layer_problems(layer, DataKind.TRANSCRIPT, PROVIDERS, Privacy()) == [
        "fallback: 'homelab:qwen3:14b': 'homelab' is trust lan,"
        + " but privacy.max_trust.transcript is local"
    ]


def test_the_config_holds_a_text_fallback_to_the_clipboard_cap_too() -> None:
    with pytest.raises(ConfigError) as error:
        _ = config_from(
            Patch(text=LayerPatch(provider="ollama", model="gemma4")),
            {"heavy": Patch(text=LayerPatch(fallback=chain("homelab:qwen3:14b")))},
            PROVIDERS,
            LAN_TRANSCRIPT,
        )
    assert problems(error) == [
        "profiles.heavy.layers.text.fallback: 'homelab:qwen3:14b': 'homelab' is trust lan,"
        + " but privacy.max_trust.clipboard is local"
    ]


def test_a_profile_replaces_the_whole_fallback_list() -> None:
    config = config_from(
        Patch(slot=LayerPatch(provider="ollama", model="gemma4", fallback=chain("homelab:a"))),
        {
            "heavy": Patch(slot=LayerPatch(fallback=chain("homelab:b", "ollama:c"))),
            "offline": Patch(slot=LayerPatch(fallback=())),
            "gaming": Patch(slot=LayerPatch(enabled=False)),
        },
        PROVIDERS,
        LAN_TRANSCRIPT,
    )
    fallbacks = {
        name: [str(entry) for entry in patch.apply(config.settings).slot.fallback]
        for name, patch in config.profiles.items()
    }
    assert fallbacks == {
        "heavy": ["homelab:b", "ollama:c"],
        "offline": [],
        "gaming": ["homelab:a"],
    }


def test_entries_are_tried_fresh_first_then_benched_ones_as_written() -> None:
    entries = ["a", "b", "c"]
    assert try_order(entries, {}, 10.0) == ["a", "b", "c"]
    assert try_order(entries, {"a": 70.0}, 10.0) == ["b", "c", "a"]
    assert try_order(entries, {"a": 70.0, "c": 15.0}, 10.0) == ["b", "a", "c"]
    assert try_order(entries, {"a": 10.0}, 10.0) == ["a", "b", "c"]
    assert try_order(entries, dict.fromkeys(entries, 70.0), 10.0) == ["a", "b", "c"]


def test_farthest_is_the_least_trusted_provider_the_text_reached() -> None:
    assert farthest() is None
    assert farthest(None, Trust.LOCAL) is Trust.LOCAL
    assert farthest(Trust.LAN, None, Trust.LOCAL) is Trust.LAN
    assert farthest(Trust.CLOUD, Trust.LAN) is Trust.CLOUD
