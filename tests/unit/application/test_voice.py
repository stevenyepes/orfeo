import threading
from concurrent.futures import Future, ThreadPoolExecutor

import pytest

from orfeo.application.llm_matcher import LayerChoice
from orfeo.application.ports import Failure
from orfeo.application.voice import Narrator, Said, Saying, Stopped, Voices
from orfeo.domain.language import Language
from orfeo.domain.providers import LayerSettings, Provider, ProviderKind, Trust
from orfeo.domain.voice import Engine, Sound
from tests.fakes import HeldOutput, HeldVoices, ManualClock, ScriptedVoices

HELLO = Sound(bytes(48_000), 24_000)
"""One second of voice."""
OTHER = Sound(bytes(24_000), 24_000)


class Seconds:
    def __init__(self) -> None:
        self.now: float = 100.0

    def __call__(self) -> float:
        return self.now


class Ticking:
    """A clock a second later at every reading: a voice that ended is past its tail by
    the next look."""

    def __init__(self) -> None:
        self.now: float = 100.0

    def __call__(self) -> float:
        self.now += 1.0
        return self.now


def narrator(
    engine: ScriptedVoices | HeldVoices,
    output: HeldOutput,
    clock: Seconds | Ticking | None = None,
) -> Narrator:
    return Narrator(engine, output, clock=clock or Seconds(), tail=0.5)


def saying(pool: ThreadPoolExecutor, voice: Narrator, text: str = "Doce.") -> Future[Saying]:
    return pool.submit(voice.say, text, Language.ES, "ef_dora")


def started(output: HeldOutput) -> None:
    assert output.started.acquire(timeout=5), "nothing started playing"


def test_says_the_text_in_its_language_and_hushes_for_the_tail() -> None:
    engine, output, clock = ScriptedVoices(HELLO), HeldOutput(None), Seconds()
    voice = narrator(engine, output, clock)
    assert not voice.hushed()
    with ThreadPoolExecutor(1) as pool:
        said = saying(pool, voice)
        started(output)
        assert voice.speaking
        assert voice.hushed()
        clock.now = 101.0
        output.playbacks[0].finish()
        assert said.result(5) == Said(1.0)
    assert engine.calls == [("Doce.", Language.ES, "ef_dora")]
    assert output.playbacks[0].sound == HELLO
    assert not voice.speaking
    clock.now = 101.4
    assert voice.hushed()
    clock.now = 101.5
    assert not voice.hushed()


def test_stop_cuts_the_voice_off() -> None:
    output = HeldOutput(None)
    voice = narrator(ScriptedVoices(HELLO), output)
    with ThreadPoolExecutor(1) as pool:
        said = saying(pool, voice)
        started(output)
        assert voice.stop()
        assert said.result(5) == Stopped()
    assert output.playbacks[0].stopped
    assert not voice.speaking
    assert voice.hushed()


def test_stop_with_nothing_said_does_nothing() -> None:
    voice = narrator(ScriptedVoices(), HeldOutput())
    assert not voice.stop()
    assert not voice.hushed()


def test_stop_during_synthesis_plays_nothing() -> None:
    gate = threading.Event()
    engine = ScriptedVoices(HELLO, gate=gate)
    voice = narrator(engine, HeldOutput())
    with ThreadPoolExecutor(1) as pool:
        said = saying(pool, voice)
        while not engine.calls:
            threading.Event().wait(0.01)
        assert not voice.stop()
        gate.set()
        assert said.result(5) == Stopped()


def test_a_newer_answer_takes_the_place_of_the_one_being_said() -> None:
    output = HeldOutput(None, None)
    voice = narrator(ScriptedVoices(HELLO, OTHER), output)
    with ThreadPoolExecutor(2) as pool:
        first = saying(pool, voice, "Doce.")
        started(output)
        second = saying(pool, voice, "Quince.")
        assert first.result(5) == Stopped()
        started(output)
        assert output.playbacks[0].stopped
        assert voice.speaking
        output.playbacks[1].finish()
        assert second.result(5) == Said(0.5)


def test_an_engine_failure_is_returned_and_nothing_plays() -> None:
    failure = Failure("kokoro: no voice for es")
    voice = narrator(ScriptedVoices(failure), HeldOutput())
    assert voice.say("Doce.", Language.ES, "ef_dora") == failure
    assert not voice.hushed()


