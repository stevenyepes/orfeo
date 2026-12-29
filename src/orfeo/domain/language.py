import re
from enum import StrEnum


class Language(StrEnum):
    ES = "es"
    EN = "en"


_WORD = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)*")
_SPANISH_LETTERS = frozenset("ñáéíóú")
_SPANISH_MARKS = frozenset("¿¡")
# Words common in speech and spelled in one language only: "a", "no", "me", "si" and
# the like are both, so they decide nothing.
_SPANISH_WORDS = (
    "al algo como con cual cuando de del desde dime donde el en entre es esa ese eso esta "
    "este esto estos hasta hay la las le les lo los mis muy nada nos o para pero por "
    "porque puedes que se sin sobre son su sus te todo todos tu tus un una unas unos y ya"
)
_SPANISH = frozenset(_SPANISH_WORDS.split())
_ENGLISH_WORDS = (
    "about an and are at be been by can can't could did do does doesn't don't for from "
    "has have he here how i i'm if in into is it it's its my not of on or our please she "
    "should that the their there these they this those to was we were what what's when "
    "where which who why will with without would you your"
)
_ENGLISH = frozenset(_ENGLISH_WORDS.split())


def spoken_language(text: str) -> Language | None:
    """The language a transcript is mostly in, by its words: None when nothing decides.

    Speech mixes the two ("revisa los logs del system"), so this counts words spelled
    in one language only, a Spanish accent or ñ among them, and the larger count wins."""
    lowered = text.lower()
    spanish = sum(mark in _SPANISH_MARKS for mark in lowered)
    english = 0
    for found in _WORD.finditer(lowered):
        word = lowered[found.start() : found.end()]
        if word in _SPANISH or not _SPANISH_LETTERS.isdisjoint(word):
            spanish += 1
        elif word in _ENGLISH:
            english += 1
    if spanish == english:
        return None
    return Language.ES if spanish > english else Language.EN
