"""The executor's text-model intents (D-091): what they type stays out of the history,
the picks, toasts and argv."""

from collections.abc import Mapping

import pytest

from orfeo.application.execute import Executor, Failed, Handled, Offered, option_text
from orfeo.application.ports import Failure, Rewritten, Writing
from orfeo.domain.catalog import Catalog, Choice, Match
from orfeo.domain.history import Outcome
from orfeo.domain.intent import Intent, Meta, MetaKind, Risk
from orfeo.domain.language import Language
from orfeo.domain.session import Session
from orfeo.domain.slots import ChoiceSlot, TextSlot
from tests.factories import OPTION_VALUES, make_intent
from tests.fakes import (
    MemoryHistory,
    NoMisroutes,
    RecordingPicks,
    ScriptedNotifier,
    ScriptedRunner,
    ScriptedWriting,
    SteppingClock,
    TableMatcher,
)

TRANSLATE = make_intent(
    "translate_type",
    action=Meta(MetaKind.TRANSLATE_TYPE),
    slots={
        "lang": ChoiceSlot(name="lang", values={"inglés": "en", "español": "es"}),
        "text": TextSlot(name="text", max_length=1000),
    },
    templates={
        Language.ES: ("traduce al {lang} {text}",),
        Language.EN: ("translate to {lang} {text}",),
    },
)
UNDO = make_intent(
    "undo",
    action=Meta(MetaKind.UNDO),
    slots={},
    templates={Language.ES: ("deshaz",), Language.EN: ("undo",)},
)
UNO = make_intent(
    "choose_option",
    action=Meta(MetaKind.CHOOSE_OPTION),
    slots={"option": ChoiceSlot(name="option", values=OPTION_VALUES)},
    templates={Language.ES: ("{option}",), Language.EN: ("one",)},
)
SEARCH = make_intent(
    "web_search",
    action=Meta(MetaKind.HELP),
    slots={"query": TextSlot(name="query")},
    templates={Language.ES: ("busca {query}",), Language.EN: ("search {query}",)},
)

EDIT = make_intent(
    "dictate_edit",
    risk=Risk.YELLOW,
    action=Meta(MetaKind.DICTATE_EDIT),
    slots={},
    templates={Language.ES: ("hazlo más formal",), Language.EN: ("make it formal",)},
)

SAID = "traduce al inglés hola qué tal"
DICTATED = "hola qué tal"
TRANSLATED = Match(TRANSLATE, {"lang": "en", "text": DICTATED}, "es")


def executor(
    table: Mapping[str, Match | Choice],
    *,
    writing: Writing | None,
    history: MemoryHistory | None = None,
    notifier: ScriptedNotifier | None = None,
    picks: RecordingPicks | None = None,
    catalog: tuple[Intent, ...] = (TRANSLATE, UNDO, UNO, SEARCH, EDIT),
) -> Executor:
    return Executor(
        catalog=Catalog(catalog),
        matcher=TableMatcher(table),
        runner=ScriptedRunner(),
        notifier=notifier or ScriptedNotifier(),
        history=history or MemoryHistory(),
        misroutes=NoMisroutes(),
        picks=picks or RecordingPicks(),
        clock=SteppingClock(),
        confirms=True,
        writing=writing,
    )


def test_a_translation_is_typed_and_only_its_language_and_length_are_recorded() -> None:
    writing, history = ScriptedWriting(Rewritten("translation", 18)), MemoryHistory()
    report = executor({SAID: TRANSLATED}, writing=writing, history=history).run(SAID)
    assert report.execution == Handled(
        TRANSLATED, "typed a translation into en (18 characters)", rewrote=True
    )
    assert writing.calls == [("translate", DICTATED, "en")]
    assert report.session == Session(undoable=TRANSLATED, rewrote=True)
    [entry] = history.entries
    assert entry.text == "traduce al inglés …"
    assert entry.slots == {"lang": "en"}
    assert DICTATED not in repr(entry)


def test_a_translation_said_in_another_form_leaves_nothing_of_the_utterance() -> None:
    history = MemoryHistory()
    said = "Traduce al inglés: Hola,  qué tal."
    run = executor(
        {said: TRANSLATED}, writing=ScriptedWriting(Rewritten("translation", 18)), history=history
    )
    _ = run.run(said)
    [entry] = history.entries
    assert entry.text == "…"


