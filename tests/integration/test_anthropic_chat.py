"""The `anthropic` provider (D-118) over a fake Messages API: no request leaves the
machine, and the fake fails the test on any request but `POST /v1/messages`."""

import base64
import json
from collections.abc import Callable

import httpx
import pytest

from orfeo.adapters.llm.chat import (
    ANTHROPIC_VERSION,
    MAX_TOKENS,
    AnthropicChat,
    OllamaChat,
    anthropic_schema,
)
from orfeo.application.chain import Link, ModelChain, ModelReply
from orfeo.application.ports import ChatModel, Failure, Json
from orfeo.domain.providers import Provider, ProviderKind, Trust
from orfeo.entrypoints.bootstrap import build_chat_model
from tests.fakes import ManualSeconds

BASE_URL = "https://api.anthropic.com/v1"
KEY = "sk-ant-test-0123456789"
SCHEMA: dict[str, Json] = {
    "type": "object",
    "properties": {"intent": {"enum": ["lock", "none"]}},
    "required": ["intent"],
    "additionalProperties": False,
}
PNG = b"\x89PNG\r\n\x1a\n-pixels"

type Handler = Callable[[httpx.Request], httpx.Response]


class MessagesApi:
    """Answers `POST /v1/messages` with `reply` and keeps each request; anything else
    fails the test."""

    def __init__(self, reply: Handler) -> None:
        self.requests: list[httpx.Request] = []
        self._reply: Handler = reply

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if (request.method, str(request.url)) != ("POST", f"{BASE_URL}/messages"):
            pytest.fail(f"unexpected request: {request.method} {request.url}")
        self.requests.append(request)
        return self._reply(request)

    def body(self, index: int = 0) -> dict[str, Json]:
        parsed: dict[str, Json] = json.loads(self.requests[index].content)  # pyright: ignore[reportAny]
        return parsed

    def chat(self, model: str = "claude-haiku-5-5") -> AnthropicChat:
        return AnthropicChat(
            "claude", BASE_URL, model, api_key=KEY, transport=httpx.MockTransport(self)
        )


def message(*blocks: Json, stop_reason: str = "end_turn") -> Handler:
    reply: Json = {
        "type": "message",
        "role": "assistant",
        "content": list(blocks),
        "stop_reason": stop_reason,
    }
    return lambda _: httpx.Response(200, json=reply)


def text(value: str) -> Json:
    return {"type": "text", "text": value}


THINKING: Json = {"type": "thinking", "thinking": "", "signature": "sig"}


def test_complete_asks_for_the_schema_as_structured_output_with_the_key() -> None:
    api = MessagesApi(message(THINKING, text('{"intent": "lock"}')))
    answer = api.chat().complete("route it", "bloquea", SCHEMA, timeout=3.0)
    assert answer == {"intent": "lock"}
    request = api.requests[0]
    assert request.headers["x-api-key"] == KEY
    assert request.headers["anthropic-version"] == ANTHROPIC_VERSION
    assert "authorization" not in request.headers
    assert api.body() == {
        "model": "claude-haiku-5-5",
        "max_tokens": MAX_TOKENS,
        "system": "route it",
        "messages": [{"role": "user", "content": "bloquea"}],
        "output_config": {"format": {"type": "json_schema", "schema": SCHEMA}},
    }
    assert request.extensions["timeout"]["read"] == 3.0


def test_a_schema_loses_the_keywords_the_api_refuses_and_every_object_is_closed() -> None:
    """The slot schema bounds a text slot with `maxLength`; binding checks it again."""
    slots: Json = {
        "type": "object",
        "properties": {
            "text": {"type": "string", "maxLength": 300, "minLength": 1},
            "count": {"type": "integer", "minimum": 1, "maximum": 10},
            "where": {"type": "object", "properties": {"x": {"type": "number"}}},
            "kept": {"enum": ["a", "none"]},
        },
    }
    assert anthropic_schema(slots) == {
        "type": "object",
        "properties": {
            "text": {"type": "string"},
            "count": {"type": "integer"},
            "where": {
                "type": "object",
                "properties": {"x": {"type": "number"}},
                "additionalProperties": False,
            },
            "kept": {"enum": ["a", "none"]},
        },
        "additionalProperties": False,
    }


def test_an_additional_properties_given_is_kept() -> None:
    """Left for the API to judge, as a provider failure if it refuses it."""
    given: Json = {"type": "object", "additionalProperties": True}
    assert anthropic_schema(given) == given


def test_write_asks_for_free_text_and_joins_the_text_blocks() -> None:
    api = MessagesApi(message(THINKING, text('Rebase "replays" commits.'), text("\n\n- uno")))
    assert api.chat().write("explain", "git rebase", timeout=45.0) == (
        'Rebase "replays" commits.\n\n- uno'
    )
    assert api.body() == {
        "model": "claude-haiku-5-5",
        "max_tokens": MAX_TOKENS,
        "system": "explain",
        "messages": [{"role": "user", "content": "git rebase"}],
    }
    assert api.requests[0].extensions["timeout"]["read"] == 45.0


