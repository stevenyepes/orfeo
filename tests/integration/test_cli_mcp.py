"""`orfeo mcp tools`, `pin` and `login` (D-181) against a real server from the SDK on
127.0.0.1, with a plugin directory written for it."""

import os
from pathlib import Path

import pytest
from typer.testing import CliRunner

from orfeo.adapters.mcp.lockfile import LOCK_FILE
from orfeo.entrypoints import cli
from tests.integration.mcp_servers import Seen, mail_server, serving, watched

UNREAD = """\
id: mail_unread
risk: green
mcp:
  tool: list_threads
  args: {unread: true, limit: "{count}"}
slots:
  count: {type: int, range: [1, 20]}
templates:
  es: ["mis {count} correos sin leer"]
  en: ["my {count} unread mails"]
"""
READ = """\
id: mail_read
risk: green
mcp:
  tool: read_thread
  args: {id: "{thread}"}
slots:
  thread: {type: ref, kind: mail.thread}
examples:
  es: ["lee el primero"]
  en: ["read the first one"]
"""
WRONG = """\
id: mail_wrong
risk: green
mcp:
  tool: list_threads
  args: {unread: "yes", folder: inbox, limit: 3}
examples:
  es: ["correos raros"]
  en: ["odd mail"]
"""


def plugin_dir(root: Path, url: str, *manifests: str, auth: str = "") -> Path:
    root.mkdir(parents=True, exist_ok=True)
    toml = f'name = "mailspring"\n[mcp]\nurl = "{url}"\n{auth}'
    _ = (root / "plugin.toml").write_text(toml, encoding="utf-8")
    for manifest in manifests:
        name = manifest.split("\n", 1)[0].removeprefix("id: ")
        _ = (root / f"{name}.yaml").write_text(manifest, encoding="utf-8")
    return root


def mcp(*args: str) -> tuple[int, str, str]:
    result = CliRunner().invoke(cli.app, ["mcp", *args])
    return result.exit_code, result.stdout, result.stderr


def test_tools_then_pin_then_tools_again(tmp_path: Path) -> None:
    with serving(lambda _: mail_server().streamable_http_app(stateless_http=True)) as base:
        plugin = plugin_dir(tmp_path / "mail", f"{base}/mcp", UNREAD, READ)
        before = mcp("tools", "mailspring", "--plugin", str(plugin))
        pinned = mcp("pin", "mailspring", "--plugin", str(plugin))
        after = mcp("tools", "mailspring", "--plugin", str(plugin))
    assert before[0] == 0
    assert "unpinned  list_threads(unread?, limit?)  <- mail_unread" in before[1]
    assert "unpinned  read_thread(id)  <- mail_read" in before[1]
    assert "unpinned  fail()" in before[1]
    assert pinned == (0, f"pinned 2 tools in {plugin}: list_threads, read_thread\n", "")
    assert (plugin / LOCK_FILE).is_file()
    assert "pinned    list_threads(unread?, limit?)  <- mail_unread" in after[1]
    assert "pinned    read_thread(id)  <- mail_read" in after[1]


def test_a_tool_changed_on_the_server_shows_changed(tmp_path: Path) -> None:
    with serving(lambda _: mail_server().streamable_http_app(stateless_http=True)) as base:
        plugin = plugin_dir(tmp_path / "mail", f"{base}/mcp", UNREAD)
        assert mcp("pin", "mailspring", "--plugin", str(plugin))[0] == 0
    with serving(
        lambda _: mail_server(limit_maximum=10).streamable_http_app(stateless_http=True)
    ) as base:
        _ = plugin_dir(tmp_path / "mail", f"{base}/mcp")
        code, out, _ = mcp("tools", "mailspring", "--plugin", str(plugin))
    assert code == 0
    assert "changed   list_threads(unread?, limit?)  <- mail_unread" in out