def test_an_output_that_cannot_start_or_fails_is_returned() -> None:
    cannot = Failure("pw-play: program not found")
    broke = Failure("pw-play: exit status 1")
    output = HeldOutput(cannot, ("fails", broke))
    voice = narrator(ScriptedVoices(HELLO, HELLO), output)
    assert voice.say("Doce.", Language.ES, "ef_dora") == cannot
    with ThreadPoolExecutor(1) as pool:
        said = saying(pool, voice)
        started(output)
        output.playbacks[0].finish()
        assert said.result(5) == broke


def test_the_default_clock_is_monotonic() -> None:
    _ = ManualClock
    voice = Narrator(ScriptedVoices(), HeldOutput())
    assert not voice.hushed()


def test_a_newer_answer_silences_the_old_voice_even_when_it_cannot_be_said() -> None:
    output = HeldOutput(None)
    failure = Failure("kokoro: no voice for es")
    voice = narrator(ScriptedVoices(HELLO, failure), output)
    with ThreadPoolExecutor(1) as pool:
        first = saying(pool, voice)
        started(output)
        assert voice.say("Quince.", Language.ES, "ef_dora") == failure
        assert first.result(5) == Stopped()
    assert output.playbacks[0].stopped


# --- sentence by sentence (D-102) ---------------------------------------------------

FIRST = "La capital de Australia es Canberra."
SECOND = "Sídney es solo la ciudad más grande."
BOTH = f"{FIRST} {SECOND}"


def test_the_first_sentence_plays_while_the_next_is_made() -> None:
    engine, output = HeldVoices({FIRST: HELLO, SECOND: OTHER}), HeldOutput(None, None)
    voice = narrator(engine, output)
    with ThreadPoolExecutor(1) as pool:
        said = saying(pool, voice, BOTH)
        engine.asked(FIRST)
        assert not engine.was_asked(SECOND)
        engine.release(FIRST)
        started(output)
        engine.asked(SECOND)
        assert not engine.made(SECOND)
        assert [p.sound for p in output.playbacks] == [HELLO]
        engine.release(SECOND)
        output.playbacks[0].finish()
        started(output)
        assert output.playbacks[1].sound == OTHER
        output.playbacks[1].finish()
        assert said.result(5) == Said(1.5)
    assert engine.calls == [
        (FIRST, Language.ES, "ef_dora"),
        (SECOND, Language.ES, "ef_dora"),
    ]


def test_the_voice_stays_hushed_between_sentences() -> None:
    engine, output = HeldVoices({FIRST: HELLO, SECOND: OTHER}), HeldOutput(None, None)
    voice = narrator(engine, output, Ticking())
    with ThreadPoolExecutor(1) as pool:
        said = saying(pool, voice, BOTH)
        engine.release(FIRST)
        started(output)
        output.playbacks[0].finish()
        for _ in range(30):
            assert voice.speaking
            assert voice.hushed()
            threading.Event().wait(0.01)
        engine.release(SECOND)
        started(output)
        output.playbacks[1].finish()
        assert said.result(5) == Said(1.5)
    assert not voice.speaking
    assert not voice.hushed()


def test_stop_during_the_first_sentence_says_no_other() -> None:
    engine, output = HeldVoices({FIRST: HELLO, SECOND: OTHER}), HeldOutput(None)
    voice = narrator(engine, output)
    with ThreadPoolExecutor(1) as pool:
        said = saying(pool, voice, BOTH)
        engine.release(FIRST)
        started(output)
        engine.asked(SECOND)
        assert voice.stop()
        engine.release(SECOND)
        assert said.result(5) == Stopped()
    assert output.playbacks[0].stopped
    assert not voice.speaking


def test_stop_between_sentences_is_a_voice_heard_and_says_no_other() -> None:
    engine, output = HeldVoices({FIRST: HELLO, SECOND: OTHER}), HeldOutput(None)
    voice = narrator(engine, output)
    with ThreadPoolExecutor(1) as pool:
        said = saying(pool, voice, BOTH)
        engine.release(FIRST)
        started(output)
        output.playbacks[0].finish()
        # Time for the narrator to reach the gap; nothing the test can wait on marks it.
        threading.Event().wait(0.1)
        assert voice.stop()
        assert not voice.speaking
        engine.release(SECOND)
        assert said.result(5) == Stopped()
    assert voice.hushed()


