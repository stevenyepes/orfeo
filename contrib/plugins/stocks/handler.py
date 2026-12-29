"""Stock quotes by voice (D-162), standard library only, with the shared kit (D-155).

One source, Twelve Data's `/quote`, with the user's free Basic key (D-161): US stocks
and ETFs, forex and crypto. A name is looked up in a watchlist (built in, extended by
`[plugins.config.stocks] watchlist`); an index is said through the ETF that tracks it,
and a Colombian company through its New York ADR, in dollars. The key goes in the
`Authorization` header, never in a URL, and no message carries it.
"""

import difflib
import json
import re
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import cast

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from plugin_kit import (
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
    number,
    reply,
    serve,
)
from plugin_kit.answer import Handler
from plugin_kit.web import Response

QUOTE = "https://api.twelvedata.com/quote"
HOME_PAGE = "https://twelvedata.com"
SETTINGS = frozenset({"api_key", "watchlist"})
ENTRY_KEYS = frozenset({"symbol", "aliases", "note"})
WHERE = "[plugins.config.stocks]"
_SYMBOL = re.compile(r"[A-Z0-9][A-Z0-9.:/-]{0,19}")
FUZZY_CUTOFF = 0.8
"""difflib's ratio a name said must reach to be taken for one in the watchlist:
"envidia" is NVIDIA (0.92), "beta" is not Meta (0.75)."""
FUZZY_SHORTEST = 4
"""A shorter name must be said exactly: three letters are too easily another's."""


def _said(lang: str, es: str, en: str) -> str:
    return es if lang == "es" else en


@dataclass(frozen=True, slots=True)
class Listing:
    """What a name is quoted as: the name a reply says, the symbol asked for, and how
    the symbol stands for it ("en su ADR de Nueva York"), per language."""

    name: str
    symbol: str
    note: Mapping[str, str]
    aliases: tuple[str, ...] = ()
    article: Mapping[str, str] | None = None
    """"el" / "the", for a name said with one: "El S&P 500"."""

    def subject(self, lang: str) -> str:
        article = (self.article or {}).get(lang, "")
        name = f"{article} {self.name}" if article else self.name
        note = self.note.get(lang) or self.note.get("*", "")
        said = f"{name}, {note}," if note else name
        return said[0].upper() + said[1:]


def _adr(name: str, symbol: str, *aliases: str) -> Listing:
    note = {"es": "en su ADR de Nueva York", "en": "through its New York ADR"}
    return Listing(name, symbol, note, aliases)


def _etf(name: str, symbol: str, *aliases: str) -> Listing:
    note = {
        "es": f"por el {symbol}, el ETF que lo sigue",
        "en": f"through {symbol}, the ETF that tracks it",
    }
    return Listing(name, symbol, note, aliases, {"es": "el", "en": "the"})


def _plain(name: str, symbol: str, *aliases: str) -> Listing:
    return Listing(name, symbol, {}, aliases)


DEFAULTS = (
    _plain("Apple", "AAPL", "apple"),
    _plain("Microsoft", "MSFT", "microsoft"),
    _plain("NVIDIA", "NVDA", "nvidia", "envidia", "en vidia"),
    _plain("Alphabet", "GOOGL", "alphabet", "google"),
    _plain("Amazon", "AMZN", "amazon", "amazon com"),
    _plain("Tesla", "TSLA", "tesla"),
    _plain("Meta", "META", "meta", "meta platforms", "facebook"),
    _plain("Netflix", "NFLX", "netflix"),
    _etf(
        "S&P 500",
        "SPY",
        "s p 500",
        "sp 500",
        "s and p 500",
        "s y p 500",
        "s p",
        "standard and poors 500",
        "standard and poor s 500",
        "ese and pi 500",
        "ese y pe 500",
    ),
    _etf("Nasdaq 100", "QQQ", "nasdaq", "nasdaq 100"),
    _etf("Dow Jones", "DIA", "dow jones", "dow", "dow jones industrial average"),
    _plain("Bitcoin", "BTC/USD", "bitcoin", "btc"),
    _plain("Ethereum", "ETH/USD", "ethereum", "ether", "eth"),
    _adr("Ecopetrol", "EC", "ecopetrol"),
    _adr("Grupo Cibest (Bancolombia)", "CIB", "grupo cibest", "cibest", "bancolombia"),
    _adr("Grupo Aval", "AVAL", "grupo aval", "aval"),
    _adr("Tecnoglass", "TGLS", "tecnoglass"),
)
"""The free Basic plan covers US stocks and ETFs, forex and crypto in real time, not
indices: the S&P 500, the Nasdaq 100 and the Dow Jones are said through the ETF that
tracks each. The Colombian companies are their ADRs on the New York Stock Exchange."""

