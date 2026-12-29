"""`ChatModel`s over HTTP: Ollama's own API, the OpenAI-compatible one (v0.2) and
Anthropic's Messages API (D-118)."""

import base64
import json
from collections.abc import Mapping

import httpx

from orfeo.application.ports import Failure, Json

WARM_UP_TIMEOUT = 120.0
"""Loading a model from disk into VRAM; only the warm-up waits this long."""
_DETAIL = 200


class _Http:
    def __init__(self, name: str, model: str, client: httpx.Client) -> None:
        self.name: str = name
        self.model: str = model
        self._client: httpx.Client = client

    def post(self, path: str, body: Json, timeout: float) -> Json | Failure:
        try:
            response = self._client.post(path, json=body, timeout=timeout)
        except httpx.TimeoutException:
            return Failure(f"{self.name}: no answer from {self.model} within {timeout:.3g}s")
        except httpx.HTTPError as error:
            # The error names the URL, never the request: its headers hold the key.
            return Failure(f"{self.name}: {type(error).__name__} at {error.request.url}")
        if response.is_error:
            text = response.text.strip()[:_DETAIL]
            return Failure(f"{self.name}: HTTP {response.status_code}: {text}")
        try:
            parsed: Json = response.json()  # pyright: ignore[reportAny]
        except ValueError:
            return Failure(f"{self.name}: the reply is not JSON")
        return parsed


def _content(text: Json, name: str) -> Json | Failure:
    """The model's own answer, a JSON document inside the reply."""
    if not isinstance(text, str):
        return Failure(f"{name}: the reply has no message content")
    try:
        parsed: Json = json.loads(text)  # pyright: ignore[reportAny]
    except ValueError:
        return Failure(f"{name}: the model's answer is not JSON")
    return parsed


def _text(text: Json, name: str) -> str | Failure:
    """The model's own answer as free text."""
    if not isinstance(text, str) or not text.strip():
        return Failure(f"{name}: the reply has no message content")
    return text


def _field(document: Json, *path: str | int) -> Json:
    for key in path:
        match document, key:
            case dict(), str() if key in document:
                document = document[key]
            case list(), int() if -len(document) <= key < len(document):
                document = document[key]
            case _:
                return None
    return document


def _authorization(api_key: str | None) -> dict[str, str]:
    return {} if api_key is None else {"Authorization": f"Bearer {api_key}"}


def _messages(system: str, text: str) -> list[Json]:
    return [{"role": "system", "content": system}, {"role": "user", "content": text}]


def _png(image: bytes) -> str:
    """The image as the base64 text both protocols carry it in (D-111): in the request
    body only, never in a file or a log."""
    return base64.b64encode(image).decode("ascii")


def _ollama_image(system: str, text: str, image: bytes) -> list[Json]:
    """Ollama's `/api/chat` takes a message's images as a list of base64 strings."""
    user: Json = {"role": "user", "content": text, "images": [_png(image)]}
    return [{"role": "system", "content": system}, user]


def _openai_image(system: str, text: str, image: bytes) -> list[Json]:
    """The OpenAI-compatible API takes an image as a content part with a data URL."""
    parts: list[Json] = [
        {"type": "text", "text": text},
        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{_png(image)}"}},
    ]
    return [{"role": "system", "content": system}, {"role": "user", "content": parts}]


