import os
import tomllib
from collections.abc import Sequence
from pathlib import Path

import pytest

from orfeo.adapters.config.toml_files import TomlConfig, TomlState, config_path, state_toml
from orfeo.application.ports import ConfigProblem, Failure
from orfeo.domain.agent import AgentTools
from orfeo.domain.audio import Device
from orfeo.domain.browser import DEFAULT_BROWSERS, Browser, BrowserKey, Engine, Shortcut
from orfeo.domain.config import Config, State, resolve
from orfeo.domain.dictation import CHAT_CLASSES
from orfeo.domain.language import Language
from orfeo.domain.notes import NotesSettings
from orfeo.domain.projects import Project, SessionSettings
from orfeo.domain.providers import (
    AGENT_TIMEOUT_SECONDS,
    TEXT_TIMEOUT_SECONDS,
    DataKind,
    Fallback,
    LayerSettings,
    Trust,
)
from orfeo.domain.search import SearchSettings
from orfeo.domain.settings_edit import Table, merged
from orfeo.domain.voice import Speak, TtsSettings
from orfeo.domain.web import Web

FULL = """
earcons = false

[wake_word]
enabled = true
model = "hey_orfeo"
threshold = 0.6
phrases = { es = ["orfeo", "oye orfeo"] }
follow_up_seconds = 3

[stt]
device = "cpu"

[dictation]
paste_classes = ["xfreerdp", "Remmina"]
latch_idle_seconds = 5

[profiles.gaming]
wake_word.enabled = false
stt.device = "cuda"

[profiles.quiet]
earcons = false
"""


def write(path: Path, text: str) -> Path:
    _ = path.write_text(text, encoding="utf-8")
    return path


def problems(loaded: Config | Sequence[ConfigProblem]) -> list[str]:
    assert not isinstance(loaded, Config)
    return [problem.message for problem in loaded]


def test_no_config_file_is_the_defaults(tmp_path: Path) -> None:
    assert TomlConfig(tmp_path / "config.toml").load() == Config()


def test_a_full_config_is_read(tmp_path: Path) -> None:
    loaded = TomlConfig(write(tmp_path / "config.toml", FULL)).load()
    assert isinstance(loaded, Config)
    settings = loaded.settings
    assert settings.earcons is False
    assert settings.stt.device is Device.CPU
    assert settings.wake_word.model == "hey_orfeo"
    assert settings.wake_word.threshold == 0.6
    assert settings.wake_word.follow_up_seconds == 3.0
    assert settings.wake_word.phrases[Language.ES] == ("orfeo", "oye orfeo")
    assert settings.wake_word.phrases[Language.EN] == ("orfeo", "hey jarvis")
    assert settings.dictation.paste_classes == {"xfreerdp", "remmina"}
    assert settings.dictation.latch_idle_seconds == 5.0
    gaming = resolve(loaded, "gaming").settings
    assert (gaming.wake_word.enabled, gaming.stt.device, gaming.earcons) == (
        False,
        Device.CUDA,
        False,
    )
    assert loaded.names == ("default", "gaming", "quiet")


def test_answers_are_said_aloud_per_profile(tmp_path: Path) -> None:
    text = """
[tts]
enabled = true
when = "without_ui"
[profiles.gaming]
tts.enabled = false
[profiles.desk]
tts.when = "always"
"""
    loaded = TomlConfig(write(tmp_path / "config.toml", text)).load()
    assert isinstance(loaded, Config)
    assert loaded.settings.tts == TtsSettings(enabled=True, when=Speak.WITHOUT_UI)
    assert resolve(loaded, "gaming").settings.tts == TtsSettings(False, Speak.WITHOUT_UI)
    assert resolve(loaded, "desk").settings.tts == TtsSettings(True, Speak.ALWAYS)
    assert Config().settings.tts == TtsSettings(enabled=False)


def test_tts_takes_only_its_own_words(tmp_path: Path) -> None:
    text = '[tts]\nenabled = "yes"\nwhen = "sometimes"\nvoice = "ef_dora"\n'
    assert problems(TomlConfig(write(tmp_path / "config.toml", text)).load()) == [
        "tts.enabled: Input should be a valid boolean",
        "tts.when: Input should be 'always' or 'without_ui'",
        "tts.voice: Extra inputs are not permitted",
    ]


TTS_PROVIDERS = """
[providers.homelab]
kind = "openai"
base_url = "http://192.168.1.20:8880/v1"
trust = "lan"

[providers.ollama]
kind = "ollama"
base_url = "http://127.0.0.1:11434"
trust = "local"
"""


def test_voices_per_language_and_a_remote_voice_within_the_transcript_cap(
    tmp_path: Path,
) -> None:
    text = (
        TTS_PROVIDERS
        + """
[privacy]
max_trust.transcript = "lan"

[tts]
provider = "homelab"
model = "kokoro"
voices = { en = "am_michael" }

[profiles.desk]
tts.voices.es = "em_alex"
"""
    )
    loaded = TomlConfig(write(tmp_path / "config.toml", text)).load()
    assert isinstance(loaded, Config)
    tts = loaded.settings.tts
    assert dict(tts.voices) == {Language.ES: "ef_dora", Language.EN: "am_michael"}
    assert tts.remote == LayerSettings("homelab", "kokoro", timeout_seconds=10.0)
    desk = resolve(loaded, "desk").settings.tts
    assert dict(desk.voices) == {Language.ES: "em_alex", Language.EN: "am_michael"}
    assert desk.remote == tts.remote


def test_a_remote_voice_fails_closed_in_every_profile(tmp_path: Path) -> None:
    text = (
        TTS_PROVIDERS
        + """
[tts]
provider = "homelab"
model = "kokoro"

[profiles.quiet]
tts.enabled = false
tts.provider = "ollama"
tts.model = "kokoro:cloud"

[profiles.half]
tts.model = "kokoro"
tts.provider = "nowhere"
tts.voices.es = " "
"""
    )
    assert problems(TomlConfig(write(tmp_path / "config.toml", text)).load()) == [
        "tts.provider: 'homelab' is trust lan, but privacy.max_trust.transcript is local",
        "profiles.quiet.tts.model: 'kokoro:cloud' is an Ollama cloud model: it runs on"
        + " ollama.com, not at 'ollama'; cloud models are refused for now (D-071)",
        "profiles.quiet.tts.provider: 'ollama' is an 'ollama' provider; a voice needs"
        + " an 'openai' one, which serves /audio/speech",
        "profiles.half.tts.voices.es: needs a voice",
    ]


