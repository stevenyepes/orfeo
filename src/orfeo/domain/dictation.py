"""What a dictation types (D-053): its text, or the keys a spoken edit stands for."""

import re
import unicodedata
from collections.abc import Collection
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum

from orfeo.domain.transcript import folded

CONTINUE_WITHIN = timedelta(seconds=30)
"""A dictation this soon after the last one continues it: it starts with a space, and
"borra eso" may erase what came before. Later, the user may be typing somewhere else."""
MAX_ERASABLE = 20


class Key(StrEnum):
    """A key a dictation presses, named as xkbcommon names it."""

    RETURN = "Return"
    BACKSPACE = "BackSpace"


class Edit(StrEnum):
    """A whole utterance that edits the dictation instead of being typed."""

    NEW_LINE = "new_line"
    DELETE_THAT = "delete_that"
    PERIOD = "period"
    SEND = "send"
    """Return as it is, never a chat's Shift+Return line break: it sends (D-104)."""


_EDITS: dict[str, Edit] = {
    "nueva linea": Edit.NEW_LINE,
    "salto de linea": Edit.NEW_LINE,
    "new line": Edit.NEW_LINE,
    "newline": Edit.NEW_LINE,
    "borra eso": Edit.DELETE_THAT,
    "borrar eso": Edit.DELETE_THAT,
    "delete that": Edit.DELETE_THAT,
    "scratch that": Edit.DELETE_THAT,
    "punto": Edit.PERIOD,
    "period": Edit.PERIOD,
    "full stop": Edit.PERIOD,
    "envia": Edit.SEND,
    "enviar": Edit.SEND,
    "envialo": Edit.SEND,
    "intro": Edit.SEND,
    "send": Edit.SEND,
    "send it": Edit.SEND,
}


def spoken_edit(text: str) -> Edit | None:
    """The edit a whole utterance asks for, if that is all it says.

    Parakeet capitalises and punctuates ("Nueva línea."), so case, accents and
    punctuation are ignored. Only the whole utterance counts: "escribe punto y coma"
    or "the period ended" is text.
    """
    return _EDITS.get(folded(text))


@dataclass(frozen=True, slots=True)
class TypeText:
    text: str


@dataclass(frozen=True, slots=True)
class PressKey:
    key: Key
    times: int = 1
    shift: bool = False
    exact: bool = False
    """The key exactly as named: a Return that sends, which the typer must not turn into
    a chat's line break (D-101, D-104)."""


@dataclass(frozen=True, slots=True)
class NothingToErase:
    pass


type Keystrokes = TypeText | PressKey | NothingToErase

SEND = PressKey(Key.RETURN, exact=True)
"""The Return that sends a message, said in dictation ("envía") or as a command
(`press_enter`, D-104)."""


@dataclass(frozen=True, slots=True)
class Typed:
    """One erasable piece of a dictation."""

    chars: int
    """How many BackSpaces erase it, its leading space included: one per code point. A
    character of several code points (some emoji) may take fewer, and then one too many
    is erased."""
    spaced: bool
    """Whether text typed after it needs a separating space."""
    text: str = ""
    """What was typed, its leading space included: what `dictate_edit` rewrites (D-092).
    In memory only, like the rest of the dictation."""


@dataclass(frozen=True, slots=True)
class Dictation:
    """What the current dictation has typed so far, newest last; only what Orfeo typed,
    never text the window already had."""

    pieces: tuple[Typed, ...] = ()
    at: datetime | None = None
    """When it last typed."""

    def current(self, now: datetime) -> Dictation:
        """This dictation, or a fresh one if it was left too long ago to continue."""
        if self.at is None or now - self.at > CONTINUE_WITHIN:
            return Dictation()
        return self


def dictate(text: str, dictation: Dictation, now: datetime) -> tuple[Keystrokes, Dictation]:
    """What to type for one dictated utterance, and the dictation once it is typed.

    The caller adopts the new dictation only if the keystrokes reached the window.
    """
    # Composed, so one BackSpace erases each character typed.
    text = unicodedata.normalize("NFC", text.strip())
    dictation = dictation.current(now)
    pieces = dictation.pieces
    match spoken_edit(text):
        case Edit.DELETE_THAT if not pieces:
            return NothingToErase(), dictation
        case Edit.DELETE_THAT:
            erased = pieces[-1]
            return PressKey(Key.BACKSPACE, erased.chars), Dictation(pieces[:-1], now)
        case Edit.NEW_LINE:
            return PressKey(Key.RETURN), _add(dictation, Typed(1, spaced=False, text="\n"), now)
        case Edit.PERIOD:
            return TypeText("."), _add(dictation, Typed(1, spaced=True, text="."), now)
        case Edit.SEND:
            # What was typed is gone with the message: nothing of it is left to erase.
            return SEND, Dictation()
        case None:
            return type_text(text, dictation, now)


def type_text(text: str, dictation: Dictation, now: datetime) -> tuple[TypeText, Dictation]:
    """What to type for `text` as it is, never read as a spoken edit: a dictation the
    text model tidied (D-090). The caller adopts the new dictation only once typed."""
    text = spaced_marks(unicodedata.normalize("NFC", text.strip()))
    dictation = dictation.current(now)
    pieces = dictation.pieces
    typed = f" {text}" if pieces and pieces[-1].spaced else text
    return TypeText(typed), _add(dictation, Typed(len(typed), spaced=True, text=typed), now)


