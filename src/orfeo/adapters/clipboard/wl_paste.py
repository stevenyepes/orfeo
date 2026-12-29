from orfeo.adapters.execution.subprocess_runner import run_captured, run_captured_bytes
from orfeo.application.ports import Failure
from orfeo.domain.clipboard import Copied, CopiedText, Held, text_type


class WlPasteText:
    """The clipboard's text through `wl-paste` (D-079), only ever read as plain text;
    with `primary`, the primary selection's (D-111)."""

    def __init__(
        self, program: str = "wl-paste", timeout: float = 2.0, *, primary: bool = False
    ) -> None:
        self._program: str = program
        self._timeout: float = timeout
        self._which: tuple[str, ...] = ("--primary",) if primary else ()

    def read(self) -> Copied | Failure:
        types = run_captured((self._program, *self._which, "--list-types"), self._timeout)
        if isinstance(types, Failure):
            return Held.EMPTY if self._empty(types) else types
        mime_type = text_type(types.splitlines())
        if isinstance(mime_type, Held):
            return mime_type
        data = run_captured_bytes(
            (self._program, *self._which, "--no-newline", "--type", mime_type), self._timeout
        )
        if isinstance(data, Failure):
            return Held.EMPTY if self._empty(data) else data
        return CopiedText(data.decode(errors="replace"))

    def _empty(self, failure: Failure) -> bool:
        """wl-paste exits 1 when the clipboard is empty (or was emptied meanwhile)."""
        return failure.message.startswith(f"{self._program}: exit status 1")
