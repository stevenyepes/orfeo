import pytest

from orfeo.domain.config import Config, LayerPatch, Patch, Settings, config_from, resolve
from orfeo.domain.providers import Fallback, Privacy, Provider, ProviderKind, Trust
from orfeo.domain.residency import canonical, residency, server_units, supervised
from tests.factories import OLLAMA

HOMELAB = Provider(
    name="homelab", kind=ProviderKind.OLLAMA, base_url="http://10.0.0.2:11434", trust=Trust.LAN
)
LLAMA = Provider(
    name="llama", kind=ProviderKind.OPENAI, base_url="http://127.0.0.1:8080/v1", trust=Trust.LOCAL
)
PROVIDERS = {p.name: p for p in (OLLAMA, HOMELAB, LLAMA)}
PRIVACY = Privacy(dict.fromkeys(Privacy().max_trust, Trust.LAN))


@pytest.mark.parametrize(
    ("model", "name"),
    [
        ("gemma4", "gemma4:latest"),
        ("gemma4:latest", "gemma4:latest"),
        ("qwen3:4b", "qwen3:4b"),
        ("hf.co/unsloth/gemma-3:Q4_K_M", "hf.co/unsloth/gemma-3:Q4_K_M"),
        ("registry.local:5000/team/model", "registry.local:5000/team/model:latest"),
    ],
)
def test_a_model_is_named_as_ollama_lists_it(model: str, name: str) -> None:
    assert canonical(model) == name


def test_only_an_ollama_on_this_machine_is_supervised() -> None:
    assert supervised(OLLAMA)
    assert not supervised(HOMELAB)
    assert not supervised(LLAMA)


def config(gaming: Patch | None = None) -> Config:
    every = LayerPatch("ollama", "gemma4")
    return config_from(
        Patch(slot=every, agent=every, text=every),
        {
            "gaming": gaming
            or Patch(
                slot=LayerPatch(enabled=False),
                agent=LayerPatch(enabled=False),
                text=LayerPatch(enabled=False),
            ),
            "heavy": Patch(agent=LayerPatch(model="qwen3:30b")),
        },
        PROVIDERS,
        PRIVACY,
    )


def settings_of(profile: str) -> Settings:
    return resolve(config(), profile).settings


def test_the_default_profile_warms_its_one_model() -> None:
    held = residency(config(), settings_of("default"))
    assert held.warm == {"ollama": frozenset({"gemma4:latest"})}
    assert held.named == {"ollama": frozenset({"gemma4:latest", "qwen3:30b"})}
    assert held.load("ollama", []) == ("gemma4:latest",)
    assert held.load("ollama", ["gemma4:latest"]) == ()


def test_gaming_unloads_every_model_of_orfeo_and_loads_none() -> None:
    held = residency(config(), settings_of("gaming"))
    assert held.warm == {}
    assert held.unload("ollama", ["gemma4:latest", "qwen3:30b"]) == (
        "gemma4:latest",
        "qwen3:30b",
    )
    assert held.load("ollama", []) == ()


def test_a_model_no_profile_names_is_never_unloaded() -> None:
    """The user's own `ollama run llama3` is not Orfeo's to drop."""
    held = residency(config(), settings_of("gaming"))
    assert held.unload("ollama", ["llama3:latest", "gemma4"]) == ("gemma4:latest",)


def test_a_switch_unloads_the_model_the_new_profile_does_not_use() -> None:
    held = residency(config(), settings_of("heavy"))
    assert held.warm == {"ollama": frozenset({"gemma4:latest", "qwen3:30b"})}
    back = residency(config(), settings_of("default"))
    assert back.unload("ollama", ["gemma4:latest", "qwen3:30b"]) == ("qwen3:30b",)


def test_an_active_layers_fallback_is_kept_but_not_warmed() -> None:
    gaming = Patch(
        slot=LayerPatch(fallback=(Fallback("ollama", "qwen3:4b"),)),
        agent=LayerPatch(enabled=False),
        text=LayerPatch(enabled=False),
    )
    held = residency(config(gaming), resolve(config(gaming), "gaming").settings)
    assert held.warm == {"ollama": frozenset({"gemma4:latest"})}
    assert held.unload("ollama", ["qwen3:4b"]) == ()
    assert held.load("ollama", []) == ("gemma4:latest",)


def test_models_on_a_lan_or_openai_provider_are_left_alone() -> None:
    gaming = Patch(
        slot=LayerPatch("homelab", "qwen3:14b"),
        agent=LayerPatch("llama", "qwen3-14b"),
        text=LayerPatch(enabled=False),
    )
    held = residency(config(gaming), resolve(config(gaming), "gaming").settings)
    assert held.warm == {}
    assert set(held.named) == {"ollama"}
    assert held.unload("homelab", ["qwen3:14b"]) == ()


def unit_provider(name: str, port: int) -> Provider:
    return Provider(
        name=name,
        kind=ProviderKind.OPENAI,
        base_url=f"http://127.0.0.1:{port}/v1",
        trust=Trust.LOCAL,
        unit=name,
    )


def unit_config() -> Config:
    units = [
        unit_provider(name, 8081 + i) for i, name in enumerate(("agent", "slot", "eyes", "spare"))
    ]
    return config_from(
        Patch(
            slot=LayerPatch("slot", "qwen3-4b", fallback=(Fallback("ollama", "gemma4"),)),
            agent=LayerPatch("ollama", "gemma4", fallback=(Fallback("agent", "qwen3-14b"),)),
            vision=LayerPatch("eyes", "gemma3"),
        ),
        {
            "gaming": Patch(
                slot=LayerPatch(enabled=False),
                agent=LayerPatch(enabled=False),
                vision=LayerPatch(enabled=False),
            ),
            "small": Patch(agent=LayerPatch(enabled=False), vision=LayerPatch(enabled=False)),
        },
        PROVIDERS | {p.name: p for p in units},
        PRIVACY,
    )


def test_the_units_of_every_active_layers_chain_run_vision_too() -> None:
    cfg = unit_config()
    units = server_units(cfg, resolve(cfg, "default").settings)
    assert units.run == frozenset({"slot", "agent", "eyes"})
    assert units.declared == frozenset({"slot", "agent", "eyes", "spare"})
    assert units.start(["slot"]) == ("agent", "eyes")
    assert units.stop(["slot", "agent", "eyes"]) == ()


def test_a_switch_stops_the_units_no_longer_used_and_only_declared_ones() -> None:
    cfg = unit_config()
    small = server_units(cfg, resolve(cfg, "small").settings)
    assert small.run == frozenset({"slot"})
    assert small.stop(["slot", "agent", "eyes", "spare", "other"]) == ("agent", "eyes", "spare")
    gaming = server_units(cfg, resolve(cfg, "gaming").settings)
    assert gaming.run == frozenset()
    assert gaming.start([]) == ()
    assert gaming.stop(["slot"]) == ("slot",)


def test_the_reader_is_held_like_any_layer_and_once_when_it_shares_the_slots_model() -> None:
    reader = config_from(
        Patch(slot=LayerPatch("ollama", "gemma4"), reader=LayerPatch("ollama", "gemma4")),
        {"quiet": Patch(slot=LayerPatch(enabled=False))},
        PROVIDERS,
        PRIVACY,
    )
    held = residency(reader, reader.settings)
    assert held.warm == {"ollama": frozenset({"gemma4:latest"})}
    assert held.load("ollama", []) == ("gemma4:latest",)
    quiet = residency(reader, resolve(reader, "quiet").settings)
    assert quiet.warm == {"ollama": frozenset({"gemma4:latest"})}