LOCAL_ONLY = {
    "isa": "ISA",
    "interconexion electrica": "ISA",
    "grupo sura": "Grupo Sura",
    "sura": "Grupo Sura",
    "grupo de inversiones suramericana": "Grupo Sura",
    "grupo argos": "Grupo Argos",
    "argos": "Grupo Argos",
    "cementos argos": "Cementos Argos",
    "davivienda": "Davivienda",
    "grupo davivienda": "Davivienda",
    "geb": "el Grupo Energía Bogotá",
    "grupo energia bogota": "el Grupo Energía Bogotá",
    "celsia": "Celsia",
    "nutresa": "Nutresa",
    "grupo nutresa": "Nutresa",
    "colcap": "el COLCAP",
    "msci colcap": "el COLCAP",
}
"""Colombian names with no ADR in New York: they trade on the Bolsa de Colombia
alone, which the free source does not cover."""

_PREFIXES = (
    "la accion de",
    "las acciones de",
    "la accion",
    "las acciones",
    "accion de",
    "acciones de",
    "la cotizacion de",
    "cotizacion de",
    "el precio de",
    "precio de",
    "the stock of",
    "shares of",
    "stock of",
    "la",
    "el",
    "los",
    "las",
    "the",
)
_SUFFIXES = (
    "en la bolsa",
    "en bolsa",
    "stock price",
    "share price",
    "stock",
    "stocks",
    "shares",
    "share",
    "hoy",
    "today",
    "ahora",
    "now",
    "inc",
    "corp",
)
_ON_THE_BVC = (
    "en la bolsa de valores de colombia",
    "en la bolsa de colombia",
    "en la bolsa colombiana",
    "en la bvc",
    "en bvc",
    "en pesos",
    "on the colombian stock exchange",
    "on the colombian exchange",
    "on the bvc",
    "in pesos",
)
"""How a question names the Bolsa de Colombia, normalized: the source does not reach
it, which the reply says before the ADR (D-162)."""
CURRENCIES = {
    "USD": ("dólares", "dollars"),
    "EUR": ("euros", "euros"),
    "COP": ("pesos", "pesos"),
    "GBP": ("libras esterlinas", "pounds"),
    "CAD": ("dólares canadienses", "Canadian dollars"),
}


