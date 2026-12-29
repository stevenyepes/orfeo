"""The weather plugin's handlers (D-156): the weather now or a day's forecast, and
whether it will rain, from Open-Meteo, or wttr.in when Open-Meteo fails. A place
Open-Meteo does not know in the country, misspelled, is looked up with Nominatim
(D-159)."""

import re
import sys
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import cast
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from plugin_kit import (
    Attempt,
    Deadline,
    FetchError,
    Opener,
    PluginError,
    Request,
    Source,
    first_answer,
    get_json,
    number,
    reply,
    serve,
)

GEOCODING = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST = "https://api.open-meteo.com/v1/forecast"
WTTR = "https://wttr.in/"
NOMINATIM = "https://nominatim.openstreetmap.org/search"
OPEN_METEO = Source("https://open-meteo.com/", "Open-Meteo")
WTTR_SOURCE = Source("https://wttr.in/", "wttr.in")
OSM = Source("https://www.openstreetmap.org/copyright", "Nominatim, © OpenStreetMap contributors")

OPEN_METEO_SECONDS = 2.5
"""At most this much of the chain's time for Open-Meteo's calls, so a slow answer still
leaves wttr.in a chance."""

NOMINATIM_SECONDS = 1.5
"""At most this much of Open-Meteo's time for the one Nominatim call (some 0.9 s)."""

SMALL_AT_HOME = 50_000
"""A place in the country below this many people (or of unknown size) may be a
namesake of a famous place abroad: Paris is París, Antioquia, of no known size (D-164)."""
BIGGER_ABROAD = 10
LARGE_ABROAD = 100_000
"""The place abroad of the same name wins when it is this many times larger, and at
least this large: Córdoba (Argentina) over Córdoba, Bolívar (6 597), but not a Toledo
of 50 000 over Toledo, Norte de Santander."""

SETTLEMENTS = ("city", "town", "village")
"""The Nominatim results that are a place to give the weather for, not a farm or a
street of that name."""

CURRENT = (
    "temperature_2m,apparent_temperature,relative_humidity_2m,precipitation,weather_code,"
    + "wind_speed_10m,is_day"
)
DAILY = (
    "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,"
    + "precipitation_sum"
)

DAYS = ("now", "today", "tomorrow", "day_after")
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
SETTINGS = ("home", "home_latitude", "home_longitude", "country_code")

_WMO: dict[str, list[tuple[range, str]]] = {
    "es": [
        (range(0, 1), "despejado"),
        (range(1, 2), "mayormente despejado"),
        (range(2, 3), "parcialmente nublado"),
        (range(3, 4), "nublado"),
        (range(45, 49), "niebla"),
        (range(51, 58), "llovizna"),
        (range(61, 68), "lluvia"),
        (range(71, 78), "nieve"),
        (range(80, 83), "chubascos"),
        (range(85, 87), "chubascos de nieve"),
        (range(95, 100), "tormenta"),
    ],
    "en": [
        (range(0, 1), "clear"),
        (range(1, 2), "mainly clear"),
        (range(2, 3), "partly cloudy"),
        (range(3, 4), "overcast"),
        (range(45, 49), "fog"),
        (range(51, 58), "drizzle"),
        (range(61, 68), "rain"),
        (range(71, 78), "snow"),
        (range(80, 83), "showers"),
        (range(85, 87), "snow showers"),
        (range(95, 100), "thunderstorms"),
    ],
}
_WET_CODES = (*range(51, 68), *range(80, 83), *range(95, 100))
"""WMO codes that are rain in some form: drizzle, rain, showers, thunderstorms."""

_DAY_NAMES = {
    "es": ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"),
    "en": ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
}
_SAID = {
    "es": {
        "now": "ahora",
        "today": "hoy",
        "tomorrow": "mañana",
        "day_after": "pasado mañana",
    },
    "en": {
        "now": "now",
        "today": "today",
        "tomorrow": "tomorrow",
        "day_after": "the day after tomorrow",
    },
}


@dataclass(frozen=True, slots=True)
class Settings:
    home: str | None
    home_at: tuple[float, float] | None
    country_code: str


