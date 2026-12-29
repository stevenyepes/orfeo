"""The note metas carried out (D-200): what was dictated written into the vault, said
back, and deleted by "deshaz"; a search of the notes answered; both off without a vault."""

from dataclasses import replace

from orfeo.application.execute import Answered, Executor, Failed, Handled
from orfeo.application.ports import Failure, WrittenNote
from orfeo.domain.catalog import Match
from orfeo.domain.intent import Intent, Meta, MetaKind, Risk
from orfeo.domain.language import Language
from orfeo.domain.notes import (
    NOTE_LIMIT,
    QUERY_LIMIT,
    FoundNote,
    NotesFound,
    found_text,
)
from orfeo.domain.session import Noted
from orfeo.domain.slots import TextSlot
from tests.fakes import START, ManualClock, ScriptedNoteStore, ScriptedNotifier
from tests.unit.application.test_execute import executor, heard, meta

TEMPLATES = {Language.ES: ("x",), Language.EN: ("x",)}
NOTE = Intent(
    id="note_add",
    risk=Risk.YELLOW,
    action=Meta(MetaKind.NOTE_ADD),
    slots={"text": TextSlot(name="text", max_length=NOTE_LIMIT)},
    templates=TEMPLATES,
)
SEARCH = Intent(
    id="note_search",
    risk=Risk.GREEN,
    action=Meta(MetaKind.NOTE_SEARCH),
    slots={"query": TextSlot(name="query", max_length=QUERY_LIMIT)},
    templates=TEMPLATES,
)
UNDO = meta(MetaKind.UNDO)
WRITTEN = WrittenNote("notes/inbox/el-router-se-reinicia-los-martes.md", "ab" * 32)
APUNTA = "apunta que el router se reinicia los martes"
TABLE: dict[str, Match] = {
    APUNTA: heard(NOTE, text="el router se reinicia los martes"),
    "apunta lo seleccionado": heard(NOTE, text="lo seleccionado"),
    "qué apunté sobre el router": heard(SEARCH, query="el router"),
    "deshaz": heard(UNDO),
}


def noting(
    store: ScriptedNoteStore | None, *toasts: Failure | None
) -> tuple[Executor, ScriptedNotifier]:
    notifier = ScriptedNotifier(*toasts)
    built = executor(TABLE, notifier=notifier)
    return replace(
        built, clock=ManualClock(), confirms=True, notes=store, note_tags=("voice", "orfeo")
    ), notifier


def test_a_note_is_written_as_dictated_and_said_back_in_one_toast() -> None:
    store = ScriptedNoteStore(writes=[WRITTEN])
    orfeo, notifier = noting(store, None)
    report = orfeo.run(APUNTA)
    done = report.execution
    assert isinstance(done, Handled)
    assert (done.said, done.kept) == (
        "Apuntado: «El router se reinicia los martes».",
        Noted(WRITTEN.path, WRITTEN.digest),
    )
    # Yellow, but toasted once, in its own words, not "Ran note_add".
    assert notifier.calls == [("Orfeo", "Apuntado: «El router se reinicia los martes».")]
    [note] = store.written
    assert (note.body, note.tags, note.timestamp, note.language) == (
        "el router se reinicia los martes",
        ("voice", "orfeo"),
        START,
        Language.ES,
    )
    assert done.detail == "wrote a note in the vault"
    assert report.session.kept == Noted(WRITTEN.path, WRITTEN.digest)


def test_what_only_points_is_refused_saying_why_and_nothing_is_written() -> None:
    orfeo, _ = noting(ScriptedNoteStore())
    done = orfeo.run("apunta lo seleccionado").execution
    assert isinstance(done, Failed)
    assert done.failure == Failure("Dime qué apuntar: no apunto lo que hay en pantalla.")


def test_a_vault_that_cannot_be_written_is_told() -> None:
    orfeo, _ = noting(ScriptedNoteStore(writes=[Failure("cannot write notes/inbox: read-only")]))
    report = orfeo.run(APUNTA)
    assert isinstance(report.execution, Failed)
    assert report.execution.failure == Failure("cannot write notes/inbox: read-only")
    assert report.session.kept is None


def test_without_a_vault_both_say_how_to_turn_notes_on() -> None:
    orfeo, _ = noting(None)
    for said in (APUNTA, "qué apunté sobre el router"):
        done = orfeo.run(said).execution
        assert isinstance(done, Failed)
        assert done.failure == Failure("notes are off: set [notes] vault in config.toml")


def test_undo_deletes_the_note_just_written() -> None:
    store = ScriptedNoteStore(writes=[WRITTEN], removes=[None])
    orfeo, notifier = noting(store, None, None)
    undone = orfeo.run("deshaz", orfeo.run(APUNTA).session)
    done = undone.execution
    assert isinstance(done, Handled)
    assert done.detail == "undo of note_add: deleted the note"
    assert store.removed == [WRITTEN]
    assert notifier.calls[-1] == ("Orfeo", "Deshecho: note_add")
    assert undone.session.kept is None


def test_undo_of_a_note_changed_since_fails_saying_why() -> None:
    changed = Failure("notes/inbox/el-router-se-reinicia-los-martes.md changed since; kept")
    store = ScriptedNoteStore(writes=[WRITTEN], removes=[changed])
    orfeo, _ = noting(store, None)
    undone = orfeo.run("deshaz", orfeo.run(APUNTA).session)
    assert isinstance(undone.execution, Failed)
    assert undone.execution.failure == changed


def test_a_search_answers_from_the_notes_found() -> None:
    found = NotesFound(
        (
            FoundNote(
                title="Router",
                description="El router se reinicia los martes.",
                path="notes/inbox/router.md",
                score=3,
            ),
            FoundNote(
                title="Wifi", description="La clave del wifi.", path="notes/wifi.md", score=1
            ),
        ),
        total=2,
    )
    store = ScriptedNoteStore(searches=[found])
    orfeo, notifier = noting(store, None)
    done = orfeo.run("qué apunté sobre el router").execution
    assert isinstance(done, Answered)
    answer = found_text(found, "el router", Language.ES)
    assert (done.question, done.answer) == ("qué apunté sobre el router", answer)
    assert store.searched == [("el router", 3)]
    assert notifier.calls == [("qué apunté sobre el router", answer)]


def test_a_search_the_vault_fails_is_told() -> None:
    orfeo, _ = noting(ScriptedNoteStore(searches=[Failure("cannot read notes: gone")]))
    done = orfeo.run("qué apunté sobre el router").execution
    assert isinstance(done, Failed)
    assert done.failure == Failure("cannot read notes: gone")
