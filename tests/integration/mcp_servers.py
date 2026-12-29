"""Real MCP servers, from the SDK itself (D-181), on 127.0.0.1 at a free port: a mail
server shaped as Mailspring's (JSON as text), a structured one shaped as Demeteo's, a
wrapper that makes either an older stateful-only server, one that asks for a bearer
token, and an OAuth authorization server that consents by itself. Nothing beyond this
machine is reached."""

import json
import secrets
import socket
import threading
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass, field

import anyio
import uvicorn
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    IdentityAssertionParams,
    RefreshToken,
    construct_redirect_uri,
)
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from mcp_types.version import MODERN_PROTOCOL_VERSIONS
from starlette.types import ASGIApp, Receive, Scope, Send

THREADS = [
    {"id": "t1", "subject": "Factura de octubre", "lastSender": "Ana", "unread": True},
    {"id": "t2", "subject": "Reunión", "lastSender": "Luis", "unread": True},
]
START_TIMEOUT = 10.0


@contextmanager
def serving(build: Callable[[str], ASGIApp]) -> Generator[str]:
    """The app `build` makes for its own base URL, served until the block ends."""
    with socket.socket() as listening:
        listening.bind(("127.0.0.1", 0))
        base = f"http://127.0.0.1:{listening.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(build(base), log_level="warning", lifespan="on"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listening]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + START_TIMEOUT
            while not server.started:
                if time.monotonic() > deadline or not thread.is_alive():
                    raise RuntimeError("the MCP test server did not start")
                time.sleep(0.01)
            yield base
        finally:
            server.should_exit = True
            thread.join(START_TIMEOUT)


def mail_server(*, limit_maximum: int | None = None) -> MCPServer:
    """Mailspring's shape: each result JSON inside one text block. `limit_maximum`
    gives `list_threads` another schema, as a server update would."""
    server = MCPServer("mailspring", log_level="CRITICAL")

    if limit_maximum is None:

        @server.tool(structured_output=False)
        def list_threads(unread: bool | None = None, limit: int = 25) -> str:
            found = [t for t in THREADS if unread is None or t["unread"] == unread]
            return json.dumps(found[:limit])

    else:

        @server.tool(structured_output=False)
        def list_threads(unread: bool | None = None, limit: int = limit_maximum) -> str:
            del unread
            return json.dumps(THREADS[:limit])

    @server.tool(structured_output=False)
    def read_thread(id: str) -> str:  # noqa: A002 - Mailspring's name
        return json.dumps({"id": id, "messages": [{"body": "Hola"}]})

    @server.tool(structured_output=False)
    def big(size: int) -> str:
        return "x" * size

    @server.tool(structured_output=False)
    async def slow(seconds: float) -> str:
        await anyio.sleep(seconds)
        return "late"

    @server.tool(structured_output=False)
    def fail() -> str:
        raise ToolError("Mailspring is not running")

    return server


def budget_server(**settings: object) -> MCPServer:
    """Demeteo's shape: structured content with ids."""
    server = MCPServer("demeteo", log_level="CRITICAL", **settings)  # pyright: ignore[reportArgumentType]

    @server.tool()
    def list_budgets() -> dict[str, list[dict[str, str | int]]]:
        return {"budgets": [{"id": 7, "name": "Mercado", "left": 120000}]}

    return server


@dataclass
class Seen:
    """What reached a wrapped server: each request's method, session, Authorization
    and path."""

    sessions: list[str | None] = field(default_factory=list[str | None])
    methods: list[str] = field(default_factory=list[str])
    authorizations: list[str | None] = field(default_factory=list[str | None])
    paths: list[str] = field(default_factory=list[str])


