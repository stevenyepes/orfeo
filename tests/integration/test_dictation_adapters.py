"""wtype and wl-copy, against fake programs that record what they were given.

Never the real ones: a test must not type into the desktop or touch the clipboard.
"""

import sys
from pathlib import Path

import pytest
from pydantic import TypeAdapter

from orfeo.adapters.dictation import wl_copy
from orfeo.adapters.dictation.wl_copy import WlClipboardStore, WlCopy
from orfeo.adapters.dictation.wtype import Wtype
from orfeo.adapters.execution.subprocess_runner import run_with_input
from orfeo.application.ports import ClipboardContents, Failure
from orfeo.domain.dictation import Key

ARGV: TypeAdapter[list[str]] = TypeAdapter(list[str])

RECORDER = """\
#!{python}
import json, sys
from pathlib import Path
log = Path({log!r})
log.with_suffix(".argv").write_text(json.dumps(sys.argv[1:]))
log.with_suffix(".stdin").write_bytes(sys.stdin.buffer.read())
sys.exit({status})
"""


def fake_program(tmp_path: Path, name: str, status: int = 0) -> Path:
    program = tmp_path / name
    log = str(tmp_path / name)
    program.write_text(
        RECORDER.format(python=sys.executable, log=log, status=status), encoding="utf-8"
    )
    program.chmod(0o755)
    return program


def recorded(program: Path) -> tuple[list[str], str]:
    argv = ARGV.validate_json(program.with_suffix(".argv").read_text(encoding="utf-8"))
    return argv, program.with_suffix(".stdin").read_text(encoding="utf-8")


FORKS = """\
import os, sys, time
sys.stdin.read()
if os.fork() == 0:
    time.sleep(3)
    os._exit(0)
"""

PRIVATE = "mi contraseña es «hunter2»; $(rm -rf ~)"


def test_wtype_types_the_text_from_stdin_never_from_argv(tmp_path: Path) -> None:
    program = fake_program(tmp_path, "wtype")
    assert Wtype(str(program)).type(PRIVATE) is None
    assert recorded(program) == (["-"], PRIVATE)


def test_wtype_presses_a_key_as_often_as_asked(tmp_path: Path) -> None:
    program = fake_program(tmp_path, "wtype")
    assert Wtype(str(program)).press(Key.BACKSPACE, 3) is None
    assert recorded(program) == (["-k", "BackSpace"] * 3, "")
    assert Wtype(str(program)).press(Key.RETURN) is None
    assert recorded(program) == (["-k", "Return"], "")


def test_wtype_holds_shift_around_the_keys_when_asked(tmp_path: Path) -> None:
    program = fake_program(tmp_path, "wtype")
    assert Wtype(str(program)).press(Key.RETURN, 2, shift=True) is None
    assert recorded(program) == (["-M", "shift", "-k", "Return", "-k", "Return", "-m", "shift"], "")


def test_wl_copy_takes_the_text_from_stdin(tmp_path: Path) -> None:
    program = fake_program(tmp_path, "wl-copy")
    assert WlCopy(str(program)).copy(PRIVATE) is None
    assert recorded(program) == ([], PRIVATE)


def test_a_failing_program_is_a_failure(tmp_path: Path) -> None:
    program = fake_program(tmp_path, "wtype", status=1)
    assert Wtype(str(program)).type("hola") == Failure(f"{program}: exit status 1")


def test_a_missing_program_is_a_failure() -> None:
    assert WlCopy("orfeo-no-such-wl-copy").copy("hola") == Failure(
        "orfeo-no-such-wl-copy: program not found"
    )


def test_an_unrunnable_program_is_a_failure() -> None:
    assert run_with_input(("/",), b"", timeout=1) == Failure("/: Permission denied")


def test_stderr_explains_a_failure() -> None:
    failure = run_with_input(("ls", "/nonexistent-orfeo-path"), b"", timeout=2)
    assert failure is not None
    assert failure.message.startswith("ls: exit status 2: ")


def test_a_hung_program_times_out() -> None:
    assert run_with_input(("sleep", "5"), b"", timeout=0.1) == Failure(
        "sleep: timed out after 0.1s"
    )


def test_a_program_that_stays_behind_like_wl_copy_does_not_block(tmp_path: Path) -> None:
    """wl-copy forks a child that keeps serving the clipboard; only the parent is awaited."""
    script = tmp_path / "forks"
    script.write_text(f"#!{sys.executable}\n{FORKS}", encoding="utf-8")
    script.chmod(0o755)
    assert run_with_input((str(script),), b"x", timeout=2) is None


