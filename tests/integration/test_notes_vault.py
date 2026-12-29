"""Notes in a markdown vault (D-200), in a temporary vault: never the user's own."""

import hashlib
import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml

from orfeo.adapters.notes.vault import MAX_NOTE_BYTES, MarkdownVault
from orfeo.application.ports import Failure, NoteStore, WrittenNote
from orfeo.domain.language import Language
from orfeo.domain.notes import NotesFound, NotesSettings, note_from

NOW = datetime(2026, 12, 3, 14, 5, tzinfo=UTC)


@pytest.fixture(autouse=True)
def no_process(monkeypatch: pytest.MonkeyPatch) -> None:
    """The vault is pushed by the user: writing a note never runs git, or anything."""

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("a process was started")

    for name in ("Popen", "run", "call", "check_call", "check_output"):
        monkeypatch.setattr(subprocess, name, refuse)
    for name in ("system", "posix_spawn", "posix_spawnp", "execv", "execvp", "fork"):
        monkeypatch.setattr(os, name, refuse)


@pytest.fixture
def vault(tmp_path: Path) -> Path:
    path = tmp_path / "vault"
    path.mkdir()
    return path


def store(vault: Path, **settings: str | tuple[str, ...]) -> MarkdownVault:
    return MarkdownVault(NotesSettings(vault=str(vault), **settings))  # pyright: ignore[reportArgumentType]


def written(vault: Path, text: str, when: datetime = NOW) -> WrittenNote:
    result = store(vault).write(note_from(text, when, Language.ES))
    assert isinstance(result, WrittenNote)
    return result


def frontmatter(path: Path) -> tuple[dict[str, object], str]:
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\n")
    head, body = text[4:].split("\n---\n", 1)
    loaded: object = yaml.safe_load(head)  # pyright: ignore[reportAny]
    assert isinstance(loaded, dict)
    return loaded, body  # pyright: ignore[reportUnknownVariableType]


def test_the_vault_satisfies_the_port(vault: Path) -> None:
    _: NoteStore = store(vault)


def test_a_note_is_an_okf_note_in_the_inbox_naming_no_path(vault: Path) -> None:
    note = written(vault, "Comprar leche: la deslactosada, no la entera.")
    assert note.path == "notes/inbox/comprar-leche-la-deslactosada-no-la-entera.md"
    path = vault / note.path
    assert note.digest == hashlib.sha256(path.read_bytes()).hexdigest()
    meta, body = frontmatter(path)
    assert meta == {
        "type": "Note",
        "title": "Comprar leche: la deslactosada, no la entera",
        "description": "Comprar leche: la deslactosada, no la entera.",
        "tags": ["voice"],
        "timestamp": "2026-12-03T14:05:00Z",
    }
    assert body == "\nComprar leche: la deslactosada, no la entera.\n"
    content = path.read_text(encoding="utf-8")
    assert str(vault) not in content
    assert "resource" not in content
    assert [p.relative_to(vault).as_posix() for p in vault.rglob("*")] == [
        "notes",
        "notes/inbox",
        "notes/inbox/comprar-leche-la-deslactosada-no-la-entera.md",
    ]


def test_a_title_yaml_would_misread_stays_text(vault: Path) -> None:
    note = written(vault, "yes: - [a] {b} # c")
    meta, _ = frontmatter(vault / note.path)
    assert meta["title"] == "Yes: - [a] {b} # c"


def test_a_note_never_replaces_another_of_the_same_name(vault: Path) -> None:
    first = written(vault, "pan")
    second = written(vault, "Pan.")
    third = written(vault, "pan")
    assert [first.path, second.path, third.path] == [
        "notes/inbox/pan.md",
        "notes/inbox/pan-2.md",
        "notes/inbox/pan-3.md",
    ]
    assert (vault / first.path).read_text(encoding="utf-8").endswith("\npan\n")


def test_a_link_in_the_notes_place_is_not_followed(vault: Path, tmp_path: Path) -> None:
    (vault / "notes" / "inbox").mkdir(parents=True)
    target = tmp_path / "elsewhere.md"
    (vault / "notes" / "inbox" / "pan.md").symlink_to(target)
    note = written(vault, "pan")
    assert note.path == "notes/inbox/pan-2.md"
    assert not target.exists()


