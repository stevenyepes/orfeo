"""The currency plugin (D-157): the TRM for pesos, the ECB's rates for the rest. No real
network: the opener answers only what a test set up, and fails the test otherwise."""

import shutil
import urllib.parse
from datetime import UTC, date, datetime
from decimal import Decimal
from functools import partial
from pathlib import Path

import pytest

from currency.handler import (
    CURRENCY_API,
    CURRENCY_API_CDN,
    FRANKFURTER,
    TRM_DATASET,
    TRM_SERVICE,
    handlers,
    quantity,
)
from orfeo.adapters.manifests.yaml_directory import YamlManifestDirectory
from orfeo.adapters.matching.hassil_matcher import HassilMatcher
from orfeo.adapters.plugins.process import PluginProcess
from orfeo.application.ports import Failure
from orfeo.domain.catalog import Catalog, Match
from orfeo.domain.intent import Handler
from orfeo.domain.plugins import Plugin
from plugin_kit import BOGOTA, AllFailed, PluginError, Request
from tests.contrib.test_plugin_kit_web import Canned, FakeOpener, ok
from tests.factories import make_intent

NOW = datetime(2026, 11, 26, 15, 0, tzinfo=BOGOTA)
TRM_TODAY = {
    "valor": "3630.89",
    "unidad": "COP",
    "vigenciadesde": "2026-11-26T00:00:00.000",
    "vigenciahasta": "2026-11-26T00:00:00.000",
}
DATOS = {
    "url": "https://www.datos.gov.co/d/32sa-8pi3",
    "title": ("TRM, Superintendencia Financiera de Colombia (datos.gov.co, CC BY-SA 4.0)"),
}
SUPERFINANCIERA = {
    "url": "https://www.superfinanciera.gov.co",
    "title": "TRM, Superintendencia Financiera de Colombia",
}
ECB = {"url": "https://frankfurter.dev", "title": "Frankfurter: ECB reference rates"}
MARKET = {
    "url": "https://github.com/fawazahmed0/exchange-api",
    "title": "Exchange API (fawazahmed0)",
}


def datos(day: str) -> str:
    at = f"{day}T00:00:00"
    query = urllib.parse.urlencode(
        {
            "$where": f"vigenciadesde<='{at}' AND vigenciahasta>='{at}'",
            "$order": "vigenciadesde DESC",
            "$limit": "1",
        }
    )
    return f"{TRM_DATASET}?{query}"


def frankfurter(*codes: str) -> str:
    return f"{FRANKFURTER}?{urllib.parse.urlencode({'base': 'USD', 'symbols': ','.join(codes)})}"


def soap(value: str, since: str, until: str) -> Canned:
    body = (
        "<soap:Envelope><soap:Body><ns2:queryTCRMResponse><return><unit>COP</unit>"
        + f"<validityFrom>{since}T00:00:00-05:00</validityFrom>"
        + f"<validityTo>{until}T00:00:00-05:00</validityTo>"
        + f"<value>{value}</value><success>true</success>"
        + "</return></ns2:queryTCRMResponse></soap:Body></soap:Envelope>"
    )
    return Canned(200, body.encode())


def ask(
    handler: str,
    opener: FakeOpener,
    slots: dict[str, object],
    *,
    lang: str = "es",
    settings: dict[str, object] | None = None,
    now: datetime = NOW,
) -> dict[str, object]:
    request = Request(handler, handler.replace(":", "_"), lang, "template", slots, settings or {})
    answer = handlers(opener, lambda: now)[handler](request)
    assert opener.answers == {}, "a request that was set up was never made"
    return answer


rate = partial(ask, "currency:rate")
convert = partial(ask, "currency:convert")


# --- the TRM -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("lang", "said"),
    [("es", "La TRM de hoy es 3.630,89 pesos."), ("en", "Today's TRM is 3,630.89 pesos.")],
)
def test_the_trm_of_today_in_bogota_from_datos_gov_co(lang: str, said: str) -> None:
    opener = FakeOpener({datos("2026-11-26"): ok([TRM_TODAY])})
    assert rate(opener, {}, lang=lang) == {"reply": said, "sources": [DATOS]}
    [(_, timeout)] = opener.calls
    assert 0 < timeout <= 4