class OllamaChat:
    """Ollama's `/api/chat`: `format` takes the schema, `keep_alive` keeps the model loaded,
    and `think: false` keeps reasoning models from thinking out loud on every command."""

    def __init__(  # noqa: PLR0913 - one value per provider setting
        self,
        name: str,
        base_url: str,
        model: str,
        *,
        keep_alive: str | None = None,
        num_ctx: int | None = None,
        api_key: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        client = httpx.Client(
            base_url=base_url, headers=_authorization(api_key), transport=transport
        )
        self._http: _Http = _Http(name, model, client)
        self._keep_alive: str | None = keep_alive
        self._num_ctx: int | None = num_ctx

    def _options(self, **options: Json) -> dict[str, Json]:
        # The same context on every call, the warm-up's included: Ollama reloads a model
        # asked for at another one.
        if self._num_ctx is not None:
            options["num_ctx"] = self._num_ctx
        return options

    def complete(
        self, system: str, text: str, schema: Mapping[str, Json], *, timeout: float
    ) -> Json | Failure:
        return self._structured(_messages(system, text), schema, timeout)

    def see(self, system: str, text: str, image: bytes, *, timeout: float) -> str | Failure:
        return self._free(_ollama_image(system, text, image), timeout)

    def _structured(
        self, messages: list[Json], schema: Mapping[str, Json], timeout: float
    ) -> Json | Failure:
        http = self._http
        body: dict[str, Json] = {
            "model": http.model,
            "stream": False,
            "think": False,
            "format": dict(schema),
            "options": self._options(temperature=0),
            "messages": messages,
        }
        if self._keep_alive is not None:
            body["keep_alive"] = self._keep_alive
        reply = http.post("/api/chat", body, timeout)
        if isinstance(reply, Failure):
            return reply
        return _content(_field(reply, "message", "content"), http.name)

    def write(self, system: str, text: str, *, timeout: float) -> str | Failure:
        return self._free(_messages(system, text), timeout)

    def _free(self, messages: list[Json], timeout: float) -> str | Failure:
        http = self._http
        body: dict[str, Json] = {
            "model": http.model,
            "stream": False,
            "think": False,
            "options": self._options(temperature=0),
            "messages": messages,
        }
        if self._keep_alive is not None:
            body["keep_alive"] = self._keep_alive
        reply = http.post("/api/chat", body, timeout)
        if isinstance(reply, Failure):
            return reply
        return _text(_field(reply, "message", "content"), http.name)

    def warm_up(self) -> Failure | None:
        http = self._http
        body: dict[str, Json] = {"model": http.model, "messages": []}
        if options := self._options():
            body["options"] = options
        if self._keep_alive is not None:
            body["keep_alive"] = self._keep_alive
        reply = http.post("/api/chat", body, WARM_UP_TIMEOUT)
        return reply if isinstance(reply, Failure) else None


class OpenAiChat:
    """`/chat/completions` with a strict JSON schema: llama-server, vLLM, OpenRouter."""

    def __init__(
        self,
        name: str,
        base_url: str,
        model: str,
        *,
        api_key: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        client = httpx.Client(
            base_url=base_url, headers=_authorization(api_key), transport=transport
        )
        self._http: _Http = _Http(name, model, client)

    def complete(
        self, system: str, text: str, schema: Mapping[str, Json], *, timeout: float
    ) -> Json | Failure:
        return self._structured(_messages(system, text), schema, timeout)

    def see(self, system: str, text: str, image: bytes, *, timeout: float) -> str | Failure:
        return self._free(_openai_image(system, text, image), timeout)

    def _structured(
        self, messages: list[Json], schema: Mapping[str, Json], timeout: float
    ) -> Json | Failure:
        http = self._http
        body: dict[str, Json] = {
            "model": http.model,
            "temperature": 0,
            "messages": messages,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "match", "strict": True, "schema": dict(schema)},
            },
        }
        reply = http.post("/chat/completions", body, timeout)
        if isinstance(reply, Failure):
            return reply
        return _content(_field(reply, "choices", 0, "message", "content"), http.name)

    def write(self, system: str, text: str, *, timeout: float) -> str | Failure:
        return self._free(_messages(system, text), timeout)

    def _free(self, messages: list[Json], timeout: float) -> str | Failure:
        http = self._http
        body: dict[str, Json] = {
            "model": http.model,
            "temperature": 0,
            "messages": messages,
        }
        reply = http.post("/chat/completions", body, timeout)
        if isinstance(reply, Failure):
            return reply
        return _text(_field(reply, "choices", 0, "message", "content"), http.name)

    def warm_up(self) -> Failure | None:
        """Nothing to do: these servers load their model when they start."""
        return None


