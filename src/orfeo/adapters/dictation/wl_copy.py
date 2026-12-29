import re

from orfeo.adapters.execution.subprocess_runner import (
    run_captured,
    run_captured_bytes,
    run_with_input,
)
from orfeo.application.ports import ClipboardContents, Failure
from orfeo.domain.clipboard import marks_secret


class WlCopy:
    """The Wayland clipboard through `wl-copy`, which reads the text from stdin (D-053).

    `sensitive` marks each copy with `--sensitive`, which also offers
    `x-kde-passwordManagerHint`: cliphist and DMS's clipboard history then keep no
    record of it (D-108). For a paste's brief copy, never one left for the user.
    """

    def __init__(
        self, program: str = "wl-copy", timeout: float = 5.0, *, sensitive: bool = False
    ) -> None:
        self._argv: tuple[str, ...] = (program, "--sensitive") if sensitive else (program,)
        self._timeout: float = timeout

    def copy(self, text: str) -> Failure | None:
        return run_with_input(self._argv, text.encode(), self._timeout)


# A MIME type goes into wl-copy's argv when the clipboard is restored, and it comes from
# whichever program owns the clipboard: a type/subtype with parameters, never an option.
_MIME = re.compile(r"[A-Za-z0-9][\w.+-]*/[\w.+-]+(;[\w.+-]+=[\w.+-]+)*")
# Bigger than this is not kept in memory across a paste; it is not restored.
MAX_SAVED = 64 * 1024 * 1024


class WlClipboardStore:
    """Saves and restores the clipboard with `wl-paste` / `wl-copy` (D-054), in the first
    type its owner offers (text, an image, …). A password manager's copy is put back
    marked `--sensitive` again, or the clipboard history would keep it (D-108)."""

    def __init__(
        self, paste: str = "wl-paste", copy: str = "wl-copy", timeout: float = 2.0
    ) -> None:
        self._paste: str = paste
        self._copy: str = copy
        self._timeout: float = timeout

    def save(self) -> ClipboardContents | Failure | None:
        types = run_captured((self._paste, "--list-types"), self._timeout)
        if isinstance(types, Failure):
            return None if self._empty(types) else types
        offered = types.splitlines()
        mime_type = next((t for t in offered if _MIME.fullmatch(t)), None)
        if mime_type is None:
            return None
        data = run_captured_bytes((self._paste, "--no-newline", "--type", mime_type), self._timeout)
        if isinstance(data, Failure):
            return None if self._empty(data) else data
        if len(data) > MAX_SAVED:
            return Failure(f"clipboard too big to keep: {len(data)} bytes")
        return ClipboardContents(mime_type, data, sensitive=marks_secret(offered))

    def restore(self, contents: ClipboardContents) -> Failure | None:
        if not _MIME.fullmatch(contents.mime_type):
            return Failure(f"not a MIME type: {contents.mime_type!r}")
        argv = (self._copy, "--type", contents.mime_type)
        if contents.sensitive:
            argv = (*argv, "--sensitive")
        return run_with_input(argv, contents.data, self._timeout)

    def clear(self) -> Failure | None:
        return run_with_input((self._copy, "--clear"), b"", self._timeout)

    def _empty(self, failure: Failure) -> bool:
        """wl-paste exits 1 when the clipboard is empty: nothing to restore."""
        return failure.message.startswith(f"{self._paste}: exit status 1")
