import json
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from orfeo.adapters.llm.chat import WARM_UP_TIMEOUT, OllamaChat, OpenAiChat
from orfeo.adapters.llm.secrets import resolve_key
from orfeo.application.ports import Failure, Json

SCHEMA: dict[str, Json] = {"type": "object", "properties": {"intent": {"enum": ["lock", "none"]}}}

type Handler = Callable[[httpx.Request], httpx.Response]


class Server:
    """Answers every request with `reply`, and keeps each request to inspect."""

    def __init__(self, reply: Handler) -> None:
        self.requests: list[httpx.Request] = []
        self._reply: Handler = reply

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self._reply(request)

    def body(self, index: int = 0) -> Json:
        parsed: Json = json.loads(self.requests[index].content)  # pyright: ignore[reportAny]
        return parsed

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)


def ollama_reply(content: str) -> Handler:
    return lambda _: httpx.Response(
        200, json={"message": {"role": "assistant", "content": content}}
    )


def openai_reply(content: str) -> Handler:
    return lambda _: httpx.Response(
        200, json={"choices": [{"message": {"role": "assistant", "content": content}}]}
    )


def ollama(
    server: Server, keep_alive: str | None = "30m", num_ctx: int | None = None
) -> OllamaChat:
    return OllamaChat(
        "ollama",
        "http://127.0.0.1:11434",
        "gemma4",
        keep_alive=keep_alive,
        num_ctx=num_ctx,
        transport=server.transport(),
    )


def test_ollama_asks_for_the_schema_without_thinking() -> None:
    server = Server(ollama_reply('{"intent": "lock"}'))
    assert ollama(server).complete("route it", "bloquea", SCHEMA, timeout=3.0) == {"intent": "lock"}
    request = server.requests[0]
    assert (request.method, str(request.url)) == ("POST", "http://127.0.0.1:11434/api/chat")
    assert server.body() == {
        "model": "gemma4",
        "stream": False,
        "think": False,
        "format": SCHEMA,
        "options": {"temperature": 0},
        "messages": [
            {"role": "system", "content": "route it"},
            {"role": "user", "content": "bloquea"},
        ],
        "keep_alive": "30m",
    }
    assert request.extensions["timeout"]["read"] == 3.0


def test_ollama_writes_free_text_without_a_schema_within_the_time_given() -> None:
    """A long answer (D-094): JSON broke it off at its first unescaped quote."""
    server = Server(ollama_reply('Se "fija" el CO₂.\n\n- uno'))
    assert ollama(server).write("explain", "fotosíntesis", timeout=45.0) == (
        'Se "fija" el CO₂.\n\n- uno'
    )
    assert server.body() == {
        "model": "gemma4",
        "stream": False,
        "think": False,
        "options": {"temperature": 0},
        "messages": [
            {"role": "system", "content": "explain"},
            {"role": "user", "content": "fotosíntesis"},
        ],
        "keep_alive": "30m",
    }
    assert server.requests[0].extensions["timeout"]["read"] == 45.0


@pytest.mark.parametrize("content", ["", "  \n", None])
def test_free_text_that_is_empty_or_missing_is_a_failure(content: str | None) -> None:
    server = Server(lambda _: httpx.Response(200, json={"message": {"content": content}}))
    assert ollama(server).write("s", "t", timeout=45.0) == Failure(
        "ollama: the reply has no message content"
    )


def test_openai_writes_free_text_without_a_response_format() -> None:
    server = Server(openai_reply("Rebase replays commits."))
    chat = OpenAiChat("llama", "http://127.0.0.1:8080/v1", "qwen", transport=server.transport())
    assert chat.write("explain", "git rebase", timeout=45.0) == "Rebase replays commits."
    assert server.body() == {
        "model": "qwen",
        "temperature": 0,
        "messages": [
            {"role": "system", "content": "explain"},
            {"role": "user", "content": "git rebase"},
        ],
    }
    assert server.requests[0].extensions["timeout"]["read"] == 45.0


