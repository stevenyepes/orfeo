# weather

The weather now, a day's forecast and whether it will rain, in Spanish or English
(D-156): "¿qué tiempo hace en Cali?", "¿va a llover mañana?", "what's the weather like
on Saturday in Bogotá?". From [Open-Meteo](https://open-meteo.com/) (CC BY 4.0), or
[wttr.in](https://wttr.in/) when Open-Meteo fails; no API key. Standard library only,
through `../plugin_kit` (D-155).

| Intent | Slots | Says |
|---|---|---|
| `weather_forecast` | `day`, `place` | without a day, now and today's range; else that day |
| `weather_rain` | `day`, `place` | without a day, whether it rains now and today's chance |

`day` is now, today, tomorrow, the day after, or a weekday (the next one, today
included) within the forecast: seven days from Open-Meteo, three from wttr.in. `place`
is free text; without one, the configured `home`.

## Enable it

The place goes to Open-Meteo's, Nominatim's and wttr.in's servers, so the plugin declares
`reaches = "cloud"` and runs only once plugins may reach the cloud (D-134):

```toml
[plugins]
enabled = ["/path/to/orfeo/contrib/plugins/weather"]

[privacy.max_trust]
plugin = "cloud"

[plugins.config.weather]
home = "Bogotá"             # said when no place is; needed for "¿qué tiempo hace?"
home_latitude = 4.7110      # optional, both or neither: skips geocoding home
home_longitude = -74.0721
country_code = "CO"         # optional, the default: places are looked up here first
```

Check it with `orfeo config check`, then `orfeo match "¿qué tiempo hace?"`.

A place is looked up in `country_code` first, with Open-Meteo, as said and then without
accents, the most populous of that name winning; Open-Meteo matches no misspelling, so
then with [Nominatim](https://nominatim.openstreetmap.org/) in the same country, which
finds "Medelin" as Medellín (one search, its best city, town or village; data © OpenStreetMap
contributors, [ODbL](https://www.openstreetmap.org/copyright), named among the
answer's sources). Only then abroad, and only a place of the very name said
("Oslo (Norway)"), or one in the country or region said after it ("Medellín,
Filipinas", "Rionegro en Antioquia"); otherwise the answer is "No encontré «Medelín» en
Colombia" (D-159). A day said after the place ("in Oslo right now", "en Cali ahorita",
"this weekend", which is Saturday) is the day asked for, not part of the place (D-163). A place at home of under 50 000 people, or of unknown
size, gives way to one of the very same name abroad of at least 100 000 and ten times
its size: "Paris" is in France, "Córdoba" in Argentina, while Cartagena, Florencia,
Armenia and Granada stay in Colombia; "París, Antioquia" names the one at home (D-164). A place outside the country is said with its country. wttr.in names
the area of its nearest station, with its region, which may not be the town asked
about.
