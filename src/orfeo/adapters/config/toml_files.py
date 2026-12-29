import os
import tempfile
import tomllib
from collections.abc import Mapping, Sequence
from pathlib import Path

from pydantic import ValidationError

from orfeo.adapters.config.schema import ConfigDoc, StateDoc
from orfeo.adapters.config.toml_text import toml_text
from orfeo.application.ports import ConfigProblem, ConfigStamp, Failure, FileStamp
from orfeo.domain.browser import Browser
from orfeo.domain.config import DEFAULT_PROFILE, Config, State, config_from
from orfeo.domain.errors import ConfigError
from orfeo.domain.notes import NotesSettings
from orfeo.domain.projects import SessionSettings
from orfeo.domain.search import SearchSettings
from orfeo.domain.settings_edit import Table, merged
from orfeo.domain.web import Web


def config_path(environ: Mapping[str, str]) -> Path:
    """`$XDG_CONFIG_HOME/orfeo/config.toml`, falling back to `~/.config`."""
    # The XDG spec says a relative value is invalid and must be ignored.
    config = Path(environ.get("XDG_CONFIG_HOME", ""))
    if not config.is_absolute():
        config = Path.home() / ".config"
    return config / "orfeo" / "config.toml"


CONF_D = "conf.d"
"""The directory beside `config.toml` whose `*.toml` files are merged over it (D-113)."""

UI_FRAGMENT = "90-ui.toml"
"""The fragment Orfeo's app writes, through the daemon (D-211): merged after the
user's own fragments, which sort before it, so its keys are in force."""

UI_HEADER = (
    "# Written by Orfeo's app (D-211); do not edit by hand: it is rewritten whole.\n"
    "# Your own settings belong in config.toml, or in another conf.d/ file.\n"
)


