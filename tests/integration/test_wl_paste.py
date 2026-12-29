"""`WlPasteText` against a stub program; never the real clipboard."""

import sys
from pathlib import Path

from orfeo.adapters.clipboard.wl_paste import WlPasteText
from orfeo.application.ports import Failure
from orfeo.domain.clipboard import CopiedText, Held

# Answers like wl-paste; any other argv exits 9, so an unexpected read fails the test.
STUB = """#!{python}
import sys
from pathlib import Path
args, offers = sys.argv[1:], {offers!r}
if args == ["--list-types"]:
    if not offers:
        sys.stderr.write("Nothing is copied\\n"); sys.exit(1)
    print("\\n".join(offers)); sys.exit(0)
if args[:2] == ["--no-newline", "--type"] and args[2] in offers:
    sys.stdout.buffer.write(Path({data!r}).read_bytes()); sys.exit({status})
sys.exit(9)
"""


def stub(tmp_path: Path, offers: list[str], data: bytes = b"", status: int = 0) -> str:
    source = tmp_path / "clipboard.bin"
    _ = source.write_bytes(data)
    program = tmp_path / "wl-paste"
    _ = program.write_text(
        STUB.format(python=sys.executable, offers=offers, data=str(source), status=status),
        encoding="utf-8",
    )
    program.chmod(0o755)
    return str(program)


def test_text_is_read_in_a_plain_text_type(tmp_path: Path) -> None:
    offers = ["text/html", "text/plain;charset=utf-8", "UTF8_STRING"]
    program = stub(tmp_path, offers, "¿hola?\n".encode())
    assert WlPasteText(program).read() == CopiedText("¿hola?\n")


def test_bytes_that_are_not_utf8_are_replaced(tmp_path: Path) -> None:
    assert WlPasteText(stub(tmp_path, ["text/plain"], b"a\xffb")).read() == CopiedText("a�b")


def test_an_empty_clipboard_is_empty(tmp_path: Path) -> None:
    assert WlPasteText(stub(tmp_path, [])).read() is Held.EMPTY


def test_an_image_is_not_read(tmp_path: Path) -> None:
    # The stub would exit 9 for any read: only the types are listed.
    assert WlPasteText(stub(tmp_path, ["image/png"], status=9)).read() is Held.IMAGE


def test_a_clipboard_emptied_before_the_read_is_empty(tmp_path: Path) -> None:
    assert WlPasteText(stub(tmp_path, ["text/plain"], status=1)).read() is Held.EMPTY


def test_another_error_is_a_failure(tmp_path: Path) -> None:
    program = stub(tmp_path, ["text/plain"], status=2)
    assert WlPasteText(program).read() == Failure(f"{program}: exit status 2")


def test_a_missing_program_is_a_failure(tmp_path: Path) -> None:
    missing = str(tmp_path / "nope")
    assert WlPasteText(missing).read() == Failure(f"{missing}: program not found")


# Like STUB, but answers only when asked for the primary selection (D-111).
PRIMARY_STUB = """#!{python}
import sys
args = sys.argv[1:]
if args == ["--primary", "--list-types"]:
    print("text/plain;charset=utf-8"); sys.exit(0)
if args == ["--primary", "--no-newline", "--type", "text/plain;charset=utf-8"]:
    sys.stdout.write("seleccionado"); sys.exit(0)
sys.exit(9)
"""


def test_the_primary_selection_is_read_when_asked_for(tmp_path: Path) -> None:
    program = tmp_path / "wl-paste"
    _ = program.write_text(PRIMARY_STUB.format(python=sys.executable), encoding="utf-8")
    program.chmod(0o755)
    assert WlPasteText(str(program), primary=True).read() == CopiedText("seleccionado")
    assert isinstance(WlPasteText(str(program)).read(), Failure)
