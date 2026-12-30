"""What the real daemon reaches outside itself, faked for the end-to-end tests: an Ollama
server on 127.0.0.1 that answers only what it was set up for, and a directory of
programs put first and alone on the daemon's PATH, which record what they were given.
Nothing here touches the user's keyring, desktop notifications or models."""

import json
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import override

from pydantic import TypeAdapter

from orfeo.application.chain import PRIMING

type Body = dict[str, object]
type Chat = Callable[[Body], Body | None]
"""A structured `/api/chat` answered: the JSON the model writes, or None to refuse it."""

BODY: TypeAdapter[Body] = TypeAdapter(dict[str, object])
CALLS: TypeAdapter[list[dict[str, object]]] = TypeAdapter(list[dict[str, object]])

MODELS = ("qwen3:4b", "gemma4", "qwen3:1.7b")


@dataclass(slots=True)
class Asked:
    method: str
    path: str
    body: Body
    authorization: str | None


@dataclass(slots=True)
class FakeOllama:
    """`/api/tags`, `/api/ps`, a warm-up (`/api/chat` with no message, or the model
    supervisor's `/api/generate` with no prompt), a chat that only primes (D-259) and, when `chat`
    is set, a structured chat; anything else is answered 404 or 500 and kept in
    `unexpected`, which the harness asserts empty when the test ends."""

    models: tuple[str, ...] = MODELS
    chat: Chat | None = None
    asked: list[Asked] = field(default_factory=list[Asked])
    unexpected: list[str] = field(default_factory=list[str])
    _server: ThreadingHTTPServer | None = None
    _thread: threading.Thread | None = None

    @property
    def url(self) -> str:
        assert self._server is not None
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def start(self) -> None:
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                fake.answer(self)

            def do_POST(self) -> None:
                fake.answer(self)

            @override
            def log_message(self, format: str, *args: object) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def chats(self) -> list[Asked]:
        """The structured chats asked, warm-ups and priming left out."""
        return [
            a
            for a in self.asked
            if a.path == "/api/chat" and a.body.get("messages") and not _primes(a.body)
        ]

    def answer(self, request: BaseHTTPRequestHandler) -> None:
        length = int(request.headers.get("content-length") or 0)
        raw = request.rfile.read(length) if length else b""
        body = BODY.validate_json(raw) if raw else {}
        self.asked.append(
            Asked(request.command, request.path, body, request.headers.get("authorization"))
        )
        match request.command, request.path:
            case "GET", "/api/tags":
                _reply(request, 200, {"models": [{"name": name} for name in self.models]})
            case "GET", "/api/ps":
                _reply(request, 200, {"models": []})
            case "POST", "/api/generate" if set(body) <= {"model", "keep_alive"}:
                _reply(request, 200, {"model": body.get("model"), "done": True})
            case "POST", "/api/chat" if not body.get("messages"):
                _reply(request, 200, {"model": body.get("model"), "done": True, "message": {}})
            case "POST", "/api/chat" if _primes(body):
                message = {"role": "assistant", "content": "{}"}
                _reply(request, 200, {"model": body.get("model"), "done": True, "message": message})
            case "POST", "/api/chat" if self.chat is not None:
                written = self.chat(body)
                if written is None:
                    self.unexpected.append(f"a chat the test refused: {raw[:300]!r}")
                    _reply(request, 500, {"error": "refused by the test"})
                else:
                    message = {"role": "assistant", "content": json.dumps(written)}
                    _reply(
                        request, 200, {"model": body.get("model"), "done": True, "message": message}
                    )
            case method, path:
                self.unexpected.append(f"{method} {path} {raw[:300]!r}")
                _reply(request, 404 if path != "/api/chat" else 500, {"error": "unexpected"})


def _primes(body: Body) -> bool:
    messages = CALLS.validate_python(body.get("messages") or [])
    return bool(messages) and messages[-1].get("content") == PRIMING


def _reply(request: BaseHTTPRequestHandler, status: int, body: Body) -> None:
    data = json.dumps(body).encode()
    request.send_response(status)
    request.send_header("content-type", "application/json")
    request.send_header("content-length", str(len(data)))
    request.end_headers()
    request.wfile.write(data)