ANTHROPIC_VERSION = "2026-10-21"
"""The API version sent in `anthropic-version`; it refuses `temperature`, so none is sent."""
MAX_TOKENS = 16_000
"""A ceiling, not a target: the model's thinking counts against it, and a reply cut off
at it is a failure (D-118)."""
_UNSUPPORTED = frozenset(
    {
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "multipleOf",
        "minLength",
        "maxLength",
    }
)
"""Keywords structured outputs rejects with a 400. Dropping them is safe: what the
schema bounds, binding checks again (`TextSlot.coerce`, the int range)."""


def anthropic_schema(schema: Json) -> Json:
    """`schema` as the Messages API's structured outputs takes it: without the keywords it
    rejects, and every object closed with `additionalProperties: false`, which it
    requires. An `additionalProperties` given is kept, so the API judges it."""
    match schema:
        case dict():
            translated: dict[str, Json] = {
                key: anthropic_schema(value)
                for key, value in schema.items()
                if key not in _UNSUPPORTED
            }
            if translated.get("type") == "object":
                translated.setdefault("additionalProperties", False)
            return translated
        case list():
            return [anthropic_schema(item) for item in schema]
        case _:
            return schema


def _anthropic_image(text: str, image: bytes) -> list[Json]:
    """The Messages API takes an image as a base64 content block, before the text."""
    source: Json = {"type": "base64", "media_type": "image/png", "data": _png(image)}
    parts: list[Json] = [{"type": "image", "source": source}, {"type": "text", "text": text}]
    return [{"role": "user", "content": parts}]


def _anthropic_answer(reply: Json, name: str) -> Json | Failure:
    """The text blocks of a reply, joined; thinking blocks are left out. A refusal or a
    reply cut off at `max_tokens` is a failure: its text is no answer, nor the JSON the
    schema guarantees only for a finished one."""
    match _field(reply, "stop_reason"):
        case "refusal":
            return Failure(f"{name}: the model declined to answer")
        case "max_tokens":
            return Failure(f"{name}: the answer was cut off at {MAX_TOKENS} tokens")
        case _:
            pass
    blocks = _field(reply, "content")
    if not isinstance(blocks, list):
        return None
    texts = [_field(block, "text") for block in blocks if _field(block, "type") == "text"]
    return "".join(text for text in texts if isinstance(text, str)) if texts else None


class AnthropicChat:
    """Anthropic's `/messages` (D-118), over httpx: no SDK. A schema goes in
    `output_config.format`, structured outputs, which constrains the answer to it."""

    def __init__(
        self,
        name: str,
        base_url: str,
        model: str,
        *,
        api_key: str,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        headers = {"x-api-key": api_key, "anthropic-version": ANTHROPIC_VERSION}
        client = httpx.Client(base_url=base_url, headers=headers, transport=transport)
        self._http: _Http = _Http(name, model, client)

    def complete(
        self, system: str, text: str, schema: Mapping[str, Json], *, timeout: float
    ) -> Json | Failure:
        output: Json = {"format": {"type": "json_schema", "schema": anthropic_schema(dict(schema))}}
        answer = self._ask(system, [{"role": "user", "content": text}], timeout, output)
        if isinstance(answer, Failure):
            return answer
        return _content(answer, self._http.name)

    def write(self, system: str, text: str, *, timeout: float) -> str | Failure:
        answer = self._ask(system, [{"role": "user", "content": text}], timeout)
        return answer if isinstance(answer, Failure) else _text(answer, self._http.name)

    def see(self, system: str, text: str, image: bytes, *, timeout: float) -> str | Failure:
        answer = self._ask(system, _anthropic_image(text, image), timeout)
        return answer if isinstance(answer, Failure) else _text(answer, self._http.name)

    def _ask(
        self, system: str, messages: list[Json], timeout: float, output: Json = None
    ) -> Json | Failure:
        http = self._http
        body: dict[str, Json] = {
            "model": http.model,
            "max_tokens": MAX_TOKENS,
            "system": system,
            "messages": messages,
        }
        if output is not None:
            body["output_config"] = output
        reply = http.post("/messages", body, timeout)
        if isinstance(reply, Failure):
            return reply
        return _anthropic_answer(reply, http.name)

    def warm_up(self) -> Failure | None:
        """Nothing to do: the model is always loaded, and a request would be billed."""
        return None
