"""The demo plugin's handlers (D-119), standard library only.

Orfeo writes the match on stdin, e.g.
  {"protocol": 1, "handler": "demo:dice", "intent": "demo_dice", "lang": "es",
   "layer": "template", "slots": {"sides": 20}, "settings": {}}
where "settings" is this plugin's [plugins.config.demo] from config.toml (D-153), and
reads one answer on stdout: {"argv": [...]}, {"steps": [[...], ...]}, {"reply": "..."}
(optionally with "sources": [{"url": "https://...", "title": "..."}], listed in the
answer panel, D-154) or {"error": "..."}. Anything on stderr goes to Orfeo's log.
"""

import json
import random
import sys

NOTIFY = ["notify-send", "--app-name=Orfeo", "--", "Orfeo"]

type Json = dict[str, object]


def dice(match: Json) -> Json:
    slots = match["slots"]
    sides = slots.get("sides", 6) if isinstance(slots, dict) else 6
    rolled = random.randint(1, int(sides))  # noqa: S311 - a die, not a secret
    said = "Ha salido un {}" if match["lang"] == "es" else "You rolled a {}"
    return {"reply": said.format(rolled)}


def note(match: Json) -> Json:
    said = "Nota de prueba del plugin" if match["lang"] == "es" else "Test note from the plugin"
    return {"argv": [*NOTIFY, said]}


def unnote(match: Json) -> Json:
    said = "Nota deshecha" if match["lang"] == "es" else "Note undone"
    return {"argv": [*NOTIFY, said]}


HANDLERS = {"demo:dice": dice, "demo:note": note, "demo:unnote": unnote}


def main() -> None:
    match: Json = json.load(sys.stdin)
    handler = HANDLERS.get(str(match["handler"]))
    if handler is None:
        sys.exit(f"no handler {match['handler']!r}")
    json.dump(handler(match), sys.stdout)


if __name__ == "__main__":
    main()