def test_pin_lists_every_problem_and_writes_no_lock(tmp_path: Path) -> None:
    with serving(lambda _: mail_server().streamable_http_app(stateless_http=True)) as base:
        plugin = plugin_dir(tmp_path / "mail", f"{base}/mcp", WRONG, READ)
        code, out, err = mcp("pin", "mailspring", "--plugin", str(plugin))
    assert (code, out) == (1, "")
    assert err.splitlines() == [
        "mail_wrong: mcp.args.folder: the tool takes no argument 'folder'",
    ]
    assert not (plugin / LOCK_FILE).exists()


def test_a_constant_the_schema_refuses_is_a_problem(tmp_path: Path) -> None:
    wrong = WRONG.replace(" folder: inbox,", "")
    with serving(lambda _: mail_server().streamable_http_app(stateless_http=True)) as base:
        plugin = plugin_dir(tmp_path / "mail", f"{base}/mcp", wrong)
        code, _, err = mcp("pin", "mailspring", "--plugin", str(plugin))
    assert code == 1
    assert err.startswith("mail_wrong: mcp.args.unread: unread: 'yes' is not valid under any")
    assert not (plugin / LOCK_FILE).exists()


def test_a_plugin_named_nowhere_or_without_a_server_is_a_problem(tmp_path: Path) -> None:
    assert mcp("tools", "mailspring") == (
        1,
        "",
        "no plugin named 'mailspring' in [plugins] enabled or a --plugin directory\n",
    )
    plain = tmp_path / "plain"
    plain.mkdir()
    _ = (plain / "plugin.toml").write_text(
        'name = "mailspring"\n[handler]\ncommand = ["true"]\n', encoding="utf-8"
    )
    code, _, err = mcp("pin", "mailspring", "--plugin", str(plain))
    assert code == 1
    assert err == f"plugin 'mailspring' ({plain}) has no [mcp] server\n"


def test_an_enabled_plugin_is_found_by_name(tmp_path: Path, private_config: Path) -> None:
    with serving(lambda _: mail_server().streamable_http_app(stateless_http=True)) as base:
        plugin = plugin_dir(tmp_path / "mail", f"{base}/mcp", READ)
        config = private_config / "orfeo" / "config.toml"
        config.parent.mkdir(parents=True)
        _ = config.write_text(f'[plugins]\nenabled = ["{plugin}"]\n', encoding="utf-8")
        code, out, _ = mcp("tools", "mailspring")
    assert code == 0
    assert "unpinned  read_thread(id)  <- mail_read" in out


def test_a_server_that_cannot_be_reached_fails_the_listing(tmp_path: Path) -> None:
    with serving(lambda _: mail_server().streamable_http_app(stateless_http=True)) as base:
        url = f"{base}/mcp"
    plugin = plugin_dir(tmp_path / "mail", url, READ, auth="timeout_seconds = 2\n")
    assert mcp("tools", "mailspring", "--plugin", str(plugin)) == (
        1,
        "",
        f"mcp mailspring: cannot reach {url}\n",
    )


def test_login_is_only_for_an_oauth_server(tmp_path: Path) -> None:
    plugin = plugin_dir(tmp_path / "mail", "http://127.0.0.1:2525/mcp", READ)
    code, _, err = mcp("login", "mailspring", "--plugin", str(plugin))
    assert code == 1
    assert err == "plugin 'mailspring': [mcp] auth is none, not oauth\n"


def test_a_server_that_needs_a_sign_in_says_how_and_is_not_reached(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No sign-in kept (a keyring that has none): the listing names the command."""
    tools = tmp_path / "bin"
    tools.mkdir()
    keyring = tools / "secret-tool"
    _ = keyring.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    keyring.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}{os.environ['PATH']}")
    seen = Seen()
    with serving(
        lambda _: watched(mail_server().streamable_http_app(stateless_http=True), seen)
    ) as base:
        auth = 'auth = "oauth"\nscopes = ["read"]\n'
        plugin = plugin_dir(tmp_path / "mail", f"{base}/mcp", READ, auth=auth)
        listed = mcp("tools", "mailspring", "--plugin", str(plugin))
    assert listed == (1, "", "needs sign-in: orfeo mcp login mailspring\n")
    assert seen.methods == []
