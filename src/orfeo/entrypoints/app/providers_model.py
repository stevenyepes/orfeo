"""The providers page's logic, without a widget (D-213): where each provider is used,
a new provider as the daemon takes it, and in which layers the privacy policy lets it
serve, read from the daemon's own checks."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from orfeo.adapters.ipc.protocol import Json
from orfeo.entrypoints.app.settings_model import (
    DEFAULT_PROFILE,
    LAYERS,
    Draft,
    Origin,
    Shown,
    Snapshot,
    fallback_entries,
    shown,
)
from orfeo.entrypoints.app.strings import Strings

KINDS = ("ollama", "openai", "anthropic")
TRUSTS = ("local", "lan", "cloud")
DEFAULT_URLS: Mapping[str, str] = {
    "ollama": "http://127.0.0.1:11434",
    "openai": "http://127.0.0.1:8080/v1",
    "anthropic": "https://api.anthropic.com/v1",
}
"""What the URL field starts with for each kind: a local server's usual port, or
Anthropic's own API."""
PROBE_MODEL = "probe"
"""The model a layer is given to ask the daemon whether the provider may serve it,
when the provider listed none."""


@dataclass(frozen=True, slots=True)
class Use:
    profile: str
    layer: str
    fallback: bool


def uses(snapshot: Snapshot, draft: Draft, name: str) -> list[Use]:
    """Every layer that names the provider, first or as a fallback: the base's, then a
    profile's only where the profile sets it itself, not where it inherits the base."""
    found: list[Use] = []
    for profile in snapshot.profiles:
        for layer in LAYERS:
            provider = shown(snapshot, draft, profile, layer, "provider")
            if provider.value == name and _own(provider, profile):
                found.append(Use(profile, layer, fallback=False))
            chain = shown(snapshot, draft, profile, layer, "fallback")
            named = any(entry.partition(":")[0] == name for entry in fallback_entries(chain.value))
            if named and _own(chain, profile):
                found.append(Use(profile, layer, fallback=True))
    return found


def _own(item: Shown, profile: str) -> bool:
    return profile == DEFAULT_PROFILE or item.origin is not Origin.INHERITED


def uses_text(found: Sequence[Use], strings: Strings) -> str:
    if not found:
        return strings.get("providers.unused")
    where = ", ".join(
        strings.get(
            "providers.use_fallback" if use.fallback else "providers.use",
            layer=strings.get(f"layer.{use.layer}"),
            profile=use.profile,
        )
        for use in found
    )
    return strings.get("providers.used", where=where)


def forced_trust(kind: str, trust: str) -> str:
    """Anthropic's API is on the internet whatever the form says."""
    return "cloud" if kind == "anthropic" else trust


@dataclass(frozen=True, slots=True)
class NewProvider:
    """A provider described in the app; `reference` is its key's, once the key is in
    the keyring. The key itself is never held here."""

    kind: str
    name: str
    base_url: str
    trust: str
    reference: str | None = None

    def candidate(self) -> dict[str, Json]:
        """As `provider_models` tests it before it is written."""
        found: dict[str, Json] = {
            "kind": self.kind,
            "base_url": self.base_url.strip(),
            "trust": forced_trust(self.kind, self.trust),
        }
        if self.reference is not None:
            found["api_key"] = self.reference
        return found

    def path(self) -> str:
        return f"providers.{self.name.strip()}"

    def edit(self) -> list[Json]:
        """The `config_set` that writes it."""
        return [{"op": "set", "path": self.path(), "value": self.candidate()}]


def layer_probe(provider: NewProvider, layer: str, model: str) -> list[Json]:
    """The provider written and the base layer pointed at it: checked, never written,
    to hear from the daemon whether its privacy policy lets the provider serve there."""
    return [
        *provider.edit(),
        {"op": "set", "path": f"layers.{layer}.provider", "value": provider.name.strip()},
        {"op": "set", "path": f"layers.{layer}.model", "value": model},
    ]


@dataclass(frozen=True, slots=True)
class Allowance:
    allowed: tuple[str, ...]
    refused: Mapping[str, tuple[str, ...]]
    """Each layer it may not serve, with the problems the daemon gave."""


def allowance(baseline: Sequence[str], probes: Mapping[str, Sequence[str]]) -> Allowance:
    """Which layers the provider may serve: a layer whose probe brings no problem the
    provider alone did not already have. `probes` are each layer's problems."""
    known = set(baseline)
    allowed: list[str] = []
    refused: dict[str, tuple[str, ...]] = {}
    for layer in LAYERS:
        if layer not in probes:
            continue
        new = tuple(problem for problem in probes[layer] if problem not in known)
        if new:
            refused[layer] = new
        else:
            allowed.append(layer)
    return Allowance(tuple(allowed), refused)


def allowance_text(found: Allowance, strings: Strings) -> list[str]:
    def names(layers: Sequence[str]) -> str:
        return ", ".join(strings.get(f"layer.{layer}") for layer in layers) or strings.get(
            "providers.test.nowhere"
        )

    lines = [strings.get("providers.test.allowed", layers=names(found.allowed))]
    if found.refused:
        lines.append(strings.get("providers.test.refused", layers=names(list(found.refused))))
    return lines