def test_each_language_names_its_engine_and_every_bad_one_is_reported_per_profile(
    tmp_path: Path,
) -> None:
    text = """
[tts]
enabled = true
voices = { es = "phonon:Nico", en = "af_heart" }

[profiles.kokoro]
tts.voices.es = "kokoro:ef_dora"

[profiles.wrong]
tts.voices = { es = "piper:Nico", en = "phonon:Nico" }
"""
    path = write(tmp_path / "config.toml", text)
    assert problems(TomlConfig(path).load()) == [
        "profiles.wrong.tts.voices.es: no engine 'piper' in 'piper:Nico' (one of kokoro, phonon)",
        "profiles.wrong.tts.voices.en: phonon has no en model",
    ]
    loaded = TomlConfig(write(path, text.partition("[profiles.wrong]")[0])).load()
    assert isinstance(loaded, Config)
    assert dict(loaded.settings.tts.voices) == {Language.ES: "phonon:Nico", Language.EN: "af_heart"}
    kokoro = resolve(loaded, "kokoro").settings.tts.voices
    assert dict(kokoro) == {Language.ES: "kokoro:ef_dora", Language.EN: "af_heart"}


def test_every_shape_problem_is_reported_with_its_key(tmp_path: Path) -> None:
    path = write(
        tmp_path / "config.toml",
        """
earcons = "yes"
volume = 3
[wake_word]
phrases = { fr = ["orphée"] }
[stt]
device = "gpu"
[profiles.gaming.wake_word]
threshold = "high"
""",
    )
    loaded = TomlConfig(path).load()
    assert problems(loaded) == [
        "wake_word.phrases.fr: Input should be 'es' or 'en'",
        "stt.device: Input should be 'cuda' or 'cpu'",
        "earcons: Input should be a valid boolean",
        "profiles.gaming.wake_word.threshold: Input should be a valid number",
        "volume: Extra inputs are not permitted",
    ]
    assert not isinstance(loaded, Config)
    assert {problem.location for problem in loaded} == {str(path)}


def test_every_invariant_problem_is_reported_with_its_key(tmp_path: Path) -> None:
    path = write(
        tmp_path / "config.toml",
        """
[wake_word]
threshold = 1.5
[profiles.gaming]
wake_word.follow_up_seconds = -2
dictation.paste_classes = [""]
dictation.latch_idle_seconds = 0
[profiles.default]
earcons = false
""",
    )
    assert problems(TomlConfig(path).load()) == [
        "wake_word.threshold: must be between 0 and 1, exclusive, not 1.5",
        "profiles.gaming.wake_word.follow_up_seconds: must be 0 or more, and finite, not -2.0",
        "profiles.gaming.dictation.paste_classes: a window class must not be empty",
        "profiles.gaming.dictation.latch_idle_seconds: must be more than 0, and finite, not 0.0",
        "profiles.default: 'default' is the base settings; set those at the top",
    ]


def test_a_file_that_is_not_toml_is_a_problem(tmp_path: Path) -> None:
    path = write(tmp_path / "config.toml", "earcons = \n")
    assert problems(TomlConfig(path).load()) == ["unreadable: Invalid value (at line 1, column 11)"]


def test_a_config_that_cannot_be_read_is_a_problem(tmp_path: Path) -> None:
    (tmp_path / "config.toml").mkdir()
    assert problems(TomlConfig(tmp_path / "config.toml").load()) == ["unreadable: Is a directory"]


def test_the_config_follows_xdg_config_home(tmp_path: Path) -> None:
    assert config_path({"XDG_CONFIG_HOME": str(tmp_path)}) == tmp_path / "orfeo" / "config.toml"
    fallback = Path.home() / ".config" / "orfeo" / "config.toml"
    assert config_path({"XDG_CONFIG_HOME": "relative"}) == fallback
    assert config_path({}) == fallback


# --- state.toml -------------------------------------------------------------------------


def test_no_state_file_is_the_default_state(tmp_path: Path) -> None:
    assert TomlState(tmp_path / "state.toml").load() == State()


@pytest.mark.parametrize(
    "state",
    [
        State(),
        State("gaming"),
        State(wake_word=False),
        State("heavy-2", wake_word=True),
        State(tts=True),
        State(earcons=False),
        State("gaming", wake_word=True, tts=False, earcons=True),
    ],
)
def test_a_saved_state_reads_back(tmp_path: Path, state: State) -> None:
    store = TomlState(tmp_path / "orfeo" / "state.toml")
    assert store.save(state) is None
    assert store.load() == state
    assert list(store.path.parent.iterdir()) == [store.path]


def test_the_state_file_is_plain_toml() -> None:
    text = state_toml(State("gaming", wake_word=False))
    assert tomllib.loads(text) == {"profile": "gaming", "wake_word": False}
    assert tomllib.loads(state_toml(State())) == {}
    switched = state_toml(State(tts=True, earcons=False))
    assert tomllib.loads(switched) == {"tts": True, "earcons": False}


def test_a_state_switch_must_be_a_boolean(tmp_path: Path) -> None:
    loaded = TomlState(write(tmp_path / "state.toml", 'tts = "yes"\n')).load()
    assert isinstance(loaded, Failure)
    assert "tts: Input should be a valid boolean" in loaded.message


