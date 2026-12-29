from collections.abc import Sequence

import pytest

from orfeo.application.listen import (
    TOAST_CHARS,
    Heard,
    Recorder,
    Silence,
    Speech,
    hear,
    not_understood,
    warm_up,
)
from orfeo.application.ports import Failure
from orfeo.domain.audio import Span
from tests.fakes import (
    LoudDetector,
    PushSource,
    ScriptedClipboard,
    ScriptedTranscriber,
    ScriptedTyper,
    silence,
    word,
)

# --- the recorder ---------------------------------------------------------------------


def test_a_press_starts_with_the_pre_roll_and_keeps_everything_after() -> None:
    recorder = Recorder(pre_roll=4, limit=100)
    recorder.feed(b"aabbccdd")
    recorder.press()
    recorder.feed(b"eeff")
    assert recorder.pressed
    assert recorder.release() == b"ccddeeff"
    assert not recorder.pressed


def test_after_a_release_the_pre_roll_starts_again() -> None:
    recorder = Recorder(pre_roll=4, limit=100)
    recorder.press()
    recorder.feed(b"aabb")
    _ = recorder.release()
    recorder.feed(b"cc")
    recorder.press()
    assert recorder.release() == b"cc"


def test_odd_chunks_never_shift_the_samples() -> None:
    recorder = Recorder(pre_roll=4, limit=100)
    for chunk in (b"a", b"abb", b"c", b"cd", b"d"):
        recorder.feed(chunk)
    recorder.press()
    recorder.feed(b"e")
    assert recorder.release() == b"ccdd"
    recorder.feed(b"eff")
    recorder.press()
    assert recorder.release() == b"ff"


def test_the_recorder_tells_the_time_in_samples_received() -> None:
    recorder = Recorder(pre_roll=4, limit=100)
    assert recorder.seconds == 0.0
    recorder.feed(silence(0.25) + b"a")
    assert recorder.seconds == 0.25
    recorder.press()
    recorder.feed(b"a" + silence(0.5)[:-2])
    assert recorder.seconds == 0.75


def test_a_press_stops_growing_at_the_limit() -> None:
    recorder = Recorder(pre_roll=2, limit=6)
    recorder.feed(b"aa")
    recorder.press()
    recorder.feed(b"bbcc")
    recorder.feed(b"ddee")
    assert recorder.release() == b"aabbcc"


# --- hearing a clip -------------------------------------------------------------------


def test_only_the_speech_with_its_padding_is_transcribed() -> None:
    transcriber = ScriptedTranscriber({word(7): "Sube el volumen."})
    clip = silence(1) + word(7) + silence(1)
    assert hear(clip, LoudDetector(), transcriber) == Heard("Sube el volumen.")
    (sent,) = transcriber.heard
    assert sent == silence(0.15) + word(7) + silence(0.15)


def test_a_clip_without_speech_never_reaches_the_transcriber() -> None:
    assert hear(silence(1), LoudDetector(), ScriptedTranscriber({})) == Silence()
    assert hear(b"", LoudDetector(), ScriptedTranscriber({})) == Silence()


def test_a_blank_transcript_is_silence() -> None:
    assert hear(word(1), LoudDetector(), ScriptedTranscriber({word(1): "  "})) == Silence()


def test_a_transcription_failure_is_returned() -> None:
    failure = Failure("GPU out of memory")
    assert hear(word(1), LoudDetector(), ScriptedTranscriber({word(1): failure})) is failure


class WrongDetector:
    """A detector reporting speech past the end of the clip."""

    def speech(self, pcm: bytes) -> Sequence[Span]:
        return [Span(len(pcm), len(pcm) + 10)]


def test_speech_reported_outside_the_clip_is_silence() -> None:
    assert hear(word(1), WrongDetector(), ScriptedTranscriber({})) == Silence()


def test_warm_up_runs_each_model_once_on_silence() -> None:
    detector, transcriber = LoudDetector(), ScriptedTranscriber({})
    speech = Speech(
        source=PushSource(),
        detector=detector,
        transcriber=transcriber,
        typer=ScriptedTyper(),
        clipboard=ScriptedClipboard(),
    )
    warm_up(speech)
    assert detector.calls == [silence(0.5)]
    assert transcriber.warm_ups == 1


@pytest.mark.parametrize(
    ("text", "body"),
    [
        ("abre el navegador", "«abre el navegador»"),
        ("x" * TOAST_CHARS, f"«{'x' * TOAST_CHARS}»"),
        ("x" * (TOAST_CHARS + 1), f"«{'x' * (TOAST_CHARS - 1)}…»"),
    ],
)
def test_not_understood_shows_what_was_heard(text: str, body: str) -> None:
    assert not_understood(text) == ("No entendí", body)
