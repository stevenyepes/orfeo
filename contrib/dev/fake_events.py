"""A fake orfeod for trying the DMS plugin by hand, without speaking.

It serves the daemon's socket protocol (D-046) on a socket of its own, never orfeod's,
well enough for the plugin: `subscribe`, `status`, `history`, `help`, a button's
`transcript` and `todo_add`. Typed on stdin, it plays canned events: listings of to-dos
and of mail, an empty answer, `focused`, the list panel. It prints every request the
plugin sends, so a click can be checked against the phrase it should send.

    uv run python contrib/dev/fake_events.py [--socket PATH] [--play todos,focus 3]

Point the plugin at it with the `socket` setting, which the plugin reads live from
`~/.config/dms/plugin_settings.json` (DMS itself reads it only at start, D-209):

    "orfeo": {"enabled": true, "socket": "/run/user/1000/orfeo-fake/orfeo.sock"}

and remove the setting to go back to orfeod, which keeps running meanwhile.
"""

import argparse
import asyncio
import contextlib
import json
import os
import socket
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal

type Json = bool | int | float | str | list[Json] | dict[str, Json] | None
type Message = dict[str, Json]
type Lang = Literal["es", "en"]

TITLE_LIMIT = 120
UNDO_SECONDS = 60

_NUMBERS: dict[Lang, tuple[str, ...]] = {
    "es": (
        *("uno", "dos", "tres", "cuatro", "cinco", "seis", "siete", "ocho", "nueve", "diez"),
        *("once", "doce", "trece", "catorce", "quince", "dieciséis", "diecisiete"),
        *("dieciocho", "diecinueve", "veinte"),
    ),
    "en": (
        *("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"),
        *("eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen"),
        *("eighteen", "nineteen", "twenty"),
    ),
}

_SECTIONS: dict[Lang, dict[str, str]] = {
    "es": {
        "over": "Vencidos",
        "today": "Hoy",
        "tomorrow": "Mañana",
        "week": "Esta semana",
        "later": "Más adelante",
        "none": "Sin fecha",
        "asks": "Te piden algo",
        "read": "Para leer",
        "notice": "Avisos",
    },
    "en": {
        "over": "Overdue",
        "today": "Today",
        "tomorrow": "Tomorrow",
        "week": "This week",
        "later": "Later",
        "none": "No date",
        "asks": "Asking you",
        "read": "To read",
        "notice": "Notices",
    },
}


@dataclass(frozen=True, slots=True)
class Action:
    """An action on a listed item: `take` is a format of the item's pick."""

    role: str
    label: str
    say: str
    take: str
    risk: str = "green"
    suggested: bool = False


_TODO_ACTIONS: dict[Lang, tuple[Action, ...]] = {
    "es": (
        Action("done", "Hecho", "hecho", "{} hecha", suggested=True),
        Action("later", "Mañana", "mañana", "{} para mañana"),
    ),
    "en": (
        Action("done", "Done", "done", "{} done", suggested=True),
        Action("later", "Tomorrow", "tomorrow", "{} tomorrow"),
    ),
}

_MAIL_ACTIONS: dict[Lang, tuple[Action, ...]] = {
    "es": (
        Action("read", "Ábrelo", "ábrelo", "{} ábrela", suggested=True),
        Action("later", "Más tarde", "más tarde", "{} para más tarde"),
    ),
    "en": (
        Action("read", "Open it", "open it", "open {}", suggested=True),
        Action("later", "Later", "later", "{} later"),
    ),
}


@dataclass(frozen=True, slots=True)
class Row:
    label: str
    section: str
    kind: str = "todo.item@orfeo"
    due: str | None = None
    need: str | None = None
    important: bool = False
    sender: str | None = None
    origin: str | None = None
    glance: str | None = None
    acted: str | None = None
    repeat: str | None = None