def test_a_save_replaces_the_whole_file(tmp_path: Path) -> None:
    store = TomlState(tmp_path / "state.toml")
    assert store.save(State("gaming", wake_word=True)) is None
    assert store.save(State(wake_word=False)) is None
    assert store.load() == State(wake_word=False)


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("profile = \n", "Invalid value (at line 1, column 11)"),
        ("profile = 3\n", "profile: Input should be a valid string"),
        ("volume = 3\n", "volume: Extra inputs are not permitted"),
        ('profile = "Bad Name"\n', "profile: 'Bad Name' is not a profile name"),
    ],
)
def test_a_broken_state_is_reported_and_ignored(tmp_path: Path, text: str, reason: str) -> None:
    path = write(tmp_path / "state.toml", text)
    loaded = TomlState(path).load()
    assert isinstance(loaded, Failure)
    assert loaded.message.startswith(f"ignoring {path}: {reason}")


def test_a_state_that_cannot_be_read_is_reported(tmp_path: Path) -> None:
    (tmp_path / "state.toml").mkdir()
    assert TomlState(tmp_path / "state.toml").load() == Failure(
        f"ignoring {tmp_path / 'state.toml'}: Is a directory"
    )


def test_a_state_that_cannot_be_saved_leaves_nothing_behind(tmp_path: Path) -> None:
    (tmp_path / "state.toml").mkdir()
    store = TomlState(tmp_path / "state.toml")
    failure = store.save(State("gaming"))
    assert isinstance(failure, Failure)
    assert failure.message.startswith(f"cannot save {store.path}: ")
    assert [p.name for p in tmp_path.iterdir()] == ["state.toml"]


def test_a_state_where_no_directory_can_be_made_is_a_failure(tmp_path: Path) -> None:
    blocker = write(tmp_path / "orfeo", "in the way")
    failure = TomlState(blocker / "state.toml").save(State())
    assert isinstance(failure, Failure)
    assert "cannot save" in failure.message


PROVIDERS = """
[providers.ollama]
kind = "ollama"
base_url = "http://127.0.0.1:11434"
trust = "local"
keep_alive = "30m"
num_ctx = 8192

[providers.homelab]
kind = "ollama"
base_url = "http://10.0.0.5:11434"
trust = "lan"

[providers.openrouter]
kind = "openai"
base_url = "https://openrouter.ai/api/v1"
trust = "cloud"
api_key = "secret:provider=openrouter"

[privacy.max_trust]
transcript = "lan"

[layers.slot]
provider = "ollama"
model = "gemma4"
timeout_seconds = 2.5

[profiles.gaming.layers.slot]
provider = "homelab"
"""


def test_providers_privacy_and_layers_are_read(tmp_path: Path) -> None:
    loaded = TomlConfig(write(tmp_path / "config.toml", PROVIDERS)).load()
    assert isinstance(loaded, Config)
    assert sorted(loaded.providers) == ["homelab", "ollama", "openrouter"]
    assert loaded.providers["ollama"].keep_alive == "30m"
    assert loaded.providers["ollama"].num_ctx == 8192
    assert loaded.providers["homelab"].num_ctx is None
    assert loaded.providers["openrouter"].api_key == "secret:provider=openrouter"
    assert loaded.privacy.max_trust[DataKind.TRANSCRIPT] is Trust.LAN
    assert loaded.privacy.max_trust[DataKind.SCREENSHOT] is Trust.LOCAL
    assert loaded.settings.slot == LayerSettings("ollama", "gemma4", timeout_seconds=2.5)
    gaming = resolve(loaded, "gaming")
    assert gaming.settings.slot == LayerSettings("homelab", "gemma4", timeout_seconds=2.5)
    assert gaming.providers == loaded.providers


def test_a_fallback_list_is_read_as_provider_model_entries(tmp_path: Path) -> None:
    text = PROVIDERS.replace(
        "timeout_seconds = 2.5\n",
        'timeout_seconds = 2.5\nfallback = ["homelab:qwen3:14b", "ollama:qwen3:4b"]\n',
    )
    loaded = TomlConfig(write(tmp_path / "config.toml", text)).load()
    assert isinstance(loaded, Config)
    assert loaded.settings.slot.fallback == (
        Fallback("homelab", "qwen3:14b"),
        Fallback("ollama", "qwen3:4b"),
    )


def test_a_fallback_must_be_a_list_of_strings(tmp_path: Path) -> None:
    text = PROVIDERS.replace(
        "timeout_seconds = 2.5\n", 'timeout_seconds = 2.5\nfallback = "homelab:qwen3:14b"\n'
    )
    loaded = TomlConfig(write(tmp_path / "config.toml", text)).load()
    assert problems(loaded) == ["layers.slot.fallback: Input should be a valid list"]


def test_a_layer_past_the_privacy_policy_fails_the_whole_config(tmp_path: Path) -> None:
    text = PROVIDERS.replace('transcript = "lan"', 'transcript = "local"')
    loaded = TomlConfig(write(tmp_path / "config.toml", text)).load()
    assert problems(loaded) == [
        "profiles.gaming.layers.slot.provider: 'homelab' is trust lan,"
        + " but privacy.max_trust.transcript is local"
    ]


AGENT = """
[layers.agent]
provider = "ollama"
model = "qwen3.6"

[profiles.heavy.layers.agent]
provider = "openrouter"
model = "big"
"""


ALL_CLOUD = 'clipboard = "cloud"\ndesktop = "cloud"\nscreenshot = "cloud"\nsearch = "cloud"'
"""Every cap the agent layer is held to but the transcript's, raised to cloud."""


def test_the_agent_layer_is_read_beside_the_slot_layer(tmp_path: Path) -> None:
    policy = 'transcript = "cloud"\n' + ALL_CLOUD
    text = PROVIDERS.replace('transcript = "lan"', policy) + AGENT
    loaded = TomlConfig(write(tmp_path / "config.toml", text)).load()
    assert isinstance(loaded, Config)
    assert loaded.settings.agent == LayerSettings("ollama", "qwen3.6", AGENT_TIMEOUT_SECONDS)
    assert loaded.settings.slot == LayerSettings("ollama", "gemma4", timeout_seconds=2.5)
    heavy = resolve(loaded, "heavy").settings.agent
    assert heavy == LayerSettings("openrouter", "big", AGENT_TIMEOUT_SECONDS)


