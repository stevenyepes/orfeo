"""Stand-in for piper-sample-generator's old top-level module.

openWakeWord's train.py imports `generate_samples` from `piper_sample_generator_path` at
start-up, whatever step it runs. That flat module no longer exists upstream (3.2.0 is a
package), and this recipe generates clips with scripts/generate.py instead, so the import
only has to succeed.
"""


def generate_samples(*_args: object, **_kwargs: object) -> None:
    msg = "clip generation is done by `run.sh generate`, not `train.py --generate_clips`"
    raise RuntimeError(msg)
