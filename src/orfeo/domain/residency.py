"""Which local models should be loaded (v0.3, D-112): what the model supervisor keeps
in VRAM for the profile in force, and what it lets go of on a switch."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from orfeo.domain.config import Config, Settings, resolve
from orfeo.domain.providers import LayerSettings, Provider, ProviderKind, Trust


def supervised(provider: Provider) -> bool:
    """A provider whose loaded models Orfeo manages: an Ollama server on this machine.
    One on the LAN serves others too, and an OpenAI-compatible server loads its model
    when it starts, so they are left alone."""
    return provider.kind is ProviderKind.OLLAMA and provider.trust is Trust.LOCAL


def canonical(model: str) -> str:
    """The name Ollama lists a model under: with no tag it is `:latest`, so "gemma4"
    and "gemma4:latest" are one model. A colon before the last '/' is a registry's port,
    not a tag."""
    _, _, last = model.rpartition("/")
    return model if ":" in last else f"{model}:latest"


@dataclass(frozen=True, slots=True)
class Residency:
    """Per supervised provider, by name, the models (canonical) to load now, those to
    keep if loaded, and every one the config names anywhere."""

    warm: Mapping[str, frozenset[str]] = field(default_factory=dict[str, frozenset[str]])
    """Each active layer's own model: loaded at start and on a switch."""
    keep: Mapping[str, frozenset[str]] = field(default_factory=dict[str, frozenset[str]])
    """`warm` and the active layers' fallbacks, which load at their first use (D-095)."""
    named: Mapping[str, frozenset[str]] = field(default_factory=dict[str, frozenset[str]])
    """Every model any profile names, on or off, fallbacks too. Only these are ever
    unloaded: a model the user loaded for something else is not Orfeo's to drop."""

    def unload(self, provider: str, loaded: Iterable[str]) -> tuple[str, ...]:
        """What to unload from what `provider` has loaded: Orfeo's, and unused now."""
        named = self.named.get(provider, frozenset())
        keep = self.keep.get(provider, frozenset())
        return tuple(sorted({canonical(m) for m in loaded} & named - keep))

    def load(self, provider: str, loaded: Iterable[str]) -> tuple[str, ...]:
        """What to load into `provider`: the models in use now it does not hold."""
        held = {canonical(m) for m in loaded}
        return tuple(sorted(self.warm.get(provider, frozenset()) - held))


def residency(config: Config, settings: Settings) -> Residency:
    """What to hold for `settings` (the profile in force), over every profile of
    `config`."""
    providers = config.providers
    every = [resolve(config, name).settings for name in config.names]
    active = [layer for layer in settings.model_layers.values() if layer.active]
    named = [layer for each in every for layer in each.model_layers.values()]
    return Residency(
        warm=_by_provider(((layer.provider, layer.model) for layer in active), providers),
        keep=_by_provider(_chains(active), providers),
        named=_by_provider(_chains(named), providers),
    )


def _chains(layers: Iterable[LayerSettings]) -> Iterable[tuple[str | None, str | None]]:
    return ((entry.provider, entry.model) for layer in layers for entry in layer.chain)


def _by_provider(
    entries: Iterable[tuple[str | None, str | None]], providers: Mapping[str, Provider]
) -> dict[str, frozenset[str]]:
    found: dict[str, set[str]] = {}
    for name, model in entries:
        provider = providers.get(name or "")
        if provider is None or model is None or not supervised(provider):
            continue
        found.setdefault(provider.name, set()).add(canonical(model))
    return {name: frozenset(models) for name, models in found.items()}


@dataclass(frozen=True, slots=True)
class ServerUnits:
    """The model servers' systemd units (D-120), by the name a provider gives them
    (`unit = "agent"` runs as `orfeo-llm@agent`): those the profile in force uses, and
    every one a provider declares. Only declared units are ever stopped."""

    run: frozenset[str] = frozenset()
    """Each unit behind a provider in the chain of an active layer, fallbacks too: a
    llama-server loads its model when it starts, so one not running serves nothing."""
    declared: frozenset[str] = frozenset()

    def stop(self, active: Iterable[str]) -> tuple[str, ...]:
        """What to stop of the units running now: declared, and unused now."""
        return tuple(sorted(set(active) & self.declared - self.run))

    def start(self, active: Iterable[str]) -> tuple[str, ...]:
        """What to start: the units in use now that are not running."""
        return tuple(sorted(self.run - set(active)))


def server_units(config: Config, settings: Settings) -> ServerUnits:
    """The units to run for `settings`. The vision layer counts, though Ollama loads its
    model on demand (D-111): a unit has to be running before its first question."""
    layers = [*settings.model_layers.values(), settings.vision]
    used = {entry.provider for layer in layers if layer.active for entry in layer.chain}
    providers = config.providers
    return ServerUnits(
        run=frozenset(
            unit
            for name in used
            if (provider := providers.get(name)) is not None and (unit := provider.unit) is not None
        ),
        declared=frozenset(p.unit for p in providers.values() if p.unit is not None),
    )
