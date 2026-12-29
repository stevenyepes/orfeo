"""MCP plugins (D-181) against real files: an `mcp:` manifest and a `plugin.toml` with
`[mcp]`, loaded, checked and assembled. No server is reached: none runs in the gate."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from orfeo.adapters.manifests.yaml_directory import YamlManifestDirectory
from orfeo.adapters.plugins.directory import PluginDirectory
from orfeo.domain.intent import Intent
from orfeo.domain.items import Need
from orfeo.domain.language import Language
from orfeo.domain.mcp import (
    ItemsMap,
    McpAuth,
    McpBinding,
    McpServer,
    NeedMap,
    NeedReader,
    Projection,
    ResultMap,
)
from orfeo.domain.plugins import Plugin
from orfeo.domain.providers import Trust
from orfeo.domain.slots import BoolSlot, TextSlot
from orfeo.entrypoints import cli
from orfeo.entrypoints.bootstrap import build_assembly
from tests.fakes import returning
from tests.integration.test_cli_run import BUILTINS

UNREAD = """\
id: mail_unread
risk: green
mcp:
  tool: list_threads
  args:
    unread: true
    limit: 20
    starred: "{starred}"
    query: "{query}"
  result:
    items: {path: "[*]", id: id, label: "{lastSender}: {subject}", kind: mail.thread}
    reply: {es: "{count} hilos sin leer: {list}", en: "{count} unread threads: {list}"}
    empty: {es: "No tienes correos sin leer.", en: "No unread mail."}
slots:
  starred: {type: bool, optional: true}
  query: {type: text}
templates:
  es: ["correos sin leer de {query}"]
  en: ["unread mail from {query}"]
"""
TOML = """\
name = "mailspring"
[mcp]
url = "http://127.0.0.1:2525/mcp"
timeout_seconds = 8
"""


def plugin_dir(root: Path, toml: str = TOML, manifest: str = UNREAD) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    _ = (root / "plugin.toml").write_text(toml, encoding="utf-8")
    _ = (root / "mail_unread.yaml").write_text(manifest, encoding="utf-8")
    return root


def test_an_mcp_manifest_loads_into_its_binding(tmp_path: Path) -> None:
    _ = (tmp_path / "mail_unread.yaml").write_text(UNREAD, encoding="utf-8")
    (intent,) = YamlManifestDirectory(tmp_path).load().intents
    assert intent == Intent(
        id="mail_unread",
        risk=intent.risk,
        action=McpBinding(
            tool="list_threads",
            args={"unread": True, "limit": 20, "starred": "{starred}", "query": "{query}"},
            result=ResultMap(
                items=ItemsMap(
                    path="[*]", id="id", label="{lastSender}: {subject}", kind="mail.thread"
                ),
                reply={
                    Language.ES: "{count} hilos sin leer: {list}",
                    Language.EN: "{count} unread threads: {list}",
                },
                empty={
                    Language.ES: "No tienes correos sin leer.",
                    Language.EN: "No unread mail.",
                },
            ),
        ),
        slots={"starred": BoolSlot(name="starred"), "query": TextSlot(name="query")},
        templates=intent.templates,
        optional=frozenset({"starred"}),
    )
    assert isinstance(intent.action, McpBinding)
    assert intent.action.result.external


def test_answer_model_and_external_false_are_read(tmp_path: Path) -> None:
    manifest = (
        "id: mail_stats\nrisk: green\nexamples: {es: ['¿cuántos correos?'], en: ['mail stats?']}\n"
        + "mcp: {tool: email_stats, result: {answer: model, external: false}}\n"
    )
    _ = (tmp_path / "mail_stats.yaml").write_text(manifest, encoding="utf-8")
    (intent,) = YamlManifestDirectory(tmp_path).load().intents
    assert intent.action == McpBinding(
        tool="email_stats", result=ResultMap(answer=True, external=False)
    )


@pytest.mark.parametrize(
    ("body", "problems"),
    [
        (
            "run: [echo]\nmcp: {tool: t}\n",
            ["<root>: Value error, exactly one of 'run', 'handler', 'meta' or 'mcp' is required"],
        ),
        (
            "mcp: {tool: t, args: {when: 2026-01-01}, result: {answer: yes, colour: red}}\n",
            [
                "mcp.args.when: input was not a valid JSON value",
                "mcp.result.answer: Input should be 'model'",
                "mcp.result.colour: Extra inputs are not permitted",
            ],
        ),
        (
            "slots: {q: {type: text}}\n"
            + "mcp: {tool: t, args: {a: 'x {q}', b: .inf}, result: {answer: model,"
            + " reply: {es: x}}}\n",
            [
                'mcp.args.a: a slot fills a whole argument, "{slot}", never part of one',
                "mcp.args.b: must be a finite number",
                "mcp.result: answer and reply exclude each other",
                "mcp.result.reply: missing for en",
                "mcp: slot 'q' fills no argument",
            ],
        ),
    ],
)
def test_every_problem_of_an_mcp_manifest_is_reported(
    tmp_path: Path, body: str, problems: list[str]
) -> None:
    head = "id: mail_x\nrisk: green\nexamples: {es: ['x'], en: ['x']}\n"
    _ = (tmp_path / "mail_x.yaml").write_text(head + body, encoding="utf-8")
    loaded = YamlManifestDirectory(tmp_path).load()
    assert loaded.intents == []
    found = [problem.message for problem in loaded.problems]
    assert len(found) == len(problems), found
    for message, problem in zip(found, problems, strict=True):
        assert message.startswith(problem)


LISTING = """\
id: mail_x
risk: green
examples: {es: ['x'], en: ['x']}
mcp:
  tool: search_mail
  result:
    items:
      path: "[*]"
      id: id
      label: "{subject}"
      kind: mail.thread
      need: {reader: {version: lastMessageReceivedTimestamp}}
    reply: {es: "{count} sin leer.", en: "{count} unread."}
    reply_needs: {es: "{count} sin leer. {needs} {asking}", en: "{count} unread. {needs} {asking}"}
