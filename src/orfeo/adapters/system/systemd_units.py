"""The model servers' systemd user units (D-120), over `systemctl --user` argv: no D-Bus
library. Only the model supervisor runs these, never a voice intent."""

from collections.abc import Callable, Sequence

from orfeo.adapters.execution.subprocess_runner import run_captured
from orfeo.application.ports import Failure

type Run = Callable[[Sequence[str], float], str | Failure]

TEMPLATE = "orfeo-llm@"
QUERY_TIMEOUT = 5.0
CHANGE_TIMEOUT = 30.0
"""`start` returns once llama-server is exec'd (`Type=simple`); `stop` waits for it to
exit, which the unit bounds with `TimeoutStopSec`."""
_RUNNING = frozenset({"active", "activating", "reloading"})


def service(unit: str) -> str:
    return f"{TEMPLATE}{unit}.service"


class SystemdUnits:
    def __init__(self, run: Run = run_captured, program: str = "systemctl") -> None:
        self._run: Run = run
        self._program: str = program

    def active(self, unit: str) -> bool | Failure:
        # `show` exits 0 for any unit name, installed or not; `is-active` would fold
        # "not installed" into "inactive".
        argv = (
            self._program,
            "--user",
            "show",
            "--property=LoadState,ActiveState",
            service(unit),
        )
        output = self._run(argv, QUERY_TIMEOUT)
        if isinstance(output, Failure):
            return output
        state: dict[str, str] = {}
        for line in output.splitlines():
            key, _, value = line.partition("=")
            state[key] = value
        match state.get("LoadState"):
            case "loaded":
                return state.get("ActiveState") in _RUNNING
            case "not-found":
                return Failure(f"{service(unit)} is not installed: mise run llm-unit-install")
            case found:
                return Failure(f"{service(unit)}: LoadState={found}")

    def start(self, unit: str) -> Failure | None:
        return self._change("start", unit)

    def stop(self, unit: str) -> Failure | None:
        return self._change("stop", unit)

    def _change(self, verb: str, unit: str) -> Failure | None:
        output = self._run((self._program, "--user", verb, service(unit)), CHANGE_TIMEOUT)
        return output if isinstance(output, Failure) else None