def test_a_failed_write_says_why() -> None:
    server = Server(lambda _: httpx.Response(503, text="loading"))
    assert ollama(server).write("s", "t", timeout=45.0) == Failure("ollama: HTTP 503: loading")
    server = Server(lambda _: httpx.Response(503, text="busy"))
    chat = OpenAiChat("llama", "http://x/v1", "qwen", transport=server.transport())
    assert chat.write("s", "t", timeout=45.0) == Failure("llama: HTTP 503: busy")


def test_ollama_warm_up_loads_the_model_and_waits_for_it() -> None:
    server = Server(lambda _: httpx.Response(200, json={"done_reason": "load"}))
    assert ollama(server).warm_up() is None
    assert server.body() == {"model": "gemma4", "messages": [], "keep_alive": "30m"}
    assert server.requests[0].extensions["timeout"]["read"] == WARM_UP_TIMEOUT


def test_ollama_without_keep_alive_leaves_it_to_the_server() -> None:
    server = Server(ollama_reply('{"intent": "none"}'))
    _ = ollama(server, keep_alive=None).complete("s", "t", SCHEMA, timeout=3.0)
    body = server.body()
    assert isinstance(body, dict)
    assert "keep_alive" not in body


def test_openai_asks_for_a_strict_json_schema_with_the_key() -> None:
    server = Server(openai_reply('{"intent": "lock"}'))
    chat = OpenAiChat(
        "openrouter",
        "https://openrouter.ai/api/v1",
        "some/model",
        api_key="sk-test",
        transport=server.transport(),
    )
    assert chat.complete("route it", "lock", SCHEMA, timeout=3.0) == {"intent": "lock"}
    request = server.requests[0]
    assert str(request.url) == "https://openrouter.ai/api/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer sk-test"
    body = server.body()
    assert isinstance(body, dict)
    assert body["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "match", "strict": True, "schema": SCHEMA},
    }
    assert chat.warm_up() is None
    assert len(server.requests) == 1


def test_no_key_sends_no_authorization() -> None:
    server = Server(ollama_reply('{"intent": "none"}'))
    _ = ollama(server).complete("s", "t", SCHEMA, timeout=3.0)
    assert "authorization" not in server.requests[0].headers


def bad_status(_: httpx.Request) -> httpx.Response:
    return httpx.Response(404, json={"error": "model 'gemma4' not found"})


def not_json(_: httpx.Request) -> httpx.Response:
    return httpx.Response(200, text="<html>")


def no_message(_: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"done": True})


@pytest.mark.parametrize(
    ("reply", "failure"),
    [
        (bad_status, 'ollama: HTTP 404: {"error":"model \'gemma4\' not found"}'),
        (not_json, "ollama: the reply is not JSON"),
        (no_message, "ollama: the reply has no message content"),
        (ollama_reply("I think lock"), "ollama: the model's answer is not JSON"),
    ],
)
def test_a_bad_reply_is_a_failure(reply: Handler, failure: str) -> None:
    assert ollama(Server(reply)).complete("s", "t", SCHEMA, timeout=3.0) == Failure(failure)


def test_a_slow_model_is_a_failure_naming_the_wait() -> None:
    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    assert ollama(Server(slow)).complete("s", "t", SCHEMA, timeout=3.0) == Failure(
        "ollama: no answer from gemma4 within 3s"
    )


