"""`HerdrHost` against a fake herdr that answers only the calls it was set up for."""

import json
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from typing import cast

import pytest

from orfeo.adapters.agents.herdr import VOICE_PROMPT, HerdrHost, agent_name
from orfeo.application.ports import AgentHost, Failure
from orfeo.domain.conversation import Conversation

ID = "3F2a9c1E-77d0-4b8e-9a51-0c6f2d9e8b14"
CONVERSATION = Conversation(id=ID, title="los logs", directory="/home/user/logs")
NAME = "orfeo-3f2a9c1e"
SETTINGS = "/state/orfeo/session-settings.json"

# Each call must be the next one expected, argv for argv; anything else exits 99, so a
# call the test did not set up fails instead of being answered.
_FAKE = """\
import json, sys, time
spec, log = sys.argv[1], sys.argv[2]
calls = json.load(open(spec))
with open(log, "a") as out:
    out.write(json.dumps(sys.argv[3:]) + "\\n")
done = sum(1 for _ in open(log)) - 1
if done >= len(calls) or calls[done]["argv"] != sys.argv[3:]:
    sys.stderr.write("unexpected call: " + json.dumps(sys.argv[3:]))
    sys.exit(99)
call = calls[done]
time.sleep(call.get("sleep", 0))
sys.stdout.write(call.get("stdout", ""))
sys.stderr.write(call.get("stderr", ""))
sys.exit(call.get("status", 0))
"""


@dataclass(frozen=True, slots=True)
class Call:
    argv: list[str]
    stdout: str = ""
    stderr: str = ""
    status: int = 0
    sleep: float = 0


@dataclass(frozen=True, slots=True)
class Fake:
    program: tuple[str, ...]
    log: Path

    def calls(self) -> list[list[str]]:
        if not self.log.exists():
            return []
        lines = self.log.read_text(encoding="utf-8").splitlines()
        return [cast("list[str]", json.loads(line)) for line in lines]


def fake(tmp_path: Path, *calls: Call) -> Fake:
    script, spec, log = tmp_path / "fake.py", tmp_path / "spec.json", tmp_path / "log"
    _ = script.write_text(_FAKE, encoding="utf-8")
    _ = spec.write_text(
        json.dumps(
            [
                {
                    "argv": c.argv,
                    "stdout": c.stdout,
                    "stderr": c.stderr,
                    "status": c.status,
                    "sleep": c.sleep,
                }
                for c in calls
            ]
        ),
        encoding="utf-8",
    )
    return Fake((sys.executable, "-I", str(script), str(spec), str(log)), log)


def ok(result: object) -> str:
    return json.dumps({"id": "cli:x", "result": result})


def host(f: Fake, timeout: float = 5.0) -> HerdrHost:
    return HerdrHost(SETTINGS, program=f.program, timeout=timeout, start_timeout=30.0)


CREATE = [
    "workspace",
    "create",
    "--cwd",
    "/home/user/logs",
    "--label",
    "los logs",
    "--no-focus",
    "--env",
    "ORFEO_SESSION=1",
    "--env",
    "ANTHROPIC_API_KEY=",
]
CREATED = ok(
    {
        "type": "workspace_created",
        "workspace": {"workspace_id": "w3"},
        "tab": {"tab_id": "w3:t1"},
        "root_pane": {"pane_id": "w3:p7", "agent_status": "unknown"},
    }
)


def agent_start(session: str, mode: str = "default") -> list[str]:
    return [
        "agent",
        "start",
        NAME,
        "--kind",
        "claude",
        "--pane",
        "w3:p7",
        "--timeout",
        "30000",
        "--",
        "--settings",
        SETTINGS,
        session,
        ID,
        "--permission-mode",
        mode,
        "--append-system-prompt",
        VOICE_PROMPT,
    ]


STARTED = ok({"type": "agent_started", "agent": {"name": NAME}, "argv": ["claude"]})


def test_it_is_an_agent_host() -> None:
    _: AgentHost = HerdrHost(SETTINGS)


def test_the_name_is_the_conversation_id_in_herdr_form() -> None:
    assert agent_name(CONVERSATION) == NAME


def test_a_new_conversation_starts_claude_in_the_new_workspace_pane(tmp_path: Path) -> None:
    f = fake(tmp_path, Call(CREATE, CREATED), Call(agent_start("--session-id"), STARTED))
    assert host(f).start(CONVERSATION, resume=False) is None
    assert f.calls() == [CREATE, agent_start("--session-id")]


