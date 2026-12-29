"""The weather plugin (D-156): Open-Meteo, then wttr.in, said in Spanish or English; a
misspelled place through Nominatim (D-159). No real network: the opener answers only
what a test set up, and fails the test otherwise."""

import io
import json
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import pytest

from orfeo.adapters.manifests.yaml_directory import YamlManifestDirectory
from orfeo.adapters.matching.hassil_matcher import HassilMatcher
from orfeo.adapters.plugins.process import PluginProcess
from orfeo.application.ports import Failure
from orfeo.domain.catalog import Catalog, Match
from orfeo.domain.intent import Handler
from orfeo.domain.plugins import Plugin
from plugin_kit import Deadline, serve
from tests.factories import make_intent
from weather.handler import handlers, sky, split_when

PLUGIN = Path(__file__).parents[3] / "contrib" / "plugins" / "weather"


@dataclass
class Canned:
    status: int
    body: bytes

    def read(self) -> bytes:
        return self.body


@dataclass
class FakeOpener:
    """Answers each URL it was given once, in any order; any other request fails the test."""

    answers: dict[str, Canned | Exception]
    calls: list[tuple[str, float]] = field(default_factory=list[tuple[str, float]])
    agents: set[str] = field(default_factory=set[str])

    def __call__(self, request: urllib.request.Request, *, timeout: float) -> Canned:
        if request.full_url not in self.answers:
            pytest.fail(f"unexpected request to {request.full_url}")
        self.calls.append((request.full_url, timeout))
        self.agents.add(str(request.get_header("User-agent")))
        answer = self.answers.pop(request.full_url)
        if isinstance(answer, Exception):
            raise answer
        return answer


def ok(body: object) -> Canned:
    return Canned(200, json.dumps(body).encode())


def geocoding(name: str, lang: str = "es", country: str | None = "CO") -> str:
    params = {"name": name, "count": "5", "language": lang, "format": "json"}
    if country is not None:
        params["countryCode"] = country
    return "https://geocoding-api.open-meteo.com/v1/search?" + urllib.parse.urlencode(params)


def forecast(latitude: float, longitude: float) -> str:
    params = {
        "latitude": str(latitude),
        "longitude": str(longitude),
        "current": "temperature_2m,apparent_temperature,relative_humidity_2m,precipitation,"
        + "weather_code,wind_speed_10m,is_day",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,"
        + "precipitation_probability_max,precipitation_sum",
        "timezone": "auto",
        "forecast_days": "7",
    }
    return "https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(params)


def nominatim(q: str, lang: str = "es", country: str = "co") -> str:
    params = {
        "q": q,
        "countrycodes": country,
        "format": "jsonv2",
        "limit": "5",
        "accept-language": lang,
        "addressdetails": "1",
        "namedetails": "1",
    }
    return "https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode(params)


def wttr(place: str, lang: str = "es") -> str:
    query = "format=j1" + ("&lang=es" if lang == "es" else "")
    return f"https://wttr.in/{urllib.parse.quote(place)}?{query}"


CALI = {
    "results": [
        {"name": "Cali", "latitude": 9.4, "longitude": -74.0, "country_code": "CO"},
        {
            "name": "Santiago de Cali",
            "latitude": 3.43,
            "longitude": -76.52,
            "country_code": "CO",
            "country": "Colombia",
            "population": 2392877,
        },
        {"name": "Calima", "latitude": 3.9, "longitude": -76.5, "population": 1000},
    ]
}
# 2026-11-26 is a Thursday, today where the place is.
OPEN_METEO = {
    "current": {
        "temperature_2m": 23.8,
        "apparent_temperature": 27.7,
        "relative_humidity_2m": 85,
        "precipitation": 0.0,
        "weather_code": 3,
        "wind_speed_10m": 3.6,
        "is_day": 1,
    },
    "daily": {
        "time": [f"2026-11-{d}" for d in range(26, 31)] + ["2026-12-01", "2026-12-02"],
        "weather_code": [80, 51, 0, 55, 81, 95, 2],
        "temperature_2m_max": [28.1, 28.2, 28.2, 27.3, 26.7, 26.5, 24.9],
        "temperature_2m_min": [21.8, 20.8, 20.7, 21.0, 20.7, 20.7, 20.5],
        "precipitation_probability_max": [98, 86, 12, 45, None, 100, 100],
        "precipitation_sum": [6.5, 2.0, 0.0, 3.6, 20.4, 45.7, 10.2],
    },
}
WTTR = {
    "current_condition": [
        {
            "temp_C": "17",
            "FeelsLikeC": "19",
            "precipMM": "0.3",
            "lang_es": [{"value": "Lluvia ligera"}],
            "weatherDesc": [{"value": "Light rain"}],
        }
    ],
    "weather": [
        {
            "date": f"2026-11-{d}",
            "maxtempC": "27",
            "mintempC": "16",
            "hourly": [
                {
                    "chanceofrain": str(chance),
                    "lang_es": [{"value": "Niebla"}],
                    "weatherDesc": [{"value": "Fog"}],
                }
                for chance in (35, rain, 20)
            ],
        }
        for d, rain in ((26, 45), (27, 68), (28, 51))
    ],
    "nearest_area": [{"areaName": [{"value": "Guatape"}], "region": [{"value": "Antioquia"}]}],
}
HOME = {"home": "Guatapé", "home_latitude": 6.23, "home_longitude": -75.16}
OPEN_METEO_SOURCE = {"url": "https://open-meteo.com/", "title": "Open-Meteo"}
OSM_SOURCE = {
    "url": "https://www.openstreetmap.org/copyright",
    "title": "Nominatim, © OpenStreetMap contributors",
}
WTTR_SOURCE = {"url": "https://wttr.in/", "title": "wttr.in"}


