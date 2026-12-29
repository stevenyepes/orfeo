# currency

Exchange rates by voice (D-157): "¿a cómo está el dólar?", "¿cuál es la TRM de hoy?",
"TRM de mañana", "¿cuánto son 50 euros en pesos?", "how much is the euro in pesos?",
"convert 100 dollars to euros".

- Anything with Colombian pesos goes through the official TRM (Superintendencia
  Financiera de Colombia, from datos.gov.co, CC BY-SA 4.0; its own web service if that
  fails). Another currency against the peso is the TRM crossed with the ECB's rate to
  the dollar, said as approximate.
- Other pairs: the ECB's reference rates (Frankfurter), else the fawazahmed0 currency API.
- Currencies: USD, EUR, COP, GBP, JPY, BRL, MXN, CAD, CHF, CNY, AUD; and CLP ("peso
  chileno") and PEN ("sol peruano"; "soles" with an amount, as in "50 soles en pesos"), which the ECB does not publish: they come from the
  fawazahmed0 currency API alone and are always said as approximate (D-160). "Peso"
  alone is the Colombian peso, named in full beside another peso. The Argentine peso is
  left out on purpose: its official rate is far from what it trades at.

It sends the currencies you name (never anything else) to those services, so it needs
`max_trust.plugin = "cloud"`. In `config.toml`:

```toml
[plugins]
enabled = ["/path/to/orfeo/contrib/plugins/currency"]

[privacy.max_trust]
plugin = "cloud"

[plugins.config.currency]
home = "COP"   # the currency an amount or rate is given in when you don't name one
```

Standard library only (`python3` 3.14), with `../plugin_kit`: keep the two directories
side by side.
