"""The MCP client adapter (D-181) against real servers from the SDK, on 127.0.0.1: a
stateless 2026 one and an older stateful one, results, errors, the time and size
limits, and what each kind of auth does with a 401."""

import logging
import time

import anyio
import pytest
from starlette.types import ASGIApp, Receive, Scope, Send

from orfeo.adapters.mcp.client import Credential, StreamableHttpMcp
from orfeo.application.ports import Failure, SignInNeeded, Unreachable
from orfeo.domain.mcp import McpAuth, McpServer, ToolResult, ToolSpec, result_value
from orfeo.domain.plugins import Plugin
from orfeo.domain.trouble import PluginFault, PluginTrouble
from orfeo.entrypoints.bootstrap import build_mcp_client
from tests.integration.mcp_servers import (
    THREADS,
    Seen,
    budget_server,
    guarded,
    mail_server,
    serving,
    watched,
)

VALID = "s3cret-t0ken-value"


def client(
    url: str,
    *,
    auth: McpAuth = McpAuth.NONE,
    credential: Credential = lambda: None,
    timeout: float = 5.0,
    limit: int = 256 * 1024,
    closing: float = 2.0,
) -> StreamableHttpMcp:
    server = McpServer(
        url=url,
        auth=auth,
        token="api_token" if auth is McpAuth.BEARER else None,
        scopes=("read",) if auth is McpAuth.OAUTH else (),
        timeout_seconds=timeout,
    )
    return StreamableHttpMcp("mailspring", server, credential, limit=limit, closing=closing)


def stateless(_: str) -> ASGIApp:
    return mail_server().streamable_http_app(stateless_http=True, json_response=True)


@pytest.mark.parametrize("json_response", [True, False])
def test_a_stateless_server_lists_its_tools_with_their_schemas(json_response: bool) -> None:
    with serving(
        lambda _: mail_server().streamable_http_app(
            stateless_http=True, json_response=json_response
        )
    ) as base:
        tools = client(f"{base}/mcp").list_tools()
    assert isinstance(tools, list)
    by_name = {tool.name: tool for tool in tools}
    assert sorted(by_name) == ["big", "fail", "list_threads", "read_thread", "slow"]
    assert by_name["read_thread"] == ToolSpec(
        "read_thread",
        {
            "type": "object",
            "properties": {"id": {"title": "Id", "type": "string"}},
            "required": ["id"],
            "title": "read_threadArguments",
        },
    )


def test_a_result_as_json_text_is_read_as_mailspring_gives_it() -> None:
    with serving(lambda _: mail_server().streamable_http_app(stateless_http=True)) as base:
        result = client(f"{base}/mcp").call_tool("list_threads", {"unread": True, "limit": 1})
    assert isinstance(result, ToolResult)
    assert result.structured is None
    assert not result.is_error
    assert result_value(result) == THREADS[:1]


def test_a_structured_result_is_kept_as_demeteo_gives_it() -> None:
    with serving(lambda _: budget_server().streamable_http_app(stateless_http=True)) as base:
        result = client(f"{base}/mcp").call_tool("list_budgets", {})
    assert isinstance(result, ToolResult)
    assert result.structured == {"budgets": [{"id": 7, "name": "Mercado", "left": 120000}]}


def test_an_older_stateful_server_is_greeted_and_keeps_its_session() -> None:
    """Mailspring's SDK: no `server/discover`, so `initialize`, then its
    `Mcp-Session-Id` on every request, and a DELETE that ends the session."""
    seen = Seen()
    with serving(lambda _: watched(mail_server().streamable_http_app(), seen, legacy=True)) as base:
        result = client(f"{base}/mcp").call_tool("read_thread", {"id": "t2"})
    assert isinstance(result, ToolResult)
    assert result_value(result) == {"id": "t2", "messages": [{"body": "Hola"}]}
    sessions = {session for session in seen.sessions if session is not None}
    assert len(sessions) == 1
    assert seen.methods[-1] == "DELETE"
    assert seen.sessions[-1] in sessions


def slow_to_close(app: ASGIApp, seconds: float) -> ASGIApp:
    """`app`, whose DELETE that ends a session answers only after `seconds`."""

    async def wrapped(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] == "DELETE":
            await anyio.sleep(seconds)
        await app(scope, receive, send)

    return wrapped


