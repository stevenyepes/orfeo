import pytest

from orfeo.domain.capture import MICROPHONE_NODE, Capture, holders, own_source

MIC = "alsa_input.usb-mic"
CALL = Capture("Discord", "Discord", MIC, binary="Discord")
BROWSER = Capture("Firefox", "Firefox", MIC, binary="firefox")
OWN = Capture("Orfeo", MICROPHONE_NODE, "orfeo.echo-cancel")


def test_nobody_but_orfeo_is_nobody() -> None:
    assert holders([OWN]) == ()


def test_apps_on_a_microphone_are_named_once_and_sorted() -> None:
    assert holders([CALL, OWN, BROWSER, CALL]) == ("Discord", "Firefox")


@pytest.mark.parametrize(
    "stream",
    [
        Capture("Echo-Cancel Capture", "orfeo.echo-cancel.capture", MIC, virtual=True),
        Capture("cava", "cava", "speakers.monitor", monitor=True),
        Capture("Discord", "Discord", MIC, corked=True),
    ],
    ids=["virtual", "monitor", "corked"],
)
def test_a_stream_that_takes_no_speech_from_a_microphone_does_not_count(stream: Capture) -> None:
    assert holders([stream]) == ()


@pytest.mark.parametrize("ignored", ["discord", " DISCORD ", "Discord"])
def test_an_ignored_app_is_matched_by_name_in_any_case(ignored: str) -> None:
    assert holders([CALL, BROWSER], [ignored]) == ("Firefox",)


def test_an_ignored_app_is_matched_by_its_binary_too() -> None:
    remote = Capture("FreeRDP", "FreeRDP", MIC, binary="xfreerdp3")
    assert holders([remote, CALL], ["xfreerdp3"]) == ("Discord",)


def test_an_empty_ignored_name_ignores_nothing() -> None:
    nameless = Capture("tool", "tool", MIC)
    assert holders([nameless], ["", "  "]) == ("tool",)


def test_orfeos_own_source_is_the_one_its_stream_records_from() -> None:
    assert own_source([CALL, OWN]) == "orfeo.echo-cancel"
    assert own_source([CALL]) is None
