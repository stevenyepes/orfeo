"""What an MCP plugin keeps (D-181): its sign-in in the keyring through a fake
`secret-tool`, its pins in `mcp.lock.json`, the schema check that never fetches, and the
OAuth sign-in itself, against the SDK's authorization server on 127.0.0.1."""

import asyncio
import logging
import os
import stat
import time
from pathlib import Path

import httpx
import pytest
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from pydantic import AnyUrl
from starlette.applications import Starlette

from orfeo.adapters.mcp import login
from orfeo.adapters.mcp.client import StreamableHttpMcp
from orfeo.adapters.mcp.lockfile import LockFile
from orfeo.adapters.mcp.login import SignedIn, SignInError, sign_in
from orfeo.adapters.mcp.schema import JsonSchemaCheck
from orfeo.adapters.mcp.tokens import BearerToken, KeyringError, OAuthTokens
from orfeo.application.ports import Failure, SignInNeeded, Unreachable
from orfeo.domain.mcp import McpAuth, McpServer, ToolResult
from tests.integration.mcp_servers import (
    Authority,
    Seen,
    authorized,
    mail_server,
    serving,
    watched,
)

URL = "http://127.0.0.1:8765/mcp"
KEPT = "tok-1"
HIDDEN = "tok-secret-2"
REFRESH = "refresh-3"
VARIABLE = "DEMETEO_TOKEN"
NINE = "tok-9"
TEN = "tok-10"
KEYRING = """\
#!/bin/sh
dir="{store}"
printf '%s\\n' "$*" >> "$dir/argv.log"
command="$1"; shift
[ "$command" = store ] && shift
key=$(printf '%s ' "$@" | sha256sum | cut -c1-16)
case "$command" in
  store) [ -f "$dir/locked" ] && exit 1; cat > "$dir/$key" ;;
  lookup) [ -f "$dir/$key" ] && cat "$dir/$key" || exit 1 ;;
  clear) rm -f "$dir/$key" ;;
esac
"""