def test_the_day_is_bogota_s_not_utc() -> None:
    late = datetime(2026, 11, 27, 3, 0, tzinfo=UTC)
    opener = FakeOpener({datos("2026-11-26"): ok([TRM_TODAY])})
    assert rate(opener, {"currency": "USD"}, now=late)["reply"] == (
        "La TRM de hoy es 3.630,89 pesos."
    )


@pytest.mark.parametrize(
    ("lang", "said"),
    [
        ("es", "La TRM de hoy es 3.630,89 pesos, vigente hasta el 30 de noviembre."),
        ("en", "Today's TRM is 3,630.89 pesos, in force until November 30."),
    ],
)
def test_a_trm_that_spans_a_weekend_says_until_when(lang: str, said: str) -> None:
    saturday = datetime(2026, 11, 28, 10, 0, tzinfo=BOGOTA)
    row = {**TRM_TODAY, "vigenciadesde": "2026-11-28T00:00:00.000"}
    row["vigenciahasta"] = "2026-11-30T00:00:00.000"
    opener = FakeOpener({datos("2026-11-28"): ok([row])})
    assert rate(opener, {}, lang=lang, now=saturday)["reply"] == said


def test_tomorrow_s_trm_once_published() -> None:
    row = {**TRM_TODAY, "valor": "3641.5", "vigenciadesde": "2026-11-27T00:00:00.000"}
    row["vigenciahasta"] = "2026-11-27T00:00:00.000"
    opener = FakeOpener({datos("2026-11-27"): ok([row])})
    assert rate(opener, {"day": "tomorrow"}) == {
        "reply": "La TRM de mañana es 3.641,50 pesos.",
        "sources": [DATOS],
    }


@pytest.mark.parametrize(
    ("lang", "said"),
    [
        ("es", "La TRM de mañana aún no está publicada; suele salir hacia las 6 de la tarde."),
        ("en", "Tomorrow's TRM isn't published yet; it usually comes out around 6 p.m."),
    ],
)
def test_tomorrow_s_trm_not_yet_published_is_said_plainly(lang: str, said: str) -> None:
    opener = FakeOpener({datos("2026-11-27"): ok([])})
    assert rate(opener, {"currency": "USD", "day": "tomorrow"}, lang=lang) == {
        "reply": said,
        "sources": [DATOS],
    }


def test_without_datos_gov_co_the_superfinanciera_s_service_answers() -> None:
    opener = FakeOpener(
        {
            datos("2026-11-26"): Canned(503, b"{}"),
            TRM_SERVICE: soap("3630.89", "2026-11-26", "2026-11-27"),
        }
    )
    assert rate(opener, {}) == {
        "reply": "La TRM de hoy es 3.630,89 pesos, vigente hasta el 27 de noviembre.",
        "sources": [SUPERFINANCIERA],
    }
    request = opener.calls[1][0]
    assert request.get_method() == "POST"
    assert isinstance(request.data, bytes)
    assert b"<tcrmQueryAssociatedDate>2026-11-26</tcrmQueryAssociatedDate>" in request.data
    assert dict(request.header_items())["Content-type"] == "text/xml; charset=utf-8"


def test_the_service_s_earlier_trm_for_a_later_day_is_not_tomorrow_s() -> None:
    """It answers a day it has no TRM for with the closest earlier one."""
    opener = FakeOpener(
        {
            datos("2026-11-27"): Canned(200, b"<html>busy</html>"),
            TRM_SERVICE: soap("3630.89", "2026-11-26", "2026-11-26"),
        }
    )
    assert rate(opener, {"day": "tomorrow"})["reply"] == (
        "La TRM de mañana aún no está publicada; suele salir hacia las 6 de la tarde."
    )


