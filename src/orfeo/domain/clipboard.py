"""What the clipboard holds, as `clipboard_read` tells it (D-079)."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from orfeo.domain.language import Language

MAX_CLIPBOARD_CHARS = 160
"""Of the copied text shown: the reply stays within the OSD's four lines (D-070)."""

# Plain text only, best first; text/html and the like would show markup.
_TEXT_TYPES = ("text/plain;charset=utf-8", "utf8_string", "text/plain", "string", "text")
# KeePassXC and other password managers mark a copied secret with this type.
_HIDE_HINT = "x-kde-passwordmanagerhint"
_SPACE = re.compile(r"\s+")


class Held(StrEnum):
    """What the clipboard holds when its text is not what is told."""

    EMPTY = "empty"
    IMAGE = "image"
    HIDDEN = "hidden"
    OTHER = "other"


@dataclass(frozen=True, slots=True)
class CopiedText:
    text: str


type Copied = CopiedText | Held


def text_type(offered: Sequence[str]) -> str | Held:
    """Which offered MIME type to read the text in, or what the clipboard holds instead.

    The type returned is one the owner offered, and one of a fixed list (ignoring case),
    so nothing else the owner chose reaches argv."""
    lowered = [t.strip().lower() for t in offered]
    if not lowered:
        return Held.EMPTY
    if marks_secret(lowered):
        return Held.HIDDEN
    for wanted in _TEXT_TYPES:
        if wanted in lowered:
            return offered[lowered.index(wanted)].strip()
    if any(t.startswith("image/") for t in lowered):
        return Held.IMAGE
    return Held.OTHER


def marks_secret(offered: Sequence[str]) -> bool:
    """Whether a password manager marked the copy as a secret (D-079, D-108)."""
    return any(t.strip().lower() == _HIDE_HINT for t in offered)


_COPIED = {Language.ES: "Tienes copiado: «{text}»", Language.EN: "On your clipboard: “{text}”"}
_LONG = {Language.ES: " ({n} caracteres)", Language.EN: " ({n} characters)"}
_HELD = {
    Language.ES: {
        Held.EMPTY: "No tienes nada copiado.",
        Held.IMAGE: "Tienes copiada una imagen.",
        Held.HIDDEN: "Tienes copiada una contraseña; no la muestro.",
        Held.OTHER: "Lo que tienes copiado no es texto.",
    },
    Language.EN: {
        Held.EMPTY: "Your clipboard is empty.",
        Held.IMAGE: "Your clipboard holds an image.",
        Held.HIDDEN: "Your clipboard holds a password; not shown.",
        Held.OTHER: "Your clipboard holds something that is not text.",
    },
}


def clipboard_text(copied: Copied, language: Language) -> str:
    """ "Tienes copiado: «…»", the text on one line and cut at a word when long, in the
    language asked; whitespace alone is an empty clipboard."""
    match copied:
        case Held() as held:
            return _HELD[language][held]
        case CopiedText(text=text):
            flat = _SPACE.sub(" ", text).strip()
            if not flat:
                return _HELD[language][Held.EMPTY]
            if len(flat) <= MAX_CLIPBOARD_CHARS:
                return _COPIED[language].format(text=flat)
            room = flat[: MAX_CLIPBOARD_CHARS - 1]
            cut = room.rsplit(" ", 1)[0] if " " in room else room
            shown = _COPIED[language].format(text=cut.rstrip(" ,;:") + "…")
            return shown + _LONG[language].format(n=len(flat))


_TOAST = {
    Language.ES: "Tienes copiado un texto de {n} caracteres; no lo pongo en una notificación.",
    Language.EN: "Your clipboard holds {n} characters of text; not put in a notification.",
}


def clipboard_toast(copied: Copied, language: Language) -> str | None:
    """What a toast says instead of the copied text, which must stay out of notify-send's
    argv; `None` when the reply holds no copied text and may be the toast as it is."""
    match copied:
        case Held():
            return None
        case CopiedText(text=text):
            flat = _SPACE.sub(" ", text).strip()
            return _TOAST[language].format(n=len(flat)) if flat else None
