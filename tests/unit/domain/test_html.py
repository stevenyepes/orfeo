"""HTML as the plain text a model reads (D-182)."""

import pytest

from orfeo.domain.html import html_text


@pytest.mark.parametrize(
    ("markup", "text"),
    [
        ("<p>Hola&nbsp;Ana</p><p>¿Firmas?</p>", "Hola Ana\n¿Firmas?"),
        ("<head><title>T</title><style>p{}</style></head><body>Cuerpo</body>", "Cuerpo"),
        ("<script>alert(1)</script>Visible", "Visible"),
        ("uno<br>dos<br/>  tres   cuatro", "uno\ndos\ntres cuatro"),
        ("Texto plano\n\n\ncon líneas", "Texto plano\ncon líneas"),
        ("<p>sin cerrar <b>negrita", "sin cerrar negrita"),
        ("&lt;b&gt; no es etiqueta &amp; ya", "<b> no es etiqueta & ya"),
        ("<!DOCTYPE html><div><div>anidado</div></div>", "anidado"),
        ("", ""),
    ],
)
def test_html_reads_as_the_text_it_shows(markup: str, text: str) -> None:
    assert html_text(markup) == text


def test_a_style_left_open_hides_only_what_follows_it() -> None:
    assert html_text("antes<style>p {}") == "antes"