def watched(app: ASGIApp, seen: Seen, *, legacy: bool = False) -> ASGIApp:
    """`app`, each request noted in `seen`; with `legacy`, an older server that knows
    no 2026 protocol and answers its requests as a server not initialized does."""

    async def wrapped(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await app(scope, receive, send)
            return
        headers = {key.decode(): value.decode() for key, value in scope["headers"]}  # pyright: ignore[reportAny]
        seen.sessions.append(headers.get("mcp-session-id"))
        seen.methods.append(str(scope["method"]))  # pyright: ignore[reportAny]
        seen.authorizations.append(headers.get("authorization"))
        seen.paths.append(str(scope["path"]))  # pyright: ignore[reportAny]
        if legacy and headers.get("mcp-protocol-version") in MODERN_PROTOCOL_VERSIONS:
            body = json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32600, "message": "Bad Request: Server not initialized"},
                }
            ).encode()
            await send(
                {
                    "type": "http.response.start",
                    "status": 400,
                    "headers": [(b"content-type", b"application/json")],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return
        await app(scope, receive, send)

    return wrapped


class OneToken:
    """A resource server's check of the bearer token: only `valid` passes."""

    def __init__(self, valid: str) -> None:
        self.valid: str = valid

    async def verify_token(self, token: str) -> AccessToken | None:
        if token != self.valid:
            return None
        return AccessToken(token=token, client_id="orfeo", scopes=["read"])


def guarded(base: str, valid: str) -> MCPServer:
    """A budget server that refuses any request without `valid` as its bearer token."""
    return budget_server(
        token_verifier=OneToken(valid),
        auth=AuthSettings(
            issuer_url=base,  # pyright: ignore[reportArgumentType]
            resource_server_url=f"{base}/mcp",  # pyright: ignore[reportArgumentType]
            required_scopes=["read"],
            validate_token_resource=False,
        ),
    )


SUPPORTED_SCOPES = ["read", "spend", "configure"]


@dataclass
class Authority:
    """An OAuth authorization server that registers anyone and consents at once, as
    Demeteo's would once its user clicks: `asked` holds each authorization's scopes.
    It gives a refresh token, rotated at each renewal (`renewed` counts them), unless
    `refreshes` is off; with `refusing`, it knows no refresh token it is shown."""

    clients: dict[str, OAuthClientInformationFull] = field(
        default_factory=dict[str, OAuthClientInformationFull]
    )
    codes: dict[str, AuthorizationCode] = field(default_factory=dict[str, AuthorizationCode])
    tokens: dict[str, AccessToken] = field(default_factory=dict[str, AccessToken])
    asked: list[list[str] | None] = field(default_factory=list[list[str] | None])
    refreshes: bool = True
    refusing: bool = False
    renewals: dict[str, RefreshToken] = field(default_factory=dict[str, RefreshToken])
    shown: int = 0
    renewed: int = 0

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        return self.clients.get(client_id)

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        assert client_info.client_id is not None
        self.clients[client_info.client_id] = client_info

    async def authorize(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> str:
        assert client.client_id is not None
        self.asked.append(params.scopes)
        code = secrets.token_hex(8)
        self.codes[code] = AuthorizationCode(
            code=code,
            scopes=params.scopes or [],
            expires_at=time.time() + 300,
            client_id=client.client_id,
            code_challenge=params.code_challenge,
            redirect_uri=params.redirect_uri,
            redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
            resource=params.resource,
        )
        return construct_redirect_uri(str(params.redirect_uri), code=code, state=params.state)

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        del client
        return self.codes.get(authorization_code)

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        del self.codes[authorization_code.code]
        return self._issue(client, authorization_code.scopes, authorization_code.resource)

    def _issue(
        self, client: OAuthClientInformationFull, scopes: list[str], resource: str | None
    ) -> OAuthToken:
        assert client.client_id is not None
        token = secrets.token_hex(16)
        self.tokens[token] = AccessToken(
            token=token,
            client_id=client.client_id,
            scopes=scopes,
            expires_at=int(time.time()) + 3600,
            resource=resource,
        )
        refresh: str | None = None
        if self.refreshes:
            refresh = secrets.token_hex(16)
            self.renewals[refresh] = RefreshToken(
                token=refresh, client_id=client.client_id, scopes=scopes, resource=resource
            )
        return OAuthToken(
            access_token=token, expires_in=3600, scope=" ".join(scopes), refresh_token=refresh
        )

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> RefreshToken | None:
        del client
        self.shown += 1
        return None if self.refusing else self.renewals.get(refresh_token)

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: RefreshToken, scopes: list[str]
    ) -> OAuthToken:
        del self.renewals[refresh_token.token]
        self.renewed += 1
        return self._issue(client, scopes, refresh_token.resource)

    async def load_access_token(self, token: str) -> AccessToken | None:
        return self.tokens.get(token)

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        del token

    async def exchange_identity_assertion(
        self, client: OAuthClientInformationFull, params: IdentityAssertionParams
    ) -> OAuthToken:
        del client, params
        raise NotImplementedError


def authorized(base: str, authority: Authority) -> MCPServer:
    """A budget server that is its own authorization server, as Demeteo is."""
    return budget_server(
        auth_server_provider=authority,
        auth=AuthSettings(
            issuer_url=base,  # pyright: ignore[reportArgumentType]
            resource_server_url=f"{base}/mcp",  # pyright: ignore[reportArgumentType]
            required_scopes=["read"],
            client_registration_options=ClientRegistrationOptions(
                enabled=True, valid_scopes=SUPPORTED_SCOPES
            ),
            validate_token_resource=True,
        ),
    )
