"""Model providers (v0.2): where a model layer sends its requests, how far that is from
the machine (`Trust`), and the privacy policy that caps it per kind of data."""

import ipaddress
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from urllib.parse import urlsplit

from orfeo.domain.errors import ConfigError

_PROVIDER_NAME = re.compile(r"[a-z][a-z0-9_-]*")
_SECRET_REF = re.compile(r"secret:[\w.-]+=[^,=\s]+(,[\w.-]+=[^,=\s]+)*")
_ENV_REF = re.compile(r"env:[A-Za-z_][A-Za-z0-9_]*")
_KEEP_ALIVE = re.compile(r"-?\d+(\.\d+)?(ms|s|m|h)?")
_UNIT_NAME = re.compile(r"[a-z][a-z0-9_-]{0,31}")


def is_reference(value: str) -> bool:
    """Whether `value` names a secret held elsewhere, `env:VAR` or
    `secret:attribute=value,...` (D-067), rather than being one."""
    return bool(_ENV_REF.fullmatch(value) or _SECRET_REF.fullmatch(value))


def provider_name_problem(name: str) -> str | None:
    if _PROVIDER_NAME.fullmatch(name):
        return None
    return (
        f"{name!r} is not a provider name: lower-case letters, digits, '-' and '_',"
        + " starting with a letter"
    )


class Trust(StrEnum):
    """How far data travels to reach a provider, nearest first."""

    LOCAL = "local"
    LAN = "lan"
    CLOUD = "cloud"

    @property
    def rank(self) -> int:
        return list(Trust).index(self)


class DataKind(StrEnum):
    """What the privacy policy caps, one trust level per kind."""

    AUDIO = "audio"
    SCREENSHOT = "screenshot"
    TRANSCRIPT = "transcript"
    CLIPBOARD = "clipboard"
    DESKTOP = "desktop"
    """What the agent's tools report back (D-116): window titles, what is playing, a
    timer's note."""
    SEARCH = "search"
    """A web lookup's query, sent to the search engine, and what it found, which says
    what was searched for (D-127)."""
    PLUGIN = "plugin"
    """What a plugin's handler is given, the match's slot values (a place, a currency
    pair), and sends on to its own service, as far as its `plugin.toml` says (D-134)."""
    SESSION = "session"
    """A voice session with a coding agent (D-137): every turn's transcript, and
    whatever the agent reads on the machine (logs, files), sent to its model."""


class ProviderKind(StrEnum):
    """The protocol a provider speaks; local or remote is only its URL and trust."""

    OPENAI = "openai"
    """`/chat/completions` with a JSON schema: llama-server, vLLM, OpenRouter, OpenAI."""
    OLLAMA = "ollama"
    """Ollama's own `/api/chat`, which adds `keep_alive` and loading a model on demand."""
    ANTHROPIC = "anthropic"
    """The Claude API's `/messages` (D-118): always `cloud`, always with a key."""


MIN_NUM_CTX = 512
MAX_NUM_CTX = 1_048_576


