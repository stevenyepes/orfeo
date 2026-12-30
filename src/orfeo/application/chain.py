"""A model layer's chain of providers (D-095): its own provider and model, then each
`fallback`, tried in order while the ones before fail, within one time budget."""

import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from orfeo.application.ports import ChatModel, Failure, Json
from orfeo.domain.providers import BENCH_SECONDS, MIN_TRY_SECONDS, Trust, try_order
from orfeo.domain.trouble import Trouble

PRIME_SECONDS = 60.0
"""Reading a prompt with the model's weights not yet in memory: no one is waiting."""
PRIMING = "hola"
"""What is asked with a prompt only to have it read; the answer is dropped."""

type Log = Callable[[str], None]
type Build = Callable[[], ChatModel | Failure]
type Call = Callable[[ChatModel, float], Json | Failure]


def _quiet(_message: str) -> None:
    return None


@dataclass(frozen=True, slots=True)
class Link:
    """One entry of a chain: the provider, its model, and how far the provider is."""

    provider: str
    model: str
    trust: Trust

    def __str__(self) -> str:
        return f"{self.provider}:{self.model}"


@dataclass(frozen=True, slots=True)
class ModelReply:
    """A model's answer, parsed, and the entry of the chain that gave it."""

    content: Json
    link: Link


class ModelChain:
    """Asks each entry in turn until one answers.

    Any failure an entry returns moves on to the next one: unreachable, too slow, an HTTP
    error, or a reply that is not the JSON asked for. What the answer *says* is not
    judged here; a reading outside the catalog is the caller's to refuse, and is not
    asked again elsewhere.

    The layer's `budget` (its `timeout_seconds`) bounds the whole chain: each entry gets
    what is left of it, and none is started with less than `MIN_TRY_SECONDS`. An entry
    that fails is benched for `BENCH_SECONDS`: tried after the others, so the next
    utterances do not wait for it again. Benches live in memory only.

    Each entry's `ChatModel` is built at its first use, resolving its key then; one that
    cannot be built fails like an unreachable one, and says why once.

    Thread-safe: utterances and dictations reach the same chain from worker threads."""

    def __init__(
        self,
        links: Sequence[tuple[Link, Build]],
        *,
        budget: float,
        clock: Callable[[], float] = time.monotonic,
        name: str = "slot",
        log: Log = _quiet,
    ) -> None:
        self._links: tuple[Link, ...] = tuple(link for link, _ in links)
        self._builds: Mapping[Link, Build] = dict(links)
        self._budget: float = budget
        self._clock: Callable[[], float] = clock
        self._name: str = name
        self._log: Log = log
        self._built: dict[Link, ChatModel | Failure] = {}
        self._benched: dict[Link, float] = {}
        self._primed: str | None = None
        self._lock: threading.Lock = threading.Lock()

    @property
    def links(self) -> tuple[Link, ...]:
        """Every entry, as configured: the layer's own first."""
        return self._links

    @property
    def budget(self) -> float:
        """The layer's time budget, in seconds, for one question to the whole chain."""
        return self._budget

    def ask(
        self, system: str, text: str, schema: Mapping[str, Json], *, budget: float | None = None
    ) -> ModelReply | Failure:
        """The first answer an entry gives, or every entry's failure, within `budget`
        seconds for the whole chain: the layer's own unless given, as a plan gives what
        it has left (D-116)."""
        return self._run(
            lambda model, left: model.complete(system, text, schema, timeout=left),
            self._budget if budget is None else budget,
        )

    def see(self, system: str, text: str, image: bytes, *, budget: float) -> ModelReply | Failure:
        """`write`, with a PNG `image` beside the text (D-111, D-115); its content is a
        `str`."""
        return self._run(lambda model, left: model.see(system, text, image, timeout=left), budget)

    def write(self, system: str, text: str, *, budget: float) -> ModelReply | Failure:
        """The first free-text answer an entry gives (D-094), within `budget` seconds for
        the whole chain rather than the layer's own; its content is a `str`."""
        return self._run(lambda model, left: model.write(system, text, timeout=left), budget)

    def _run(self, call: Call, budget: float) -> ModelReply | Failure:
        start = self._clock()
        with self._lock:
            order = try_order(self._links, self._benched, start)
        failures: list[str] = []
        for link in order:
            left = budget - (self._clock() - start)
            if failures and left < MIN_TRY_SECONDS:
                failures.append(f"{link}: not tried, {max(left, 0):.1f}s left")
                break
            answer = self._complete(link, call, left)
            if isinstance(answer, Failure):
                failures.append(str(answer))
                self._bench(link)
                continue
            self._answered(link, order, failures)
            return ModelReply(answer, link)
        # Whatever each entry's reason, the user hears only that no model answered.
        return Failure("; ".join(failures), told=Trouble.MODEL_DOWN)

    def warm_up(self) -> Failure | None:
        """Loads the layer's own model; fallbacks wait for their first use. One that
        fails to load is benched, so the first utterance goes straight past it."""
        link = self._links[0]
        self._primed = None
        model = self._model(link)
        failure = model if isinstance(model, Failure) else model.warm_up()
        if failure is not None:
            self._bench(link)
        return failure

    def prime(self, system: str, schema: Mapping[str, Json]) -> Failure | None:
        """Has the layer's own model read `system` before anyone waits for it (D-259): a
        local server keeps what it read, and answers the first utterance from it. Once per
        prompt, until `warm_up` loads the model again. Local only: elsewhere it would be
        billed, or would leave the machine with nothing said. A failure benches nothing."""
        link = self._links[0]
        if link.trust is not Trust.LOCAL or self._primed == system:
            return None
        answer = self._complete(
            link,
            lambda model, left: model.complete(system, PRIMING, schema, timeout=left),
            PRIME_SECONDS,
        )
        if isinstance(answer, Failure):
            return answer
        self._primed = system
        return None

    def _complete(self, link: Link, call: Call, timeout: float) -> Json | Failure:
        model = self._model(link)
        if isinstance(model, Failure):
            return model
        return call(model, timeout)

    def _model(self, link: Link) -> ChatModel | Failure:
        with self._lock:
            built = self._built.get(link)
            if built is None:
                built = self._built[link] = self._builds[link]()
                if isinstance(built, Failure):
                    self._log(f"{self._name} LLM: {link} off: {built}")
        return built

    def _bench(self, link: Link) -> None:
        with self._lock:
            self._benched[link] = self._clock() + BENCH_SECONDS

    def _answered(self, link: Link, order: Sequence[Link], failures: Sequence[str]) -> None:
        """Clears its bench, and says which entry answered whenever it was not the
        layer's own or others failed first: why they failed, or that they were benched.
        Never what was asked or answered."""
        with self._lock:
            _ = self._benched.pop(link, None)
        if link == self._links[0] and not failures:
            return
        tried = order[: order.index(link)]
        benched = [
            f"{earlier}: benched, failed in the last {BENCH_SECONDS:g}s"
            for earlier in self._links[: self._links.index(link)]
            if earlier not in tried
        ]
        self._log(
            f"{self._name} LLM: {link} ({link.trust}) answered; " + "; ".join([*failures, *benched])
        )