def normalized(text: str) -> str:
    """`text` as names are compared: no case, accents or punctuation, and none of
    the words around a name ("la acción de", "stock", "hoy")."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    words = re.sub(r"[^0-9a-z]+", " ", plain.casefold()).strip()
    changed = True
    while changed and words:
        changed = False
        for prefix in _PREFIXES:
            if words.startswith(f"{prefix} "):
                words, changed = words[len(prefix) + 1 :], True
        for suffix in _SUFFIXES:
            if words.endswith(f" {suffix}"):
                words, changed = words[: -len(suffix) - 1], True
    return words


def on_the_bvc(said: str) -> tuple[str, bool]:
    """`said` without the words that name the Bolsa de Colombia, and whether it had them."""
    key = normalized(said)
    for marker in _ON_THE_BVC:
        if key.endswith(f" {marker}"):
            return key[: -len(marker) - 1], True
    return said, False


# --- settings ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Settings:
    api_key: str
    names: Mapping[str, Listing]
    """Each name said, normalized, to what it is quoted as."""


def read_settings(request: Request) -> Settings:
    """`[plugins.config.stocks]`: `api_key` (a secret, D-161) and `watchlist`; every
    problem at once, none saying the key."""
    lang = request.lang
    settings = request.settings
    problems = [
        _said(lang, f"no conozco el ajuste «{key}»", f"unknown setting '{key}'")
        for key in sorted(settings.keys() - SETTINGS)
    ]
    key = settings.get("api_key")
    if not isinstance(key, str) or not key.strip():
        problems.append(
            _said(
                lang,
                "falta api_key, tu clave de Twelve Data (mira el README)",
                "api_key, your Twelve Data key, is missing (see the README)",
            )
        )
    listings, found = _watchlist(settings.get("watchlist", {}), lang)
    problems.extend(found)
    if problems:
        raise PluginError(
            _said(lang, f"Revisa {WHERE}: ", f"Check {WHERE}: ") + "; ".join(problems)
        )
    return Settings(str(key).strip(), _names((*DEFAULTS, *listings)))


def _watchlist(raw: object, lang: str) -> tuple[list[Listing], list[str]]:
    if not isinstance(raw, dict):
        return [], [_said(lang, "watchlist debe ser una tabla", "watchlist must be a table")]
    listings: list[Listing] = []
    problems: list[str] = []
    for name, entry in cast("dict[str, object]", raw).items():
        where = f"watchlist.{name}"
        if not normalized(name):
            problems.append(_said(lang, f"{where}: nombre vacío", f"{where}: empty name"))
            continue
        if not isinstance(entry, dict):
            problems.append(
                _said(
                    lang,
                    f"{where} debe ser una tabla con symbol",
                    f"{where} must be a table with a symbol",
                )
            )
            continue
        table = cast("dict[str, object]", entry)
        problems.extend(
            _said(lang, f"{where}: no conozco «{key}»", f"{where}: unknown key '{key}'")
            for key in sorted(table.keys() - ENTRY_KEYS)
        )
        symbol = table.get("symbol")
        if not isinstance(symbol, str) or not _SYMBOL.fullmatch(symbol.strip().upper()):
            problems.append(
                _said(
                    lang,
                    f"{where}.symbol debe ser un símbolo como «AAPL» o «BTC/USD»",
                    f"{where}.symbol must be a symbol such as 'AAPL' or 'BTC/USD'",
                )
            )
        aliases = table.get("aliases", [])
        alias_list = cast("list[object]", aliases) if isinstance(aliases, list) else None
        if alias_list is None or not all(isinstance(a, str) and normalized(a) for a in alias_list):
            problems.append(
                _said(
                    lang,
                    f"{where}.aliases debe ser una lista de nombres",
                    f"{where}.aliases must be a list of names",
                )
            )
        note = table.get("note", "")
        if not isinstance(note, str):
            problems.append(
                _said(lang, f"{where}.note debe ser texto", f"{where}.note must be text")
            )
        if isinstance(symbol, str) and alias_list is not None and isinstance(note, str):
            listings.append(
                Listing(
                    name.strip(),
                    symbol.strip().upper(),
                    {"*": note.strip()},
                    tuple(str(a) for a in alias_list),
                )
            )
    return listings, problems


def _names(listings: tuple[Listing, ...]) -> dict[str, Listing]:
    """Later listings win: the user's watchlist over the built-in one."""
    names: dict[str, Listing] = {}
    for listing in listings:
        for said in (listing.name, *listing.aliases):
            if key := normalized(said):
                names[key] = listing
    return names


# --- names -------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LocalOnly:
    """A Colombian company or index the source does not cover."""

    name: str


def find(said: str, names: Mapping[str, Listing]) -> Listing | LocalOnly | None:
    """What `said` names: in the watchlist as said, by its symbol, a Colombian name
    with no ADR, then the closest watchlist name, conservatively; None when none."""
    key = normalized(said)
    if not key:
        return None
    if key in names:
        return names[key]
    bare = key.replace(" ", "").upper()
    for listing in names.values():
        if listing.symbol.replace("/", "") == bare:
            return listing
    if key in LOCAL_ONLY:
        return LocalOnly(LOCAL_ONLY[key])
    if len(key) >= FUZZY_SHORTEST:
        close = difflib.get_close_matches(key, list(names), n=1, cutoff=FUZZY_CUTOFF)
        if close:
            return names[close[0]]
    return None


# --- the source --------------------------------------------------------------------


