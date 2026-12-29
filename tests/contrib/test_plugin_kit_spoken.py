"""`plugin_kit.spoken` (D-155): numbers and dates as a reply says them."""

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from plugin_kit import BOGOTA, as_of, number, today


@pytest.mark.parametrize(
    ("value", "decimals", "es", "en"),
    [
        (3630.89, 2, "3.630,89", "3,630.89"),
        (3630.9, 2, "3.630,90", "3,630.90"),
        (18.0, 1, "18", "18"),
        (18.44, 1, "18,4", "18.4"),
        (2.675, 2, "2,68", "2.68"),
        (1234567.891, 0, "1.234.568", "1,234,568"),
        (0.5, 0, "1", "1"),
        (-1234.5, 2, "-1.234,50", "-1,234.50"),
        (-0.004, 2, "0", "0"),
        (Decimal("187.235"), 2, "187,24", "187.24"),
        (999.999, 2, "1.000", "1,000"),
    ],
)
def test_a_number_is_rounded_half_up_and_written_as_each_language_reads_it(
    value: float | Decimal, decimals: int, es: str, en: str
) -> None:
    assert (number(value, "es", decimals), number(value, "en", decimals)) == (es, en)


def test_an_unknown_language_reads_numbers_as_english() -> None:
    assert number(3630.89, "pt") == "3,630.89"


NOW = date(2026, 11, 26)


@pytest.mark.parametrize(
    ("day", "close", "es", "en"),
    [
        (date(2026, 11, 25), True, "al cierre del 25 de noviembre", "as of November 25 close"),
        (date(2026, 1, 2), False, "con datos del 2 de enero", "as of January 2"),
        (
            date(2025, 12, 31),
            True,
            "al cierre del 31 de diciembre de 2025",
            "as of December 31, 2025 close",
        ),
    ],
)
def test_data_not_from_today_says_when_it_is_from(day: date, close: bool, es: str, en: str) -> None:
    assert as_of(day, "es", NOW, close=close) == es
    assert as_of(day, "en", NOW, close=close) == en


def test_data_from_today_says_nothing_about_it() -> None:
    assert as_of(NOW, "es", NOW) == ""


def test_today_is_the_date_in_the_zone_given() -> None:
    late = datetime(2026, 11, 27, 3, 30, tzinfo=UTC)
    assert today(BOGOTA, now=late) == date(2026, 11, 26)
    assert today(UTC, now=late) == date(2026, 11, 27)
    assert BOGOTA.utcoffset(None).total_seconds() == -5 * 3600
