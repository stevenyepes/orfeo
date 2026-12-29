"""A voice session with a coding agent (D-137): the conversation, and the tool call held
for "confirmo". Which calls ask at all is Claude Code's own permission check; Orfeo is
asked only where it would show its dialog.

Pure. Named a conversation in code, since `Session` is already what the daemon carries
between utterances.
"""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from orfeo.domain.errors import OrfeoError
from orfeo.domain.language import Language
from orfeo.domain.transcript import WAKE_PHRASES, folded
from orfeo.domain.voice import aloud

APPROVE_WINDOW = timedelta(seconds=20)
"""A tool call waits this long for "confirmo", then is denied. Longer than a red
intent's (D-019): the exact command is read before it is confirmed."""


RUNNING_LIMIT = 4
"""The most sessions that run at once: a fifth asks to close one first."""

PETS = (
    "🦉",
    "🦊",
    "🐙",
    "🦔",
    "🐢",
    "🦦",
    "🐝",
    "🦜",
    "🐳",
    "🦎",
    "🐧",
    "🦩",
    "🐌",
    "🦀",
    "🐼",
    "🦇",
)
"""The pets a session is shown with, one per project, picked by its name."""

QUESTION_OPTIONS = 4
"""The most options a question of the agent's may offer: what "uno" … "cuatro" name."""


class ConversationError(OrfeoError):
    """A conversation without an id, a title or a directory; a question without options."""


@dataclass(frozen=True, slots=True)
class AgentQuestion:
    """A question the agent asks with options to pick from (Claude Code's AskUserQuestion,
    D-168): `text`, and each option's label, picked aloud by its number."""

    text: str
    options: tuple[str, ...]

    def __post_init__(self) -> None:
        problems: list[str] = []
        if not self.text.strip():
            problems.append("a question needs its text")
        if not 1 <= len(self.options) <= QUESTION_OPTIONS:
            problems.append(f"a question offers 1 to {QUESTION_OPTIONS} options")
        if any(not option.strip() for option in self.options):
            problems.append("an option needs a label")
        if problems:
            raise ConversationError("; ".join(problems))


_NUMBERS = {
    Language.ES: ("Uno", "Dos", "Tres", "Cuatro"),
    Language.EN: ("One", "Two", "Three", "Four"),
}
_ASKS = {Language.ES: "Claude pregunta:", Language.EN: "Claude asks:"}
_PICK = {
    Language.ES: "Di el número de la opción.",
    Language.EN: "Say the option's number.",
}


def question_aloud(question: AgentQuestion, language: Language) -> str:
    """What is said of the agent's question (D-168): the question, then each option after
    the number that picks it, in `language`; the labels as the agent wrote them."""
    numbers = _NUMBERS[language]
    options = " ".join(
        f"{number}: {_ended(label)}"
        for number, label in zip(numbers, question.options, strict=False)
    )
    return f"{_ASKS[language]} {_ended(question.text)} {options} {_PICK[language]}"


def question_shown(question: AgentQuestion) -> str:
    """The question and its numbered options, one per line, as a card shows them."""
    lines = [question.text, *(f"{n}. {label}" for n, label in enumerate(question.options, 1))]
    return "\n".join(lines)


def _ended(text: str) -> str:
    text = text.strip()
    return text if text.endswith((".", "?", "!", "…")) else f"{text}."


@dataclass(frozen=True, slots=True)
class ToolRequest:
    """A tool call the agent is about to make: the tool's name and `detail`, its input as
    the user is shown it (a `Bash` command, the file an `Edit` changes). `questions`, when
    the call asks the user to pick (D-168): answered one at a time, by number."""

    tool: str
    detail: str
    questions: tuple[AgentQuestion, ...] = ()


_TELLING = 4
"""Letters a word needs to pick a conversation alone: "logs", not "de"."""


@dataclass(frozen=True, slots=True)
class Conversation:
    """A session with the coding agent: `id` is the agent's own session id, which
    resumes it; `title` is how it is asked for by voice; `directory` where it runs;
    `auto`, whether the agent runs in Claude Code's auto permission mode (D-167), which
    asks for fewer tool calls, rather than its default. `project` is the
    `[session.projects]` name it was opened in, None for one without a project: a
    project runs at most one (D-169)."""

    id: str
    title: str
    directory: str
    auto: bool = False
    project: str | None = None

    def __post_init__(self) -> None:
        problems = [
            f"a conversation needs {name}"
            for name, value in (("an id", self.id), ("a title", self.title))
            if not value.strip()
        ]
        if self.project is not None and not self.project.strip():
            problems.append("a project needs a name")
        if not self.directory.startswith("/"):
            problems.append(f"directory {self.directory!r} is not absolute")
        if problems:
            raise ConversationError("; ".join(problems))

    @property
    def name(self) -> str:
        """How the session is said and shown: its project's name, else its title."""
        return self.project or self.title


def pet(name: str) -> str:
    """The pet of the project `name` (D-169): the same on every run and machine, so by
    FNV-1a over its UTF-8 bytes, never `hash`, which is salted per process."""
    digest = 0x811C9DC5
    for byte in name.encode():
        digest = ((digest ^ byte) * 0x01000193) & 0xFFFFFFFF
    return PETS[digest % len(PETS)]