def test_an_agent_layer_past_the_privacy_policy_fails_the_whole_config(tmp_path: Path) -> None:
    text = PROVIDERS.replace(
        'transcript = "lan"',
        'transcript = "lan"\n' + ALL_CLOUD,
    )
    loaded = TomlConfig(write(tmp_path / "config.toml", text + AGENT)).load()
    assert problems(loaded) == [
        "profiles.heavy.layers.agent.provider: 'openrouter' is trust cloud,"
        + " but privacy.max_trust.transcript is lan"
    ]


def test_the_agent_s_tools_are_read_and_a_profile_may_change_them(tmp_path: Path) -> None:
    """D-116: `deny` takes built-in intents away; `tools` lends it plugin ones."""
    policy = 'transcript = "cloud"\n' + ALL_CLOUD
    text = PROVIDERS.replace('transcript = "lan"', policy) + AGENT.replace(
        'model = "qwen3.6"\n',
        'model = "qwen3.6"\ndeny = ["reboot", "logout"]\ntools = ["todo_add"]\n',
    ).replace('model = "big"\n', 'model = "big"\ndeny = []\n')
    loaded = TomlConfig(write(tmp_path / "config.toml", text)).load()
    assert isinstance(loaded, Config)
    assert loaded.settings.tools == AgentTools(
        deny=frozenset({"reboot", "logout"}), plugins=frozenset({"todo_add"})
    )
    heavy = resolve(loaded, "heavy").settings.tools
    assert heavy == AgentTools(deny=frozenset(), plugins=frozenset({"todo_add"}))


def test_an_agent_past_the_desktop_cap_fails_the_whole_config(tmp_path: Path) -> None:
    """What a step answers is desktop data, which goes to the agent model (D-116)."""
    policy = 'transcript = "cloud"\nclipboard = "cloud"\nscreenshot = "cloud"\nsearch = "cloud"'
    text = PROVIDERS.replace('transcript = "lan"', policy) + AGENT
    loaded = TomlConfig(write(tmp_path / "config.toml", text)).load()
    assert problems(loaded) == [
        "profiles.heavy.layers.agent.provider: 'openrouter' is trust cloud,"
        + " but privacy.max_trust.desktop is local"
    ]


def test_an_agent_past_the_screenshot_cap_fails_the_whole_config(tmp_path: Path) -> None:
    """What the plan's looks read of the screen goes to the agent model (D-123)."""
    policy = 'transcript = "cloud"\nclipboard = "cloud"\ndesktop = "cloud"\nsearch = "cloud"'
    text = PROVIDERS.replace('transcript = "lan"', policy) + AGENT
    loaded = TomlConfig(write(tmp_path / "config.toml", text)).load()
    assert problems(loaded) == [
        "profiles.heavy.layers.agent.provider: 'openrouter' is trust cloud,"
        + " but privacy.max_trust.screenshot is local"
    ]


TEXT = """
[layers.text]
provider = "ollama"
model = "gemma4"

[dictation.clean]
classes = ["Thunderbird", "discord"]

[profiles.gaming]
layers.text.enabled = false

[profiles.heavy.layers.text]
provider = "openrouter"
model = "big"

[profiles.terminal.dictation.clean]
classes = []
"""


def test_the_text_layer_and_the_windows_it_tidies_are_read(tmp_path: Path) -> None:
    text = PROVIDERS.replace('transcript = "lan"', 'transcript = "cloud"\nclipboard = "cloud"')
    loaded = TomlConfig(write(tmp_path / "config.toml", text + TEXT)).load()
    assert isinstance(loaded, Config)
    assert loaded.settings.text == LayerSettings("ollama", "gemma4", TEXT_TIMEOUT_SECONDS)
    assert loaded.settings.dictation.clean_classes == {"thunderbird", "discord"}
    assert loaded.settings.clean_classes == {"thunderbird", "discord"}
    assert resolve(loaded, "heavy").settings.text.provider == "openrouter"
    assert resolve(loaded, "terminal").settings.clean_classes == frozenset()
    # A profile that turns the text layer off tidies nothing, whatever its classes.
    gaming = resolve(loaded, "gaming").settings
    assert gaming.dictation.clean_classes == {"thunderbird", "discord"}
    assert gaming.clean_classes == frozenset()


CHAT = """
[dictation.chat]
classes = ["Beeper"]

[profiles.work.dictation.chat]
classes = ["Zulip"]
"""


def test_chat_classes_are_added_to_the_built_in_ones(tmp_path: Path) -> None:
    loaded = TomlConfig(write(tmp_path / "config.toml", CHAT)).load()
    assert isinstance(loaded, Config)
    assert loaded.settings.dictation.chat_classes == CHAT_CLASSES | {"beeper"}
    work = resolve(loaded, "work").settings.dictation.chat_classes
    assert work == CHAT_CLASSES | {"beeper", "zulip"}


def test_every_problem_with_chat_classes_is_reported(tmp_path: Path) -> None:
    shape = '[dictation.chat]\nclasses = "slack"\n\n[profiles.work.dictation.chat]\nclasses = 1\n'
    loaded = TomlConfig(write(tmp_path / "config.toml", shape)).load()
    assert problems(loaded) == [
        "dictation.chat.classes: Input should be a valid list",
        "profiles.work.dictation.chat.classes: Input should be a valid list",
    ]
    empty = '[dictation.chat]\nclasses = [""]\n\n[profiles.work.dictation.chat]\nclasses = [" "]\n'
    loaded = TomlConfig(write(tmp_path / "config.toml", empty)).load()
    assert problems(loaded) == [
        "dictation.chat.classes: a window class must not be empty",
        "profiles.work.dictation.chat.classes: a window class must not be empty",
    ]


def test_a_text_layer_past_the_privacy_policy_fails_the_whole_config(tmp_path: Path) -> None:
    loaded = TomlConfig(write(tmp_path / "config.toml", PROVIDERS + TEXT)).load()
    # It is sent dictation, and the selection dictate_edit reads off the clipboard (D-092).
    assert problems(loaded) == [
        "profiles.heavy.layers.text.provider: 'openrouter' is trust cloud,"
        + " but privacy.max_trust.transcript is lan",
        "profiles.heavy.layers.text.provider: 'openrouter' is trust cloud,"
        + " but privacy.max_trust.clipboard is local",
    ]


