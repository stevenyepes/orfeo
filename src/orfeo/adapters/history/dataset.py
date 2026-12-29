"""The decision model's dataset as JSON Lines (D-114)."""

import os
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import ClassVar, Self

from pydantic import BaseModel, ConfigDict

from orfeo.domain.dataset import Example, Mode, Source
from orfeo.domain.language import Language


class _ExampleRecord(BaseModel):
    """One line: what a fine-tune needs, and nothing else the history keeps (no time,
    slots, argv or detail)."""

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True)

    text: str
    lang: Language | None
    label: str | None
    mode: Mode | None
    source: Source
    rejected: str | None

    @classmethod
    def of(cls, example: Example) -> Self:
        return cls(
            text=example.text,
            lang=example.language,
            label=example.label,
            mode=example.mode,
            source=example.source,
            rejected=example.rejected,
        )


class JsonlDataset:
    """Writes the whole dataset at once, replacing the file, as private as the logs: 0600."""

    def __init__(self, path: Path) -> None:
        self._path: Path = path

    def write(self, examples: Sequence[Example]) -> None:
        lines = "".join(_ExampleRecord.of(example).model_dump_json() + "\n" for example in examples)
        # mkstemp creates the file 0600, so the dataset is never readable by others.
        fd, temp = tempfile.mkstemp(dir=self._path.parent, prefix=".dataset-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                file.write(lines)
                file.flush()
                os.fsync(file.fileno())
            Path(temp).replace(self._path)
        except BaseException:
            Path(temp).unlink(missing_ok=True)
            raise
