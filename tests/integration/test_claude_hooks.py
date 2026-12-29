"""Claude Code's hooks in a voice session (D-137): `orfeo hook permission-request` and
`orfeo hook stop`, their JSON read and written, and the daemon asked over a real Unix socket."""

import json
import os
import socket
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field

import pytest
from typer.testing import CliRunner

from orfeo.adapters.agents.hooks import (
    TOOL_WAIT,
    TURN_WAIT,
    in_session,
    permission_request,
    stop,
    tool_request,
    turn_request,
)
from orfeo.adapters.ipc.protocol import (
    MAX_LINE,
    Json,
    ToolRequest,
    TurnAnsweredRequest,
    parse_request,
)
from orfeo.adapters.ipc.server import socket_path
from orfeo.application.ports import Failure
from orfeo.entrypoints import cli

SESSION = "3f2a9c1e-77d0-4b8e-9a51-0c6f2d9e8b14"
CALL = "toolu_01ABC"


def pre(tool: str, tool_input: dict[str, Json], **extra: Json) -> bytes:
    """A PermissionRequest input as Claude Code 2.1.331 writes it: no call id."""
    hook: dict[str, Json] = {
        "session_id": SESSION,
        "transcript_path": f"/home/user/.claude/projects/-home-user-logs/{SESSION}.jsonl",
        "cwd": "/home/user/logs",
        "permission_mode": "default",
        "hook_event_name": "PermissionRequest",
        "tool_name": tool,
        "tool_input": tool_input,
        "permission_suggestions": [],
    }
    hook.update(extra)
    return json.dumps(hook).encode()


def stopped(message: str | None, event: str = "Stop") -> bytes:
    hook: dict[str, Json] = {
        "session_id": SESSION,
        "transcript_path": f"/home/user/.claude/projects/-home-user-logs/{SESSION}.jsonl",
        "cwd": "/home/user/logs",
        "hook_event_name": event,
        "stop_hook_active": False,
        "background_tasks": [],
    }
    if message is not None:
        hook["last_assistant_message"] = message
    return json.dumps(hook).encode()


@dataclass
class FakeAsk:
    """Answers the one request it expects, once; anything else fails the test."""

    expected: dict[str, Json] | None = None
    answer: dict[str, object] | Failure = field(default_factory=dict)
    timeouts: list[float] = field(default_factory=list)

    def __call__(self, request: dict[str, Json], timeout: float) -> dict[str, object] | Failure:
        assert self.expected is not None, f"unexpected request: {request}"
        assert request == self.expected
        assert not self.timeouts, "asked twice"
        self.timeouts.append(timeout)
        return self.answer


def decided(output: str) -> tuple[str, str]:
    """The behavior and the message Claude reads, from exactly the shape Claude Code
    reads: a message only with a deny."""
    parsed: dict[str, dict[str, object]] = json.loads(output)  # pyright: ignore[reportAny]
    assert list(parsed) == ["hookSpecificOutput"]
    specific = parsed["hookSpecificOutput"]
    assert set(specific) == {"hookEventName", "decision"}
    assert specific["hookEventName"] == "PermissionRequest"
    chosen: dict[str, str] = specific["decision"]  # pyright: ignore[reportAssignmentType]
    if chosen == {"behavior": "allow"}:
        return "allow", ""
    assert set(chosen) == {"behavior", "message"}
    assert chosen["behavior"] == "deny"
    return "deny", chosen["message"]


def asked(stdin: bytes, ask: FakeAsk) -> str:
    return permission_request(stdin, ask, lambda: CALL)


def tool(name: str, detail: str) -> dict[str, Json]:
    return {"cmd": "tool", "session": SESSION, "call": CALL, "tool": name, "detail": detail}


# --- the request the daemon is sent --------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "tool_input", "detail"),
    [
        (
            "Bash",
            {"command": "journalctl -p err -b", "description": "errors"},
            "journalctl -p err -b",
        ),
        ("Edit", {"file_path": "/etc/hosts", "old_string": "a", "new_string": "b"}, "/etc/hosts"),
        ("MultiEdit", {"file_path": "/srv/a.py", "edits": []}, "/srv/a.py"),
        (
            "Write",
            {"file_path": "/home/user/new.txt", "content": "secret stuff"},
            "/home/user/new.txt",
        ),
        ("Read", {"file_path": "/var/log/pacman.log", "limit": 50}, "/var/log/pacman.log"),
        ("NotebookEdit", {"notebook_path": "/w/n.ipynb", "new_source": "x"}, "/w/n.ipynb"),
        ("Grep", {"pattern": "error", "path": "/var/log"}, "error in /var/log"),
        ("Glob", {"pattern": "**/*.conf"}, "**/*.conf"),
        ("mcp__fs__delete", {"path": "/x", "recursive": True}, '{"path":"/x","recursive":true}'),
        ("Edit", {"path": "/no/file_path"}, '{"path":"/no/file_path"}'),
        ("WebFetch", {"url": "https://ejemplo.es/ñ"}, '{"url":"https://ejemplo.es/ñ"}'),
    ],
)
def test_the_detail_is_what_the_user_is_shown(
    name: str, tool_input: dict[str, Json], detail: str
) -> None:
    request = tool_request(pre(name, tool_input), CALL)
    assert request == tool(name, detail)
    assert isinstance(parse_request(json.dumps(request).encode()), ToolRequest)


