import pytest

from orfeo.application.ports import Failure, ModelServer, Unreachable
from orfeo.application.supervisor import ModelSupervisor, Swap, UnitControl
from orfeo.domain.config import Config, Effective, LayerPatch, Patch, config_from, resolve
from orfeo.domain.providers import Provider, ProviderKind, Trust
from tests.factories import OLLAMA

LLAMA = Provider(
    name="llama", kind=ProviderKind.OPENAI, base_url="http://127.0.0.1:8080/v1", trust=Trust.LOCAL
)
OFF = LayerPatch(enabled=False)


class ScriptedServer:
    """Lists `held`; answers only the loads and unloads it was given results for, and
    any other call fails the test. Each call is kept, in order."""

    def __init__(
        self,
        held: frozenset[str] | Failure,
        *,
        loads: dict[str, Failure | None] | None = None,
        unloads: dict[str, Failure | None] | None = None,
    ) -> None:
        self._held: frozenset[str] | Failure = held
        self._loads: dict[str, Failure | None] = loads or {}
        self._unloads: dict[str, Failure | None] = unloads or {}
        self.calls: list[str] = []

    def loaded(self) -> frozenset[str] | Failure:
        self.calls.append("ps")
        return self._held

    def load(self, model: str) -> Failure | None:
        if model not in self._loads:
            pytest.fail(f"unexpected load of {model}")
        self.calls.append(f"load {model}")
        return self._loads[model]

    def unload(self, model: str) -> Failure | None:
        if model not in self._unloads:
            pytest.fail(f"unexpected unload of {model}")
        self.calls.append(f"unload {model}")
        return self._unloads[model]


def config() -> Config:
    every = LayerPatch("ollama", "gemma4")
    return config_from(
        Patch(slot=every, agent=every, text=every),
        {
            "gaming": Patch(slot=OFF, agent=OFF, text=OFF),
            "heavy": Patch(agent=LayerPatch(model="qwen3:30b")),
            "remote": Patch(slot=LayerPatch("llama", "qwen3-4b"), agent=OFF, text=OFF),
        },
        {"ollama": OLLAMA, "llama": LLAMA},
    )


def supervisor(profile: str, servers: dict[str, ModelServer | Failure]) -> ModelSupervisor:
    cfg = config()

    def server(provider: Provider) -> ModelServer | Failure:
        if provider.name not in servers:
            pytest.fail(f"unexpected server for {provider.name}")
        return servers[provider.name]

    def effective() -> Effective:
        return resolve(cfg, profile)

    return ModelSupervisor(lambda: cfg, effective, server)


def test_gaming_unloads_what_orfeo_loaded_and_loads_nothing() -> None:
    ollama = ScriptedServer(
        frozenset({"gemma4:latest", "llama3:latest"}), unloads={"gemma4:latest": None}
    )
    swap = supervisor("gaming", {"ollama": ollama}).swap()
    assert swap == Swap(unloaded=("ollama:gemma4:latest",))
    assert ollama.calls == ["ps", "unload gemma4:latest"]


def test_a_switch_unloads_before_it_loads() -> None:
    ollama = ScriptedServer(
        frozenset({"qwen3:30b"}), unloads={"qwen3:30b": None}, loads={"gemma4:latest": None}
    )
    swap = supervisor("default", {"ollama": ollama}).swap()
    assert swap == Swap(unloaded=("ollama:qwen3:30b",), loaded=("ollama:gemma4:latest",))
    assert ollama.calls == ["ps", "unload qwen3:30b", "load gemma4:latest"]
    assert swap.changed


def test_what_is_loaded_already_is_left_as_it_is() -> None:
    ollama = ScriptedServer(frozenset({"gemma4:latest"}))
    swap = supervisor("default", {"ollama": ollama}).swap()
    assert swap == Swap()
    assert not swap.changed
    assert ollama.calls == ["ps"]


def test_an_openai_compatible_provider_is_never_asked() -> None:
    """Only `ollama` is in `servers`: building one for `llama` fails the test."""
    ollama = ScriptedServer(frozenset({"gemma4:latest"}), unloads={"gemma4:latest": None})
    assert supervisor("remote", {"ollama": ollama}).swap() == Swap(
        unloaded=("ollama:gemma4:latest",)
    )


def test_a_server_that_cannot_list_is_reported_and_left_alone() -> None:
    ollama = ScriptedServer(Failure("ollama: ConnectError at http://127.0.0.1:11434/api/ps"))
    swap = supervisor("default", {"ollama": ollama}).swap()
    assert swap == Swap(problems=("ollama: ollama: ConnectError at http://127.0.0.1:11434/api/ps",))


def test_a_server_not_reached_is_named_to_be_tried_again() -> None:
    ollama = ScriptedServer(Unreachable("ollama: ConnectError at http://127.0.0.1:11434/api/ps"))
    swap = supervisor("default", {"ollama": ollama}).swap()
    assert swap == Swap(
        problems=("ollama: ollama: ConnectError at http://127.0.0.1:11434/api/ps",),
        unreachable=("ollama",),
    )


