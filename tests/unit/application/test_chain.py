"""A layer's chain of providers (D-095): order, one time budget, a short memory of
failures, lazy building, and a log that names entries but never what was said."""

import pytest

from orfeo.application.chain import PRIME_SECONDS, Link, ModelChain, ModelReply
from orfeo.application.ports import ChatModel, Failure, Json
from orfeo.domain.providers import BENCH_SECONDS, MIN_TRY_SECONDS, Trust
from orfeo.domain.trouble import Trouble
from tests.fakes import ManualSeconds, ScriptedChat, chain_of

ANSWER: Json = {"intent": "lock"}
REFUSED = Failure("p0: ConnectError at http://127.0.0.1:11434/api/chat")
SLOW = Failure("p0: no answer from m0 within 3s")
SAID = "manda a Marta que la clave es 1234"

FIRST = Link("p0", "m0", Trust.LOCAL)
SECOND = Link("p1", "m1", Trust.LAN)


class Slow:
    """A model that takes `seconds` of `clock` to fail, the way a timeout does."""

    def __init__(self, clock: ManualSeconds, seconds: float) -> None:
        self._clock: ManualSeconds = clock
        self._seconds: float = seconds
        self.timeouts: list[float] = []

    def complete(self, system: str, text: str, schema: object, *, timeout: float) -> Failure:
        del system, text, schema
        self.timeouts.append(timeout)
        self._clock.advance(min(self._seconds, timeout))
        return SLOW

    def write(self, system: str, text: str, *, timeout: float) -> Failure:
        return self.complete(system, text, None, timeout=timeout)

    def see(self, system: str, text: str, image: bytes, *, timeout: float) -> Failure:
        del image
        return self.complete(system, text, None, timeout=timeout)

    def warm_up(self) -> Failure | None:
        pytest.fail("warmed a fallback")


def test_the_first_entry_that_answers_is_the_reply() -> None:
    first = ScriptedChat(ANSWER)
    chain = chain_of(first, ScriptedChat())
    assert chain.ask("s", "t", {}) == ModelReply(ANSWER, FIRST)
    assert first.timeouts == [3.0]


def test_a_failing_entry_passes_the_question_on_and_the_log_says_why() -> None:
    log: list[str] = []
    chain = chain_of(
        ScriptedChat(REFUSED), ScriptedChat(ANSWER), trusts=(Trust.LOCAL, Trust.LAN), log=log.append
    )
    assert chain.ask("route it", SAID, {}) == ModelReply(ANSWER, SECOND)
    assert log == [f"slot LLM: p1:m1 (lan) answered; {REFUSED}"]
    assert all(SAID not in line and "route it" not in line for line in log)


def test_when_every_entry_fails_the_failure_names_each() -> None:
    second = Failure("p1: HTTP 503: overloaded")
    chain = chain_of(ScriptedChat(REFUSED), ScriptedChat(second))
    failed = chain.ask("s", "t", {})
    assert failed == Failure(f"{REFUSED}; {second}")
    assert isinstance(failed, Failure)
    assert failed.told is Trouble.MODEL_DOWN


def test_a_chain_of_one_fails_as_its_model_does() -> None:
    failed = chain_of(ScriptedChat(REFUSED)).ask("s", "t", {})
    assert failed == REFUSED
    assert isinstance(failed, Failure)
    assert failed.told is Trouble.MODEL_DOWN


def test_the_chain_shares_one_time_budget() -> None:
    clock = ManualSeconds()
    slow = Slow(clock, 1.0)
    second = ScriptedChat(ANSWER)
    chain = chain_of(slow, second, budget=3.0, clock=clock)
    assert chain.ask("s", "t", {}) == ModelReply(ANSWER, Link("p1", "m1", Trust.LOCAL))
    assert slow.timeouts == [3.0]
    assert second.timeouts == [2.0]


def test_no_entry_starts_with_less_than_the_least_time_to_answer_in() -> None:
    clock = ManualSeconds()
    slow = Slow(clock, 3.0 - MIN_TRY_SECONDS / 2)
    chain = chain_of(slow, ScriptedChat(), budget=3.0, clock=clock)
    failure = chain.ask("s", "t", {})
    assert failure == Failure(f"{SLOW}; p1:m1: not tried, 0.2s left")


def test_a_timeout_spends_the_whole_budget_so_the_fallback_waits_for_the_next_ask() -> None:
    clock = ManualSeconds()
    slow = Slow(clock, 3.0)
    second = ScriptedChat(ANSWER)
    chain = chain_of(slow, second, budget=3.0, clock=clock)
    assert chain.ask("s", "t", {}) == Failure(f"{SLOW}; p1:m1: not tried, 0.0s left")
    assert chain.ask("s", "t", {}) == ModelReply(ANSWER, Link("p1", "m1", Trust.LOCAL))
    assert slow.timeouts == [3.0]


def test_a_failed_entry_is_benched_then_tried_first_again() -> None:
    clock = ManualSeconds()
    log: list[str] = []
    first = ScriptedChat(REFUSED, ANSWER)
    second = ScriptedChat(ANSWER, ANSWER)
    chain = chain_of(first, second, clock=clock, log=log.append)
    assert chain.ask("s", "t", {}) == ModelReply(ANSWER, Link("p1", "m1", Trust.LOCAL))
    # Benched: the next ask goes straight to the second; the first is not called.
    assert chain.ask("s", "t", {}) == ModelReply(ANSWER, Link("p1", "m1", Trust.LOCAL))
    assert len(first.calls) == 1
    assert log[-1] == "slot LLM: p1:m1 (local) answered; p0:m0: benched, failed in the last 60s"
    clock.advance(BENCH_SECONDS)
    assert chain.ask("s", "t", {}) == ModelReply(ANSWER, FIRST)
    assert (len(first.calls), len(second.calls)) == (2, 2)