def ask(
    opener: FakeOpener,
    handler: str = "weather:forecast",
    lang: str = "es",
    *,
    slots: dict[str, object] | None = None,
    settings: dict[str, object] | None = None,
    deadline: Callable[[], Deadline] = Deadline,
) -> tuple[object, str]:
    request = {
        "protocol": 1,
        "handler": handler,
        "intent": handler.replace("weather:", "weather_"),
        "lang": lang,
        "layer": "template",
        "slots": slots or {},
        "settings": HOME if settings is None else settings,
    }
    stdout, stderr = io.StringIO(), io.StringIO()
    serve(handlers(opener, deadline), io.StringIO(json.dumps(request)), stdout, stderr)
    assert not opener.answers, f"never asked: {list(opener.answers)}"
    return json.loads(stdout.getvalue()), stderr.getvalue()


def text_of(answer: object, key: str = "reply") -> str:
    assert isinstance(answer, dict)
    return str(cast("dict[str, object]", answer)[key])


# --- the weather now and a day's forecast ---------------------------------------------


def test_the_weather_now_at_home_needs_no_geocoding() -> None:
    answer, _ = ask(FakeOpener({forecast(6.23, -75.16): ok(OPEN_METEO)}))
    assert answer == {
        "reply": "En Guatapé, ahora: nublado, 24 grados, sensación de 28. "
        + "Hoy entre 22 y 28 grados, 98 % de probabilidad de lluvia.",
        "sources": [OPEN_METEO_SOURCE],
    }


def test_in_english() -> None:
    answer, _ = ask(FakeOpener({forecast(6.23, -75.16): ok(OPEN_METEO)}), lang="en")
    assert answer == {
        "reply": "In Guatapé, now: overcast, 24 degrees, feels like 28. "
        + "Today between 22 and 28 degrees, 98% chance of rain.",
        "sources": [OPEN_METEO_SOURCE],
    }


def test_a_place_said_is_the_most_populous_of_its_name_in_the_country() -> None:
    opener = FakeOpener({geocoding("Cali"): ok(CALI), forecast(3.43, -76.52): ok(OPEN_METEO)})
    answer, _ = ask(opener, slots={"place": "Cali", "day": "tomorrow"})
    assert answer == {
        "reply": "En Santiago de Cali, mañana: llovizna, máxima de 28 y mínima de 21 grados, "
        + "86 % de probabilidad de lluvia.",
        "sources": [OPEN_METEO_SOURCE],
    }


@pytest.mark.parametrize(
    ("day", "said"),
    [
        ("today", "hoy: chubascos, máxima de 28 y mínima de 22"),
        ("day_after", "pasado mañana: despejado, máxima de 28 y mínima de 21"),
        ("saturday", "el sábado: despejado, máxima de 28 y mínima de 21"),
        ("thursday", "el jueves: chubascos, máxima de 28 y mínima de 22"),
        ("wednesday", "el miércoles: parcialmente nublado, máxima de 25 y mínima de 21"),
    ],
)
def test_a_day_counts_from_the_place_s_today_and_a_weekday_is_the_next_one(
    day: str, said: str
) -> None:
    answer, _ = ask(FakeOpener({forecast(6.23, -75.16): ok(OPEN_METEO)}), slots={"day": day})
    assert text_of(answer).startswith(f"En Guatapé, {said} grados")


def test_a_day_without_a_rain_chance_says_none() -> None:
    answer, _ = ask(
        FakeOpener({forecast(6.23, -75.16): ok(OPEN_METEO)}), lang="en", slots={"day": "monday"}
    )
    assert answer == {
        "reply": "In Guatapé, on Monday: showers, a high of 27 and a low of 21 degrees.",
        "sources": [OPEN_METEO_SOURCE],
    }


