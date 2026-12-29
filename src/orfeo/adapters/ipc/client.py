"""A one-shot client of the daemon's socket, for the CLI (`orfeo profile`)."""

import json
import socket
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from orfeo.adapters.ipc.protocol import MAX_LINE, Json
from orfeo.application.ports import Failure

_ANSWER: TypeAdapter[dict[str, object]] = TypeAdapter(dict[str, object])


def ask(path: Path, request: dict[str, Json], timeout: float = 5.0) -> dict[str, object] | Failure:
    """Send one request and return the daemon's answer, or why there is none."""
    line = json.dumps(request).encode() + b"\n"
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            sock.connect(str(path))
            sock.sendall(line)
            answer = sock.makefile("rb").readline(MAX_LINE)
    except FileNotFoundError, ConnectionRefusedError:
        return Failure(f"the daemon is not running (no answer on {path})")
    except OSError as error:
        return Failure(f"cannot reach the daemon on {path}: {error.strerror or error}")
    try:
        return _ANSWER.validate_json(answer)
    except ValidationError:
        return Failure(
            "the daemon gave no answer" if not answer else "the daemon's answer is not JSON"
        )
