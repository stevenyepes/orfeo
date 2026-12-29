"""The credentials an MCP server is sent (D-181), held as a provider's key is (D-067,
D-161): a bearer token's `env:` / `secret:` reference resolved into memory, or an
OAuth sign-in kept in libsecret, its token and its client registration each a secret
of their own. None is ever logged, written to a file, or put in a message.

An OAuth token that has ended, or that the server refused, is renewed with the refresh
token the sign-in kept (D-204), through the SDK's own refresh grant, at the token
endpoint that sign-in found: never a new destination, and never a browser."""

import logging
import threading
import time
from collections.abc import Callable, Mapping

import anyio
import httpx2
from mcp.client.auth import OAuthClientProvider
from mcp.shared.auth import (
    OAuthClientInformationFull,
    OAuthClientMetadata,
    OAuthMetadata,
    OAuthToken,
    ProtectedResourceMetadata,
)
from pydantic import AnyUrl, BaseModel, ValidationError

from orfeo.adapters.llm.secrets import lookup_secret, resolve_key, store_secret
from orfeo.adapters.mcp.client import Wire
from orfeo.application.ports import Failure, SignInNeeded, Unreachable

EXPIRY_MARGIN = 30.0
"""A token this close to its end is not sent: the call would outlive it."""
ACCESS = "token"
CLIENT = "client"
RENEW_SECONDS = 10.0
"""How long a renewal may take, unless the plugin's `timeout_seconds` says."""
ANSWER_BYTES_LIMIT = 64 * 1024
"""The most of a token endpoint's answer read."""
BAD_REQUEST = 400
SERVER_ERROR = 500

type Transport = Callable[[], httpx2.AsyncBaseTransport]


class _Quiet(logging.Filter):
    """The SDK's OAuth loggers are silenced: an answer it cannot parse is logged with
    the validation error, which quotes what came back, a token maybe. Orfeo says what
    happened in its own words."""

    def filter(self, record: logging.LogRecord) -> bool:
        del record
        return False


for _name in ("mcp.client.auth.oauth2", "mcp.client.auth.utils"):
    logging.getLogger(_name).addFilter(_Quiet())


class _Kept(BaseModel):
    """A token as kept: when it ends, as a time, where the SDK says in how long; the
    refresh token, when the server gave one; and the metadata the sign-in found, so a
    renewal goes to the token endpoint the sign-in used, for the same resource (RFC
    8707)."""

    access_token: str
    scope: str | None = None
    expires_at: float | None = None
    refresh_token: str | None = None
    authority: OAuthMetadata | None = None
    resource: ProtectedResourceMetadata | None = None


class BearerToken:
    """A bearer token's reference, which config.toml gives under the key `[mcp] token`
    names (D-161), resolved the first time it is needed and then held; a reference that
    does not resolve is tried again next time, as a plugin's secret is."""

    def __init__(
        self, reference: str, environ: Mapping[str, str], *, what: str = "mcp.token"
    ) -> None:
        self._reference: str = reference
        self._environ: Mapping[str, str] = environ
        self._what: str = what
        self._token: str | None = None

    def __call__(self) -> str | Failure:
        if self._token is None:
            found = resolve_key(self._reference, self._environ, what=self._what)
            if isinstance(found, Failure):
                return found
            self._token = found
        return self._token