@dataclass(frozen=True, slots=True)
class Kept:
    """A conversation as the index keeps it, to be found by title and resumed."""

    conversation: Conversation
    created: datetime
    used: datetime
    summary: str = ""
    """One line on what it was about, from its last answer."""

    def __post_init__(self) -> None:
        naive = [
            name
            for name, at in (("created", self.created), ("used", self.used))
            if at.tzinfo is None
        ]
        if naive:
            raise ConversationError(f"{' and '.join(naive)} must carry a time zone")


def find(kept: Iterable[Kept], said: str) -> Kept | None:
    """The conversation `said` names: one whose title's words all occur in it, the most
    recently used first; else the most recent whose title shares a word with it, a word
    long enough not to be "de" or "los"."""
    words = set(folded(said).split())
    newest = sorted(kept, key=lambda one: one.used, reverse=True)
    titled = [(one, set(folded(one.conversation.title).split())) for one in newest]
    for one, title in titled:
        if title and title <= words:
            return one
    telling = {word for word in words if len(word) >= _TELLING}
    return next((one for one, title in titled if title & telling), None)


@dataclass(frozen=True, slots=True)
class Address:
    """A turn that starts with a project's spoken name (D-170): `project` is its name in
    `[session.projects]`, and `rest` what was said after it, "" for the name alone."""

    project: str
    rest: str


_WORDS = re.compile(r"\w+")
_LEAD = re.compile(r"^[\W_]+")
_TAIL = re.compile(r"[\s.!?…]+$")


def addressed(text: str, phrases: Mapping[str, str]) -> Address | None:
    """The project `text` starts by naming, as `phrases` (how each project is said,
    mapped to its name) say it: the longest phrase that is the transcript's first words.
    A wake phrase ("Orfeo") never names one, even where a project is said so: it is how
    the assistant itself is addressed."""
    words = list(_WORDS.finditer(text))
    said = [folded(word.group()) for word in words]
    best: tuple[int, str] | None = None
    for phrase, project in phrases.items():
        wanted = folded(phrase).split()
        if not wanted or " ".join(wanted) in WAKE_PHRASES or said[: len(wanted)] != wanted:
            continue
        if best is None or len(wanted) > best[0]:
            best = (len(wanted), project)
    if best is None:
        return None
    length, project = best
    rest = _TAIL.sub("", _LEAD.sub("", text[words[length - 1].end() :]))
    return Address(project, rest if _WORDS.search(rest) else "")


def named(
    said: str, conversations: Iterable[Conversation], phrases: Mapping[str, str]
) -> Conversation | None:
    """Which of `conversations` `said` names (D-170): one in a project `said` names, by
    its name or a phrase of `phrases`; else one whose title's words all occur in it."""
    words = folded(said)
    projects = {project for phrase, project in phrases.items() if folded(phrase) == words}
    listed = list(conversations)
    found = next(
        (
            one
            for one in listed
            if one.project is not None and (one.project in projects or folded(one.project) == words)
        ),
        None,
    )
    if found is not None:
        return found
    heard = set(words.split())
    return next(
        (one for one in listed if (title := set(folded(one.title).split())) and title <= heard),
        None,
    )


@dataclass(frozen=True, slots=True)
class Approving:
    """A tool call the agent waits on until the user says "confirmo" (D-137). `call` names
    the hook waiting for the answer; `conversation` is the one that asked. Calls queue,
    one asked at a time (D-169): `deadline` is None until this one is asked."""

    request: ToolRequest
    call: str
    conversation: Conversation
    deadline: datetime | None
    answers: tuple[str, ...] = ()
    """The labels picked so far for the request's questions, in order (D-168)."""
    asked: datetime | None = field(default=None, compare=False)
    """When it was held, or last put to the user anew: asked after the one before it, or
    its next question (D-212). A click sooner after than `CLICK_GRACE` confirms nothing.
    Not part of what is asked, so two holds of one call are equal."""

    @property
    def asking(self) -> AgentQuestion | None:
        """The question waiting for a pick; None for a call that asks none."""
        questions = self.request.questions
        return questions[len(self.answers)] if len(self.answers) < len(questions) else None

    def expired(self, now: datetime) -> bool:
        return self.deadline is not None and now >= self.deadline

    def left(self, now: datetime) -> timedelta:
        if self.deadline is None:
            return timedelta(0)
        return max(self.deadline - now, timedelta(0))


SPOKEN_LIMIT = 240
"""Characters of an answer's first sentence said aloud when no model shortens it."""
_SENTENCE_END = re.compile(r"(?<=[.!?…])\s")


def first_sentence(answer: str) -> str:
    """What is said of the agent's answer when no model shortens it (D-137): its first
    sentence of prose, Markdown left out, cut at a word if it runs long."""
    prose = aloud(answer, long=True)
    first = _SENTENCE_END.split(prose, maxsplit=1)[0].strip()
    if len(first) <= SPOKEN_LIMIT:
        return first
    return first[:SPOKEN_LIMIT].rsplit(" ", 1)[0].rstrip(",;:") + "…"