# Shaped as Nominatim answered "Medelin" in Colombia (2026-11-26), cut down.
MEDELIN = [
    {
        "lat": "6.2443382",
        "lon": "-75.5735530",
        "addresstype": "city",
        "place_rank": 14,
        "importance": 0.6464953092484735,
        "name": "Perímetro Urbano Medellín",
        "address": {"city": "Perímetro Urbano Medellín", "state": "Antioquia"},
        "namedetails": {
            "name": "Perímetro Urbano Medellín",
            "_place_name": "Medellín",
            "_place_name:es": "Medellín",
            "name:en": "Medellín",
        },
    },
    {
        "lat": "2.44",
        "lon": "-76.74",
        "addresstype": "farm",
        "place_rank": 22,
        "importance": 0.9,
        "name": "Medelin",
        "address": {"farm": "Medelin", "state": "Cauca"},
    },
]
MEDELLIN_PH = {
    "results": [
        {
            "name": "Medellin",
            "latitude": 11.13,
            "longitude": 123.96,
            "country_code": "PH",
            "country": "Filipinas",
            "admin1": "Visayas Central",
            "population": 11741,
        }
    ]
}


def test_a_misspelled_place_is_found_in_the_country_by_nominatim_and_named() -> None:
    opener = FakeOpener(
        {
            geocoding("Medelin"): ok({"generationtime_ms": 0.1}),
            nominatim("Medelin"): ok(MEDELIN),
            forecast(6.2443382, -75.573553): ok(OPEN_METEO),
        }
    )
    answer, _ = ask(opener, slots={"place": "Medelin", "day": "today"})
    assert answer == {
        "reply": "En Medellín, hoy: chubascos, máxima de 28 y mínima de 22 grados, "
        + "98 % de probabilidad de lluvia.",
        "sources": [OPEN_METEO_SOURCE, OSM_SOURCE],
    }
    assert opener.agents == {"orfeo-plugin/0.1"}


def test_nominatim_s_place_is_the_most_important_city_town_or_village() -> None:
    town = {**MEDELIN[0], "addresstype": "town", "importance": 0.3, "lat": "1", "lon": "2"}
    town["namedetails"] = {"name": "Medelincito"}
    village = {**town, "addresstype": "village", "importance": 0.5, "lat": "3", "lon": "4"}
    village["namedetails"] = {"name": "Medelinita", "name:en": "Little Medelin"}
    opener = FakeOpener(
        {
            geocoding("Medelin", lang="en"): ok({}),
            nominatim("Medelin", lang="en"): ok([MEDELIN[1], town, village]),
            forecast(3.0, 4.0): ok(OPEN_METEO),
        }
    )
    answer, _ = ask(opener, lang="en", slots={"place": "Medelin"})
    assert text_of(answer).startswith("In Little Medelin, now:")


def test_between_two_as_important_nominatim_takes_the_larger_place() -> None:
    small = {**MEDELIN[0], "place_rank": 16, "lat": "1", "lon": "2"}
    large = {**MEDELIN[0], "addresstype": "town", "place_rank": 12, "lat": "3", "lon": "4"}
    opener = FakeOpener(
        {
            geocoding("Medelin"): ok({}),
            nominatim("Medelin"): ok([small, large]),
            forecast(3.0, 4.0): ok(OPEN_METEO),
        }
    )
    assert text_of(ask(opener, slots={"place": "Medelin"})[0]).startswith("En Medellín, ahora")


def test_a_near_miss_abroad_is_not_the_answer() -> None:
    """Open-Meteo once gave "Medelin" as Medellin in the Philippines."""
    opener = FakeOpener(
        {
            geocoding("Medelín"): ok({"generationtime_ms": 0.1}),
            geocoding("Medelin"): ok({"results": []}),
            nominatim("Medelín"): ok([MEDELIN[1]]),
            geocoding("Medelín", country=None): ok({}),
            geocoding("Medelin", country=None): ok(MEDELLIN_PH),
        }
    )
    answer, _ = ask(opener, slots={"place": "Medelín", "day": "today"})
    assert answer == {"error": "No encontré «Medelín» en Colombia."}


def test_a_place_of_that_very_name_abroad_is_said_with_its_country() -> None:
    opener = FakeOpener(
        {
            geocoding("medellin"): ok({}),
            nominatim("medellin"): ok([]),
            geocoding("medellin", country=None): ok(MEDELLIN_PH),
            forecast(11.13, 123.96): ok(OPEN_METEO),
        }
    )
    answer, _ = ask(opener, slots={"place": "medellin", "day": "today"})
    assert text_of(answer).startswith("En Medellin (Filipinas), hoy: chubascos")