def test_a_folder_that_leads_out_of_the_vault_is_refused(vault: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (vault / "notes").symlink_to(outside)
    result = store(vault).write(note_from("pan", NOW, Language.ES))
    assert result == Failure("notes.folder 'notes/inbox' leads out of the vault")
    assert list(outside.iterdir()) == []


def test_without_the_vault_nothing_is_written(tmp_path: Path) -> None:
    result = store(tmp_path / "missing").write(note_from("pan", NOW, Language.ES))
    assert isinstance(result, Failure)
    assert result.message.startswith("no notes vault")
    assert not (tmp_path / "missing").exists()


def test_a_failure_never_quotes_the_note(vault: Path) -> None:
    (vault / "notes").write_text("a file, not a folder", encoding="utf-8")
    result = store(vault).write(note_from("mi secreto", NOW, Language.ES))
    assert isinstance(result, Failure)
    assert "secreto" not in result.message


def test_undo_removes_the_note_only_while_unchanged(vault: Path) -> None:
    notes = store(vault)
    kept = written(vault, "uno")
    gone = written(vault, "dos")
    (vault / kept.path).write_text("editado", encoding="utf-8")
    assert notes.remove(kept) == Failure("the note was changed since, so it stays")
    assert (vault / kept.path).exists()
    assert notes.remove(gone) is None
    assert not (vault / gone.path).exists()
    assert notes.remove(gone) == Failure("the note is gone already")


@pytest.mark.parametrize(
    "path",
    [
        "notes/x.md",
        "notes/inbox/sub/x.md",
        "../vault/notes/inbox/x.md",
        "/etc/passwd",
        "notes/inbox/../x.md",
    ],
)
def test_undo_removes_nothing_but_a_note_in_the_inbox(vault: Path, path: str) -> None:
    (vault / "notes" / "inbox" / "sub").mkdir(parents=True)
    for where in ("notes/x.md", "notes/inbox/sub/x.md", "notes/inbox/x.md"):
        _ = (vault / where).write_text("x", encoding="utf-8")
    digest = hashlib.sha256(b"x").hexdigest()
    assert store(vault).remove(WrittenNote(path, digest)) == Failure("not a note Orfeo wrote")
    assert len(list(vault.rglob("x.md"))) == 3


def test_undo_does_not_follow_a_link(vault: Path, tmp_path: Path) -> None:
    (vault / "notes" / "inbox").mkdir(parents=True)
    target = tmp_path / "t.md"
    _ = target.write_bytes(b"t")
    (vault / "notes" / "inbox" / "t.md").symlink_to(target)
    written_note = WrittenNote("notes/inbox/t.md", hashlib.sha256(b"t").hexdigest())
    assert store(vault).remove(written_note) == Failure("not a note Orfeo wrote")
    assert target.exists()


def note_file(vault: Path, where: str, text: str) -> Path:
    path = vault / where
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_text(text, encoding="utf-8")
    return path


def okf(title: str, timestamp: str, body: str = "", tags: str = "[]") -> str:
    return f"---\ntype: Note\ntitle: {title}\ntags: {tags}\ntimestamp: {timestamp}\n---\n{body}\n"


def test_search_ranks_by_score_then_newest(vault: Path) -> None:
    _ = note_file(vault, "notes/inbox/old.md", okf("Lentejas", "2026-01-01T00:00:00Z"))
    _ = note_file(vault, "notes/new.md", okf("Lentejas", "2026-06-01T00:00:00Z"))
    _ = note_file(vault, "notes/body.md", okf("Cena", "2026-12-01T00:00:00Z", "con lentejas"))
    _ = note_file(vault, "notes/tag.md", okf("Cena", "2026-12-01", tags="[lentejas]"))
    _ = note_file(vault, "notes/none.md", okf("Perros", "2026-12-01T00:00:00Z"))
    _ = note_file(vault, "concepts/c.md", okf("Lentejas", "2026-12-01T00:00:00Z"))
    found = store(vault).search("¿qué apunté sobre las lentejas?", 3)
    assert isinstance(found, NotesFound)
    assert [(n.path, n.score) for n in found.notes] == [
        ("notes/new.md", 3),
        ("notes/inbox/old.md", 3),
        ("notes/tag.md", 2),
    ]
    assert (found.total, found.skipped) == (4, 0)
    assert found.notes[0].timestamp == datetime(2026, 6, 1, tzinfo=UTC)


def test_search_reads_the_folders_it_is_given(vault: Path) -> None:
    _ = note_file(vault, "notes/n.md", okf("Lentejas", "2026-01-01T00:00:00Z"))
    _ = note_file(vault, "concepts/c.md", okf("Lentejas", "2026-02-01T00:00:00Z"))
    found = store(vault, search=("concepts",)).search("lentejas", 5)
    assert isinstance(found, NotesFound)
    assert [n.path for n in found.notes] == ["concepts/c.md"]
    everywhere = store(vault, search=(".", "notes")).search("lentejas", 5)
    assert isinstance(everywhere, NotesFound)
    assert [n.path for n in everywhere.notes] == ["concepts/c.md", "notes/n.md"]


def test_a_file_without_frontmatter_is_titled_by_its_name(vault: Path) -> None:
    path = note_file(vault, "notes/receta-de-lentejas.md", "solo texto\n")
    os.utime(path, (0, 86400))
    found = store(vault).search("lentejas", 5)
    assert isinstance(found, NotesFound)
    assert found.notes[0].title == "receta de lentejas"
    assert found.notes[0].timestamp == datetime(1970, 1, 2, tzinfo=UTC)


def test_search_skips_and_counts_what_it_cannot_read(vault: Path, tmp_path: Path) -> None:
    _ = note_file(vault, "notes/good.md", okf("Lentejas", "2026-01-01T00:00:00Z"))
    _ = note_file(vault, "notes/big.md", okf("Lentejas", "x", "a" * MAX_NOTE_BYTES))
    _ = note_file(vault, "notes/broken.md", "---\ntitle: [lentejas\n---\n")
    _ = (vault / "notes" / "binary.md").write_bytes(b"\xff\xfe lentejas")
    locked = note_file(vault, "notes/locked.md", okf("Lentejas", "2026-01-01T00:00:00Z"))
    locked.chmod(0)
    outside = tmp_path / "outside.md"
    _ = outside.write_text(okf("Lentejas", "2026-01-01T00:00:00Z"), encoding="utf-8")
    (vault / "notes" / "link.md").symlink_to(outside)
    try:
        found = store(vault).search("lentejas", 5)
    finally:
        locked.chmod(0o600)
    assert isinstance(found, NotesFound)
    assert [n.path for n in found.notes] == ["notes/good.md"]
    assert found.skipped == (4 if os.geteuid() else 3)


def test_search_odd_frontmatter_values_are_tolerated(vault: Path) -> None:
    _ = note_file(
        vault,
        "notes/odd.md",
        "---\n- a list\n---\nlentejas\n",
    )
    naive_text = "---\ntitle: 5\ntimestamp: 2026-01-01 10:00:00\ntags: x\n---\nlentejas\n"
    _ = note_file(vault, "notes/naive.md", naive_text)
    _ = note_file(vault, "notes/bad.md", "---\ntimestamp: soon\n---\nlentejas\n")
    found = store(vault).search("lentejas", 5)
    assert isinstance(found, NotesFound)
    assert {n.path: n.title for n in found.notes} == {
        "notes/naive.md": "naive",
        "notes/odd.md": "odd",
        "notes/bad.md": "bad",
    }
    naive = next(n for n in found.notes if n.path == "notes/naive.md")
    assert naive.timestamp == datetime(2026, 1, 1, 10, tzinfo=UTC)


def test_search_without_the_vault_fails(tmp_path: Path) -> None:
    result = store(tmp_path / "missing").search("x", 3)
    assert isinstance(result, Failure)


def test_search_finds_a_note_it_wrote(vault: Path) -> None:
    _ = written(vault, "La receta de lentejas lleva comino", NOW - timedelta(days=1))
    found = store(vault).search("comino", 3)
    assert isinstance(found, NotesFound)
    assert [n.title for n in found.notes] == ["La receta de lentejas lleva comino"]
