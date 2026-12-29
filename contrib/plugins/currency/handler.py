"""Exchange rates by voice (D-157), standard library only, with the shared kit (D-155).

Anything with Colombian pesos goes through the official TRM (USD to COP), from
datos.gov.co or else the Superfinanciera's own service; another currency against the
peso is crossed with the ECB's rate to the dollar, and said as approximate. A pair
without pesos uses the ECB's rates (Frankfurter), or else the fawazahmed0 currency API.
The Chilean peso and the Peruvian sol are not among the ECB's rates: they come from the
currency API alone, and are always said as approximate (D-160).
Commercial rates for the peso differ from the TRM by up to 3 %, so they are never used
for it.
"""

import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from plugin_kit import (
    BOGOTA,
    USER_AGENT,
    Attempt,
    Deadline,
    FetchError,
    Opener,
    PluginError,
    Request,
    Source,
    as_of,
    first_answer,
    get_json,
    number,
    reply,
    serve,
    today,
)
from plugin_kit.answer import Handler
from plugin_kit.web import Response

TRM_DATASET = "https://www.datos.gov.co/resource/32sa-8pi3.json"
TRM_SERVICE = (
    "https://www.superfinanciera.gov.co/SuperfinancieraWebServiceTRM"
    + "/TCRMServicesWebService/TCRMServicesWebService"
)
FRANKFURTER = "https://api.frankfurter.dev/v1/latest"
CURRENCY_API = "https://latest.currency-api.pages.dev/v1/currencies/usd.min.json"
CURRENCY_API_CDN = (
    "https://cdn.jsdelivr.net/npm/@fawazahmed0/currency-api@latest/v1/currencies/usd.min.json"
)

SOURCES = {
    "datos.gov.co": Source(
        "https://www.datos.gov.co/d/32sa-8pi3",
        "TRM, Superintendencia Financiera de Colombia (datos.gov.co, CC BY-SA 4.0)",
    ),
    "superfinanciera": Source(
        "https://www.superfinanciera.gov.co", "TRM, Superintendencia Financiera de Colombia"
    ),
    "frankfurter": Source("https://frankfurter.dev", "Frankfurter: ECB reference rates"),
    "currency-api": Source(
        "https://github.com/fawazahmed0/exchange-api", "Exchange API (fawazahmed0)"
    ),
}
SOURCES["currency-api (jsDelivr)"] = SOURCES["currency-api"]

_ENVELOPE = (
    '<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/"'
    + ' xmlns:act="http://action.trm.services.generic.action.superfinanciera.nexura.sc.com.co/">'
    + "<soapenv:Header/><soapenv:Body><act:queryTCRM>"
    + "<tcrmQueryAssociatedDate>{day}</tcrmQueryAssociatedDate>"
    + "</act:queryTCRM></soapenv:Body></soapenv:Envelope>"
)


@dataclass(frozen=True, slots=True)
class Name:
    """A currency as a reply says it: one unit, then the singular and the plural."""

    one: str
    singular: str
    plural: str