def test_a_row_for_another_day_passes_to_the_next_source() -> None:
    stale = {**TRM_TODAY, "vigenciadesde": "2026-11-20T00:00:00.000"}
    stale["vigenciahasta"] = "2026-11-20T00:00:00.000"
    opener = FakeOpener(
        {
            datos("2026-11-26"): ok([stale]),
            TRM_SERVICE: soap("3630.89", "2026-11-26", "2026-11-26"),
        }
    )
    assert rate(opener, {})["sources"] == [SUPERFINANCIERA]


def test_no_trm_today_anywhere_is_every_source_failing() -> None:
    opener = FakeOpener(
        {
            datos("2026-11-26"): ok([]),
            TRM_SERVICE: Canned(500, b""),
        }
    )
    with pytest.raises(AllFailed) as failed:
        _ = rate(opener, {})
    assert failed.value.failures == [
        ("datos.gov.co", "unexpected answer (LookupError)"),
        ("superfinanciera", "www.superfinanciera.gov.co: HTTP 500"),
    ]


# --- other pairs -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("lang", "said"),
    [
        (
            "es",
            "Un euro equivale a aproximadamente 3.970,40 pesos, con la TRM de hoy y la tasa"
            + " del BCE del 25 de noviembre.",
        ),
        (
            "en",
            "One euro is about 3,970.40 pesos, from today's TRM and the ECB rate of"
            + " November 25.",
        ),
    ],
)
def test_another_currency_in_pesos_is_crossed_with_the_trm(lang: str, said: str) -> None:
    opener = FakeOpener(
        {
            datos("2026-11-26"): ok([TRM_TODAY]),
            frankfurter("EUR"): ok(
                {"base": "USD", "date": "2026-11-25", "rates": {"EUR": 0.91449}}
            ),
        }
    )
    assert rate(opener, {"currency": "EUR"}, lang=lang) == {
        "reply": said,
        "sources": [DATOS, ECB],
    }


def test_pesos_in_another_currency_are_said_the_other_way_round() -> None:
    opener = FakeOpener({datos("2026-11-26"): ok([TRM_TODAY])})
    assert rate(opener, {"currency": "COP", "target": "USD"}, lang="en")["reply"] == (
        "Today's TRM is 3,630.89 pesos."
    )


def test_a_pair_without_pesos_asks_the_ecb_alone() -> None:
    opener = FakeOpener(
        {
            frankfurter("EUR", "GBP"): ok(
                {"date": "2026-11-26", "rates": {"EUR": 0.91449, "GBP": 0.76571}}
            ),
        }
    )
    assert rate(opener, {"currency": "GBP", "target": "EUR"}) == {
        "reply": "Una libra esterlina equivale a 1,1943 euros, con la tasa del BCE.",
        "sources": [ECB],
    }


def test_without_frankfurter_the_currency_api_answers_with_its_date() -> None:
    opener = FakeOpener(
        {
            frankfurter("GBP"): Canned(404, b"{}"),
            CURRENCY_API: ok({"date": "2026-11-25", "usd": {"gbp": 0.8, "eur": 0.9}}),
        }
    )
    assert rate(opener, {"currency": "GBP", "target": "USD"}) == {
        "reply": "Una libra esterlina equivale a 1,25 dólares, con la tasa de mercado del 25 de"
        + " noviembre.",
        "sources": [MARKET],
    }


def test_the_currency_api_on_its_mirror_answers_last() -> None:
    opener = FakeOpener(
        {
            frankfurter("GBP"): Canned(404, b"{}"),
            CURRENCY_API: Canned(503, b""),
            CURRENCY_API_CDN: ok({"date": "2026-11-25", "usd": {"gbp": 0.8}}),
        }
    )
    assert rate(opener, {"currency": "GBP", "target": "USD"}, lang="en") == {
        "reply": "One pound is 1.25 dollars, from the market rate of November 25.",
        "sources": [MARKET],
    }


# --- the Chilean peso and the Peruvian sol, not among the ECB's rates (D-160) --------


MARKET_RATES = {"date": "2026-11-26", "usd": {"clp": 1038.0489, "pen": 3.4658, "eur": 0.9}}


