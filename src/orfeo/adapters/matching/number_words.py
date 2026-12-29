import threading

from unicode_rbnf import FormatPurpose, RbnfEngine

from orfeo.domain.language import Language

_ARTICLES: dict[Language, frozenset[str]] = {
    Language.ES: frozenset(),
    Language.EN: frozenset({"a", "an"}),
}
"""Said for 1 ("an hour", "a minute"); Spanish "un" / "una" are already cardinals."""


class RbnfNumberWords:
    """A `NumberWords` over unicode-rbnf, the CLDR spell-out rules Hassil uses for its
    number words: every cardinal and ordinal ruleset of each language (D-100)."""

    def __init__(self) -> None:
        self._engines: dict[Language, RbnfEngine] = {
            language: RbnfEngine.for_language(language.value) for language in Language
        }
        self._known: dict[int, frozenset[str]] = {}
        self._lock: threading.Lock = threading.Lock()

    def spellings(self, value: int) -> frozenset[str]:
        with self._lock:
            if value not in self._known:
                self._known[value] = frozenset(
                    spelling
                    for language, engine in self._engines.items()
                    for spelling in _spelled(engine, language, value)
                )
            return self._known[value]


def _spelled(engine: RbnfEngine, language: Language, value: int) -> set[str]:
    spelled = {
        text
        for purpose in (FormatPurpose.CARDINAL, FormatPurpose.ORDINAL)
        for text in engine.format_number(value, purpose=purpose).text_by_ruleset.values()
    }
    if language is Language.EN:
        # CLDR leaves out the "and" most speakers say, and the "a" of "a hundred".
        spelled |= {text.replace("hundred ", "hundred and ") for text in spelled}
        spelled |= {f"a {text.removeprefix('one ')}" for text in spelled if text.startswith("one ")}
    if value == 1:
        spelled |= _ARTICLES[language]
    return spelled
