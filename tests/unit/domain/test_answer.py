from datetime import timedelta

import pytest

from orfeo.domain.answer import (
    FOLLOW_UP_WINDOW,
    MAX_ANSWER_CHARS,
    MAX_LONG_ANSWER_CHARS,
    Exchange,
    glance,
    long_answer,
    short_answer,
)
from tests.fakes import START


def test_a_short_answer_comes_back_on_one_line_without_marks() -> None:
    assert short_answer("  La capital es\n**Canberra**.  ") == "La capital es Canberra."
    assert short_answer("Use `ls -l`.") == "Use ls -l."


def test_an_answer_within_the_limit_is_kept_whole() -> None:
    text = "x" * MAX_ANSWER_CHARS
    assert short_answer(text) == text


def test_a_long_answer_ends_after_its_last_whole_sentence() -> None:
    first = "Canberra is the capital of Australia. "
    second = "It was chosen as a compromise between Sydney and Melbourne. "
    text = first + second + "A third sentence " * 20
    assert short_answer(text, limit=len(first + second) + 10) == (first + second).strip()


def test_without_a_sentence_end_late_enough_it_ends_at_a_word() -> None:
    text = "Sí. " + "palabra " * 60
    answer = short_answer(text, limit=50)
    assert answer.endswith("palabra…")
    assert len(answer) <= 50


@pytest.mark.parametrize("limit", [10, 11, 25])
def test_a_cut_answer_never_exceeds_the_limit(limit: int) -> None:
    answer = short_answer("a" * 100, limit=limit)
    assert len(answer) == limit
    assert answer.endswith("…")


# --- long answers (D-094) ---------------------------------------------------------------


def test_a_long_answer_keeps_its_markdown_and_evens_out_blank_lines() -> None:
    text = "  Canberra.\r\n\r\n\r\n### Why  \n\n*   **Compromise**\n*   `ACT`\n \n\n"
    assert long_answer(text) == "Canberra.\n\n### Why\n\n*   **Compromise**\n*   `ACT`"


def test_a_long_answer_within_the_limit_is_kept_whole() -> None:
    text = "x" * MAX_LONG_ANSWER_CHARS
    assert long_answer(text) == text


def test_a_long_answer_too_long_ends_after_its_last_whole_paragraph() -> None:
    first, second = "a" * 60 + ".", "- " + "b " * 30 + "c"
    text = f"{first}\n\n{second}\n\n" + "d " * 100
    assert long_answer(text, limit=len(f"{first}\n\n{second}") + 10) == f"{first}\n\n{second}"


def test_without_a_late_paragraph_end_it_ends_after_a_sentence() -> None:
    text = "Short.\n\n" + "A sentence of words. " * 10
    answer = long_answer(text, limit=120)
    assert answer.endswith("words.")
    assert len(answer) <= 120


def test_without_a_late_sentence_end_it_ends_at_a_word() -> None:
    answer = long_answer("palabra " * 100, limit=50)
    assert answer.endswith("palabra…")
    assert len(answer) <= 50


def test_latex_becomes_text_the_panel_can_show() -> None:
    text = (
        "Agua ($\\text{H}_2\\text{O}$) y $\\mathrm{C}_6\\text{H}_{12}\\text{O}_6$; "
        "$E = mc^2$, $3 \\times 4 \\approx 12$.\n"
        "$$\n6\\text{CO}_2 + 6\\text{H}_2\\text{O} \\rightarrow "
        "\\text{C}_6\\text{H}_{12}\\text{O}_6\n$$\n"
        "Fin."
    )
    assert long_answer(text) == (
        "Agua (H₂O) y C₆H₁₂O₆; E = mc², 3 \u00d7 4 ≈ 12.\n\n6CO₂ + 6H₂O → C₆H₁₂O₆\n\nFin."
    )


def test_dollars_without_tex_between_them_are_prices() -> None:
    assert long_answer("Cuesta $5 o $10.") == "Cuesta $5 o $10."


def test_a_glance_is_the_plain_start_of_a_long_answer() -> None:
    text = "# Canberra\n\nIs the **capital**.\n\n- one\n* two\n1. three\n> quoted\n\n" + "x " * 300
    seen = glance(text)
    assert seen.startswith("Canberra Is the capital. one two three quoted x x")
    assert len(seen) <= MAX_ANSWER_CHARS


def test_an_exchange_is_current_for_five_minutes() -> None:
    exchange = Exchange("¿capital de Australia?", "Canberra.", START)
    assert exchange.current(START + FOLLOW_UP_WINDOW - timedelta(seconds=1))
    assert not exchange.current(START + FOLLOW_UP_WINDOW)
    assert timedelta(minutes=5) == FOLLOW_UP_WINDOW