@pytest.mark.parametrize(
    ("lang", "said"),
    [
        (
            "es",
            "Un sol peruano equivale a aproximadamente 1.047,63 pesos, con la TRM de hoy y la"
            + " tasa de mercado.",
        ),
        ("en", "One Peruvian sol is about 1,047.63 pesos, from today's TRM and the market rate."),
    ],
)
def test_a_sol_in_pesos_is_the_trm_crossed_with_the_currency_api(lang: str, said: str) -> None:
    opener = FakeOpener({datos("2026-11-26"): ok([TRM_TODAY]), CURRENCY_API: ok(MARKET_RATES)})
    assert rate(opener, {"currency": "PEN"}, lang=lang) == {
        "reply": said,
        "sources": [DATOS, MARKET],
    }


def test_a_chilean_peso_against_the_dollar_is_approximate_and_skips_the_ecb() -> None:
    opener = FakeOpener({CURRENCY_API: ok(MARKET_RATES)})
    assert rate(opener, {"currency": "USD", "target": "CLP"}) == {
        "reply": "Un dólar equivale a aproximadamente 1.038,05 pesos chilenos, con la tasa de"
        + " mercado.",
        "sources": [MARKET],
    }


def test_a_conversion_between_soles_and_chilean_pesos_falls_to_the_mirror() -> None:
    opener = FakeOpener({CURRENCY_API: Canned(503, b""), CURRENCY_API_CDN: ok(MARKET_RATES)})
    assert convert(opener, {"amount": 100, "currency": "PEN", "target": "CLP"}, lang="en") == {
        "reply": "100 Peruvian soles is about 29,951 Chilean pesos, from the market rate.",
        "sources": [MARKET],
    }


@pytest.mark.parametrize(
    ("lang", "slots", "said"),
    [
        (
            "es",
            {"currency": "CLP"},
            "Un peso chileno equivale a aproximadamente 3,4978 pesos colombianos,",
        ),
        (
            "en",
            {"amount": 10, "scale": "1000", "currency": "COP", "target": "CLP"},
            "10,000 Colombian pesos is about 2,858.94 Chilean pesos,",
        ),
    ],
)
def test_beside_another_peso_the_colombian_peso_is_named_in_full(
    lang: str, slots: dict[str, object], said: str
) -> None:
    opener = FakeOpener({datos("2026-11-26"): ok([TRM_TODAY]), CURRENCY_API: ok(MARKET_RATES)})
    handler = convert if "amount" in slots else rate
    assert str(handler(opener, slots, lang=lang)["reply"]).startswith(said)


@pytest.fixture(scope="module")
def manifests() -> HassilMatcher:
    loaded = YamlManifestDirectory(PLUGINS / "currency" / "manifests").load()
    assert loaded.problems == []
    return HassilMatcher(Catalog(loaded.intents))


@pytest.mark.parametrize(
    ("said", "slots"),
    [
        ("a cómo está el peso", {"currency": "COP"}),
        ("a cómo está el peso chileno", {"currency": "CLP"}),
        ("a cómo está el peso mexicano", {"currency": "MXN"}),
        ("cuánto son 100 soles en pesos", {"amount": 100, "currency": "PEN", "target": "COP"}),
        (
            "cuánto son 1000 pesos chilenos en pesos",
            {"amount": 1000, "currency": "CLP", "target": "COP"},
        ),
        ("a cómo está el sol peruano en dólares", {"currency": "PEN", "target": "USD"}),
        ("how much is the peso", {"currency": "COP"}),
        ("how much is the chilean peso in dollars", {"currency": "CLP", "target": "USD"}),
        ("convert 50 soles to dollars", {"amount": 50, "currency": "PEN", "target": "USD"}),
        ("how much is the peruvian sol in pesos", {"currency": "PEN", "target": "COP"}),
    ],
)
def test_a_peso_alone_is_colombian_and_another_peso_or_the_sol_is_named(
    manifests: HassilMatcher, said: str, slots: dict[str, object]
) -> None:
    found = manifests.match(said)
    assert found is not None
    assert found.slots == slots