def test_see_sends_the_image_as_a_base64_block_before_the_question() -> None:
    api = MessagesApi(message(text("Un error de **sintaxis**.")))
    seen = api.chat("claude-opus-5-5").see("look", "¿qué pone?", PNG, timeout=20.0)
    assert seen == "Un error de **sintaxis**."
    body = api.body()
    assert body["messages"] == [
        {
            "role": "user",
            "content": [
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": "image/png",
                        "data": base64.b64encode(PNG).decode("ascii"),
                    },
                },
                {"type": "text", "text": "¿qué pone?"},
            ],
        }
    ]
    assert "output_config" not in body


def test_warming_up_sends_nothing() -> None:
    api = MessagesApi(lambda _: pytest.fail("a warm-up must not be billed"))
    assert api.chat().warm_up() is None
    assert api.requests == []


def not_json(_: httpx.Request) -> httpx.Response:
    return httpx.Response(200, text="<html>")


def unauthorized(_: httpx.Request) -> httpx.Response:
    return httpx.Response(
        401,
        json={
            "type": "error",
            "error": {"type": "authentication_error", "message": "invalid x-api-key"},
        },
    )


def timed_out(request: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout("timed out", request=request)


def refused(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("refused", request=request)


@pytest.mark.parametrize(
    ("reply", "failure"),
    [
        (
            unauthorized,
            'claude: HTTP 401: {"type":"error","error":{"type":"authentication_error",'
            + '"message":"invalid x-api-key"}}',
        ),
        (timed_out, "claude: no answer from claude-haiku-5-5 within 3s"),
        (refused, f"claude: ConnectError at {BASE_URL}/messages"),
        (not_json, "claude: the reply is not JSON"),
        (message(THINKING), "claude: the reply has no message content"),
        (message(text("I think lock")), "claude: the model's answer is not JSON"),
        (message(text("{}"), stop_reason="refusal"), "claude: the model declined to answer"),
        (
            message(text('{"intent": "lo'), stop_reason="max_tokens"),
            f"claude: the answer was cut off at {MAX_TOKENS} tokens",
        ),
    ],
)
def test_a_bad_reply_is_a_failure_that_never_holds_the_key(reply: Handler, failure: str) -> None:
    answer = MessagesApi(reply).chat().complete("s", "t", SCHEMA, timeout=3.0)
    assert answer == Failure(failure)
    assert KEY not in str(answer)


@pytest.mark.parametrize(
    ("reply", "failure"),
    [
        (message(), "claude: the reply has no message content"),
        (message(text("  \n")), "claude: the reply has no message content"),
        (message(text("Lo sie"), stop_reason="max_tokens"), "claude: the answer was cut off"),
        (message(text("No."), stop_reason="refusal"), "claude: the model declined to answer"),
    ],
)
def test_free_text_that_is_empty_cut_off_or_refused_is_a_failure(
    reply: Handler, failure: str
) -> None:
    for answer in (
        MessagesApi(reply).chat().write("s", "t", timeout=45.0),
        MessagesApi(reply).chat().see("s", "t", PNG, timeout=45.0),
    ):
        assert isinstance(answer, Failure)
        assert str(answer).startswith(failure)


LOCAL = Link("ollama", "gemma4", Trust.LOCAL)
CLAUDE = Link("claude", "claude-haiku-5-5", Trust.CLOUD)


def test_a_failing_anthropic_provider_passes_the_question_down_the_chain() -> None:
    """D-095: an HTTP error from Anthropic is a provider failure like any other."""
    local: ChatModel = OllamaChat(
        "ollama",
        "http://127.0.0.1:11434",
        "gemma4",
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, json={"message": {"content": '{"intent": "lock"}'}})
        ),
    )
    log: list[str] = []
    chain = ModelChain(
        [(CLAUDE, MessagesApi(unauthorized).chat), (LOCAL, lambda: local)],
        budget=3.0,
        clock=ManualSeconds(),
        log=log.append,
    )
    assert chain.ask("route it", "bloquea", SCHEMA) == ModelReply({"intent": "lock"}, LOCAL)
    assert len(log) == 1
    assert "claude: HTTP 401" in log[0]
    assert KEY not in log[0]


def test_an_answering_anthropic_provider_is_named_with_its_trust() -> None:
    chain = ModelChain(
        [(CLAUDE, MessagesApi(message(text('{"intent": "lock"}'))).chat)],
        budget=3.0,
        clock=ManualSeconds(),
    )
    assert chain.ask("route it", "bloquea", SCHEMA) == ModelReply({"intent": "lock"}, CLAUDE)


PROVIDER = Provider(
    name="claude",
    kind=ProviderKind.ANTHROPIC,
    base_url=BASE_URL,
    trust=Trust.CLOUD,
    api_key="env:ANTHROPIC_API_KEY",
)


def test_bootstrap_builds_an_anthropic_model_with_the_key_resolved() -> None:
    built = build_chat_model(PROVIDER, "claude-haiku-5-5", {"ANTHROPIC_API_KEY": KEY})
    assert isinstance(built, AnthropicChat)


def test_bootstrap_fails_an_anthropic_model_whose_key_is_unset() -> None:
    built = build_chat_model(PROVIDER, "claude-haiku-5-5", {})
    assert built == Failure("claude: api_key: environment variable ANTHROPIC_API_KEY is not set")