def test_a_resumed_conversation_resumes_its_session(tmp_path: Path) -> None:
    f = fake(tmp_path, Call(CREATE, CREATED), Call(agent_start("--resume"), STARTED))
    assert host(f).start(CONVERSATION, resume=True) is None
    assert f.calls() == [CREATE, agent_start("--resume")]


def test_a_conversation_in_auto_mode_starts_claude_in_it(tmp_path: Path) -> None:
    started = agent_start("--resume", "auto")
    f = fake(tmp_path, Call(CREATE, CREATED), Call(started, STARTED))
    assert host(f).start(replace(CONVERSATION, auto=True), resume=True) is None
    assert f.calls() == [CREATE, started]


GET = ["agent", "get", NAME]
EXIT = ["agent", "prompt", NAME, "/exit"]
LIST = ["agent", "list"]


def got(status: str) -> str:
    return ok({"agent": {"name": NAME, "pane_id": "w3:p7", "agent_status": status}})


def listed(*names: str) -> str:
    return ok({"agents": [{"name": name} for name in names]})


def no_wait(_: float) -> None:
    pass


def restarter(f: Fake) -> HerdrHost:
    return replace(host(f), exit_timeout=1.0, sleep=no_wait)


@pytest.mark.parametrize("status", ["idle", "done"])
def test_a_restart_exits_claude_and_starts_it_again_in_its_own_pane(
    tmp_path: Path, status: str
) -> None:
    started = agent_start("--resume", "auto")
    f = fake(
        tmp_path,
        Call(GET, got(status)),
        Call(EXIT, ok({"agent": {"name": NAME}})),
        Call(LIST, listed(NAME, "orfeo-other")),
        Call(LIST, listed("orfeo-other")),
        Call(started, STARTED),
    )
    assert restarter(f).restart(replace(CONVERSATION, auto=True), resume=True) is None
    assert f.calls() == [GET, EXIT, LIST, LIST, started]


@pytest.mark.parametrize("status", ["working", "blocked"])
def test_no_restart_cuts_a_turn_off(tmp_path: Path, status: str) -> None:
    f = fake(tmp_path, Call(GET, got(status)))
    assert restarter(f).restart(CONVERSATION, resume=True) == Failure(
        f"Claude is {status}: switch modes once it has answered"
    )
    assert f.calls() == [GET]


def test_claude_that_will_not_exit_is_not_started_twice(tmp_path: Path) -> None:
    f = fake(
        tmp_path,
        Call(GET, got("idle")),
        Call(EXIT, ok({"agent": {"name": NAME}})),
        *[Call(LIST, listed(NAME)) for _ in range(4)],
    )
    assert restarter(f).restart(CONVERSATION, resume=True) == Failure(
        f"herdr: {NAME} did not exit within 1s"
    )
    assert f.calls()[-1] == LIST


def test_an_agent_herdr_does_not_know_is_not_restarted(tmp_path: Path) -> None:
    error = json.dumps({"id": "x", "error": {"code": "agent_not_found", "message": "not found"}})
    f = fake(tmp_path, Call(GET, stderr=error, status=1))
    assert restarter(f).restart(CONVERSATION, resume=True) == Failure("herdr: not found")


@pytest.mark.parametrize("pane", [{}, {"pane_id": ""}, {"pane_id": 7}])
def test_a_workspace_without_a_pane_starts_nothing(tmp_path: Path, pane: object) -> None:
    f = fake(tmp_path, Call(CREATE, ok({"type": "workspace_created", "root_pane": pane})))
    assert host(f).start(CONVERSATION, resume=False) == Failure(
        "herdr: no pane in the new workspace"
    )
    assert f.calls() == [CREATE]


def test_herdr_s_error_message_is_the_failure(tmp_path: Path) -> None:
    error = json.dumps(
        {
            "id": "cli:workspace:create",
            "error": {"code": "server_not_running", "message": "no herdr server is running"},
        }
    )
    f = fake(tmp_path, Call(CREATE, stderr=error, status=1))
    assert host(f).start(CONVERSATION, resume=False) == Failure("herdr: no herdr server is running")


def test_a_failed_agent_start_is_a_failure(tmp_path: Path) -> None:
    error = json.dumps({"id": "x", "error": {"code": "agent_not_ready", "message": "not ready"}})
    f = fake(
        tmp_path,
        Call(CREATE, CREATED),
        Call(agent_start("--session-id"), stderr=error, status=1),
    )
    assert host(f).start(CONVERSATION, resume=False) == Failure("herdr: not ready")


