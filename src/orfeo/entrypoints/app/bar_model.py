"""The quick bar, without a widget (D-215): what is typed previewed by `match` once the
typing pauses (templates only, so no model is asked per key), Tab's completions from
the cheat sheet, the recent lines from the history, and the turn Enter sent."""

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

from orfeo.application.ports import Failure
from orfeo.entrypoints.app.answers import Answer, table, text, texts
from orfeo.entrypoints.app.chat_model import Turn
from orfeo.entrypoints.app.strings import Strings
from orfeo.entrypoints.app.talk import Talk

PAUSE_SECONDS = 0.15
"""How long the typing must pause before a preview is asked for."""
RECENT = 6


class Debounce:
    """The last of a run of calls goes on, once the calls pause for `seconds`; the
    earlier ones are dropped. `sleep` is asyncio's, or a test's."""

    def __init__(
        self,
        seconds: float = PAUSE_SECONDS,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._seconds: float = seconds
        self._sleep: Callable[[float], Awaitable[None]] = sleep
        self._generation: int = 0

    async def settled(self) -> bool:
        """Whether this call is still the last once the pause is over."""
        self._generation += 1
        mine = self._generation
        await self._sleep(self._seconds)
        return mine == self._generation

    def drop(self) -> None:
        """Whatever waits is dropped."""
        self._generation += 1


@dataclass(frozen=True, slots=True)
class Preview:
    """The templates' reading of what is typed: nothing is run, recorded or asked of a
    model (D-212)."""

    intent: str
    risk: str
    label: str | None
    argv: tuple[str, ...]

    def chip(self, strings: Strings) -> str:
        known = self.risk if self.risk in {"green", "yellow", "red"} else "unknown"
        return strings.get(f"bar.risk.{known}")


def preview_of(answer: Answer | Failure) -> Preview | None:
    if isinstance(answer, Failure) or answer.get("outcome") != "match":
        return None
    intent = text(answer.get("intent"))
    if intent is None:
        return None
    return Preview(
        intent,
        text(answer.get("risk")) or "",
        text(answer.get("label")),
        tuple(texts(answer.get("argv"))),
    )


def completions(typed: str, phrases: Sequence[str]) -> list[str]:
    """The cheat sheet's phrases that go on from what is typed, each cut before its
    first slot (`<…>`, which the user fills), shortest first, each once."""
    start = typed.casefold()
    if not start.strip():
        return []
    found: set[str] = set()
    for phrase in phrases:
        cut = phrase.split("<", 1)[0].rstrip()
        if cut.casefold().startswith(start) and len(cut) > len(typed):
            found.add(cut + (" " if "<" in phrase else ""))
    return sorted(found, key=lambda said: (len(said), said))


def recents(entries: Sequence[object], limit: int = RECENT) -> list[str]:
    """The lines said or typed lately, newest first, each once; a click is not one."""
    found: list[str] = []
    for entry in map(table, entries):
        said = text(entry.get("text"))
        if not said or entry.get("via") == "click" or said in found:
            continue
        found.append(said)
        if len(found) == limit:
            break
    return found


class Bar:
    def __init__(self, talk: Talk, debounce: Debounce | None = None) -> None:
        self.talk: Talk = talk
        self.typed: str = ""
        self.preview: Preview | None = None
        self.previewed: str = ""
        """The text the preview is of."""
        self.sent: Turn | None = None
        self.error: str | None = None
        self._debounce: Debounce = debounce or Debounce()
        self._cycle: list[str] = []
        self._cycled: int = -1
        self._listeners: list[Callable[[], None]] = []

    def listen(self, listener: Callable[[], None]) -> None:
        self._listeners.append(listener)

    def _tell(self) -> None:
        for listener in list(self._listeners):
            listener()

    async def type(self, typed: str) -> None:
        """What the field holds now; previewed once the typing pauses."""
        self.typed = typed
        if self._cycled < 0 or typed not in self._cycle:
            self._cycle, self._cycled = [], -1
        if not typed.strip():
            self._debounce.drop()
            self.preview, self.previewed = None, ""
            self._tell()
            return
        if not await self._debounce.settled():
            return
        answer = await self.talk.desk.client.ask(
            {"cmd": "match", "text": typed, "lang": self.talk.strings.lang.value}
        )
        if typed != self.typed:
            return
        self.preview, self.previewed = preview_of(answer), typed
        self._tell()

    def complete(self) -> str | None:
        """Tab: the next phrase that goes on from what was typed, round again after the
        last."""
        if self._cycled < 0:
            self._cycle = completions(self.typed, self.talk.phrases_in(None).all())
        if not self._cycle:
            return None
        self._cycled = (self._cycled + 1) % len(self._cycle)
        return self._cycle[self._cycled]

    def recents(self) -> list[str]:
        return recents(self.talk.history)

    async def enter(self, line: str | None = None) -> None:
        """Enter: the line routed fully, as a typed transcript; the turn it makes is
        what the bar shows next."""
        said = (self.typed if line is None else line).strip()
        if not said:
            return
        self._debounce.drop()
        self.error = None

        def made(turn: Turn) -> None:
            self.sent = turn
            self._tell()

        self.error = await self.talk.send(said, made=made)
        self._tell()
