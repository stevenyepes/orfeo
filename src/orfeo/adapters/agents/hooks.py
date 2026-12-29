"""Claude Code's hooks in a voice session (D-137): the hook's JSON read from stdin, the
daemon asked, and the decision Claude Code reads printed back.

The shape is Claude Code 2.1.331's: every hook gets `session_id` and `hook_event_name`;
`PermissionRequest`, run only where Claude Code would show its permission dialog, adds
`tool_name` and `tool_input` (no call id) and reads back `decision.behavior`; `Stop`
adds `last_assistant_message`, the turn's last text, absent when it had none.
"""

import json
import uuid
from collections.abc import Callable, Mapping
from typing import Annotated, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from orfeo.adapters.ipc.protocol import Json
from orfeo.application.ports import Failure
from orfeo.domain.conversation import APPROVE_WINDOW, RUNNING_LIMIT

SESSION_VARIABLE = "ORFEO_SESSION"
"""Set to `1` only in the pane herdr starts for Orfeo: without it a hook does nothing."""

TOOL_WAIT = APPROVE_WINDOW.total_seconds() * RUNNING_LIMIT + 10
"""How long `permission-request` waits for the daemon: past a window for each running
session's call, since a call is asked only once those queued before it are answered
(D-169). The daemon drops a call whose hook gave up waiting (D-173)."""

TURN_WAIT = 3.0

# The protocol's limits are on characters; the client sends ASCII-escaped JSON, where
# one character can take 12 bytes, and the daemon reads a line of at most MAX_LINE.
_DETAIL_CHARS = 16 * 1024
_DETAIL_BYTES = 40 * 1024
_ANSWER_CHARS = 48 * 1024
_ANSWER_BYTES = 56 * 1024

_PATH_INPUT = {
    "Edit": "file_path",
    "MultiEdit": "file_path",
    "Write": "file_path",
    "Read": "file_path",
    "NotebookEdit": "notebook_path",
}

type Ask = Callable[[dict[str, Json], float], dict[str, object] | Failure]
"""One request to the daemon with a timeout: its answer, or why there is none."""


class _Hook(BaseModel):
    # Claude Code adds fields from release to release; only these are read.
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="ignore", frozen=True, strict=True)

    session_id: Annotated[str, Field(min_length=1, max_length=128)]


class _PermissionRequest(_Hook):
    hook_event_name: Literal["PermissionRequest"]
    tool_name: Annotated[str, Field(min_length=1, max_length=256)]
    tool_input: dict[str, Json]


class _Stop(_Hook):
    # Not SubagentStop: a subagent's last message is not the turn's answer.
    hook_event_name: Literal["Stop"]
    last_assistant_message: str | None = None


class _Gate(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="ignore", frozen=True, strict=True)

    ok: Literal[True]
    allowed: bool
    reason: str | None = None
    answers: dict[str, str] | None = None


class _Option(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="ignore", frozen=True, strict=True)

    label: Annotated[str, Field(min_length=1, max_length=256)]


class _Question(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="ignore", frozen=True, strict=True)

    question: Annotated[str, Field(min_length=1, max_length=1024)]
    options: Annotated[list[_Option], Field(min_length=1, max_length=4)]


class _Questions(BaseModel):
    """AskUserQuestion's input as Claude Code 2.1.332 has it: 1 to 4 questions of 2 to 4
    options, each with a `label` (and a description, header and multiSelect not read)."""

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="ignore", frozen=True, strict=True)

    questions: Annotated[list[_Question], Field(min_length=1, max_length=4)]


ASK_USER = "AskUserQuestion"
"""Claude Code's tool for a question with options: its answers go back in its input's
`answers`, each question's text mapped to the label picked (D-168)."""


def in_session(environ: Mapping[str, str]) -> bool:
    return environ.get(SESSION_VARIABLE) == "1"


def permission_request(
    stdin: bytes, ask: Ask, new_call: Callable[[], str] = lambda: uuid.uuid4().hex
) -> str:
    """Claude Code's answer to its permission dialog for the call on `stdin`, as the
    daemon rules it: `allow` or `deny`, and anything but a clear allow denies. The input
    carries no call id, so the hook makes one for the daemon to hold the call by."""
    request = tool_request(stdin, new_call())
    if isinstance(request, Failure):
        return decision(allowed=False, reason=f"Orfeo denied this call: {request}")
    answer = ask(request, TOOL_WAIT)
    if isinstance(answer, Failure):
        return decision(
            allowed=False, reason=f"Orfeo could not be asked, so it is denied: {answer}"
        )
    try:
        gate = _Gate.model_validate(answer)
    except ValidationError:
        if answer.get("ok") is True:
            return decision(allowed=False, reason="Orfeo's answer is unreadable, so it is denied")
        return decision(allowed=False, reason=f"Orfeo refused this call: {_error(answer)}")
    if gate.allowed:
        return answered(stdin, gate.answers) if gate.answers else decision(allowed=True, reason="")
    return decision(allowed=False, reason=f"Orfeo denied this call: {gate.reason or 'denied'}")