def test_a_newer_answer_cuts_one_off_mid_way_and_its_next_sentence_is_dropped() -> None:
    engine = HeldVoices({FIRST: HELLO, SECOND: HELLO, "Quince.": OTHER})
    output = HeldOutput(None, None)
    voice = narrator(engine, output)
    with ThreadPoolExecutor(2) as pool:
        first = saying(pool, voice, BOTH)
        engine.release(FIRST)
        started(output)
        engine.asked(SECOND)
        second = saying(pool, voice, "Quince.")
        assert first.result(5) == Stopped()
        assert output.playbacks[0].stopped
        engine.release(SECOND)
        engine.release("Quince.")
        started(output)
        output.playbacks[1].finish()
        assert second.result(5) == Said(0.5)
    assert [p.sound for p in output.playbacks] == [HELLO, OTHER]


def test_a_later_sentence_that_cannot_be_made_ends_the_voice_there() -> None:
    failure = Failure("phonon: synthesis failed")
    engine, output = HeldVoices({FIRST: HELLO, SECOND: failure}), HeldOutput(None)
    voice = narrator(engine, output)
    with ThreadPoolExecutor(1) as pool:
        said = saying(pool, voice, BOTH)
        engine.release(FIRST)
        engine.release(SECOND)
        started(output)
        output.playbacks[0].finish()
        assert said.result(5) == failure
    assert not voice.speaking
    assert voice.hushed()


# --- the engine in force (D-097) ------------------------------------------------------

HOMELAB = Provider(
    name="homelab", kind=ProviderKind.OPENAI, base_url="http://h:8880/v1", trust=Trust.LAN
)
LOCAL = LayerChoice(LayerSettings(), None)
REMOTE = LayerChoice(LayerSettings("homelab", "kokoro"), HOMELAB)


KOKORO_ONLY = lambda: ("ef_dora", "af_heart")  # noqa: E731


class Built:
    """Engines to hand out, in turn; one build too many fails the test."""

    def __init__(self, *engines: ScriptedVoices | Failure) -> None:
        self._engines: list[ScriptedVoices | Failure] = list(engines)
        self.calls: int = 0

    def __call__(self, *_: object) -> ScriptedVoices | Failure:
        if not self._engines:
            pytest.fail("unexpected engine build")
        self.calls += 1
        return self._engines.pop(0)


def test_without_a_provider_the_local_engine_speaks_and_is_built_once() -> None:
    here = ScriptedVoices(HELLO, OTHER)
    local, remote = Built(here), Built()
    voices = Voices(lambda: LOCAL, KOKORO_ONLY, local, remote)
    assert voices.synthesize("Doce.", Language.ES, "ef_dora") == HELLO
    assert voices.load() is None
    assert voices.synthesize("Twelve.", Language.EN, "af_heart") == OTHER
    assert here.calls == [("Doce.", Language.ES, "ef_dora"), ("Twelve.", Language.EN, "af_heart")]
    assert (local.calls, here.loads) == (1, 1)


def test_a_local_engine_that_cannot_be_built_is_tried_again() -> None:
    missing = Failure("kokoro-82m-v1.0 is missing onnx/model.onnx: run `orfeo models pull`")
    here = ScriptedVoices(HELLO)
    voices = Voices(lambda: LOCAL, KOKORO_ONLY, Built(missing, here), Built())
    assert voices.load() == missing
    assert voices.synthesize("Doce.", Language.ES, "ef_dora") == HELLO


def test_a_provider_is_built_once_per_choice_and_a_failure_said_once() -> None:
    there = ScriptedVoices(HELLO)
    no_key = Failure("homelab: no secret")
    logged: list[str] = []
    other = LayerChoice(LayerSettings("homelab", "other"), HOMELAB)
    choices = [REMOTE, REMOTE, other, other]
    voices = Voices(
        lambda: choices.pop(0), KOKORO_ONLY, Built(), Built(there, no_key), log=logged.append
    )
    assert voices.synthesize("Doce.", Language.ES, "ef_dora") == HELLO
    assert voices.load() is None
    assert voices.synthesize("x", Language.ES, "ef_dora") == no_key
    assert voices.synthesize("x", Language.ES, "ef_dora") == no_key
    assert logged == ["remote voice off: homelab: no secret"]