@dataclass(frozen=True, slots=True, kw_only=True)
class Provider:
    """One `[providers.<name>]` table. `api_key` is a reference (`env:VAR` or
    `secret:attribute=value`), never the key itself: it is resolved into memory only."""

    name: str
    kind: ProviderKind
    base_url: str
    trust: Trust
    api_key: str | None = None
    keep_alive: str | None = None
    """Ollama only: how long the model stays loaded after a request (`"30m"`, `"-1"`)."""
    num_ctx: int | None = None
    """Ollama only: the context, in tokens, every request asks the model to run with.
    None leaves Ollama's own default (4096), which the slot prompt can outgrow."""
    unit: str | None = None
    """The `orfeo-llm@<unit>` systemd user unit that runs this server (D-120): the model
    supervisor starts it while the profile in force uses the provider, and stops it
    when no longer."""

    def __post_init__(self) -> None:
        if problems := self.problems():
            raise ConfigError(problems)

    def problems(self) -> list[str]:
        problems: list[str] = []
        if (problem := provider_name_problem(self.name)) is not None:
            problems.append(problem)
        problems.extend(base_url_problems(self.base_url, self.trust))
        if self.api_key is not None and not is_reference(self.api_key):
            # Never echo the value: a key pasted in by mistake must not reach a log.
            problems.append(
                "api_key: must be a reference, 'env:VAR' or 'secret:attribute=value',"
                + " never the key itself"
            )
        if self.kind is ProviderKind.ANTHROPIC:
            problems.extend(self._anthropic_problems())
        if self.keep_alive is not None:
            if self.kind is not ProviderKind.OLLAMA:
                problems.append("keep_alive: only an 'ollama' provider has one")
            elif not _KEEP_ALIVE.fullmatch(self.keep_alive):
                problems.append(
                    f"keep_alive: {self.keep_alive!r} is not a duration such as '30m' or '-1'"
                )
        if self.num_ctx is not None:
            if self.kind is not ProviderKind.OLLAMA:
                problems.append("num_ctx: only an 'ollama' provider has one")
            elif not MIN_NUM_CTX <= self.num_ctx <= MAX_NUM_CTX:
                problems.append(
                    f"num_ctx: {self.num_ctx} is not between {MIN_NUM_CTX} and"
                    + f" {MAX_NUM_CTX} tokens"
                )
        if self.unit is not None:
            problems.extend(self._unit_problems(self.unit))
        return problems

    def _unit_problems(self, unit: str) -> list[str]:
        problems: list[str] = []
        if not _UNIT_NAME.fullmatch(unit):
            problems.append(
                f"unit: {unit!r} is not a unit name: up to 32 lower-case letters, digits,"
                + " '-' and '_', starting with a letter"
            )
        if self.kind is not ProviderKind.OPENAI:
            problems.append("unit: only an 'openai' provider (llama-server) runs in a unit")
        # The unit runs on this machine; `local` also makes the URL loopback.
        if self.trust is not Trust.LOCAL:
            problems.append("unit: a unit runs on this machine, so trust must be 'local'")
        return problems

    def _anthropic_problems(self) -> list[str]:
        # The Messages API runs on Anthropic's servers whatever the URL in front of it,
        # so a nearer trust would let the privacy policy believe data stays closer.
        problems: list[str] = []
        if self.trust is not Trust.CLOUD:
            problems.append(f"trust: an 'anthropic' provider is 'cloud', not {self.trust.value!r}")
        if self.api_key is None:
            problems.append("api_key: an 'anthropic' provider needs one")
        return problems


_LOOPBACK_NAMES = frozenset({"localhost", "localhost.localdomain"})


def unit_problems(providers: Mapping[str, Provider]) -> list[str]:
    """One provider per unit (D-120): its URL is where the unit's server is waited for."""
    owners: dict[str, list[str]] = {}
    for name, provider in sorted(providers.items()):
        if provider.unit is not None:
            owners.setdefault(provider.unit, []).append(name)
    return [
        f"providers: unit {unit!r} is declared by more than one provider: {', '.join(names)}"
        for unit, names in sorted(owners.items())
        if len(names) > 1
    ]


def base_url_problems(url: str, trust: Trust) -> list[str]:
    """Why `url` cannot be a server's address at `trust`: a provider's, or the search
    engine's (D-127)."""
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        return [f"base_url: {url!r} is not an http or https URL with a host"]
    if parts.username is not None or parts.password is not None:
        return ["base_url: must not hold credentials; use api_key"]
    if parts.query or parts.fragment:
        return ["base_url: must not have a query or fragment"]
    # Only `local` can be checked: whether a host is on the LAN or beyond depends on
    # the network. A `local` provider that is not loopback would send data off the
    # machine while claiming not to, so it fails closed.
    if trust is Trust.LOCAL and not loopback_host(parts.hostname):
        return [f"trust: 'local' needs a loopback host, not {parts.hostname!r}; say 'lan'"]
    return []


