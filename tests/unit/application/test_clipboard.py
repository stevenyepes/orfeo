from orfeo.application.clipboard import ClipboardReply
from orfeo.application.ports import Failure, Reply
from orfeo.domain.catalog import Match
from orfeo.domain.clipboard import CopiedText, Held
from orfeo.domain.intent import Handler
from tests.factories import make_intent
from tests.fakes import FixedClipboard

CLIPBOARD_READ = make_intent(
    "clipboard_read", action=Handler("orfeo.clipboard:read"), slots={}, templates={}
)


def test_the_reply_tells_the_text_in_the_language_of_the_match() -> None:
    clipboard = FixedClipboard(CopiedText("hola"))
    handler = ClipboardReply(clipboard)
    assert handler.resolve(Match(CLIPBOARD_READ, {}, "es")) == Reply(
        "Tienes copiado: «hola»",
        "Tienes copiado un texto de 4 caracteres; no lo pongo en una notificación.",
    )
    assert handler.resolve(Match(CLIPBOARD_READ, {}, "en")) == Reply(
        "On your clipboard: “hola”",
        "Your clipboard holds 4 characters of text; not put in a notification.",
    )
    assert clipboard.calls == 2


def test_an_empty_clipboard_is_an_answer_not_a_failure() -> None:
    handler = ClipboardReply(FixedClipboard(Held.EMPTY))
    assert handler.resolve(Match(CLIPBOARD_READ, {}, "en")) == Reply("Your clipboard is empty.")


def test_a_clipboard_that_cannot_be_read_fails() -> None:
    failure = Failure("wl-paste: program not found")
    assert (
        ClipboardReply(FixedClipboard(failure)).resolve(Match(CLIPBOARD_READ, {}, "es")) == failure
    )