def test_an_answer_stands_when_ending_its_session_outlives_the_deadline() -> None:
    """A tool that spent money has done so: a slow DELETE after its answer must not
    turn the answer into a failure, which a person would retry."""
    seen = Seen()
    with serving(
        lambda _: slow_to_close(
            watched(mail_server().streamable_http_app(), seen, legacy=True), 2.0
        )
    ) as base:
        started = time.monotonic()
        result = client(f"{base}/mcp", timeout=1.0, closing=0.2).call_tool(
            "read_thread", {"id": "t2"}
        )
        took = time.monotonic() - started
    assert isinstance(result, ToolResult)
    assert result_value(result) == {"id": "t2", "messages": [{"body": "Hola"}]}
    assert seen.methods[-1] == "DELETE"
    assert took < 1.5


def test_no_proxy_from_the_environment_is_used(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("no_proxy", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
    for name in ("http_proxy", "HTTP_PROXY", "https_proxy", "HTTPS_PROXY", "all_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    seen = Seen()
    with serving(
        lambda base: watched(guarded(base, VALID).streamable_http_app(stateless_http=True), seen)
    ) as base:
        found = client(f"{base}/mcp", auth=McpAuth.BEARER, credential=lambda: VALID).list_tools()
    assert isinstance(found, list)
    assert f"Bearer {VALID}" in seen.authorizations


def test_a_tool_that_fails_is_a_result_marked_as_an_error_not_a_failure() -> None:
    with serving(lambda _: mail_server().streamable_http_app(stateless_http=True)) as base:
        result = client(f"{base}/mcp").call_tool("fail", {})
    assert result == ToolResult(
        None, ("Error executing tool fail: Mailspring is not running",), is_error=True
    )


def test_a_call_past_the_timeout_fails_in_about_that_time() -> None:
    with serving(lambda _: mail_server().streamable_http_app(stateless_http=True)) as base:
        started = time.monotonic()
        result = client(f"{base}/mcp", timeout=0.5).call_tool("slow", {"seconds": 5})
        took = time.monotonic() - started
    assert result == Failure(f"mcp mailspring: no answer from {base}/mcp within 0.5s")
    assert isinstance(result, Failure)
    assert result.told == PluginTrouble("mailspring", PluginFault.NOT_RESPONDING)
    assert took < 2.5


@pytest.mark.parametrize(
    ("stateless_http", "json_response"), [(True, True), (True, False), (False, False)]
)
def test_an_answer_past_the_byte_limit_fails_whatever_its_framing(
    stateless_http: bool, json_response: bool
) -> None:
    with serving(
        lambda _: mail_server().streamable_http_app(
            stateless_http=stateless_http, json_response=json_response
        )
    ) as base:
        mcp = client(f"{base}/mcp", limit=4096)
        small = mcp.call_tool("big", {"size": 100})
        started = time.monotonic()
        large = mcp.call_tool("big", {"size": 20_000})
        took = time.monotonic() - started
    assert isinstance(small, ToolResult)
    assert large == Failure("mcp mailspring: the answer is over 4 KiB")
    assert took < 2.5


def test_a_long_conversation_with_its_html_is_read_whole() -> None:
    with serving(stateless) as base:
        server = McpServer(url=f"{base}/mcp", auth=McpAuth.NONE, timeout_seconds=5.0)
        read = StreamableHttpMcp("mailspring", server).call_tool("big", {"size": 1024 * 1024})
    assert isinstance(read, ToolResult)


def test_a_server_not_running_cannot_be_reached() -> None:
    with serving(stateless) as base:
        url = f"{base}/mcp"
    reached = client(url, timeout=2.0)
    assert reached.list_tools() == Unreachable(f"mcp mailspring: cannot reach {url}")
    assert reached.call_tool("list_threads", {}) == Unreachable(
        f"mcp mailspring: cannot reach {url}"
    )


def test_a_bearer_token_is_sent_and_never_said_or_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    seen = Seen()
    with serving(
        lambda base: watched(guarded(base, VALID).streamable_http_app(stateless_http=True), seen)
    ) as base:
        good = client(f"{base}/mcp", auth=McpAuth.BEARER, credential=lambda: VALID).list_tools()
        bad = client(f"{base}/mcp", auth=McpAuth.BEARER, credential=lambda: "wrong").list_tools()
    assert isinstance(good, list)
    assert [tool.name for tool in good] == ["list_budgets"]
    assert f"Bearer {VALID}" in seen.authorizations
    assert bad == Failure("mcp mailspring: the server refused the token (HTTP 401)")
    assert VALID not in caplog.text
    assert "wrong" not in caplog.text


def guarded_app(base: str) -> ASGIApp:
    return guarded(base, VALID).streamable_http_app(stateless_http=True)


def test_an_oauth_token_refused_needs_a_sign_in() -> None:
    with serving(guarded_app) as base:
        mcp = client(f"{base}/mcp", auth=McpAuth.OAUTH, credential=lambda: "expired")
        found = mcp.call_tool("list_budgets", {})
    assert found == SignInNeeded("mailspring")
    assert SignInNeeded("mailspring").reason == "needs sign-in: orfeo mcp login mailspring"


class Renewals:
    """A renewal that hands out `tokens` in turn, one per token refused, and fails the
    test when asked once more than they last."""

    def __init__(self, *tokens: str | SignInNeeded | Failure) -> None:
        self.tokens: list[str | SignInNeeded | Failure] = list(tokens)
        self.refused: list[str] = []

    def __call__(self, refused: str) -> str | SignInNeeded | Failure:
        assert self.tokens, f"renewal not expected after {self.refused}"
        self.refused.append(refused)
        return self.tokens.pop(0)


def renewing(url: str, credential: Credential, renew: Renewals, auth: McpAuth) -> StreamableHttpMcp:
    server = McpServer(
        url=url, auth=auth, scopes=("read",), token="api_token" if auth is McpAuth.BEARER else None
    )
    return StreamableHttpMcp("mailspring", server, credential, renew=renew)


def test_a_refused_oauth_token_is_renewed_and_the_call_made_once_more() -> None:
    renew = Renewals(VALID)
    seen = Seen()
    with serving(lambda base: watched(guarded_app(base), seen)) as base:
        found = renewing(f"{base}/mcp", lambda: "ended", renew, McpAuth.OAUTH).call_tool(
            "list_budgets", {}
        )
    assert isinstance(found, ToolResult)
    assert renew.refused == ["ended"]
    sent = [header for header in seen.authorizations if header is not None]
    assert sent[-1] == f"Bearer {VALID}"


def test_a_renewed_token_refused_too_needs_a_sign_in_without_renewing_again() -> None:
    renew = Renewals("still-wrong")
    with serving(guarded_app) as base:
        found = renewing(f"{base}/mcp", lambda: "ended", renew, McpAuth.OAUTH).list_tools()
    assert found == SignInNeeded("mailspring")
    assert renew.refused == ["ended"]


def test_a_renewal_that_fails_is_what_the_call_says() -> None:
    gone = Unreachable("mcp mailspring: cannot reach its authorization server to renew")
    renew = Renewals(gone)
    with serving(guarded_app) as base:
        found = renewing(f"{base}/mcp", lambda: "ended", renew, McpAuth.OAUTH).list_tools()
    assert found == gone


def test_a_refused_bearer_token_is_never_renewed() -> None:
    renew = Renewals()
    with serving(guarded_app) as base:
        found = renewing(f"{base}/mcp", lambda: "wrong", renew, McpAuth.BEARER).list_tools()
    assert found == Failure("mcp mailspring: the server refused the token (HTTP 401)")


def test_a_server_asking_for_a_token_none_is_configured_for_says_so() -> None:
    with serving(guarded_app) as base:
        found = client(f"{base}/mcp").list_tools()
    assert found == Failure("mcp mailspring: the server asks for a sign-in, but [mcp] auth is none")


@pytest.mark.parametrize(
    "missing", [SignInNeeded("mailspring"), Failure("mcp.token: environment variable X is not set")]
)
def test_no_credential_reaches_no_server(missing: SignInNeeded | Failure) -> None:
    seen = Seen()
    with serving(
        lambda _: watched(mail_server().streamable_http_app(stateless_http=True), seen)
    ) as base:
        found = client(f"{base}/mcp", auth=McpAuth.OAUTH, credential=lambda: missing).list_tools()
    assert found == missing
    assert seen.methods == []


def test_a_bearer_token_is_the_one_config_toml_names_for_the_plugin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """D-161: plugin.toml names the key; only the reference config.toml gives under it
    is resolved and sent, and without one nothing is sent at all."""
    monkeypatch.setenv("MAIL_TOKEN", VALID)
    seen = Seen()
    with serving(
        lambda base: watched(guarded(base, VALID).streamable_http_app(stateless_http=True), seen)
    ) as base:
        server = McpServer(url=f"{base}/mcp", auth=McpAuth.BEARER, token="api_token")  # noqa: S106
        plugin = Plugin("mail", "/p", (), secrets=("api_token",), mcp=server)
        given = build_mcp_client(plugin, server, {"api_token": "env:MAIL_TOKEN"}).list_tools()
        unset = build_mcp_client(plugin, server).list_tools()
    assert isinstance(given, list)
    assert seen.authorizations == [f"Bearer {VALID}"] * len(seen.authorizations)
    assert unset == Failure("plugins.config.mail.api_token: no reference to a token is set")
