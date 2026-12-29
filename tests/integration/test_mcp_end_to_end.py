"""An MCP intent end to end (D-181): `orfeo run` and `orfeo config check` with a plugin
enabled in config.toml, its tools pinned, against a real server from the SDK on
127.0.0.1, through the real client, lock file and schema check."""

from pathlib import Path

from typer.testing import CliRunner

from orfeo.entrypoints import cli
from tests.integration.mcp_servers import mail_server, serving
from tests.integration.test_cli_mcp import plugin_dir
from tests.integration.test_plugins import configure

UNREAD = """\
id: mail_unread
risk: green
mcp:
  tool: list_threads
  args: {unread: true, limit: "{count}"}
  result:
    items: {path: "[*]", id: id, label: "{lastSender}: {subject}", kind: mail.thread}
    reply: {es: "{count} sin leer: {list}", en: "{count} unread: {list}"}
slots:
  count: {type: int, range: [1, 20]}
templates:
  es: ["mis {count} correos sin leer"]
  en: ["my {count} unread mails"]
"""


def invoke(*args: str) -> tuple[int, str, str]:
    result = CliRunner().invoke(cli.app, list(args))
    return result.exit_code, result.stdout, result.stderr


def test_a_pinned_tool_is_called_and_its_result_said(private_config: Path, tmp_path: Path) -> None:
    with serving(lambda _: mail_server().streamable_http_app(stateless_http=True)) as base:
        plugin = plugin_dir(tmp_path / "mail", f"{base}/mcp", UNREAD)
        _ = configure(private_config, f'[plugins]\nenabled = ["{plugin}"]\n')
        unpinned = invoke("config", "check")
        assert invoke("mcp", "pin", "mailspring")[0] == 0
        pinned = invoke("config", "check")
        ran = invoke("run", "my 1 unread mails")
    assert (
        "plugins.mailspring.mcp.available  0 of 1 available; idle mail_unread: not" in (unpinned[1])
    )
    assert "plugins.mailspring.mcp.available  available (1 intent)" in pinned[1].splitlines()
    assert ran[0] == 0, ran
    assert "1 unread: Ana: Factura de octubre" in ran[1]


def test_a_server_that_is_not_running_leaves_its_intent_idle_and_says_why(
    private_config: Path, tmp_path: Path
) -> None:
    with serving(lambda _: mail_server().streamable_http_app(stateless_http=True)) as base:
        plugin = plugin_dir(tmp_path / "mail", f"{base}/mcp", UNREAD)
        _ = configure(private_config, f'[plugins]\nenabled = ["{plugin}"]\n')
        assert invoke("mcp", "pin", "mailspring")[0] == 0
    checked = invoke("config", "check")
    ran = invoke("run", "my 1 unread mails")
    reason = f"mcp mailspring: cannot reach {base}/mcp"
    assert f"plugins.mailspring.mcp.available  0 of 1 available; idle mail_unread: {reason}" in (
        checked[1].splitlines()
    )
    assert ran == (4, "", f"failed  mail_unread: mcp mailspring:list_threads: {reason}\n")