@pytest.mark.parametrize(
    "said",
    ["cómo está el sol hoy", "a cómo está el sol", "how is the sol today", "what's the sol at"],
)
def test_the_sun_is_no_currency(manifests: HassilMatcher, said: str) -> None:
    assert manifests.match(said) is None


@pytest.mark.parametrize(
    ("said", "slots"),
    [
        ("a cómo está el sol peruano", {"currency": "PEN"}),
        ("cuánto son 50 soles en pesos", {"amount": 50, "currency": "PEN", "target": "COP"}),
        ("what's the peruvian sol at", {"currency": "PEN"}),
        ("how much is 20 soles in dollars", {"amount": 20, "currency": "PEN", "target": "USD"}),
    ],
)
def test_the_sol_is_named_peruvian_or_comes_with_an_amount(
    manifests: HassilMatcher, said: str, slots: dict[str, object]
) -> None:
    found = manifests.match(said)
    assert found is not None
    assert found.slots == slots


def test_the_euro_in_soles_asks_the_currency_api_for_both() -> None:
    opener = FakeOpener({CURRENCY_API: ok(MARKET_RATES)})
    assert rate(opener, {"currency": "EUR", "target": "PEN"}, lang="en")["reply"] == (
        "One euro is about 3.8509 Peruvian soles, from the market rate."
    )


def test_only_the_trm_is_known_a_day_ahead() -> None:
    with pytest.raises(PluginError, match=r"^Only the TRM is published a day ahead\.$"):
        _ = rate(FakeOpener({}), {"currency": "EUR", "target": "USD", "day": "tomorrow"}, lang="en")


# --- conversions -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("slots", "said"),
    [
        (
            {"amount": 100, "currency": "USD", "target": "COP"},
            "100 dólares equivalen a 363.089 pesos, con la TRM de hoy.",
        ),
        (
            {"amount": 1, "currency": "USD"},
            "1 dólar equivale a 3.630,89 pesos, con la TRM de hoy.",
        ),
        (
            {"amount": 200, "scale": "1000", "currency": "COP", "target": "USD"},
            "200.000 pesos equivalen a 55,08 dólares, con la TRM de hoy.",
        ),
        (
            {"quantity": "1.5 millones", "currency": "COP", "target": "USD"},
            "1.500.000 pesos equivalen a 413,12 dólares, con la TRM de hoy.",
        ),
    ],
)
def test_an_amount_in_pesos_or_dollars_is_exact_at_the_trm(
    slots: dict[str, object], said: str
) -> None:
    opener = FakeOpener({datos("2026-11-26"): ok([TRM_TODAY])})
    assert convert(opener, slots) == {"reply": said, "sources": [DATOS]}


def test_a_conversion_through_the_trm_is_approximate() -> None:
    opener = FakeOpener(
        {
            datos("2026-11-26"): ok([TRM_TODAY]),
            frankfurter("EUR"): ok({"date": "2026-11-26", "rates": {"EUR": 0.91449}}),
        }
    )
    assert convert(opener, {"amount": 50, "currency": "EUR", "target": "COP"}, lang="en") == {
        "reply": "50 euros is about 198,520 pesos, from today's TRM and the ECB rate.",
        "sources": [DATOS, ECB],
    }


def test_the_home_currency_is_the_target_when_none_is_said() -> None:
    opener = FakeOpener({frankfurter("EUR"): ok({"date": "2026-11-26", "rates": {"EUR": 0.5}})})
    answer = convert(
        opener, {"amount": 100, "currency": "USD"}, lang="en", settings={"home": "eur"}
    )
    assert answer["reply"] == "100 dollars is 50 euros, from the ECB rate."


def test_the_home_currency_said_alone_is_given_in_dollars() -> None:
    opener = FakeOpener({datos("2026-11-26"): ok([TRM_TODAY])})
    assert rate(opener, {"currency": "COP"})["reply"] == "La TRM de hoy es 3.630,89 pesos."


