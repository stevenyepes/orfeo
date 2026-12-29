"""The daemon's answers *Inicio*, *Tareas* and *Recordatorios* read (D-214), as it sends
them."""

from orfeo.adapters.ipc.protocol import Json


def action(role: str, label: str, take: str, *, suggested: bool = False) -> dict[str, Json]:
    return {
        "role": role,
        "label": label,
        "say": label.casefold(),
        "take": take,
        "risk": "green",
        "suggested": suggested,
    }


def todo(
    n: int,
    label: str,
    section: str,
    *,
    due: str | None = None,
    repeat: str | None = None,
    origin: str | None = None,
    acted: str | None = None,
    read: bool = False,
) -> dict[str, Json]:
    words = {1: "uno", 2: "dos", 3: "tres", 4: "cuatro"}[n]
    actions: list[Json] = [
        action("done", "Hecho", f"la {words} hecha", suggested=True),
        action("later", "Mañana", f"la {words} para mañana"),
    ]
    if read:
        actions.append(action("read", "Ábrelo", f"la {words} ábrela"))
    return {
        "n": n,
        "label": label,
        "kind": "todo.item@orfeo",
        "section": section,
        "need": "do",
        "important": section == "over",
        "due": due,
        "from": None,
        "origin": origin,
        "repeat": repeat,
        "glance": None,
        "acted": acted,
        "pick": f"la {words}",
        "actions": actions,
    }


def listing(listing_id: int = 4, count: int = 4) -> dict[str, Json]:
    return {
        "id": listing_id,
        "intent": "todo_list",
        "lang": "es",
        "count": count,
        "seconds": 300,
        "panel": "muéstralos todos",
        "sections": [
            {"key": "over", "label": "Vencidos"},
            {"key": "today", "label": "Hoy"},
            {"key": "week", "label": "Esta semana"},
            {"key": "none", "label": "Sin fecha"},
        ],
        "items": [
            todo(1, "pagar la luz", "over", due="ayer 9:00"),
            todo(2, "llamar al banco", "today", due="15:00"),
            todo(3, "sacar la basura", "week", due="mar 8:00", repeat="cada martes"),
            todo(4, "Factura de octubre", "none", origin="mail.thread", read=True),
        ],
    }


LISTING = listing()
TODOS: dict[str, object] = {"ok": True, "listing": LISTING}
UNKEPT: dict[str, object] = {"ok": True, "listing": listing(0)}

STATUS_DAY: dict[str, object] = {
    "ok": True,
    "state": "idle",
    "audio": "ready",
    "wake_word": "paused",
    "wake_paused_by": ["zoom"],
    "profile": "default",
    "layers": {
        "slot": {"model": "gemma3", "trust": "local"},
        "agent": {"model": "qwen3", "trust": "local"},
    },
    "voice": True,
    "sounds": False,
    "timers": 2,
    "todos": 4,
}

HISTORY: dict[str, object] = {
    "ok": True,
    "entries": [
        {
            "at": "2026-12-14T14:05:00.000001+00:00",
            "text": "sube el volumen",
            "outcome": "ran",
            "intent": "volume_up",
            "label": "sube el volumen",
            "repeatable": True,
            "layer": "template",
        },
        {
            "at": "2026-12-13T10:00:00+00:00",
            "text": "qué hora es",
            "outcome": "answered",
            "intent": "ask_general",
            "repeatable": False,
            "layer": "llm",
            "via": "typed",
        },
    ],
}

INBOX: dict[str, object] = {
    "ok": True,
    "items": [
        {
            "id": "session:1",
            "source": "session",
            "kind": "tool",
            "label": "Bash: ls",
            "ask": "¿Dejo que Claude ejecute ls?",
        }
    ],
}
EMPTY_INBOX: dict[str, object] = {"ok": True, "items": []}

TIMERS: dict[str, object] = {
    "ok": True,
    "timers": [
        {
            "id": 1,
            "kind": "timer",
            "note": None,
            "due": "2026-12-14T15:05:00+00:00",
            "seconds_left": 300,
            "seconds": 300,
            "lang": "es",
        },
        {
            "id": 2,
            "kind": "reminder",
            "note": "sacar la ropa",
            "due": "2026-12-14T15:10:00+00:00",
            "seconds_left": 600,
            "seconds": 3900,
            "lang": "es",
        },
    ],
    "last": 2,
    "cancel": {"last": "cancela el temporizador", "all": "cancela los temporizadores"},
}
