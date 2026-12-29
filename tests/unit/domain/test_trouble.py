import pytest

from orfeo.domain.language import Language
from orfeo.domain.trouble import (
    PluginFault,
    PluginTrouble,
    ShortList,
    Told,
    Trouble,
    Undid,
    trouble_said,
    undid_said,
)


@pytest.mark.parametrize(
    ("told", "language", "said"),
    [
        (Trouble.LIST_REPLACED, Language.ES, "Esa lista ya cambió: usa la nueva."),
        (Trouble.NO_LIST, Language.EN, "No list is open."),
        (Trouble.CANNOT_ACT, Language.ES, "Eso no se puede hacer con este elemento."),
        (Trouble.NOTHING_PICKED, Language.EN, "Nothing is picked: pick one from the list first."),
        (Trouble.NOTHING_TO_UNDO, Language.ES, "No hay nada que deshacer."),
        (Trouble.CHANGED_SINCE, Language.EN, "It changed since: not undone."),
        (ShortList(4), Language.ES, "La lista solo tiene 4."),
        (ShortList(1), Language.EN, "The list has only 1."),
        (ShortList(0), Language.ES, "La lista está vacía."),
        (ShortList(0), Language.EN, "The list is empty."),
        (Trouble.NO_RECENT_ANSWER, Language.ES, "No hay una respuesta reciente que ampliar."),
        (Trouble.MODEL_DOWN, Language.ES, "El modelo no responde."),
        (Trouble.MODEL_DOWN, Language.EN, "The model isn't responding."),
        (Trouble.NOT_REPEATING, Language.EN, "That to-do doesn't repeat."),
        (
            PluginTrouble("mailspring", PluginFault.NOT_RESPONDING),
            Language.ES,
            "Mailspring no responde.",
        ),
        (
            PluginTrouble("demeteo", PluginFault.SIGN_IN),
            Language.EN,
            "Demeteo needs you to sign in.",
        ),
        (
            PluginTrouble("weather", PluginFault.UNAVAILABLE),
            Language.ES,
            "Weather no está disponible ahora.",
        ),
        (PluginTrouble("stocks", PluginFault.FAILED), Language.EN, "Stocks couldn't do it."),
        (None, Language.ES, "No se pudo hacer."),
        (None, Language.EN, "That didn't work."),
    ],
)
def test_a_failure_is_told_in_the_users_language(
    told: Told | None, language: Language, said: str
) -> None:
    assert trouble_said(told, language) == said


def test_every_trouble_has_words_in_both_languages() -> None:
    for trouble in Trouble:
        for language in Language:
            assert trouble_said(trouble, language)
    for fault in PluginFault:
        for language in Language:
            assert "Mailspring" in trouble_said(PluginTrouble("mailspring", fault), language)


@pytest.mark.parametrize(
    ("undid", "language", "title", "said"),
    [
        (Undid.REOPENED, Language.ES, "renovar el pasaporte", "Reabierto: «renovar el pasaporte»"),
        (Undid.REMOVED, Language.EN, "buy  bread\n", "Removed: «buy bread»"),
        (Undid.PUT_BACK, Language.ES, "pagar la luz", "Vuelve a su fecha: «pagar la luz»"),
        (Undid.REOPENED, Language.EN, None, "Reopened"),
        (Undid.NOTE_DELETED, Language.ES, None, "Nota borrada"),
        (Undid.TIMER_CANCELLED, Language.EN, None, "Timer cancelled"),
        (Undid.TEXT_TAKEN_BACK, Language.ES, None, "Texto escrito retirado"),
    ],
)
def test_an_undo_says_what_it_did(
    undid: Undid, language: Language, title: str | None, said: str
) -> None:
    assert undid_said(undid, language, title) == said
