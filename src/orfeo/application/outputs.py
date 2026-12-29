"""Built-in handler `orfeo.audio:switch_output` (D-075)."""

from orfeo.application.ports import AudioOutputs, Failure
from orfeo.domain.catalog import Match
from orfeo.domain.outputs import OutputError, named_output, next_output, set_default_argv

OUTPUT_SLOT = "output"
OUTPUT_SOURCE = "audio_outputs"
"""The value source of the output slot: `[audio.outputs]` of config.toml."""


class SwitchOutput:
    """Make the named output the default one, or with no name the next one."""

    def __init__(self, outputs: AudioOutputs) -> None:
        self._outputs: AudioOutputs = outputs

    def resolve(self, match: Match) -> tuple[str, ...] | Failure:
        outputs = self._outputs.outputs()
        if isinstance(outputs, Failure):
            return outputs
        part = match.slots.get(OUTPUT_SLOT)
        try:
            target = next_output(outputs) if part is None else named_output(outputs, str(part))
        except OutputError as error:
            return Failure(str(error))
        return set_default_argv(target)
