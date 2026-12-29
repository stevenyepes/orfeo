"""`mcp.lock.json` in an MCP plugin's directory (D-181): `{"tool": "sha256:<hex>"}`, the
pin of each used tool's input schema. Written only by `orfeo mcp pin`; a person commits
it with the manifests it was reviewed with."""

import json
import os
import tempfile
from collections.abc import Mapping
from pathlib import Path

from orfeo.application.ports import Failure

LOCK_FILE = "mcp.lock.json"
LOCK_MODE = 0o644
"""Read by anyone who reads the manifests beside it: it holds no secret."""


class LockFile:
    """The pins of the plugin at `root`, a `McpPins`."""

    def __init__(self, root: Path) -> None:
        self.path: Path = root / LOCK_FILE

    def read(self) -> Mapping[str, str] | Failure:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        except OSError as error:
            return Failure(f"cannot read {self.path}: {error.strerror or error}")
        try:
            pins: object = json.loads(raw)  # pyright: ignore[reportAny]
        except ValueError:
            return Failure(f"{self.path} is not JSON")
        if not isinstance(pins, dict):
            return Failure(f"{self.path}: not an object of tool names and pins")
        found: dict[str, str] = {}
        for tool, pin in pins.items():  # pyright: ignore[reportUnknownVariableType]
            if not isinstance(tool, str) or not isinstance(pin, str):
                return Failure(f"{self.path}: not an object of tool names and pins")
            found[tool] = pin
        return found

    def write(self, pins: Mapping[str, str]) -> Failure | None:
        text = json.dumps(dict(pins), indent=2, sort_keys=True) + "\n"
        try:
            # Beside the target, so the replace is a rename within one file system.
            with tempfile.NamedTemporaryFile(
                "w",
                encoding="utf-8",
                dir=self.path.parent,
                prefix=".mcp.lock.",
                delete_on_close=False,
            ) as temporary:
                _ = temporary.write(text)
                temporary.flush()
                os.fchmod(temporary.fileno(), LOCK_MODE)
                os.fsync(temporary.fileno())
                _ = Path(temporary.name).replace(self.path)
        except OSError as error:
            return Failure(f"cannot write {self.path}: {error.strerror or error}")
        return None