NAMES: dict[str, dict[str, Name]] = {
    "USD": {
        "es": Name("un dólar", "dólar", "dólares"),
        "en": Name("one dollar", "dollar", "dollars"),
    },
    "EUR": {"es": Name("un euro", "euro", "euros"), "en": Name("one euro", "euro", "euros")},
    "COP": {"es": Name("un peso", "peso", "pesos"), "en": Name("one peso", "peso", "pesos")},
    "GBP": {
        "es": Name("una libra esterlina", "libra esterlina", "libras esterlinas"),
        "en": Name("one pound", "pound", "pounds"),
    },
    "JPY": {"es": Name("un yen", "yen", "yenes"), "en": Name("one yen", "yen", "yen")},
    "BRL": {"es": Name("un real", "real", "reales"), "en": Name("one real", "real", "reais")},
    "MXN": {
        "es": Name("un peso mexicano", "peso mexicano", "pesos mexicanos"),
        "en": Name("one Mexican peso", "Mexican peso", "Mexican pesos"),
    },
    "CAD": {
        "es": Name("un dólar canadiense", "dólar canadiense", "dólares canadienses"),
        "en": Name("one Canadian dollar", "Canadian dollar", "Canadian dollars"),
    },
    "CHF": {
        "es": Name("un franco suizo", "franco suizo", "francos suizos"),
        "en": Name("one Swiss franc", "Swiss franc", "Swiss francs"),
    },
    "CNY": {"es": Name("un yuan", "yuan", "yuanes"), "en": Name("one yuan", "yuan", "yuan")},
    "AUD": {
        "es": Name("un dólar australiano", "dólar australiano", "dólares australianos"),
        "en": Name("one Australian dollar", "Australian dollar", "Australian dollars"),
    },
    "CLP": {
        "es": Name("un peso chileno", "peso chileno", "pesos chilenos"),
        "en": Name("one Chilean peso", "Chilean peso", "Chilean pesos"),
    },
    "PEN": {
        "es": Name("un sol peruano", "sol peruano", "soles peruanos"),
        "en": Name("one Peruvian sol", "Peruvian sol", "Peruvian soles"),
    },
}
COLOMBIAN = {
    "es": Name("un peso colombiano", "peso colombiano", "pesos colombianos"),
    "en": Name("one Colombian peso", "Colombian peso", "Colombian pesos"),
}
OTHER_PESOS = frozenset({"MXN", "CLP"})
MARKET_ONLY = frozenset({"CLP", "PEN"})
"""Not among the ECB's reference rates: only the currency API has them, a market rate.
The Argentine peso is left out on purpose: its official rate is far from what it
trades at (D-160)."""
HOME = "COP"
SETTINGS = frozenset({"home"})
SCALES = {"1000": 1000, "1000000": 1_000_000}
"""The `scale` slot's values: "mil", "millones"."""
SCALE_WORDS = {
    "": 1,
    "k": 1000,
    "mil": 1000,
    "thousand": 1000,
    "millón": 1_000_000,
    "millon": 1_000_000,
    "millones": 1_000_000,
    "million": 1_000_000,
    "millions": 1_000_000,
}
LARGEST = Decimal(10) ** 12
SMALLEST_RATE = Decimal("0.01")
"""Below this, a rate is said the other way round: "one dollar is 3,630.89 pesos",
not "one peso is 0.0003 dollars"."""


@dataclass(frozen=True, slots=True)
class Trm:
    """The official USD to COP rate, and the days it is in force (one row spans a
    weekend or a Colombian or US holiday)."""

    value: Decimal
    since: date
    until: date


@dataclass(frozen=True, slots=True)
class Rates:
    """Units of each currency per US dollar, and the day they are from."""

    per_usd: dict[str, Decimal]
    day: date
    ecb: bool


@dataclass(frozen=True, slots=True)
class Quote:
    """One unit of a currency in another, and what it came from."""

    rate: Decimal
    trm: Trm | None
    rates: Rates | None
    sources: tuple[Source, ...]

    @property
    def crossed(self) -> bool:
        """Pesos against a currency other than the dollar: TRM and another source."""
        return self.trm is not None and self.rates is not None

    @property
    def approximate(self) -> bool:
        """Said "aproximadamente": crossed with the TRM, or a market-only currency."""
        return self.crossed or (
            self.rates is not None and bool(self.rates.per_usd.keys() & MARKET_ONLY)
        )


class Unpublished(Exception):  # noqa: N818 - the TRM asked for is not out yet
    """The TRM for the day asked has not been published; `source` said so."""

    def __init__(self, source: Source) -> None:
        super().__init__("not published")
        self.source: Source = source


def _said(lang: str, es: str, en: str) -> str:
    return es if lang == "es" else en


# --- settings ----------------------------------------------------------------------