"""
READ = """\
id: mail_x
risk: green
slots: {thread: {type: ref, kind: mail.thread}}
examples: {es: ['x'], en: ['x']}
mcp:
  tool: get_thread
  args: {threadId: "{thread}"}
  result:
    answer: read
    text: {path: "messages[*]", each: "{from.0.name}: {body}", html: [body], last: 1}
    glance: {path: "messages[*]", each: "{from.0.name}: {snippet}", last: 1}
acts_on: mail.thread
role: read
"""


def _binding(tmp_path: Path, manifest: str) -> McpBinding:
    _ = (tmp_path / "mail_x.yaml").write_text(manifest, encoding="utf-8")
    loaded = YamlManifestDirectory(tmp_path).load()
    assert loaded.problems == []
    (intent,) = loaded.intents
    assert isinstance(intent.action, McpBinding)
    return intent.action


def test_a_listing_s_reader_and_reply_needs_are_read(tmp_path: Path) -> None:
    result = _binding(tmp_path, LISTING).result
    assert result.items is not None
    assert result.items.need == NeedReader(version="lastMessageReceivedTimestamp")
    assert result.reply_needs == {
        Language.ES: "{count} sin leer. {needs} {asking}",
        Language.EN: "{count} unread. {needs} {asking}",
    }


def test_a_need_map_and_a_need_for_all_are_still_read(tmp_path: Path) -> None:
    mapped = LISTING.replace(
        "need: {reader: {version: lastMessageReceivedTimestamp}}",
        "need: {field: status, values: {open: do}, otherwise: none}",
    ).replace("    reply_needs:", "    #")
    items = _binding(tmp_path, mapped).result.items
    assert items is not None
    assert items.need == NeedMap(field="status", values={"open": Need.DO}, otherwise=Need.NONE)
    same = mapped.replace(
        "need: {field: status, values: {open: do}, otherwise: none}", "need: read"
    )
    items = _binding(tmp_path, same).result.items
    assert items is not None
    assert items.need is Need.READ


def test_a_read_intent_s_glance_is_read_like_its_text(tmp_path: Path) -> None:
    result = _binding(tmp_path, READ).result
    assert result.glance == Projection(path="messages[*]", each="{from.0.name}: {snippet}", last=1)
    assert result.text == Projection(
        path="messages[*]", each="{from.0.name}: {body}", html=("body",), last=1
    )


@pytest.mark.parametrize(
    ("manifest", "problems"),
    [
        (
            LISTING.replace("version: lastMessageReceivedTimestamp", "version: v, every: 5m"),
            ["mcp.result.items.need.reader.reader.every: Extra inputs are not permitted"],
        ),
        (
            READ.replace("last: 1}\n    glance", "last: 1}\n    glances"),
            ["mcp.result.glances: Extra inputs are not permitted"],
        ),
        (
            READ.replace('{snippet}", last: 1}', '{snippet}", last: 1, colour: red}'),
            ["mcp.result.glance.colour: Extra inputs are not permitted"],
        ),
        (
            READ.replace("role: read", "role: explain"),
            ["mcp.result.glance: only for an intent of role read"],
        ),
        (
            LISTING.replace('sin leer. {needs} {asking}"', 'sin leer. {needs} {subject}"'),
            ["mcp.result.reply_needs.es: {subject} is not one of"],
        ),
        (
            LISTING.replace(
                "need: {reader: {version: lastMessageReceivedTimestamp}}", "need: read"
            ),
            ["mcp.result.reply_needs: only with reply and items.need.reader"],
        ),
    ],
)
def test_every_problem_of_a_reader_or_a_glance_is_reported(
    tmp_path: Path, manifest: str, problems: list[str]
) -> None:
    _ = (tmp_path / "mail_x.yaml").write_text(manifest, encoding="utf-8")
    loaded = YamlManifestDirectory(tmp_path).load()
    assert loaded.intents == []
    found = [problem.message for problem in loaded.problems]
    assert len(found) == len(problems), found
    for message, problem in zip(found, problems, strict=True):
        assert message.startswith(problem), found


def test_a_plugin_toml_may_declare_only_a_server(tmp_path: Path) -> None:
    root = plugin_dir(tmp_path / "mail")
    assert PluginDirectory(root, enabled=True).load().plugin == Plugin(
        "mailspring",
        str(root),
        (),
        enabled=True,
        mcp=McpServer(url="http://127.0.0.1:2525/mcp", timeout_seconds=8),
    )


def test_oauth_and_its_scopes_are_read(tmp_path: Path) -> None:
    toml = (
        'name = "demeteo"\n[mcp]\nurl = "http://127.0.0.1:8765/mcp"\nauth = "oauth"\n'
        + 'scopes = ["read", "spend"]\n'
    )
    _ = (tmp_path / "plugin.toml").write_text(toml, encoding="utf-8")
    plugin = PluginDirectory(tmp_path).declared()
    assert isinstance(plugin, Plugin)
    assert plugin.mcp == McpServer(
        url="http://127.0.0.1:8765/mcp", auth=McpAuth.OAUTH, scopes=("read", "spend")
    )


def test_every_problem_of_an_mcp_table_is_reported_and_no_token_is_echoed(
    tmp_path: Path,
) -> None:
    toml = (
        'name = "mail"\n[mcp]\nurl = "http://mail.lan/mcp"\nauth = "none"\n'
        + 'token = "sk.live.123"\ntimeout_seconds = 0\n'
    )
    _ = (tmp_path / "plugin.toml").write_text(toml, encoding="utf-8")
    problems = PluginDirectory(tmp_path).declared()
    assert isinstance(problems, list)
    assert [problem.message for problem in problems] == [
        "mcp.url: 'mail.lan' is not this machine, but network.reaches is 'local'; say 'lan'"
        + " or 'cloud'",
        "mcp.token: only with auth 'bearer'",
        "mcp.token: must name a key of [settings] secrets, whose reference config.toml gives;"
        + " never a reference or the token itself",
        "mcp.timeout_seconds must be over 0 and at most 30",
    ]
    assert all("sk.live" not in str(problem) for problem in problems)


def test_an_unknown_auth_is_a_shape_problem(tmp_path: Path) -> None:
    toml = 'name = "mail"\n[mcp]\nurl = "http://127.0.0.1/mcp"\nauth = "basic"\n'
    _ = (tmp_path / "plugin.toml").write_text(toml, encoding="utf-8")
    problems = PluginDirectory(tmp_path).declared()
    assert isinstance(problems, list)
    assert [problem.message for problem in problems] == [
        "mcp.auth: Input should be 'none', 'oauth' or 'bearer'"
    ]


def test_an_enabled_plugin_s_mcp_intent_is_assembled_idle_until_pinned(tmp_path: Path) -> None:
    root = plugin_dir(tmp_path / "mail")
    assembly = build_assembly((), BUILTINS, enabled=[str(root)])
    assert "mail_unread" in assembly.catalog
    assert "mail_unread" in assembly.catalog.idle
    plugin = assembly.mcp["mail_unread"]
    assert (plugin.name, plugin.reaches) == ("mailspring", Trust.LOCAL)
    assert [(skip.shown, skip.reason) for skip in assembly.skipped] == [
        ("mail_unread (mcp mailspring:list_threads)", "not pinned: run orfeo mcp pin mailspring")
    ]


def test_a_pinned_mcp_intent_is_assembled_idle_until_checked(tmp_path: Path) -> None:
    root = plugin_dir(tmp_path / "mail")
    pin = "sha256:" + "0" * 64
    _ = (root / "mcp.lock.json").write_text(f'{{"list_threads": "{pin}"}}', encoding="utf-8")
    assembly = build_assembly((), BUILTINS, enabled=[str(root)])
    assert "mail_unread" in assembly.catalog.idle
    assert [(skip.shown, skip.reason) for skip in assembly.skipped] == [
        ("mail_unread (mcp mailspring:list_threads)", "not checked against its server yet")
    ]


def test_an_untrusted_lock_says_why_its_intents_are_idle(tmp_path: Path) -> None:
    root = plugin_dir(tmp_path / "mail")
    _ = (root / "mcp.lock.json").write_text('{"list_threads": "md5:1"}', encoding="utf-8")
    assembly = build_assembly((), BUILTINS, enabled=[str(root)])
    assert [skip.reason for skip in assembly.skipped] == [
        "mcp.lock.json: list_threads: 'md5:1' is not 'sha256:' and 64 hex digits"
    ]


def test_catalog_check_names_an_mcp_intent_it_will_not_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = plugin_dir(tmp_path / "mail")
    monkeypatch.setattr(cli, "build_builtins", returning(BUILTINS))
    result = CliRunner().invoke(cli.app, ["catalog", "check", "--plugin", str(root)])
    assert result.exit_code == 0
    assert result.stdout.splitlines()[0] == (
        f"skipped mail_unread (mcp mailspring:list_threads): {root} is not in [plugins] enabled"
    )


def test_catalog_check_reports_every_problem_of_an_mcp_plugin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bad = UNREAD.replace('    query: "{query}"\n', '    query: "from {query}"\n')
    root = plugin_dir(tmp_path / "mail", TOML.replace("127.0.0.1", "10.0.0.2"), bad)
    monkeypatch.setattr(cli, "build_builtins", returning(BUILTINS))
    result = CliRunner().invoke(cli.app, ["catalog", "check", "--plugin", str(root)])
    assert result.exit_code == 1
    assert result.stderr.splitlines() == [
        f"{root / 'mail_unread.yaml'}: mcp.args.query: a slot fills a whole argument,"
        + ' "{slot}", never part of one',
        f"{root / 'mail_unread.yaml'}: mcp: slot 'query' fills no argument",
        f"{root / 'plugin.toml'}: mcp.url: '10.0.0.2' is not this machine, but"
        + " network.reaches is 'local'; say 'lan' or 'cloud'",
    ]


def test_match_shows_the_tool_and_its_arguments_without_a_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = plugin_dir(tmp_path / "mail")
    monkeypatch.setattr(cli, "build_builtins", returning(BUILTINS))
    result = CliRunner().invoke(cli.app, ["match", "unread mail from Ana", "--plugin", str(root)])
    assert result.exit_code == 0
    assert (
        'mcp     list_threads {"unread": true, "limit": 20, "query": "Ana"}'
        in result.stdout.splitlines()
    )
