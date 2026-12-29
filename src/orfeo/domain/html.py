"""HTML as plain text, for a model to read (D-182): a mail's body is mostly markup,
and its first characters raw would be tags and styles, not what was written."""

from html.parser import HTMLParser
from typing import override

_SKIPPED = frozenset({"head", "script", "style", "template", "title"})
_BREAKS = frozenset(
    {"br", "p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "hr"}
)


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skipping: int = 0

    @override
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIPPED:
            self._skipping += 1
        elif tag in _BREAKS:
            self.parts.append("\n")

    @override
    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIPPED:
            self._skipping = max(self._skipping - 1, 0)
        elif tag in _BREAKS:
            self.parts.append("\n")

    @override
    def handle_data(self, data: str) -> None:
        if not self._skipping:
            self.parts.append(data)


def html_text(markup: str) -> str:
    """The text `markup` shows, without its tags, styles or scripts, its entities
    decoded and its blank lines and runs of spaces collapsed. Plain text comes back as
    it was, but for those runs. Never fails: a parse that gives up keeps what it read."""
    parser = _Text()
    try:
        parser.feed(markup)
        parser.close()
    except AssertionError:
        # HTMLParser asserts on some malformed declarations rather than raising its own
        # error; what it read before then is still the text.
        pass
    lines = (" ".join(line.split()) for line in "".join(parser.parts).splitlines())
    return "\n".join(line for line in lines if line)