def loopback_host(host: str) -> bool:
    if host.casefold() in _LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _all_local() -> Mapping[DataKind, Trust]:
    return dict.fromkeys(DataKind, Trust.LOCAL)


@dataclass(frozen=True, slots=True)
class Privacy:
    """`[privacy] max_trust.<kind>`: the farthest a provider may be for that data.
    Every kind defaults to `local`: data leaves the machine only when the config says
    so, kind by kind."""

    max_trust: Mapping[DataKind, Trust] = field(default_factory=_all_local)

    def allows(self, kind: DataKind, trust: Trust) -> bool:
        return trust.rank <= self.max_trust.get(kind, Trust.LOCAL).rank


DEFAULT_TIMEOUT_SECONDS = 3.0
SLOT_TIMEOUT_SECONDS = 6.0
"""The slot model answers in about 0.7 s once loaded, but Ollama unloads it after five
idle minutes and loads it again in about 3 s: the first utterance after a pause missed
3 s (D-227)."""
AGENT_TIMEOUT_SECONDS = 8.0
"""The agent model writes a sentence or two, not a short JSON choice (D-070)."""
TEXT_TIMEOUT_SECONDS = 6.0
"""The text model writes back what it was given, tidied, translated or rewritten (D-090):
longer than a choice, and a dictation waits for it."""
VISION_TIMEOUT_SECONDS = 20.0
"""The vision model reads a screenshot before it answers (D-111): an image costs more
than a question, and it is loaded on demand, not warmed."""


@dataclass(frozen=True, slots=True)
class Fallback:
    """One entry of a layer's `fallback` list (D-095): another provider and model, tried
    when the ones before it fail."""

    provider: str
    model: str

    def __str__(self) -> str:
        return f"{self.provider}:{self.model}"


def parse_fallback(entry: str) -> Fallback:
    """`"provider:model"`, split at the first colon: a provider name has none, and an
    Ollama model often does (`"homelab:qwen3:14b"`). What is missing is left empty, for
    `LayerSettings` to report."""
    provider, _, model = entry.partition(":")
    return Fallback(provider.strip(), model.strip())


@dataclass(frozen=True, slots=True)
class LayerSettings:
    """`[layers.<layer>]`: which provider and model a model layer uses. A layer with no
    provider is off; `enabled = false` turns a configured one off (a gaming profile).
    `fallback` is tried in order when the provider fails (D-095)."""

    provider: str | None = None
    model: str | None = None
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    enabled: bool = True
    fallback: tuple[Fallback, ...] = ()

    def __post_init__(self) -> None:
        problems: list[str] = []
        if (self.provider is None) != (self.model is None):
            problems.append("needs both provider and model, or neither")
        if self.model is not None and not self.model.strip():
            problems.append("model: must not be empty")
        if not 0 < self.timeout_seconds < math.inf:
            problems.append(
                f"timeout_seconds: must be more than 0, and finite, not {self.timeout_seconds}"
            )
        problems.extend(self._fallback_problems())
        if problems:
            raise ConfigError(problems)

    def _fallback_problems(self) -> list[str]:
        if not self.fallback:
            return []
        if self.provider is None:
            return ["fallback: a layer with no provider has nothing to fall back from"]
        own = Fallback(self.provider, self.model or "")
        problems: list[str] = []
        seen: set[Fallback] = set()
        for entry in self.fallback:
            if not entry.provider or not entry.model:
                problems.append(f"fallback: {str(entry)!r} is not 'provider:model'")
            elif entry == own:
                problems.append(f"fallback: {str(entry)!r} is the layer's own provider and model")
            elif entry in seen:
                problems.append(f"fallback: {str(entry)!r} is listed twice")
            seen.add(entry)
        return problems

    @property
    def chain(self) -> tuple[Fallback, ...]:
        """The provider and model, then each fallback: the order they are tried in."""
        if self.provider is None or self.model is None:
            return ()
        return (Fallback(self.provider, self.model), *self.fallback)

    @property
    def active(self) -> bool:
        return self.enabled and self.provider is not None


