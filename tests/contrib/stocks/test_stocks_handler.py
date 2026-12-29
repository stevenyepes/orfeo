"""The stocks plugin (D-162): Twelve Data's quote, names through a watchlist. No real
network: the opener answers only what a test set up, and fails the test otherwise."""

import io
import json
import shutil
import urllib.error
import urllib.parse
from datetime import datetime
from email.message import Message
from pathlib import Path

import pytest

from orfeo.adapters.plugins.process import PluginProcess
from orfeo.application.ports import Failure, Reply
from orfeo.domain.catalog import Match
from orfeo.domain.intent import Handler
from orfeo.domain.plugins import Plugin, Setting
from plugin_kit import BOGOTA, PluginError, Request
from stocks.handler import DEFAULTS, QUOTE, find, normalized
from stocks.handler import handlers as stock_handlers
from tests.contrib.test_plugin_kit_web import Canned, FakeOpener, headers, ok
from tests.factories import make_intent

KEY = "td-0123456789abcdef"
NOW = datetime(2026, 11, 26, 11, 0, tzinfo=BOGOTA)
SETTINGS: dict[str, object] = {"api_key": KEY}
APPLE = {
    "symbol": "AAPL",
    "name": "Apple Inc.",
    "exchange": "NASDAQ",
    "mic_code": "XNGS",
    "currency": "USD",
    "datetime": "2026-11-25",
    "timestamp": 1795617000,
    "open": "353.48001",
    "close": "355.57999",
    "previous_close": "354.070007",
    "change": "1.50998",
    "percent_change": "0.42646347",
    "is_market_open": False,
}
"""As the keyless demo answered on 2026-11-26 (Thanksgiving: the market closed)."""


def url(symbol: str) -> str:
    return f"{QUOTE}?{urllib.parse.urlencode({'symbol': symbol})}"


def quoted(symbol: str, **changes: object) -> dict[str, object]:
    return {**APPLE, "symbol": symbol, **changes}


def refused(code: int, *, status: int | None = None) -> urllib.error.HTTPError | Canned:
    body = json.dumps({"code": code, "message": "nope", "status": "error"}).encode()
    if status == 200:
        return Canned(200, body)
    return urllib.error.HTTPError(url("AAPL"), code, "error", Message(), io.BytesIO(body))


def ask(
    opener: FakeOpener,
    company: str | None,
    *,
    lang: str = "es",
    settings: dict[str, object] | None = None,
    now: datetime = NOW,
) -> dict[str, object]:
    slots: dict[str, object] = {} if company is None else {"company": company}
    given = SETTINGS if settings is None else settings
    request = Request("stocks:quote", "stock_quote", lang, "template", slots, given)
    answer = stock_handlers(opener, lambda: now)["stocks:quote"](request)
    assert opener.answers == {}, "a request that was set up was never made"
    return answer


quote = ask


# --- the quote ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("lang", "said"),
    [
        (
            "es",
            "Apple está en 355,58 dólares al cierre del 25 de noviembre, con una subida del"
            + " 0,43 % ese día.",
        ),
        ("en", "Apple is at 355.58 dollars as of November 25 close, up 0.43% that day."),
    ],
)
def test_a_quote_from_a_closed_day_says_which(lang: str, said: str) -> None:
    opener = FakeOpener({url("AAPL"): ok(APPLE)})
    assert quote(opener, "Apple", lang=lang) == {
        "reply": said,
        "sources": [
            {"url": "https://twelvedata.com", "title": "Twelve Data: Apple Inc., AAPL (NASDAQ)"}
        ],
    }


def test_the_key_goes_in_a_header_never_in_the_link() -> None:
    opener = FakeOpener({url("AAPL"): ok(APPLE)})
    answer = quote(opener, "Apple")
    [(request, timeout)] = opener.calls
    assert headers(request)["authorization"] == f"apikey {KEY}"
    assert KEY not in request.full_url
    assert KEY not in json.dumps(answer)
    assert 0 < timeout <= 4