def test_the_clipboard_cap_alone_rejects_a_text_layer_off_the_machine(tmp_path: Path) -> None:
    text = """
[providers.homelab]
kind = "ollama"
base_url = "http://10.0.0.5:11434"
trust = "lan"

[privacy.max_trust]
transcript = "lan"

[layers.slot]
provider = "homelab"
model = "gemma4"

[layers.text]
provider = "homelab"
model = "gemma4"
enabled = false
"""
    loaded = TomlConfig(write(tmp_path / "config.toml", text)).load()
    # The slot LLM sends no clipboard data, so the same provider is fine there; the text
    # layer is checked even while it is off.
    assert problems(loaded) == [
        "layers.text.provider: 'homelab' is trust lan, but privacy.max_trust.clipboard is local"
    ]


def test_an_unknown_text_provider_is_reported_once(tmp_path: Path) -> None:
    text = """
[layers.text]
provider = "elsewhere"
model = "gemma4"
"""
    loaded = TomlConfig(write(tmp_path / "config.toml", text)).load()
    assert problems(loaded) == ["layers.text.provider: no provider 'elsewhere' (known: none)"]


def test_a_broken_provider_is_reported_once_not_also_as_missing(tmp_path: Path) -> None:
    text = """
[providers.homelab]
kind = "ollama"
base_url = "http://10.0.0.5:11434"
trust = "local"

[layers.slot]
provider = "homelab"
model = "gemma4"

[profiles.gaming.layers.slot]
provider = "elsewhere"
model = "x"
"""
    loaded = TomlConfig(write(tmp_path / "config.toml", text)).load()
    assert problems(loaded) == [
        "providers.homelab.trust: 'local' needs a loopback host, not '10.0.0.5'; say 'lan'",
        "profiles.gaming.layers.slot.provider: no provider 'elsewhere' (known: none)",
    ]


def test_provider_shape_problems_name_their_key(tmp_path: Path) -> None:
    text = """
[providers.x]
kind = "grpc"
base_url = "http://127.0.0.1"
trust = "near"

[privacy.max_trust]
photos = "lan"
"""
    loaded = TomlConfig(write(tmp_path / "config.toml", text)).load()
    assert problems(loaded) == [
        "providers.x.kind: Input should be 'openai', 'ollama' or 'anthropic'",
        "providers.x.trust: Input should be 'local', 'lan' or 'cloud'",
        "privacy.max_trust.photos: Extra inputs are not permitted",
    ]


def test_audio_outputs_are_read_and_shared_by_every_profile(tmp_path: Path) -> None:
    path = write(
        tmp_path / "config.toml",
        '[audio.outputs]\naltavoces = "E2x2"\n"Los Altavoces" = "E2x2"\n'
        + "[profiles.gaming]\nearcons = false\n",
    )
    loaded = TomlConfig(path).load()
    assert isinstance(loaded, Config)
    shared = {"altavoces": "E2x2", "los altavoces": "E2x2"}
    assert loaded.outputs == shared
    assert resolve(loaded, "gaming").outputs == shared


def test_a_profile_cannot_set_audio_outputs(tmp_path: Path) -> None:
    path = write(tmp_path / "config.toml", '[profiles.gaming.audio.outputs]\nhdmi = "HDMI"\n')
    assert problems(TomlConfig(path).load()) == [
        "profiles.gaming.audio: Extra inputs are not permitted"
    ]


def test_every_audio_output_problem_is_reported(tmp_path: Path) -> None:
    path = write(
        tmp_path / "config.toml",
        '[audio.outputs]\n" " = "x"\nMonitor = ""\nmonitor = "y"\n',
    )
    assert problems(TomlConfig(path).load()) == [
        "audio.outputs: an output's spoken name must not be empty",
        "audio.outputs: 'Monitor': the piece of the output's name must not be empty",
        "audio.outputs: 'monitor' and 'Monitor' are said the same",
    ]


def test_web_is_read_and_shared_by_every_profile(tmp_path: Path) -> None:
    path = write(
        tmp_path / "config.toml",
        '[web]\nsearch_url = "https://duckduckgo.com/?q={q}"\n'
        + '[web.sites]\n"Hacker News" = "https://news.ycombinator.com"\n'
        + "[profiles.gaming]\nearcons = false\n",
    )
    loaded = TomlConfig(path).load()
    assert isinstance(loaded, Config)
    web = Web("https://duckduckgo.com/?q={q}", {"hacker news": "https://news.ycombinator.com"})
    assert loaded.web == web
    assert resolve(loaded, "gaming").web == web


def test_a_profile_cannot_set_web(tmp_path: Path) -> None:
    path = write(tmp_path / "config.toml", '[profiles.gaming.web]\nsearch_url = "x"\n')
    assert problems(TomlConfig(path).load()) == [
        "profiles.gaming.web: Extra inputs are not permitted"
    ]


def test_web_problems_are_reported_with_the_rest(tmp_path: Path) -> None:
    path = write(
        tmp_path / "config.toml",
        '[audio.outputs]\n" " = "x"\n[web.sites]\ngithub = "github.com"\n',
    )
    assert problems(TomlConfig(path).load()) == [
        "web.sites: 'github': 'github.com' must be an https:// URL",
        "web.sites: 'github': 'github.com' has no host",
        "audio.outputs: an output's spoken name must not be empty",
    ]


def test_search_is_off_without_its_table_and_read_with_defaults_from_it(tmp_path: Path) -> None:
    """D-127: `[search]` turns web lookups on; every profile shares it."""
    path = write(tmp_path / "config.toml", "earcons = false\n")
    loaded = TomlConfig(path).load()
    assert isinstance(loaded, Config)
    assert loaded.search is None
    path = write(tmp_path / "config.toml", "[search]\n[profiles.gaming]\nearcons = false\n")
    loaded = TomlConfig(path).load()
    assert isinstance(loaded, Config)
    assert loaded.search == SearchSettings()
    assert resolve(loaded, "gaming").search == SearchSettings()


