"""A provider's models, listed for Orfeo's app (D-211): Ollama's `/api/tags`, an
OpenAI-compatible `/models`, Anthropic's `/models` under its `/v1` base URL, each with
the headers its chat adapter sends."""

from collections.abc import Mapping

import httpx

from orfeo.adapters.llm.chat import ANTHROPIC_VERSION
from orfeo.adapters.llm.secrets import resolve_key
from orfeo.application.ports import Failure, Json
from orfeo.domain.providers import Provider, ProviderKind

ANTHROPIC_PAGE = 1000
"""The most models one Anthropic page lists; far more than it serves."""


class HttpModelLister:
    """One GET per call, with the provider's key resolved then, in memory only."""

    def __init__(
        self, environ: Mapping[str, str], transport: httpx.BaseTransport | None = None
    ) -> None:
        self._environ: Mapping[str, str] = environ
        self._transport: httpx.BaseTransport | None = transport

    def models(self, provider: Provider, *, timeout: float) -> list[str] | Failure:
        key: str | None = None
        if provider.api_key is not None:
            found = resolve_key(provider.api_key, self._environ)
            if isinstance(found, Failure):
                return Failure(f"{provider.name}: {found}")
            key = found
        match provider.kind:
            case ProviderKind.OLLAMA:
                path, params, field = "/api/tags", {}, ("models", "name")
                headers = _bearer(key)
            case ProviderKind.OPENAI:
                path, params, field = "/models", {}, ("data", "id")
                headers = _bearer(key)
            case ProviderKind.ANTHROPIC:
                if key is None:
                    return Failure(f"{provider.name}: an 'anthropic' provider needs an api_key")
                path, params, field = "/models", {"limit": str(ANTHROPIC_PAGE)}, ("data", "id")
                headers = {"x-api-key": key, "anthropic-version": ANTHROPIC_VERSION}
        reply = self._get(provider, path, params, headers, timeout)
        if isinstance(reply, Failure):
            return reply
        return _ids(reply, *field, name=provider.name)

    def _get(
        self,
        provider: Provider,
        path: str,
        params: Mapping[str, str],
        headers: Mapping[str, str],
        timeout: float,
    ) -> Json | Failure:
        name = provider.name
        try:
            with httpx.Client(
                base_url=provider.base_url, headers=dict(headers), transport=self._transport
            ) as client:
                response = client.get(path, params=dict(params), timeout=timeout)
        except httpx.TimeoutException:
            return Failure(f"{name}: no answer within {timeout:.3g}s")
        except httpx.HTTPError as error:
            # The URL, never the request: its headers hold the key.
            return Failure(f"{name}: {type(error).__name__} at {error.request.url}")
        if response.is_error:
            # Not the body: a server may echo what it was sent.
            return Failure(f"{name}: HTTP {response.status_code} listing its models")
        try:
            parsed: Json = response.json()  # pyright: ignore[reportAny]
        except ValueError:
            return Failure(f"{name}: the model list is not JSON")
        return parsed


def _bearer(key: str | None) -> dict[str, str]:
    return {} if key is None else {"Authorization": f"Bearer {key}"}


def _ids(reply: Json, listed: str, field: str, *, name: str) -> list[str] | Failure:
    entries = reply.get(listed) if isinstance(reply, dict) else None
    if not isinstance(entries, list):
        return Failure(f"{name}: the reply has no {listed!r} list")
    ids: list[str] = []
    for entry in entries:
        value = entry.get(field) if isinstance(entry, dict) else None
        if isinstance(value, str) and value:
            ids.append(value)
    return sorted(set(ids))
