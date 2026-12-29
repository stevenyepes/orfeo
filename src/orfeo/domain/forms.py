"""The held form (D-226, F1b): the form of the window the user last filled a field or
pressed a control in, which "asunto prueba" fills without saying where to put it,
"¿qué he puesto?" lists and "envíalo" sends. Pure: time is always passed in.

It holds the window's app and the names of the fields filled, never their values and
never the fields themselves: a press often opens the form ("Redactar"), so its fields
are read again whenever an utterance may name one."""

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

from orfeo.domain.controls import Pressable
from orfeo.domain.errors import FormError
from orfeo.domain.focus import FOCUS_ITEM_WINDOW
from orfeo.domain.language import Language

FORM_WINDOW = FOCUS_ITEM_WINDOW
"""How long a form is held without a use; each fill or press in its app renews it."""


@dataclass(frozen=True, slots=True)
class HeldForm:
    """The form in the window of the app `pid`, last used at `at`, in `language`, with
    the fields named in `filled` filled, in the order first filled."""

    pid: int
    at: datetime
    language: Language
    filled: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.pid <= 0:
            raise FormError(f"{self.pid} is not a process id")
        if len(set(self.filled)) != len(self.filled):
            raise FormError("a field is filled once in a form")

    def current(self, now: datetime, window: timedelta = FORM_WINDOW) -> bool:
        return now - self.at < window

    def used(self, now: datetime, filled: str | None = None) -> HeldForm:
        """The form renewed at `now`, with the field named `filled` added if new."""
        names = self.filled
        if filled is not None and filled not in names:
            names = (*names, filled)
        return replace(self, at=now, filled=names)


OFFERED_WINDOW = timedelta(minutes=1)
"""How long "uno" / "dos" picks among the fields a name fitted, if nothing else is said."""


@dataclass(frozen=True, slots=True)
class OfferedFields:
    """The fields a name fitted when a fill named it (D-226): "uno" or "dos" fills
    that one with `text`, which is the user's content, held in memory only and kept
    out of every repr."""

    fields: tuple[Pressable, ...]
    text: str = field(repr=False)
    append: bool
    at: datetime

    def __post_init__(self) -> None:
        if len(self.fields) < 2:
            raise FormError("a choice of fields needs two at least")

    def current(self, now: datetime, window: timedelta = OFFERED_WINDOW) -> bool:
        return now - self.at < window

    def numbered(self, number: int) -> Pressable | None:
        """The field said by its number, from 1; None past the last."""
        return self.fields[number - 1] if 1 <= number <= len(self.fields) else None


def _listed(names: tuple[str, ...], language: Language) -> str:
    quoted = [f"«{n}»" if language is Language.ES else f"“{n}”" for n in names]
    if len(quoted) == 1:
        return quoted[0]
    last = " y " if language is Language.ES else " and "
    return ", ".join(quoted[:-1]) + last + quoted[-1]


def filled_names_text(form: HeldForm | None, language: Language) -> str:
    """What "¿qué he puesto?" says: the names of the fields filled, never their values."""
    if form is None:
        return {
            Language.ES: "No estás rellenando ningún formulario.",
            Language.EN: "You aren't filling in a form.",
        }[language]
    if not form.filled:
        return {
            Language.ES: "Aún no has rellenado ningún campo.",
            Language.EN: "You haven't filled any field yet.",
        }[language]
    names = _listed(form.filled, language)
    return {
        Language.ES: f"Has rellenado {names}.",
        Language.EN: f"You filled {names}.",
    }[language]


def submit_word(language: Language) -> str:
    """The name "envíalo" looks for among the form's controls."""
    return {Language.ES: "enviar", Language.EN: "send"}[language]


def no_form_text(language: Language) -> str:
    return {
        Language.ES: "No estás rellenando ningún formulario; no envié nada.",
        Language.EN: "You aren't filling in a form; I sent nothing.",
    }[language]