class Refused(Exception):  # noqa: N818 - Twelve Data's own refusal, said to the user
    """Twelve Data answered with an error `code` (401 key, 404 symbol, 429 limit)."""

    def __init__(self, code: int) -> None:
        super().__init__(f"code {code}")
        self.code: int = code


@dataclass(frozen=True, slots=True)
class Quote:
    name: str
    exchange: str
    currency: str
    day: date
    price: Decimal
    percent: Decimal
    open: bool


def urlopen(request: urllib.request.Request, *, timeout: float) -> Response:
    # Only QUOTE, this module's own https constant, is ever opened.
    return cast("Response", urllib.request.urlopen(request, timeout=timeout))  # noqa: S310


def fetch_quote(symbol: str, key: str, left: float, opener: Opener) -> Quote:
    """Twelve Data's quote for `symbol`. The key travels in a header; a failure names
    the host or Twelve Data's error code, never the key. Its errors come with an HTTP
    error status and a JSON body, which the kit's `get_json` does not read."""
    url = f"{QUOTE}?{urllib.parse.urlencode({'symbol': symbol})}"
    host = urllib.parse.urlsplit(url).hostname or "?"
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    headers["Authorization"] = f"apikey {key}"
    request = urllib.request.Request(url, headers=headers)  # noqa: S310 - QUOTE is https
    try:
        response = opener(request, timeout=left)
        status, body = response.status, response.read()
    except urllib.error.HTTPError as failed:
        with failed:
            status, body = failed.code, failed.read()
    except (OSError, ValueError) as failed:
        raise FetchError(f"{host}: {type(failed).__name__}") from failed
    try:
        data: object = json.loads(body)  # pyright: ignore[reportAny]
    except ValueError as failed:
        raise FetchError(f"{host}: HTTP {status}, not JSON") from failed
    table = cast("dict[str, object]", data) if isinstance(data, dict) else None
    if table is not None and table.get("status") == "error":
        code = table.get("code")
        raise Refused(code if isinstance(code, int) else status)
    if not 200 <= status < 300:
        raise Refused(status) if 400 <= status < 500 else FetchError(f"{host}: HTTP {status}")
    if table is None:
        raise TypeError("not a JSON object")
    return _quote(table, symbol)


def _decimal(raw: object) -> Decimal:
    if isinstance(raw, bool) or not isinstance(raw, str | int | float):
        raise TypeError("not a number")
    try:
        value = Decimal(str(raw))
    except InvalidOperation as failed:
        raise ValueError("not a number") from failed
    if not value.is_finite():
        raise ValueError("not a finite number")
    return value


def _quote(table: dict[str, object], symbol: str) -> Quote:
    """Numbers come as strings. A pair (crypto, forex) names no `currency`, only its
    `currency_quote` in words ("US Dollar"): its symbol's second code is said instead."""
    currency = table.get("currency") or symbol.partition("/")[2] or "USD"
    price = _decimal(table["close"])
    if price <= 0:
        raise ValueError("not a positive price")
    is_open = table.get("is_market_open", False)
    return Quote(
        str(table.get("name") or symbol),
        str(table.get("exchange") or ""),
        str(currency).upper(),
        date.fromisoformat(str(table["datetime"])[:10]),
        price,
        _decimal(table["percent_change"]),
        is_open is True,
    )


# --- the reply ---------------------------------------------------------------------


def _currency(code: str, lang: str) -> str:
    es, en = CURRENCIES.get(code, (code, code))
    return _said(lang, es, en)


def _percent(value: Decimal, lang: str) -> str:
    return number(abs(value), lang) + _said(lang, " %", "%")