def test_a_long_detail_is_clipped_to_a_line_the_daemon_reads() -> None:
    wide = "😀" * 20_000
    request = tool_request(pre("mcp__x__y", {"text": wide}), CALL)
    assert not isinstance(request, Failure)
    detail = request["detail"]
    assert isinstance(detail, str)
    assert detail.endswith("…")
    line = json.dumps(request).encode() + b"\n"
    assert len(line) <= MAX_LINE
    assert isinstance(parse_request(line), ToolRequest)


def test_a_long_command_is_denied_never_clipped() -> None:
    # Clipped, "confirmo" would allow the part the user never saw.
    command = "cat x" + " " * 20_000 + "; rm -rf ~"
    output = asked(pre("Bash", {"command": command}), FakeAsk())
    decision, reason = decided(output)
    assert decision == "deny"
    assert "too long" in reason


def test_a_command_that_fits_by_characters_but_not_on_the_line_is_denied() -> None:
    output = asked(pre("Bash", {"command": "echo " + "😀" * 10_000}), FakeAsk())
    assert decided(output)[0] == "deny"


def test_a_bash_call_without_a_command_is_denied() -> None:
    output = asked(pre("Bash", {"cmd": "ls"}), FakeAsk())
    assert decided(output) == ("deny", "Orfeo denied this call: a Bash call without a command")


@pytest.mark.parametrize(
    "stdin",
    [
        b"",
        b"not json",
        b"[]",
        pre("Bash", {"command": "ls"}, hook_event_name="PostToolUse"),
        pre("Bash", {"command": "ls"}, session_id=""),
        pre("Bash", {"command": "ls"}, session_id="s" * 129),
        pre("Bash", {"command": "ls"}, tool_name=7),
        pre("", {"command": "ls"}),
        pre("Bash", {"command": "ls"}, hook_event_name="PreToolUse"),
        json.dumps({"session_id": SESSION, "hook_event_name": "PermissionRequest"}).encode(),
    ],
)
def test_input_that_is_not_a_tool_call_is_denied_without_asking(stdin: bytes) -> None:
    decision, reason = decided(asked(stdin, FakeAsk()))
    assert decision == "deny"
    assert reason == "Orfeo denied this call: the hook's input is not a PermissionRequest"


# --- the daemon's answer ---------------------------------------------------------------------


def test_an_allowed_call_is_allowed_after_waiting_past_every_sessions_window() -> None:
    ask = FakeAsk(tool("Bash", "ls"), {"ok": True, "allowed": True})
    assert decided(asked(pre("Bash", {"command": "ls"}), ask)) == ("allow", "")
    assert ask.timeouts == [TOOL_WAIT]
    assert TOOL_WAIT == 90


def test_a_denied_call_carries_the_daemons_reason() -> None:
    ask = FakeAsk(tool("Bash", "rm x"), {"ok": True, "allowed": False, "reason": "no confirmo"})
    assert decided(asked(pre("Bash", {"command": "rm x"}), ask)) == (
        "deny",
        "Orfeo denied this call: no confirmo",
    )


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (Failure("the daemon is not running"), "could not be asked"),
        ({"ok": False, "error": "not in a session"}, "refused this call: not in a session"),
        ({"ok": False}, "an answer Orfeo cannot read"),
        ({"ok": False, "allowed": True, "error": "busy"}, "refused this call: busy"),
        ({"ok": True}, "unreadable"),
        ({"ok": True, "allowed": "true"}, "unreadable"),
        ({"ok": True, "allowed": 1}, "unreadable"),
        ({"ok": "true", "allowed": True}, "an answer Orfeo cannot read"),
        ({"allowed": True}, "an answer Orfeo cannot read"),
    ],
)
def test_anything_but_a_clear_allow_denies(
    answer: dict[str, object] | Failure, reason: str
) -> None:
    ask = FakeAsk(tool("Write", "/home/user/a"), answer)
    decision, told = decided(asked(pre("Write", {"file_path": "/home/user/a"}), ask))
    assert decision == "deny"
    assert reason in told


# --- the Stop hook -------------------------------------------------------------------------