@dataclass(frozen=True, slots=True)
class Now:
    sky: str
    temperature: float
    feels_like: float
    raining: bool


@dataclass(frozen=True, slots=True)
class Day:
    day: date
    sky: str
    high: float
    low: float
    rain_chance: float | None


@dataclass(frozen=True, slots=True)
class Weather:
    place: str
    now: Now
    days: tuple[Day, ...]


@dataclass(frozen=True, slots=True)
class Place:
    name: str
    latitude: float
    longitude: float
    osm: bool = False
    """Found by Nominatim, whose data is OpenStreetMap's (ODbL): the answer names it."""
    population: float = 0
    """Open-Meteo's, 0 when it gives none."""


@dataclass(frozen=True, slots=True)
class Said:
    """A place as said: its name, and the country or region named after it ("Manila,
    Filipinas", "Rionegro en Antioquia"), if any."""

    text: str
    name: str
    within: str | None


_COUNTRIES = {
    "AR": ("Argentina", "Argentina"),
    "BO": ("Bolivia", "Bolivia"),
    "BR": ("Brasil", "Brazil"),
    "CA": ("Canadá", "Canada"),
    "CL": ("Chile", "Chile"),
    "CO": ("Colombia", "Colombia"),
    "CR": ("Costa Rica", "Costa Rica"),
    "CU": ("Cuba", "Cuba"),
    "DE": ("Alemania", "Germany"),
    "DO": ("República Dominicana", "the Dominican Republic"),
    "EC": ("Ecuador", "Ecuador"),
    "ES": ("España", "Spain"),
    "FR": ("Francia", "France"),
    "GB": ("el Reino Unido", "the United Kingdom"),
    "GT": ("Guatemala", "Guatemala"),
    "HN": ("Honduras", "Honduras"),
    "IT": ("Italia", "Italy"),
    "MX": ("México", "Mexico"),
    "NI": ("Nicaragua", "Nicaragua"),
    "PA": ("Panamá", "Panama"),
    "PE": ("Perú", "Peru"),
    "PR": ("Puerto Rico", "Puerto Rico"),
    "PT": ("Portugal", "Portugal"),
    "PY": ("Paraguay", "Paraguay"),
    "SV": ("El Salvador", "El Salvador"),
    "US": ("Estados Unidos", "the United States"),
    "UY": ("Uruguay", "Uruguay"),
    "VE": ("Venezuela", "Venezuela"),
}
"""The configured country as a reply names it; any other is said by its code."""

_WITHIN = re.compile(r"^(?P<name>.+?)(?:\s*,\s*|\s+(?:en|in)\s+)(?P<within>[^,]+?)$")


class NotFound(Exception):  # noqa: N818 - a place not found is an answer, not an error kind
    """Open-Meteo knows no such place: an answer to say, not a source failing."""


def _es(lang: str) -> bool:
    return lang == "es"


def read_settings(settings: Mapping[str, object], lang: str) -> Settings:
    """`[plugins.config.weather]`, every problem reported together."""
    problems = [f"unknown setting {key!r}" for key in settings if key not in SETTINGS]
    home = settings.get("home")
    if home is not None and (not isinstance(home, str) or not home.strip()):
        problems.append("home must be a place name")
    coordinates: list[float] = []
    for key, limit in (("home_latitude", 90), ("home_longitude", 180)):
        value = settings.get(key)
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int | float):
            problems.append(f"{key} must be a number")
        elif not -limit <= value <= limit:
            problems.append(f"{key} must be between -{limit} and {limit}")
        else:
            coordinates.append(float(value))
    if ("home_latitude" in settings) != ("home_longitude" in settings):
        problems.append("home_latitude and home_longitude go together")
    elif "home_latitude" in settings and home is None:
        problems.append("home_latitude and home_longitude need home, the name to say")
    country = settings.get("country_code", "CO")
    if not isinstance(country, str) or len(country) != 2 or not country.isalpha():
        problems.append("country_code must be two letters, such as CO")
    if problems:
        _ = sys.stderr.write(f"weather settings: {'; '.join(problems)}\n")
        said = "Configuración de weather" if _es(lang) else "weather settings"
        raise PluginError(f"{said}: {'; '.join(problems)}")
    return Settings(
        home.strip() if isinstance(home, str) else None,
        (coordinates[0], coordinates[1]) if len(coordinates) == 2 else None,
        str(country).upper(),
    )