class TomlConfig:
    """The user's `config.toml` and the `conf.d/*.toml` files beside it, merged over it
    in the lexical order of their names (D-113). Only ever read: they are theirs
    (AGENTS.md §2)."""

    def __init__(self, path: Path) -> None:
        self.path: Path = path
        self.fragments: Path = path.parent / CONF_D

    def files(self) -> list[Path] | ConfigProblem:
        """config.toml, then each `conf.d/*.toml`, in the order they are merged. A
        hidden file is left out: an editor's lock or backup is not config."""
        return self._files(with_ui=False)

    def _files(self, *, with_ui: bool) -> list[Path] | ConfigProblem:
        """The files, and with `with_ui` the app's fragment in its place whether it
        exists or not."""
        try:
            names = {
                entry.name
                for entry in self.fragments.iterdir()
                if entry.suffix == ".toml" and not entry.name.startswith(".") and entry.is_file()
            }
        except FileNotFoundError, NotADirectoryError:
            names = set[str]()
        except OSError as error:
            return ConfigProblem(str(self.fragments), f"unreadable: {_reason(error)}")
        if with_ui:
            names.add(UI_FRAGMENT)
        return [self.path, *(self.fragments / name for name in sorted(names))]

    def stamp(self) -> ConfigStamp:
        files = self.files()
        stamps: list[FileStamp] = []
        for path in [self.path] if isinstance(files, ConfigProblem) else files:
            try:
                stat = path.stat()
            except OSError:
                continue
            stamps.append(FileStamp(str(path), stat.st_mtime_ns, stat.st_size, stat.st_ino))
        return tuple(stamps)

    def load(self) -> Config | Sequence[ConfigProblem]:
        return self._loaded(self._read())

    def candidate(self, fragment: Table) -> Config | Sequence[ConfigProblem]:
        """The config as it would be with `fragment` as the app's fragment (D-211): the
        same merge and the same checks as `load`, nothing written."""
        return self._loaded(self._read(fragment))

    def documents(self) -> list[tuple[str, Table]] | list[ConfigProblem]:
        """Each file read, by its name beside config.toml (`config.toml`,
        `conf.d/90-ui.toml`), and its table, in the order they are merged."""
        read = self._tables()
        if isinstance(read, list):
            return read
        return [(self._name(path), table) for path, table in read.items()]

    def _loaded(
        self, read: tuple[str, Table] | list[ConfigProblem] | None
    ) -> Config | Sequence[ConfigProblem]:
        if read is None:
            return Config()
        if isinstance(read, list):
            return read
        return self._config(*read)

    def _read(
        self, fragment: Table | None = None
    ) -> tuple[str, Table] | list[ConfigProblem] | None:
        """The merged tables and where they came from; every file that cannot be read;
        or None when there is no file at all. With `fragment`, it stands for the app's
        fragment, written or not."""
        read = self._tables(fragment)
        if isinstance(read, list):
            return read
        if not read:
            return None
        return self._where(list(read)), merged(list(read.values()))

    def _tables(self, fragment: Table | None = None) -> dict[Path, Table] | list[ConfigProblem]:
        files = self._files(with_ui=fragment is not None)
        if isinstance(files, ConfigProblem):
            return [files]
        tables: dict[Path, Table] = {}
        problems: list[ConfigProblem] = []
        for path in files:
            if fragment is not None and path == self.fragments / UI_FRAGMENT:
                tables[path] = fragment
                continue
            try:
                tables[path] = tomllib.loads(path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                continue
            except (OSError, ValueError) as error:
                problems.append(ConfigProblem(str(path), f"unreadable: {_reason(error)}"))
        return problems or tables

    def _name(self, path: Path) -> str:
        return path.name if path == self.path else f"{CONF_D}/{path.name}"

    def _where(self, read: Sequence[Path]) -> str:
        """Where a problem of the merged config is: the files it came from, since a key
        may be in any of them."""
        return " + ".join(
            str(path) if index == 0 else f"{CONF_D}/{path.name}" for index, path in enumerate(read)
        )

    def _config(self, where: str, raw: Table) -> Config | Sequence[ConfigProblem]:
        try:
            doc = ConfigDoc.model_validate(raw)
        except ValidationError as error:
            return [
                ConfigProblem(where, _shape_problem(e["loc"], e["msg"])) for e in error.errors()
            ]
        profiles = {name: profile.to_patch() for name, profile in doc.profiles.items()}
        problems: list[str] = []
        try:
            providers = doc.to_providers()
        except ConfigError as error:
            problems.extend(error.problems)
            providers = {}
        web: Web | None = None
        try:
            web = doc.web.to_web()
        except ConfigError as error:
            problems.extend(error.problems)
        browsers: dict[str, Browser] | None = None
        try:
            browsers = doc.to_browsers()
        except ConfigError as error:
            problems.extend(error.problems)
        search: SearchSettings | None = None
        if doc.search is not None:
            try:
                search = doc.search.to_search()
            except ConfigError as error:
                problems.extend(error.problems)
        session: SessionSettings | None = None
        try:
            session = doc.session.to_session()
        except ConfigError as error:
            problems.extend(error.problems)
        notes: NotesSettings | None = None
        try:
            notes = doc.notes.to_notes()
        except ConfigError as error:
            problems.extend(error.problems)
        scenes, scene_problems = doc.to_scenes()
        problems.extend(scene_problems)
        config: Config | None = None
        try:
            config = config_from(
                doc.to_patch(),
                profiles,
                providers,
                doc.privacy.to_privacy(),
                doc.audio.outputs,
                web=web,
                browsers=browsers,
                microphone=doc.audio.source,
                scenes=scenes,
                plugins=tuple(self._plugin_dir(path) for path in doc.plugins.enabled),
                plugin_settings=doc.plugins.config,
                search=search,
                session=session,
                notes=notes,
            )
        except ConfigError as error:
            # A layer naming a provider that is in the file but broken is not also "no
            # provider": that provider's own problems already say what is wrong.
            written = [f"no provider {name!r}" for name in doc.providers]
            problems.extend(p for p in error.problems if not any(w in p for w in written))
        if config is None or problems:
            return [ConfigProblem(where, problem) for problem in problems]
        return config

    def _plugin_dir(self, written: str) -> str:
        """A plugin directory as `[plugins] enabled` names it: `~` is the home, and a
        relative path is relative to config.toml's directory, never to where Orfeo was
        started. An empty one stays empty, for the config to report."""
        if not written.strip():
            return written
        return str(self.path.parent / Path(written).expanduser())


class TomlState:
    """`state.toml`, which Orfeo owns: rewritten whole, atomically, on every change."""

    def __init__(self, path: Path) -> None:
        self.path: Path = path

    def load(self) -> State | Failure:
        try:
            raw = tomllib.loads(self.path.read_text(encoding="utf-8"))
            return StateDoc.model_validate(raw).to_state()
        except FileNotFoundError:
            return State()
        except ValidationError as error:
            shape = "; ".join(_shape_problem(e["loc"], e["msg"]) for e in error.errors())
            return self._ignored(shape)
        except ConfigError as error:
            return self._ignored("; ".join(error.problems))
        except (OSError, ValueError) as error:
            return self._ignored(_reason(error))

    def save(self, state: State) -> Failure | None:
        return _replace(self.path, state_toml(state), ".state.")

    def _ignored(self, reason: str) -> Failure:
        return Failure(f"ignoring {self.path}: {reason}")


class UiFragment:
    """`conf.d/90-ui.toml`, the fragment Orfeo's app writes through the daemon (D-211):
    owned whole by Orfeo, rewritten atomically on every change, a header saying so.
    config.toml beside it is never written (AGENTS.md §2)."""

    def __init__(self, config: Path) -> None:
        self.path: Path = config.parent / CONF_D / UI_FRAGMENT
        self.name: str = f"{CONF_D}/{UI_FRAGMENT}"

    def read(self) -> Table | Failure:
        """Its table; an empty one while it has not been written."""
        try:
            return tomllib.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as error:
            return Failure(f"cannot read {self.path}: {_reason(error)}")

    def write(self, table: Table) -> Failure | None:
        try:
            text = UI_HEADER + toml_text(table)
        except ValueError as error:
            return Failure(f"cannot write {self.path}: {error}")
        return _replace(self.path, text, f".{UI_FRAGMENT}.")


def _replace(path: Path, text: str, prefix: str) -> Failure | None:
    """Write `text` over `path` at once, its directory made if missing. Written beside
    the target, so the replace is a rename within one file system: a reader sees the old
    file or the new one, never half of either. The temporary name is hidden, so the
    config's own reader never takes it for a fragment. On an error, closing the
    temporary file deletes it."""
    directory = path.parent
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=directory, prefix=prefix, delete_on_close=False
        ) as temporary:
            _ = temporary.write(text)
            temporary.flush()
            os.fsync(temporary.fileno())
            _ = Path(temporary.name).replace(path)
    except OSError as error:
        return Failure(f"cannot save {path}: {_reason(error)}")
    except ValueError:
        # Not the codec's message: it quotes the character, a piece of the value.
        return Failure(f"cannot save {path}: not valid Unicode")
    return None


def state_toml(state: State) -> str:
    """The state as TOML. Profile names are `[a-z][a-z0-9_-]*` (`State` checks), so the
    value needs no escaping."""
    lines = ["# Written by Orfeo. Settings belong in config.toml, not here."]
    if state.profile != DEFAULT_PROFILE:
        lines.append(f'profile = "{state.profile}"')
    for key, switch in (
        ("wake_word", state.wake_word),
        ("tts", state.tts),
        ("earcons", state.earcons),
    ):
        if switch is not None:
            lines.append(f"{key} = {'true' if switch else 'false'}")
    return "\n".join(lines) + "\n"


def _shape_problem(loc: Sequence[int | str], message: str) -> str:
    key = ".".join(str(part) for part in loc if part != "[key]")
    return f"{key or '<root>'}: {message}"


def _reason(error: Exception) -> str:
    if isinstance(error, OSError) and error.strerror:
        return error.strerror
    return str(error)
