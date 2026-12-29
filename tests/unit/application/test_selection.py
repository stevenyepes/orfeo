import pytest

from orfeo.application.ports import Failure
from orfeo.application.selection import NOTHING_SELECTED, PrimarySelection, ReplacedSelection
from orfeo.domain.apps import Window
from orfeo.domain.clipboard import Copied, CopiedText, Held
from orfeo.domain.dictation import PASTE_CLASSES
from orfeo.domain.rewrite import SELECTION_LIMIT
from orfeo.domain.trouble import Trouble
from tests.fakes import FixedFocus

EDITOR = Window(window_class="org.gnome.TextEditor", address="0x7")


class Reader:
    """The clipboard's text as each read finds it; one read too many fails the test."""

    def __init__(self, *reads: Copied | Failure) -> None:
        self._reads: list[Copied | Failure] = list(reads)
        self.reads: int = 0

    def read(self) -> Copied | Failure:
        if not self._reads:
            pytest.fail("unexpected read of the clipboard")
        self.reads += 1
        return self._reads.pop(0)


# --- the primary selection, asked about (D-111) -----------------------------------------


def test_the_primary_selection_is_read_once_with_no_key_and_no_clipboard() -> None:
    reader = Reader(CopiedText("right away"))
    assert PrimarySelection(reader).grab() == "right away"
    assert reader.reads == 1


@pytest.mark.parametrize(
    ("copied", "failure"),
    [
        (Held.EMPTY, Failure("nothing is selected to ask about")),
        (CopiedText(" \n"), Failure("nothing is selected to ask about")),
        (Held.HIDDEN, Failure("the selection is a password; it is not sent to a model")),
        (Held.IMAGE, Failure("the selection is an image, not text")),
        (
            CopiedText("x" * (SELECTION_LIMIT + 1)),
            Failure(
                f"the selection is too long to send: 2001 characters, at most {SELECTION_LIMIT}"
            ),
        ),
        (Failure("wl-paste: exit status 2"), Failure("wl-paste: exit status 2")),
    ],
)
def test_a_primary_selection_that_is_no_text_to_ask_about_says_why(
    copied: Copied | Failure, failure: Failure
) -> None:
    assert PrimarySelection(Reader(copied)).grab() == failure


@pytest.mark.parametrize(
    ("copied", "failure"),
    [
        (Held.EMPTY, NOTHING_SELECTED),
        (Held.HIDDEN, Failure("the selection is a password; it is not rewritten")),
        (
            CopiedText("x" * (SELECTION_LIMIT + 1)),
            Failure(
                f"the selection is too long to rewrite: 2001 characters, at most {SELECTION_LIMIT}"
            ),
        ),
    ],
)
def test_a_primary_selection_read_for_a_rewrite_says_why_as_a_rewrite(
    copied: Copied | Failure, failure: Failure
) -> None:
    # A rewrite copied to the clipboard reads the primary selection (D-125).
    assert PrimarySelection(Reader(copied), rewrite=True).grab() == failure


def test_a_primary_selection_read_for_a_rewrite_is_its_text() -> None:
    reader = Reader(CopiedText("hey can u send it"))
    assert PrimarySelection(reader, rewrite=True).grab() == "hey can u send it"
    assert reader.reads == 1


# --- the primary selection, typed over (D-125) -----------------------------------------


def replaced(reader: Reader, window: Window | Failure | None = EDITOR) -> ReplacedSelection:
    return ReplacedSelection(
        FixedFocus(window), PrimarySelection(reader, rewrite=True), PASTE_CLASSES
    )


def test_the_selection_typed_over_is_the_primary_selection_read_once() -> None:
    reader = Reader(CopiedText("hey can u send it"))
    assert replaced(reader).grab() == "hey can u send it"
    assert reader.reads == 1


@pytest.mark.parametrize("copied", [Held.EMPTY, CopiedText(" \n")])
def test_nothing_selected_is_told_as_such_for_a_question_or_a_rewrite(copied: Copied) -> None:
    for grabbed in (PrimarySelection(Reader(copied)).grab(), replaced(Reader(copied)).grab()):
        assert isinstance(grabbed, Failure)
        assert grabbed.told is Trouble.NOTHING_SELECTED


def test_the_selection_typed_over_says_why_as_a_rewrite() -> None:
    assert replaced(Reader(Held.EMPTY)).grab() == NOTHING_SELECTED


@pytest.mark.parametrize(
    ("window", "failure"),
    [
        (
            Window(window_class="kitty", address="0x2"),
            'kitty is a terminal, where typing does not replace the selection; "… y cópialo"'
            + " copies the rewrite instead",
        ),
        (
            Window(window_class="XFreeRDP", address="0x3"),
            "XFreeRDP is a remote desktop, whose selection does not reach this machine",
        ),
        (None, "no window has the focus"),
        (Failure("hyprctl: not running"), "the focused window is not known: hyprctl: not running"),
    ],
)
def test_no_selection_is_read_where_typing_would_not_replace_it(
    window: Window | Failure | None, failure: str
) -> None:
    assert replaced(Reader(), window).grab() == Failure(failure)