def test_a_syntax_error_keeps_its_first_line(tmp_path: Path) -> None:
    f = fake(tmp_path, Call(CREATE, stderr="unknown option: --x\nusage\n", status=2))
    assert host(f).start(CONVERSATION, resume=False) == Failure(
        "herdr: exit status 2: unknown option: --x"
    )


def test_unreadable_output_is_a_failure(tmp_path: Path) -> None:
    f = fake(tmp_path, Call(CREATE, "not json"))
    assert host(f).start(CONVERSATION, resume=False) == Failure(
        "herdr: unreadable reply to workspace create"
    )


def test_a_reply_without_a_result_is_a_failure(tmp_path: Path) -> None:
    f = fake(tmp_path, Call(CREATE, json.dumps({"id": "x"})))
    assert host(f).start(CONVERSATION, resume=False) == Failure(
        "herdr: no result in the reply to workspace create"
    )


def test_a_prompt_is_one_argv_element_and_does_not_wait(tmp_path: Path) -> None:
    text = 'revisa los logs; "y" $(rm -rf ~)'
    argv = ["agent", "prompt", NAME, text]
    f = fake(tmp_path, Call(argv, ok({"type": "agent_prompted", "agent": {"name": NAME}})))
    assert host(f).prompt(CONVERSATION, text) is None
    assert f.calls() == [argv]


def test_a_prompt_that_looks_like_an_option_is_not_one(tmp_path: Path) -> None:
    argv = ["agent", "prompt", NAME, " --wait"]
    f = fake(tmp_path, Call(argv, ok({"type": "agent_prompted", "agent": {}})))
    assert host(f).prompt(CONVERSATION, "--wait") is None


def test_a_refused_prompt_is_a_failure(tmp_path: Path) -> None:
    error = json.dumps({"id": "x", "error": {"code": "agent_blocked", "message": "blocked"}})
    f = fake(tmp_path, Call(["agent", "prompt", NAME, "hola"], stderr=error, status=1))
    assert host(f).prompt(CONVERSATION, "hola") == Failure("herdr: blocked")


def test_interrupt_sends_escape_to_the_agent(tmp_path: Path) -> None:
    argv = ["agent", "send-keys", NAME, "esc"]
    f = fake(tmp_path, Call(argv, ok({"type": "ok"})))
    assert host(f).interrupt(CONVERSATION) is None
    assert f.calls() == [argv]


def test_stop_sends_exit_to_the_agent(tmp_path: Path) -> None:
    """D-169: the agent exits; its transcript stays to be resumed."""
    argv = ["agent", "prompt", NAME, "/exit"]
    f = fake(tmp_path, Call(argv, ok({"type": "ok"})))
    assert host(f).stop(CONVERSATION) is None
    assert f.calls() == [argv]


def test_running_when_herdr_lists_the_agent_by_name(tmp_path: Path) -> None:
    agents = ok({"type": "agent_list", "agents": [{"name": None}, {"name": NAME}]})
    assert host(fake(tmp_path, Call(["agent", "list"], agents))).running(CONVERSATION)


def test_not_running_when_the_agent_is_not_listed(tmp_path: Path) -> None:
    agents = ok({"type": "agent_list", "agents": [{"name": "orfeo-00000000"}, {}]})
    assert not host(fake(tmp_path, Call(["agent", "list"], agents))).running(CONVERSATION)


def test_not_running_when_herdr_fails_or_answers_oddly(tmp_path: Path) -> None:
    failing = tmp_path / "failing"
    failing.mkdir()
    assert not host(fake(failing, Call(["agent", "list"], status=1))).running(CONVERSATION)
    odd = tmp_path / "odd"
    odd.mkdir()
    assert not host(fake(odd, Call(["agent", "list"], ok({"agents": "x"})))).running(CONVERSATION)


def test_a_missing_program_is_a_failure(tmp_path: Path) -> None:
    missing = HerdrHost(SETTINGS, program=(str(tmp_path / "no-herdr"),))
    assert missing.interrupt(CONVERSATION) == Failure("herdr: program not found")
    assert not missing.running(CONVERSATION)


def test_a_call_past_its_timeout_is_a_failure(tmp_path: Path) -> None:
    argv = ["agent", "send-keys", NAME, "esc"]
    f = fake(tmp_path, Call(argv, ok({}), sleep=5))
    assert host(f, timeout=0.5).interrupt(CONVERSATION) == Failure("herdr: timed out after 0.5s")
