import pytest

from orfeo.domain.outputs import (
    Output,
    OutputError,
    named_output,
    next_output,
    set_default_argv,
)

SPEAKERS = Output(53, "E2x2 Analog Surround 2.1", default=True)
HDMI = Output(55, "GB203 High Definition Audio Controller Digital Stereo (HDMI) [Odyssey G80SD]")
USB = Output(61, "USB Headset Analog Stereo")


def test_the_next_output_follows_the_default_by_id_and_wraps_round() -> None:
    assert next_output([HDMI, SPEAKERS, USB]) == HDMI
    on_usb = [Output(53, SPEAKERS.name), HDMI, Output(61, USB.name, default=True)]
    assert next_output(on_usb).id == 53


def test_without_a_default_the_first_output_is_next() -> None:
    assert next_output([Output(9, "b"), Output(4, "a")]) == Output(4, "a")


@pytest.mark.parametrize("outputs", [[], [SPEAKERS]])
def test_there_is_no_next_output_without_another_one(outputs: list[Output]) -> None:
    with pytest.raises(OutputError, match="no other audio output"):
        _ = next_output(outputs)


def test_an_output_is_named_by_a_piece_of_its_name_in_any_case() -> None:
    assert named_output([SPEAKERS, HDMI, USB], "odyssey") == HDMI
    assert named_output([SPEAKERS, HDMI, USB], "E2X2") == SPEAKERS


def test_a_piece_in_no_name_or_in_several_is_an_error() -> None:
    with pytest.raises(OutputError, match="no audio output's name has 'Bose'"):
        _ = named_output([SPEAKERS, HDMI], "Bose")
    with pytest.raises(OutputError, match=r"several audio outputs: E2x2 .*, USB Headset"):
        _ = named_output([SPEAKERS, HDMI, USB], "analog")


def test_the_default_is_set_by_id() -> None:
    assert set_default_argv(HDMI) == ("wpctl", "set-default", "55")
