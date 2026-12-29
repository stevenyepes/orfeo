"""The onnx-asr adapters without their models: conversion, span mapping, file checks.
With the real models: `test_speech_real_models.py` (`mise run check-models`)."""

from pathlib import Path

import numpy as np
import pytest

from orfeo.adapters.speech.device import providers
from orfeo.adapters.speech.models import ModelMissingError
from orfeo.adapters.speech.onnx_asr import (
    ParakeetTranscriber,
    SileroDetector,
    to_samples,
    to_spans,
)
from orfeo.domain.audio import Device, Span


def test_samples_are_s16le_scaled_to_unit_floats() -> None:
    pcm = np.array([0, 16384, -32768, 32767], dtype="<i2").tobytes()
    samples = to_samples(pcm)
    assert samples.dtype == np.float32
    assert samples.tolist() == [0.0, 0.5, -1.0, 32767 / 32768]


def test_samples_are_little_endian() -> None:
    assert to_samples(b"\x01\x00").tolist() == [1 / 32768]


def test_a_trailing_half_sample_is_dropped() -> None:
    assert to_samples(b"\x00\x40\x7f").tolist() == [0.5]


def test_no_bytes_is_no_samples() -> None:
    assert to_samples(b"").size == 0


def test_segments_become_spans_in_order() -> None:
    assert to_spans([(0, 100), (300, 900)], 1000) == [Span(0, 100), Span(300, 900)]


def test_segments_are_clipped_to_the_clip() -> None:
    # Silero pads its last frame, so a segment can end past the clip.
    assert to_spans([(-30, 100), (900, 1056)], 1000) == [Span(0, 100), Span(900, 1000)]


def test_segments_with_nothing_left_are_dropped() -> None:
    assert to_spans([(1000, 1100), (5, 5)], 1000) == []


def test_cuda_falls_back_to_cpu_and_never_names_tensorrt() -> None:
    assert providers(Device.CUDA) == ["CUDAExecutionProvider", "CPUExecutionProvider"]
    assert providers(Device.CPU) == ["CPUExecutionProvider"]


def test_transcriber_without_its_files_names_the_pull_command(tmp_path: Path) -> None:
    with pytest.raises(ModelMissingError, match=r"parakeet-tdt-0\.6b-v3 is missing config\.json"):
        ParakeetTranscriber(tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_detector_without_its_files_names_the_pull_command(tmp_path: Path) -> None:
    with pytest.raises(ModelMissingError, match=r"silero-vad is missing .*orfeo models pull"):
        SileroDetector(tmp_path)
    assert list(tmp_path.iterdir()) == []
