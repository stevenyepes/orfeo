import json
import os
from collections.abc import Callable, Sequence
from dataclasses import replace
from importlib.machinery import ModuleSpec
from pathlib import Path
from typing import NoReturn

import pytest
from typer.testing import CliRunner

from orfeo.adapters.clipboard.wl_paste import WlPasteText
from orfeo.adapters.config.toml_files import TomlConfig
from orfeo.adapters.desktop.grim_screen import GrimScreen
from orfeo.application.config import LiveSettings, ProfileNames
from orfeo.application.execute import Executor
from orfeo.application.llm_matcher import LayerChoice, LayerModels
from orfeo.application.page import FocusedPage
from orfeo.application.ports import Failure, Json, ToDos
from orfeo.domain.agent import AgentTools
from orfeo.domain.controls import Control, ControlRole
from orfeo.domain.desktop import Desktop, OpenWindow
from orfeo.domain.media import PlayerFault
from orfeo.domain.page import Page, PlacedControl
from orfeo.domain.pressing import ChoiceKind, KeptChoice
from orfeo.domain.providers import LayerSettings
from orfeo.entrypoints import bootstrap, cli
from orfeo.entrypoints.bootstrap import build_builtins, build_memory, data_dir
from tests.factories import OLLAMA
from tests.fakes import (
    FIREFOX,
    KITTY,
    FixedApps,
    FixedBrowser,
    FixedWindows,
    ScriptedChat,
    ScriptedNotifier,
    ScriptedPresser,
    ScriptedRunner,
    open_windows,
    returning,
)

MANIFESTS = {
    "probe_green": ("green", "run: ['true']"),
    "probe_yellow": ("yellow", "run: ['true']"),
    "probe_failing": ("green", "run: [ls, /nonexistent-orfeo-path]"),
    "probe_red": ("red", "run: ['true']"),
}


@pytest.fixture
def plugin(tmp_path: Path) -> Path:
    for intent_id, (risk, action) in MANIFESTS.items():
        word = intent_id.removeprefix("probe_")
        lines = [
            f"id: {intent_id}",
            f"risk: {risk}",
            f"templates: {{es: ['sonda de prueba {word}'], en: ['test probe {word}']}}",
            action,
        ]
        (tmp_path / f"{intent_id}.yaml").write_text("\n".join(lines), encoding="utf-8")
    return tmp_path


# Built at import, before any fixture hides the user's config.toml: never read it.
NO_CONFIG = ProfileNames(TomlConfig(Path("/nonexistent/orfeo/config.toml")))
BUILTINS = build_builtins(
    FixedApps(FIREFOX, KITTY),
    FixedWindows(open_windows("kitty")),
    NO_CONFIG,
    browser=FixedBrowser(None),
)


def invoke(plugin: Path, text: str, monkeypatch: pytest.MonkeyPatch, notifier: ScriptedNotifier):
    monkeypatch.setattr(cli, "build_notifier", lambda: notifier)
    monkeypatch.setattr(cli, "build_builtins", returning(BUILTINS))
    return CliRunner().invoke(cli.app, ["run", text, "--plugin", str(plugin)])


@pytest.mark.parametrize(
    ("text", "argv"),
    [
        ("abre kitty", ("hyprctl", "dispatch", 'hl.dsp.focus({ window = "address:0x1" })')),
        ("open firefox", ("gtk-launch", "firefox.desktop")),
    ],
)
def test_handler_intent_runs_its_resolved_argv(
    plugin: Path, monkeypatch: pytest.MonkeyPatch, text: str, argv: tuple[str, ...]
) -> None:
    runner = ScriptedRunner(None)
    monkeypatch.setattr(cli, "build_runner", lambda: runner)
    result = invoke(plugin, text, monkeypatch, ScriptedNotifier())
    assert result.exit_code == 0
    assert runner.calls == [argv]


def test_handler_failure_runs_nothing_and_exits_four(
    plugin: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "build_runner", ScriptedRunner)
    result = invoke(plugin, "focus firefox", monkeypatch, ScriptedNotifier())
    assert (result.exit_code, result.stderr) == (
        4,
        "failed  window_focus_app: Firefox is not running\n",
    )


