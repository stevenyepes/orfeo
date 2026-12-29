"""The voice session's agent host (D-137): Claude Code in a herdr pane, over herdr's CLI."""

import json
import re
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import cast

from orfeo.application.ports import Failure
from orfeo.domain.conversation import Conversation

_NAME = "herdr"

VOICE_PROMPT = (
    "This session is driven by voice through Orfeo: the user hears a short summary of "
    'each answer and must say "confirmo" for every tool call that asks permission. '
    "Keep answers brief and lead with the finding. Never write systemctl --failed: "
    "write systemctl list-units --failed (and systemctl --user list-units --failed), "
    "with the verb first, which runs without asking; an option before the verb asks. "
    "Orfeo ends this session, never you: if the user asks to end the session or the "
    'conversation, do not end it, but say that saying "termina la conversación" / '
    '"end the conversation" ends it.'
)
"""Appended to Claude Code's system prompt: the forms the session's allow rules admit, and
that ending the chat is Orfeo's, since no rule can deny Claude Code's EndConversation."""
_NOT_NAME = re.compile(r"[^a-z0-9]")
_POLL = 0.25
_BETWEEN_TURNS = frozenset({"idle", "done"})
"""herdr's states for an agent that waits for input: a restart then cuts nothing off."""


@dataclass(frozen=True, slots=True)
class HerdrHost:
    """Starts, prompts and interrupts Claude Code in a herdr workspace of its own, one
    short `herdr` call each; the agent is found again by a name made from the
    conversation id. Needs a herdr server already running: the CLI never starts one."""

    settings: str
    """The session settings file passed to Claude Code (`--settings`): its hooks."""
    program: tuple[str, ...] = ("herdr",)
    timeout: float = 5.0
    start_timeout: float = 45.0
    """How long `herdr agent start` waits for Claude Code to be ready for input."""
    exit_timeout: float = 10.0
    """How long a restart waits for Claude Code to leave its pane after `/exit`."""
    sleep: Callable[[float], None] = field(default=time.sleep)

    def start(self, conversation: Conversation, *, resume: bool) -> Failure | None:
        created = self._call(
            "workspace",
            "create",
            "--cwd",
            conversation.directory,
            "--label",
            conversation.title,
            "--no-focus",
            "--env",
            "ORFEO_SESSION=1",
            # herdr can set a variable but not unset one, and the pane inherits the
            # herdr server's environment. Claude Code tests the key for truthiness, so
            # an empty one leaves the user's login in charge instead of billing the API.
            "--env",
            "ANTHROPIC_API_KEY=",
        )
        if isinstance(created, Failure):
            return created
        match created:
            case {"root_pane": {"pane_id": str() as pane}} if pane:
                pass
            case _:
                return Failure(f"{_NAME}: no pane in the new workspace")
        return self._launch(conversation, pane, resume=resume)

    def restart(self, conversation: Conversation, *, resume: bool) -> Failure | None:
        """Start the agent again in its own pane, in the mode `conversation` says (D-167):
        `/exit` it, wait for herdr to lose it, then start it there, so the pane keeps the
        environment its workspace was created with. Refused while it takes a turn."""
        name = agent_name(conversation)
        found = self._call("agent", "get", name)
        if isinstance(found, Failure):
            return found
        match found:
            case {"agent": {"pane_id": str() as pane, "agent_status": str() as status}} if pane:
                pass
            case _:
                return Failure(f"{_NAME}: no pane for {name}")
        if status not in _BETWEEN_TURNS:
            return Failure(f"Claude is {status}: switch modes once it has answered")
        exited = self._call("agent", "prompt", name, "/exit")
        if isinstance(exited, Failure):
            return exited
        if not self._gone(name):
            return Failure(f"{_NAME}: {name} did not exit within {self.exit_timeout:g}s")
        return self._launch(conversation, pane, resume=resume)

    def _gone(self, name: str) -> bool:
        """Whether herdr has lost the agent, asked every quarter second until the timeout."""
        waited = 0.0
        while waited < self.exit_timeout:
            self.sleep(_POLL)
            waited += _POLL
            if not any(_named(agent, name) for agent in self._agents()):
                return True
        return False

    def _launch(self, conversation: Conversation, pane: str, *, resume: bool) -> Failure | None:
        session = "--resume" if resume else "--session-id"
        ready_ms = round(self.start_timeout * 1000)
        started = self._call(
            "agent",
            "start",
            agent_name(conversation),
            "--kind",
            "claude",
            "--pane",
            pane,
            "--timeout",
            str(ready_ms),
            "--",
            "--settings",
            self.settings,
            session,
            conversation.id,
            "--permission-mode",
            "auto" if conversation.auto else "default",
            "--append-system-prompt",
            VOICE_PROMPT,
            timeout=self.start_timeout + self.timeout,
        )
        return started if isinstance(started, Failure) else None

    def prompt(self, conversation: Conversation, text: str) -> Failure | None:
        # herdr's parser takes a word that starts with "-" for an option (`--` is no
        # escape there), and a leading space changes nothing Claude Code reads.
        said = f" {text}" if text.startswith("-") else text
        result = self._call("agent", "prompt", agent_name(conversation), said)
        return result if isinstance(result, Failure) else None

    def interrupt(self, conversation: Conversation) -> Failure | None:
        result = self._call("agent", "send-keys", agent_name(conversation), "esc")
        return result if isinstance(result, Failure) else None

    def stop(self, conversation: Conversation) -> Failure | None:
        result = self._call("agent", "prompt", agent_name(conversation), "/exit")
        return result if isinstance(result, Failure) else None

    def attach_argv(self, conversation: Conversation) -> tuple[str, ...]:
        """The command that shows the agent's pane in a terminal and takes keys there
        too (D-138): it resizes the pane to the terminal, and leaves the agent running
        when the terminal closes."""
        return (*self.program, "agent", "attach", agent_name(conversation))

    def running(self, conversation: Conversation) -> bool:
        name = agent_name(conversation)
        return any(_named(agent, name) for agent in self._agents())

    def _agents(self) -> list[object]:
        listed = self._call("agent", "list")
        if isinstance(listed, Failure):
            return []
        agents = listed.get("agents")
        return cast("list[object]", agents) if isinstance(agents, list) else []

    def _call(self, *args: str, timeout: float | None = None) -> dict[str, object] | Failure:
        """Run one herdr command; its JSON `result`, or why it failed."""
        output = self._run(args, self.timeout if timeout is None else timeout)
        if isinstance(output, Failure):
            return output
        command = " ".join(args[:2])
        try:
            reply: object = json.loads(output)  # pyright: ignore[reportAny]
        except json.JSONDecodeError, UnicodeDecodeError:
            return Failure(f"{_NAME}: unreadable reply to {command}")
        result = cast("dict[str, object]", reply).get("result") if isinstance(reply, dict) else None
        if not isinstance(result, dict):
            return Failure(f"{_NAME}: no result in the reply to {command}")
        return cast("dict[str, object]", result)

    def _run(self, args: tuple[str, ...], timeout: float) -> bytes | Failure:
        try:
            # argv only (AGENTS.md §2): a fixed program, then data as single elements.
            done = subprocess.run(  # noqa: S603
                [*self.program, *args],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=timeout,
                check=False,
            )
        except FileNotFoundError:
            return Failure(f"{_NAME}: program not found")
        except subprocess.TimeoutExpired:
            return Failure(f"{_NAME}: timed out after {timeout:g}s")
        except OSError as error:
            return Failure(f"{_NAME}: {error.strerror or error}")
        if done.returncode != 0:
            return Failure(f"{_NAME}: {_error(done.stderr, done.returncode)}")
        return done.stdout


def agent_name(conversation: Conversation) -> str:
    """The herdr agent name for `conversation`: herdr wants `[a-z][a-z0-9_-]{0,31}`."""
    return "orfeo-" + _NOT_NAME.sub("", conversation.id.lower())[:8]


def _named(agent: object, name: str) -> bool:
    match agent:
        case {"name": str() as named}:
            return named == name
        case _:
            return False


def _error(stderr: bytes, status: int) -> str:
    """herdr's own error message, from the JSON it prints on stderr; else the raw text."""
    text = stderr.decode(errors="replace").strip()
    try:
        error: object = json.loads(text)  # pyright: ignore[reportAny]
    except json.JSONDecodeError:
        error = None
    match error:
        case {"error": {"message": str() as message}} if message:
            return message
        case _:
            first = text.splitlines()[0] if text else ""
            return f"exit status {status}: {first}" if first else f"exit status {status}"