def said(listing: Listing, found: Quote, lang: str, now: date) -> str:
    """One sentence: the price in its currency, the day's change, and when the market
    is closed or the quote not from today, the day it is from."""
    subject = listing.subject(lang)
    price = f"{number(found.price, lang)} {_currency(found.currency, lang)}"
    change = _percent(found.percent, lang)
    rounded = number(found.percent, lang) in {"0", "-0"}
    when = as_of(found.day, lang, now, close=not found.open)
    if found.open and not when:
        if rounded:
            move = _said(lang, "sin cambios hoy", "unchanged today")
        elif found.percent > 0:
            move = _said(lang, f"sube {change} hoy", f"up {change} today")
        else:
            move = _said(lang, f"baja {change} hoy", f"down {change} today")
        return _said(
            lang, f"{subject} está en {price}, {move}.", f"{subject} is at {price}, {move}."
        )
    if rounded:
        moved = _said(lang, "sin cambios", "unchanged")
    elif found.percent > 0:
        moved = _said(lang, f"con una subida del {change}", f"up {change}")
    else:
        moved = _said(lang, f"con una bajada del {change}", f"down {change}")
    if not when:
        return _said(
            lang,
            f"{subject} cerró hoy en {price}, {moved}.",
            f"{subject} closed today at {price}, {moved}.",
        )
    return _said(
        lang,
        f"{subject} está en {price} {when}, {moved} ese día.",
        f"{subject} is at {price} {when}, {moved} that day.",
    )


def _refusal(code: int, symbol: str, lang: str) -> str:
    match code:
        case 401:
            return _said(
                lang,
                f"Twelve Data no aceptó la clave; revisa api_key en {WHERE}.",
                f"Twelve Data did not accept the key; check api_key in {WHERE}.",
            )
        case 429:
            return _said(
                lang,
                "Se agotaron las consultas gratuitas de Twelve Data (8 por minuto, 800 al día).",
                "Twelve Data's free limit is used up (8 a minute, 800 a day); try later.",
            )
        case 403:
            return _said(
                lang,
                f"{symbol} no está en el plan gratuito de Twelve Data.",
                f"{symbol} is not on Twelve Data's free plan.",
            )
        case 400 | 404:
            return _said(
                lang,
                f"Twelve Data no tiene cotización para {symbol}.",
                f"Twelve Data has no quote for {symbol}.",
            )
        case _:
            return _said(
                lang,
                f"Twelve Data rechazó la consulta (código {code}).",
                f"Twelve Data refused the request (code {code}).",
            )


def quote(request: Request, opener: Opener, now: datetime) -> dict[str, object]:
    lang = request.lang
    settings = read_settings(request)
    company = request.text("company") or ""
    if not company.strip():
        raise PluginError(
            _said(
                lang,
                "¿De qué empresa? Por ejemplo: «¿cómo va Apple?».",
                "Which company? For example: 'how is Apple doing?'.",
            )
        )
    name_said, bvc = on_the_bvc(company)
    listing = find(name_said, settings.names)
    if listing is None:
        return reply(
            _said(
                lang,
                f"No tengo «{company.strip()}» en la lista de acciones; agrégalo en watchlist.",
                f"'{company.strip()}' is not in the stock list; add it to the watchlist.",
            )
        )
    if isinstance(listing, LocalOnly):
        name = listing.name
        return reply(
            _said(
                lang,
                f"{name[0].upper()}{name[1:]} cotiza solo en la Bolsa de Colombia, que esta"
                + " fuente gratuita no cubre.",
                f"{name[0].upper()}{name[1:]} trades only on the Colombian stock exchange,"
                + " which this free source does not cover.",
            )
        )
    key = settings.api_key
    try:
        answered = first_answer(
            [Attempt("twelvedata", lambda left: fetch_quote(listing.symbol, key, left, opener))],
            Deadline(),
        )
    except Refused as refused:
        raise PluginError(_refusal(refused.code, listing.symbol, lang)) from refused
    found = answered.value
    where = f" ({found.exchange})" if found.exchange else ""
    source = Source(HOME_PAGE, f"Twelve Data: {found.name}, {listing.symbol}{where}")
    answer = said(listing, found, lang, now.date())
    if bvc:
        unreached = _said(
            lang, "No llego a la Bolsa de Colombia.", "I can't reach the Colombian stock exchange."
        )
        answer = f"{unreached} {answer}"
    return reply(answer, [source])


def handlers(
    opener: Opener = urlopen, clock: Callable[[], datetime] = lambda: datetime.now().astimezone()
) -> Mapping[str, Handler]:
    return {"stocks:quote": lambda request: quote(request, opener, clock())}


if __name__ == "__main__":
    serve(handlers())
