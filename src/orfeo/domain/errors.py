from collections.abc import Sequence


class OrfeoError(Exception):
    """Root of every error Orfeo raises on purpose."""


class ManifestError(OrfeoError):
    """An intent manifest breaks one or more catalog invariants."""

    def __init__(self, intent_id: str, problems: Sequence[str]) -> None:
        super().__init__(f"{intent_id}: {'; '.join(problems)}")
        self.intent_id: str = intent_id
        self.problems: tuple[str, ...] = tuple(problems)


class CatalogError(OrfeoError):
    """The catalog as a whole is invalid (duplicate ids, too many intents)."""


class SlotValueError(OrfeoError):
    """A recognized slot value does not satisfy its declared type."""


class AppError(OrfeoError):
    """An application or window cannot be used safely (its desktop id, its address)."""


class ConfigError(OrfeoError):
    """Settings break one or more invariants. Each problem starts with its key path
    (`wake_word.threshold: …`), relative to the section that raised it."""

    def __init__(self, problems: Sequence[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems: tuple[str, ...] = tuple(problems)


class ScreenError(OrfeoError):
    """A part of the screen cannot be captured safely (its size, its output's name)."""


class PluginError(OrfeoError):
    """A plugin's `plugin.toml` breaks one or more invariants (D-119)."""

    def __init__(self, problems: Sequence[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems: tuple[str, ...] = tuple(problems)


class FormError(OrfeoError):
    """A held form that is internally inconsistent (D-226)."""


class EpisodeError(OrfeoError):
    """An episode of a plan, or one of its steps, breaks its invariants (D-230)."""

    def __init__(self, problems: Sequence[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems: tuple[str, ...] = tuple(problems)