def test_the_turns_answer_is_sent_quickly() -> None:
    expected: dict[str, Json] = {"cmd": "turn_answered", "session": SESSION, "answer": "Hecho."}
    ask = FakeAsk(expected, {"ok": True})
    assert stop(stopped("Hecho."), ask) is None
    assert ask.timeouts == [TURN_WAIT]
    assert isinstance(parse_request(json.dumps(expected).encode()), TurnAnsweredRequest)


def test_a_turn_without_text_ends_with_an_empty_answer() -> None:
    assert turn_request(stopped(None)) == {"cmd": "turn_answered", "session": SESSION, "answer": ""}


def test_a_long_answer_is_clipped_to_a_line_the_daemon_reads() -> None:
    request = turn_request(stopped("ñ" * 100_000))
    line = json.dumps(request).encode() + b"\n"
    assert len(line) <= MAX_LINE
    assert isinstance(parse_request(line), TurnAnsweredRequest)


@pytest.mark.parametrize("stdin", [b"", b"{", stopped("x", event="SubagentStop")])
def test_a_stop_that_is_not_the_turns_sends_nothing(stdin: bytes) -> None:
    assert stop(stdin, FakeAsk()) == Failure("the hook's input is not a Stop event")


@pytest.mark.parametrize(
    ("answer", "told"),
    [
        (Failure("the daemon is not running"), "the daemon is not running"),
        ({"ok": False, "error": "no session"}, "the daemon refused the answer: no session"),
    ],
)
def test_a_stop_the_daemon_does_not_take_is_a_failure(
    answer: dict[str, object] | Failure, told: str
) -> None:
    ask = FakeAsk({"cmd": "turn_answered", "session": SESSION, "answer": "x"}, answer)
    assert stop(stopped("x"), ask) == Failure(told)


@pytest.mark.parametrize(
    ("value", "inside"), [("1", True), ("0", False), ("", False), ("yes", False)]
)
def test_only_orfeos_pane_is_in_a_session(value: str, *, inside: bool) -> None:
    assert in_session({"ORFEO_SESSION": value}) is inside
    assert not in_session({})


# --- the commands, against a daemon on a real socket -----------------------------------------


@dataclass
class Daemon:
    """One connection on the daemon's socket: the line it was sent, the reply scripted."""

    reply: bytes
    heard: list[bytes] = field(default_factory=list)


@pytest.fixture
def daemon() -> Iterator[Daemon]:
    path = socket_path(os.environ)
    path.parent.mkdir(mode=0o700, exist_ok=True)
    fake = Daemon(reply=b"")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
        server.bind(str(path))
        server.listen(1)
        server.settimeout(10)

        def serve() -> None:
            connection = server.accept()[0]
            with connection:
                fake.heard.append(connection.makefile("rb").readline())
                connection.sendall(fake.reply)

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        yield fake
        thread.join(timeout=10)


def run(command: str, stdin: bytes, *, session: str | None = "1") -> tuple[int, str, str]:
    result = CliRunner().invoke(
        cli.app, ["hook", command], input=stdin, env={"ORFEO_SESSION": session}
    )
    return result.exit_code, result.stdout, result.stderr


def test_permission_request_asks_the_daemon_and_prints_its_decision(daemon: Daemon) -> None:
    daemon.reply = b'{"ok": true, "allowed": true}\n'
    status, out, err = run("permission-request", pre("Bash", {"command": "uname -r"}))
    assert (status, err) == (0, "")
    assert decided(out) == ("allow", "")
    (heard,) = [json.loads(line) for line in daemon.heard]  # pyright: ignore[reportAny]
    assert isinstance(heard, dict)
    call = heard.pop("call")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    assert isinstance(call, str)
    assert len(call) == 32
    assert int(call, 16) >= 0
    assert heard == {k: v for k, v in tool("Bash", "uname -r").items() if k != "call"}


def test_permission_request_denies_a_reply_that_is_not_json(daemon: Daemon) -> None:
    daemon.reply = b"garbage\n"
    status, out, _ = run("permission-request", pre("Bash", {"command": "uname -r"}))
    assert status == 0
    assert decided(out) == (
        "deny",
        "Orfeo could not be asked, so it is denied: the daemon's answer is not JSON",
    )


def test_permission_request_denies_when_no_daemon_runs() -> None:
    status, out, _ = run("permission-request", pre("Bash", {"command": "uname -r"}))
    assert status == 0
    decision, reason = decided(out)
    assert decision == "deny"
    assert "the daemon is not running" in reason