def ollama_cloud(provider: Provider, model: str) -> bool:
    """A model Ollama forwards to ollama.com ("gpt-oss:120b-cloud", "x:cloud"): the URL is
    the local server, but the data leaves the machine, whatever the provider's trust."""
    if provider.kind is not ProviderKind.OLLAMA:
        return False
    tag = model.rpartition(":")[2].casefold()
    return tag == "cloud" or tag.endswith("-cloud")


def layer_problems(
    layer: LayerSettings,
    kind: DataKind,
    providers: Mapping[str, Provider],
    privacy: Privacy,
) -> list[str]:
    """Why `layer` cannot send `kind` data where it says: an unknown provider, or one
    the policy does not trust with it (D-011: fail closed, at load). A layer turned off
    is checked too, so a profile cannot hold a violation that one switch would arm."""
    problems: list[str] = []
    for index, entry in enumerate(layer.chain):
        found = _entry_problem(entry, kind, providers, privacy)
        if found is None:
            continue
        field, problem = found
        where = f"{field}: " if index == 0 else f"fallback: {str(entry)!r}: "
        problems.append(where + problem)
    return problems


def local_problems(layer: LayerSettings, providers: Mapping[str, Provider], why: str) -> list[str]:
    """Why `layer` cannot run where it says when it must never leave the machine: every
    entry of its chain, fallbacks too, has to be a `local` provider, whatever
    `[privacy]` allows. An unknown provider is `layer_problems`' to report."""
    problems: list[str] = []
    for index, entry in enumerate(layer.chain):
        provider = providers.get(entry.provider)
        if provider is None or provider.trust is Trust.LOCAL:
            continue
        where = "provider: " if index == 0 else f"fallback: {str(entry)!r}: "
        problems.append(where + f"{provider.name!r} is trust {provider.trust}; {why}")
    return problems


def _entry_problem(
    entry: Fallback, kind: DataKind, providers: Mapping[str, Provider], privacy: Privacy
) -> tuple[str, str] | None:
    """The field at fault and why, for the provider or any fallback alike (D-095): every
    entry of a chain is held to the same policy, so none is a way around it."""
    provider = providers.get(entry.provider)
    if provider is None:
        known = ", ".join(sorted(providers)) or "none"
        return "provider", f"no provider {entry.provider!r} (known: {known})"
    if ollama_cloud(provider, entry.model):
        return (
            "model",
            f"{entry.model!r} is an Ollama cloud model: it runs on ollama.com,"
            + f" not at {provider.name!r}; cloud models are refused for now (D-071)",
        )
    if privacy.allows(kind, provider.trust):
        return None
    cap = privacy.max_trust.get(kind, Trust.LOCAL)
    return (
        "provider",
        f"{provider.name!r} is trust {provider.trust}, but privacy.max_trust.{kind} is {cap}",
    )


def farthest(*trusts: Trust | None) -> Trust | None:
    """How far the text went, over every provider that was sent it; None if none was."""
    known = [trust for trust in trusts if trust is not None]
    return max(known, key=lambda trust: trust.rank) if known else None


BENCH_SECONDS = 60.0
"""How long an entry of a chain that just failed waits at the back of it (D-095): long
enough that a provider that is down costs one utterance a minute, not every one."""
MIN_TRY_SECONDS = 0.5
"""What must be left of a layer's time budget to try the next entry of its chain: less
could not be answered in, only waited out."""


def try_order[T](entries: Sequence[T], benched: Mapping[T, float], now: float) -> list[T]:
    """The order to try a chain's entries in at `now`: those not benched, as written, then
    those benched until later, as written. Benched ones are tried last, never skipped, so
    a chain whose every entry failed a moment ago still tries them all."""
    fresh = [entry for entry in entries if benched.get(entry, now) <= now]
    held = [entry for entry in entries if benched.get(entry, now) > now]
    return fresh + held