# "¿" or "¡" right after a letter, a digit or closing punctuation: Parakeet glues a
# Spanish question or exclamation to what came before it ("estás?¿Qué", "Luis,¿Cómo").
_GLUED_MARK = re.compile("(?<=[^\\W_]|[,.?!;:…)\"'\u2019\u201d»])(?=[¿¡])")
_URL = re.compile(r"\S*(?:://|www\.)\S*", re.IGNORECASE)
_BLANKS = re.compile(r"(\s+)")


def spaced_marks(text: str) -> str:
    """`text` with a space before each "¿" or "¡" glued to the word or punctuation before
    it (D-108). Text already spaced, a URL, or an opening "¿" is left as it is.

    Only these two marks: a missing space after "," or "." before a letter cannot be told
    apart from a decimal ("3.5"), a domain ("example.com") or an abbreviation, but
    nothing in Spanish is written with "¿" or "¡" right after a letter.
    """
    return "".join(
        part if _URL.fullmatch(part) else _GLUED_MARK.sub(" ", part) for part in _BLANKS.split(text)
    )


def edit_target(dictation: Dictation, now: datetime) -> Typed | None:
    """What `dictate_edit` rewrites in place (D-092): the newest piece of the current
    dictation, the one "borra eso" would erase, if it holds words. None means the
    selection is rewritten instead."""
    pieces = dictation.current(now).pieces
    if pieces and any(char.isalnum() for char in pieces[-1].text):
        return pieces[-1]
    return None


def typed_over(text: str, now: datetime) -> tuple[Typed, Dictation]:
    """`text` typed over a selection (D-092): a dictation of its own, which "borra eso"
    and "deshaz" reach, since what came before it was typed elsewhere."""
    piece = Typed(len(text), spaced=True, text=text)
    return piece, Dictation((piece,), now)


def _add(dictation: Dictation, piece: Typed, now: datetime) -> Dictation:
    pieces = (*dictation.pieces, piece)[-MAX_ERASABLE:]
    return replace(dictation, pieces=pieces, at=now)


PASTE_CLASSES = frozenset(
    {
        "xfreerdp",
        "xfreerdp3",
        "wlfreerdp",
        "sdl-freerdp",
        "sdl3-freerdp",
        "remmina",
        "org.remmina.remmina",
        "remote-viewer",
        "virt-viewer",
        "virt-manager",
    }
)
"""Window classes that forward key positions, not characters, to another machine (RDP,
SPICE, VNC; WinBoat's app windows are xfreerdp). wtype types through a temporary keymap
of its own, which such a client ignores, so "hola" arrives as the number row (D-054):
dictation pastes into these instead. The default of `dictation.paste_classes` in
`config.toml`."""


def pastes_into(window_class: str, classes: Collection[str]) -> bool:
    """Whether dictation pastes into a window of this class rather than typing; `classes`
    are casefolded."""
    return window_class.casefold() in classes


TERMINAL_CLASSES = frozenset(
    {
        "kitty",
        "foot",
        "footclient",
        "alacritty",
        "wezterm",
        "org.wezfurlong.wezterm",
        "com.mitchellh.ghostty",
        "ghostty",
        "org.kde.konsole",
        "konsole",
        "org.gnome.terminal",
        "gnome-terminal-server",
        "org.gnome.console",
        "kgx",
        "xterm",
        "urxvt",
        "st",
        "st-256color",
        "terminator",
        "tilix",
        "com.gexperts.tilix",
        "xfce4-terminal",
    }
)
"""Terminal window classes: typing there does not replace the selection, it reaches the
prompt or the program running, so `dictate_edit` never types a rewrite over a
terminal's selection (D-092, D-125)."""


def is_terminal(window_class: str) -> bool:
    """Whether a window of this class is a terminal."""
    return window_class.casefold() in TERMINAL_CLASSES


def tidies(window_class: str, classes: Collection[str]) -> bool:
    """Whether dictation into a window of this class is tidied by the text model first
    (D-090); `classes` are casefolded."""
    return window_class.casefold() in classes


CHAT_CLASSES = frozenset(
    {
        "slack",
        "discord",
        "com.discordapp.discord",
        "vesktop",
        "dev.vencord.vesktop",
        "legcord",
        "org.telegram.desktop",
        "telegramdesktop",
        "telegram-desktop",
        "signal",
        "signal-desktop",
        "org.signal.signal",
        "com.rtosta.zapzap",
        "whatsapp-for-linux",
        "com.github.eneshecan.whatsappforlinux",
        "wasistlos",
        "com.github.xeco23.wasistlos",
        "whatsie",
        "element",
        "im.riot.riot",
        "teams-for-linux",
        "mattermost",
    }
)
"""Window classes where Return sends the message, and Shift+Return breaks the line
(D-101): "nueva línea" there is Shift+Return, and dictated text is pasted, not typed
(D-108). `[dictation.chat] classes` adds to them."""


def soft_returns(window_class: str, classes: Collection[str]) -> bool:
    """Whether a line break in a window of this class is Shift+Return, since Return
    would send the message; `classes` are casefolded."""
    return window_class.casefold() in classes