@pytest.mark.parametrize("said", ["Medellin, Filipinas", "Medellin en Visayas Central"])
def test_a_country_or_region_named_picks_the_place_there(said: str) -> None:
    in_colombia = {
        "results": [
            {
                "name": "Medellín",
                "latitude": 6.25,
                "longitude": -75.56,
                "country_code": "CO",
                "country": "Colombia",
                "admin1": "Antioquia",
                "population": 2_500_000,
            }
        ]
    }
    opener = FakeOpener(
        {
            geocoding("Medellin"): ok(in_colombia),
            nominatim(said): ok(MEDELIN),
            geocoding("Medellin", country=None): ok(
                {"results": [*in_colombia["results"], *MEDELLIN_PH["results"]]}
            ),
            forecast(11.13, 123.96): ok(OPEN_METEO),
        }
    )
    answer, _ = ask(opener, slots={"place": said})
    assert text_of(answer).startswith("En Medellin (Filipinas), ahora:")


def test_a_region_in_the_country_narrows_the_place_there() -> None:
    rionegro = {
        "results": [
            {"name": "Rionegro", "latitude": 7.3, "longitude": -73.1, "admin1": "Santander"},
            {"name": "Rionegro", "latitude": 6.15, "longitude": -75.37, "admin1": "Antioquia"},
        ]
    }
    opener = FakeOpener(
        {geocoding("Rionegro"): ok(rionegro), forecast(6.15, -75.37): ok(OPEN_METEO)}
    )
    answer, _ = ask(opener, slots={"place": "Rionegro, Antioquia"})
    assert text_of(answer).startswith("En Rionegro, ahora:")


def test_a_failing_nominatim_is_logged_and_the_lookup_goes_on(
    capsys: pytest.CaptureFixture[str],
) -> None:
    opener = FakeOpener(
        {
            geocoding("Oslo", lang="en"): ok({}),
            nominatim("Oslo", lang="en"): Canned(429, b"{}"),
            geocoding("Oslo", lang="en", country=None): ok(
                {
                    "results": [
                        {
                            "name": "Oslo",
                            "latitude": 59.91,
                            "longitude": 10.75,
                            "country_code": "NO",
                            "country": "Norway",
                        }
                    ]
                }
            ),
            forecast(59.91, 10.75): ok(OPEN_METEO),
        }
    )
    answer, _ = ask(opener, lang="en", slots={"place": "Oslo"})
    assert text_of(answer).startswith("In Oslo (Norway), now:")
    assert answer == {"reply": text_of(answer), "sources": [OPEN_METEO_SOURCE]}
    assert capsys.readouterr().err == "nominatim: nominatim.openstreetmap.org: HTTP 429\n"


@pytest.mark.parametrize(
    ("lang", "settings", "said"),
    [
        ("es", HOME, "No encontré «Xyzzy» en Colombia."),
        ("en", HOME, "I couldn't find “Xyzzy” in Colombia."),
        ("en", {"country_code": "zz"}, "I couldn't find “Xyzzy” in the country ZZ."),
    ],
)
def test_a_place_found_nowhere_is_said_plainly_and_no_other_source_is_asked(
    lang: str, settings: dict[str, object], said: str
) -> None:
    country = str(settings.get("country_code", "CO")).upper()
    opener = FakeOpener(
        {
            geocoding("Xyzzy", lang=lang, country=country): ok({}),
            nominatim("Xyzzy", lang=lang, country=country.lower()): ok([]),
            geocoding("Xyzzy", lang=lang, country=None): ok({}),
        }
    )
    answer, _ = ask(opener, lang=lang, slots={"place": "Xyzzy"}, settings=settings)
    assert answer == {"error": said}


def test_a_place_named_with_its_country_and_found_nowhere_is_said_as_said() -> None:
    opener = FakeOpener(
        {
            geocoding("Xyzzy"): ok({}),
            nominatim("Xyzzy, Perú"): ok([]),
            geocoding("Xyzzy", country=None): ok({}),
        }
    )
    answer, _ = ask(opener, slots={"place": "Xyzzy, Perú"})
    assert answer == {"error": "No encontré el lugar «Xyzzy, Perú»."}


@pytest.mark.parametrize(
    "body",
    [
        {**OPEN_METEO, "current": []},
        {**OPEN_METEO, "daily": {**OPEN_METEO["daily"], "time": "2026-11-26"}},
        {**OPEN_METEO, "current": {**OPEN_METEO["current"], "temperature_2m": None}},
    ],
)
def test_an_open_meteo_answer_of_another_shape_falls_back(body: object) -> None:
    opener = FakeOpener({forecast(6.23, -75.16): ok(body), wttr("Guatapé"): ok(WTTR)})
    answer, _ = ask(opener)
    assert text_of(answer).startswith("En Guatape, Antioquia, ahora:")


