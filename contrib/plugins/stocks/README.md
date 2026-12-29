# stocks

Stock quotes by voice (D-162): "¿cómo va Apple?", "¿a cuánto está NVIDIA?", "¿cómo
cerró Ecopetrol?", "how is the S&P 500 doing?". From [Twelve Data](https://twelvedata.com)
with your own free key. Standard library only, through `../plugin_kit` (D-155): keep the
two directories side by side.

| Intent | Slots | Says |
|---|---|---|
| `stock_quote` | `company` (free text) | the price in its currency, the day's change, and the day the quote is from when the market is closed or it is not today |

Example: "Apple está en 355,58 dólares al cierre del 25 de noviembre, con una subida
del 0,43 % ese día."

## What it covers

Twelve Data's free **Basic** plan: 8 requests a minute, 800 a day, real-time US stocks
and ETFs, forex and crypto. One question is one request.

- Built in: Apple, Microsoft, NVIDIA, Alphabet (Google), Amazon, Tesla, Meta
  (Facebook), Netflix, Bitcoin (BTC/USD), Ethereum (ETH/USD).
- Indices are not on the free plan, so each is said through the ETF that tracks it:
  the S&P 500 as SPY, the Nasdaq 100 as QQQ, the Dow Jones as DIA ("El S&P 500, por
  el SPY, el ETF que lo sigue, …").
- Colombian companies through their ADRs on the New York Stock Exchange, in dollars:
  Ecopetrol (EC), Grupo Cibest / Bancolombia (CIB), Grupo Aval (AVAL), Tecnoglass
  (TGLS) ("Ecopetrol, en su ADR de Nueva York, …").
- ISA, Grupo Sura, Grupo Argos, Cementos Argos, Davivienda, the Grupo Energía Bogotá,
  Celsia, Nutresa and the COLCAP trade only on the Bolsa de Colombia, which the free
  source does not cover: it says so.

A name is matched without case, accents or punctuation, with its aliases, and a near
miss of four letters or more ("envidia") is taken for the closest; anything else is
answered plainly, without a request. Add more in `watchlist`.

## Get a key

Sign up at <https://twelvedata.com/pricing> (Basic, free); the key is in your account's
dashboard under **API keys**. Twelve Data's keyless `demo` key answers for AAPL only.

## Enable it

The name you say goes to Twelve Data's servers as a symbol, so the plugin declares
`reaches = "cloud"` and runs only once plugins may reach the cloud (D-134). The key is a
secret: `config.toml` names it, never holds it (D-161). Save it in your keyring (it asks
for the key, which never reaches your shell history):

```sh
secret-tool store --label="Orfeo: Twelve Data" service orfeo plugin stocks
```

and point to it:

```toml
[plugins]
enabled = ["/path/to/orfeo/contrib/plugins/stocks"]

[privacy.max_trust]
plugin = "cloud"

[plugins.config.stocks]
api_key = "secret:service=orfeo,plugin=stocks"   # or "env:TWELVE_DATA_KEY"

# Optional: more names, or the built-in ones pointed elsewhere.
[plugins.config.stocks.watchlist]
Nubank = { symbol = "NU", aliases = ["nu", "nu holdings"] }
Credicorp = { symbol = "BAP", note = "el grupo del BCP" }
```

Each `watchlist` entry is a spoken name with its `symbol`, optional `aliases` and an
optional `note`, said after the name ("Nubank, …, está en"). A name or alias that is
also a built-in one replaces it. Every problem is told at once.

Check it with `orfeo config check` (it shows `api_key` as the reference, `(secret)`),
then `orfeo run "¿cómo cerró Ecopetrol?"`. If the keyring is locked, the plugin
answers "secret unavailable" without asking Twelve Data, and tries again next time.

A refused key, an unknown symbol, a symbol not on the free plan and the limit used up
are each said plainly; the key never appears in a link, a message or the log.