def test_a_player_refusal_prints_its_words_then_what_playerctl_said(
    plugin: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw = "playerctl: exit status 1: No players found"
    runner = ScriptedRunner(Failure(raw, PlayerFault.NO_PLAYER))
    monkeypatch.setattr(cli, "build_runner", lambda: runner)
    result = invoke(plugin, "pause the music", monkeypatch, ScriptedNotifier())
    assert (result.exit_code, result.stderr) == (
        4,
        f"failed  pause: No media player is open. ({raw})\n",
    )
    assert runner.calls == [("playerctl", "pause")]


LEAK = "argv uses dynamic slot {app}; a dynamic value needs a handler"


def test_unknown_handlers_and_sources_fail_catalog_check_together(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "probe_code.yaml").write_text(
        "id: probe_code\nrisk: green\nhandler: 'plugin.code:run'\n", encoding="utf-8"
    )
    font = "id: probe_font\nrisk: green\nslots: {f: {type: dynamic, source: fonts}}\n"
    (tmp_path / "probe_font.yaml").write_text(font + "handler: orfeo.apps:open\n", encoding="utf-8")
    leak = "id: probe_leak\nrisk: green\nslots: {app: {type: dynamic, source: apps}}\n"
    (tmp_path / "probe_leak.yaml").write_text(leak + "run: [echo, '{app}']\n", encoding="utf-8")
    monkeypatch.setattr(cli, "build_builtins", returning(BUILTINS))
    result = CliRunner().invoke(cli.app, ["catalog", "check", "--plugin", str(tmp_path)])
    assert result.exit_code == 1
    assert result.stderr.splitlines() == [
        f"{tmp_path / 'probe_leak.yaml'}: {LEAK}",
        "probe_code: handler 'plugin.code:run' is not built in",
        "probe_font: slot 'f': unknown value source 'fonts'",
    ]


def test_green_runs_and_exits_zero(plugin: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    result = invoke(plugin, "test probe green", monkeypatch, ScriptedNotifier())
    assert (result.exit_code, result.stdout, result.stderr) == (
        0,
        "ran     probe_green ['true']\n",
        "",
    )


def test_yellow_runs_and_toasts(plugin: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    notifier = ScriptedNotifier(None)
    result = invoke(plugin, "sonda de prueba yellow", monkeypatch, notifier)
    assert result.exit_code == 0
    assert notifier.calls == [("Orfeo", "Ran probe_yellow")]


def test_failed_toast_warns_but_keeps_success(
    plugin: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    notifier = ScriptedNotifier(Failure("notify-send: program not found"))
    result = invoke(plugin, "test probe yellow", monkeypatch, notifier)
    assert result.exit_code == 0
    assert result.stderr == "warning: toast not shown: notify-send: program not found\n"


@pytest.mark.parametrize(
    ("text", "code", "stderr"),
    [
        ("test probe nothing", 2, "no match"),
        ("test probe red", 3, "refused probe_red [red]: needs voice confirmation"),
        ("test probe failing", 4, "failed  probe_failing: ls: exit status 2"),
    ],
)
def test_everything_else_exits_nonzero_with_a_reason(
    plugin: Path, monkeypatch: pytest.MonkeyPatch, text: str, code: int, stderr: str
) -> None:
    result = invoke(plugin, text, monkeypatch, ScriptedNotifier())
    assert result.exit_code == code
    assert result.stderr.startswith(stderr)
    assert result.stdout == ""


@pytest.mark.parametrize(
    ("text", "intent_id"),
    [
        ("reinicia el equipo", "reboot"),
        ("apaga el ordenador", "poweroff"),
        ("log out", "logout"),
        ("kill kitty", "app_kill"),
    ],
)
def test_the_shipped_red_intents_are_refused_before_anything_is_resolved_or_run(
    plugin: Path, monkeypatch: pytest.MonkeyPatch, text: str, intent_id: str
) -> None:
    """kitty's window names no process here: had the handler been asked, it would fail
    (exit 4); the strict runner fails the test on any run."""
    monkeypatch.setattr(cli, "build_runner", ScriptedRunner)
    result = invoke(plugin, text, monkeypatch, ScriptedNotifier())
    assert result.exit_code == 3
    assert result.stderr.startswith(f"refused {intent_id} [red]: needs voice confirmation")


def test_bad_catalog_exits_one(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "broken.yaml").write_text("id: [unclosed\n", encoding="utf-8")
    result = invoke(tmp_path, "test probe green", monkeypatch, ScriptedNotifier())
    assert result.exit_code == 1
    assert "unreadable" in result.stderr


def records(path: Path) -> list[dict[str, object]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def history(state: Path) -> list[dict[str, object]]:
    return records(state / "orfeo" / "history.jsonl")


def test_every_run_is_recorded_whatever_its_outcome(
    plugin: Path, monkeypatch: pytest.MonkeyPatch, private_state: Path
) -> None:
    for text in (
        "test probe green",
        "test probe nothing",
        "test probe red",
        "test probe failing",
    ):
        invoke(plugin, text, monkeypatch, ScriptedNotifier())
    assert [(e["text"], e["outcome"], e["intent"]) for e in history(private_state)] == [
        ("test probe green", "ran", "probe_green"),
        ("test probe nothing", "no_match", None),
        ("test probe red", "refused", "probe_red"),
        ("test probe failing", "failed", "probe_failing"),
    ]


def test_match_records_nothing(plugin: Path, private_state: Path) -> None:
    result = CliRunner().invoke(cli.app, ["match", "test probe green", "--plugin", str(plugin)])
    assert result.exit_code == 0
    assert not (private_state / "orfeo").exists()


@pytest.mark.parametrize(("text", "code"), [("test probe green", 0), ("test probe red", 3)])
def test_a_history_that_cannot_be_written_warns_and_keeps_the_exit_code(
    plugin: Path, monkeypatch: pytest.MonkeyPatch, private_state: Path, text: str, code: int
) -> None:
    (private_state / "orfeo").write_text("a file where the directory should be", encoding="utf-8")
    result = invoke(plugin, text, monkeypatch, ScriptedNotifier())
    assert result.exit_code == code
    assert result.stderr.startswith("warning: history not recorded: ")


def test_again_repeats_the_last_action_each_time(
    plugin: Path, monkeypatch: pytest.MonkeyPatch, private_state: Path
) -> None:
    runner = ScriptedRunner(None, None, None)
    monkeypatch.setattr(cli, "build_runner", lambda: runner)
    outputs = [
        invoke(plugin, text, monkeypatch, ScriptedNotifier()).stdout
        for text in ("test probe green", "again", "otra vez")
    ]
    assert runner.calls == [("true",)] * 3
    assert outputs[1:] == ["ran     probe_green ['true'] (via repeat)\n"] * 2
    assert [e["intent"] for e in history(private_state)] == ["probe_green", "repeat", "repeat"]


def test_again_with_nothing_to_repeat_exits_four(
    plugin: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "build_runner", ScriptedRunner)
    result = invoke(plugin, "otra vez", monkeypatch, ScriptedNotifier())
    assert (result.exit_code, result.stderr) == (4, "failed  repeat: nothing to repeat\n")


def test_misroute_labels_the_last_utterance_and_toasts(
    plugin: Path, monkeypatch: pytest.MonkeyPatch, private_state: Path
) -> None:
    monkeypatch.setattr(cli, "build_runner", lambda: ScriptedRunner(None))
    invoke(plugin, "sonda de prueba green", monkeypatch, ScriptedNotifier())
    notifier = ScriptedNotifier(None)
    result = invoke(plugin, "eso no", monkeypatch, notifier)
    assert (result.exit_code, result.stdout) == (0, "ran     misroute: misroute of probe_green\n")
    assert notifier.calls == [("Orfeo", "Anotado: no era probe_green")]
    path = private_state / "orfeo" / "misroutes.jsonl"
    (label,) = records(path)
    assert label["entry"] == records(private_state / "orfeo" / "history.jsonl")[0]


def test_misroute_with_nothing_to_label_exits_four(
    plugin: Path, monkeypatch: pytest.MonkeyPatch, private_state: Path
) -> None:
    monkeypatch.setattr(cli, "build_runner", ScriptedRunner)
    result = invoke(plugin, "that's wrong", monkeypatch, ScriptedNotifier())
    assert (result.exit_code, result.stderr) == (
        4,
        "failed  misroute: nothing to mark as misrouted\n",
    )
    assert not (private_state / "orfeo" / "misroutes.jsonl").exists()


def test_help_toasts_the_cheat_sheet_in_the_utterance_language(
    plugin: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "build_runner", ScriptedRunner)
    notifier = ScriptedNotifier(None)
    result = invoke(plugin, "what can I say?", monkeypatch, notifier)
    assert result.exit_code == 0
    ((summary, body),) = notifier.calls
    assert summary == "You can say"
    assert "turn volume up" in body.splitlines()
    assert "test probe green" in body.splitlines()


@pytest.mark.parametrize(
    ("text", "stderr"),
    [
        ("sí", "failed  confirm: nothing to confirm\n"),
        ("no", "failed  cancel: nothing to cancel\n"),
        ("deshaz", "failed  undo: nothing to undo\n"),
    ],
)
def test_one_shot_run_has_no_session_to_confirm_or_undo_in(
    plugin: Path, monkeypatch: pytest.MonkeyPatch, text: str, stderr: str
) -> None:
    monkeypatch.setattr(cli, "build_runner", ScriptedRunner)
    result = invoke(plugin, text, monkeypatch, ScriptedNotifier())
    assert (result.exit_code, result.stderr) == (4, stderr)


def test_one_shot_run_reads_no_need(plugin: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    built: list[Executor] = []
    build = cli.build_executor

    def spied(plugin_dirs: Sequence[Path], todos: ToDos | None = None) -> Executor:
        built.append(executor := build(plugin_dirs, todos=todos))
        return executor

    monkeypatch.setattr(cli, "build_executor", spied)
    result = invoke(plugin, "test probe green", monkeypatch, ScriptedNotifier())
    assert result.exit_code == 0
    assert [executor.reader for executor in built] == [None]


@pytest.mark.parametrize(
    "text",
    [
        "deja de escuchar",
        "turn on the wake word",
        "perfil normal",
        "pon un temporizador de 5 minutos",
        "remind me in an hour to call mom",
        "cancela el temporizador",
        "¿cuánto falta?",
        "comienza el dictado",
        "envíalo",
    ],
)
def test_a_switch_without_the_daemon_fails_and_names_it(
    plugin: Path, monkeypatch: pytest.MonkeyPatch, text: str
) -> None:
    result = invoke(plugin, text, monkeypatch, ScriptedNotifier())
    assert result.exit_code == 4
    assert "needs the daemon (orfeo daemon)" in result.stderr


# --- a choice between two readings (D-069) ---------------------------------------------


def scripted_models(
    monkeypatch: pytest.MonkeyPatch, slot: ScriptedChat, agent: ScriptedChat | None = None
) -> None:
    """The LLM layers, scripted; without `agent`, the agent layer is off."""
    on = LayerChoice(LayerSettings("ollama", "gemma4"), OLLAMA)
    off = LayerChoice(LayerSettings(), None)

    def models(_settings: LiveSettings | None) -> cli.Models:
        return cli.Models(
            LayerModels(lambda: on, lambda _p, _m: slot),
            LayerModels(lambda: off if agent is None else on, lambda _p, _m: agent or slot),
            LayerModels(lambda: off, lambda _p, _m: slot),
            LayerModels(lambda: off, lambda _p, _m: slot),
            LayerModels(lambda: off, lambda _p, _m: slot),
        )

    monkeypatch.setattr(cli, "_models", models)


def two_readings(monkeypatch: pytest.MonkeyPatch, *answers: Json) -> None:
    """The slot LLM, scripted: the templates miss the phrase and the model names two."""
    scripted_models(monkeypatch, ScriptedChat(*answers))


def test_run_refuses_a_choice_it_has_no_session_to_hear(
    plugin: Path, monkeypatch: pytest.MonkeyPatch, private_state: Path
) -> None:
    two_readings(
        monkeypatch, {"intent": "probe_green", "alternative": "probe_yellow", "language": "es"}
    )
    monkeypatch.setattr(cli, "build_runner", ScriptedRunner)
    result = invoke(plugin, "dale a la sonda", monkeypatch, ScriptedNotifier(None))
    assert result.exit_code == 3
    assert result.stderr == "refused: probe_green or probe_yellow? choosing needs the daemon\n"
    del private_state


def test_match_shows_both_readings_of_a_choice(
    plugin: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    two_readings(
        monkeypatch,
        {"intent": "probe_green", "alternative": "volume_step", "language": "es"},
        {"dir": "-"},
    )
    monkeypatch.setattr(cli, "build_builtins", returning(BUILTINS))
    result = CliRunner().invoke(cli.app, ["match", "bájale a eso", "--plugin", str(plugin)])
    assert result.exit_code == 0
    assert result.stdout == (
        "choice  the daemon would ask which one\n"
        "\noption 1\n"
        "intent  probe_green [green] (es)\n"
        "layer   llm\n"
        "argv    ['true']\n"
        "\noption 2\n"
        "intent  volume_step [green] (es)\n"
        "layer   llm\n"
        "slots   dir=-\n"
        "argv    ['wpctl', 'set-volume', '-l', '1.0', '@DEFAULT_AUDIO_SINK@', '5%-']\n"
    )


# --- questions (ask_general, D-070) -----------------------------------------------------

A_QUESTION: Json = {"intent": "ask_general", "alternative": "none", "language": "en"}


def test_run_prints_the_answer_to_a_question(
    plugin: Path, monkeypatch: pytest.MonkeyPatch, private_state: Path
) -> None:
    agent = ScriptedChat({"answer": "15% of 80 is 12."})
    scripted_models(monkeypatch, ScriptedChat(A_QUESTION), agent)
    notifier = ScriptedNotifier(None)
    result = invoke(plugin, "what's 15% of 80", monkeypatch, notifier)
    assert (result.exit_code, result.stdout) == (0, "answer  ask_general: 15% of 80 is 12.\n")
    assert notifier.calls == [("what's 15% of 80", "15% of 80 is 12.")]
    [(_, text, _)] = agent.calls
    assert text == "what's 15% of 80"
    del private_state


def test_run_without_an_agent_layer_fails_a_question(
    plugin: Path, monkeypatch: pytest.MonkeyPatch, private_state: Path
) -> None:
    scripted_models(monkeypatch, ScriptedChat(A_QUESTION))
    result = invoke(plugin, "what's 15% of 80", monkeypatch, ScriptedNotifier())
    assert result.exit_code == 4
    assert "no agent model: [layers.agent] is off or has no provider" in result.stderr
    del private_state


def test_match_names_a_question_without_asking_the_agent(
    plugin: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scripted_models(monkeypatch, ScriptedChat(A_QUESTION), ScriptedChat())
    monkeypatch.setattr(cli, "build_builtins", returning(BUILTINS))
    result = CliRunner().invoke(cli.app, ["match", "what's 15% of 80", "--plugin", str(plugin)])
    assert result.exit_code == 0
    assert result.stdout == "intent  ask_general [green] (en)\nlayer   llm\nmeta    ask_general\n"


# --- questions about the selection and the screen (D-111) -------------------------------


@pytest.mark.parametrize(
    ("text", "failure"),
    [
        ("qué hay en la pantalla", "no vision model: [layers.vision] is off or has no provider"),
        ("what does this mean", "no agent model: [layers.agent] is off or has no provider"),
    ],
)
def test_run_without_the_layer_fails_and_reads_neither_screen_nor_selection(
    plugin: Path, monkeypatch: pytest.MonkeyPatch, private_state: Path, text: str, failure: str
) -> None:
    def never(*_args: object) -> NoReturn:
        pytest.fail("the screen or the selection was read without a model to ask")

    monkeypatch.setattr(GrimScreen, "capture", never)
    monkeypatch.setattr(WlPasteText, "read", never)
    scripted_models(monkeypatch, ScriptedChat())
    result = invoke(plugin, text, monkeypatch, ScriptedNotifier())
    assert result.exit_code == 4
    assert failure in result.stderr
    del private_state


# --- a plan (act, D-116) -----------------------------------------------------------------

AN_ACT: Json = {"intent": "act", "alternative": "none", "language": "es"}
PROBES = AgentTools(plugins=frozenset({"probe_green", "probe_yellow", "probe_red"}))


class ShownDesktop:
    """The desktop a plan sees, scripted: the real one is never read (D-241)."""

    def now(self) -> Desktop | None:
        return Desktop(OpenWindow("zen", "3", "News"))

    def settle(self, before: Desktop | None, stopped: Callable[[], bool]) -> None:
        pytest.fail(f"no step here opens a window: {before}, {stopped()}")


def planned(monkeypatch: pytest.MonkeyPatch, *turns: Json) -> ScriptedChat:
    """The slot LLM routes to `act`; the agent model, returned, answers `turns`."""
    monkeypatch.setattr(cli, "build_plan_desktop", ShownDesktop)
    on = LayerChoice(LayerSettings("ollama", "gemma4"), OLLAMA)
    off = LayerChoice(LayerSettings(), None)
    slot, agent = ScriptedChat(AN_ACT), ScriptedChat(*turns)

    def models(_settings: LiveSettings | None) -> cli.Models:
        return cli.Models(
            LayerModels(lambda: on, lambda _p, _m: slot),
            LayerModels(lambda: on, lambda _p, _m: agent),
            LayerModels(lambda: off, lambda _p, _m: slot),
            LayerModels(lambda: off, lambda _p, _m: slot),
            LayerModels(lambda: off, lambda _p, _m: slot),
            lambda: PROBES,
        )

    monkeypatch.setattr(cli, "_models", models)
    return agent


def test_every_turn_of_a_plan_run_sees_the_desktop(
    plugin: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agent = planned(monkeypatch, {"step": "probe_green", "say": ""}, {"step": "done", "say": "Ya."})
    monkeypatch.setattr(cli, "build_runner", lambda: ScriptedRunner(None))
    result = invoke(plugin, "haz las dos sondas", monkeypatch, ScriptedNotifier(None))
    assert result.exit_code == 0
    assert ["zen, «News», on workspace 3" in text for _, text, _ in agent.calls] == [True, True]


def test_run_carries_out_a_plan_step_by_step(
    plugin: Path, monkeypatch: pytest.MonkeyPatch, private_state: Path
) -> None:
    _ = planned(
        monkeypatch,
        {"step": "probe_green", "say": ""},
        {"step": "probe_yellow", "say": ""},
        {"step": "done", "say": "Hecho."},
    )
    monkeypatch.setattr(cli, "build_runner", lambda: ScriptedRunner(None, None))
    result = invoke(plugin, "haz las dos sondas", monkeypatch, ScriptedNotifier(None, None))
    assert (result.exit_code, result.stdout) == (
        0,
        "step 1  ran probe_green ['true']\nstep 2  ran probe_yellow ['true']\n"
        + "plan    done\nsay     Hecho.\n",
    )
    steps = [(e["intent"], e.get("layer"), e.get("detail")) for e in history(private_state)]
    assert steps == [
        ("probe_green", "agent", "via agent"),
        ("probe_yellow", "agent", "via agent"),
        ("act", "llm", "plan of 2 steps; done"),
    ]


def test_run_goes_on_past_a_failed_step_and_a_stuck_plan_exits_four(
    plugin: Path, monkeypatch: pytest.MonkeyPatch, private_state: Path
) -> None:
    """D-232: the plan reads the failure and chooses again; the same failure again is
    stuck, said as what it tried."""
    _ = planned(
        monkeypatch,
        {"step": "probe_green", "say": ""},
        {"step": "probe_yellow", "say": ""},
        {"step": "probe_green", "say": ""},
    )
    failing = ScriptedRunner(Failure("probe: no"), None, Failure("probe: no again"))
    monkeypatch.setattr(cli, "build_runner", lambda: failing)
    result = invoke(plugin, "haz las dos sondas", monkeypatch, ScriptedNotifier(None, None))
    assert result.exit_code == 4
    assert "step 1  failed probe_green: probe: no" in result.stderr
    assert "step 2  ran probe_yellow ['true']" in result.stdout
    assert "plan    stuck\nsay     No pude terminarlo: probé «" in result.stdout
    assert history(private_state)[-1]["outcome"] == "failed"


def test_run_of_a_plan_that_cannot_exits_four_and_says_why(
    plugin: Path, monkeypatch: pytest.MonkeyPatch, private_state: Path
) -> None:
    """D-246: a plan that gave up is no longer one that is done."""
    _ = planned(monkeypatch, {"step": "cannot", "say": "Nada lo hace."})
    monkeypatch.setattr(cli, "build_runner", ScriptedRunner)
    result = invoke(plugin, "haz las dos sondas", monkeypatch, ScriptedNotifier(None))
    assert (result.exit_code, result.stdout) == (4, "plan    cannot\nsay     Nada lo hace.\n")
    assert history(private_state)[-1]["outcome"] == "failed"


LINK = ControlRole.LINK


class ShownPage:
    """A page scripted: the real accessibility bus is never read (D-246)."""

    def now(self, request: str) -> Page | Failure:
        assert request == "haz las dos sondas"
        return Page("Inicio", "netflix.com", "", (PlacedControl(Control("Dark", LINK)),))

    def settle(self, stopped: Callable[[], bool]) -> None:
        pytest.fail(f"no step here opens a page: {stopped()}")


@pytest.mark.parametrize(
    ("pages", "presser", "read"),
    [
        (ShownPage(), ScriptedPresser(), "link «Dark»"),
        (ShownPage(), None, "link «Dark»"),
        (
            None,
            ScriptedPresser(),
            "look_controls refused: the controls of a window cannot be read here",
        ),
    ],
)
def test_a_plan_looks_at_the_controls_and_is_offered_a_press_only_where_one_can_be_made(
    plugin: Path,
    monkeypatch: pytest.MonkeyPatch,
    pages: ShownPage | None,
    presser: ScriptedPresser | None,
    read: str,
) -> None:
    """D-246, D-249; where nothing can read them the look is refused and the plan goes on."""
    monkeypatch.setattr(f"{__name__}.BUILTINS", replace(BUILTINS, pages=pages, presser=presser))
    agent = planned(
        monkeypatch, {"step": "look_controls", "say": ""}, {"step": "done", "say": "Ya."}
    )
    monkeypatch.setattr(cli, "build_runner", ScriptedRunner)
    result = invoke(plugin, "haz las dos sondas", monkeypatch, ScriptedNotifier(None))
    assert (result.exit_code, result.stdout) == (0, "plan    done\nsay     Ya.\n")
    (system, _, schema), (_, after, then) = agent.calls
    assert '"look_controls"' in json.dumps(schema)
    offered = "press_control" in json.dumps((schema, then)) + system
    assert offered is (pages is not None and presser is not None)
    assert read in after


@pytest.mark.parametrize("found", [None, ModuleSpec("gi", None)])
def test_a_page_s_reader_is_there_only_with_the_gui_extra(
    monkeypatch: pytest.MonkeyPatch, found: ModuleSpec | None
) -> None:
    monkeypatch.setattr(bootstrap, "find_spec", returning(found))
    assert isinstance(build_builtins().pages, FocusedPage) is (found is not None)


def test_run_refuses_a_red_step_it_has_no_session_to_confirm_in(
    plugin: Path, monkeypatch: pytest.MonkeyPatch, private_state: Path
) -> None:
    _ = planned(monkeypatch, {"step": "probe_red", "say": ""})
    monkeypatch.setattr(cli, "build_runner", ScriptedRunner)
    result = invoke(plugin, "reinicia la sonda", monkeypatch, ScriptedNotifier())
    assert result.exit_code == 3
    assert "plan    refused" in result.stdout
    assert "step 1  refused probe_red" in result.stderr
    del private_state


def test_run_keeps_to_dos_in_the_data_dir_and_lists_them(
    plugin: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    said = "añade comprar leche a mis pendientes"
    added = invoke(plugin, said, monkeypatch, ScriptedNotifier(None))
    assert (added.exit_code, added.stdout) == (
        0,
        "ran     todo_add: to-do 1 added\nsaid    Añadido a pendientes: «comprar leche»\n",
    )
    listed = invoke(plugin, "¿qué tengo pendiente?", monkeypatch, ScriptedNotifier(None))
    assert (listed.exit_code, listed.stdout) == (
        0,
        "answer  todo_list: Tienes un pendiente: «comprar leche».\n",
    )
    assert (Path(os.environ["XDG_DATA_HOME"]) / "orfeo" / "todos.db").is_file()


def test_run_with_no_vault_says_how_to_turn_notes_on(
    plugin: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = invoke(plugin, "apunta que el router se reinicia", monkeypatch, ScriptedNotifier())
    assert (result.exit_code, result.stderr) == (
        4,
        "failed  note_add: notes are off: set [notes] vault in config.toml\n",
    )


def test_run_writes_a_note_into_the_vault_config_toml_names(
    plugin: Path, monkeypatch: pytest.MonkeyPatch, private_config: Path, tmp_path: Path
) -> None:
    vault = tmp_path / "vault"
    vault.mkdir()
    config = private_config / "orfeo" / "config.toml"
    config.parent.mkdir()
    _ = config.write_text(f'[notes]\nvault = "{vault}"\n', encoding="utf-8")
    notifier = ScriptedNotifier(None)
    result = invoke(plugin, "apunta que el router se reinicia los martes", monkeypatch, notifier)
    assert (result.exit_code, result.stdout) == (
        0,
        "ran     note_add: wrote a note in the vault\n"
        + "said    Apuntado: «El router se reinicia los martes».\n",
    )
    [written] = (vault / "notes" / "inbox").iterdir()
    assert "el router se reinicia los martes" in written.read_text(encoding="utf-8")
    assert notifier.calls == [("Orfeo", "Apuntado: «El router se reinicia los martes».")]


@pytest.mark.parametrize(
    ("environ", "expected"),
    [
        ({"XDG_DATA_HOME": "/data"}, Path("/data/orfeo")),
        ({}, Path.home() / ".local" / "share" / "orfeo"),
        ({"XDG_DATA_HOME": "relative"}, Path.home() / ".local" / "share" / "orfeo"),
    ],
)
def test_the_data_dir_is_xdg_data_home_else_local_share(
    environ: dict[str, str], expected: Path
) -> None:
    assert data_dir(environ) == expected


def test_without_a_vault_the_note_intents_are_idle_saying_why(plugin: Path) -> None:
    built = cli.build_executor([plugin])
    why = "notes are off: set [notes] vault in config.toml"
    assert (built.notes, built.todos) == (None, None)
    assert {i: built.catalog.why_idle.get(i) for i in ("note_add", "note_search", "todo_add")} == {
        "note_add": why,
        "note_search": why,
        "todo_add": None,
    }


def test_a_link_s_new_window_is_looked_for_where_the_windows_are_listed(plugin: Path) -> None:
    """D-256: without it the window used last is focused, and nothing says so."""
    built = cli.build_executor([plugin])
    assert built.new_windows is not None
    assert built.new_windows.windows is built.windows


def test_run_forgets_a_choice_in_the_daemons_memory_and_match_does_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """D-249."""
    kept = KeptChoice("netflix.com", ChoiceKind.PROFILE, "Marta")
    memory = build_memory()
    assert memory.remember(kept) is None
    monkeypatch.setattr(cli, "build_notifier", lambda: ScriptedNotifier(None))
    said = "olvida mi perfil de Netflix"
    assert CliRunner().invoke(cli.app, ["match", said]).exit_code == 0
    assert memory.choices() == (kept,)
    assert CliRunner().invoke(cli.app, ["run", said]).exit_code == 0
    assert memory.choices() == ()