def _strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _same(one: str, other: str) -> bool:
    """The same name but for accents and case: "Medellin" is "Medellín", not "Medelin"."""
    return _strip_accents(one).casefold().strip() == _strip_accents(other).casefold().strip()


def read_said(text: str) -> Said:
    if found := _WITHIN.match(text.strip()):
        return Said(text, found["name"].strip(), found["within"].strip())
    return Said(text, text.strip(), None)


def country_name(code: str, lang: str) -> str:
    names = _COUNTRIES.get(code.upper())
    if names is None:
        return f"el país {code.upper()}" if _es(lang) else f"the country {code.upper()}"
    return names[0] if _es(lang) else names[1]


def _number(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        raise TypeError(type(value).__name__)
    return float(value)


def _table(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise TypeError(type(value).__name__)
    return cast("dict[str, object]", value)


def _list(value: object) -> list[object]:
    if not isinstance(value, list):
        raise TypeError(type(value).__name__)
    return cast("list[object]", value)


def sky(code: int, lang: str) -> str:
    """A WMO weather code in words."""
    for codes, words in _WMO.get(lang, _WMO["en"]):
        if code in codes:
            return words
    return "tiempo variable" if _es(lang) else "mixed weather"


class Sources:
    """Open-Meteo, then wttr.in, within one deadline."""

    def __init__(self, opener: Opener | None = None) -> None:
        self._opener: Opener | None = opener

    def get(self, url: str, params: Mapping[str, str], timeout: float) -> object:
        if self._opener is None:
            return get_json(url, params=params, timeout=timeout)
        return get_json(url, params=params, timeout=timeout, opener=self._opener)

    def weather(
        self, place: str, settings: Settings, lang: str, deadline: Deadline, *, home: bool
    ) -> tuple[Weather, list[Source]]:
        attempts = [
            Attempt(
                "open-meteo",
                lambda left: self.open_meteo(place, settings, lang, left, home=home),
            ),
            Attempt("wttr.in", lambda left: (self.wttr(place, lang, left), [WTTR_SOURCE])),
        ]
        return first_answer(attempts, deadline).value

    def open_meteo(
        self, said: str, settings: Settings, lang: str, left: float, *, home: bool
    ) -> tuple[Weather, list[Source]]:
        deadline = Deadline(min(left, OPEN_METEO_SECONDS))
        if home and settings.home_at is not None:
            place = Place(said, *settings.home_at)
        else:
            place = self.geocode(read_said(said), settings.country_code, lang, deadline)
        found = _table(
            self.get(
                FORECAST,
                {
                    "latitude": str(place.latitude),
                    "longitude": str(place.longitude),
                    "current": CURRENT,
                    "daily": DAILY,
                    "timezone": "auto",
                    "forecast_days": "7",
                },
                deadline.left(),
            )
        )
        weather = read_open_meteo(found, place.name, lang)
        return weather, [OPEN_METEO, *([OSM] if place.osm else [])]

    def geocode(self, said: Said, country: str, lang: str, deadline: Deadline) -> Place:
        """In `country`, the most populous place of that name by Open-Meteo, as said and
        then without accents; else Nominatim's, which forgives a misspelling ("Medelin");
        only then one abroad, and only of the very name said or in the country or
        region named after it, never another country's near miss (D-159)."""
        if found := self.open_meteo_places(said, country, lang, deadline, abroad=False):
            if said.within is None and found.population < SMALL_AT_HOME:
                return self.famous_abroad(said, country, lang, deadline, found) or found
            return found
        if found := self.nominatim(said, country, lang, deadline):
            return found
        if found := self.open_meteo_places(said, country, lang, deadline, abroad=True):
            return found
        raise NotFound(said.text)

    def open_meteo_places(
        self, said: Said, country: str, lang: str, deadline: Deadline, *, abroad: bool
    ) -> Place | None:
        for name in dict.fromkeys([said.name, _strip_accents(said.name)]):
            params = {
                "name": name,
                "count": "5",
                "language": lang if lang in _WMO else "en",
                "format": "json",
            }
            if not abroad:
                params["countryCode"] = country
            found = _table(self.get(GEOCODING, params, deadline.left()))
            results = [_table(result) for result in _list(found.get("results", []))]
            if said.within is not None:
                results = [r for r in results if _in_region(r, said.within)]
            elif abroad:
                results = [r for r in results if _same(str(r.get("name", "")), said.name)]
            if results:
                return _most_populous(results, country)
        return None

    def famous_abroad(
        self, said: Said, country: str, lang: str, deadline: Deadline, home: Place
    ) -> Place | None:
        """A place of the very name said abroad, far larger than `home`: "Paris" is the
        capital of France, not a hamlet in Antioquia (D-164). A failure keeps `home`."""
        params = {
            "name": said.name,
            "count": "10",
            "language": lang if lang in _WMO else "en",
            "format": "json",
        }
        try:
            found = _table(self.get(GEOCODING, params, deadline.left()))
            results = [_table(result) for result in _list(found.get("results", []))]
            least = max(LARGE_ABROAD, BIGGER_ABROAD * home.population)
            larger = [
                r
                for r in results
                if str(r.get("feature_code", "PPL")).startswith("PPL")
                and _same(str(r.get("name", "")), said.name)
                and _number(r.get("population", 0) or 0) >= least
            ]
            return _most_populous(larger, country) if larger else None
        except (FetchError, LookupError, TypeError, ValueError) as failed:
            reason = str(failed) if isinstance(failed, FetchError) else type(failed).__name__
            _ = sys.stderr.write(f"open-meteo abroad: {reason}\n")
            return None

    def nominatim(self, said: Said, country: str, lang: str, deadline: Deadline) -> Place | None:
        """One search (Nominatim asks for at most one a second, and no autocomplete); a
        failure or an answer of another shape is not finding it, and the next lookup
        runs."""
        params = {
            "q": said.text,
            "countrycodes": country.lower(),
            "format": "jsonv2",
            "limit": "5",
            "accept-language": "es" if _es(lang) else "en",
            "addressdetails": "1",
            "namedetails": "1",
        }
        try:
            found = self.get(NOMINATIM, params, min(deadline.left(), NOMINATIM_SECONDS))
            return _settlement(_list(found), said, lang)
        except (FetchError, LookupError, TypeError, ValueError) as failed:
            reason = str(failed) if isinstance(failed, FetchError) else type(failed).__name__
            _ = sys.stderr.write(f"nominatim: {reason}\n")
            return None

    def wttr(self, place: str, lang: str, left: float) -> Weather:
        params = {"format": "j1"} | ({"lang": "es"} if _es(lang) else {})
        found = _table(self.get(WTTR + quote(place), params, left))
        return read_wttr(found, lang)


def _in_region(result: Mapping[str, object], within: str) -> bool:
    """Whether an Open-Meteo result is in the country or region named."""
    keys = ("country", "country_code", "admin1", "admin2", "admin3", "admin4")
    return any(isinstance(result.get(k), str) and _same(str(result[k]), within) for k in keys)


def _settlement(results: list[object], said: Said, lang: str) -> Place | None:
    """Nominatim's best city, town or village: the most important, then the largest
    (the lowest place rank); in the region named, when one was."""
    places = [_table(result) for result in results]
    places = [p for p in places if p.get("addresstype") in SETTLEMENTS]
    if said.within is not None:
        places = [
            p
            for p in places
            if any(
                isinstance(v, str) and _same(v, said.within)
                for v in _table(p.get("address", {})).values()
            )
        ]
    if not places:
        return None
    best = max(
        places,
        key=lambda p: (_number(p.get("importance", 0) or 0), -_number(p.get("place_rank", 30))),
    )
    return Place(_osm_name(best, lang), _number(best["lat"]), _number(best["lon"]), osm=True)


def _osm_name(place: Mapping[str, object], lang: str) -> str:
    """The place's own name: an administrative boundary's `name` may be "Perímetro
    Urbano Medellín", while the city it bounds is `_place_name`."""
    names = _table(place.get("namedetails") or {})
    code = "es" if _es(lang) else "en"
    for key in (f"_place_name:{code}", "_place_name", f"name:{code}", "name"):
        if isinstance(value := names.get(key), str) and value.strip():
            return value.strip()
    return str(place["name"])


def _most_populous(results: list[dict[str, object]], country: str) -> Place:
    best = max(results, key=lambda r: _number(r.get("population", 0) or 0))
    name = str(best["name"])
    if best.get("country_code") != country and isinstance(best.get("country"), str):
        name = f"{name} ({best['country']})"
    population = _number(best.get("population", 0) or 0)
    return Place(name, _number(best["latitude"]), _number(best["longitude"]), population=population)


def read_open_meteo(found: Mapping[str, object], place: str, lang: str) -> Weather:
    current = _table(found["current"])
    code = int(_number(current["weather_code"]))
    now = Now(
        sky(code, lang),
        _number(current["temperature_2m"]),
        _number(current["apparent_temperature"]),
        _number(current.get("precipitation") or 0) > 0 or code in _WET_CODES,
    )
    daily = _table(found["daily"])
    chances = _list(daily["precipitation_probability_max"])
    days = tuple(
        Day(
            date.fromisoformat(str(day)),
            sky(int(_number(_list(daily["weather_code"])[i])), lang),
            _number(_list(daily["temperature_2m_max"])[i]),
            _number(_list(daily["temperature_2m_min"])[i]),
            None if chances[i] is None else _number(chances[i]),
        )
        for i, day in enumerate(_list(daily["time"]))
    )
    return Weather(place, now, days)


def _value(entry: Mapping[str, object], key: str) -> str:
    """wttr.in's `"key": [{"value": "…"}]`."""
    return str(_table(_list(entry[key])[0])["value"]).strip()


def _described(entry: Mapping[str, object], lang: str) -> str:
    return _value(entry, "lang_es" if _es(lang) else "weatherDesc").lower()


def read_wttr(found: Mapping[str, object], lang: str) -> Weather:
    current = _table(_list(found["current_condition"])[0])
    now = Now(
        _described(current, lang),
        _number(current["temp_C"]),
        _number(current["FeelsLikeC"]),
        _number(current.get("precipMM") or 0) > 0,
    )
    days: list[Day] = []
    for entry in _list(found["weather"]):
        day = _table(entry)
        hourly = [_table(hour) for hour in _list(day["hourly"])]
        days.append(
            Day(
                date.fromisoformat(str(day["date"])),
                _described(hourly[len(hourly) // 2], lang),
                _number(day["maxtempC"]),
                _number(day["mintempC"]),
                max(_number(hour["chanceofrain"]) for hour in hourly),
            )
        )
    # wttr.in names the weather station's area, which may not be the place asked about
    # ("Cali" can answer for a Villanueva): the region lets the user notice.
    area = _table(_list(found["nearest_area"])[0])
    names = [_value(area, "areaName"), *([_value(area, "region")] if "region" in area else [])]
    return Weather(", ".join(dict.fromkeys(name for name in names if name)), now, tuple(days))


def pick_day(days: tuple[Day, ...], wanted: str, lang: str) -> Day:
    """The day asked for, counted from the forecast's first, which is today where the
    place is; a weekday is the next one, today included."""
    first = days[0].day
    if wanted in WEEKDAYS:
        target = next(
            (d.day for d in days if d.day.weekday() == WEEKDAYS.index(wanted)),
            None,
        )
    else:
        target = first + timedelta(days=DAYS.index(wanted) - 1)
    for day in days:
        if day.day == target:
            return day
    last = days[-1].day
    if _es(lang):
        said = f"{_DAY_NAMES['es'][last.weekday()]} {last.day}"
        raise PluginError(f"El pronóstico solo llega hasta el {said}.")
    raise PluginError(f"The forecast only reaches {_DAY_NAMES['en'][last.weekday()]} {last.day}.")


def _when(wanted: str, day: Day, lang: str) -> str:
    if wanted in WEEKDAYS:
        name = _DAY_NAMES["es" if _es(lang) else "en"][day.day.weekday()]
        return f"el {name}" if _es(lang) else f"on {name}"
    return _SAID["es" if _es(lang) else "en"][wanted]


def _degrees(value: float, lang: str) -> str:
    return number(value, lang, 0)


def _percent(value: float, lang: str) -> str:
    return f"{number(value, lang, 0)} %" if _es(lang) else f"{number(value, lang, 0)}%"


def _place_said(place: str, when: str, lang: str) -> str:
    return f"En {place}, {when}" if _es(lang) else f"In {place}, {when}"


def say_now(weather: Weather, lang: str) -> str:
    now = weather.now
    today = weather.days[0]
    if _es(lang):
        first = (
            f"{_place_said(weather.place, 'ahora', lang)}: {now.sky}, "
            + f"{_degrees(now.temperature, lang)} grados, "
            + f"sensación de {_degrees(now.feels_like, lang)}."
        )
        second = (
            f"Hoy entre {_degrees(today.low, lang)} y {_degrees(today.high, lang)} grados"
            + _rain_tail(today, lang)
        )
    else:
        first = (
            f"{_place_said(weather.place, 'now', lang)}: {now.sky}, "
            + f"{_degrees(now.temperature, lang)} degrees, "
            + f"feels like {_degrees(now.feels_like, lang)}."
        )
        second = (
            f"Today between {_degrees(today.low, lang)} and {_degrees(today.high, lang)} "
            + f"degrees{_rain_tail(today, lang)}"
        )
    return f"{first} {second}"


def _rain_tail(day: Day, lang: str) -> str:
    if day.rain_chance is None:
        return "."
    if _es(lang):
        return f", {_percent(day.rain_chance, lang)} de probabilidad de lluvia."
    return f", {_percent(day.rain_chance, lang)} chance of rain."


def say_day(weather: Weather, wanted: str, day: Day, lang: str) -> str:
    when = _place_said(weather.place, _when(wanted, day, lang), lang)
    if _es(lang):
        return (
            f"{when}: {day.sky}, máxima de {_degrees(day.high, lang)} y mínima de "
            + f"{_degrees(day.low, lang)} grados{_rain_tail(day, lang)}"
        )
    return (
        f"{when}: {day.sky}, a high of {_degrees(day.high, lang)} and a low of "
        + f"{_degrees(day.low, lang)} degrees{_rain_tail(day, lang)}"
    )


def _likely(chance: float, lang: str) -> str:
    if chance >= 60:
        return "probablemente sí" if _es(lang) else "probably yes"
    if chance >= 30:
        return "puede que llueva" if _es(lang) else "it might"
    return "probablemente no" if _es(lang) else "probably not"


def say_rain_day(weather: Weather, wanted: str, day: Day, lang: str) -> str:
    when = _place_said(weather.place, _when(wanted, day, lang), lang)
    if day.rain_chance is None:
        return f"{when}: {day.sky}."
    chance = _percent(day.rain_chance, lang)
    if _es(lang):
        return f"{when}: {_likely(day.rain_chance, lang)}, {chance} de probabilidad de lluvia."
    return f"{when}: {_likely(day.rain_chance, lang)}, {chance} chance of rain."


def say_rain_now(weather: Weather, lang: str) -> str:
    today = weather.days[0]
    if _es(lang):
        now = "está lloviendo" if weather.now.raining else "no está lloviendo"
        first = f"{_place_said(weather.place, 'ahora', lang)}: {now}."
    else:
        now = "it is raining" if weather.now.raining else "it is not raining"
        first = f"{_place_said(weather.place, 'right now', lang)}: {now}."
    if today.rain_chance is None:
        return first
    chance = _percent(today.rain_chance, lang)
    if _es(lang):
        return f"{first} Hoy, {chance} de probabilidad de lluvia."
    return f"{first} Today, a {chance} chance of rain."


def _no_home(lang: str) -> PluginError:
    if _es(lang):
        return PluginError("Dime el lugar, o configura home en [plugins.config.weather].")
    return PluginError("Name the place, or set home in [plugins.config.weather].")


def _not_found(place: str, country: str, lang: str) -> PluginError:
    """Where it was looked for: the country, unless the user named another place."""
    if read_said(place).within is not None:
        if _es(lang):
            return PluginError(f"No encontré el lugar «{place}».")
        return PluginError(f"I couldn't find a place called “{place}”.")
    if _es(lang):
        return PluginError(f"No encontré «{place}» en {country_name(country, lang)}.")
    return PluginError(f"I couldn't find “{place}” in {country_name(country, lang)}.")


@dataclass(frozen=True, slots=True)
class Asked:
    place: str
    day: str | None
    home: bool


def _when_words() -> dict[str, str]:
    words = {
        "ahora": "now",
        "ahora mismo": "now",
        "ahorita": "now",
        "ya": "now",
        "en este momento": "now",
        "hoy": "today",
        "esta noche": "today",
        "mañana": "tomorrow",
        "pasado mañana": "day_after",
        "este fin de semana": "saturday",
        "el fin de semana": "saturday",
        "now": "now",
        "right now": "now",
        "today": "today",
        "tonight": "today",
        "tomorrow": "tomorrow",
        "day after tomorrow": "day_after",
        "the day after tomorrow": "day_after",
        "this weekend": "saturday",
        "on the weekend": "saturday",
        "over the weekend": "saturday",
    }
    for lang in ("es", "en"):
        for weekday, said in zip(WEEKDAYS, _DAY_NAMES[lang], strict=True):
            name = said.casefold()
            prefixes = ("", "el ", "este ") if lang == "es" else ("", "on ", "this ")
            for spelled in dict.fromkeys([name, _strip_accents(name)]):
                words.update({f"{prefix}{spelled}": weekday for prefix in prefixes})
    return words


_WHEN_WORDS = _when_words()
"""Words for a day that speech recognition or a model may leave at the end of the
place ("Oslo right now"), and the day each says (D-163)."""
_TRAILING_WHEN = re.compile(
    r"^(?P<place>.+?)[\s,]+(?P<when>"
    + "|".join(re.escape(w) for w in sorted(_WHEN_WORDS, key=len, reverse=True))
    + r")[\s?¿!.]*$",
    re.IGNORECASE,
)


def split_when(place: str) -> tuple[str, str | None]:
    """The place without a day said after it, and that day's value, if any."""
    if found := _TRAILING_WHEN.match(place.strip()):
        return found["place"].strip(" ,"), _WHEN_WORDS[found["when"].casefold()]
    return place.strip(), None


def read_request(request: Request, settings: Settings) -> Asked:
    day = request.text("day")
    if day is not None and day not in DAYS and day not in WEEKDAYS:
        raise PluginError("¿Qué día?" if _es(request.lang) else "Which day?")
    said, trailing = split_when(request.text("place") or "")
    day = day or trailing
    if said:
        return Asked(said, day, home=False)
    if settings.home is None:
        raise _no_home(request.lang)
    return Asked(settings.home, day, home=True)


def handlers(
    opener: Opener | None = None, deadline: Callable[[], Deadline] = Deadline
) -> dict[str, Callable[[Request], dict[str, object]]]:
    sources = Sources(opener)

    def look(request: Request) -> tuple[Asked, Weather, list[Source]]:
        settings = read_settings(request.settings, request.lang)
        asked = read_request(request, settings)
        try:
            weather, source = sources.weather(
                asked.place, settings, request.lang, deadline(), home=asked.home
            )
        except NotFound:
            raise _not_found(asked.place, settings.country_code, request.lang) from None
        return asked, weather, source

    def forecast(request: Request) -> dict[str, object]:
        asked, weather, source = look(request)
        if asked.day in {None, "now"}:
            return reply(say_now(weather, request.lang), source)
        day = pick_day(weather.days, str(asked.day), request.lang)
        return reply(say_day(weather, str(asked.day), day, request.lang), source)

    def rain(request: Request) -> dict[str, object]:
        asked, weather, source = look(request)
        if asked.day in {None, "now"}:
            return reply(say_rain_now(weather, request.lang), source)
        day = pick_day(weather.days, str(asked.day), request.lang)
        return reply(say_rain_day(weather, str(asked.day), day, request.lang), source)

    return {"weather:forecast": forecast, "weather:rain": rain}


if __name__ == "__main__":
    serve(handlers())