class OAuthTokens:
    """A plugin's OAuth sign-in (`orfeo mcp login`), in libsecret under the attributes
    `orfeo=mcp`, `plugin`, `url` and `item` (`token` or `client`): a sign-in is for one
    server, so a changed url finds none and asks for another.

    The daemon reads the token (`access_token`) and renews it (`renew`), never signs
    in; the rest is the SDK's `TokenStorage`, for the sign-in itself."""

    def __init__(
        self,
        plugin: str,
        url: str,
        *,
        clock: Callable[[], float] = time.time,
        timeout: float = RENEW_SECONDS,
        transport: Transport = httpx2.AsyncHTTPTransport,
    ) -> None:
        self._plugin: str = plugin
        self._url: str = url
        self._clock: Callable[[], float] = clock
        self._timeout: float = timeout
        self._transport: Transport = transport
        # The daemon probes and calls from several threads: one renewal at a time, so
        # a refresh token the server rotates is spent once.
        self._renewing: threading.Lock = threading.Lock()

    def access_token(self) -> str | SignInNeeded | Failure:
        """The token to send, renewed first when it has ended; a sign-in is needed when
        none is stored, the one stored is unreadable, or it has ended and cannot be
        renewed."""
        with self._renewing:
            kept = self._kept()
            if not isinstance(kept, _Kept):
                return kept
            if not self._ended(kept):
                return kept.access_token
            return self._refresh(kept)

    def renew(self, refused: str) -> str | SignInNeeded | Failure:
        """A token in place of `refused`, which the server answered 401 to: the one
        kept, when another call renewed it meanwhile, else one renewed now."""
        with self._renewing:
            kept = self._kept()
            if not isinstance(kept, _Kept):
                return kept
            if kept.access_token != refused and not self._ended(kept):
                return kept.access_token
            return self._refresh(kept)

    async def get_tokens(self) -> OAuthToken | None:
        found = self._read(ACCESS)
        if not isinstance(found, str):
            return None
        try:
            kept = _Kept.model_validate_json(found)
        except ValidationError:
            return None
        left = None if kept.expires_at is None else max(0, int(kept.expires_at - self._clock()))
        return OAuthToken(
            access_token=kept.access_token,
            expires_in=left,
            scope=kept.scope,
            refresh_token=kept.refresh_token,
        )

    async def set_tokens(
        self,
        tokens: OAuthToken,
        *,
        authority: OAuthMetadata | None = None,
        resource: ProtectedResourceMetadata | None = None,
    ) -> None:
        """Keep `tokens`, with the metadata the sign-in found its server by."""
        self._write(ACCESS, self._as_kept(tokens, authority, resource).model_dump_json())

    async def get_client_info(self) -> OAuthClientInformationFull | None:
        found = self._read(CLIENT)
        if not isinstance(found, str):
            return None
        try:
            return OAuthClientInformationFull.model_validate_json(found)
        except ValidationError:
            return None

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        self._write(CLIENT, client_info.model_dump_json(exclude_none=True))

    def _kept(self) -> _Kept | SignInNeeded | Failure:
        found = self._read(ACCESS)
        if isinstance(found, Failure):
            return found
        if found is None:
            return SignInNeeded(self._plugin)
        try:
            return _Kept.model_validate_json(found)
        except ValidationError:
            return SignInNeeded(self._plugin)

    def _ended(self, kept: _Kept) -> bool:
        return kept.expires_at is not None and kept.expires_at <= self._clock() + EXPIRY_MARGIN

    def _as_kept(
        self,
        tokens: OAuthToken,
        authority: OAuthMetadata | None,
        resource: ProtectedResourceMetadata | None,
    ) -> _Kept:
        expires_at = None if tokens.expires_in is None else self._clock() + tokens.expires_in
        return _Kept(
            access_token=tokens.access_token,
            scope=tokens.scope,
            expires_at=expires_at,
            refresh_token=tokens.refresh_token,
            authority=authority,
            resource=resource,
        )

    def _refresh(self, kept: _Kept) -> str | SignInNeeded | Failure:
        """`kept` renewed by the refresh grant, and kept in its place. A sign-in is
        needed when there is nothing to renew it with, or the server refuses, which
        forgets the refresh token, so no later check asks again; an authorization
        server that cannot be reached is `Unreachable`, tried again at the next check."""
        where = f"mcp {self._plugin}"
        client = self._client() if kept.refresh_token is not None else None
        if not isinstance(client, OAuthClientInformationFull):
            return client or SignInNeeded(self._plugin)
        renewal = _Renewal(kept, client)
        wire = Wire(self._transport(), ANSWER_BYTES_LIMIT)
        try:
            anyio.run(self._exchange, renewal, wire)
        except Exception as error:  # noqa: BLE001 - whatever the SDK or the wire raised
            if not wire.statuses and isinstance(error, httpx2.TransportError | TimeoutError):
                return Unreachable(f"{where}: cannot reach its authorization server to renew")
            return Failure(f"{where}: the sign-in was not renewed ({type(error).__name__})")
        fresh = renewal.fresh
        if fresh is not None:
            renewed = self._as_kept(fresh, kept.authority, kept.resource)
            return self._store(renewed) or renewed.access_token
        status = wire.statuses[-1] if wire.statuses else 0
        if not BAD_REQUEST <= status < SERVER_ERROR:
            return Failure(f"{where}: its authorization server did not renew (HTTP {status})")
        forgotten = kept.model_copy(update={"refresh_token": None})
        return self._store(forgotten) or SignInNeeded(self._plugin)

    def _client(self) -> OAuthClientInformationFull | Failure | None:
        """The registration the sign-in kept, which a refresh names."""
        found = self._read(CLIENT)
        if not isinstance(found, str):
            return found
        try:
            return OAuthClientInformationFull.model_validate_json(found)
        except ValidationError:
            return None

    async def _exchange(self, renewal: _Renewal, wire: Wire) -> None:
        """The SDK's OAuth flow, driven until it would send the request it guards: by
        then it has refreshed, or failed to, and done nothing else. A marker stands for
        that request and is never sent, so the flow never reaches its sign-in, which
        would discover, register and open a browser."""
        provider = OAuthClientProvider(self._url, _RENEWING, renewal)
        context = provider.context
        context.oauth_metadata = renewal.kept.authority
        context.protected_resource_metadata = renewal.kept.resource
        # A token loaded from storage has no end in the SDK's eyes: an end in the past
        # makes the flow refresh before anything else.
        context.token_expiry_time = 1.0
        marker = httpx2.Request("POST", self._url)
        flow = provider.async_auth_flow(marker)
        try:
            with anyio.fail_after(self._timeout):
                async with httpx2.AsyncClient(
                    transport=wire, timeout=self._timeout, trust_env=False
                ) as http:
                    outgoing = await flow.__anext__()
                    while outgoing is not marker:
                        response = await http.send(outgoing)
                        _ = await response.aread()
                        outgoing = await flow.asend(response)
        finally:
            await flow.aclose()

    def _attributes(self, item: str) -> dict[str, str]:
        return {"orfeo": "mcp", "plugin": self._plugin, "url": self._url, "item": item}

    def _read(self, item: str) -> str | Failure | None:
        return lookup_secret(self._attributes(item), f"mcp {self._plugin}")

    def _store(self, kept: _Kept) -> Failure | None:
        label = f"Orfeo MCP {self._plugin} {ACCESS}"
        where = f"mcp {self._plugin}"
        return store_secret(self._attributes(ACCESS), label, kept.model_dump_json(), where)

    def _write(self, item: str, secret: str) -> None:
        label = f"Orfeo MCP {self._plugin} {item}"
        failed = store_secret(self._attributes(item), label, secret, f"mcp {self._plugin}")
        if failed is not None:
            raise KeyringError(failed.message)


_RENEWING = OAuthClientMetadata(redirect_uris=[AnyUrl("http://127.0.0.1/callback")])
"""The SDK's provider wants client metadata; a refresh sends none of it, and the flow
is stopped before anything that would."""


class _Renewal:
    """The SDK's storage for one renewal: the kept token and registration, and the
    token the server answers with, held for the caller to keep."""

    def __init__(self, kept: _Kept, client: OAuthClientInformationFull) -> None:
        self.kept: _Kept = kept
        self._client: OAuthClientInformationFull = client
        self.fresh: OAuthToken | None = None

    async def get_tokens(self) -> OAuthToken | None:
        kept = self.kept
        return OAuthToken(
            access_token=kept.access_token, scope=kept.scope, refresh_token=kept.refresh_token
        )

    async def set_tokens(self, tokens: OAuthToken) -> None:
        self.fresh = tokens

    async def get_client_info(self) -> OAuthClientInformationFull | None:
        return self._client

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        del client_info
        raise RenewalError


class RenewalError(Exception):
    """The SDK's flow went to register: never reached, since it is stopped at its
    marker, and refused should it be."""


class KeyringError(Exception):
    """A sign-in that could not be kept: the SDK's storage has no way to say so but to
    raise, which ends the sign-in."""