def test_a_failing_open_meteo_falls_back_to_wttr_which_names_its_area() -> None:
    opener = FakeOpener(
        {
            geocoding("Guatapé"): Canned(503, b"{}"),
            wttr("Guatapé"): ok(WTTR),
        }
    )
    answer, _ = ask(opener, slots={"place": "Guatapé"})
    assert answer == {
        "reply": "En Guatape, Antioquia, ahora: lluvia ligera, 17 grados, sensación de 19. "
        + "Hoy entre 16 y 27 grados, 45 % de probabilidad de lluvia.",
        "sources": [WTTR_SOURCE],
    }


def test_wttr_without_a_region_names_its_area_alone() -> None:
    body = {**WTTR, "nearest_area": [{"areaName": [{"value": "Guatape"}]}]}
    opener = FakeOpener({forecast(6.23, -75.16): Canned(503, b""), wttr("Guatapé"): ok(body)})
    assert text_of(ask(opener)[0]).startswith("En Guatape, ahora: lluvia ligera")


def test_an_open_meteo_error_answer_falls_back_too() -> None:
    opener = FakeOpener(
        {
            forecast(6.23, -75.16): ok({"error": True, "reason": "Invalid latitude"}),
            wttr("Guatapé", lang="en"): ok(WTTR),
        }
    )
    answer, _ = ask(opener, lang="en", slots={"day": "tomorrow"})
    assert answer == {
        "reply": "In Guatape, Antioquia, tomorrow: fog, a high of 27 and a low of 16 degrees, "
        + "68% chance of rain.",
        "sources": [WTTR_SOURCE],
    }


def test_a_day_past_the_forecast_says_how_far_it_reaches() -> None:
    opener = FakeOpener({forecast(6.23, -75.16): Canned(500, b""), wttr("Guatapé"): ok(WTTR)})
    answer, _ = ask(opener, slots={"day": "monday"})
    assert answer == {"error": "El pronóstico solo llega hasta el sábado 28."}


def test_when_both_fail_the_user_is_told_and_the_log_gets_why() -> None:
    opener = FakeOpener(
        {
            forecast(6.23, -75.16): ok({"current": {}}),
            wttr("Guatapé"): Canned(200, b"Unknown location; please try ~Guatape"),
        }
    )
    answer, log = ask(opener)
    assert answer == {"error": "Ninguna fuente respondió; inténtalo más tarde."}
    assert log == (
        "weather:forecast: open-meteo: unexpected answer (KeyError); wttr.in: wttr.in: not JSON\n"
    )


def test_open_meteo_leaves_wttr_time_within_the_kit_s_deadline() -> None:
    times = iter([0.0, 0.0, 3.0])
    opener = FakeOpener({forecast(6.23, -75.16): Canned(503, b""), wttr("Guatapé"): ok(WTTR)})
    _ = ask(opener, deadline=lambda: Deadline(4.0, lambda: next(times)))
    [(_, open_meteo), (_, wttr_in)] = opener.calls
    assert 0 < open_meteo <= 2.5
    assert wttr_in == 1.0


@pytest.mark.parametrize(
    ("code", "es", "en"),
    [
        (0, "despejado", "clear"),
        (2, "parcialmente nublado", "partly cloudy"),
        (45, "niebla", "fog"),
        (57, "llovizna", "drizzle"),
        (65, "lluvia", "rain"),
        (75, "nieve", "snow"),
        (82, "chubascos", "showers"),
        (86, "chubascos de nieve", "snow showers"),
        (99, "tormenta", "thunderstorms"),
        (30, "tiempo variable", "mixed weather"),
    ],
)
def test_wmo_codes_in_words(code: int, es: str, en: str) -> None:
    assert (sky(code, "es"), sky(code, "en")) == (es, en)


# --- will it rain ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("day", "lang", "said"),
    [
        ("tomorrow", "es", "En Guatapé, mañana: probablemente sí, 86 % de probabilidad de lluvia."),
        (
            "saturday",
            "es",
            "En Guatapé, el sábado: probablemente no, 12 % de probabilidad de lluvia.",
        ),
        ("sunday", "en", "In Guatapé, on Sunday: it might, 45% chance of rain."),
        ("monday", "en", "In Guatapé, on Monday: showers."),
    ],
)
def test_will_it_rain_on_a_day(day: str, lang: str, said: str) -> None:
    opener = FakeOpener({forecast(6.23, -75.16): ok(OPEN_METEO)})
    answer, _ = ask(opener, "weather:rain", lang, slots={"day": day})
    assert answer == {"reply": said, "sources": [OPEN_METEO_SOURCE]}