@pytest.mark.parametrize(
    ("percent", "lang", "said"),
    [
        ("1.234", "es", "Apple está en 355,58 dólares, sube 1,23 % hoy."),
        ("-0.5", "es", "Apple está en 355,58 dólares, baja 0,50 % hoy."),
        ("0.001", "es", "Apple está en 355,58 dólares, sin cambios hoy."),
        ("1.234", "en", "Apple is at 355.58 dollars, up 1.23% today."),
        ("-0.5", "en", "Apple is at 355.58 dollars, down 0.50% today."),
    ],
)
def test_an_open_market_says_the_move_today(percent: str, lang: str, said: str) -> None:
    live = quoted("AAPL", datetime="2026-11-26", percent_change=percent, is_market_open=True)
    opener = FakeOpener({url("AAPL"): ok(live)})
    assert quote(opener, "Apple", lang=lang)["reply"] == said


@pytest.mark.parametrize(
    ("lang", "said"),
    [
        ("es", "Apple cerró hoy en 355,58 dólares, con una bajada del 2 %."),
        ("en", "Apple closed today at 355.58 dollars, down 2%."),
    ],
)
def test_a_close_today_says_so(lang: str, said: str) -> None:
    closed = quoted("AAPL", datetime="2026-11-26", percent_change="-2")
    opener = FakeOpener({url("AAPL"): ok(closed)})
    assert quote(opener, "Apple", lang=lang)["reply"] == said


@pytest.mark.parametrize(
    ("lang", "said"),
    [
        (
            "es",
            "Ecopetrol, en su ADR de Nueva York, cerró hoy en 9,80 dólares, con una subida"
            + " del 1,50 %.",
        ),
        (
            "en",
            "Ecopetrol, through its New York ADR, closed today at 9.80 dollars, up 1.50%.",
        ),
    ],
)
def test_a_colombian_company_is_its_adr_in_dollars(lang: str, said: str) -> None:
    ec = quoted("EC", name="Ecopetrol S.A.", exchange="NYSE", close="9.80")
    ec.update(datetime="2026-11-26", percent_change="1.5")
    opener = FakeOpener({url("EC"): ok(ec)})
    assert quote(opener, "Ecopetrol", lang=lang)["reply"] == said


@pytest.mark.parametrize(
    ("company", "lang", "said"),
    [
        (
            "Ecopetrol en la Bolsa de Colombia",
            "es",
            "No llego a la Bolsa de Colombia. Ecopetrol, en su ADR de Nueva York, cerró hoy en"
            + " 9,80 dólares, con una subida del 1,50 %.",
        ),
        (
            "la acción de Ecopetrol en la BVC",
            "es",
            "No llego a la Bolsa de Colombia. Ecopetrol, en su ADR de Nueva York, cerró hoy en"
            + " 9,80 dólares, con una subida del 1,50 %.",
        ),
        (
            "Ecopetrol en pesos",
            "es",
            "No llego a la Bolsa de Colombia. Ecopetrol, en su ADR de Nueva York, cerró hoy en"
            + " 9,80 dólares, con una subida del 1,50 %.",
        ),
        (
            "Ecopetrol on the Colombian stock exchange",
            "en",
            "I can't reach the Colombian stock exchange. Ecopetrol, through its New York ADR,"
            + " closed today at 9.80 dollars, up 1.50%.",
        ),
    ],
)
def test_a_question_naming_the_bvc_says_so_before_the_adr(
    company: str, lang: str, said: str
) -> None:
    ec = quoted("EC", name="Ecopetrol S.A.", exchange="NYSE", close="9.80")
    ec.update(datetime="2026-11-26", percent_change="1.5")
    opener = FakeOpener({url("EC"): ok(ec)})
    assert quote(opener, company, lang=lang)["reply"] == said


def test_a_bvc_only_name_asked_on_the_bvc_is_still_said_plainly() -> None:
    assert quote(FakeOpener({}), "ISA en la Bolsa de Colombia") == {
        "reply": "ISA cotiza solo en la Bolsa de Colombia, que esta fuente gratuita no cubre."
    }


@pytest.mark.parametrize(
    ("lang", "said"),
    [
        (
            "es",
            "El S&P 500, por el SPY, el ETF que lo sigue, cerró hoy en 601,20 dólares,"
            + " sin cambios.",
        ),
        (
            "en",
            "The S&P 500, through SPY, the ETF that tracks it, closed today at 601.20 dollars,"
            + " unchanged.",
        ),
    ],
)
def test_an_index_is_said_through_its_etf(lang: str, said: str) -> None:
    spy = quoted("SPY", close="601.20", datetime="2026-11-26", percent_change="0")
    opener = FakeOpener({url("SPY"): ok(spy)})
    assert quote(opener, "S&P 500", lang=lang)["reply"] == said