def test_a_translation_that_fails_says_why_without_the_text() -> None:
    timeout = Failure("ollama: no answer from gemma4 within 6s")
    history = MemoryHistory()
    report = executor({SAID: TRANSLATED}, writing=ScriptedWriting(timeout), history=history).run(
        SAID
    )
    assert report.execution == Failed(TRANSLATED, None, timeout)
    assert report.session == Session()
    [entry] = history.entries
    assert (entry.outcome, entry.detail, entry.text) == (
        Outcome.FAILED,
        str(timeout),
        "traduce al inglés …",
    )


def test_without_the_daemon_nothing_is_translated() -> None:
    history = MemoryHistory()
    report = executor({SAID: TRANSLATED}, writing=None, history=history).run(SAID)
    assert report.execution == Failed(
        TRANSLATED, None, Failure("translate_type needs the daemon (orfeo daemon)")
    )
    assert DICTATED not in repr(history.entries)


def test_undo_takes_the_translation_back_once() -> None:
    writing, notifier = ScriptedWriting(Rewritten("translation", 18), None), ScriptedNotifier(None)
    run = executor(
        {SAID: TRANSLATED, "deshaz": Match(UNDO, {}, "es")}, writing=writing, notifier=notifier
    )
    session = run.run(SAID).session
    report = run.run("deshaz", session)
    assert report.execution == Handled(
        Match(UNDO, {}, "es"),
        "undo of translate_type: took the typed text back",
        told="Texto escrito retirado",
    )
    assert writing.calls[-1] == ("revert",)
    assert notifier.calls == [("Orfeo", "Deshecho: translate_type")]
    assert report.session == Session()
    again = run.run("deshaz", report.session).execution
    assert again == Failed(Match(UNDO, {}, "es"), None, Failure("nothing to undo"))


def test_undo_that_cannot_take_the_text_back_says_why() -> None:
    gone = Failure("the text is no longer the newest Orfeo typed")
    writing = ScriptedWriting(Rewritten("translation", 18), gone)
    run = executor({SAID: TRANSLATED, "deshaz": Match(UNDO, {}, "es")}, writing=writing)
    report = run.run("deshaz", run.run(SAID).session)
    assert report.execution == Failed(Match(UNDO, {}, "es"), None, gone)
    assert report.session == Session()


def test_a_choice_offering_a_translation_shows_and_keeps_none_of_its_text() -> None:
    said = "busca hola qué tal"
    search = Match(SEARCH, {"query": DICTATED}, "es")
    choice = Choice((search, TRANSLATED))
    notifier, history, picks = ScriptedNotifier(None), MemoryHistory(), RecordingPicks()
    writing = ScriptedWriting(Rewritten("translation", 18))
    run = executor(
        {said: choice, "dos": Match(UNO, {"option": "2"}, "es")},
        writing=writing,
        history=history,
        notifier=notifier,
        picks=picks,
    )
    report = run.run(said)
    assert isinstance(report.execution, Offered)
    assert option_text(TRANSLATED) == "translate_type en …"
    [(_, body)] = notifier.calls
    assert "translate_type en …" in body
    assert DICTATED not in body.replace(f"web_search {DICTATED}", "")
    chose = run.run("dos", report.session)
    assert chose.execution == Handled(
        TRANSLATED, "typed a translation into en (18 characters)", rewrote=True
    )
    [pick] = picks.picks
    assert pick.chosen.text == "busca …"
    assert pick.chosen.slots == {"lang": "en"}
    offered, chosen = history.entries
    assert offered.text == "busca …"
    assert DICTATED not in repr(chosen)


def test_free_text_of_other_intents_is_kept() -> None:
    assert option_text(Match(SEARCH, {"query": "recetas"}, "es")) == "web_search recetas"
    assert SEARCH.private_slots == frozenset()
    assert TRANSLATE.private_slots == {"text"}


# --- dictate_edit (D-092) ---------------------------------------------------------------

ASKED = "Orfeo, hazlo más formal, por favor."
EDITED = Match(EDIT, {}, "es")


def test_an_edit_sends_the_command_as_its_instruction_and_shows_a_toast() -> None:
    writing = ScriptedWriting(Rewritten("rewrite of the selection", 42))
    notifier, history = ScriptedNotifier(None), MemoryHistory()
    run = executor(
        {"hazlo más formal": EDITED}, writing=writing, notifier=notifier, history=history
    )
    report = run.run(ASKED)
    assert report.execution == Handled(
        EDITED, "typed a rewrite of the selection (42 characters)", rewrote=True
    )
    assert writing.calls == [("edit", "hazlo más formal")]
    # Yellow: a toast that names the intent, never either text.
    assert notifier.calls == [("Orfeo", "Ran dictate_edit")]
    assert report.session == Session(undoable=EDITED, rewrote=True)
    [entry] = history.entries
    assert (entry.text, entry.detail) == (ASKED, "typed a rewrite of the selection (42 characters)")


