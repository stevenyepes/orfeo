"""Plugin handlers in a process of their own (D-119), against real processes and files."""

import json
import os
import re
import sys
import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

from orfeo.adapters.config.toml_files import TomlConfig
from orfeo.adapters.plugins.directory import PluginDirectory
from orfeo.adapters.plugins.process import STDOUT_LIMIT, PluginProcess
from orfeo.adapters.plugins.schema import NetworkDoc
from orfeo.application.execute import Answered, Executor, Ran
from orfeo.application.ports import ConfigProblem, Failure, Reply, Steps
from orfeo.domain.catalog import Match
from orfeo.domain.config import Config
from orfeo.domain.intent import Handler
from orfeo.domain.plugins import Plugin
from orfeo.domain.providers import DataKind, Privacy, Trust
from orfeo.domain.session import Session
from orfeo.domain.slots import IntSlot
from orfeo.domain.trouble import PluginFault, PluginTrouble
from orfeo.entrypoints import cli
from orfeo.entrypoints.bootstrap import build_assembly, build_matcher
from tests.factories import make_intent
from tests.fakes import (
    ManualClock,
    MemoryHistory,
    NoMisroutes,
    NoPicks,
    ScriptedNotifier,
    ScriptedRunner,
    returning,
)
from tests.integration.test_cli_run import BUILTINS

DEMO = Path(__file__).parents[2] / "contrib" / "demo-plugin"
NOTE = make_intent(
    "demo_note",
    action=Handler("demo:note"),
    slots={"n": IntSlot(name="n", minimum=1, maximum=9)},
    templates={},
)
MATCH = Match(NOTE, {"n": 3}, "es")


def plugin_with(root: Path, body: str, *, timeout: float = 5.0) -> Plugin:
    """A plugin whose handler is `body`, a Python script run by this interpreter."""
    _ = (root / "h.py").write_text(f"import json, os, sys, time\n{body}\n", encoding="utf-8")
    return Plugin("demo", str(root), (sys.executable, "h.py"), timeout, enabled=True)


def answering(root: Path, answer: object) -> PluginProcess:
    return PluginProcess(plugin_with(root, f"print(json.dumps({answer!r}))"), "demo:note")


def test_the_handler_reads_the_match_on_stdin_and_its_argv_comes_back(tmp_path: Path) -> None:
    body = 'print(json.dumps({"argv": ["echo", sys.stdin.read()]}))'
    plugin = plugin_with(tmp_path, body)
    resolved = PluginProcess(plugin, "demo:note", {"city": "Cali"}).resolve(MATCH)
    assert isinstance(resolved, tuple)
    assert resolved[0] == "echo"
    assert json.loads(resolved[1]) == {
        "protocol": 1,
        "handler": "demo:note",
        "intent": "demo_note",
        "lang": "es",
        "layer": "template",
        "slots": {"n": 3},
        "settings": {"city": "Cali"},
    }


@pytest.mark.parametrize(
    ("answer", "resolved"),
    [
        ({"steps": [["a", "1"], ["b"]], "summary": "two"}, Steps((("a", "1"), ("b",)), "two")),
        ({"reply": "hola", "toast": "…"}, Reply("hola", "…")),
        ({"reply": "hola"}, Reply("hola")),
        ({"error": "no such\n  note"}, Failure("plugin demo: no such note")),
        ({"error": "x" * 200}, Failure(f"plugin demo: {'x' * 119}…")),
    ],
)
def test_every_kind_of_answer_mirrors_a_built_in_handler_s(
    tmp_path: Path, answer: object, resolved: object
) -> None:
    assert answering(tmp_path, answer).resolve(MATCH) == resolved


BAD = Failure("plugin demo: its handler gave no valid answer")


def test_a_plugin_s_error_is_said_in_its_own_words(tmp_path: Path) -> None:
    resolved = answering(tmp_path, {"error": "No encuentro\n  esa ciudad."}).resolve(MATCH)
    assert isinstance(resolved, Failure)
    assert (str(resolved), resolved.said) == (
        "plugin demo: No encuentro esa ciudad.",
        "No encuentro esa ciudad.",
    )


