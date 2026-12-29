import pytest

from orfeo.domain.clipboard import (
    MAX_CLIPBOARD_CHARS,
    CopiedText,
    Held,
    clipboard_text,
    clipboard_toast,
    text_type,
)
from orfeo.domain.language import Language


@pytest.mark.parametrize(
    ("offered", "chosen"),
    [
        (["text/html", "text/plain", "text/plain;charset=utf-8"], "text/plain;charset=utf-8"),
        (["TEXT", "STRING", "UTF8_STRING"], "UTF8_STRING"),
        (["text/plain;charset=UTF-8"], "text/plain;charset=UTF-8"),
        (["image/png", "text/plain"], "text/plain"),
        ([], Held.EMPTY),
        (["image/png", "text/html"], Held.IMAGE),
        (["text/html", "application/x-foo"], Held.OTHER),
        (["text/plain", "x-kde-passwordManagerHint"], Held.HIDDEN),
        (["--help", "text/plain;charset=utf-8; rm"], Held.OTHER),
    ],
)
def test_only_a_plain_text_type_is_read(offered: list[str], chosen: str | Held) -> None:
    assert text_type(offered) == chosen


@pytest.mark.parametrize(
    ("copied", "language", "text"),
    [
        (CopiedText("  hola\n\tmundo \n"), Language.ES, "Tienes copiado: «hola mundo»"),
        (CopiedText("hello"), Language.EN, "On your clipboard: “hello”"),
        (CopiedText(" \n "), Language.ES, "No tienes nada copiado."),
        (Held.EMPTY, Language.EN, "Your clipboard is empty."),
        (Held.IMAGE, Language.ES, "Tienes copiada una imagen."),
        (Held.IMAGE, Language.EN, "Your clipboard holds an image."),
        (Held.HIDDEN, Language.ES, "Tienes copiada una contraseña; no la muestro."),
        (Held.OTHER, Language.EN, "Your clipboard holds something that is not text."),
    ],
)
def test_what_is_copied_is_told_in_the_language_asked(
    copied: CopiedText | Held, language: Language, text: str
) -> None:
    assert clipboard_text(copied, language) == text


def test_long_text_is_cut_at_a_word_and_its_length_told() -> None:
    words = " ".join(["palabra"] * 60)
    told = clipboard_text(CopiedText(words), Language.ES)
    assert told.startswith("Tienes copiado: «palabra palabra")
    assert told.endswith(f"palabra…» ({len(words)} caracteres)")
    shown = told.removeprefix("Tienes copiado: «").split("»")[0]
    assert len(shown) <= MAX_CLIPBOARD_CHARS


def test_long_text_without_spaces_is_cut_anywhere() -> None:
    told = clipboard_text(CopiedText("x" * 500), Language.EN)
    assert told == f"On your clipboard: “{'x' * (MAX_CLIPBOARD_CHARS - 1)}…” (500 characters)"


@pytest.mark.parametrize(
    ("copied", "language", "toast"),
    [
        (
            CopiedText("  secreto\n"),
            Language.ES,
            "Tienes copiado un texto de 7 caracteres; no lo pongo en una notificación.",
        ),
        (
            CopiedText("x" * 500),
            Language.EN,
            "Your clipboard holds 500 characters of text; not put in a notification.",
        ),
        (CopiedText(" \n "), Language.ES, None),
        (Held.IMAGE, Language.EN, None),
        (Held.HIDDEN, Language.ES, None),
    ],
)
def test_the_toast_never_holds_the_copied_text(
    copied: CopiedText | Held, language: Language, toast: str | None
) -> None:
    assert clipboard_toast(copied, language) == toast