def home_currency(request: Request) -> str:
    """`[plugins.config.currency] home`, COP unless set; every problem at once."""
    lang = request.lang
    problems = [
        _said(lang, f"no conozco el ajuste «{key}»", f"unknown setting '{key}'")
        for key in sorted(request.settings.keys() - SETTINGS)
    ]
    home = request.settings.get("home", HOME)
    code = home.strip().upper() if isinstance(home, str) else ""
    if code not in NAMES:
        known = ", ".join(sorted(NAMES))
        problems.append(
            _said(lang, f"home debe ser uno de {known}", f"home must be one of {known}")
        )
    if problems:
        where = "[plugins.config.currency]"
        raise PluginError(
            _said(lang, f"Revisa {where}: ", f"Check {where}: ") + "; ".join(problems)
        )
    return code


# --- sources -----------------------------------------------------------------------


def urlopen(request: urllib.request.Request, *, timeout: float) -> Response:
    # Only this module's own https constants are ever opened.
    return cast("Response", urllib.request.urlopen(request, timeout=timeout))  # noqa: S310


def _table(data: object) -> dict[str, object]:
    if not isinstance(data, dict):
        raise TypeError("not a JSON object")
    return cast("dict[str, object]", data)


def _positive(raw: object) -> Decimal:
    if isinstance(raw, bool) or not isinstance(raw, str | int | float):
        raise TypeError("not a number")
    try:
        value = Decimal(str(raw))
    except InvalidOperation as failed:
        raise ValueError("not a number") from failed
    if not value.is_finite() or value <= 0:
        raise ValueError("not a positive number")
    return value


def _day(raw: object) -> date:
    """A date from "2026-11-26T00:00:00.000" or "2026-11-26T00:00:00-05:00": the
    sources give Bogotá's local date."""
    return date.fromisoformat(str(raw)[:10])


def _checked(trm: Trm, day: date, now: date) -> Trm | None:
    """The TRM if in force on `day`; None for a later day not yet published, which a
    source answers with the last one it has."""
    if trm.since <= day <= trm.until:
        return trm
    if day > now and trm.until < day:
        return None
    raise LookupError("no TRM for the day")


def from_datos(day: date, now: date, left: float, opener: Opener) -> Trm | None:
    at = f"{day.isoformat()}T00:00:00"
    rows = get_json(
        TRM_DATASET,
        params={
            "$where": f"vigenciadesde<='{at}' AND vigenciahasta>='{at}'",
            "$order": "vigenciadesde DESC",
            "$limit": "1",
        },
        timeout=left,
        opener=opener,
    )
    if not isinstance(rows, list):
        raise TypeError("not a list")
    if not rows:
        if day > now:
            return None
        raise LookupError("no TRM row")
    row = _table(cast("list[object]", rows)[0])
    trm = Trm(_positive(row["valor"]), _day(row["vigenciadesde"]), _day(row["vigenciahasta"]))
    return _checked(trm, day, now)


def _post_xml(url: str, body: str, *, timeout: float, opener: Opener) -> str:
    """The kit speaks JSON; the Superfinanciera's service speaks SOAP. The same rules:
    a timeout, the kit's User-Agent, every failure a `FetchError` naming the host."""
    host = urllib.parse.urlsplit(url).hostname or "?"
    headers = {
        "User-Agent": USER_AGENT,
        "Content-Type": "text/xml; charset=utf-8",
        "SOAPAction": '""',
    }
    request = urllib.request.Request(url, data=body.encode(), headers=headers, method="POST")  # noqa: S310
    try:
        response = opener(request, timeout=timeout)
        status = response.status
        text = response.read().decode()
    except urllib.error.HTTPError as failed:
        raise FetchError(f"{host}: HTTP {failed.code}") from failed
    except (OSError, ValueError) as failed:
        raise FetchError(f"{host}: {type(failed).__name__}") from failed
    if not 200 <= status < 300:
        raise FetchError(f"{host}: HTTP {status}")
    return text


