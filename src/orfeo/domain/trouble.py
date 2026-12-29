"""What went wrong and what an undo did, told in the user's words (D-201): a card shows
these, and the daemon's own note stays the detail the history keeps."""

from dataclasses import dataclass
from enum import StrEnum

from orfeo.domain.language import Language


class Trouble(StrEnum):
    LIST_REPLACED = "list_replaced"
    NO_LIST = "no_list"
    CANNOT_ACT = "cannot_act"
    NOTHING_PICKED = "nothing_picked"
    NOTHING_TO_UNDO = "nothing_to_undo"
    CHANGED_SINCE = "changed_since"
    NO_RECENT_ANSWER = "no_recent_answer"
    NO_ANSWER_TO_READ = "no_answer_to_read"
    NO_SOURCES = "no_sources"
    NOTHING_TO_CONFIRM = "nothing_to_confirm"
    NOTHING_TO_CANCEL = "nothing_to_cancel"
    NOTHING_TO_REPEAT = "nothing_to_repeat"
    NO_TIMER = "no_timer"
    NOTHING_SELECTED = "nothing_selected"
    MODEL_DOWN = "model_down"
    NOT_REPEATING = "not_repeating"


@dataclass(frozen=True, slots=True)
class ShortList:
    """A number past the end of the listing it was said of."""

    count: int


class PluginFault(StrEnum):
    """How a plugin's handler or MCP server failed a call, as far as the user cares."""

    NOT_RESPONDING = "not_responding"
    SIGN_IN = "sign_in"
    UNAVAILABLE = "unavailable"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class PluginTrouble:
    """A plugin, by its name, that failed a call in the way `fault` says."""

    plugin: str
    fault: PluginFault


type Told = Trouble | ShortList | PluginTrouble

_TROUBLE = {
    Trouble.LIST_REPLACED: {
        Language.ES: "Esa lista ya cambió: usa la nueva.",
        Language.EN: "That list has changed: use the new one.",
    },
    Trouble.NO_LIST: {
        Language.ES: "No hay ninguna lista abierta.",
        Language.EN: "No list is open.",
    },
    Trouble.CANNOT_ACT: {
        Language.ES: "Eso no se puede hacer con este elemento.",
        Language.EN: "That can't be done with this item.",
    },
    Trouble.NOTHING_PICKED: {
        Language.ES: "No hay nada elegido: elige uno de la lista primero.",
        Language.EN: "Nothing is picked: pick one from the list first.",
    },
    Trouble.NOTHING_TO_UNDO: {
        Language.ES: "No hay nada que deshacer.",
        Language.EN: "Nothing to undo.",
    },
    Trouble.CHANGED_SINCE: {
        Language.ES: "Cambió desde entonces: no se deshizo.",
        Language.EN: "It changed since: not undone.",
    },
    Trouble.NO_RECENT_ANSWER: {
        Language.ES: "No hay una respuesta reciente que ampliar.",
        Language.EN: "There's no recent answer to say more about.",
    },
    Trouble.NO_ANSWER_TO_READ: {
        Language.ES: "No hay ninguna respuesta que leer.",
        Language.EN: "There's no answer to read.",
    },
    Trouble.NO_SOURCES: {
        Language.ES: "No hay fuentes que mostrar.",
        Language.EN: "There are no sources to show.",
    },
    Trouble.NOTHING_TO_CONFIRM: {
        Language.ES: "No hay nada que confirmar.",
        Language.EN: "Nothing to confirm.",
    },
    Trouble.NOTHING_TO_CANCEL: {
        Language.ES: "No hay nada que cancelar.",
        Language.EN: "Nothing to cancel.",
    },
    Trouble.NOTHING_TO_REPEAT: {
        Language.ES: "No hay nada que repetir.",
        Language.EN: "Nothing to repeat.",
    },
    Trouble.NO_TIMER: {
        Language.ES: "No hay ningún temporizador pendiente.",
        Language.EN: "No timer is running.",
    },
    Trouble.NOTHING_SELECTED: {
        Language.ES: "No hay nada seleccionado.",
        Language.EN: "Nothing is selected.",
    },
    Trouble.MODEL_DOWN: {
        Language.ES: "El modelo no responde.",
        Language.EN: "The model isn't responding.",
    },
    Trouble.NOT_REPEATING: {
        Language.ES: "Ese pendiente no se repite.",
        Language.EN: "That to-do doesn't repeat.",
    },
}
_PLUGIN = {
    PluginFault.NOT_RESPONDING: {
        Language.ES: "{plugin} no responde.",
        Language.EN: "{plugin} isn't responding.",
    },
    PluginFault.SIGN_IN: {
        Language.ES: "{plugin} necesita que inicies sesión.",
        Language.EN: "{plugin} needs you to sign in.",
    },
    PluginFault.UNAVAILABLE: {
        Language.ES: "{plugin} no está disponible ahora.",
        Language.EN: "{plugin} isn't available right now.",
    },
    PluginFault.FAILED: {
        Language.ES: "{plugin} no pudo hacerlo.",
        Language.EN: "{plugin} couldn't do it.",
    },
}
_SHORT = {Language.ES: "La lista solo tiene {n}.", Language.EN: "The list has only {n}."}
_EMPTY = {Language.ES: "La lista está vacía.", Language.EN: "The list is empty."}
_FAILED = {Language.ES: "No se pudo hacer.", Language.EN: "That didn't work."}


def trouble_said(told: Told | None, language: Language) -> str:
    """A failure in the user's words; without one known, that it could not be done."""
    match told:
        case None:
            return _FAILED[language]
        case ShortList(count=0):
            return _EMPTY[language]
        case ShortList(count=count):
            return _SHORT[language].replace("{n}", str(count))
        case Trouble():
            return _TROUBLE[told][language]
        case PluginTrouble(plugin=plugin, fault=fault):
            # A plugin's name is its directory's ("mailspring"): said as a name is.
            name = plugin[:1].upper() + plugin[1:]
            return _PLUGIN[fault][language].replace("{plugin}", name)


class Undid(StrEnum):
    REOPENED = "reopened"
    REMOVED = "removed"
    PUT_BACK = "put_back"
    NOTE_DELETED = "note_deleted"
    TIMER_CANCELLED = "timer_cancelled"
    TEXT_TAKEN_BACK = "text_taken_back"
    REVERSED = "reversed"
    FIELD_RESTORED = "field_restored"


_UNDID = {
    Undid.REOPENED: {Language.ES: "Reabierto", Language.EN: "Reopened"},
    Undid.REMOVED: {Language.ES: "Quitado", Language.EN: "Removed"},
    Undid.PUT_BACK: {Language.ES: "Vuelve a su fecha", Language.EN: "Back to its date"},
    Undid.NOTE_DELETED: {Language.ES: "Nota borrada", Language.EN: "Note deleted"},
    Undid.TIMER_CANCELLED: {
        Language.ES: "Temporizador cancelado",
        Language.EN: "Timer cancelled",
    },
    Undid.TEXT_TAKEN_BACK: {
        Language.ES: "Texto escrito retirado",
        Language.EN: "Typed text taken back",
    },
    Undid.REVERSED: {Language.ES: "Deshecho", Language.EN: "Undone"},
    Undid.FIELD_RESTORED: {Language.ES: "Campo como estaba", Language.EN: "Field as it was"},
}


def undid_said(undid: Undid, language: Language, title: str | None = None) -> str:
    """What an undo did, «Reabierto: «renovar el pasaporte»», the to-do's title when
    there is one."""
    words = _UNDID[undid][language]
    if not title:
        return words
    return f"{words}: «{' '.join(title.split())}»"
