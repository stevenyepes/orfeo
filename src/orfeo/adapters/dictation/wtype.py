from orfeo.adapters.execution.subprocess_runner import run_with_input
from orfeo.application.ports import Failure
from orfeo.domain.dictation import Key


class Wtype:
    """Types into the focused window through `wtype` (D-053).

    The text goes on stdin (`wtype -`), never in argv: dictation is private, and every
    process can read another's argv.
    """

    def __init__(self, program: str = "wtype", timeout: float = 10.0) -> None:
        self._program: str = program
        self._timeout: float = timeout

    def type(self, text: str) -> Failure | None:
        return run_with_input((self._program, "-"), text.encode(), self._timeout)

    def press(
        self, key: Key, times: int = 1, *, shift: bool = False, exact: bool = False
    ) -> Failure | None:
        del exact  # wtype presses every key as named
        keys = [arg for _ in range(times) for arg in ("-k", key.value)]
        if shift:
            keys = ["-M", "shift", *keys, "-m", "shift"]
        return run_with_input((self._program, *keys), b"", self._timeout)
