"""Float samples as the s16 a `Sound` holds, for every local voice."""

import numpy as np
import numpy.typing as npt


def to_pcm(samples: npt.NDArray[np.float32]) -> bytes:
    """Float samples in [-1, 1] as signed 16-bit little-endian; louder is clipped."""
    clipped = np.clip(samples, -1.0, 1.0) * 32767.0
    return np.rint(clipped).astype("<i2").tobytes()