def test_without_a_day_it_is_whether_it_rains_now_and_today_s_chance() -> None:
    raining = {**OPEN_METEO, "current": {**OPEN_METEO["current"], "weather_code": 61}}
    answer, _ = ask(FakeOpener({forecast(6.23, -75.16): ok(raining)}), "weather:rain")
    assert answer == {
        "reply": "En Guatapé, ahora: está lloviendo. Hoy, 98 % de probabilidad de lluvia.",
        "sources": [OPEN_METEO_SOURCE],
    }
    answer, _ = ask(FakeOpener({forecast(6.23, -75.16): ok(OPEN_METEO)}), "weather:rain", "en")
    assert answer == {
        "reply": "In Guatapé, right now: it is not raining. Today, a 98% chance of rain.",
        "sources": [OPEN_METEO_SOURCE],
    }


def test_rain_now_without_today_s_chance_says_only_now() -> None:
    chances = [None, 86, 12, 45, None, 100, 100]
    body = {
        **OPEN_METEO,
        "daily": {**OPEN_METEO["daily"], "precipitation_probability_max": chances},
    }
    answer, _ = ask(FakeOpener({forecast(6.23, -75.16): ok(body)}), "weather:rain")
    assert text_of(answer) == "En Guatapé, ahora: no está lloviendo."


def test_wttr_s_rain_now_is_its_precipitation() -> None:
    opener = FakeOpener({forecast(6.23, -75.16): Canned(503, b""), wttr("Guatapé"): ok(WTTR)})
    answer, _ = ask(opener, "weather:rain", slots={"day": "now"})
    assert answer == {
        "reply": "En Guatape, Antioquia, ahora: está lloviendo. "
        + "Hoy, 45 % de probabilidad de lluvia.",
        "sources": [WTTR_SOURCE],
    }


# --- settings and slots -------------------------------------------------------------------


def test_the_country_code_setting_narrows_geocoding() -> None:
    opener = FakeOpener(
        {
            geocoding("Cali", country="PE"): ok(CALI),
            forecast(3.43, -76.52): ok(OPEN_METEO),
        }
    )
    answer, _ = ask(opener, slots={"place": "Cali"}, settings={"country_code": "pe"})
    assert text_of(answer).startswith("En Santiago de Cali (Colombia), ahora:")


def test_home_without_coordinates_is_geocoded() -> None:
    opener = FakeOpener({geocoding("Cali"): ok(CALI), forecast(3.43, -76.52): ok(OPEN_METEO)})
    answer, _ = ask(opener, settings={"home": "Cali"})
    assert text_of(answer).startswith("En Santiago de Cali, ahora:")


@pytest.mark.parametrize(
    ("lang", "said"),
    [
        ("es", "Dime el lugar, o configura home en [plugins.config.weather]."),
        ("en", "Name the place, or set home in [plugins.config.weather]."),
    ],
)
def test_no_place_and_no_home_asks_for_one(lang: str, said: str) -> None:
    assert ask(FakeOpener({}), lang=lang, settings={})[0] == {"error": said}


def test_every_settings_problem_is_reported_together(capsys: pytest.CaptureFixture[str]) -> None:
    settings: dict[str, object] = {
        "home": " ",
        "home_latitude": "6.2",
        "units": "metric",
        "country_code": "COL",
    }
    answer, _ = ask(
        FakeOpener({}), "weather:rain", "en", slots={"place": "Cali"}, settings=settings
    )
    problems = (
        "unknown setting 'units'; home must be a place name; home_latitude must be a number; "
        + "home_latitude and home_longitude go together; "
        + "country_code must be two letters, such as CO"
    )
    assert answer == {"error": f"weather settings: {problems}"}
    # Orfeo shows an error's first 120 characters; its log has every problem.
    assert capsys.readouterr().err == f"weather settings: {problems}\n"


@pytest.mark.parametrize(
    ("settings", "problem"),
    [
        ({"home": "X", "home_latitude": 91, "home_longitude": 0}, "home_latitude must be between"),
        ({"home": "X", "home_latitude": 0, "home_longitude": True}, "home_longitude must be a"),
        ({"home_latitude": 6, "home_longitude": -75}, "need home, the name to say"),
        ({"home": 3}, "home must be a place name"),
    ],
)
def test_coordinates_are_checked(settings: dict[str, object], problem: str) -> None:
    answer, _ = ask(FakeOpener({}), slots={"place": "Cali"}, settings=settings)
    assert problem in text_of(answer, "error")


def test_a_day_the_manifest_does_not_name_is_asked_about() -> None:
    answer, _ = ask(FakeOpener({}), slots={"day": "someday"})
    assert answer == {"error": "¿Qué día?"}


# --- as Orfeo runs it ------------------------------------------------------------------