def _element(xml: str, tag: str) -> str:
    found = re.search(rf"<{tag}>([^<]*)</{tag}>", xml)
    if found is None:
        raise LookupError(tag)
    return found[1]


def from_superfinanciera(day: date, now: date, left: float, opener: Opener) -> Trm | None:
    xml = _post_xml(TRM_SERVICE, _ENVELOPE.format(day=day.isoformat()), timeout=left, opener=opener)
    trm = Trm(
        _positive(_element(xml, "value")),
        _day(_element(xml, "validityFrom")),
        _day(_element(xml, "validityTo")),
    )
    return _checked(trm, day, now)


def from_frankfurter(codes: list[str], left: float, opener: Opener) -> Rates:
    data = _table(
        get_json(
            FRANKFURTER,
            params={"base": "USD", "symbols": ",".join(codes)},
            timeout=left,
            opener=opener,
        )
    )
    rates = _table(data["rates"])
    return Rates({code: _positive(rates[code]) for code in codes}, _day(data["date"]), ecb=True)


def from_currency_api(url: str, codes: list[str], left: float, opener: Opener) -> Rates:
    data = _table(get_json(url, timeout=left, opener=opener))
    usd = _table(data["usd"])
    return Rates(
        {code: _positive(usd[code.lower()]) for code in codes}, _day(data["date"]), ecb=False
    )


def quote(base: str, target: str, day: date, now: date, opener: Opener) -> Quote:
    """One `base` in `target` on `day`, every source within one deadline. Raises
    `Unpublished` for a TRM not yet out, `AllFailed` when no source answered."""
    deadline = Deadline()
    trm: Trm | None = None
    sources: list[Source] = []
    if "COP" in {base, target}:
        official = first_answer(
            [
                Attempt("datos.gov.co", lambda left: from_datos(day, now, left, opener)),
                Attempt(
                    "superfinanciera", lambda left: from_superfinanciera(day, now, left, opener)
                ),
            ],
            deadline,
        )
        if official.value is None:
            raise Unpublished(SOURCES[official.source])
        trm = official.value
        sources.append(SOURCES[official.source])
    rates: Rates | None = None
    codes = sorted({base, target} - {"USD", "COP"})
    if codes:
        ecb = (
            []
            if MARKET_ONLY & set(codes)
            else [Attempt("frankfurter", lambda left: from_frankfurter(codes, left, opener))]
        )
        found = first_answer(
            [
                *ecb,
                Attempt(
                    "currency-api",
                    lambda left: from_currency_api(CURRENCY_API, codes, left, opener),
                ),
                Attempt(
                    "currency-api (jsDelivr)",
                    lambda left: from_currency_api(CURRENCY_API_CDN, codes, left, opener),
                ),
            ],
            deadline,
        )
        rates = found.value
        sources.append(SOURCES[found.source])
    per_usd = {
        "USD": Decimal(1),
        **({} if trm is None else {"COP": trm.value}),
        **({} if rates is None else rates.per_usd),
    }
    return Quote(per_usd[target] / per_usd[base], trm, rates, tuple(sources))


# --- replies -----------------------------------------------------------------------


def _date(day: date, lang: str, now: date) -> str:
    """ "27 de noviembre" / "November 27", the year only when it is not this one."""
    said = as_of(day, lang, now, close=False)
    return said.removeprefix("con datos del ").removeprefix("as of ")


def _names(code: str, lang: str, other: str) -> Name:
    """A currency's name; the Colombian peso's in full beside another peso, so "un peso
    chileno" is never "3,50 pesos" alone."""
    if code == "COP" and other in OTHER_PESOS:
        return COLOMBIAN[lang if lang == "es" else "en"]
    return NAMES[code][lang if lang == "es" else "en"]


def _name(code: str, lang: str, value: Decimal, other: str) -> str:
    name = _names(code, lang, other)
    return name.singular if value == 1 else name.plural


def _one(code: str, lang: str, other: str) -> str:
    one = _names(code, lang, other).one
    return one[0].upper() + one[1:]


