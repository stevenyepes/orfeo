import subprocess
import tempfile
from collections.abc import Sequence
from typing import IO

from orfeo.application.ports import Failure


def _read(file: IO[bytes]) -> str:
    _ = file.seek(0)
    return file.read().decode(errors="replace")


def run_captured(argv: Sequence[str], timeout: float) -> str | Failure:
    """`run_captured_bytes`, with stdout decoded as text."""
    output = run_captured_bytes(argv, timeout)
    return output if isinstance(output, Failure) else output.decode(errors="replace")


def run_captured_bytes(argv: Sequence[str], timeout: float) -> bytes | Failure:
    """Run argv as a child process (no shell, no stdin); return its stdout or why it failed.

    Output goes to temporary files, not pipes (D-044): a program that launches an app
    (`gtk-launch`) exits at once, but the app inherits its stdout and stderr, and reading
    a pipe to EOF would wait for the app to exit. Only the direct child is waited for,
    and a new session detaches whatever it launches from Orfeo's.
    """
    program = argv[0]
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        try:
            # argv is a fixed program plus data; never a shell (AGENTS.md §2).
            child = subprocess.Popen(  # noqa: S603
                list(argv),
                stdin=subprocess.DEVNULL,
                stdout=stdout,
                stderr=stderr,
                start_new_session=True,
            )
        except FileNotFoundError:
            return Failure(f"{program}: program not found")
        except OSError as error:
            return Failure(f"{program}: {error.strerror or error}")
        try:
            returncode = child.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            child.kill()
            _ = child.wait()
            return Failure(f"{program}: timed out after {timeout:g}s")
        if returncode != 0:
            detail = _read(stderr).strip()
            suffix = f": {detail}" if detail else ""
            return Failure(f"{program}: exit status {returncode}{suffix}")
        _ = stdout.seek(0)
        return stdout.read()


class SubprocessRunner:
    """Runs an argv as a child process: no shell, no stdin, output captured."""

    def __init__(self, timeout: float = 5.0) -> None:
        self._timeout: float = timeout

    def run(self, argv: Sequence[str]) -> Failure | None:
        result = run_captured(argv, self._timeout)
        return result if isinstance(result, Failure) else None


def run_with_input(argv: Sequence[str], data: bytes, timeout: float) -> Failure | None:
    """Run argv with `data` on its stdin (no shell); return why it failed, or None.

    For what must not be visible in argv, which every process can read in /proc.
    Output goes to files, not pipes, for the reason `run_captured` gives: `wl-copy`
    leaves a child behind to serve the clipboard.
    """
    program = argv[0]
    with tempfile.TemporaryFile() as stderr:
        try:
            child = subprocess.Popen(  # noqa: S603 - a fixed program; data goes on stdin
                list(argv),
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=stderr,
                start_new_session=True,
            )
        except FileNotFoundError:
            return Failure(f"{program}: program not found")
        except OSError as error:
            return Failure(f"{program}: {error.strerror or error}")
        try:
            _ = child.communicate(data, timeout=timeout)
        except subprocess.TimeoutExpired:
            child.kill()
            _ = child.wait()
            return Failure(f"{program}: timed out after {timeout:g}s")
        if child.returncode != 0:
            detail = _read(stderr).strip()
            suffix = f": {detail}" if detail else ""
            return Failure(f"{program}: exit status {child.returncode}{suffix}")
        return None