def test_a_benched_entry_is_still_tried_when_the_others_fail() -> None:
    log: list[str] = []
    first = ScriptedChat(REFUSED, ANSWER)
    second = ScriptedChat(ANSWER, Failure("p1: HTTP 500: boom"))
    chain = chain_of(first, second, log=log.append)
    _ = chain.ask("s", "t", {})
    assert chain.ask("s", "t", {}) == ModelReply(ANSWER, FIRST)
    assert (len(first.calls), len(second.calls)) == (2, 2)
    assert log[-1] == "slot LLM: p0:m0 (local) answered; p1: HTTP 500: boom"


def test_an_answer_clears_the_bench() -> None:
    first = ScriptedChat(REFUSED, REFUSED)
    second = ScriptedChat(Failure("p1: HTTP 500: boom"), ANSWER, ANSWER)
    chain = chain_of(first, second)
    assert isinstance(chain.ask("s", "t", {}), Failure)
    # Both benched: tried as written, and the second answers.
    assert chain.ask("s", "t", {}) == ModelReply(ANSWER, Link("p1", "m1", Trust.LOCAL))
    # Its answer cleared its bench, so it now goes before the first, still benched.
    assert chain.ask("s", "t", {}) == ModelReply(ANSWER, Link("p1", "m1", Trust.LOCAL))
    assert (len(first.calls), len(second.calls)) == (2, 3)


def test_entries_are_built_at_first_use_and_only_the_first_is_warmed() -> None:
    built: list[str] = []
    first = ScriptedChat(REFUSED)
    second = ScriptedChat(ANSWER)

    def build(name: str, chat: ChatModel) -> ChatModel:
        built.append(name)
        return chat

    chain = ModelChain(
        [
            (FIRST, lambda: build("p0", first)),
            (SECOND, lambda: build("p1", second)),
        ],
        budget=3.0,
        clock=ManualSeconds(),
    )
    assert chain.warm_up() is None
    assert (built, first.warmed, second.warmed) == (["p0"], 1, 0)
    assert chain.ask("s", "t", {}) == ModelReply(ANSWER, SECOND)
    assert built == ["p0", "p1"]
    assert second.warmed == 0


def test_a_first_entry_that_fails_to_warm_is_benched() -> None:
    first = ScriptedChat(warm=Failure("p0: ConnectError at http://127.0.0.1:11434/api/chat"))
    second = ScriptedChat(ANSWER)
    chain = chain_of(first, second)
    assert chain.warm_up() == Failure("p0: ConnectError at http://127.0.0.1:11434/api/chat")
    assert chain.ask("s", "t", {}) == ModelReply(ANSWER, Link("p1", "m1", Trust.LOCAL))
    assert first.calls == []


def test_priming_reads_the_prompt_once_until_the_model_is_loaded_again() -> None:
    first = ScriptedChat(ANSWER, ANSWER, ANSWER)
    chain = chain_of(first, ScriptedChat())
    assert chain.prime("s", {}) is None
    assert chain.prime("s", {}) is None
    assert [system for system, _, _ in first.calls] == ["s"]
    assert first.timeouts == [PRIME_SECONDS]
    assert chain.prime("other", {}) is None
    assert chain.warm_up() is None
    assert chain.prime("other", {}) is None
    assert [system for system, _, _ in first.calls] == ["s", "other", "other"]


def test_a_prompt_that_was_not_read_is_tried_again_and_benches_nothing() -> None:
    first = ScriptedChat(SLOW, ANSWER, ANSWER)
    chain = chain_of(first, ScriptedChat())
    assert chain.prime("s", {}) == SLOW
    assert chain.ask("s", "t", {}) == ModelReply(ANSWER, FIRST)
    assert chain.prime("s", {}) is None
    assert len(first.calls) == 3


@pytest.mark.parametrize("trust", [Trust.LAN, Trust.CLOUD])
def test_nothing_is_sent_off_the_machine_to_prime(trust: Trust) -> None:
    assert chain_of(ScriptedChat(), trusts=[trust]).prime("s", {}) is None


def test_an_entry_that_cannot_be_built_fails_like_an_unreachable_one() -> None:
    log: list[str] = []
    key = Failure("p0: api_key: environment variable KEY is not set")
    chain = chain_of(key, ScriptedChat(ANSWER, ANSWER), log=log.append)
    assert chain.ask("s", "t", {}) == ModelReply(ANSWER, Link("p1", "m1", Trust.LOCAL))
    assert log == [f"slot LLM: p0:m0 off: {key}", f"slot LLM: p1:m1 (local) answered; {key}"]


def test_an_image_goes_to_each_entry_tried_within_the_budget_it_is_given() -> None:
    clock = ManualSeconds()
    slow = Slow(clock, 1.0)
    second = ScriptedChat("Un error de sintaxis.")
    chain = chain_of(slow, second, budget=3.0, clock=clock)
    reply = chain.see("look", "¿qué pone?", b"\x89PNG", budget=45.0)
    assert reply == ModelReply("Un error de sintaxis.", Link("p1", "m1", Trust.LOCAL))
    assert slow.timeouts == [45.0]
    assert second.images == [b"\x89PNG"]
    assert second.writes == [("look", "¿qué pone?", 44.0)]