@dataclass(slots=True)
class Shown:
    """The listing the plugin shows, numbered from 1 in the order of `rows`."""

    id: int
    intent: str
    lang: Lang
    count: int
    rows: list[Row] = field(default_factory=list[Row])

    def pick(self, n: int) -> str:
        word = _NUMBERS[self.lang][n - 1]
        return f"la {word}" if self.lang == "es" else f"number {word}"

    @property
    def panel(self) -> str:
        return "muéstralos todos" if self.lang == "es" else "show them all"

    def actions(self, row: Row) -> tuple[Action, ...]:
        mail = row.kind.startswith("mail.")
        return (_MAIL_ACTIONS if mail else _TODO_ACTIONS)[self.lang]

    def body(self) -> Message:
        """The listing as the daemon's `listing_body` writes it (D-201)."""
        keys = list(dict.fromkeys(row.section for row in self.rows))
        items: list[Json] = []
        for n, row in enumerate(self.rows, 1):
            pick = self.pick(n)
            actions: list[Json] = [
                {
                    "role": a.role,
                    "label": a.label,
                    "say": a.say,
                    "take": a.take.format(pick),
                    "risk": a.risk,
                    "suggested": a.suggested,
                }
                for a in self.actions(row)
            ]
            items.append(
                {
                    "n": n,
                    "label": row.label,
                    "kind": row.kind,
                    "section": row.section,
                    "need": row.need,
                    "important": row.important,
                    "due": row.due,
                    "from": row.sender,
                    "origin": row.origin,
                    "repeat": row.repeat,
                    "glance": row.glance,
                    "acted": row.acted,
                    "pick": pick,
                    "actions": actions,
                }
            )
        return {
            "id": self.id,
            "intent": self.intent,
            "lang": self.lang,
            "count": self.count,
            "seconds": 300,
            "panel": self.panel,
            "sections": [{"key": k, "label": _SECTIONS[self.lang][k]} for k in keys],
            "items": items,
        }


def todo_rows(lang: Lang) -> list[Row]:
    """Twelve to-dos in every section, some with titles long enough to wrap or elide."""
    es = lang == "es"
    rows = [
        (
            "Pagar el arriendo de diciembre y dejar el comprobante en la carpeta del edificio",
            "over",
            "ayer 9:00" if es else "yesterday 9:00",
            None,
        ),
        ("Llamar a la notaría", "today", "10:00", None),
        (
            "Revisar el horno antes de que lleguen los invitados de la cena del sábado",
            "today",
            "18:30",
            None,
        ),
        ("Responder la factura de noviembre", "tomorrow", "9:00", "mail.thread"),
        (
            "Enviar el informe trimestral a contabilidad antes del cierre del mes, con los anexos",
            "tomorrow",
            "9:00",
            None,
        ),
        ("Renovar el pasaporte", "week", "vie 9:00" if es else "Fri 9:00", None),
        ("Cita con el dentista", "week", "sáb 11:00" if es else "Sat 11:00", None),
        (
            "Propuesta de diseño para el cliente nuevo",
            "later",
            "8 dic" if es else "Dec 8",
            "mail.thread",
        ),
        ("Comprar leche", "none", None, None),
        (
            "Devolver el libro a la biblioteca municipal, el que lleva tres semanas de retraso",
            "none",
            None,
            None,
        ),
        ("Cambiar el filtro del agua", "none", None, None),
        ("Cancelar la suscripción", "none", None, None),
    ]
    shown = [
        Row(label, section, due=due, need="do", important=section == "over", origin=origin)
        for label, section, due, origin in rows
    ]
    # One that comes back (D-208): the daemon says how often beside its due time.
    shown[1] = replace(shown[1], repeat="cada lunes" if es else "every Monday")
    return shown


def mail_rows() -> list[Row]:
    """Eight unread threads by what they need, two important, most with a glance."""
    rows = [
        (
            "¿Puedes revisar el contrato antes del viernes?",
            "asks",
            "respond",
            True,
            "Laura Gómez",
            "Te adjunto la versión final; necesito tu visto bueno para firmar el viernes.",
        ),
        (
            "Renovación del arriendo 2027",
            "asks",
            "decide",
            True,
            None,
            "Confírmanos si renuevas por un año o por seis meses.",
        ),
        ("Fotos del viaje", "asks", "respond", False, "Carlos Ruiz", None),
        (
            "Notas de la reunión del martes",
            "read",
            "read",
            False,
            None,
            "Resumen de decisiones y próximos pasos.",
        ),
        ("Python 3.15: lo nuevo", "read", "read", False, None, None),
        ("Tu extracto de noviembre está listo", "notice", "none", False, None, None),
        ("Tu pedido fue enviado", "notice", "none", False, None, None),
        ("Ofertas de Navidad para viajar", "notice", "none", False, None, None),
    ]
    return [
        Row(label, section, kind="mail.thread@mailspring", need=need, important=important,
            sender=sender, glance=glance)
        for label, section, need, important, sender, glance in rows
    ]  # fmt: skip


