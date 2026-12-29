"""`orfeo mcp login` (D-181): the SDK's OAuth client flow (discovery, dynamic client
registration, PKCE S256, the RFC 8707 resource), with the browser opened by `xdg-open`
and the answer caught by a listener on 127.0.0.1 for this sign-in alone. Never run by
the daemon, which reads what this keeps and renews it with its refresh token (D-204),
never signing in."""

import queue
import subprocess
import threading
from collections.abc import Callable
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

import anyio
import anyio.to_thread
import httpx2
from mcp import Client
from mcp.client.auth import OAuthClientProvider
from mcp.client.auth.oauth2 import OAuthContext
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.auth import (
    AuthorizationCodeResult,
    OAuthClientInformationFull,
    OAuthClientMetadata,
    OAuthToken,
)
from pydantic import AnyUrl

from orfeo.adapters.mcp.tokens import OAuthTokens
from orfeo.application.ports import Failure
from orfeo.domain.mcp import McpServer, clean, cut

SIGN_IN_TIMEOUT = 300.0
"""How long the person has to sign in and consent in the browser."""
CALLBACK = "/callback"
OPENER = "xdg-open"
MESSAGE_LIMIT = 200

type Open = Callable[[str], Failure | None]


def xdg_open(url: str) -> Failure | None:
    """Open `url` in the browser, argv only, without waiting: `xdg-open` may wait for a
    browser it started until it closes."""
    try:
        _ = subprocess.Popen(  # noqa: S603 - fixed program, the URL one argument
            [OPENER, url],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError as error:
        return Failure(f"{OPENER}: {error.strerror or error}")
    return None


@dataclass(frozen=True, slots=True)
class SignedIn:
    """A sign-in kept, and how many tools the server then listed."""

    tools: int


def sign_in(  # noqa: PLR0913 - one value per part of the flow
    plugin: str,
    server: McpServer,
    tokens: OAuthTokens,
    *,
    show: Callable[[str], None],
    open_url: Open = xdg_open,
    timeout: float = SIGN_IN_TIMEOUT,
) -> SignedIn | Failure:
    """Sign in to `server` as the person at the browser, registering for and asking for
    exactly its `scopes`, and keep the token and the client registration in `tokens`. `show` is
    given the address to open by hand, should no browser open."""
    where = f"mcp {plugin}"
    answers: queue.Queue[dict[str, str]] = queue.Queue()
    listener = HTTPServer(("127.0.0.1", 0), _handler(answers))
    redirect_uri = f"http://127.0.0.1:{listener.server_port}{CALLBACK}"
    serving = threading.Thread(target=listener.serve_forever, daemon=True)
    serving.start()
    storage = _SignIn(tokens, redirect_uri)

    async def redirect(url: str) -> None:
        asked = _checked(url)
        show(asked)
        failed = await anyio.to_thread.run_sync(open_url, asked)
        if failed is not None:
            show(f"{failed} (open the address above by hand)")

    async def callback() -> AuthorizationCodeResult:
        answer = await anyio.to_thread.run_sync(_wait, answers, timeout)
        if "code" not in answer:
            raise SignInError(answer.get("error", "no code in the answer"))
        return AuthorizationCodeResult(
            code=answer["code"], state=answer.get("state"), iss=answer.get("iss")
        )

    metadata = _Scoped(
        client_name="Orfeo",
        redirect_uris=[AnyUrl(redirect_uri)],
        # A server that gives a refresh token lets the daemon renew the sign-in (D-204).
        grant_types=["authorization_code", "refresh_token"],
        response_types=["code"],
        token_endpoint_auth_method="none",  # noqa: S106 - a public client: no secret
        scope=" ".join(server.scopes),
    )
    provider = OAuthClientProvider(
        server.url, metadata, storage, redirect_handler=redirect, callback_handler=callback
    )
    storage.context = provider.context

    async def flow() -> int:
        with anyio.fail_after(timeout + server.timeout_seconds * 4):
            async with (
                httpx2.AsyncClient(
                    auth=provider, timeout=server.timeout_seconds, trust_env=False
                ) as http,
                Client(streamable_http_client(server.url, http_client=http), cache=None) as client,
            ):
                return len((await client.list_tools()).tools)

    try:
        tools = anyio.run(flow)
    except Exception as error:  # noqa: BLE001 - the SDK's flow raises whatever went wrong
        return Failure(f"{where}: sign-in failed: {_reason(error)}")
    finally:
        listener.shutdown()
        listener.server_close()
    if not storage.kept:
        return Failure(f"{where}: {server.url} asked for no sign-in")
    return SignedIn(tools)


class SignInError(Exception):
    """The browser came back without a code: the person declined, or the server failed."""


def _checked(url: str) -> str:
    """The authorization address, only when it is http or https: handed to xdg-open, any
    other scheme would open whatever handles it."""
    scheme = urlsplit(url).scheme
    if scheme not in {"http", "https"}:
        raise SignInError(f"the authorization address is not http or https: {scheme}:")
    return url


def _wait(answers: queue.Queue[dict[str, str]], timeout: float) -> dict[str, str]:
    try:
        return answers.get(timeout=timeout)
    except queue.Empty:
        raise SignInError(f"no answer from the browser within {timeout:g}s") from None


def _reason(error: BaseException) -> str:
    if isinstance(error, BaseExceptionGroup) and error.exceptions:
        return _reason(error.exceptions[0])
    if isinstance(error, TimeoutError):
        return "it took too long"
    said = cut(clean(str(error)), MESSAGE_LIMIT)
    return f"{type(error).__name__}: {said}" if said else type(error).__name__


def _handler(answers: queue.Queue[dict[str, str]]) -> type[BaseHTTPRequestHandler]:
    class Callback(BaseHTTPRequestHandler):
        """The browser's one request back: its query, handed over; anything else, 404."""

        def do_GET(self) -> None:
            parts = urlsplit(self.path)
            if parts.path != CALLBACK:
                self.send_error(404)
                return
            query = {key: values[0] for key, values in parse_qs(parts.query).items()}
            answers.put(query)
            body = (
                "Orfeo: signed in; you may close this tab."
                if "code" in query
                else "Orfeo: the sign-in did not complete."
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            _ = self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - its name
            """Nothing logged: the request line holds the authorization code."""
            del format, args

    return Callback


class _Scoped(OAuthClientMetadata):
    """Client metadata whose scope stays as Orfeo set it: the SDK replaces it with every
    scope the server lists (`scopes_supported`, or its challenge's) before it registers
    and asks, and a sign-in for reading must not hold the scope to spend."""

    def __setattr__(self, name: str, value: object) -> None:
        if name != "scope":
            super().__setattr__(name, value)


class _SignIn:
    """The SDK's storage for one sign-in: no token is offered, so it always signs in
    afresh, and a registration is reused only for this listener's address, since the
    server checks the redirect against the one registered. The token is kept with the
    metadata the flow found (`context`), where a renewal goes (D-204)."""

    def __init__(self, tokens: OAuthTokens, redirect_uri: str) -> None:
        self._tokens: OAuthTokens = tokens
        self._redirect_uri: str = redirect_uri
        self.kept: bool = False
        self.context: OAuthContext | None = None

    async def get_tokens(self) -> OAuthToken | None:
        return None

    async def set_tokens(self, tokens: OAuthToken) -> None:
        context = self.context
        await self._tokens.set_tokens(
            tokens,
            authority=None if context is None else context.oauth_metadata,
            resource=None if context is None else context.protected_resource_metadata,
        )
        self.kept = True

    async def get_client_info(self) -> OAuthClientInformationFull | None:
        found = await self._tokens.get_client_info()
        if found is None or self._redirect_uri not in {
            str(uri) for uri in found.redirect_uris or ()
        }:
            return None
        return found

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        await self._tokens.set_client_info(client_info)