def test_orfeo_runs_the_handler_in_its_own_directory() -> None:
    """A fresh `python3` in the plugin's directory, as Orfeo runs it: no settings and no
    place, so it answers without the network."""
    plugin = Plugin("weather", str(PLUGIN), ("python3", "handler.py"), enabled=True)
    intent = make_intent("weather_rain", action=Handler("weather:rain"), slots={}, templates={})
    process = PluginProcess(plugin, "weather:rain", {})
    assert process.resolve(Match(intent, {}, "en")) == Failure(
        "plugin weather: Name the place, or set home in [plugins.config.weather]."
    )


# --- a day left at the end of the place (D-163) ----------------------------------------


@pytest.mark.parametrize(
    ("said", "place", "day"),
    [
        ("Oslo right now", "Oslo", "now"),
        ("Oslo now?", "Oslo", "now"),
        ("Paris this weekend", "Paris", "saturday"),
        ("Cali tomorrow", "Cali", "tomorrow"),
        ("Cali, the day after tomorrow", "Cali", "day_after"),
        ("London on Friday", "London", "friday"),
        ("Bogotá ahorita", "Bogotá", "now"),
        ("Bogotá ya", "Bogotá", "now"),
        ("Pasto en este momento", "Pasto", "now"),
        ("Cali pasado mañana", "Cali", "day_after"),
        ("Medellín hoy", "Medellín", "today"),
        ("Cartagena el miércoles", "Cartagena", "wednesday"),
        ("Cartagena el miercoles", "Cartagena", "wednesday"),
        ("Santa Marta este fin de semana", "Santa Marta", "saturday"),
        ("San Juan", "San Juan", None),
        ("Mañana", "Mañana", None),
    ],
)
def test_a_day_said_after_the_place_is_not_part_of_it(
    said: str, place: str, day: str | None
) -> None:
    assert split_when(said) == (place, day)


def test_a_trailing_day_fills_the_day_and_leaves_the_place() -> None:
    oslo = {
        "results": [
            {
                "name": "Oslo",
                "latitude": 59.91,
                "longitude": 10.75,
                "country_code": "NO",
                "population": 580_000,
            }
        ]
    }
    opener = FakeOpener(
        {
            geocoding("Oslo", lang="en"): ok(oslo),
            forecast(59.91, 10.75): ok(OPEN_METEO),
        }
    )
    answer, _ = ask(opener, lang="en", slots={"place": "Oslo tomorrow"}, settings={})
    assert text_of(answer).startswith("In Oslo, tomorrow: drizzle")


def test_a_day_said_wins_over_one_left_in_the_place() -> None:
    opener = FakeOpener({geocoding("Cali"): ok(CALI), forecast(3.43, -76.52): ok(OPEN_METEO)})
    answer, _ = ask(opener, slots={"place": "Cali hoy", "day": "tomorrow"})
    assert text_of(answer).startswith("En Santiago de Cali, mañana:")


@pytest.fixture(scope="module")
def manifests() -> HassilMatcher:
    loaded = YamlManifestDirectory(PLUGIN).load()
    assert loaded.problems == []
    return HassilMatcher(Catalog(loaded.intents))


@pytest.mark.parametrize(
    ("said", "intent", "slots"),
    [
        ("how cold is it in Oslo right now", "weather_forecast", {"place": "Oslo", "day": "now"}),
        (
            "what's the temperature in Paris tomorrow",
            "weather_forecast",
            {"place": "Paris", "day": "tomorrow"},
        ),
        (
            "give me the forecast for Cali for Friday",
            "weather_forecast",
            {"place": "Cali", "day": "friday"},
        ),
        ("is it raining in Bogotá right now", "weather_rain", {"place": "Bogotá", "day": "now"}),
        (
            "do i need an umbrella in London today",
            "weather_rain",
            {"place": "London", "day": "today"},
        ),
        (
            "cuál es el pronóstico para Pasto el sábado",
            "weather_forecast",
            {"place": "Pasto", "day": "saturday"},
        ),
        ("está lloviendo en Cali ahorita", "weather_rain", {"place": "Cali", "day": "now"}),
        (
            "necesito paraguas en Bogotá mañana",
            "weather_rain",
            {"place": "Bogotá", "day": "tomorrow"},
        ),
        (
            "qué tiempo hace en Medellín hoy",
            "weather_forecast",
            {"place": "Medellín", "day": "today"},
        ),
        ("hace frío en Bogotá ya", "weather_forecast", {"place": "Bogotá", "day": "now"}),
        ("hace calor en Cali", "weather_forecast", {"place": "Cali"}),
        (
            "va a hacer frío mañana en Tunja",
            "weather_forecast",
            {"place": "Tunja", "day": "tomorrow"},
        ),
        ("cuánto calor hace en Barranquilla", "weather_forecast", {"place": "Barranquilla"}),
        ("qué temperatura hace", "weather_forecast", {}),
        ("a cuántos grados estamos", "weather_forecast", {}),
        ("is it cold in London", "weather_forecast", {"place": "London"}),
        (
            "is it going to be hot tomorrow in Paris",
            "weather_forecast",
            {"place": "Paris", "day": "tomorrow"},
        ),
        (
            "will it be chilly in Oslo right now",
            "weather_forecast",
            {"place": "Oslo", "day": "now"},
        ),
        ("how many degrees is it", "weather_forecast", {}),
    ],
)
def test_a_day_after_the_place_is_the_day_slot_by_template(
    manifests: HassilMatcher, said: str, intent: str, slots: dict[str, object]
) -> None:
    found = manifests.match(said)
    assert found is not None
    assert (found.intent.id, found.slots) == (intent, slots)