def test_a_server_lost_while_loading_is_named_to_be_tried_again() -> None:
    lost = Unreachable("ollama: ConnectError at http://127.0.0.1:11434/api/generate")
    ollama = ScriptedServer(frozenset(), loads={"gemma4:latest": lost})
    swap = supervisor("default", {"ollama": ollama}).swap()
    assert swap.unreachable == ("ollama",)


def test_a_server_that_answered_with_an_error_is_not_tried_again() -> None:
    ollama = ScriptedServer(frozenset(), loads={"gemma4:latest": Failure("HTTP 404: not found")})
    swap = supervisor("default", {"ollama": ollama}).swap()
    assert swap == Swap(problems=("ollama:gemma4:latest: HTTP 404: not found",))


def test_a_pass_on_some_providers_leaves_the_others_alone() -> None:
    """Building a server for `ollama` fails the test: none is given."""
    assert supervisor("default", {}).swap(frozenset({"elsewhere"})) == Swap()


def test_a_failed_load_or_unload_is_reported_and_the_rest_go_on() -> None:
    ollama = ScriptedServer(
        frozenset({"qwen3:30b"}),
        unloads={"qwen3:30b": Failure("HTTP 500")},
        loads={"gemma4:latest": None},
    )
    swap = supervisor("default", {"ollama": ollama}).swap()
    assert swap == Swap(loaded=("ollama:gemma4:latest",), problems=("ollama:qwen3:30b: HTTP 500",))


def test_a_server_that_cannot_be_built_is_tried_again_next_time() -> None:
    attempts: list[Failure | ScriptedServer] = [
        Failure("no key"),
        ScriptedServer(frozenset({"gemma4:latest"})),
    ]
    cfg = config()

    def server(_provider: Provider) -> ModelServer | Failure:
        return attempts.pop(0)

    chief = ModelSupervisor(lambda: cfg, lambda: resolve(cfg, "default"), server)
    assert chief.swap() == Swap(problems=("ollama: no key",))
    assert chief.swap() == Swap()
    assert attempts == []
    assert chief.swap() == Swap()


def test_the_settings_are_read_at_each_pass() -> None:
    cfg = config()
    profile = ["default"]
    ollama = ScriptedServer(frozenset({"gemma4:latest"}), unloads={"gemma4:latest": None})
    chief = ModelSupervisor(lambda: cfg, lambda: resolve(cfg, profile[0]), lambda _: ollama)
    assert chief.swap() == Swap()
    profile[0] = "gaming"
    assert chief.swap() == Swap(unloaded=("ollama:gemma4:latest",))


class ScriptedUnits:
    """Answers only for the units it was given states, starts and stops for; any other
    call fails the test. Each call is kept, in order."""

    def __init__(
        self,
        states: dict[str, bool | Failure],
        *,
        starts: dict[str, Failure | None] | None = None,
        stops: dict[str, Failure | None] | None = None,
    ) -> None:
        self._states: dict[str, bool | Failure] = states
        self._starts: dict[str, Failure | None] = starts or {}
        self._stops: dict[str, Failure | None] = stops or {}
        self.calls: list[str] = []

    def active(self, unit: str) -> bool | Failure:
        if unit not in self._states:
            pytest.fail(f"unexpected state of {unit}")
        self.calls.append(f"active {unit}")
        return self._states[unit]

    def start(self, unit: str) -> Failure | None:
        if unit not in self._starts:
            pytest.fail(f"unexpected start of {unit}")
        self.calls.append(f"start {unit}")
        return self._starts[unit]

    def stop(self, unit: str) -> Failure | None:
        if unit not in self._stops:
            pytest.fail(f"unexpected stop of {unit}")
        self.calls.append(f"stop {unit}")
        return self._stops[unit]


class ScriptedHealth:
    """Gives each provider's answers in order; one more check than scripted fails."""

    def __init__(self, answers: dict[str, list[Failure | None]] | None = None) -> None:
        self._answers: dict[str, list[Failure | None]] = answers or {}
        self.checks: list[str] = []

    def ready(self, provider: Provider) -> Failure | None:
        answers = self._answers.get(provider.name)
        if not answers:
            pytest.fail(f"unexpected health check of {provider.name}")
        self.checks.append(provider.name)
        return answers.pop(0)


class FakeTime:
    def __init__(self) -> None:
        self.now: float = 100.0
        self.slept: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def unit_llama(name: str, port: int) -> Provider:
    return Provider(
        name=name,
        kind=ProviderKind.OPENAI,
        base_url=f"http://127.0.0.1:{port}/v1",
        trust=Trust.LOCAL,
        unit=name,
    )


