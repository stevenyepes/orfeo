"""The model supervisor (v0.3, D-112): the local models the profile in force uses are
loaded, and those it no longer uses are let go of, so a gaming profile frees the VRAM.
llama-server runs as a systemd unit per model, started and stopped the same way (D-120)."""

import threading
from collections.abc import Callable
from dataclasses import dataclass

from orfeo.application.ports import (
    Failure,
    ModelServer,
    ServerHealth,
    ServerUnitManager,
    Unreachable,
)
from orfeo.domain.config import Config, Effective
from orfeo.domain.providers import Provider
from orfeo.domain.residency import Residency, ServerUnits, residency, server_units, supervised

type ServerFactory = Callable[[Provider], ModelServer | Failure]

READY_SECONDS = 90.0
"""How long a started llama-server has to load its model and answer `/health`."""
POLL_SECONDS = 0.5


@dataclass(frozen=True, slots=True)
class UnitControl:
    """What the supervisor needs to run llama-server units (D-120): systemctl, the
    servers' `/health`, and a clock to bound the wait for it."""

    units: ServerUnitManager
    health: ServerHealth
    monotonic: Callable[[], float]
    sleep: Callable[[float], None]
    ready_seconds: float = READY_SECONDS
    poll_seconds: float = POLL_SECONDS


def unit_label(unit: str) -> str:
    return f"orfeo-llm@{unit}"


@dataclass(frozen=True, slots=True)
class Swap:
    """What one pass did, each model as `provider:model`, and what went wrong."""

    unloaded: tuple[str, ...] = ()
    loaded: tuple[str, ...] = ()
    problems: tuple[str, ...] = ()
    stopped: tuple[str, ...] = ()
    """Units, as `orfeo-llm@<unit>` (D-120)."""
    started: tuple[str, ...] = ()
    unreachable: tuple[str, ...] = ()
    """The providers whose server could not be reached at all (D-191): what was due
    there is still to do, and `swap` on them alone does it once they answer."""

    @property
    def changed(self) -> bool:
        return bool(self.unloaded or self.loaded or self.stopped or self.started)


class ModelSupervisor:
    """Makes each supervised server hold what the settings in force use: unloads first,
    then loads (`replace`, never `overlap`: the VRAM of a model going is what the one
    coming may need). Reads the settings when called, so the last of several quick
    switches wins; one pass at a time. A pass on `only` some providers leaves the rest
    and every unit alone: it is the retry of a server that was not reached (D-191), and
    a unit that failed to start would fail again.

    Thread-safe: the daemon calls it from a worker thread."""

    def __init__(
        self,
        config: Callable[[], Config],
        effective: Callable[[], Effective],
        servers: ServerFactory,
        units: UnitControl | None = None,
    ) -> None:
        self._config: Callable[[], Config] = config
        self._effective: Callable[[], Effective] = effective
        self._servers: ServerFactory = servers
        self._units: UnitControl | None = units
        self._built: dict[Provider, ModelServer] = {}
        self._lock: threading.Lock = threading.Lock()

    def swap(self, only: frozenset[str] | None = None) -> Swap:
        with self._lock:
            config, effective = self._config(), self._effective()
            wanted = residency(config, effective.settings)
            unloaded: list[str] = []
            loaded: list[str] = []
            problems: list[str] = []
            stopped: list[str] = []
            started: list[str] = []
            unreachable: list[str] = []
            control = None if only is not None else self._units
            plan = server_units(config, effective.settings)
            active, unknown = _states(control, plan, problems)
            if control is not None:
                for unit in plan.stop(active):
                    _done(control.units.stop(unit), unit_label(unit), stopped, problems)
            for name, provider in sorted(config.providers.items()):
                if not supervised(provider):
                    continue
                if name not in wanted.named or (only is not None and name not in only):
                    continue
                server = self._server(provider)
                if isinstance(server, Failure):
                    problems.append(f"{name}: {server}")
                    continue
                if not _hold(server, name, wanted, (unloaded, loaded, problems)):
                    unreachable.append(name)
            owners = {p.unit: p for p in config.providers.values() if p.unit is not None}
            if control is not None:
                for unit in plan.start(active | unknown):
                    failure = _start(control, unit, owners[unit])
                    _done(failure, unit_label(unit), started, problems)
            return Swap(
                tuple(unloaded),
                tuple(loaded),
                tuple(problems),
                tuple(stopped),
                tuple(started),
                tuple(unreachable),
            )

    def _server(self, provider: Provider) -> ModelServer | Failure:
        """Built at its first use and kept; a failure (a key not resolved) is tried again."""
        if (built := self._built.get(provider)) is not None:
            return built
        server = self._servers(provider)
        if not isinstance(server, Failure):
            self._built[provider] = server
        return server


def _hold(
    server: ModelServer,
    name: str,
    wanted: Residency,
    into: tuple[list[str], list[str], list[str]],
) -> bool:
    """Make `server` hold what `wanted` names for it, unloading first, each model into
    `into` (unloaded, loaded, problems); False when the server could not be reached."""
    unloaded, loaded, problems = into
    held = server.loaded()
    if isinstance(held, Failure):
        # Down, or not Ollama: the layers' own warm-up says so too.
        problems.append(f"{name}: {held}")
        return not isinstance(held, Unreachable)
    failures: list[Failure | None] = []
    for model in wanted.unload(name, held):
        failures.append(failure := server.unload(model))
        _done(failure, f"{name}:{model}", unloaded, problems)
    for model in wanted.load(name, held):
        failures.append(failure := server.load(model))
        _done(failure, f"{name}:{model}", loaded, problems)
    return not any(isinstance(failure, Unreachable) for failure in failures)


def _done(failure: Failure | None, what: str, done: list[str], problems: list[str]) -> None:
    if failure is None:
        done.append(what)
    else:
        problems.append(f"{what}: {failure}")


def _states(
    control: UnitControl | None, plan: ServerUnits, problems: list[str]
) -> tuple[frozenset[str], frozenset[str]]:
    """The declared units running now, and those whose state is not known: those are
    neither started nor stopped, since systemctl would fail on them the same way."""
    active: set[str] = set()
    unknown: set[str] = set()
    if control is None:
        return frozenset(), frozenset()
    for unit in sorted(plan.declared):
        state = control.units.active(unit)
        if isinstance(state, Failure):
            problems.append(f"{unit_label(unit)}: {state}")
            unknown.add(unit)
        elif state:
            active.add(unit)
    return frozenset(active), frozenset(unknown)


def _start(control: UnitControl, unit: str, provider: Provider) -> Failure | None:
    """Start `unit` and wait, bounded, until its server answers: the layers' warm-up
    comes next, and a server still loading its model would fail it."""
    if (failure := control.units.start(unit)) is not None:
        return failure
    deadline = control.monotonic() + control.ready_seconds
    while (failure := control.health.ready(provider)) is not None:
        if control.monotonic() >= deadline:
            return Failure(f"started, but not ready within {control.ready_seconds:g}s: {failure}")
        control.sleep(control.poll_seconds)
    return None