SCENARIOS = ("todos", "todos-en", "mail", "empty", "focus N", "panel")


@dataclass(slots=True)
class Fake:
    """What the fake daemon knows: the listing shown, and the ids it handed out."""

    shown: Shown | None = None
    last_id: int = 0
    last_todo: int = 0
    typed: int | None = None

    def _list(self, intent: str, lang: Lang, count: int, rows: list[Row]) -> Shown:
        self.last_id += 1
        self.shown = Shown(self.last_id, intent, lang, count, rows)
        return self.shown

    def play(self, scenario: str) -> list[Message]:
        """The events a scenario sends; raises ValueError for one it does not know."""
        name, _, arg = scenario.strip().partition(" ")
        match name:
            case "todos" | "todos-en":
                lang: Lang = "en" if name == "todos-en" else "es"
                shown = self._list("todo_list", lang, 12, todo_rows(lang))
                question = "¿qué tengo pendiente?" if lang == "es" else "what's on my list?"
                answer = (
                    "Tienes 12 pendientes; 1 vencido y 2 para hoy."
                    if lang == "es"
                    else "You have 12 to-dos; 1 overdue and 2 today."
                )
                return [{"event": "heard", "text": question}, _answered(shown, question, answer)]
            case "mail":
                shown = self._list("mail_unread", "es", 23, mail_rows())
                question = "léeme el correo"
                answer = "Tienes 23 sin leer; 3 te piden algo. 2 son importantes."
                return [{"event": "heard", "text": question}, _answered(shown, question, answer)]
            case "empty":
                question = "¿qué tengo pendiente?"
                return [
                    {"event": "heard", "text": question},
                    {
                        "event": "answered",
                        "intent": "todo_list",
                        "question": question,
                        "answer": "No tienes pendientes.",
                        "lang": "es",
                    },
                ]
            case "focus":
                shown = self._showing()
                n = _number(arg, len(shown.rows))
                return [{"event": "focused", "listing": shown.id, "n": n}]
            case "panel":
                shown = self._showing()
                return [
                    {
                        "event": "handled",
                        "intent": "list_panel",
                        "panel": {"kind": "list", "listing": shown.body()},
                    }
                ]
            case _:
                raise ValueError(f"no scenario {scenario!r}; try: {', '.join(SCENARIOS)}")

    def _showing(self) -> Shown:
        if self.shown is None:
            raise ValueError("no listing yet: play todos or mail first")
        return self.shown

    def respond(self, request: Message) -> tuple[Message, list[Message], str]:
        """The reply to one request, the events it sends, and what it was, to print."""
        cmd = request.get("cmd")
        if cmd == "transcript":
            return self._transcript(request.get("text"), request.get("listing"))
        if cmd == "todo_add":
            return self._todo_add(request.get("title"))
        if cmd == "todo_undo":
            return self._todo_undo(request.get("todo"))
        if not isinstance(cmd, str):
            return {"ok": False, "error": "cmd: a string is required"}, [], "?"
        return _REPLIES.get(cmd, {"ok": True}), [], cmd

    def _transcript(self, text: Json, listing: Json) -> tuple[Message, list[Message], str]:
        if not isinstance(text, str):
            return {"ok": False, "error": "text: a string is required"}, [], "transcript?"
        events, note = self._said(text, listing if isinstance(listing, int) else None)
        return {"ok": True}, [{"event": "heard", "text": text}, *events], note

    def _said(self, text: str, listing: int | None) -> tuple[list[Message], str]:
        shown = self.shown
        if shown is not None and listing is not None and listing != shown.id:
            detail = f"la lista {listing} ya no está; se muestra la {shown.id}"
            return [{"event": "refused", "intent": "choose_option", "detail": detail}], (
                f"stale: listing {listing}, showing {shown.id}"
            )
        if text in ("deshaz", "undo"):
            return [{"event": "undone", "intent": "undo", "label": "lo último"}], "undo"
        if shown is not None:
            if text == shown.panel:
                return self.play("panel"), "panel"
            for n, row in enumerate(shown.rows, 1):
                if text == shown.pick(n):
                    events: list[Message] = [
                        {"event": "handled", "intent": "choose_option", "item": row.label},
                        {"event": "focused", "listing": shown.id, "n": n},
                    ]
                    return events, f"pick {n}: {row.label}"
                for action in shown.actions(row):
                    if text == action.take.format(shown.pick(n)):
                        return self._take(
                            shown, n, action
                        ), f"take {action.role} on {n}: {row.label}"
        return [{"event": "no_match", "text": text}], "no match"

    def _take(self, shown: Shown, n: int, action: Action) -> list[Message]:
        row = shown.rows[n - 1]
        intent = f"{row.kind.split('.')[0]}_{action.role}"
        ran: Message = {
            "event": "ran",
            "intent": intent,
            "item": row.label,
            "label": f"{action.label.lower()}: {row.label}",
            "undo": action.role in ("done", "later"),
        }
        if row.kind.startswith("todo.") and action.role == "done":
            rows = [r for i, r in enumerate(shown.rows, 1) if i != n]
            relisted = self._list(shown.intent, shown.lang, shown.count - 1, rows)
            return [ran, {"event": "listing", "listing": relisted.body()}]
        shown.rows[n - 1] = replace(row, acted=action.role)
        return [
            ran,
            {"event": "listing", "listing": shown.body()},
            {"event": "focused", "listing": shown.id, "n": n},
        ]

    def _todo_add(self, title: Json) -> tuple[Message, list[Message], str]:
        text = title.strip() if isinstance(title, str) else ""
        if not text:
            return {"ok": False, "error": "title: the text is empty"}, [], "todo_add (empty)"
        if len(text) > TITLE_LIMIT:
            error = f"title: {len(text)} characters exceed the limit of {TITLE_LIMIT}"
            return {"ok": False, "error": error}, [], "todo_add (too long)"
        self.last_todo += 1
        self.typed = self.last_todo
        reply: Message = {
            "ok": True,
            "todo": self.last_todo,
            "title": text,
            "undo_seconds": UNDO_SECONDS,
        }
        shown = self.shown
        if shown is None or shown.intent != "todo_list":
            return reply, [], f"todo_add: {text}"
        rows = [*shown.rows, Row(text, "none", need="do")]
        relisted = self._list(shown.intent, shown.lang, shown.count + 1, rows)
        return reply, [{"event": "listing", "listing": relisted.body()}], f"todo_add: {text}"

    def _todo_undo(self, todo: Json) -> tuple[Message, list[Message], str]:
        """The panel's undo of the to-do last typed, which is the last row; no window."""
        if not isinstance(todo, int) or todo != self.typed:
            error = f"to-do {todo} is not the one just typed, or it is too late to undo"
            return {"ok": False, "error": error}, [], "todo_undo (refused)"
        self.typed = None
        reply: Message = {"ok": True, "todo": todo}
        shown = self.shown
        if shown is None or shown.intent != "todo_list":
            return reply, [], f"todo_undo: {todo}"
        relisted = self._list(shown.intent, shown.lang, shown.count - 1, shown.rows[:-1])
        return reply, [{"event": "listing", "listing": relisted.body()}], f"todo_undo: {todo}"


