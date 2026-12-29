"""The model supervisor's Ollama adapter (D-112) against a scripted HTTP server."""

import json
from dataclasses import replace

import httpx
import pytest

from orfeo.adapters.llm.chat import WARM_UP_TIMEOUT
from orfeo.adapters.llm.ollama_server import LIST_TIMEOUT, OllamaServer
from orfeo.application.ports import Failure, Json, Unreachable
from orfeo.domain.providers import Provider, ProviderKind, Trust
from orfeo.entrypoints.bootstrap import build_model_server
from tests.factories import OLLAMA
from tests.integration.test_llm_adapters import Server

PS = {
    "models": [
        {"name": "gemma4:latest", "model": "gemma4:latest", "size_vram": 9_000_000_000},
        {"name": "qwen3:4b", "model": "qwen3:4b", "size_vram": 3_000_000_000},
    ]
}


def server_of(
    server: Server, keep_alive: str | None = "30m", num_ctx: int | None = None
) -> OllamaServer:
    return OllamaServer(
        "ollama",
        "http://127.0.0.1:11434",
        keep_alive=keep_alive,
        num_ctx=num_ctx,
        transport=server.transport(),
    )


def body(server: Server, index: int = 0) -> Json:
    parsed: Json = json.loads(server.requests[index].content)  # pyright: ignore[reportAny]
    return parsed


def test_the_loaded_models_are_listed_by_name() -> None:
    server = Server(lambda _: httpx.Response(200, json=PS))
    assert server_of(server).loaded() == frozenset({"gemma4:latest", "qwen3:4b"})
    request = server.requests[0]
    assert (request.method, str(request.url)) == ("GET", "http://127.0.0.1:11434/api/ps")
    assert request.extensions["timeout"]["read"] == LIST_TIMEOUT


def test_nothing_loaded_is_an_empty_set() -> None:
    server = Server(lambda _: httpx.Response(200, json={"models": []}))
    assert server_of(server).loaded() == frozenset()


@pytest.mark.parametrize("reply", [{}, {"models": "x"}, []])
def test_a_reply_that_lists_no_models_fails(reply: Json) -> None:
    server = Server(lambda _: httpx.Response(200, json=reply))
    assert server_of(server).loaded() == Failure("ollama: /api/ps did not list models")


def test_a_model_is_loaded_with_the_providers_keep_alive_and_no_prompt() -> None:
    server = Server(lambda _: httpx.Response(200, json={"model": "gemma4", "done": True}))
    assert server_of(server).load("gemma4:latest") is None
    request = server.requests[0]
    assert (request.method, str(request.url)) == ("POST", "http://127.0.0.1:11434/api/generate")
    assert body(server) == {"model": "gemma4:latest", "keep_alive": "30m"}
    assert request.extensions["timeout"]["read"] == WARM_UP_TIMEOUT


def test_without_a_keep_alive_the_server_keeps_its_own() -> None:
    server = Server(lambda _: httpx.Response(200, json={"done": True}))
    assert server_of(server, keep_alive=None).load("gemma4:latest") is None
    assert body(server) == {"model": "gemma4:latest"}


def test_a_model_is_unloaded_with_keep_alive_zero() -> None:
    server = Server(lambda _: httpx.Response(200, json={"done_reason": "unload"}))
    assert server_of(server).unload("qwen3:4b") is None
    assert body(server) == {"model": "qwen3:4b", "keep_alive": 0}
    assert server.requests[0].extensions["timeout"]["read"] == LIST_TIMEOUT


def test_an_http_error_names_the_status_and_the_start_of_the_reply() -> None:
    server = Server(lambda _: httpx.Response(404, text='{"error":"model not found"}'))
    assert server_of(server).load("nope") == Failure(
        'ollama: HTTP 404: {"error":"model not found"}'
    )


def test_an_unreachable_server_names_the_url_and_never_the_key() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    ollama = OllamaServer(
        "ollama",
        "http://127.0.0.1:11434",
        api_key="sk-secret",
        transport=httpx.MockTransport(refuse),
    )
    failure = ollama.loaded()
    assert failure == Unreachable("ollama: ConnectError at http://127.0.0.1:11434/api/ps")
    assert "sk-secret" not in str(failure)


def test_a_connection_that_timed_out_is_unreachable() -> None:
    def silent(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("silent", request=request)

    ollama = OllamaServer(
        "ollama", "http://192.168.1.9:11434", transport=httpx.MockTransport(silent)
    )
    assert ollama.loaded() == Unreachable("ollama: no connection to /api/ps within 5s")


def test_a_timeout_says_which_call() -> None:
    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    ollama = OllamaServer("ollama", "http://127.0.0.1:11434", transport=httpx.MockTransport(slow))
    assert ollama.unload("gemma4") == Failure("ollama: no answer to /api/generate within 5s")


def test_a_reply_that_is_not_json_fails() -> None:
    server = Server(lambda _: httpx.Response(200, text="<html>"))
    assert server_of(server).loaded() == Failure("ollama: the reply to /api/ps is not JSON")


def test_the_composition_root_builds_one_only_for_an_ollama_provider() -> None:
    assert isinstance(build_model_server(OLLAMA, {}), OllamaServer)
    llama = Provider(
        name="llama",
        kind=ProviderKind.OPENAI,
        base_url="http://127.0.0.1:8080/v1",
        trust=Trust.LOCAL,
    )
    assert build_model_server(llama, {}) == Failure(
        "llama: only an 'ollama' provider lists its loaded models"
    )
    keyed = replace(OLLAMA, api_key="env:OLLAMA_KEY")
    assert build_model_server(keyed, {}) == Failure(
        "ollama: api_key: environment variable OLLAMA_KEY is not set"
    )
    assert isinstance(build_model_server(keyed, {"OLLAMA_KEY": "k"}), OllamaServer)


def test_the_key_goes_in_the_authorization_header() -> None:
    server = Server(lambda _: httpx.Response(200, json={"models": []}))
    ollama = OllamaServer(
        "ollama", "http://127.0.0.1:11434", api_key="sk-secret", transport=server.transport()
    )
    _ = ollama.loaded()
    assert server.requests[0].headers["Authorization"] == "Bearer sk-secret"


def test_a_model_is_prewarmed_with_the_context_it_will_be_asked_with() -> None:
    """A prewarm at another context would be reloaded by the first real request."""
    server = Server(lambda _: httpx.Response(200, json={"done": True}))
    assert server_of(server, num_ctx=8192).load("gemma4:latest") is None
    assert body(server) == {
        "model": "gemma4:latest",
        "keep_alive": "30m",
        "options": {"num_ctx": 8192},
    }