@pytest.fixture
def keyring(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A `secret-tool` that keeps each secret in a file of `store`, and logs its argv."""
    tools = tmp_path / "bin"
    store = tmp_path / "keyring"
    tools.mkdir()
    store.mkdir()
    program = tools / "secret-tool"
    _ = program.write_text(KEYRING.format(store=store), encoding="utf-8")
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}{os.environ['PATH']}")
    return store


class Clock:
    def __init__(self, now: float) -> None:
        self.now: float = now

    def __call__(self) -> float:
        return self.now


def keep(tokens: OAuthTokens, token: OAuthToken) -> None:
    asyncio.run(tokens.set_tokens(token))


@pytest.mark.usefixtures("keyring")
def test_a_kept_token_is_read_back_until_it_expires() -> None:
    clock = Clock(1000.0)
    tokens = OAuthTokens("demeteo", URL, clock=clock)
    keep(tokens, OAuthToken(access_token=KEPT, expires_in=3600, scope="read"))
    assert tokens.access_token() == KEPT
    clock.now += 3600 - 10
    assert tokens.access_token() == SignInNeeded("demeteo")


def test_a_token_is_given_to_secret_tool_on_stdin_never_in_its_argv(keyring: Path) -> None:
    tokens = OAuthTokens("demeteo", URL)
    keep(tokens, OAuthToken(access_token=HIDDEN, refresh_token=REFRESH))
    log = (keyring / "argv.log").read_text(encoding="utf-8")
    assert "store --label=Orfeo MCP demeteo token orfeo mcp plugin demeteo" in log
    assert HIDDEN not in log
    assert REFRESH not in log
    kept = "".join(
        path.read_text(encoding="utf-8") for path in keyring.iterdir() if path.name != "argv.log"
    )
    assert HIDDEN in kept
    assert REFRESH in kept


@pytest.mark.usefixtures("keyring")
def test_no_token_kept_or_another_server_s_needs_a_sign_in() -> None:
    assert OAuthTokens("demeteo", URL).access_token() == SignInNeeded("demeteo")
    keep(OAuthTokens("demeteo", URL), OAuthToken(access_token=KEPT))
    other = OAuthTokens("demeteo", "http://127.0.0.1:9999/mcp")
    assert other.access_token() == SignInNeeded("demeteo")


def test_an_unreadable_token_needs_a_sign_in(keyring: Path) -> None:
    tokens = OAuthTokens("demeteo", URL)
    asyncio.run(tokens.set_tokens(OAuthToken(access_token=KEPT)))
    for path in keyring.iterdir():
        if path.name != "argv.log":
            _ = path.write_text("not json", encoding="utf-8")
    assert tokens.access_token() == SignInNeeded("demeteo")
    assert asyncio.run(tokens.get_tokens()) is None


def test_no_secret_tool_is_a_failure_not_a_sign_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    assert OAuthTokens("demeteo", URL).access_token() == Failure(
        "mcp demeteo: secret-tool not found (install libsecret)"
    )


def test_a_token_that_cannot_be_kept_ends_the_sign_in(keyring: Path) -> None:
    _ = (keyring / "locked").write_text("", encoding="utf-8")
    with pytest.raises(KeyringError, match="could not store it"):
        keep(OAuthTokens("demeteo", URL), OAuthToken(access_token=KEPT))


@pytest.mark.usefixtures("keyring")
def test_the_client_registration_is_kept_beside_the_token() -> None:
    tokens = OAuthTokens("demeteo", URL, clock=Clock(0.0))
    registered = OAuthClientInformationFull(
        client_id="orfeo-1", redirect_uris=[AnyUrl("http://127.0.0.1:4000/callback")]
    )
    asyncio.run(tokens.set_client_info(registered))
    keep(tokens, OAuthToken(access_token=KEPT, expires_in=60, scope="read"))
    assert asyncio.run(tokens.get_client_info()) == registered
    assert asyncio.run(tokens.get_tokens()) == OAuthToken(
        access_token=KEPT, expires_in=60, scope="read"
    )


def test_a_bearer_reference_is_resolved_once_and_retried_until_it_is() -> None:
    environ: dict[str, str] = {}
    token = BearerToken(f"env:{VARIABLE}", environ)
    assert token() == Failure(f"mcp.token: environment variable {VARIABLE} is not set")
    environ[VARIABLE] = NINE
    assert token() == NINE
    environ[VARIABLE] = TEN
    assert token() == NINE


def test_the_lock_is_read_back_as_written_and_readable_by_all(tmp_path: Path) -> None:
    lock = LockFile(tmp_path)
    assert lock.read() == {}
    pins = {"read_thread": "sha256:" + "b" * 64, "list_threads": "sha256:" + "a" * 64}
    assert lock.write(pins) is None
    assert lock.read() == pins
    text = (tmp_path / "mcp.lock.json").read_text(encoding="utf-8")
    assert text.index("list_threads") < text.index("read_thread")
    assert text.endswith("}\n")
    assert stat.S_IMODE((tmp_path / "mcp.lock.json").stat().st_mode) == 0o644
    assert [path.name for path in tmp_path.iterdir()] == ["mcp.lock.json"]


@pytest.mark.parametrize("text", ["{", "[]", '{"list_threads": 3}'])
def test_a_lock_that_is_not_names_and_pins_is_a_failure(tmp_path: Path, text: str) -> None:
    _ = (tmp_path / "mcp.lock.json").write_text(text, encoding="utf-8")
    assert isinstance(LockFile(tmp_path).read(), Failure)


def test_a_lock_that_cannot_be_written_is_a_failure(tmp_path: Path) -> None:
    assert isinstance(LockFile(tmp_path / "gone").write({}), Failure)


def test_the_schema_check_says_every_problem_where_it_is() -> None:
    schema: dict[str, object] = {
        "type": "object",
        "properties": {
            "limit": {"type": "integer", "maximum": 50},
            "folder": {"$ref": "#/$defs/Folder"},
        },
        "$defs": {"Folder": {"type": "string", "enum": ["inbox", "sent"]}},
    }
    check = JsonSchemaCheck()
    assert check.problems(schema, {"limit": 10, "folder": "inbox"}) == []  # pyright: ignore[reportArgumentType]
    assert check.problems(schema, {"limit": 80, "folder": "trash"}) == [  # pyright: ignore[reportArgumentType]
        "folder: 'trash' is not one of ['inbox', 'sent']",
        "limit: 80 is greater than the maximum of 50",
    ]
    assert check.problems({"type": 3}, {}) == ["the tool's input schema is not a JSON schema"]


def test_the_schema_check_never_fetches_a_reference() -> None:
    """jsonschema fetches a remote `$ref` unless given a registry: a server could make
    Orfeo reach anything by naming it in a schema."""
    seen = Seen()
    with serving(lambda _: watched(Starlette(), seen)) as base:
        schema: dict[str, object] = {"properties": {"id": {"$ref": f"{base}/id.json"}}}
        found = JsonSchemaCheck().problems(schema, {"id": "t1"})  # pyright: ignore[reportArgumentType]
    assert found == ["the tool's input schema names a $ref outside itself"]
    assert seen.methods == []


def browser(url: str) -> Failure | None:
    """The person at the browser, who consents: the authorization server redirects to
    Orfeo's listener at once."""
    with httpx.Client(follow_redirects=True, trust_env=False, timeout=10) as http:
        answer = http.get(url)
    assert answer.text == "Orfeo: signed in; you may close this tab."
    return None


def test_a_sign_in_asks_for_exactly_its_scopes_and_keeps_what_the_daemon_sends(
    keyring: Path,
) -> None:
    authority = Authority()
    shown: list[str] = []
    with serving(
        lambda base: authorized(base, authority).streamable_http_app(stateless_http=True)
    ) as base:
        server = McpServer(url=f"{base}/mcp", auth=McpAuth.OAUTH, scopes=("read", "spend"))
        tokens = OAuthTokens("demeteo", server.url)
        assert StreamableHttpMcp("demeteo", server, tokens.access_token).list_tools() == (
            SignInNeeded("demeteo")
        )
        signed = sign_in("demeteo", server, tokens, show=shown.append, open_url=browser, timeout=10)
        listed = StreamableHttpMcp("demeteo", server, tokens.access_token).list_tools()
    assert signed == SignedIn(1)
    assert authority.asked == [["read", "spend"]]
    (registered,) = authority.clients.values()
    assert registered.scope == "read spend"
    assert tokens.access_token() in authority.tokens
    assert isinstance(listed, list)
    assert [tool.name for tool in listed] == ["list_budgets"]
    assert len(shown) == 1
    assert shown[0].startswith(f"{base}/authorize?")
    log = (keyring / "argv.log").read_text(encoding="utf-8")
    assert all(token not in log for token in authority.tokens)


@pytest.mark.usefixtures("keyring")
def test_a_sign_in_the_browser_never_answers_fails_in_time() -> None:
    authority = Authority()
    with serving(
        lambda base: authorized(base, authority).streamable_http_app(stateless_http=True)
    ) as base:
        server = McpServer(url=f"{base}/mcp", auth=McpAuth.OAUTH, scopes=("read",))
        started = time.monotonic()
        signed = sign_in(
            "demeteo",
            server,
            OAuthTokens("demeteo", server.url),
            show=lambda _: None,
            open_url=lambda _: None,
            timeout=0.5,
        )
        took = time.monotonic() - started
    assert signed == Failure(
        "mcp demeteo: sign-in failed: SignInError: no answer from the browser within 0.5s"
    )
    assert took < 3.0
    assert OAuthTokens("demeteo", server.url).access_token() == SignInNeeded("demeteo")


def test_a_server_that_asks_for_no_sign_in_keeps_nothing(keyring: Path) -> None:
    with serving(lambda _: mail_server().streamable_http_app(stateless_http=True)) as base:
        server = McpServer(url=f"{base}/mcp", auth=McpAuth.OAUTH, scopes=("read",))
        signed = sign_in(
            "mailspring", server, OAuthTokens("mailspring", server.url), show=lambda _: None
        )
    assert signed == Failure(f"mcp mailspring: {base}/mcp asked for no sign-in")
    assert "store" not in (keyring / "argv.log").read_text(encoding="utf-8")


@pytest.mark.parametrize("url", ["file:///etc/passwd", "javascript:alert(1)", "x-app://open"])
def test_only_an_http_authorization_address_reaches_the_browser(url: str) -> None:
    """xdg-open hands any other scheme to whatever handles it."""
    with pytest.raises(SignInError, match="not http or https"):
        _ = login._checked(url)  # pyright: ignore[reportPrivateUsage]


def signed_in(base: str, clock: Clock) -> tuple[McpServer, OAuthTokens]:
    """A sign-in made through the browser, kept with `clock`'s time, so a test can let
    its token end."""
    server = McpServer(url=f"{base}/mcp", auth=McpAuth.OAUTH, scopes=("read",))
    tokens = OAuthTokens("demeteo", server.url, clock=clock)
    signed = sign_in("demeteo", server, tokens, show=lambda _: None, open_url=browser, timeout=10)
    assert signed == SignedIn(1)
    return server, tokens


def renewing(server: McpServer, tokens: OAuthTokens) -> StreamableHttpMcp:
    return StreamableHttpMcp("demeteo", server, tokens.access_token, renew=tokens.renew)


def kept_in(keyring: Path) -> str:
    return "".join(
        path.read_text(encoding="utf-8") for path in keyring.iterdir() if path.name != "argv.log"
    )


def told(caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]) -> str:
    """Everything logged or printed, for no token to be found in."""
    out, err = capsys.readouterr()
    return caplog.text + out + err


