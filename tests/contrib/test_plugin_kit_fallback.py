"""`plugin_kit.fallback` (D-155): sources tried in order within one deadline."""

from collections.abc import Callable

import pytest

from plugin_kit import AllFailed, Answered, Attempt, Deadline, FetchError, first_answer


class Clock:
    def __init__(self) -> None:
        self.now: float = 100.0

    def __call__(self) -> float:
        return self.now


def answering(value: float) -> Callable[[float], float]:
    def fetch(left: float) -> float:
        del left
        return value

    return fetch


def failing(error: Exception) -> Callable[[float], float]:
    def fetch(left: float) -> float:
        del left
        raise error

    return fetch


def never(left: float) -> float:
    pytest.fail(f"a source was asked after the answer, with {left} s left")


def test_the_first_source_that_answers_is_used_and_named() -> None:
    attempts = [Attempt("banrep", answering(3630.89)), Attempt("backup", never)]
    assert first_answer(attempts, Deadline(4)) == Answered("banrep", 3630.89)


def test_a_failure_or_an_unreadable_answer_passes_to_the_next() -> None:
    attempts = [
        Attempt("banrep", failing(FetchError("www.banrep.gov.co: HTTP 503"))),
        Attempt("rates", failing(KeyError("rate"))),
        Attempt("other", failing(TypeError("not a list"))),
        Attempt("last", answering(3631.0)),
    ]
    assert first_answer(attempts, Deadline(4)) == Answered("last", 3631.0)


def test_when_every_source_fails_each_reason_is_kept() -> None:
    attempts = [
        Attempt("banrep", failing(FetchError("www.banrep.gov.co: HTTP 503"))),
        Attempt("rates", failing(ValueError("bad number"))),
    ]
    with pytest.raises(AllFailed) as failed:
        _ = first_answer(attempts, Deadline(4))
    assert failed.value.failures == [
        ("banrep", "www.banrep.gov.co: HTTP 503"),
        ("rates", "unexpected answer (ValueError)"),
    ]
    assert str(failed.value) == (
        "banrep: www.banrep.gov.co: HTTP 503; rates: unexpected answer (ValueError)"
    )


def test_each_source_gets_the_time_left_and_none_once_it_is_out() -> None:
    clock = Clock()
    lefts: list[float] = []

    def slow(left: float) -> float:
        lefts.append(left)
        clock.now += 3.0
        raise FetchError("a.example: TimeoutError")

    def second(left: float) -> float:
        lefts.append(left)
        clock.now += 1.5
        raise FetchError("b.example: TimeoutError")

    attempts = [Attempt("a", slow), Attempt("b", second), Attempt("c", never)]
    with pytest.raises(AllFailed) as failed:
        _ = first_answer(attempts, Deadline(4, clock))
    assert lefts == [4.0, 1.0]
    assert failed.value.failures[-1] == ("c", "no time left")


def test_a_programming_error_is_not_a_source_failing() -> None:
    with pytest.raises(ZeroDivisionError):
        _ = first_answer([Attempt("a", failing(ZeroDivisionError()))], Deadline(4))
