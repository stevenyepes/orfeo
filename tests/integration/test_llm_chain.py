"""A chain (D-095) over the real HTTP adapters: each way a provider fails passes the
question on to the next one, within what is left of the layer's time."""

from collections.abc import Callable

import httpx
import pytest

from orfeo.adapters.llm.chat import OllamaChat
from orfeo.application.chain import Link, ModelChain, ModelReply
from orfeo.application.ports import ChatModel, Failure, Json
from orfeo.domain.providers import Trust
from tests.fakes import ManualSeconds

SCHEMA: dict[str, Json] = {"type": "object", "properties": {"intent": {"enum": ["lock", "none"]}}}

type Handler = Callable[[httpx.Request], httpx.Response]


def refused(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("refused", request=request)


def timed_out(request: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout("timed out", request=request)


def overloaded(_: httpx.Request) -> httpx.Response:
    return httpx.Response(503, text="overloaded")


def not_json(_: httpx.Request) -> httpx.Response:
    return httpx.Response(200, text="<html>captive portal</html>")


def answer_not_json(_: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"message": {"role": "assistant", "content": "I think lock"}})


def answers(_: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200, json={"message": {"role": "assistant", "content": '{"intent": "lock"}'}}
    )


def unexpected(request: httpx.Request) -> httpx.Response:
    pytest.fail(f"unexpected request to {request.url}")


class Server:
    """Replies with `reply` after `seconds` of `clock`; keeps the time each request had."""

    def __init__(
        self, reply: Handler, clock: ManualSeconds | None = None, seconds: float = 0.0
    ) -> None:
        self.timeouts: list[float] = []
        self._reply: Handler = reply
        self._clock: ManualSeconds | None = clock
        self._seconds: float = seconds

    def __call__(self, request: httpx.Request) -> httpx.Response:
        timeout: dict[str, float] = request.extensions["timeout"]  # pyright: ignore[reportAny]
        self.timeouts.append(timeout["read"])
        if self._clock is not None:
            self._clock.advance(self._seconds)
        return self._reply(request)


def ollama(name: str, host: str, server: Server) -> ChatModel:
    return OllamaChat(name, f"http://{host}:11434", "gemma4", transport=httpx.MockTransport(server))


LOCAL = Link("ollama", "gemma4", Trust.LOCAL)
HOMELAB = Link("homelab", "gemma4", Trust.LAN)


@pytest.mark.parametrize(
    ("failing", "why"),
    [
        (refused, "ollama: ConnectError at http://127.0.0.1:11434/api/chat"),
        (timed_out, "ollama: no answer from gemma4 within 3s"),
        (overloaded, "ollama: HTTP 503: overloaded"),
        (not_json, "ollama: the reply is not JSON"),
        (answer_not_json, "ollama: the model's answer is not JSON"),
    ],
)
def test_each_way_a_provider_fails_falls_back_to_the_next(failing: Handler, why: str) -> None:
    clock = ManualSeconds()
    log: list[str] = []
    first, second = Server(failing, clock, 0.5), Server(answers)
    chain = ModelChain(
        [
            (LOCAL, lambda: ollama("ollama", "127.0.0.1", first)),
            (HOMELAB, lambda: ollama("homelab", "10.0.0.5", second)),
        ],
        budget=3.0,
        clock=clock,
        log=log.append,
    )
    assert chain.ask("route it", "echa el cierre", SCHEMA) == ModelReply(
        {"intent": "lock"}, HOMELAB
    )
    assert log == [f"slot LLM: homelab:gemma4 (lan) answered; {why}"]
    # One budget for the chain: the second gets what the first left.
    assert first.timeouts == [3.0]
    assert second.timeouts == [2.5]


def test_a_provider_that_just_failed_is_not_asked_again_at_once() -> None:
    first, second = Server(refused), Server(answers)
    chain = ModelChain(
        [
            (LOCAL, lambda: ollama("ollama", "127.0.0.1", first)),
            (HOMELAB, lambda: ollama("homelab", "10.0.0.5", second)),
        ],
        budget=3.0,
        clock=ManualSeconds(),
    )
    for _ in range(3):
        assert chain.ask("s", "t", SCHEMA) == ModelReply({"intent": "lock"}, HOMELAB)
    assert (len(first.timeouts), len(second.timeouts)) == (1, 3)


def test_a_reply_that_answers_is_never_passed_on() -> None:
    chain = ModelChain(
        [
            (LOCAL, lambda: ollama("ollama", "127.0.0.1", Server(answers))),
            (HOMELAB, lambda: ollama("homelab", "10.0.0.5", Server(unexpected))),
        ],
        budget=3.0,
        clock=ManualSeconds(),
    )
    assert chain.ask("s", "t", SCHEMA) == ModelReply({"intent": "lock"}, LOCAL)


def test_every_failure_is_named_when_none_answers() -> None:
    chain = ModelChain(
        [
            (LOCAL, lambda: ollama("ollama", "127.0.0.1", Server(refused))),
            (HOMELAB, lambda: ollama("homelab", "10.0.0.5", Server(overloaded))),
        ],
        budget=3.0,
        clock=ManualSeconds(),
    )
    assert chain.ask("s", "t", SCHEMA) == Failure(
        "ollama: ConnectError at http://127.0.0.1:11434/api/chat; homelab: HTTP 503: overloaded"
    )