class ByEngine:
    """Local engines to hand out by `Engine`, each once; any other build fails the test."""

    def __init__(self, **engines: ScriptedVoices | Failure) -> None:
        self._engines: dict[Engine, ScriptedVoices | Failure] = {
            Engine(name): engine for name, engine in engines.items()
        }
        self.calls: list[Engine] = []

    def __call__(self, engine: Engine) -> ScriptedVoices | Failure:
        if engine not in self._engines:
            pytest.fail(f"unexpected build of {engine}")
        self.calls.append(engine)
        return self._engines.pop(engine)


def test_each_voice_is_made_by_the_engine_it_names_and_a_bare_one_by_kokoro() -> None:
    phonon, kokoro = ScriptedVoices(HELLO, HELLO), ScriptedVoices(OTHER)
    local = ByEngine(phonon=phonon, kokoro=kokoro)
    voices = Voices(lambda: LOCAL, KOKORO_ONLY, local, Built())
    assert voices.synthesize("Doce.", Language.ES, "phonon:Nico") == HELLO
    assert voices.synthesize("Twelve.", Language.EN, "af_heart") == OTHER
    assert voices.synthesize("Trece.", Language.ES, "phonon:Nico") == HELLO
    assert phonon.calls == [("Doce.", Language.ES, "Nico"), ("Trece.", Language.ES, "Nico")]
    assert kokoro.calls == [("Twelve.", Language.EN, "af_heart")]
    assert local.calls == [Engine.PHONON, Engine.KOKORO]


def test_with_a_provider_only_a_bare_voice_is_sent_to_it() -> None:
    there, phonon, kokoro = ScriptedVoices(HELLO), ScriptedVoices(OTHER), ScriptedVoices(OTHER)
    voices = Voices(
        lambda: REMOTE, KOKORO_ONLY, ByEngine(phonon=phonon, kokoro=kokoro), Built(there)
    )
    assert voices.synthesize("Twelve.", Language.EN, "af_heart") == HELLO
    assert voices.synthesize("Doce.", Language.ES, "phonon:Nico") == OTHER
    assert voices.synthesize("Doce.", Language.ES, "kokoro:ef_dora") == OTHER
    assert there.calls == [("Twelve.", Language.EN, "af_heart")]
    assert kokoro.calls == [("Doce.", Language.ES, "ef_dora")]


def test_a_voice_that_cannot_be_read_is_a_failure_and_builds_nothing() -> None:
    voices = Voices(lambda: LOCAL, KOKORO_ONLY, ByEngine(), Built())
    assert voices.synthesize("Doce.", Language.ES, "piper:Nico") == Failure(
        "voice 'piper:Nico': no engine 'piper' in 'piper:Nico' (one of kokoro, phonon)"
    )


def test_load_gets_every_engine_in_force_ready_once() -> None:
    phonon, kokoro = ScriptedVoices(), ScriptedVoices()
    in_force = ("phonon:Nico", "af_heart", "kokoro:ef_dora")
    voices = Voices(
        lambda: LOCAL, lambda: in_force, ByEngine(phonon=phonon, kokoro=kokoro), Built()
    )
    assert voices.load() is None
    assert (phonon.loads, kokoro.loads) == (1, 1)


def test_load_says_every_engine_that_is_not_ready() -> None:
    missing = Failure("phonon-40m-es is missing model.q8.gguf: run `orfeo models pull`")
    no_key = Failure("homelab: no secret")
    voices = Voices(
        lambda: REMOTE,
        lambda: ("phonon:Nico", "af_heart", "piper:x"),
        ByEngine(phonon=missing),
        Built(no_key),
    )
    assert voices.load() == Failure(
        f"{missing}; {no_key}; voice 'piper:x': no engine 'piper' in 'piper:x'"
        + " (one of kokoro, phonon)"
    )