def _amount_said(value: Decimal, lang: str) -> str:
    return number(value, lang, 0 if value >= 10_000 else 2)


def _rate_said(value: Decimal, lang: str) -> str:
    """Two decimals from 10 up, else up to four: "1,306", never "1,3060"."""
    if value >= 10:
        return number(value, lang)
    exponent = value.quantize(Decimal("0.0001")).normalize().as_tuple().exponent
    return number(value, lang, max(2, -exponent if isinstance(exponent, int) else 4))


def _basis(found: Quote, lang: str, day: date, now: date) -> str:
    """What the figure rests on: ", con la TRM de hoy y la tasa del BCE del 25 de
    noviembre" / ", from today's TRM and the ECB rate of November 25"."""
    parts: list[str] = []
    tomorrow = day > now
    if found.trm is not None:
        parts.append(
            _said(
                lang,
                "la TRM de mañana" if tomorrow else "la TRM de hoy",
                "tomorrow's TRM" if tomorrow else "today's TRM",
            )
        )
    if found.rates is not None:
        rates = found.rates
        part = _said(
            lang,
            "la tasa del BCE" if rates.ecb else "la tasa de mercado",
            "the ECB rate" if rates.ecb else "the market rate",
        )
        if rates.day != now:
            part += _said(lang, " del ", " of ") + _date(rates.day, lang, now)
        parts.append(part)
    return _said(lang, ", con ", ", from ") + _said(lang, " y ", " and ").join(parts)


def _trm_said(trm: Trm, lang: str, day: date, now: date) -> str:
    """ "La TRM de hoy es 3.630,89 pesos, vigente hasta el 30 de noviembre"."""
    value = number(trm.value, lang)
    tomorrow = day > now
    if lang == "es":
        said = f"La TRM de {'mañana' if tomorrow else 'hoy'} es {value} pesos"
        if trm.until > day:
            said += f", vigente hasta el {_date(trm.until, lang, now)}"
    else:
        said = f"{'Tomorrow' if tomorrow else 'Today'}'s TRM is {value} pesos"
        if trm.until > day:
            said += f", in force until {_date(trm.until, lang, now)}"
    return said + "."


def _other(code: str, home: str) -> str:
    """The currency to say `code` in when none was named: the home currency, or the
    dollar (the euro for the dollar) when `code` is the home currency."""
    if code != home:
        return home
    return "USD" if home != "USD" else "EUR"


def _pair(request: Request, home: str) -> tuple[str, str]:
    base = request.text("currency")
    if base is None:
        return "USD", "COP"
    target = request.text("target")
    if target is None or target == base:
        target = _other(base, home)
    return base, target


def _amount(request: Request) -> Decimal:
    lang = request.lang
    amount = request.slots.get("amount")
    if isinstance(amount, int) and not isinstance(amount, bool):
        return Decimal(amount) * SCALES.get(request.text("scale") or "", 1)
    said = request.text("quantity")
    value = None if said is None else quantity(said)
    if value is None:
        raise PluginError(
            _said(lang, "No entendí la cantidad.", "I didn't catch the amount.")
            if said is None
            else _said(
                lang, f"No entendí la cantidad «{said}».", f"I didn't get the amount '{said}'."
            )
        )
    return value


_QUANTITY = re.compile(r"(?P<digits>\d+(?:[.,]\d+)*)\s*(?P<scale>\D*)")


def quantity(said: str) -> Decimal | None:
    """An amount as speech recognition writes it: "200.000", "1,000", "2,5", "1.5
    million", "200 mil". A mark followed by three digits, or used twice, groups
    thousands; otherwise it is the decimal mark, so "1.5" and "2,5" read alike."""
    found = _QUANTITY.fullmatch(said.casefold().strip(" $"))
    if found is None:
        return None
    scale = SCALE_WORDS.get(found["scale"].strip().removesuffix(" de"))
    value = _digits(found["digits"])
    if scale is None or value is None:
        return None
    value *= scale
    return value if 0 < value <= LARGEST else None