def unit_config() -> Config:
    return config_from(
        Patch(
            slot=LayerPatch("slot", "qwen3-4b"),
            agent=LayerPatch("agent", "qwen3-14b"),
            text=LayerPatch("ollama", "gemma4"),
        ),
        {
            "gaming": Patch(slot=OFF, agent=OFF, text=OFF),
            "small": Patch(agent=OFF),
        },
        {"ollama": OLLAMA, "slot": unit_llama("slot", 8081), "agent": unit_llama("agent", 8082)},
    )


def unit_supervisor(
    profile: str,
    units: ScriptedUnits,
    health: ScriptedHealth,
    time: FakeTime,
    ollama: ScriptedServer,
) -> ModelSupervisor:
    cfg = unit_config()

    def server(provider: Provider) -> ModelServer | Failure:
        if provider.name != "ollama":
            pytest.fail(f"unexpected server for {provider.name}")
        return ollama

    control = UnitControl(units, health, time.monotonic, time.sleep, ready_seconds=10.0)
    return ModelSupervisor(lambda: cfg, lambda: resolve(cfg, profile), server, control)


def test_the_units_in_use_are_started_and_waited_for() -> None:
    units = ScriptedUnits({"agent": False, "slot": True}, starts={"agent": None})
    health = ScriptedHealth({"agent": [Failure("HTTP 503: loading"), Failure("HTTP 503"), None]})
    time = FakeTime()
    ollama = ScriptedServer(frozenset({"gemma4:latest"}))
    swap = unit_supervisor("default", units, health, time, ollama).swap()
    assert swap == Swap(started=("orfeo-llm@agent",))
    assert swap.changed
    assert units.calls == ["active agent", "active slot", "start agent"]
    assert health.checks == ["agent", "agent", "agent"]
    assert time.slept == [0.5, 0.5]


def test_a_switch_stops_units_before_ollama_loads() -> None:
    units = ScriptedUnits({"agent": True, "slot": True}, stops={"agent": None})
    ollama = ScriptedServer(frozenset(), loads={"gemma4:latest": None})
    units.calls = ollama.calls
    swap = unit_supervisor("small", units, ScriptedHealth(), FakeTime(), ollama).swap()
    assert swap == Swap(loaded=("ollama:gemma4:latest",), stopped=("orfeo-llm@agent",))
    assert units.calls == [
        "active agent",
        "active slot",
        "stop agent",
        "ps",
        "load gemma4:latest",
    ]


def test_gaming_stops_every_unit_and_starts_none() -> None:
    units = ScriptedUnits({"agent": True, "slot": False}, stops={"agent": None})
    ollama = ScriptedServer(frozenset({"gemma4:latest"}), unloads={"gemma4:latest": None})
    swap = unit_supervisor("gaming", units, ScriptedHealth(), FakeTime(), ollama).swap()
    assert swap == Swap(unloaded=("ollama:gemma4:latest",), stopped=("orfeo-llm@agent",))


def test_a_unit_not_ready_in_time_is_reported() -> None:
    units = ScriptedUnits({"agent": True, "slot": False}, starts={"slot": None})
    health = ScriptedHealth({"slot": [Failure("ConnectError")] * 21})
    time = FakeTime()
    ollama = ScriptedServer(frozenset({"gemma4:latest"}))
    swap = unit_supervisor("default", units, health, time, ollama).swap()
    assert swap == Swap(
        problems=("orfeo-llm@slot: started, but not ready within 10s: ConnectError",)
    )
    assert time.now == 110.0


def test_a_unit_that_cannot_start_or_whose_state_is_unknown_is_reported() -> None:
    """A unit whose state is not known is neither started nor stopped."""
    units = ScriptedUnits(
        {"agent": Failure("not installed"), "slot": False},
        starts={"slot": Failure("systemctl: exit status 1: bad env file")},
    )
    ollama = ScriptedServer(frozenset({"gemma4:latest"}))
    swap = unit_supervisor("default", units, ScriptedHealth(), FakeTime(), ollama).swap()
    assert swap == Swap(
        problems=(
            "orfeo-llm@agent: not installed",
            "orfeo-llm@slot: systemctl: exit status 1: bad env file",
        )
    )


def test_a_pass_on_some_providers_touches_no_unit() -> None:
    """A unit that failed to start is not started again by a retry of a server."""
    units = ScriptedUnits({})
    ollama = ScriptedServer(frozenset(), loads={"gemma4:latest": None})
    chief = unit_supervisor("default", units, ScriptedHealth(), FakeTime(), ollama)
    assert chief.swap(frozenset({"ollama"})) == Swap(loaded=("ollama:gemma4:latest",))
    assert units.calls == []


def test_without_unit_control_no_unit_is_touched() -> None:
    cfg = unit_config()
    ollama = ScriptedServer(frozenset({"gemma4:latest"}))
    chief = ModelSupervisor(lambda: cfg, lambda: resolve(cfg, "default"), lambda _: ollama)
    assert chief.swap() == Swap()