def test_undo_puts_the_original_back() -> None:
    writing = ScriptedWriting(Rewritten("rewrite of the last dictation", 9), None)
    notifier = ScriptedNotifier(None, None)
    run = executor(
        {"hazlo más formal": EDITED, "deshaz": Match(UNDO, {}, "es")},
        writing=writing,
        notifier=notifier,
    )
    report = run.run("deshaz", run.run(ASKED).session)
    assert report.execution == Handled(
        Match(UNDO, {}, "es"),
        "undo of dictate_edit: took the typed text back",
        told="Texto escrito retirado",
    )
    assert writing.calls[-1] == ("revert",)
    assert notifier.calls[-1] == ("Orfeo", "Deshecho: dictate_edit")


def test_an_edit_that_fails_says_why_and_toasts_nothing() -> None:
    nothing = Failure("nothing is selected, and Orfeo typed nothing here just now")
    run = executor({"hazlo más formal": EDITED}, writing=ScriptedWriting(nothing))
    report = run.run(ASKED)
    assert report.execution == Failed(EDITED, None, nothing)
    assert report.session == Session()


def test_without_the_daemon_nothing_is_rewritten() -> None:
    report = executor({"hazlo más formal": EDITED}, writing=None, notifier=ScriptedNotifier()).run(
        ASKED
    )
    assert report.execution == Failed(
        EDITED, None, Failure("dictate_edit needs the daemon (orfeo daemon)")
    )


# --- dictate_start, press_enter (D-104) -------------------------------------------------

START_DICTATION = make_intent(
    "dictate_start",
    action=Meta(MetaKind.DICTATE_START),
    slots={},
    templates={Language.ES: ("comienza el dictado",), Language.EN: ("start dictation",)},
)
ENTER = make_intent(
    "press_enter",
    risk=Risk.YELLOW,
    action=Meta(MetaKind.PRESS_ENTER),
    slots={},
    templates={Language.ES: ("envíalo",), Language.EN: ("send it",)},
)
STARTED = Match(START_DICTATION, {}, "es")
SENT = Match(ENTER, {}, "es")
DICTATION_CATALOG = (START_DICTATION, ENTER, UNDO)


def test_dictate_start_latches_dictation_without_a_toast() -> None:
    writing, history = ScriptedWriting(None), MemoryHistory()
    run = executor(
        {"Comienza el dictado.": STARTED},
        writing=writing,
        history=history,
        catalog=DICTATION_CATALOG,
    )
    report = run.run("Comienza el dictado.")
    assert report.execution == Handled(STARTED, "latched dictation")
    assert writing.calls == [("latch",)]
    assert [(e.text, e.outcome) for e in history.entries] == [("Comienza el dictado.", "ran")]


def test_press_enter_presses_return_with_a_toast_and_nothing_to_undo() -> None:
    writing, notifier = ScriptedWriting(None), ScriptedNotifier(None)
    run = executor({"Envíalo": SENT}, writing=writing, notifier=notifier, catalog=DICTATION_CATALOG)
    report = run.run("Envíalo")
    assert report.execution == Handled(SENT, "pressed Return")
    assert writing.calls == [("send",)]
    assert notifier.calls == [("Orfeo", "Ran press_enter")]
    assert report.session.rewrote is False


@pytest.mark.parametrize(("said", "heard"), [("comienza el dictado", STARTED), ("envíalo", SENT)])
def test_latch_or_send_that_fails_says_why(said: str, heard: Match) -> None:
    unready = Failure("audio is off")
    run = executor({said: heard}, writing=ScriptedWriting(unready), catalog=DICTATION_CATALOG)
    assert run.run(said).execution == Failed(heard, None, unready)


@pytest.mark.parametrize(("said", "heard"), [("comienza el dictado", STARTED), ("envíalo", SENT)])
def test_without_the_daemon_nothing_is_latched_or_sent(said: str, heard: Match) -> None:
    run = executor({said: heard}, writing=None, catalog=DICTATION_CATALOG)
    failure = Failure(f"{heard.intent.id} needs the daemon (orfeo daemon)")
    assert run.run(said).execution == Failed(heard, None, failure)


# --- a rewrite to the clipboard (D-125) -------------------------------------------------

