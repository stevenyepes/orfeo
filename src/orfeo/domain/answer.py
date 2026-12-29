"""Answers to questions (`ask_general`, D-070): what reaches the OSD or a toast; a long
answer (`ask_detail`, `ask_more`, D-094), what reaches the panel."""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta

from orfeo.domain.language import Language
from orfeo.domain.providers import Trust
from orfeo.domain.search import Source

MAX_ANSWER_CHARS = 240
"""Four lines of the OSD: an answer read at a glance, not a page."""
MAX_ANSWER_WORDS = 40
"""What the agent model is asked to stay within; `MAX_ANSWER_CHARS` holds it to that."""

_SPACE = re.compile(r"\s+")
_SENTENCE_END = re.compile(r"[.!?…](?=\s)")
_MARKUP = re.compile(r"\*\*|__|`")


def short_answer(text: str, limit: int = MAX_ANSWER_CHARS) -> str:
    """`text` on one line, without bold or code marks, and at most `limit` characters:
    cut after the last whole sentence that fits, or else at a word, with "…"."""
    text = _SPACE.sub(" ", _MARKUP.sub("", text)).strip()
    if len(text) <= limit:
        return text
    head = text[: limit + 1]
    ends = [m.end() for m in _SENTENCE_END.finditer(head)]
    if ends and ends[-1] >= limit // 2:
        return head[: ends[-1]]
    room = text[: limit - 1]
    cut = room.rsplit(" ", 1)[0] if " " in room else room
    return cut.rstrip(" ,;:") + "…"


MAX_LONG_ANSWER_CHARS = 2000
"""A long answer (D-094): what a panel shows and scrolls, not a document."""
MAX_LONG_ANSWER_WORDS = 250
"""What the agent model is asked to stay within for a long answer."""
FOLLOW_UP_WINDOW = timedelta(minutes=5)
"""How long the last answer is kept for "cuéntame más" (D-094)."""

_BLANK_LINES = re.compile(r"\n[ \t]*(?:\n[ \t]*)+")
_TRAILING_SPACE = re.compile(r"[ \t]+\n")
_PARAGRAPH_END = re.compile(r"\n\n")
_LINE_MARK = re.compile(r"^[ \t]*(?:#{1,6}[ \t]+|[-*+][ \t]+|\d+[.)][ \t]+|>[ \t]*)", re.MULTILINE)
_MATH = re.compile(r"\$\$(.+?)\$\$|\$([^$\n]+?)\$", re.DOTALL)
_TEX_WRAPPED = re.compile(r"\\(?:text|mathrm|mathbf|mathit|operatorname)\{([^{}]*)\}")
_TEX_SCRIPT = re.compile(r"([_^])(?:\{([0-9+\-=()]+)\}|([0-9]))")
_TEX_SYMBOLS = (
    ("\\rightarrow", "→"),
    ("\\leftarrow", "←"),
    ("\\to", "→"),
    ("\\times", "\u00d7"),
    ("\\cdot", "·"),
    ("\\approx", "≈"),
    ("\\leq", "≤"),
    ("\\geq", "≥"),
    ("\\neq", "≠"),
    ("\\pm", "±"),
    ("\\,", " "),
    ("\\ ", " "),
)
_SUBSCRIPT = str.maketrans("0123456789+-=()", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎")
_SUPERSCRIPT = str.maketrans("0123456789+-=()", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾")


@dataclass(frozen=True, slots=True)
class Exchange:
    """The agent's last answer and the question it answered, which a follow-up expands
    (D-094). Held in a daemon's memory only, never written anywhere."""

    question: str
    answer: str
    at: datetime

    def current(self, now: datetime, window: timedelta = FOLLOW_UP_WINDOW) -> bool:
        """Still recent enough to follow up on."""
        return now - self.at < window


READ_AGAIN_WINDOW = timedelta(minutes=15)
"""How long the last answer shown is kept to be read aloud on request (D-145): longer
than a follow-up's, since the panel stays open until dismissed and what is read is the
text it shows, not a model's memory of it."""


@dataclass(frozen=True, slots=True)
class Shown:
    """An answer shown, which "léela en voz alta" says (D-145): its text as shown, a
    long one's Markdown, and the language it is said in. A web answer keeps what the
    panel shows of it when "muestra las fuentes" opens it there (D-147): its question,
    its sources, and the farthest provider that saw it. Held in a daemon's memory only,
    never written anywhere."""

    text: str
    language: Language
    at: datetime
    long: bool = False
    question: str = ""
    sources: tuple[Source, ...] = ()
    trust: Trust | None = None
    intent: str = ""
    """The intent that answered, for one kept with its sources: `ask_web`, or a plugin's
    whose reply named some (D-154)."""

    def current(self, now: datetime, window: timedelta = READ_AGAIN_WINDOW) -> bool:
        """Still recent enough to read again."""
        return now - self.at < window


def long_answer(text: str, limit: int = MAX_LONG_ANSWER_CHARS) -> str:
    """`text` as Markdown, formulas in plain text, blank lines evened out, and at most
    `limit` characters: cut at the last paragraph that fits, else the last sentence,
    else a word, with "…"."""
    text = _MATH.sub(_plain_math, text.replace("\r\n", "\n"))
    text = _BLANK_LINES.sub("\n\n", _TRAILING_SPACE.sub("\n", text)).strip()
    if len(text) <= limit:
        return text
    head = text[: limit + 1]
    paragraphs = [m.start() for m in _PARAGRAPH_END.finditer(head)]
    sentences = [m.end() for m in _SENTENCE_END.finditer(head)]
    for ends in (paragraphs, sentences):
        if ends and ends[-1] >= limit // 2:
            return head[: ends[-1]].rstrip()
    room = text[: limit - 1]
    cut = room.rsplit(" ", 1)[0] if " " in room else room
    return cut.rstrip(" ,;:") + "…"


def glance(markdown: str, limit: int = MAX_ANSWER_CHARS) -> str:
    """The start of a long answer as plain text on one line, for a toast: headings,
    bullets and quote marks dropped, then held to `limit` as `short_answer` holds it."""
    return short_answer(_LINE_MARK.sub("", markdown), limit)


def _plain_math(found: re.Match[str]) -> str:
    """A LaTeX formula as plain text ("$\\text{H}_2\\text{O}$" → "H₂O"), which the panel
    can show: models write chemistry in LaTeX however they are asked (D-094). Dollars
    with no TeX between them ("$5 and $10") are prices, and stay."""
    display, inline = found.group(1), found.group(2)
    formula = display if display is not None else inline
    if not any(mark in formula for mark in "\\_^"):
        return found.group(0)
    formula = _TEX_WRAPPED.sub(r"\1", formula)
    for tex, symbol in _TEX_SYMBOLS:
        formula = formula.replace(tex, symbol)
    formula = " ".join(_TEX_SCRIPT.sub(_script, formula).split())
    return f"\n\n{formula}\n\n" if display is not None else formula


def _script(found: re.Match[str]) -> str:
    digits = found.group(2) or found.group(3)
    return digits.translate(_SUBSCRIPT if found.group(1) == "_" else _SUPERSCRIPT)
