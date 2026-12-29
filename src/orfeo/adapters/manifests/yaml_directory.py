from pathlib import Path

import yaml
from pydantic import ValidationError

from orfeo.adapters.manifests.schema import ManifestDoc
from orfeo.application.ports import ManifestProblem, SourceLoad
from orfeo.domain.errors import ManifestError
from orfeo.domain.intent import Intent


class YamlManifestDirectory:
    """Every `*.yaml` under a directory, one intent per file, file stem = intent id.

    A hidden directory is left out: a plugin's `.venv` holds packages' YAML, not
    manifests (D-119). `builtin` marks Orfeo's own manifests (D-200)."""

    def __init__(self, root: Path, *, builtin: bool = False) -> None:
        self._root: Path = root
        self._builtin: bool = builtin

    def load(self) -> SourceLoad:
        intents: list[Intent] = []
        problems: list[ManifestProblem] = []
        if not self._root.is_dir():
            problems.append(ManifestProblem(str(self._root), "not a directory"))
            return SourceLoad(intents, problems, builtin=self._builtin)
        for path in sorted(self._root.rglob("*.yaml")):
            if any(part.startswith(".") for part in path.relative_to(self._root).parts):
                continue
            match _load_file(path):
                case Intent() as intent:
                    intents.append(intent)
                case found:
                    problems.extend(found)
        return SourceLoad(intents, problems, builtin=self._builtin)


def _load_file(path: Path) -> Intent | list[ManifestProblem]:
    where = str(path)
    try:
        # safe_load: a manifest is data from possibly third-party plugins, never code.
        raw: object = yaml.safe_load(path.read_text(encoding="utf-8"))  # pyright: ignore[reportAny]
    except (OSError, yaml.YAMLError) as error:
        return [ManifestProblem(where, f"unreadable: {error}")]
    try:
        doc = ManifestDoc.model_validate(raw)
    except ValidationError as error:
        return [
            ManifestProblem(where, f"{'.'.join(map(str, e['loc'])) or '<root>'}: {e['msg']}")
            for e in error.errors()
        ]
    if doc.id != path.stem:
        return [ManifestProblem(where, f"id {doc.id!r} must match the file name")]
    try:
        return doc.to_intent()
    except ManifestError as error:
        return [ManifestProblem(where, problem) for problem in error.problems]