_KEYRING_TOOL = """\
import json, pathlib, sys
calls = pathlib.Path({calls!r})
keyring = pathlib.Path({keyring!r})
argv = sys.argv[1:]
with calls.open("a", encoding="utf-8") as out:
    out.write(json.dumps({{"program": "secret-tool", "argv": argv}}) + "\\n")
kept = json.loads(keyring.read_text(encoding="utf-8")) if keyring.exists() else []
if argv[:1] == ["store"] and len(argv) >= 2 and argv[1].startswith("--label="):
    kept = [one for one in kept if one["attributes"] != argv[2:]]
    kept.append({{"label": argv[1], "attributes": argv[2:], "secret": sys.stdin.read()}})
    keyring.write_text(json.dumps(kept), encoding="utf-8")
    sys.exit(0)
if argv[:1] == ["lookup"]:
    for one in kept:
        if one["attributes"] == argv[1:]:
            sys.stdout.write(one["secret"])
            sys.exit(0)
    sys.exit(1)
sys.exit(2)
"""

_RECORDER = """\
import json, pathlib, sys
with pathlib.Path({calls!r}).open("a", encoding="utf-8") as out:
    out.write(json.dumps({{"program": {program!r}, "argv": sys.argv[1:]}}) + "\\n")
"""


_HYPRCTL = """\
import json, pathlib, sys
with pathlib.Path({calls!r}).open("a", encoding="utf-8") as out:
    out.write(json.dumps({{"program": "hyprctl", "argv": sys.argv[1:]}}) + "\\n")
if sorted(sys.argv[1:]) == ["-j", "activewindow"]:
    sys.stdout.write({window!r})
    sys.exit(0)
sys.stderr.write("fake hyprctl: not set up for " + " ".join(sys.argv[1:]) + "\\n")
sys.exit(1)
"""


_WTYPE = """\
import json, pathlib, sys
argv = sys.argv[1:]
with pathlib.Path({calls!r}).open("a", encoding="utf-8") as out:
    out.write(json.dumps({{"program": "wtype", "argv": argv}}) + "\\n")
keys = [argv[i + 1] for i, arg in enumerate(argv) if arg == "-k"]
typed = [{{"key": key}} for key in keys] if keys else [{{"type": sys.stdin.read()}}]
with pathlib.Path({keys!r}).open("a", encoding="utf-8") as out:
    for one in typed:
        out.write(json.dumps(one, ensure_ascii=False) + "\\n")
"""


@dataclass(frozen=True, slots=True)
class Programs:
    """The daemon's whole PATH: `secret-tool` over a keyring kept in a file of its own,
    `notify-send` recorded, and `python3` for the demo plugin's handler; given a
    window, `hyprctl` too, answering `activewindow -j` with it and failing on anything
    else; given a fixture's keys file, `wtype`, writing each keystroke there (D-226).
    Any other program is not found, so nothing the daemon runs reaches the desktop."""

    bin: Path
    calls: Path
    keyring: Path

    @classmethod
    def made(
        cls, directory: Path, window: Body | None = None, keys: Path | None = None
    ) -> Programs:
        programs = cls(directory / "bin", directory / "calls.jsonl", directory / "keyring.json")
        programs.bin.mkdir(parents=True)
        shebang = f"#!{sys.executable}\n"
        sources = {
            "secret-tool": _KEYRING_TOOL.format(
                calls=str(programs.calls), keyring=str(programs.keyring)
            ),
            "notify-send": _RECORDER.format(calls=str(programs.calls), program="notify-send"),
        }
        if window is not None:
            sources["hyprctl"] = _HYPRCTL.format(
                calls=str(programs.calls), window=json.dumps(window)
            )
        if keys is not None:
            sources["wtype"] = _WTYPE.format(calls=str(programs.calls), keys=str(keys))
        for name, source in sources.items():
            path = programs.bin / name
            _ = path.write_text(shebang + source, encoding="utf-8")
            path.chmod(0o755)
        (programs.bin / "python3").symlink_to(sys.executable)
        return programs

    def called(self, program: str) -> list[list[str]]:
        if not self.calls.exists():
            return []
        lines = self.calls.read_text(encoding="utf-8").splitlines()
        found = CALLS.validate_json("[" + ",".join(lines) + "]")
        return [[str(arg) for arg in _args(one)] for one in found if one["program"] == program]

    def kept(self) -> list[dict[str, object]]:
        if not self.keyring.exists():
            return []
        return CALLS.validate_json(self.keyring.read_text(encoding="utf-8"))


def _args(call: dict[str, object]) -> list[object]:
    argv = call["argv"]
    assert isinstance(argv, list)
    return list(argv)  # pyright: ignore[reportUnknownArgumentType]