_REPLIES: dict[str, Message] = {
    "subscribe": {"ok": True, "subscribed": True},
    "status": {
        "ok": True,
        "state": "idle",
        "audio": "off",
        "catalog": 0,
        "uptime": 0,
        "wake_word": "off",
        "profile": "default",
        "layers": {},
        "sessions": [],
    },
    "history": {"ok": True, "entries": []},
    "help": {"ok": True, "intents": []},
}


def _answered(shown: Shown, question: str, answer: str) -> Message:
    return {
        "event": "answered",
        "intent": shown.intent,
        "question": question,
        "answer": answer,
        "lang": shown.lang,
        "listing": shown.body(),
    }


def _number(arg: str, most: int) -> int:
    if not arg.strip().isdigit() or not 1 <= int(arg) <= most:
        raise ValueError(f"focus takes a number from 1 to {most}")
    return int(arg)


def orfeod_socket() -> Path | None:
    runtime = os.environ.get("XDG_RUNTIME_DIR", "")
    return Path(runtime) / "orfeo" / "orfeo.sock" if runtime else None


def default_socket() -> Path:
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/orfeo-fake-{os.getuid()}"  # noqa: S108
    return Path(runtime) / "orfeo-fake" / "orfeo.sock"


def _in_use(path: Path) -> bool:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
        try:
            probe.connect(str(path))
        except OSError:
            return False
    return True