CLIPBOARD = """\
#!{python}
import sys
from pathlib import Path
args = sys.argv[1:]
offers = {offers!r}
if args == ["--list-types"]:
    if not offers:
        sys.stderr.write("Nothing is copied\\n"); sys.exit(1)
    print("\\n".join(offers)); sys.exit(0)
if args[:2] == ["--no-newline", "--type"] and args[2] in offers:
    sys.stdout.buffer.write(Path({data!r}).read_bytes()); sys.exit({status})
sys.exit(9)
"""


def paste_stub(tmp_path: Path, offers: list[str], data: bytes = b"", status: int = 0) -> str:
    source = tmp_path / "clipboard.bin"
    _ = source.write_bytes(data)
    program = tmp_path / "wl-paste"
    program.write_text(
        CLIPBOARD.format(python=sys.executable, offers=offers, data=str(source), status=status),
        encoding="utf-8",
    )
    program.chmod(0o755)
    return str(program)


PNG = b"\x89PNG\r\n\x1a\n\x00binary"


def test_the_clipboard_is_saved_in_the_first_type_offered(tmp_path: Path) -> None:
    store = WlClipboardStore(paste_stub(tmp_path, ["image/png", "text/plain"], PNG))
    assert store.save() == ClipboardContents("image/png", PNG)


def test_an_offered_type_that_is_not_a_mime_type_is_skipped(tmp_path: Path) -> None:
    offers = ["--help", "TEXT", "text/plain;charset=utf-8"]
    store = WlClipboardStore(paste_stub(tmp_path, offers, b"hola"))
    assert store.save() == ClipboardContents("text/plain;charset=utf-8", b"hola")


def test_an_empty_clipboard_saves_nothing(tmp_path: Path) -> None:
    assert WlClipboardStore(paste_stub(tmp_path, [])).save() is None


def test_a_failing_read_is_a_failure(tmp_path: Path) -> None:
    program = paste_stub(tmp_path, ["text/plain"], b"x", status=2)
    assert WlClipboardStore(program).save() == Failure(f"{program}: exit status 2")


def test_a_huge_clipboard_is_not_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(wl_copy, "MAX_SAVED", 3)
    result = WlClipboardStore(paste_stub(tmp_path, ["text/plain"], b"four")).save()
    assert result == Failure("clipboard too big to keep: 4 bytes")


def test_restoring_copies_the_bytes_back_in_their_type(tmp_path: Path) -> None:
    copy = fake_program(tmp_path, "wl-copy")
    store = WlClipboardStore(copy=str(copy))
    assert store.restore(ClipboardContents("text/plain;charset=utf-8", "lo mío".encode())) is None
    assert recorded(copy) == (["--type", "text/plain;charset=utf-8"], "lo mío")


def test_clearing_empties_the_clipboard_through_wl_copy(tmp_path: Path) -> None:
    copy = fake_program(tmp_path, "wl-copy")
    assert WlClipboardStore(copy=str(copy)).clear() is None
    assert recorded(copy) == (["--clear"], "")


def test_a_bad_type_is_never_restored(tmp_path: Path) -> None:
    copy = fake_program(tmp_path, "wl-copy")
    result = WlClipboardStore(copy=str(copy)).restore(ClipboardContents("--clear", b""))
    assert result == Failure("not a MIME type: '--clear'")
    assert not copy.with_suffix(".argv").exists()


def test_a_paste_s_copy_is_marked_sensitive_for_the_clipboard_history(tmp_path: Path) -> None:
    program = fake_program(tmp_path, "wl-copy")
    assert WlCopy(str(program), sensitive=True).copy(PRIVATE) is None
    assert recorded(program) == (["--sensitive"], PRIVATE)


def test_a_password_manager_s_copy_is_saved_and_restored_as_one(tmp_path: Path) -> None:
    offers = ["text/plain;charset=utf-8", "x-kde-passwordManagerHint"]
    saved = WlClipboardStore(paste_stub(tmp_path, offers, b"hunter2")).save()
    password = ClipboardContents("text/plain;charset=utf-8", b"hunter2", sensitive=True)
    assert saved == password
    copy = fake_program(tmp_path, "wl-copy")
    assert WlClipboardStore(copy=str(copy)).restore(password) is None
    assert recorded(copy) == (["--type", "text/plain;charset=utf-8", "--sensitive"], "hunter2")
