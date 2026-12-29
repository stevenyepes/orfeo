"""An Ollama server's loaded models (D-112): `/api/ps` lists them, and `/api/generate`
with no prompt loads one (`keep_alive` as the provider says) or, with `keep_alive: 0`,
unloads it."""

import httpx

from orfeo.adapters.llm.chat import WARM_UP_TIMEOUT
from orfeo.application.ports import Failure, Json, Unreachable

LIST_TIMEOUT = 5.0
"""Listing and unloading answer at once; only loading reads a model from disk."""
_DETAIL = 200


class OllamaServer:
    def __init__(  # noqa: PLR0913 - one value per provider setting
        self,
        name: str,
        base_url: str,
        *,
        keep_alive: str | None = None,
        num_ctx: int | None = None,
        api_key: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        headers = {} if api_key is None else {"Authorization": f"Bearer {api_key}"}
        self._client: httpx.Client = httpx.Client(
            base_url=base_url, headers=headers, transport=transport
        )
        self._name: str = name
        self._keep_alive: str | None = keep_alive
        self._num_ctx: int | None = num_ctx

    def loaded(self) -> frozenset[str] | Failure:
        reply = self._call("GET", "/api/ps", None, LIST_TIMEOUT)
        if isinstance(reply, Failure):
            return reply
        models = reply.get("models") if isinstance(reply, dict) else None
        if not isinstance(models, list):
            return Failure(f"{self._name}: /api/ps did not list models")
        names = (entry.get("name") for entry in models if isinstance(entry, dict))
        return frozenset(name for name in names if isinstance(name, str) and name)

    def load(self, model: str) -> Failure | None:
        body: dict[str, Json] = {"model": model}
        if self._keep_alive is not None:
            body["keep_alive"] = self._keep_alive
        # Loaded at the context the layers will ask for, or their first call reloads it.
        if self._num_ctx is not None:
            body["options"] = {"num_ctx": self._num_ctx}
        reply = self._call("POST", "/api/generate", body, WARM_UP_TIMEOUT)
        return reply if isinstance(reply, Failure) else None

    def unload(self, model: str) -> Failure | None:
        body: dict[str, Json] = {"model": model, "keep_alive": 0}
        reply = self._call("POST", "/api/generate", body, LIST_TIMEOUT)
        return reply if isinstance(reply, Failure) else None

    def _call(self, method: str, path: str, body: Json, timeout: float) -> Json | Failure:
        try:
            response = self._client.request(method, path, json=body, timeout=timeout)
        except httpx.ConnectTimeout:
            return Unreachable(f"{self._name}: no connection to {path} within {timeout:.3g}s")
        except httpx.TimeoutException:
            return Failure(f"{self._name}: no answer to {path} within {timeout:.3g}s")
        except httpx.HTTPError as error:
            # The error names the URL, never the request: its headers hold the key.
            message = f"{self._name}: {type(error).__name__} at {error.request.url}"
            return (
                Unreachable(message) if isinstance(error, httpx.ConnectError) else Failure(message)
            )
        if response.is_error:
            text = response.text.strip()[:_DETAIL]
            return Failure(f"{self._name}: HTTP {response.status_code}: {text}")
        try:
            parsed: Json = response.json()  # pyright: ignore[reportAny]
        except ValueError:
            return Failure(f"{self._name}: the reply to {path} is not JSON")
        return parsed