def tool_request(stdin: bytes, call: str) -> dict[str, Json] | Failure:
    """The daemon's `tool` request for the PermissionRequest input on `stdin`."""
    try:
        hook = _PermissionRequest.model_validate_json(stdin)
    except ValidationError:
        return Failure("the hook's input is not a PermissionRequest")
    detail = _detail(hook.tool_name, hook.tool_input)
    if isinstance(detail, Failure):
        return detail
    request: dict[str, Json] = {
        "cmd": "tool",
        "session": hook.session_id,
        "call": call,
        "tool": hook.tool_name,
        "detail": detail,
    }
    if hook.tool_name == ASK_USER:
        try:
            asked = _Questions.model_validate(hook.tool_input)
        except ValidationError:
            return Failure("a question Orfeo cannot read aloud")
        request["questions"] = [
            {"text": q.question, "options": [o.label for o in q.options]} for q in asked.questions
        ]
    return request


def answered(stdin: bytes, answers: Mapping[str, str]) -> str:
    """Allow the question on `stdin` with the options picked: its input again, with
    `answers` added, which Claude Code reads as the user's (D-168)."""
    hook = _PermissionRequest.model_validate_json(stdin)
    updated: dict[str, Json] = {**hook.tool_input, "answers": dict[str, Json](answers)}
    chosen: dict[str, Json] = {"behavior": "allow", "updatedInput": updated}
    return json.dumps(
        {"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": chosen}}
    )


def decision(*, allowed: bool, reason: str) -> str:
    # An allow carries no message: Claude Code reads one only with a deny.
    chosen: dict[str, Json] = (
        {"behavior": "allow"} if allowed else {"behavior": "deny", "message": reason}
    )
    return json.dumps(
        {"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": chosen}}
    )


def stop(stdin: bytes, ask: Ask) -> Failure | None:
    """Tell the daemon the turn on `stdin` ended, and with what answer."""
    request = turn_request(stdin)
    if isinstance(request, Failure):
        return request
    answer = ask(request, TURN_WAIT)
    if isinstance(answer, Failure):
        return answer
    if answer.get("ok") is not True:
        return Failure(f"the daemon refused the answer: {_error(answer)}")
    return None


def turn_request(stdin: bytes) -> dict[str, Json] | Failure:
    """The daemon's `turn_answered` request for the Stop input on `stdin`."""
    try:
        hook = _Stop.model_validate_json(stdin)
    except ValidationError:
        return Failure("the hook's input is not a Stop event")
    answer = _clip(hook.last_assistant_message or "", _ANSWER_CHARS, _ANSWER_BYTES)
    return {"cmd": "turn_answered", "session": hook.session_id, "answer": answer}


def _detail(tool: str, tool_input: dict[str, Json]) -> str | Failure:
    """What the user is shown of the call before saying "confirmo"."""
    match tool:
        case "Bash":
            command = tool_input.get("command")
            if not isinstance(command, str):
                return Failure("a Bash call without a command")
            # Never clipped: "confirmo" would allow the part not shown too.
            if not _fits(command, _DETAIL_CHARS, _DETAIL_BYTES):
                return Failure("the command is too long for Orfeo to show; split it")
            return command
        case "Grep" | "Glob":
            pattern = tool_input.get("pattern")
            where = tool_input.get("path")
            if isinstance(pattern, str):
                shown = f"{pattern} in {where}" if isinstance(where, str) and where else pattern
                return _clip(shown, _DETAIL_CHARS, _DETAIL_BYTES)
        case _ if (key := _PATH_INPUT.get(tool)) is not None:
            path = tool_input.get(key)
            if isinstance(path, str):
                return _clip(path, _DETAIL_CHARS, _DETAIL_BYTES)
        case _:
            pass
    if tool == ASK_USER:
        shown = _shown_questions(tool_input)
    else:
        shown = json.dumps(tool_input, ensure_ascii=False, separators=(",", ":"))
    return _clip(shown, _DETAIL_CHARS, _DETAIL_BYTES)


def _shown_questions(tool_input: dict[str, Json]) -> str:
    """Each question with its numbered options, else the input as JSON."""
    try:
        asked = _Questions.model_validate(tool_input)
    except ValidationError:
        return json.dumps(tool_input, ensure_ascii=False, separators=(",", ":"))
    return "\n\n".join(
        "\n".join([q.question, *(f"{n}. {o.label}" for n, o in enumerate(q.options, 1))])
        for q in asked.questions
    )


def _fits(text: str, chars: int, encoded: int) -> bool:
    return len(text) <= chars and len(json.dumps(text)) <= encoded


def _clip(text: str, chars: int, encoded: int) -> str:
    if _fits(text, chars, encoded):
        return text
    cut = text[: chars - 1]
    while len(json.dumps(cut)) > encoded - len(json.dumps("…")):
        cut = cut[: len(cut) * 3 // 4]
    return cut + "…"


def _error(answer: dict[str, object]) -> str:
    error = answer.get("error")
    return error if isinstance(error, str) and error else "an answer Orfeo cannot read"