def _write(line: str) -> None:
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


def _encode(message: Message) -> bytes:
    return json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"


class Server:
    """The socket: replies to each request, and events to every subscriber."""

    def __init__(self, fake: Fake) -> None:
        self.fake: Fake = fake
        self.subscribers: set[asyncio.StreamWriter] = set()
        self.subscribed: asyncio.Event = asyncio.Event()

    def publish(self, events: Iterable[Message]) -> None:
        for event in events:
            _write(f"   event {event['event']}")
            for writer in list(self.subscribers):
                writer.write(_encode(event))

    async def connection(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while line := await reader.readline():
                try:
                    raw: object = json.loads(line)  # pyright: ignore[reportAny]
                except ValueError:
                    raw = None
                if not isinstance(raw, dict):
                    writer.write(_encode({"ok": False, "error": "a request must be a JSON object"}))
                    continue
                request: Message = raw  # pyright: ignore[reportUnknownVariableType]
                reply, events, note = self.fake.respond(request)
                if "id" in request:
                    reply = {**reply, "id": request["id"]}
                shown = {k: v for k, v in request.items() if k != "id"}
                _write(f"<- {json.dumps(shown, ensure_ascii=False)}   [{note}]")
                writer.write(_encode(reply))
                await writer.drain()
                if note == "subscribe":
                    self.subscribers.add(writer)
                    self.subscribed.set()
                self.publish(events)
        except ConnectionError:
            pass
        finally:
            self.subscribers.discard(writer)
            writer.close()

    def play(self, scenario: str) -> None:
        try:
            events = self.fake.play(scenario)
        except ValueError as error:
            _write(f"!! {error}")
            return
        _write(f"-- {scenario.strip()} to {len(self.subscribers)} subscriber(s)")
        self.publish(events)


async def _stdin(server: Server) -> None:
    _write(f"scenarios: {', '.join(SCENARIOS)}; quit to stop")
    while line := await asyncio.to_thread(sys.stdin.readline):
        text = line.strip()
        if text in ("quit", "exit"):
            return
        if text:
            server.play(text)


def _take_path(path: Path) -> None:
    """Make the socket's directory private, and clear a dead socket left in the way."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.exists():
        if _in_use(path):
            raise SystemExit(f"{path} is in use; pick another --socket")
        path.unlink()


async def run(path: Path, play: list[str], every: float) -> None:
    server = Server(Fake())
    listening = await asyncio.start_unix_server(server.connection, path=str(path))
    _write(f"fake orfeod on {path}")
    try:
        if play:
            await server.subscribed.wait()
            for scenario in play:
                await asyncio.sleep(every)
                server.play(scenario)
        await _stdin(server)
    finally:
        listening.close()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    parser.add_argument("--socket", type=Path, default=default_socket(), help="where to listen")
    parser.add_argument(
        "--play",
        default="",
        help="scenarios played once the plugin subscribes, comma-separated: "
        + ", ".join(SCENARIOS),
    )
    parser.add_argument("--every", type=float, default=2.0, help="seconds between them")
    args = parser.parse_args(argv)
    path: Path = args.socket  # pyright: ignore[reportAny]
    play: str = args.play  # pyright: ignore[reportAny]
    every: float = args.every  # pyright: ignore[reportAny]
    if path == orfeod_socket():
        raise SystemExit(f"{path} is orfeod's socket; this fake never takes it")
    _take_path(path)
    try:
        with contextlib.suppress(KeyboardInterrupt):
            asyncio.run(run(path, [s for s in play.split(",") if s.strip()], every))
    finally:
        path.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