# --- a famous place abroad over a small namesake at home (D-164) ------------------------


def everywhere(name: str, lang: str = "es") -> str:
    params = {"name": name, "count": "10", "language": lang, "format": "json"}
    return "https://geocoding-api.open-meteo.com/v1/search?" + urllib.parse.urlencode(params)


def place(name: str, cc: str, population: int | None, lat: float, **more: object) -> object:
    found: dict[str, object] = {"name": name, "latitude": lat, "longitude": 1.0}
    found |= {"country_code": cc, "population": population, "feature_code": "PPL"} | more
    return found


PARIS_HOME = {"results": [place("París", "CO", None, 6.0, admin1="Antioquia")]}
PARIS_ANYWHERE = {
    "results": [
        place("París", "FR", 2_138_551, 48.85, country="Francia", feature_code="PPLC"),
        place("Paris", "US", 24_782, 33.0, country="Estados Unidos"),
        place("Parisópolis", "BR", 9_000_000, -23.0, country="Brasil"),
        place("París", "CO", None, 6.0),
    ]
}


def test_paris_is_the_capital_of_france_not_a_hamlet_at_home() -> None:
    opener = FakeOpener(
        {
            geocoding("Paris"): ok(PARIS_HOME),
            everywhere("Paris"): ok(PARIS_ANYWHERE),
            forecast(48.85, 1.0): ok(OPEN_METEO),
        }
    )
    answer, _ = ask(opener, slots={"place": "Paris"})
    assert text_of(answer).startswith("En París (Francia), ahora:")


@pytest.mark.parametrize(
    ("home", "abroad"),
    [
        (68_876, 233_532),  # Granada, Meta: 50 000 or more stays home
        (5_911, 86_526),  # Toledo, Norte de Santander: Toledo, Spain is under 100 000
        (20_000, 150_000),  # under ten times larger
    ],
)
def test_a_namesake_at_home_stays_unless_the_one_abroad_is_far_larger(
    home: int, abroad: int
) -> None:
    answers: dict[str, Canned | Exception] = {
        geocoding("Granada"): ok({"results": [place("Granada", "CO", home, 4.0)]}),
        forecast(4.0, 1.0): ok(OPEN_METEO),
    }
    if home < 50_000:
        answers[everywhere("Granada")] = ok(
            {"results": [place("Granada", "ES", abroad, 37.0, country="España")]}
        )
    answer, _ = ask(FakeOpener(answers), slots={"place": "Granada"})
    assert text_of(answer).startswith("En Granada, ahora:")


def test_a_region_named_keeps_the_place_at_home() -> None:
    opener = FakeOpener({geocoding("París"): ok(PARIS_HOME), forecast(6.0, 1.0): ok(OPEN_METEO)})
    answer, _ = ask(opener, slots={"place": "París, Antioquia"})
    assert text_of(answer).startswith("En París, ahora:")


def test_a_country_abroad_is_never_the_famous_place() -> None:
    armenia = {"results": [place("Armenia", "CO", 2_035, 6.1)]}
    country = place("Armenia", "AM", 3_086_700, 40.0, feature_code="PCLI")
    opener = FakeOpener(
        {
            geocoding("Armenia"): ok(armenia),
            everywhere("Armenia"): ok({"results": [country]}),
            forecast(6.1, 1.0): ok(OPEN_METEO),
        }
    )
    assert text_of(ask(opener, slots={"place": "Armenia"})[0]).startswith("En Armenia, ahora")


def test_a_failing_search_abroad_keeps_the_place_at_home(
    capsys: pytest.CaptureFixture[str],
) -> None:
    opener = FakeOpener(
        {
            geocoding("Paris"): ok(PARIS_HOME),
            everywhere("Paris"): Canned(503, b""),
            forecast(6.0, 1.0): ok(OPEN_METEO),
        }
    )
    assert text_of(ask(opener, slots={"place": "Paris"})[0]).startswith("En París, ahora")
    assert capsys.readouterr().err == "open-meteo abroad: geocoding-api.open-meteo.com: HTTP 503\n"
