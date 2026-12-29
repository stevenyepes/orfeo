"""Built-in handler `orfeo.clipboard:read` (D-079): tells, runs nothing, reaches no model."""

from orfeo.application.ports import ClipboardReader, Failure, Reply
from orfeo.domain.catalog import Match
from orfeo.domain.clipboard import clipboard_text, clipboard_toast
from orfeo.domain.language import Language


class ClipboardReply:
    def __init__(self, clipboard: ClipboardReader) -> None:
        self._clipboard: ClipboardReader = clipboard

    def resolve(self, match: Match) -> Reply | Failure:
        copied = self._clipboard.read()
        if isinstance(copied, Failure):
            return copied
        language = Language(match.language)
        return Reply(clipboard_text(copied, language), clipboard_toast(copied, language))
