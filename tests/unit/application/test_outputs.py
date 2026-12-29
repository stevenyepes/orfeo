from orfeo.application.outputs import OUTPUT_SLOT, SwitchOutput
from orfeo.application.ports import Failure
from orfeo.domain.catalog import Match
from orfeo.domain.intent import Handler
from orfeo.domain.outputs import Output
from tests.factories import make_intent
from tests.fakes import FixedOutputs

SWITCH = make_intent(
    "audio_output_switch", action=Handler("orfeo.audio:switch_output"), slots={}, templates={}
)
OUTPUTS = [Output(53, "E2x2 Analog Surround 2.1", default=True), Output(55, "HDMI [Odyssey]")]


def test_without_a_name_the_next_output_becomes_the_default() -> None:
    outputs = FixedOutputs(OUTPUTS)
    assert SwitchOutput(outputs).resolve(Match(SWITCH, {}, "es")) == (
        "wpctl",
        "set-default",
        "55",
    )
    assert outputs.calls == 1


def test_a_named_output_becomes_the_default() -> None:
    found = SwitchOutput(FixedOutputs(OUTPUTS)).resolve(Match(SWITCH, {OUTPUT_SLOT: "E2x2"}, "en"))
    assert found == ("wpctl", "set-default", "53")


def test_a_name_no_output_has_fails_and_says_which() -> None:
    found = SwitchOutput(FixedOutputs(OUTPUTS)).resolve(Match(SWITCH, {OUTPUT_SLOT: "Bose"}, "es"))
    assert found == Failure("no audio output's name has 'Bose'")


def test_one_output_has_nothing_to_switch_to() -> None:
    found = SwitchOutput(FixedOutputs(OUTPUTS[:1])).resolve(Match(SWITCH, {}, "es"))
    assert found == Failure("there is no other audio output to switch to")


def test_outputs_that_cannot_be_listed_fail() -> None:
    failure = Failure("wpctl: program not found")
    assert SwitchOutput(FixedOutputs(failure)).resolve(Match(SWITCH, {}, "es")) == failure