def _digits(text: str) -> Decimal | None:
    marks = [mark for mark in text if mark in ".,"]
    if not marks:
        return Decimal(text)
    if len(set(marks)) == 2:
        decimal = marks[-1]
        whole, _, fraction = text.rpartition(decimal)
        grouping = whole.replace("." if decimal == "," else ",", "")
        if decimal in grouping:
            return None
        return Decimal(f"{grouping}.{fraction}")
    groups = text.split(marks[0])
    if len(groups) == 2 and len(groups[1]) != 3:
        return Decimal(".".join(groups))
    if any(len(group) != 3 for group in groups[1:]):
        return None
    return Decimal("".join(groups))


def _dated(base: str, target: str, now: datetime) -> date:
    """The TRM is dated in Bogotá; any other pair, where the user is."""
    return today(BOGOTA, now) if "COP" in {base, target} else now.date()


def rate(request: Request, opener: Opener, now: datetime) -> dict[str, object]:
    home = home_currency(request)
    lang = request.lang
    tomorrow = request.text("day") == "tomorrow"
    base, target = _pair(request, home)
    day_now = _dated(base, target, now)
    day = day_now + timedelta(days=1) if tomorrow else day_now
    if tomorrow and "COP" not in {base, target}:
        raise PluginError(
            _said(
                lang,
                "Solo la TRM se publica con un día de anticipación.",
                "Only the TRM is published a day ahead.",
            )
        )
    try:
        found = quote(base, target, day, day_now, opener)
    except Unpublished as unpublished:
        said = _said(
            lang,
            "La TRM de mañana aún no está publicada; suele salir hacia las 6 de la tarde.",
            "Tomorrow's TRM isn't published yet; it usually comes out around 6 p.m.",
        )
        return reply(said, [unpublished.source])
    value = found.rate
    if value < SMALLEST_RATE:
        base, target, value = target, base, 1 / value
    if (base, target) == ("USD", "COP") and found.trm is not None:
        return reply(_trm_said(found.trm, lang, day, day_now), found.sources)
    about = _said(lang, "aproximadamente ", "about ") if found.approximate else ""
    figure = f"{about}{_rate_said(value, lang)} {_name(target, lang, value, base)}"
    one = _one(base, lang, target)
    said = _said(lang, f"{one} equivale a {figure}", f"{one} is {figure}")
    return reply(said + _basis(found, lang, day, day_now) + ".", found.sources)


def convert(request: Request, opener: Opener, now: datetime) -> dict[str, object]:
    home = home_currency(request)
    lang = request.lang
    amount = _amount(request)
    if request.text("currency") is None:
        raise PluginError(
            _said(
                lang,
                "¿De qué moneda? Por ejemplo: «50 euros en pesos».",
                "Which currency? For example: '50 euros in pesos'.",
            )
        )
    base, target = _pair(request, home)
    day_now = _dated(base, target, now)
    found = quote(base, target, day_now, day_now, opener)
    result = amount * found.rate
    about = _said(lang, "aproximadamente ", "about ") if found.approximate else ""
    given = f"{number(amount, lang)} {_name(base, lang, amount, target)}"
    figure = f"{about}{_amount_said(result, lang)} {_name(target, lang, result, base)}"
    verb = _said(lang, "equivale a" if amount == 1 else "equivalen a", "is")
    said = f"{given} {verb} {figure}" + _basis(found, lang, day_now, day_now) + "."
    return reply(said, found.sources)


def handlers(
    opener: Opener = urlopen, clock: Callable[[], datetime] = lambda: datetime.now().astimezone()
) -> Mapping[str, Handler]:
    return {
        "currency:rate": lambda request: rate(request, opener, clock()),
        "currency:convert": lambda request: convert(request, opener, clock()),
    }


if __name__ == "__main__":
    serve(handlers())
