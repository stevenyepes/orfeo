"""The settings pages' logic, without a widget (D-213): the settings as `config_get`
gives them, a value per profile and where it comes from, the changes not yet applied
as the `set` / `clear` operations `config_check` and `config_set` take, and each
problem the daemon names put next to the field it concerns.

No check is made here: what may be written, and whether the privacy policy allows
it, is the daemon's to say (D-210)."""

import json
import re
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum

from orfeo.adapters.ipc.protocol import Json
from orfeo.application.ports import Failure
from orfeo.domain.config import Settings
from orfeo.domain.providers import LayerSettings
from orfeo.entrypoints.app.answers import Answer, table, text, texts
from orfeo.entrypoints.app.strings import Strings

DEFAULT_PROFILE = "default"
CONFIG_FILE = "config.toml"
LAYERS = ("slot", "agent", "text", "vision", "reader")
"""The model layers, in the order the models page shows them."""
LAYER_FIELDS = ("provider", "model", "fallback", "timeout_seconds", "enabled")


@dataclass(frozen=True, slots=True)
class Provider:
    name: str
    kind: str
    base_url: str
    trust: str


@dataclass(frozen=True, slots=True)
class Snapshot:
    """`config_get`'s answer: the files merged before any profile, and where each leaf
    came from."""

    settings: dict[str, object]
    profiles: tuple[str, ...]
    files: tuple[str, ...]
    sources: dict[str, str]
    fragment: str
    app: dict[str, object]

    @classmethod
    def of(cls, answer: Answer) -> Snapshot | Failure:
        if answer.get("ok") is not True:
            reasons = [text(answer.get("error")) or "no settings", *texts(answer.get("problems"))]
            return Failure("; ".join(reasons))
        sources = table(answer.get("sources"))
        return cls(
            table(answer.get("settings")),
            tuple(texts(answer.get("profiles"))) or (DEFAULT_PROFILE,),
            tuple(texts(answer.get("files"))),
            {key: value for key, value in sources.items() if isinstance(value, str)},
            text(answer.get("fragment")) or "conf.d/90-ui.toml",
            table(answer.get("app")),
        )

    def value(self, path: str) -> object | None:
        """The merged value at a dotted path, None when nothing sets it."""
        return lookup(self.settings, path)

    def app_holds(self, path: str) -> bool:
        """Whether the app's own fragment sets it: only then may a `clear` take it out."""
        return lookup(self.app, path) is not None

    def providers(self) -> dict[str, Provider]:
        found: dict[str, Provider] = {}
        for name, raw in table(self.settings.get("providers")).items():
            entry = table(raw)
            found[name] = Provider(
                name,
                text(entry.get("kind")) or "",
                text(entry.get("base_url")) or "",
                text(entry.get("trust")) or "",
            )
        return found


def lookup(root: Mapping[str, object], path: str) -> object | None:
    node: object = root
    for part in path.split("."):
        node = table(node).get(part)
        if node is None:
            return None
    return node


def layer_path(profile: str, layer: str, key: str | None = None) -> str:
    """Where a layer's key is written for a profile: the base for `default`, the
    profile's own table for any other."""
    base = f"layers.{layer}" if profile == DEFAULT_PROFILE else f"profiles.{profile}.layers.{layer}"
    return base if key is None else f"{base}.{key}"


def same(left: object, right: object) -> bool:
    """Equal as JSON: `true` is not `1`, nor `1.0` `1`."""
    return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)


@dataclass(frozen=True, slots=True)
class Set:
    value: Json


@dataclass(frozen=True, slots=True)
class Clear:
    pass


type Change = Set | Clear


@dataclass(slots=True)
class Draft:
    """The changes made in the app and not yet applied, by path, in the order made."""

    changes: dict[str, Change] = field(default_factory=dict[str, Change])

    def __len__(self) -> int:
        return len(self.changes)

    def set(self, snapshot: Snapshot, path: str, value: Json) -> None:
        """Give `path` a value; setting it back to what the files hold is no change."""
        _ = self.changes.pop(path, None)
        if not same(snapshot.value(path), value):
            self.changes[path] = Set(value)

    def clear(self, snapshot: Snapshot, path: str) -> None:
        """Take `path` out of the app's fragment; a path it does not hold is no change."""
        _ = self.changes.pop(path, None)
        if snapshot.app_holds(path):
            self.changes[path] = Clear()

    def drop(self, path: str) -> None:
        _ = self.changes.pop(path, None)

    def discard(self) -> None:
        self.changes.clear()

    def edit(self) -> list[Json]:
        """The changes as `config_check` and `config_set` take them."""
        operations: list[Json] = []
        for path, change in self.changes.items():
            match change:
                case Set(value=value):
                    operations.append({"op": "set", "path": path, "value": value})
                case Clear():
                    operations.append({"op": "clear", "path": path})
        return operations

    def value(self, snapshot: Snapshot, path: str) -> object | None:
        """What `path` will hold once applied: a pending value, None for a pending
        clear (the value below is the daemon's to know), else the files'."""
        match self.changes.get(path):
            case Set(value=value):
                return value
            case Clear():
                return None
            case None:
                return snapshot.value(path)


class Origin(StrEnum):
    PENDING = "pending"
    CLEARED = "cleared"
    HERE = "here"
    """Set where the page writes: the base for `default`, the profile's own table."""
    INHERITED = "inherited"
    """A profile's value that comes from the base."""
    UNSET = "unset"


