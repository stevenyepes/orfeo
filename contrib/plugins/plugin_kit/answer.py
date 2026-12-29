"""The handler's side of Orfeo's plugin protocol (D-119): the request on stdin, one
answer on stdout, anything for the log on stderr."""

import json
import sys
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Self, TextIO, cast

from plugin_kit.fallback import AllFailed

MAX_SOURCES = 10
"""As many sources as Orfeo takes with a reply (D-154); the rest are left out."""

_NO_SOURCE = {
    "es": "Ninguna fuente respondió; inténtalo más tarde.",
    "en": "No source answered; try again later.",
}


class PluginError(Exception):
    """A failure to tell the user, in the request's language: the message becomes the
    answer's `error`, which Orfeo shows (its first 120 characters)."""


@dataclass(frozen=True, slots=True)
class Request:
    """What Orfeo wrote on stdin: the handler asked, the match and this plugin's own
    `[plugins.config.<name>]` (D-153)."""

    handler: str
    intent: str
    lang: str
    layer: str = "template"
    slots: dict[str, object] = field(default_factory=dict[str, object])
    settings: dict[str, object] = field(default_factory=dict[str, object])

    @classmethod
    def read(cls, data: object) -> Self:
        """Raises `ValueError` for anything that is not Orfeo's request."""
        raw = _table(data, "the request")
        texts = {key: raw.get(key) for key in ("handler", "intent", "lang")}
        if not all(isinstance(text, str) for text in texts.values()):
            raise ValueError("handler, intent and lang must be strings")
        return cls(
            str(texts["handler"]),
            str(texts["intent"]),
            str(texts["lang"]),
            str(raw.get("layer", "template")),
            _table(raw.get("slots", {}), "slots"),
            _table(raw.get("settings", {}), "settings"),
        )

    def text(self, slot: str) -> str | None:
        """A slot's value as text, None when it was not said."""
        value = self.slots.get(slot)
        return None if value is None else str(value)


def _table(data: object, what: str) -> dict[str, object]:
    if not isinstance(data, dict):
        raise ValueError(f"{what} must be a JSON object")
    return {str(key): value for key, value in cast("dict[object, object]", data).items()}


@dataclass(frozen=True, slots=True)
class Source:
    """Where an answer came from, for the answer panel (D-154): an http or https link."""

    url: str
    title: str = ""


def reply(text: str, sources: Iterable[Source] = ()) -> dict[str, object]:
    """A reply to show (and say), with the sources it came from, each link once."""
    answer: dict[str, object] = {"reply": text}
    seen: dict[str, Source] = {}
    for source in sources:
        _ = seen.setdefault(source.url, source)
    if seen:
        listed = list(seen.values())[:MAX_SOURCES]
        answer["sources"] = [{"url": s.url, "title": s.title} for s in listed]
    return answer


def error(text: str) -> dict[str, object]:
    """A failure Orfeo shows: short, in the user's language, no detail for the log."""
    return {"error": text}


type Handler = Callable[[Request], dict[str, object]]


def serve(
    handlers: Mapping[str, Handler],
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> None:
    """Answer the one request on stdin with the handler it names. A `PluginError`
    is the answer's `error`; when every source failed, the answer says so in the
    request's language and each source's reason goes to stderr, Orfeo's log."""
    data: object = json.load(stdin or sys.stdin)  # pyright: ignore[reportAny]
    request = Request.read(data)
    handler = handlers.get(request.handler)
    if handler is None:
        answer = error(f"no handler {request.handler!r}")
    else:
        try:
            answer = handler(request)
        except AllFailed as failed:
            print(f"{request.handler}: {failed}", file=stderr or sys.stderr)
            answer = error(_NO_SOURCE.get(request.lang, _NO_SOURCE["en"]))
        except PluginError as failed:
            answer = error(str(failed))
    json.dump(answer, stdout or sys.stdout, ensure_ascii=False)