@pytest.mark.parametrize(
    ("answer", "problems"),
    [
        ("not json", ["Invalid JSON"]),
        ({"argv": ["true"], "risk": "green"}, ["risk: Extra inputs are not permitted"]),
        ({}, ["exactly one of argv, steps, reply, error; got none"]),
        (
            {"argv": [], "reply": " ", "summary": "s"},
            [
                "exactly one of argv, steps, reply, error; got ['argv', 'reply']",
                "summary: only with steps",
                "argv: must start with a program",
                "reply: must not be empty",
            ],
        ),
        ({"steps": [["ok"], ["x\0y"]]}, ["steps.1: must not contain NUL"]),
        ({"steps": []}, ["steps: must not be empty"]),
        ({"argv": ["true"], "toast": "t"}, ["toast: only with reply"]),
        ({"argv": "true"}, ["argv: Input should be a valid array"]),
        ({"reply": "x" * 2001, "toast": "t"}, ["reply: longer than 2000 characters"]),
    ],
)
def test_a_bad_answer_is_a_short_failure_and_every_problem_is_logged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, answer: object, problems: list[str]
) -> None:
    """A plugin cannot name a risk: an answer with one is no answer (D-119)."""
    if isinstance(answer, str):
        process = PluginProcess(plugin_with(tmp_path, f"print({answer!r})"), "demo:note")
    else:
        process = answering(tmp_path, answer)
    resolved = process.resolve(MATCH)
    assert resolved == BAD
    assert isinstance(resolved, Failure)
    assert resolved.told == PluginTrouble("demo", PluginFault.FAILED)
    for problem in problems:
        assert problem in caplog.text


