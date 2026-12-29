"""*Inicio* without a widget (D-214): the greeting, the tiles read from `status`, what
was said lately from `history`, and what waits in the bandeja from `inbox`."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from orfeo.application.ports import Failure
from orfeo.entrypoints.app.answers import Answer, flag, items, table, text, texts
from orfeo.entrypoints.app.strings import Lang, Strings

LAYERS = ("slot", "agent", "text", "vision", "reader")
_MORNING, _AFTERNOON, _EVENING = 5, 12, 19
_MONTHS = {
    Lang.ES: [
        "enero",
        "febrero",
        "marzo",
        "abril",
        "mayo",
        "junio",
        "julio",
        "agosto",
        "septiembre",
        "octubre",
        "noviembre",
        "diciembre",
    ],
    Lang.EN: [
        "January",
        "February",
        "March",
        "April",
        "May",
        "June",
        "July",
        "August",
        "September",
        "October",
        "November",
        "December",
    ],
}
_DAYS = {
    Lang.ES: ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"],
    Lang.EN: ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
}


def greeting(now: datetime, strings: Strings) -> str:
    hour = now.hour
    if _MORNING <= hour < _AFTERNOON:
        return strings.get("home.morning")
    if _AFTERNOON <= hour < _EVENING:
        return strings.get("home.afternoon")
    return strings.get("home.evening")


def date_line(now: datetime, strings: Strings) -> str:
    """ "lunes, 14 de diciembre" / "Monday, December 14": written here, not by the
    locale, so it follows the app's language and not the system's."""
    lang = strings.lang
    day, month = _DAYS[lang][now.weekday()], _MONTHS[lang][now.month - 1]
    return strings.get("home.date", day=day, n=now.day, month=month)


class Tone(StrEnum):
    GOOD = "good"
    IDLE = "idle"
    WARN = "warn"
    BAD = "bad"


@dataclass(frozen=True, slots=True)
class Tile:
    key: str
    """Its title's key is `home.tile.<key>`."""
    value: str
    detail: str
    tone: Tone


def tiles(status: Answer, strings: Strings) -> tuple[Tile, ...]:
    """The microphone, the wake word (and who paused it), the models in force per layer,
    and the voice, each as `status` says it (D-061, D-109, D-142)."""
    return (
        _microphone(status, strings),
        _wake(status, strings),
        _models(status, strings),
        _voice(status, strings),
    )


def _microphone(status: Answer, strings: Strings) -> Tile:
    audio = text(status.get("audio")) or "off"
    detail = text(status.get("audio_error")) or text(status.get("source_in_use")) or ""
    tone = {"ready": Tone.GOOD, "listening": Tone.GOOD, "failed": Tone.BAD}.get(audio, Tone.IDLE)
    return Tile("mic", strings.get(f"home.audio.{_known(audio, _AUDIO)}"), detail, tone)


_AUDIO = frozenset({"off", "loading", "ready", "listening", "failed"})
_WAKE = frozenset(
    {"off", "loading", "asleep", "listening", "hearing", "following", "paused", "failed"}
)


def _known(value: str, known: frozenset[str]) -> str:
    return value if value in known else "unknown"


def _wake(status: Answer, strings: Strings) -> Tile:
    state = text(status.get("wake_word")) or "off"
    detail = ""
    if state == "paused":
        apps = texts(status.get("wake_paused_by"))
        detail = strings.get("home.wake.paused_by", apps=", ".join(apps)) if apps else ""
    elif state == "failed":
        detail = text(status.get("wake_error")) or ""
    tone = {
        "failed": Tone.BAD,
        "paused": Tone.WARN,
        "off": Tone.IDLE,
        "loading": Tone.IDLE,
    }.get(state, Tone.GOOD)
    return Tile("wake", strings.get(f"home.wake.{_known(state, _WAKE)}"), detail, tone)


def _models(status: Answer, strings: Strings) -> Tile:
    layers = table(status.get("layers"))
    shown = [
        f"{strings.get(f'layer.{layer}')}: {model}"
        for layer in LAYERS
        if (model := text(table(layers.get(layer)).get("model"))) is not None
    ]
    if not shown:
        return Tile("models", strings.get("home.models.none"), "", Tone.IDLE)
    profile = text(status.get("profile")) or "default"
    value = strings.counted("home.models.count", len(shown), profile=profile)
    return Tile("models", value, " · ".join(shown), Tone.GOOD)


def _voice(status: Answer, strings: Strings) -> Tile:
    error = text(status.get("voice_error"))
    if error is not None:
        return Tile("voice", strings.get("home.voice.failed"), error, Tone.BAD)
    on = flag(status.get("voice"))
    sounds = strings.get("home.sounds.on" if flag(status.get("sounds")) else "home.sounds.off")
    value = strings.get("home.voice.on" if on else "home.voice.off")
    return Tile("voice", value, sounds, Tone.GOOD if on else Tone.IDLE)


# --- what was said ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Said:
    at: str
    """The entry's own time, as `repeat` names it (D-146)."""
    text: str
    label: str | None
    outcome: str
    repeatable: bool
    via: str | None


def said_of(answer: Answer | Failure) -> list[Said] | Failure:
    if isinstance(answer, Failure):
        return answer
    if answer.get("ok") is not True:
        return Failure(text(answer.get("error")) or "the daemon refused the request")
    return [
        Said(
            at=at,
            text=text(found.get("text")) or "",
            label=text(found.get("label")),
            outcome=text(found.get("outcome")) or "",
            repeatable=flag(found.get("repeatable")),
            via=text(found.get("via")),
        )
        for raw in items(answer.get("entries"))
        if (at := text((found := table(raw)).get("at"))) is not None
    ]


def said_time(at: str, now: datetime) -> str:
    """The entry's hour in the user's zone, with the date when it was not today."""
    try:
        when = datetime.fromisoformat(at).astimezone(now.tzinfo)
    except ValueError:
        return ""
    clock = f"{when.hour}:{when.minute:02d}"
    return clock if when.date() == now.date() else f"{when.day}/{when.month} {clock}"


# --- what waits ------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Waiting:
    count: int
    sessions: int
    """Of them, a voice session's tool calls and questions."""
    first: str | None
    """What the first asks, in words."""


def waiting_of(raw_items: object) -> Waiting:
    """The `inbox` request's (or event's) items, counted (D-212)."""
    held = [table(raw) for raw in items(raw_items)]
    sessions = sum(1 for item in held if item.get("source") == "session")
    first = None
    if held:
        first = text(held[0].get("ask")) or text(held[0].get("label"))
    return Waiting(len(held), sessions, first)
