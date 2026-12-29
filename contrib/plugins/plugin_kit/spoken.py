"""Numbers and dates as a reply says them, in Spanish or English."""

from datetime import date, datetime, timedelta, timezone, tzinfo
from decimal import ROUND_HALF_UP, Decimal

BOGOTA = timezone(timedelta(hours=-5), "America/Bogota")
"""Colombia keeps UTC-5 all year: a fixed offset needs no tz database."""

_MONTHS = {
    "es": (
        "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre"
        + " diciembre"
    ).split(),
    "en": [
        "January",
        "February",
        "March",
        "April",
        "May",
        "June",
        "July",
        "August",
        "September",
        "October",
        "November",
        "December",
    ],
}
_SEPARATORS = {"es": (".", ","), "en": (",", ".")}
"""Per language, the thousands separator and the decimal mark."""


def number(value: float | Decimal, lang: str, decimals: int = 2) -> str:
    """`value` rounded half up to `decimals` places, written as `lang` reads it:
    "3.630,89" in Spanish, "3,630.89" in English. A value that rounds to a whole number
    has no decimals ("18", never "18,00"); "-0" is "0"."""
    rounded = Decimal(str(value)).quantize(Decimal(1).scaleb(-decimals), ROUND_HALF_UP)
    if rounded == rounded.to_integral_value():
        rounded = rounded.quantize(Decimal(1))
    if rounded.is_zero():
        rounded = abs(rounded)
    thousands, mark = _SEPARATORS.get(lang, _SEPARATORS["en"])
    whole, _, fraction = f"{abs(rounded):f}".partition(".")
    grouped = f"{int(whole):,}".replace(",", thousands)
    sign = "-" if rounded < 0 else ""
    return f"{sign}{grouped}{mark}{fraction}" if fraction else f"{sign}{grouped}"


def today(zone: tzinfo, now: datetime | None = None) -> date:
    """The date in `zone`."""
    return (now or datetime.now(zone)).astimezone(zone).date()


def as_of(day: date, lang: str, now: date, *, close: bool = True) -> str:
    """How a reply says its data is not from `now`: "" when it is, else "al cierre del
    25 de noviembre" / "as of November 25 close", or without "close" for data that has
    none; the year only when it is not `now`'s."""
    if day == now:
        return ""
    month = _MONTHS.get(lang, _MONTHS["en"])[day.month - 1]
    if lang == "es":
        said = f"{day.day} de {month}" + (f" de {day.year}" if day.year != now.year else "")
        return f"al cierre del {said}" if close else f"con datos del {said}"
    said = f"{month} {day.day}" + (f", {day.year}" if day.year != now.year else "")
    return f"as of {said} close" if close else f"as of {said}"
