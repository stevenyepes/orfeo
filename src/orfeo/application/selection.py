"""The primary selection (D-111): the text selected last, read as it is, with no key
pressed and the clipboard left alone. For a question about it, a rewrite copied to the
clipboard, or one typed over it, in a window where typing replaces it (D-125)."""

from collections.abc import Collection, Mapping

from orfeo.application.ports import ClipboardReader, Failure, FocusedWindow, Selection
from orfeo.domain.clipboard import Copied, CopiedText, Held
from orfeo.domain.dictation import is_terminal, pastes_into
from orfeo.domain.rewrite import SELECTION_LIMIT
from orfeo.domain.trouble import Trouble

NOTHING_SELECTED = Failure(
    "nothing is selected, and Orfeo typed nothing here just now", told=Trouble.NOTHING_SELECTED
)
NOTHING_TO_ASK_ABOUT = Failure("nothing is selected to ask about", told=Trouble.NOTHING_SELECTED)
_HELD = {
    Held.HIDDEN: Failure("the selection is a password; it is not rewritten"),
    Held.IMAGE: Failure("the selection is an image, not text"),
    Held.OTHER: Failure("the selection is not text"),
}
_HELD_ASKED = {
    **_HELD,
    Held.HIDDEN: Failure("the selection is a password; it is not sent to a model"),
}


class PrimarySelection:
    """A `Selection` read from the primary selection (D-111): the text selected last,
    read with no key pressed and the clipboard left alone, so a terminal's selection
    reads too. The window need not hold it selected any more. `rewrite` words its
    refusals for a rewrite (D-125)."""

    def __init__(self, reader: ClipboardReader, *, rewrite: bool = False) -> None:
        self._reader: ClipboardReader = reader
        self._rewrite: bool = rewrite

    def grab(self) -> str | Failure:
        if self._rewrite:
            return _selected(self._reader.read())
        return _selected(
            self._reader.read(), nothing=NOTHING_TO_ASK_ABOUT, held=_HELD_ASKED, use="send"
        )


class ReplacedSelection:
    """A `Selection` for a rewrite typed over it (D-092, D-125): the primary selection,
    read by `primary`, while the focused window is one where typing replaces a selection.
    Not a terminal, where it reaches the prompt or the program running, nor a remote
    desktop (`remote`, casefolded classes: the paste classes, D-054), whose selection
    never reaches this machine's primary selection."""

    def __init__(self, windows: FocusedWindow, primary: Selection, remote: Collection[str]) -> None:
        self._windows: FocusedWindow = windows
        self._primary: Selection = primary
        self._remote: Collection[str] = remote

    def grab(self) -> str | Failure:
        window = self._windows.focused()
        if isinstance(window, Failure):
            return Failure(f"the focused window is not known: {window}")
        if window is None:
            return Failure("no window has the focus")
        if is_terminal(window.window_class):
            return Failure(
                f"{window.window_class} is a terminal, where typing does not replace the"
                + ' selection; "… y cópialo" copies the rewrite instead'
            )
        if pastes_into(window.window_class, self._remote):
            return Failure(
                f"{window.window_class} is a remote desktop, whose selection does not"
                + " reach this machine"
            )
        return self._primary.grab()


def _selected(
    copied: Copied | Failure,
    *,
    nothing: Failure = NOTHING_SELECTED,
    held: Mapping[Held, Failure] = _HELD,
    use: str = "rewrite",
) -> str | Failure:
    match copied:
        case Failure():
            return copied
        case CopiedText(text=text) if not text.strip():
            return nothing
        case CopiedText(text=text) if len(text) > SELECTION_LIMIT:
            return Failure(
                f"the selection is too long to {use}: {len(text)} characters,"
                + f" at most {SELECTION_LIMIT}"
            )
        case CopiedText(text=text):
            return text
        case Held.EMPTY:
            return nothing
        case Held():
            return held[copied]