@pytest.mark.parametrize(
    ("slots", "said"),
    [
        ({"currency": "USD"}, "No entendí la cantidad."),
        ({"quantity": "muchos", "currency": "USD"}, "No entendí la cantidad «muchos»."),
        ({"amount": 5}, "¿De qué moneda? Por ejemplo: «50 euros en pesos»."),
    ],
)
def test_a_conversion_it_cannot_read_says_why(slots: dict[str, object], said: str) -> None:
    with pytest.raises(PluginError) as failed:
        _ = convert(FakeOpener({}), slots)
    assert str(failed.value) == said


@pytest.mark.parametrize(
    ("said", "value"),
    [
        ("200.000", "200000"),
        ("1,000", "1000"),
        ("1.000.000", "1000000"),
        ("2,5", "2.5"),
        ("1.5", "1.5"),
        ("1.234,56", "1234.56"),
        ("1,234.56", "1234.56"),
        ("$ 300", "300"),
        ("1.5 million", "1500000"),
        ("2,5 millones de", "2500000"),
        ("200 mil", "200000"),
        ("20k", "20000"),
    ],
)
def test_an_amount_as_speech_recognition_writes_it(said: str, value: str) -> None:
    assert quantity(said) == Decimal(value)


@pytest.mark.parametrize(
    "said", ["muchos", "1.2.3", "1,234,5", "1.234.56,7,8", "0", "5 docenas", "9" * 14]
)
def test_what_is_no_amount(said: str) -> None:
    assert quantity(said) is None


# --- settings ----------------------------------------------------------------------


def test_every_settings_problem_is_told_at_once() -> None:
    with pytest.raises(PluginError) as failed:
        _ = rate(FakeOpener({}), {}, lang="en", settings={"home": "XYZ", "pairs": []})
    assert str(failed.value) == (
        "Check [plugins.config.currency]: unknown setting 'pairs'; home must be one of AUD,"
        + " BRL, CAD, CHF, CLP, CNY, COP, EUR, GBP, JPY, MXN, PEN, USD"
    )


def test_a_home_that_is_no_text_is_a_problem() -> None:
    with pytest.raises(PluginError, match=r"^Revisa \[plugins\.config\.currency\]: home debe"):
        _ = convert(FakeOpener({}), {"amount": 1, "currency": "USD"}, settings={"home": 3})


# --- run as Orfeo runs it ----------------------------------------------------------

PLUGINS = Path(__file__).parents[3] / "contrib" / "plugins"


def test_orfeo_runs_the_handler_beside_the_kit(tmp_path: Path) -> None:
    """A fresh `python3` in the plugin's directory, as Orfeo starts it; a settings
    problem answers before any request, so nothing reaches the network."""
    for name in ("plugin_kit", "currency"):
        _ = shutil.copytree(PLUGINS / name, tmp_path / name)
    plugin = Plugin("currency", str(tmp_path / "currency"), ("python3", "handler.py"), enabled=True)
    intent = make_intent("currency_rate", action=Handler("currency:rate"), slots={}, templates={})
    process = PluginProcess(plugin, "currency:rate", {"home": "XYZ"})
    resolved = process.resolve(Match(intent, {}, "es"))
    assert resolved == Failure(
        "plugin currency: Revisa [plugins.config.currency]: home debe ser uno de AUD, BRL, CAD,"
        + " CHF, CLP, CNY, COP, EUR, GBP, JPY, MXN, PEN, USD"
    )


def test_the_date_said_carries_the_year_when_it_is_not_this_one() -> None:
    january = datetime(2027, 1, 2, 9, 0, tzinfo=BOGOTA)
    opener = FakeOpener(
        {frankfurter("EUR"): ok({"date": date(2026, 12, 31).isoformat(), "rates": {"EUR": 0.9}})}
    )
    assert rate(opener, {"currency": "EUR", "target": "USD"}, now=january)["reply"] == (
        "Un euro equivale a 1,1111 dólares, con la tasa del BCE del 31 de diciembre de 2026."
    )