def test_a_homelab_search_engine_needs_the_search_cap_raised(tmp_path: Path) -> None:
    homelab = (
        '[search]\nkind = "searxng"\nbase_url = "http://10.0.0.5:8888"\ntrust = "lan"\n'
        + "timeout_seconds = 3.0\nresults = 8\n"
    )
    path = write(tmp_path / "config.toml", homelab)
    assert problems(TomlConfig(path).load()) == [
        "search.trust: lan, but privacy.max_trust.search is local"
    ]
    path = write(tmp_path / "config.toml", homelab + '[privacy.max_trust]\nsearch = "lan"\n')
    loaded = TomlConfig(path).load()
    assert isinstance(loaded, Config)
    assert loaded.privacy.max_trust[DataKind.SEARCH] is Trust.LAN
    assert loaded.search == SearchSettings(
        base_url="http://10.0.0.5:8888", trust=Trust.LAN, timeout_seconds=3.0, results=8
    )


def test_the_session_cap_is_local_until_raised(tmp_path: Path) -> None:
    loaded = TomlConfig(write(tmp_path / "config.toml", "")).load()
    assert isinstance(loaded, Config)
    assert loaded.privacy.max_trust[DataKind.SESSION] is Trust.LOCAL
    path = write(tmp_path / "config.toml", '[privacy.max_trust]\nsession = "cloud"\n')
    raised = TomlConfig(path).load()
    assert isinstance(raised, Config)
    assert raised.privacy.max_trust[DataKind.SESSION] is Trust.CLOUD
    assert raised.privacy.max_trust[DataKind.TRANSCRIPT] is Trust.LOCAL


def test_search_problems_are_reported_with_the_rest(tmp_path: Path) -> None:
    path = write(
        tmp_path / "config.toml",
        '[audio.outputs]\n" " = "x"\n[search]\nbase_url = "http://10.0.0.5"\nresults = 0\n',
    )
    assert problems(TomlConfig(path).load()) == [
        "search.trust: 'local' needs a loopback host, not '10.0.0.5'; say 'lan'",
        "search.results: must be from 1 to 10, not 0",
        "audio.outputs: an output's spoken name must not be empty",
    ]


def test_a_profile_cannot_set_search_nor_another_engine_be_named(tmp_path: Path) -> None:
    path = write(tmp_path / "config.toml", "[profiles.gaming.search]\nresults = 3\n")
    assert problems(TomlConfig(path).load()) == [
        "profiles.gaming.search: Extra inputs are not permitted"
    ]
    path = write(tmp_path / "config.toml", '[search]\nkind = "brave"\n')
    assert problems(TomlConfig(path).load()) == ["search.kind: Input should be 'searxng'"]


def test_browsers_are_read_over_the_builtin_ones_and_shared_by_every_profile(
    tmp_path: Path,
) -> None:
    path = write(
        tmp_path / "config.toml",
        '[browsers]\nthorium = "chromium"\n'
        + 'Zen = { engine = "gecko", keys = { tab_next = "ctrl+Tab", tab_go = "CTRL" } }\n'
        + "[profiles.gaming]\nearcons = false\n",
    )
    loaded = TomlConfig(path).load()
    assert isinstance(loaded, Config)
    zen = Browser(Engine.GECKO, {BrowserKey.TAB_NEXT: Shortcut(("CTRL",), "Tab")}, ("CTRL",))
    assert loaded.browsers == {
        **DEFAULT_BROWSERS,
        "thorium": Browser(Engine.CHROMIUM),
        "zen": zen,
    }
    assert resolve(loaded, "gaming").browsers == loaded.browsers


def test_every_browsers_problem_is_reported_with_the_rest(tmp_path: Path) -> None:
    path = write(
        tmp_path / "config.toml",
        '[audio.outputs]\n" " = "x"\n[browsers]\n'
        + 'zen = { engine = "gecko", keys = { tab_nxt = "CTRL+Tab", tab_close = "CTRL+" } }\n'
        + 'Firefox = "gecko"\nfirefox = "gecko"\n',
    )
    assert problems(TomlConfig(path).load()) == [
        "browsers.zen.keys.tab_nxt: not a browser intent (tab_next, tab_prev, tab_go,"
        + " tab_close, tab_reopen, tab_new, page_reload, page_back, page_forward)",
        "browsers.zen.keys.tab_close: '' is not a key name (letters, digits and '_')",
        "browsers: 'firefox' and 'Firefox' are the same window class",
        "audio.outputs: an output's spoken name must not be empty",
    ]


def test_a_browser_engine_must_be_gecko_or_chromium(tmp_path: Path) -> None:
    path = write(tmp_path / "config.toml", '[browsers]\nepiphany = "webkit"\n')
    assert problems(TomlConfig(path).load())[0].startswith("browsers.epiphany")


def test_a_profile_cannot_set_browsers(tmp_path: Path) -> None:
    path = write(tmp_path / "config.toml", '[profiles.gaming.browsers]\nzen = "gecko"\n')
    assert problems(TomlConfig(path).load()) == [
        "profiles.gaming.browsers: Extra inputs are not permitted"
    ]


def test_the_microphone_source_and_the_apps_the_wake_word_ignores_are_read(
    tmp_path: Path,
) -> None:
    text = """
[audio]
source = "orfeo.echo-cancel"

[wake_word]
ignore_apps = ["FreeRDP"]

[profiles.calls]
wake_word.pause_for_apps = false
"""
    loaded = TomlConfig(write(tmp_path / "config.toml", text)).load()
    assert isinstance(loaded, Config)
    assert loaded.microphone == "orfeo.echo-cancel"
    wake_word = loaded.settings.wake_word
    assert (wake_word.pause_for_apps, wake_word.ignore_apps) == (True, ("FreeRDP",))
    calls = resolve(loaded, "calls").settings.wake_word
    assert (calls.pause_for_apps, calls.ignore_apps) == (False, ("FreeRDP",))


def test_ignored_apps_must_be_a_list_of_names(tmp_path: Path) -> None:
    text = '[wake_word]\nignore_apps = "FreeRDP"\n\n[audio]\nsource = 3\n'
    loaded = TomlConfig(write(tmp_path / "config.toml", text)).load()
    assert [p.split(":")[0] for p in problems(loaded)] == ["wake_word.ignore_apps", "audio.source"]