def test_an_ended_token_is_renewed_at_the_sign_in_s_token_endpoint_and_kept(
    keyring: Path, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    caplog.set_level(logging.DEBUG)
    authority = Authority()
    seen = Seen()
    clock = Clock(time.time())
    with serving(
        lambda base: watched(
            authorized(base, authority).streamable_http_app(stateless_http=True), seen
        )
    ) as base:
        server, tokens = signed_in(base, clock)
        first = tokens.access_token()
        clock.now += 3600
        del seen.paths[:]
        listed = renewing(server, tokens).list_tools()
    assert isinstance(listed, list)
    assert authority.renewed == 1
    assert seen.paths[0] == "/token"
    assert set(seen.paths) == {"/token", "/mcp"}
    renewed = tokens.access_token()
    assert isinstance(renewed, str)
    assert renewed != first
    assert renewed in authority.tokens
    kept = kept_in(keyring)
    assert f'"token_endpoint":"{base}/token"' in kept
    assert all(refresh in kept for refresh in authority.renewals)
    said = told(caplog, capsys) + (keyring / "argv.log").read_text(encoding="utf-8")
    assert all(token not in said for token in [*authority.tokens, *authority.renewals])


def test_a_renewal_refused_needs_a_sign_in_and_is_not_asked_again(
    keyring: Path, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    caplog.set_level(logging.DEBUG)
    authority = Authority()
    clock = Clock(time.time())
    with serving(
        lambda base: authorized(base, authority).streamable_http_app(stateless_http=True)
    ) as base:
        server, tokens = signed_in(base, clock)
        refresh = next(iter(authority.renewals))
        authority.refusing = True
        clock.now += 3600
        listed = renewing(server, tokens).list_tools()
        again = tokens.access_token()
    assert listed == SignInNeeded("demeteo")
    assert again == SignInNeeded("demeteo")
    assert authority.shown == 1
    assert authority.renewed == 0
    assert refresh not in kept_in(keyring)
    said = told(caplog, capsys) + str(listed)
    assert all(token not in said for token in [*authority.tokens, refresh])


@pytest.mark.usefixtures("keyring")
def test_a_sign_in_without_a_refresh_token_needs_another_once_it_ends() -> None:
    authority = Authority(refreshes=False)
    clock = Clock(time.time())
    with serving(
        lambda base: authorized(base, authority).streamable_http_app(stateless_http=True)
    ) as base:
        server, tokens = signed_in(base, clock)
        clock.now += 3600
        listed = renewing(server, tokens).list_tools()
    assert listed == SignInNeeded("demeteo")
    assert authority.shown == 0


@pytest.mark.usefixtures("keyring")
def test_a_token_the_server_refuses_mid_call_is_renewed_and_the_call_made_once_more() -> None:
    authority = Authority()
    seen = Seen()
    clock = Clock(time.time())
    with serving(
        lambda base: watched(
            authorized(base, authority).streamable_http_app(stateless_http=True), seen
        )
    ) as base:
        server, tokens = signed_in(base, clock)
        refused = tokens.access_token()
        assert isinstance(refused, str)
        del authority.tokens[refused]
        del seen.authorizations[:]
        result = renewing(server, tokens).call_tool("list_budgets", {})
    assert isinstance(result, ToolResult)
    assert not result.is_error
    assert authority.renewed == 1
    renewed = tokens.access_token()
    sent = [header for header in seen.authorizations if header is not None]
    first = sent.index(f"Bearer {renewed}")
    assert set(sent[:first]) == {f"Bearer {refused}"}
    assert set(sent[first:]) == {f"Bearer {renewed}"}


@pytest.mark.usefixtures("keyring")
def test_an_authorization_server_not_reached_leaves_the_sign_in_to_try_again() -> None:
    authority = Authority()
    clock = Clock(time.time())
    with serving(
        lambda base: authorized(base, authority).streamable_http_app(stateless_http=True)
    ) as base:
        server, tokens = signed_in(base, clock)
    clock.now += 3600
    gone = renewing(server, tokens).list_tools()
    assert gone == Unreachable("mcp demeteo: cannot reach its authorization server to renew")
    kept = asyncio.run(tokens.get_tokens())
    assert kept is not None
    assert kept.refresh_token in authority.renewals
