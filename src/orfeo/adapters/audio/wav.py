import wave
from pathlib import Path

from orfeo.application.ports import Failure
from orfeo.domain.audio import SAMPLE_RATE, SAMPLE_WIDTH


def read_wav(path: Path) -> bytes | Failure:
    """The PCM of a 16 kHz mono 16-bit WAV file; anything else is refused, not converted."""
    try:
        with wave.open(str(path), "rb") as wav:
            channels, width, rate = wav.getnchannels(), wav.getsampwidth(), wav.getframerate()
            if (channels, width, rate) != (1, SAMPLE_WIDTH, SAMPLE_RATE):
                got = f"{rate} Hz, {channels} channel(s), {8 * width}-bit"
                return Failure(f"{path}: need 16 kHz mono 16-bit PCM, got {got}")
            return wav.readframes(wav.getnframes())
    except wave.Error as error:
        return Failure(f"{path}: not a PCM WAV file ({error})")
    except EOFError:
        return Failure(f"{path}: not a PCM WAV file (it ends before its header does)")
    except OSError as error:
        return Failure(f"{path}: {error.strerror or error}")