COPY_EDIT = make_intent(
    "dictate_edit",
    risk=Risk.YELLOW,
    action=Meta(MetaKind.DICTATE_EDIT),
    slots={
        "to": ChoiceSlot(
            name="to",
            phrases={
                Language.ES: {"cópialo": "clipboard", "cópialo al portapapeles": "clipboard"},
                Language.EN: {"copy it": "clipboard"},
            },
        )
    },
    templates={
        Language.ES: ("hazlo más formal [y {to}]",),
        Language.EN: ("make it formal [and {to}]",),
    },
)
COPIED = Match(COPY_EDIT, {"to": "clipboard"}, "es")
ASKED_COPY = "Orfeo, hazlo más formal y cópialo al portapapeles, por favor."
COPIED_DETAIL = "copied a rewrite of the selection to the clipboard (42 characters)"
UNDONE = Match(UNDO, {}, "es")


def copy_executor(
    table: Mapping[str, Match | Choice],
    writing: ScriptedWriting,
    notifier: ScriptedNotifier,
    history: MemoryHistory | None = None,
) -> Executor:
    return executor(
        table, writing=writing, notifier=notifier, history=history, catalog=(UNDO, COPY_EDIT)
    )


def test_a_copied_edit_leaves_the_tail_out_of_the_instruction_and_toasts_the_copy() -> None:
    writing = ScriptedWriting(Rewritten("rewrite of the selection", 42, copied=True))
    notifier, history = ScriptedNotifier(None), MemoryHistory()
    run = copy_executor(
        {"hazlo más formal y cópialo al portapapeles": COPIED}, writing, notifier, history
    )
    report = run.run(ASKED_COPY)
    assert report.execution == Handled(COPIED, COPIED_DETAIL, rewrote=True)
    assert writing.calls == [("copy edit", "hazlo más formal")]
    # Where it went, never what it is.
    assert notifier.calls == [("Orfeo", "Copiado al portapapeles: dictate_edit")]
    assert report.session == Session(undoable=COPIED, rewrote=True)
    [entry] = history.entries
    assert (entry.text, entry.detail) == (ASKED_COPY, COPIED_DETAIL)


def test_a_copied_edit_in_english_toasts_in_english() -> None:
    writing = ScriptedWriting(Rewritten("rewrite of the last dictation", 9, copied=True))
    notifier = ScriptedNotifier(None)
    heard = Match(COPY_EDIT, {"to": "clipboard"}, "en")
    run = copy_executor({"make it formal and copy it": heard}, writing, notifier)
    _ = run.run("make it formal and copy it")
    assert writing.calls == [("copy edit", "make it formal")]
    assert notifier.calls == [("Orfeo", "Copied to the clipboard: dictate_edit")]


def test_a_copied_edit_said_without_a_known_tail_keeps_the_whole_instruction() -> None:
    # The slot LLM may fill `to` from words no phrase spells out.
    said = "hazlo más formal y mételo en el clipboard"
    writing = ScriptedWriting(Rewritten("rewrite of the selection", 42, copied=True))
    run = copy_executor({said: COPIED}, writing, ScriptedNotifier(None))
    _ = run.run(said)
    assert writing.calls == [("copy edit", said)]


def test_a_tail_alone_is_no_instruction() -> None:
    run = copy_executor({"cópialo": COPIED}, ScriptedWriting(), ScriptedNotifier())
    report = run.run("cópialo")
    assert report.execution == Failed(COPIED, None, Failure("no instruction to rewrite by"))


def test_undo_after_a_copied_edit_puts_the_clipboard_back() -> None:
    writing = ScriptedWriting(Rewritten("rewrite of the selection", 42, copied=True), None)
    notifier = ScriptedNotifier(None, None)
    run = copy_executor(
        {"hazlo más formal y cópialo al portapapeles": COPIED, "deshaz": UNDONE},
        writing,
        notifier,
    )
    report = run.run("deshaz", run.run(ASKED_COPY).session)
    assert writing.calls[-1] == ("revert",)
    assert notifier.calls[-1] == ("Orfeo", "Deshecho: dictate_edit")
    assert report.session == Session()


def test_undo_after_the_clipboard_changed_says_why() -> None:
    changed = Failure("the clipboard no longer holds the rewrite")
    writing = ScriptedWriting(Rewritten("rewrite of the selection", 42, copied=True), changed)
    run = copy_executor(
        {"hazlo más formal y cópialo al portapapeles": COPIED, "deshaz": UNDONE},
        writing,
        ScriptedNotifier(None),
    )
    report = run.run("deshaz", run.run(ASKED_COPY).session)
    assert report.execution == Failed(UNDONE, None, changed)