@dataclass(frozen=True, slots=True)
class Shown:
    """A layer key as the models page shows it for one profile."""

    value: object | None
    origin: Origin
    path: str
    """Where the page writes it for that profile."""
    file: str | None = None
    """The file that set it, for a value from the files."""


def shown(snapshot: Snapshot, draft: Draft, profile: str, layer: str, key: str) -> Shown:
    """A layer's key in force for `profile`, pending changes included: the profile's
    own value, else the base's (D-061: a profile changes only what it sets)."""
    path = layer_path(profile, layer, key)
    change = draft.changes.get(path)
    if isinstance(change, Set):
        return Shown(change.value, Origin.PENDING, path)
    if change is None and (value := snapshot.value(path)) is not None:
        return Shown(value, Origin.HERE, path, snapshot.sources.get(path))
    if profile == DEFAULT_PROFILE:
        return Shown(None, Origin.UNSET if change is None else Origin.CLEARED, path)
    inherited = shown(snapshot, draft, DEFAULT_PROFILE, layer, key)
    if change is not None:
        return Shown(inherited.value, Origin.CLEARED, path)
    if inherited.value is None:
        return Shown(None, Origin.UNSET, path)
    return Shown(inherited.value, Origin.INHERITED, path, inherited.file)


def source_label(item: Shown, profile: str, strings: Strings, fragment: str) -> str:
    """Where a shown value comes from, in words: "De tu config.toml", "Heredado de
    default", "Cambiado en gaming · …"."""
    match item.origin:
        case Origin.PENDING:
            return strings.get("source.pending")
        case Origin.CLEARED:
            return strings.get("source.cleared")
        case Origin.INHERITED:
            return strings.get("source.inherited")
        case Origin.UNSET:
            return strings.get("source.unset")
        case Origin.HERE if profile != DEFAULT_PROFILE:
            return strings.get("source.changed", profile=profile, file=item.file or CONFIG_FILE)
        case Origin.HERE:
            return file_label(item.file, strings, fragment)


def file_label(file: str | None, strings: Strings, fragment: str) -> str:
    if file is None or file == CONFIG_FILE:
        return strings.get("source.config")
    if file == fragment:
        return strings.get("source.app", file=fragment)
    return strings.get("source.fragment", file=file)


_DEFAULTS = Settings()
_LAYER_DEFAULTS: Mapping[str, LayerSettings] = {
    "slot": _DEFAULTS.slot,
    "agent": _DEFAULTS.agent,
    "text": _DEFAULTS.text,
    "vision": _DEFAULTS.vision,
    "reader": _DEFAULTS.reader,
}


def layer_default(layer: str, key: str) -> object | None:
    """What Orfeo takes for a layer's key nothing sets: shown, never written."""
    defaults = _LAYER_DEFAULTS[layer]
    match key:
        case "timeout_seconds":
            return defaults.timeout_seconds
        case "enabled":
            return defaults.enabled
        case _:
            return None


def fallback_entries(value: object) -> list[str]:
    return texts(value)


def fallback_entry(provider: str, model: str) -> str | None:
    """A fallback as config.toml writes it (D-095), or None for an empty half."""
    provider, model = provider.strip(), model.strip()
    return f"{provider}:{model}" if provider and model else None


# --- problems, next to their fields -------------------------------------------------

_KEY = r"[A-Za-z0-9_-]+"
_PATH = re.compile(
    rf"(?<![\w.])((?:profiles\.{_KEY}\.)?layers\.{_KEY}(?:\.{_KEY})?"
    + rf"|providers\.{_KEY}(?:\.{_KEY})?"
    + rf"|plugins\.(?:enabled|config\.{_KEY}(?:\.{_KEY})?))"
)


def problem_path(problem: str) -> str | None:
    """The first settings path a problem names, as `orfeo config check` and the app's
    policy word them (`layers.slot.provider: …`, `edit[0] providers.x.api_key: …`)."""
    found = _PATH.search(problem)
    return None if found is None else found.group(1)


@dataclass(frozen=True, slots=True)
class Placed:
    by_field: dict[str, list[str]]
    """Each problem under the field, or card, it names, by that field's path."""
    banner: list[str]
    """The problems that name none of the fields shown."""


def place(problems: Sequence[str], fields: Collection[str]) -> Placed:
    """Each problem by the most precise of `fields` it concerns: the field its path
    names or is under (a fallback's entry under `….fallback`), else a card whose path
    is above it; the rest in the banner, worded as the daemon worded them."""
    by_field: dict[str, list[str]] = {}
    banner: list[str] = []
    ordered = sorted(fields, key=len, reverse=True)
    for problem in problems:
        path = problem_path(problem)
        target = None if path is None else _target(path, ordered)
        if target is None:
            banner.append(problem)
        else:
            by_field.setdefault(target, []).append(problem)
    return Placed(by_field, banner)


def _target(path: str, fields: Sequence[str]) -> str | None:
    for candidate in fields:
        if path == candidate or path.startswith(f"{candidate}."):
            return candidate
    return None


def layer_fields(profile: str) -> Iterator[str]:
    """The paths of the models page for a profile: each card, then each of its keys."""
    for layer in LAYERS:
        yield layer_path(profile, layer)
        for key in LAYER_FIELDS:
            yield layer_path(profile, layer, key)