# --- conf.d (D-113) -------------------------------------------------------------------


def fragment(config: Path, name: str, text: str) -> Path:
    directory = config.parent / "conf.d"
    directory.mkdir(exist_ok=True)
    return write(directory / name, text)


def test_merged_tables_merge_at_any_depth_and_anything_else_is_replaced() -> None:
    base: Table = {
        "earcons": True,
        "dictation": {"paste_classes": ["a", "b"], "clean": {"classes": ["kitty"]}},
        "wake_word": {"phrases": {"es": ["orfeo"]}},
    }
    top: Table = {
        "dictation": {"paste_classes": ["c"], "latch_idle_seconds": 5},
        "wake_word": {"phrases": {"en": ["hey orfeo"]}},
    }
    last: Table = {"earcons": False, "wake_word": "oops"}
    assert merged([base, top]) == {
        "earcons": True,
        "dictation": {
            "paste_classes": ["c"],
            "latch_idle_seconds": 5,
            "clean": {"classes": ["kitty"]},
        },
        "wake_word": {"phrases": {"es": ["orfeo"], "en": ["hey orfeo"]}},
    }
    assert merged([base, top, last])["wake_word"] == "oops"
    assert merged([base, top, last])["earcons"] is False
    assert base["dictation"] == {"paste_classes": ["a", "b"], "clean": {"classes": ["kitty"]}}


def test_conf_d_files_merge_over_config_toml_in_the_order_of_their_names(
    tmp_path: Path,
) -> None:
    config = write(tmp_path / "config.toml", FULL)
    _ = fragment(config, "20-quiet.toml", "earcons = true\n[wake_word]\nthreshold = 0.8\n")
    _ = fragment(config, "10-loud.toml", "earcons = false\n[stt]\ndevice = 'cuda'\n")
    _ = fragment(config, "30-profiles.toml", "[profiles.quiet]\nearcons = true\n")
    loaded = TomlConfig(config).load()
    assert isinstance(loaded, Config)
    settings = loaded.settings
    assert settings.earcons is True
    assert settings.wake_word.threshold == 0.8
    assert settings.wake_word.model == "hey_orfeo"
    assert settings.stt.device is Device.CUDA
    assert settings.dictation.paste_classes == {"xfreerdp", "remmina"}
    assert loaded.names == ("default", "gaming", "quiet")
    assert resolve(loaded, "quiet").settings.earcons is True


def test_conf_d_leaves_out_hidden_files_other_suffixes_and_directories(tmp_path: Path) -> None:
    config = tmp_path / "config.toml"
    _ = fragment(config, ".#10-lock.toml", "earcons = 'broken'\n")
    _ = fragment(config, "10-backup.toml~", "earcons = 'broken'\n")
    _ = fragment(config, "10-off.toml.disabled", "earcons = 'broken'\n")
    (tmp_path / "conf.d" / "nested.toml").mkdir()
    _ = fragment(config, "20-quiet.toml", "earcons = false\n")
    source = TomlConfig(config)
    assert source.files() == [config, tmp_path / "conf.d" / "20-quiet.toml"]
    loaded = source.load()
    assert isinstance(loaded, Config)
    assert loaded.settings.earcons is False


def test_conf_d_alone_without_config_toml_is_read(tmp_path: Path) -> None:
    config = tmp_path / "config.toml"
    _ = fragment(config, "10-quiet.toml", "earcons = false\n")
    loaded = TomlConfig(config).load()
    assert isinstance(loaded, Config)
    assert loaded.settings.earcons is False


def test_every_unreadable_file_is_named_with_its_own_path(tmp_path: Path) -> None:
    config = write(tmp_path / "config.toml", "earcons = \n")
    broken = fragment(config, "10-broken.toml", "[stt\n")
    fine = fragment(config, "20-fine.toml", "earcons = false\n")
    loaded = TomlConfig(config).load()
    assert not isinstance(loaded, Config)
    assert [problem.location for problem in loaded] == [str(config), str(broken)]
    assert str(fine) not in str(loaded)


def test_a_problem_of_the_merged_config_names_every_file_it_came_from(tmp_path: Path) -> None:
    config = write(tmp_path / "config.toml", "earcons = true\n")
    _ = fragment(config, "10-a.toml", "[stt]\ndevice = 'tpu'\n")
    _ = fragment(config, "20-b.toml", "earcons = 1\n")
    loaded = TomlConfig(config).load()
    assert not isinstance(loaded, Config)
    where = f"{config} + conf.d/10-a.toml + conf.d/20-b.toml"
    assert {problem.location for problem in loaded} == {where}
    assert sorted(problems(loaded)) == [
        "earcons: Input should be a valid boolean",
        "stt.device: Input should be 'cuda' or 'cpu'",
    ]


def test_a_conf_d_that_is_a_file_is_ignored(tmp_path: Path) -> None:
    config = write(tmp_path / "config.toml", "earcons = false\n")
    _ = write(tmp_path / "conf.d", "not a directory")
    assert TomlConfig(config).files() == [config]


def test_the_stamp_changes_with_an_edit_a_new_fragment_and_a_removed_one(
    tmp_path: Path,
) -> None:
    config = tmp_path / "config.toml"
    source = TomlConfig(config)
    assert source.stamp() == ()
    _ = write(config, "earcons = false\n")
    first = source.stamp()
    assert [stamp.path for stamp in first] == [str(config)]
    assert source.stamp() == first
    _ = write(config, "earcons = true \n")
    os.utime(config, ns=(0, first[0].mtime_ns + 1_000_000_000))
    edited = source.stamp()
    assert edited != first
    added = fragment(config, "10-a.toml", "")
    assert [stamp.path for stamp in source.stamp()] == [str(config), str(added)]
    added.unlink()
    assert source.stamp() == edited


SESSION = """
[session]
directory = "~/work"

[session.projects]
demeteo = { path = "~/Projects/demeteo", say = ["Dimitrio", "demetrio"], icon = "🦉" }
orfeo = "/srv/orfeo"

[profiles.gaming]
earcons = false
"""