def test_crypto_names_its_quote_currency() -> None:
    btc = {
        "symbol": "BTC/USD",
        "name": "Bitcoin US Dollar",
        "exchange": "Coinbase Pro",
        "currency_base": "Bitcoin",
        "currency_quote": "US Dollar",
        "datetime": "2026-11-26",
        "close": "95123.456",
        "percent_change": "2.5",
        "is_market_open": True,
    }
    opener = FakeOpener({url("BTC/USD"): ok(btc)})
    assert quote(opener, "el bitcoin")["reply"] == (
        "Bitcoin está en 95.123,46 dólares, sube 2,50 % hoy."
    )


# --- names -------------------------------------------------------------------------


NAMES = {normalized(said): listing for listing in DEFAULTS for said in listing.aliases}


@pytest.mark.parametrize(
    ("said", "symbol"),
    [
        ("Apple", "AAPL"),
        ("la acción de Apple", "AAPL"),
        ("Facebook", "META"),
        ("Google", "GOOGL"),
        ("envidia", "NVDA"),
        ("Nvidea", "NVDA"),
        ("Amazon.com", "AMZN"),
        ("AAPL", "AAPL"),
        ("el Nasdaq", "QQQ"),
        ("Dow Jones", "DIA"),
        ("Bancolombia", "CIB"),
        ("Grupo Cibest", "CIB"),
        ("grupo aval", "AVAL"),
        ("Tecnoglass", "TGLS"),
        ("Tesla stock", "TSLA"),
        ("las acciones de Ecopetrol hoy", "EC"),
    ],
)
def test_a_name_is_found_however_it_is_said(said: str, symbol: str) -> None:
    found = find(said, NAMES)
    assert found is not None
    assert getattr(found, "symbol", None) == symbol


@pytest.mark.parametrize("said", ["beta", "IBM", "Ecuador", "", "¿?"])
def test_a_name_too_far_from_any_is_none(said: str) -> None:
    assert find(said, NAMES) is None


def test_an_unknown_name_is_a_plain_answer_without_asking() -> None:
    assert quote(FakeOpener({}), "Rappi") == {
        "reply": "No tengo «Rappi» en la lista de acciones; agrégalo en watchlist."
    }


@pytest.mark.parametrize(
    ("said", "lang", "reply"),
    [
        (
            "Grupo Sura",
            "es",
            "Grupo Sura cotiza solo en la Bolsa de Colombia, que esta fuente gratuita no cubre.",
        ),
        (
            "ISA",
            "en",
            "ISA trades only on the Colombian stock exchange, which this free source does not"
            + " cover.",
        ),
        (
            "el colcap",
            "es",
            "El COLCAP cotiza solo en la Bolsa de Colombia, que esta fuente gratuita no cubre.",
        ),
    ],
)
def test_a_colombian_name_without_an_adr_is_said_plainly(said: str, lang: str, reply: str) -> None:
    assert quote(FakeOpener({}), said, lang=lang) == {"reply": reply}


def test_without_a_company_it_asks_which() -> None:
    with pytest.raises(PluginError, match=r"¿De qué empresa\?"):
        _ = quote(FakeOpener({}), None)


# --- the watchlist -----------------------------------------------------------------


def test_the_watchlist_adds_names_and_overrides_the_built_in_ones() -> None:
    watchlist: dict[str, object] = {
        "Banco de Bogotá": {"symbol": "bbog", "aliases": ["el bogotá"], "note": "en Nueva York"},
        "Apple": {"symbol": "AAPL.MX"},
    }
    settings: dict[str, object] = {"api_key": KEY, "watchlist": watchlist}
    opener = FakeOpener({url("BBOG"): ok(quoted("BBOG", datetime="2026-11-26"))})
    assert quote(opener, "el Bogotá", settings=settings)["reply"] == (
        "Banco de Bogotá, en Nueva York, cerró hoy en 355,58 dólares, con una subida del 0,43 %."
    )
    opener = FakeOpener({url("AAPL.MX"): ok(quoted("AAPL.MX", datetime="2026-11-26"))})
    assert str(quote(opener, "Apple", settings=settings)["reply"]).startswith("Apple cerró hoy")