def test_an_unreachable_server_is_a_failure_without_the_request() -> None:
    def refused(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    failure = ollama(Server(refused)).complete("s", "secret text", SCHEMA, timeout=3.0)
    assert failure == Failure("ollama: ConnectError at http://127.0.0.1:11434/api/chat")


def test_an_env_key_is_read_from_the_environment() -> None:
    assert resolve_key("env:ORFEO_KEY", {"ORFEO_KEY": "sk-1"}) == "sk-1"
    assert resolve_key("env:ORFEO_KEY", {}) == Failure(
        "api_key: environment variable ORFEO_KEY is not set"
    )


def fake_secret_tool(directory: Path, script: str) -> None:
    tool = directory / "secret-tool"
    _ = tool.write_text(f"#!/bin/sh\n{script}\n", encoding="utf-8")
    tool.chmod(0o755)


def test_a_secret_key_comes_from_secret_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_secret_tool(tmp_path, '[ "$*" = "lookup provider openrouter" ] && printf "sk-2\\n"')
    monkeypatch.setenv("PATH", str(tmp_path))
    assert resolve_key("secret:provider=openrouter", {}) == "sk-2"


def test_a_missing_secret_is_a_failure_that_never_holds_a_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_secret_tool(tmp_path, "exit 1")
    monkeypatch.setenv("PATH", str(tmp_path))
    assert resolve_key("secret:provider=x,user=me", {}) == Failure(
        "api_key: no secret with provider=x,user=me in the keyring (or it is locked)"
    )


def test_no_secret_tool_is_a_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    assert resolve_key("secret:provider=x", {}) == Failure(
        "api_key: secret-tool not found (install libsecret)"
    )


PNG = b"\x89PNG\r\n\x1a\n-pixels"
PNG_BASE64 = "iVBORw0KGgotcGl4ZWxz"


def test_ollama_sends_an_image_base64_in_the_users_message() -> None:
    """D-111: Ollama's own format, a list of base64 strings beside the content."""
    server = Server(ollama_reply("Un error de **sintaxis**."))
    seen = ollama(server).see("look", "¿qué pone?", PNG, timeout=20.0)
    assert seen == "Un error de **sintaxis**."
    assert server.body() == {
        "model": "gemma4",
        "stream": False,
        "think": False,
        "options": {"temperature": 0},
        "messages": [
            {"role": "system", "content": "look"},
            {"role": "user", "content": "¿qué pone?", "images": [PNG_BASE64]},
        ],
        "keep_alive": "30m",
    }
    assert server.requests[0].extensions["timeout"]["read"] == 20.0


def test_openai_sends_an_image_as_a_data_url_content_part() -> None:
    """D-111: the OpenAI-compatible format, a text part and an `image_url` part."""
    server = Server(openai_reply("A syntax error."))
    chat = OpenAiChat("llama", "http://127.0.0.1:8080/v1", "qwen-vl", transport=server.transport())
    seen = chat.see("look", "what does it say?", PNG, timeout=20.0)
    assert seen == "A syntax error."
    body = server.body()
    assert isinstance(body, dict)
    assert body["messages"] == [
        {"role": "system", "content": "look"},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "what does it say?"},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{PNG_BASE64}"}},
            ],
        },
    ]
    assert "response_format" not in body


def test_a_model_that_cannot_see_fails_like_any_provider() -> None:
    refused = '{"error":"model does not support images"}'
    server = Server(lambda _: httpx.Response(400, text=refused))
    failure = ollama(server).see("look", "q", PNG, timeout=20.0)
    assert failure == Failure(f"ollama: HTTP 400: {refused}")


def test_ollama_asks_for_the_providers_context_on_every_call() -> None:
    """Without it Ollama runs the model at its own default, 4096 tokens, which the slot
    prompt outgrew."""
    server = Server(ollama_reply('{"intent": "lock"}'))
    chat = ollama(server, num_ctx=8192)
    _ = chat.complete("route it", "bloquea", SCHEMA, timeout=3.0)
    _ = chat.write("explain", "x", timeout=3.0)
    _ = chat.warm_up()
    bodies = [server.body(index) for index in range(len(server.requests))]
    options = [body.get("options") if isinstance(body, dict) else None for body in bodies]
    assert options == [
        {"temperature": 0, "num_ctx": 8192},
        {"temperature": 0, "num_ctx": 8192},
        {"num_ctx": 8192},
    ]
