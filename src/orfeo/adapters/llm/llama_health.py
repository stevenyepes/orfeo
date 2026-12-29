"""Whether a llama-server answers yet (D-120): `/health` is 200 once the model is loaded,
503 while it loads, and needs no key."""

from urllib.parse import urlsplit, urlunsplit

import httpx

from orfeo.application.ports import Failure
from orfeo.domain.providers import Provider

CHECK_TIMEOUT = 2.0
_DETAIL = 200


def health_url(base_url: str) -> str:
    """`/health` at the server's root: a provider's URL ends in `/v1`, where the OpenAI
    routes are."""
    parts = urlsplit(base_url)
    return urlunsplit((parts.scheme, parts.netloc, "/health", "", ""))


class LlamaHealth:
    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self._client: httpx.Client = httpx.Client(transport=transport)

    def ready(self, provider: Provider) -> Failure | None:
        url = health_url(provider.base_url)
        try:
            response = self._client.get(url, timeout=CHECK_TIMEOUT)
        except httpx.TimeoutException:
            return Failure(f"{provider.name}: no answer from {url} within {CHECK_TIMEOUT:g}s")
        except httpx.HTTPError as error:
            return Failure(f"{provider.name}: {type(error).__name__} at {url}")
        if response.is_error:
            text = response.text.strip()[:_DETAIL]
            return Failure(f"{provider.name}: HTTP {response.status_code}: {text}")
        return None