def test_session_projects_are_read_with_the_home_expanded_and_shared_by_every_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D-137: a project is a table with phrases or a bare path, said as its name."""
    monkeypatch.setenv("HOME", "/home/u")
    loaded = TomlConfig(write(tmp_path / "config.toml", SESSION)).load()
    assert isinstance(loaded, Config)
    session = SessionSettings(
        "/home/u/work",
        (
            Project(
                name="demeteo",
                path="/home/u/Projects/demeteo",
                say=("dimitrio", "demetrio"),
                icon="🦉",
            ),
            Project(name="orfeo", path="/srv/orfeo"),
        ),
    )
    assert loaded.session == session
    assert resolve(loaded, "gaming").session == session


def test_without_a_session_table_a_session_starts_in_the_home(tmp_path: Path) -> None:
    loaded = TomlConfig(write(tmp_path / "config.toml", "earcons = false\n")).load()
    assert isinstance(loaded, Config)
    assert loaded.session == SessionSettings()


def test_every_session_problem_is_reported_with_the_rest(tmp_path: Path) -> None:
    path = write(
        tmp_path / "config.toml",
        '[audio.outputs]\n" " = "x"\n[session]\ndirectory = "work"\n[session.projects]\n'
        + 'demeteo = { path = "/d", say = ["dimitrio"] }\nDimitri = "rel/path"\n'
        + 'other = { path = "/o", say = ["Dimitrio"] }\nowl = { path = "/w", icon = "a owl" }\n',
    )
    assert problems(TomlConfig(path).load()) == [
        "session.projects.Dimitri: 'Dimitri' is not a project name: lower-case letters,"
        + " digits, '-' and '_', starting with a letter",
        "session.projects.Dimitri: path: 'rel/path' is not absolute",
        "session.projects.owl: icon: 'a owl' is not an emoji",
        "session.directory: 'work' is not absolute",
        "session.projects.other: 'dimitrio' also says project 'demeteo'",
        "audio.outputs: an output's spoken name must not be empty",
    ]


def test_the_session_window_is_read_from_the_session_table(tmp_path: Path) -> None:
    """D-138: the terminal as argv, the class it gives its window, shown on joining."""
    path = write(
        tmp_path / "config.toml",
        '[session]\nterminal = ["foot", "--app-id=voz", "--"]\nwindow_class = "voz"\n'
        + "show_window = true\n",
    )
    loaded = TomlConfig(path).load()
    assert isinstance(loaded, Config)
    assert loaded.session == SessionSettings(
        terminal=("foot", "--app-id=voz", "--"), window_class="voz", show_window=True
    )


def test_session_window_problems_are_reported(tmp_path: Path) -> None:
    path = write(tmp_path / "config.toml", '[session]\nterminal = []\nwindow_class = ""\n')
    assert problems(TomlConfig(path).load()) == [
        "session.terminal: '' is neither a program name nor absolute",
        "session.window_class: '' is not a window class",
    ]


def test_a_profile_cannot_set_the_session(tmp_path: Path) -> None:
    path = write(tmp_path / "config.toml", '[profiles.gaming.session]\ndirectory = "/x"\n')
    assert problems(TomlConfig(path).load()) == [
        "profiles.gaming.session: Extra inputs are not permitted"
    ]


@pytest.mark.parametrize(
    ("given", "herdr"),
    [
        ("herdr", "herdr"),
        ("/opt/herdr/bin/herdr", "/opt/herdr/bin/herdr"),
        ("~/bin/herdr", "/home/u/bin/herdr"),
    ],
)
def test_the_herdr_program_is_a_name_or_an_absolute_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, given: str, herdr: str
) -> None:
    monkeypatch.setenv("HOME", "/home/u")
    loaded = TomlConfig(write(tmp_path / "config.toml", f'[session]\nherdr = "{given}"\n')).load()
    assert isinstance(loaded, Config)
    assert loaded.session.herdr == herdr


def test_a_relative_herdr_path_is_a_problem(tmp_path: Path) -> None:
    path = write(tmp_path / "config.toml", '[session]\nherdr = "bin/herdr"\n')
    assert problems(TomlConfig(path).load()) == [
        "session.herdr: 'bin/herdr' is neither a program name nor absolute"
    ]


def test_the_notes_vault_is_read_with_the_home_expanded_and_shared_by_every_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D-200: `[notes]` with a vault turns notes on; the rest has defaults."""
    monkeypatch.setenv("HOME", "/home/u")
    path = write(
        tmp_path / "config.toml",
        '[notes]\nvault = "~/vault"\ntags = ["voz"]\n[profiles.gaming]\nearcons = false\n',
    )
    loaded = TomlConfig(path).load()
    assert isinstance(loaded, Config)
    notes = NotesSettings(vault="/home/u/vault", tags=("voz",))
    assert loaded.notes == notes
    assert notes.folder == "notes/inbox"
    assert notes.search == ("notes",)
    assert resolve(loaded, "gaming").notes == notes


@pytest.mark.parametrize("text", ["earcons = false\n", '[notes]\nfolder = "inbox"\n'])
def test_without_a_notes_vault_nothing_is_noted(tmp_path: Path, text: str) -> None:
    loaded = TomlConfig(write(tmp_path / "config.toml", text)).load()
    assert isinstance(loaded, Config)
    assert loaded.notes is None
    assert resolve(loaded, "default").notes is None


def test_every_notes_problem_is_reported_with_the_rest(tmp_path: Path) -> None:
    path = write(
        tmp_path / "config.toml",
        '[audio.outputs]\n" " = "x"\n[notes]\nvault = "vault"\nfolder = "../out"\n'
        + 'search = ["/abs", "notes"]\ntags = ["two words"]\n',
    )
    assert problems(TomlConfig(path).load()) == [
        "notes.vault: 'vault' is not absolute",
        "notes.folder: '../out' must not leave the vault ('..')",
        "notes.search.0: '/abs' must be relative to the vault",
        "notes.tags.0: 'two words' is not a tag: letters, digits, '-' and '_', up to 32",
        "audio.outputs: an output's spoken name must not be empty",
    ]