def test_every_settings_problem_is_told_at_once_and_never_the_key() -> None:
    watchlist: dict[str, object] = {
        "Bad": {"symbol": "no spaces allowed", "aliases": "x", "note": 3, "extra": 1},
        "Worse": "AAPL",
        "  ": {"symbol": "A"},
    }
    with pytest.raises(PluginError) as raised:
        _ = quote(FakeOpener({}), "Apple", settings={"watchlist": watchlist, "colour": "red"})
    assert str(raised.value) == (
        "Revisa [plugins.config.stocks]: no conozco el ajuste «colour»; falta api_key, tu clave"
        + " de Twelve Data (mira el README); watchlist.Bad: no conozco «extra»;"
        + " watchlist.Bad.symbol debe ser un símbolo como «AAPL» o «BTC/USD»;"
        + " watchlist.Bad.aliases debe ser una lista de nombres; watchlist.Bad.note debe ser"
        + " texto; watchlist.Worse debe ser una tabla con symbol; watchlist.  : nombre vacío"
    )


def test_a_watchlist_that_is_no_table_is_a_problem() -> None:
    with pytest.raises(PluginError, match="watchlist must be a table"):
        _ = quote(FakeOpener({}), "Apple", lang="en", settings={"api_key": KEY, "watchlist": [1]})


# --- refusals ----------------------------------------------------------------------


@pytest.mark.parametrize("status", [None, 200])
@pytest.mark.parametrize(
    ("code", "lang", "said"),
    [
        (401, "es", "Twelve Data no aceptó la clave; revisa api_key en [plugins.config.stocks]."),
        (404, "en", "Twelve Data has no quote for AAPL."),
        (400, "es", "Twelve Data no tiene cotización para AAPL."),
        (
            429,
            "es",
            "Se agotaron las consultas gratuitas de Twelve Data (8 por minuto, 800 al día).",
        ),
        (403, "en", "AAPL is not on Twelve Data's free plan."),
        (418, "en", "Twelve Data refused the request (code 418)."),
    ],
)
def test_twelve_data_s_refusal_is_said_plainly_without_the_key(
    code: int, lang: str, said: str, status: int | None
) -> None:
    opener = FakeOpener({url("AAPL"): refused(code, status=status)})
    with pytest.raises(PluginError) as raised:
        _ = quote(opener, "Apple", lang=lang)
    assert str(raised.value) == said
    assert KEY not in str(raised.value)


@pytest.mark.parametrize(
    "answer",
    [
        urllib.error.HTTPError(url("AAPL"), 502, "Bad Gateway", Message(), io.BytesIO(b"<html>")),
        Canned(503, b"{}"),
        TimeoutError("timed out"),
        Canned(200, b'{"symbol": "AAPL"}'),
        Canned(200, b"[1, 2]"),
        Canned(200, json.dumps(quoted("AAPL", close="-1")).encode()),
    ],
)
def test_a_source_failing_is_no_source_answering(answer: Canned | Exception) -> None:
    from plugin_kit import AllFailed  # noqa: PLC0415

    opener = FakeOpener({url("AAPL"): answer})
    with pytest.raises(AllFailed) as raised:
        _ = quote(opener, "Apple")
    assert KEY not in str(raised.value)


# --- run as Orfeo runs it ----------------------------------------------------------

PLUGINS = Path(__file__).parents[3] / "contrib" / "plugins"


def run(tmp_path: Path, settings: dict[str, Setting], company: str) -> object:
    for name in ("plugin_kit", "stocks"):
        if not (tmp_path / name).exists():
            _ = shutil.copytree(PLUGINS / name, tmp_path / name)
    plugin = Plugin(
        "stocks",
        str(tmp_path / "stocks"),
        ("python3", "handler.py"),
        enabled=True,
        secrets=("api_key",),
    )
    intent = make_intent("stock_quote", action=Handler("stocks:quote"), slots={}, templates={})
    process = PluginProcess(plugin, "stocks:quote", settings)
    return process.resolve(Match(intent, {"company": company}, "es"))


def test_orfeo_runs_the_handler_beside_the_kit(tmp_path: Path) -> None:
    """A fresh `python3` in the plugin's directory, as Orfeo starts it; nothing it is
    asked here reaches the network."""
    assert run(tmp_path, {}, "Apple") == Failure(
        "plugin stocks: Revisa [plugins.config.stocks]: falta api_key, tu clave de Twelve"
        + " Data (mira el README)"
    )
    assert run(tmp_path, {"api_key": KEY}, "Grupo Argos") == Reply(
        "Grupo Argos cotiza solo en la Bolsa de Colombia, que esta fuente gratuita no cubre."
    )
