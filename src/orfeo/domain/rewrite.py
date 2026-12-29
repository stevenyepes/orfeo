"""What the text model writes back (D-090, D-091, D-092): checked here before anything
is typed; and what a translation may be asked for."""

import unicodedata
from collections.abc import Mapping

TIDY_GROWTH = 1.3
TIDY_SLACK = 10
"""Tidying drops words and adds punctuation and capitals: what comes back is at most
this much longer than what was said. Longer is a model that answered the dictation or
went on writing, not one that tidied it."""


def one_line(text: str) -> str:
    """`text` with each run of whitespace one space, composed (NFC), so one BackSpace
    erases each character typed."""
    return unicodedata.normalize("NFC", " ".join(text.split()))


def tidied(said: str, answer: str) -> str | None:
    """The tidied dictation the model gave for `said`, or None when it is not one: empty,
    or far longer than what was said."""
    text = one_line(answer)
    if not text or len(text) > len(said) * TIDY_GROWTH + TIDY_SLACK:
        return None
    return text


TARGETS: Mapping[str, str] = {
    "es": "Spanish",
    "en": "English",
    "fr": "French",
    "de": "German",
    "pt": "Portuguese",
    "it": "Italian",
}
"""The languages `translate_type` translates into (D-091), by code, as the model is told."""
TRANSLATE_GROWTH = 3
TRANSLATE_SLACK = 40
"""A translation is about as long as what it translates; three times as long and more is
a model that answered or went on writing."""


def translated(said: str, answer: str) -> str | None:
    """The translation the model gave for `said`, on one line, or None when it is not
    one: empty, or far longer than what was said."""
    text = one_line(answer)
    if not text or len(text) > len(said) * TRANSLATE_GROWTH + TRANSLATE_SLACK:
        return None
    return text


SELECTION_LIMIT = 2000
"""The longest selection `dictate_edit` rewrites, in characters (D-092): a paragraph or
an email, not a document."""
EDIT_GROWTH = 3
EDIT_SLACK = 200
"""A rewrite may grow ("hazlo más largo", "as an email"), but not without end."""


def edited(said: str, answer: str) -> str | None:
    """The rewrite the model gave for `said`, its line breaks kept, or None when it is
    not one: empty, or far longer than what it rewrites."""
    text = unicodedata.normalize("NFC", answer.replace("\r\n", "\n")).strip()
    if not text or len(text) > len(said) * EDIT_GROWTH + EDIT_SLACK:
        return None
    return text