def test_permission_request_denies_without_a_runtime_dir(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("XDG_RUNTIME_DIR")
    status, out, _ = run("permission-request", pre("Bash", {"command": "uname -r"}))
    assert status == 0
    assert decided(out) == (
        "deny",
        "Orfeo could not be asked, so it is denied: no daemon socket: XDG_RUNTIME_DIR is not set",
    )


@pytest.mark.parametrize("command", ["permission-request", "stop"])
@pytest.mark.parametrize("session", [None, "0"])
def test_outside_orfeos_session_a_hook_does_nothing(command: str, session: str | None) -> None:
    # No daemon fixture: a hook that tried the socket would print a denial or a failure.
    assert run(command, b"not even json", session=session) == (0, "", "")


def test_stop_gives_the_daemon_the_answer(daemon: Daemon) -> None:
    daemon.reply = b'{"ok": true}\n'
    assert run("stop", stopped("El kernel es 6.18.")) == (0, "", "")
    assert [json.loads(line) for line in daemon.heard] == [
        {"cmd": "turn_answered", "session": SESSION, "answer": "El kernel es 6.18."}
    ]


def test_stop_exits_zero_when_no_daemon_runs() -> None:
    status, out, err = run("stop", stopped("x"))
    assert (status, out) == (0, "")
    assert err.startswith("orfeo hook stop: the daemon is not running")


def test_stop_exits_zero_on_input_it_cannot_read() -> None:
    status, out, err = run("stop", b"{")
    assert (status, out) == (0, "")
    assert err == "orfeo hook stop: the hook's input is not a Stop event\n"


# --- the agent's questions (D-168) -----------------------------------------------------

QUESTIONS: dict[str, Json] = {
    "questions": [
        {
            "question": "How should it switch?",
            "header": "Switch how",
            "multiSelect": False,
            "options": [
                {"label": "Restart, resume", "description": "Stop and start again."},
                {"label": "Shift+Tab keys", "description": "Press the keys."},
            ],
        },
        {
            "question": "Confirm first?",
            "header": "Risk",
            "multiSelect": False,
            "options": [{"label": "Yes", "description": ""}, {"label": "No", "description": ""}],
        },
    ]
}
ASKED: dict[str, Json] = {
    "cmd": "tool",
    "session": SESSION,
    "call": CALL,
    "tool": "AskUserQuestion",
    "detail": (
        "How should it switch?\n1. Restart, resume\n2. Shift+Tab keys"
        + "\n\nConfirm first?\n1. Yes\n2. No"
    ),
    "questions": [
        {"text": "How should it switch?", "options": ["Restart, resume", "Shift+Tab keys"]},
        {"text": "Confirm first?", "options": ["Yes", "No"]},
    ],
}


def test_a_question_reaches_the_daemon_with_its_options_and_parses_there() -> None:
    request = tool_request(pre("AskUserQuestion", QUESTIONS), CALL)
    assert request == ASKED
    parsed = parse_request(json.dumps(request).encode())
    assert isinstance(parsed, ToolRequest)
    assert [q.options for q in parsed.questions] == [
        ["Restart, resume", "Shift+Tab keys"],
        ["Yes", "No"],
    ]


def test_the_options_picked_go_back_as_the_question_s_answers() -> None:
    answers = {"How should it switch?": "Restart, resume", "Confirm first?": "Yes"}
    ask = FakeAsk(ASKED, {"ok": True, "allowed": True, "answers": answers})
    output = permission_request(pre("AskUserQuestion", QUESTIONS), ask, lambda: CALL)
    parsed: dict[str, dict[str, object]] = json.loads(output)  # pyright: ignore[reportAny]
    assert parsed["hookSpecificOutput"] == {
        "hookEventName": "PermissionRequest",
        "decision": {"behavior": "allow", "updatedInput": {**QUESTIONS, "answers": answers}},
    }


def test_a_question_answered_in_words_is_denied_with_them() -> None:
    said = 'The user picked no option by voice. They said instead: "usa las teclas"'
    ask = FakeAsk(ASKED, {"ok": True, "allowed": False, "reason": said})
    output = permission_request(pre("AskUserQuestion", QUESTIONS), ask, lambda: CALL)
    assert decided(output) == ("deny", f"Orfeo denied this call: {said}")


UNREADABLE: list[dict[str, Json]] = [
    {"questions": []},
    {"questions": [{"question": "Which?", "options": []}]},
    {"questions": [{"question": "Which?", "options": [{"label": str(n)} for n in range(5)]}]},
    {"questions": "Which?"},
]


@pytest.mark.parametrize("tool_input", UNREADABLE)
def test_a_question_orfeo_cannot_read_aloud_is_denied_unasked(tool_input: dict[str, Json]) -> None:
    output = permission_request(pre("AskUserQuestion", tool_input), FakeAsk(), lambda: CALL)
    assert decided(output) == ("deny", "Orfeo denied this call: a question Orfeo cannot read aloud")