def test_a_crash_is_a_short_failure_and_its_stderr_goes_to_the_log_only(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    process = PluginProcess(plugin_with(tmp_path, "raise SystemExit('secret detail')"), "demo:x")
    resolved = process.resolve(MATCH)
    assert resolved == Failure("plugin demo: its handler failed (exit 1)")
    assert isinstance(resolved, Failure)
    assert resolved.told == PluginTrouble("demo", PluginFault.FAILED)
    assert "plugin demo: demo:x stderr: secret detail" in caplog.text


def test_only_the_end_of_a_long_stderr_is_logged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    body = "sys.stderr.write('a' * 5000 + 'END'); print(json.dumps({'reply': 'ok'}))"
    assert PluginProcess(plugin_with(tmp_path, body), "demo:x").resolve(MATCH) == Reply("ok")
    assert "stderr: " + "a" * 1997 + "END" in caplog.text
    assert "a" * 1999 not in caplog.text


def test_a_handler_that_hangs_is_killed_at_its_timeout(tmp_path: Path) -> None:
    plugin = plugin_with(tmp_path, "time.sleep(30)", timeout=0.3)
    resolved = PluginProcess(plugin, "demo:x").resolve(MATCH)
    assert resolved == Failure("plugin demo: its handler took over 0.3 s")
    assert isinstance(resolved, Failure)
    assert resolved.told == PluginTrouble("demo", PluginFault.NOT_RESPONDING)


def running(pid: int) -> bool:
    """Neither gone nor a zombie waiting for whoever reaps it."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except FileNotFoundError:
        return False
    return stat.rsplit(")", 1)[1].split()[0] != "Z"


def test_a_handler_that_hangs_is_killed_with_what_it_started(tmp_path: Path) -> None:
    body = (
        "import subprocess\n"
        "child = subprocess.Popen(['sleep', '30'])\n"
        "open('child.pid', 'w').write(str(child.pid))\n"
        "time.sleep(30)"
    )
    plugin = plugin_with(tmp_path, body, timeout=0.5)
    assert PluginProcess(plugin, "demo:x").resolve(MATCH) == Failure(
        "plugin demo: its handler took over 0.5 s"
    )
    pid = int((tmp_path / "child.pid").read_text(encoding="utf-8"))
    for _ in range(100):
        if not running(pid):
            return
        time.sleep(0.02)
    os.kill(pid, 9)
    pytest.fail("the handler's own child outlived it")


def test_a_program_that_cannot_start_is_a_short_failure(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    plugin = Plugin("demo", str(tmp_path), ("./missing-python", "h.py"), enabled=True)
    resolved = PluginProcess(plugin, "demo:x").resolve(MATCH)
    assert resolved == Failure("plugin demo: its handler cannot start")
    assert isinstance(resolved, Failure)
    assert resolved.told == PluginTrouble("demo", PluginFault.UNAVAILABLE)
    assert "missing-python" in caplog.text


def test_an_answer_too_long_to_be_one_is_refused(tmp_path: Path) -> None:
    body = f"print(json.dumps({{'reply': 'ok'}}) + ' ' * {STDOUT_LIMIT})"
    assert PluginProcess(plugin_with(tmp_path, body), "demo:x").resolve(MATCH) == BAD


def test_a_relative_program_is_the_plugin_s_own_and_runs_in_its_directory(
    tmp_path: Path,
) -> None:
    """A plugin's venv: `.venv/bin/python`, relative to the plugin, not to Orfeo."""
    (tmp_path / ".venv" / "bin").mkdir(parents=True)
    (tmp_path / ".venv" / "bin" / "python").symlink_to(sys.executable)
    _ = (tmp_path / "h.py").write_text(
        "import json, os\nprint(json.dumps({'reply': os.getcwd()}))\n", encoding="utf-8"
    )
    plugin = Plugin("demo", str(tmp_path), (".venv/bin/python", "h.py"), enabled=True)
    assert PluginProcess(plugin, "demo:x").resolve(MATCH) == Reply(str(tmp_path))


def test_orfeo_s_own_python_setup_stays_out_of_the_plugin_s(tmp_path: Path) -> None:
    keys = "('PATH', 'VIRTUAL_ENV', 'PYTHONPATH', 'PYTHONHOME', 'HOME')"
    seen = f"' '.join(k + '=' + os.environ.get(k, '-') for k in {keys})"
    body = f"print(json.dumps({{'reply': {seen}}}))"
    environ = {
        "PATH": f"/orfeo/.venv/bin{os.pathsep}/usr/bin",
        "VIRTUAL_ENV": "/orfeo/.venv",
        "PYTHONPATH": "/orfeo/src",
        "PYTHONHOME": "/orfeo",
        "HOME": "/home/someone",
    }
    process = PluginProcess(plugin_with(tmp_path, body), "demo:x", environ=environ)
    assert process.resolve(MATCH) == Reply(
        "PATH=/usr/bin VIRTUAL_ENV=- PYTHONPATH=- PYTHONHOME=- HOME=/home/someone"
    )


# --- plugin.toml -------------------------------------------------------------------------

MANIFEST = "id: demo_x\nrisk: green\ntemplates: {es: [equis], en: [ex]}\nhandler: demo:x\n"
TOML = 'name = "demo"\n[handler]\ncommand = [".venv/bin/python", "h.py"]\ntimeout_seconds = 2\n'


def test_a_plugin_toml_declares_the_plugin_and_whether_it_may_run(tmp_path: Path) -> None:
    _ = (tmp_path / "demo_x.yaml").write_text(MANIFEST, encoding="utf-8")
    _ = (tmp_path / "plugin.toml").write_text(TOML, encoding="utf-8")
    hidden = tmp_path / ".venv" / "lib"
    hidden.mkdir(parents=True)
    _ = (hidden / "package.yaml").write_text("not: a manifest\n", encoding="utf-8")
    loaded = PluginDirectory(tmp_path, enabled=True).load()
    assert [i.id for i in loaded.intents] == ["demo_x"]
    assert loaded.problems == []
    assert loaded.plugin == Plugin(
        "demo", str(tmp_path), (".venv/bin/python", "h.py"), 2.0, enabled=True
    )


def test_a_directory_without_plugin_toml_has_manifests_only(tmp_path: Path) -> None:
    _ = (tmp_path / "demo_x.yaml").write_text(MANIFEST, encoding="utf-8")
    loaded = PluginDirectory(tmp_path, enabled=True).load()
    assert ([i.id for i in loaded.intents], loaded.problems, loaded.plugin) == (
        ["demo_x"],
        [],
        None,
    )


@pytest.mark.parametrize(
    ("text", "problems"),
    [
        ("name = ", ["unreadable: "]),
        ('name = "demo"\nrisk = "green"\n', ["risk: Extra inputs"]),
        ('name = "demo"\n', ["handler.command must name a program, or [mcp] a server"]),
        (
            'name = "orfeo"\n[handler]\ncommand = []\ntimeout_seconds = 60\n',
            [
                "name 'orfeo' is the built-in handlers'",
                "handler.command must name a program, or [mcp] a server",
                "handler.timeout_seconds must be over 0 and at most 30",
            ],
        ),
    ],
)
def test_every_problem_of_a_plugin_toml_is_reported(
    tmp_path: Path, text: str, problems: list[str]
) -> None:
    _ = (tmp_path / "demo_x.yaml").write_text(MANIFEST, encoding="utf-8")
    _ = (tmp_path / "plugin.toml").write_text(text, encoding="utf-8")
    loaded = PluginDirectory(tmp_path).load()
    assert loaded.plugin is None
    assert len(loaded.problems) == len(problems)
    for found, problem in zip(loaded.problems, problems, strict=True):
        assert found.location == str(tmp_path / "plugin.toml")
        assert problem in found.message


def test_without_network_a_plugin_reaches_only_this_machine(tmp_path: Path) -> None:
    _ = (tmp_path / "plugin.toml").write_text(TOML, encoding="utf-8")
    plugin = PluginDirectory(tmp_path).load().plugin
    assert plugin is not None
    assert (plugin.reaches, plugin.sends) == (Trust.LOCAL, ())


def test_network_declares_how_far_and_what_else_it_sends(tmp_path: Path) -> None:
    text = TOML + '[network]\nreaches = "cloud"\nsends = ["clipboard"]\n'
    _ = (tmp_path / "plugin.toml").write_text(text, encoding="utf-8")
    assert PluginDirectory(tmp_path).declared() == Plugin(
        "demo",
        str(tmp_path),
        (".venv/bin/python", "h.py"),
        2.0,
        reaches=Trust.CLOUD,
        sends=(DataKind.CLIPBOARD,),
    )


def test_every_bad_network_value_is_reported(tmp_path: Path) -> None:
    text = TOML + '[network]\nreaches = "internet"\nsends = ["plugin", "secrets"]\nhost = "x"\n'
    _ = (tmp_path / "plugin.toml").write_text(text, encoding="utf-8")
    found = PluginDirectory(tmp_path).declared()
    assert isinstance(found, list)
    messages = [problem.message for problem in found]
    assert len(messages) == 3
    assert messages[0].startswith("network.reaches: Input should be 'local', 'lan' or 'cloud'")
    assert messages[1].startswith("network.sends.1: Input should be 'audio'")
    assert messages[2] == "network.host: Extra inputs are not permitted"


def test_a_plugin_toml_names_every_data_kind_there_is() -> None:
    every = [kind.value for kind in DataKind]
    assert NetworkDoc.model_validate({"sends": every}).sends == every


def test_the_demo_plugin_declares_it_reaches_only_this_machine() -> None:
    plugin = PluginDirectory(DEMO).declared()
    assert isinstance(plugin, Plugin)
    assert plugin.reaches is Trust.LOCAL
    assert '[network]\nreaches = "local"' in (DEMO / "plugin.toml").read_text(encoding="utf-8")


# --- config.toml [plugins] ---------------------------------------------------------------


def test_enabled_plugins_are_paths_from_config_toml_s_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", "/home/someone")
    path = tmp_path / "config.toml"
    _ = path.write_text(
        '[plugins]\nenabled = ["plugins/demo", "~/demeteo", "/opt/x"]\n', encoding="utf-8"
    )
    config = TomlConfig(path).load()
    assert isinstance(config, Config)
    assert config.plugins == (str(tmp_path / "plugins/demo"), "/home/someone/demeteo", "/opt/x")


def test_an_empty_plugin_path_is_a_config_problem(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    _ = path.write_text('[plugins]\nenabled = [" "]\n', encoding="utf-8")
    assert TomlConfig(path).load() == [
        ConfigProblem(str(path), "plugins.enabled: a path must not be empty")
    ]


# --- the demo plugin, end to end ---------------------------------------------------------


def enable(config_home: Path, *paths: Path) -> None:
    (config_home / "orfeo").mkdir(exist_ok=True)
    listed = ", ".join(f'"{path}"' for path in paths)
    _ = (config_home / "orfeo" / "config.toml").write_text(
        f"[plugins]\nenabled = [{listed}]\n", encoding="utf-8"
    )


def test_catalog_check_names_the_handlers_it_skips(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "build_builtins", returning(BUILTINS))
    result = CliRunner().invoke(cli.app, ["catalog", "check", "--plugin", str(DEMO)])
    assert result.exit_code == 0
    *skipped, ok = result.stdout.splitlines()
    assert skipped == [
        f"skipped demo:{name}: {DEMO} is not in [plugins] enabled"
        for name in ("dice", "note", "unnote")
    ]
    assert re.fullmatch(r"\d+ intents OK", ok)


def test_an_enabled_plugin_loads_without_plugin_and_skips_nothing(
    monkeypatch: pytest.MonkeyPatch, private_config: Path
) -> None:
    enable(private_config, DEMO)
    monkeypatch.setattr(cli, "build_builtins", returning(BUILTINS))
    result = CliRunner().invoke(cli.app, ["catalog", "check", "--plugin", str(DEMO)])
    assert result.exit_code == 0
    assert re.fullmatch(r"\d+ intents OK\n", result.stdout)
    shown = CliRunner().invoke(cli.app, ["match", "roll a 20 sided die"])
    assert shown.exit_code == 0
    assert re.search(r"^reply   You rolled a (\d|1\d|20)$", shown.stdout, re.MULTILINE)


def test_a_plugin_passed_only_with_plugin_loads_its_intents_which_fail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(cli, "build_builtins", returning(BUILTINS))
    result = CliRunner().invoke(cli.app, ["run", "tira un dado", "--plugin", str(DEMO)])
    assert (result.exit_code, result.stderr) == (
        4,
        "failed  demo_dice: handler not enabled: plugin 'demo' is not in [plugins] enabled\n",
    )


def test_the_demo_plugin_s_argv_runs_under_its_risk_and_its_undo_resolves_too() -> None:
    assembly = build_assembly((), BUILTINS, enabled=[str(DEMO)])
    runner = ScriptedRunner(None, None)
    executor = Executor(
        catalog=assembly.catalog,
        matcher=build_matcher(assembly.catalog, BUILTINS),
        runner=runner,
        notifier=ScriptedNotifier(None, None, None),
        history=MemoryHistory(),
        misroutes=NoMisroutes(),
        picks=NoPicks(),
        clock=ManualClock(),
        handlers=assembly.handlers,
        confirms=True,
    )
    ran = executor.run("nota de prueba", Session())
    assert isinstance(ran.execution, Ran)
    undone = executor.run("deshaz", ran.session)
    assert isinstance(undone.execution, Ran)
    notify = ("notify-send", "--app-name=Orfeo", "--", "Orfeo")
    assert runner.calls == [(*notify, "Nota de prueba del plugin"), (*notify, "Nota deshecha")]
    rolled = executor.run("tira un dado de 6 caras", undone.session).execution
    assert isinstance(rolled, Answered)
    assert re.fullmatch(r"Ha salido un [1-6]", rolled.answer)


# --- the privacy policy over plugins (D-134) ---------------------------------------------

WEATHER_MANIFEST = (
    "id: weather_now\nrisk: green\n"
    + "templates: {es: [qué tiempo hace fuera], en: [weather outside]}\n"
    + "handler: weather:now\n"
)


def cloud_plugin(root: Path) -> Path:
    """A plugin that says it sends to the cloud, and replies when it runs."""
    root.mkdir()
    _ = (root / "weather_now.yaml").write_text(WEATHER_MANIFEST, encoding="utf-8")
    _ = (root / "h.py").write_text(
        'import json\nprint(json.dumps({"reply": "18 grados"}))\n', encoding="utf-8"
    )
    _ = (root / "plugin.toml").write_text(
        f'name = "weather"\n[handler]\ncommand = ["{sys.executable}", "h.py"]\n'
        + '[network]\nreaches = "cloud"\n',
        encoding="utf-8",
    )
    return root


def configure(config_home: Path, text: str) -> Path:
    (config_home / "orfeo").mkdir(exist_ok=True)
    path = config_home / "orfeo" / "config.toml"
    _ = path.write_text(text, encoding="utf-8")
    return path


REFUSED = "plugin 'weather' reaches cloud, but privacy.max_trust.plugin is local"


def test_a_cloud_plugin_is_refused_under_the_default_policy_and_says_so(
    monkeypatch: pytest.MonkeyPatch, private_config: Path, tmp_path: Path
) -> None:
    weather = cloud_plugin(tmp_path / "weather")
    _ = configure(private_config, f'[plugins]\nenabled = ["{weather}"]\n')
    monkeypatch.setattr(cli, "build_builtins", returning(BUILTINS))
    result = CliRunner().invoke(cli.app, ["catalog", "check"])
    assert result.exit_code == 0
    assert result.stdout.splitlines()[0] == f"skipped weather:now: {REFUSED}"
    ran = CliRunner().invoke(cli.app, ["run", "weather outside"])
    assert (ran.exit_code, ran.stderr) == (
        4,
        f"failed  weather_now: handler not allowed: {REFUSED}\n",
    )


def test_a_cloud_plugin_runs_once_allowed_and_its_reply_carries_its_trust(
    tmp_path: Path,
) -> None:
    weather = cloud_plugin(tmp_path / "weather")
    allowed = Privacy({DataKind.PLUGIN: Trust.CLOUD})
    assembly = build_assembly((), BUILTINS, enabled=[str(weather)], privacy=allowed)
    assert assembly.skipped == []
    assert assembly.reaches == {"weather:now": Trust.CLOUD}
    executor = Executor(
        catalog=assembly.catalog,
        matcher=build_matcher(assembly.catalog, BUILTINS),
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(None),
        history=MemoryHistory(),
        misroutes=NoMisroutes(),
        picks=NoPicks(),
        clock=ManualClock(),
        handlers=assembly.handlers,
        reaches=assembly.reaches,
    )
    answered = executor.run("weather outside", Session()).execution
    assert isinstance(answered, Answered)
    assert (answered.answer, answered.trust) == ("18 grados", Trust.CLOUD)


def test_config_check_shows_where_each_plugin_s_data_goes(
    private_config: Path, tmp_path: Path
) -> None:
    weather = cloud_plugin(tmp_path / "weather")
    bare = tmp_path / "bare"
    bare.mkdir()
    text = f'[plugins]\nenabled = ["{DEMO}", "{weather}", "{bare}"]\n'
    path = configure(private_config, text)
    result = CliRunner().invoke(cli.app, ["config", "check"])
    assert result.exit_code == 1
    shown = [line for line in result.stdout.splitlines() if line.startswith("plugins")]
    assert shown == [
        f'plugins.enabled  ["{DEMO}", "{weather}", "{bare}"]',
        f'plugins.demo.root  "{DEMO}"',
        'plugins.demo.reaches  "local"',
        'plugins.demo.sends  ["plugin"]',
        f'plugins.weather.root  "{weather}"',
        'plugins.weather.reaches  "cloud" (refused)',
        'plugins.weather.sends  ["plugin"]',
        f'plugins."{bare}"  manifests only (no plugin.toml)',
    ]
    assert result.stderr.splitlines() == [f"plugins.weather: {REFUSED}; its handlers will not run"]
    _ = path.write_text(text + '[privacy.max_trust]\nplugin = "cloud"\n', encoding="utf-8")
    raised = CliRunner().invoke(cli.app, ["config", "check"])
    assert (raised.exit_code, raised.stderr) == (0, "")
    assert 'plugins.weather.reaches  "cloud"' in raised.stdout.splitlines()


def test_config_check_reports_a_plugin_toml_that_does_not_read(
    private_config: Path, tmp_path: Path
) -> None:
    broken = tmp_path / "broken"
    broken.mkdir()
    _ = (broken / "plugin.toml").write_text(
        'name = "x"\n[handler]\ncommand = ["p"]\n[network]\nreaches = "far"\n', encoding="utf-8"
    )
    _ = configure(private_config, f'[plugins]\nenabled = ["{broken}"]\n')
    result = CliRunner().invoke(cli.app, ["config", "check"])
    assert result.exit_code == 1
    assert f'plugins."{broken}"  plugin.toml has problems' in result.stdout.splitlines()
    assert "network.reaches: Input should be 'local', 'lan' or 'cloud'" in result.stderr


def test_with_no_plugin_enabled_config_check_says_so() -> None:
    result = CliRunner().invoke(cli.app, ["config", "check"])
    assert "plugins.enabled  []" in result.stdout.splitlines()


# --- idle intents (D-151) ----------------------------------------------------------------


def test_a_plugin_s_intents_whose_handlers_will_not_run_are_idle() -> None:
    assembly = build_assembly([DEMO], BUILTINS, enabled=[])
    assert assembly.catalog.idle == {"demo_dice", "demo_note"}
    assert build_assembly([], BUILTINS, enabled=[str(DEMO)]).catalog.idle == frozenset()


def test_the_cheat_sheet_shows_a_plugin_s_intents_only_while_they_can_run(
    private_config: Path,
) -> None:
    idle = CliRunner().invoke(cli.app, ["help", "--lang", "en", "--plugin", str(DEMO)])
    assert idle.exit_code == 0
    assert "demo_dice" not in idle.stdout
    assert "red_test" in idle.stdout
    enable(private_config, DEMO)
    running = CliRunner().invoke(cli.app, ["help", "--lang", "en"])
    assert re.search(r"^demo_dice +roll a die", running.stdout, re.MULTILINE)
