"""`orfeo config`, and the settings `orfeo daemon` and `orfeo transcribe` take from it.
`config.toml` and `state.toml` live in the per-test XDG directories (conftest)."""

import wave
from pathlib import Path

import pytest
from typer.testing import CliRunner

from orfeo.adapters.sound.pw_play import PwPlay
from orfeo.adapters.speech.models import OPENWAKEWORD_FEATURES
from orfeo.application.config import LiveSettings
from orfeo.application.listen import SpeechFactory
from orfeo.domain.audio import Device
from orfeo.domain.dictation import CHAT_CLASSES, PASTE_CLASSES
from orfeo.entrypoints import cli
from orfeo.entrypoints.bootstrap import SpeechModels, build_model_store, build_speech_models
from orfeo.entrypoints.daemon import Overrides


@pytest.fixture
def config(private_config: Path) -> Path:
    path = private_config / "orfeo" / "config.toml"
    path.parent.mkdir()
    return path


@pytest.fixture
def state(private_state: Path) -> Path:
    path = private_state / "orfeo" / "state.toml"
    path.parent.mkdir()
    return path


def write(path: Path, text: str) -> None:
    _ = path.write_text(text, encoding="utf-8")


GAMING = """
[dictation]
paste_classes = ["kitty"]

[dictation.chat]
classes = ["Beeper"]

[profiles.gaming]
earcons = false
stt.device = "cpu"
"""


def lines(output: str) -> dict[str, str]:
    return dict(line.split("  ", 1) for line in output.splitlines() if not line.startswith("#"))


def test_config_path_follows_xdg(config: Path, state: Path) -> None:
    assert CliRunner().invoke(cli.app, ["config", "path"]).stdout == f"{config}\n"
    assert CliRunner().invoke(cli.app, ["config", "path", "--state"]).stdout == f"{state}\n"


def test_check_without_a_config_shows_the_defaults(config: Path) -> None:
    result = CliRunner().invoke(cli.app, ["config", "check"])
    assert result.exit_code == 0
    assert result.stdout.startswith(f"# no {config}: the defaults\nprofile  default\n")
    shown = lines(result.stdout)
    assert (shown["stt.device"], shown["earcons"]) == ('"cuda"', "true")
    assert not config.exists()


def test_check_shows_the_agent_layer_of_the_profile(config: Path) -> None:
    write(
        config,
        '[providers.ollama]\nkind = "ollama"\nbase_url = "http://127.0.0.1:11434"\n'
        + 'trust = "local"\n\n[layers.agent]\nprovider = "ollama"\nmodel = "qwen3.6"\n\n'
        + "[profiles.gaming.layers.agent]\nenabled = false\n",
    )
    default = lines(CliRunner().invoke(cli.app, ["config", "check"]).stdout)
    gaming = lines(CliRunner().invoke(cli.app, ["config", "check", "--profile", "gaming"]).stdout)
    assert default["layers.slot"] == "off (no provider)"
    assert {k: v for k, v in default.items() if k.startswith("layers.agent")} == {
        "layers.agent.provider": '"ollama"',
        "layers.agent.model": '"qwen3.6"',
        "layers.agent.timeout_seconds": "8.0",
        "layers.agent.enabled": "true",
        "layers.agent.fallback": "[]",
        "layers.agent.deny": "[]",
        "layers.agent.tools": "[]",
    }
    assert gaming["layers.agent.enabled"] == "false"


def test_check_shows_the_reader_layer_and_refuses_one_off_the_machine(config: Path) -> None:
    local = (
        '[providers.ollama]\nkind = "ollama"\nbase_url = "http://127.0.0.1:11434"\n'
        + 'trust = "local"\n\n[layers.reader]\nprovider = "ollama"\nmodel = "gemma4"\n\n'
        + "[profiles.gaming.layers.reader]\nenabled = false\n"
    )
    write(config, local)
    default = lines(CliRunner().invoke(cli.app, ["config", "check"]).stdout)
    gaming = lines(CliRunner().invoke(cli.app, ["config", "check", "--profile", "gaming"]).stdout)
    assert (default["layers.reader.model"], default["layers.reader.enabled"]) == (
        '"gemma4"',
        "true",
    )
    assert gaming["layers.reader.enabled"] == "false"
    write(
        config,
        '[privacy]\nmax_trust.desktop = "cloud"\n\n'
        + local
        + '\n[providers.homelab]\nkind = "ollama"\nbase_url = "http://10.0.0.5:11434"\n'
        + 'trust = "lan"\n\n[profiles.heavy.layers.reader]\nfallback = ["homelab:q"]\n',
    )
    result = CliRunner().invoke(cli.app, ["config", "check"])
    assert result.exit_code != 0
    assert (
        "profiles.heavy.layers.reader.fallback: 'homelab:q': 'homelab' is trust lan;"
        + " the reader reads mail you did not ask to hear: local only (D-196)"
    ) in result.output


CHAIN = """
[privacy]
max_trust.transcript = "lan"

[providers.ollama]
kind = "ollama"
base_url = "http://127.0.0.1:11434"
trust = "local"

[providers.homelab]
kind = "ollama"
base_url = "http://10.0.0.5:11434"
trust = "lan"

[layers.slot]
provider = "ollama"
model = "gemma4"
fallback = ["homelab:qwen3:14b", "ollama:qwen3:4b"]
"""


def test_check_lists_a_layer_chain_in_the_order_it_is_tried(config: Path) -> None:
    write(config, CHAIN)
    result = CliRunner().invoke(cli.app, ["config", "check"])
    assert result.exit_code == 0
    assert lines(result.stdout)["layers.slot.fallback"] == (
        '["homelab:qwen3:14b", "ollama:qwen3:4b"]'
    )


def test_check_rejects_a_fallback_past_the_policy_in_any_profile(config: Path) -> None:
    write(
        config,
        CHAIN
        + """
[providers.openrouter]
kind = "openai"
base_url = "https://openrouter.ai/api/v1"
trust = "cloud"

[profiles.heavy.layers.slot]
fallback = ["openrouter:x", "homelab:gpt-oss:120b-cloud", "gone:m"]
""",
    )
    result = CliRunner().invoke(cli.app, ["config", "check"])
    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr.splitlines() == [
        f"{config}: profiles.heavy.layers.slot.fallback: 'openrouter:x': 'openrouter' is"
        + " trust cloud, but privacy.max_trust.transcript is lan",
        f"{config}: profiles.heavy.layers.slot.fallback: 'homelab:gpt-oss:120b-cloud':"
        + " 'gpt-oss:120b-cloud' is an Ollama cloud model: it runs on ollama.com, not at"
        + " 'homelab'; cloud models are refused for now (D-071)",
        f"{config}: profiles.heavy.layers.slot.fallback: 'gone:m': no provider 'gone'"
        + " (known: homelab, ollama, openrouter)",
    ]


ANTHROPIC = """
[privacy]
max_trust.transcript = "cloud"
max_trust.desktop = "cloud"
max_trust.clipboard = "cloud"
max_trust.screenshot = "cloud"
max_trust.search = "cloud"

[providers.claude]
kind = "anthropic"
base_url = "https://api.anthropic.com/v1"
trust = "cloud"
api_key = "secret:provider=anthropic"

[layers.slot]
provider = "claude"
model = "claude-haiku-5-5"

[layers.agent]
provider = "claude"
model = "claude-opus-5-5"

[layers.text]
provider = "claude"
model = "claude-haiku-5-5"

[layers.vision]
provider = "claude"
model = "claude-opus-5-5"
"""


def test_check_accepts_an_anthropic_provider_in_every_llm_layer(config: Path) -> None:
    write(config, ANTHROPIC)
    result = CliRunner().invoke(cli.app, ["config", "check"])
    assert result.exit_code == 0, result.stderr
    shown = lines(result.stdout)
    assert shown["providers.claude.kind"] == '"anthropic"'
    assert shown["providers.claude.api_key"] == '"secret:provider=anthropic"'
    assert shown["layers.vision.provider"] == '"claude"'


def test_check_rejects_an_anthropic_provider_it_cannot_use(config: Path) -> None:
    """A voice needs `/audio/speech`, which the Messages API does not serve; and an
    `anthropic` provider is never nearer than `cloud`, nor without a key (D-118)."""
    write(config, ANTHROPIC + '\n[tts]\nprovider = "claude"\nmodel = "claude-haiku-5-5"\n')
    result = CliRunner().invoke(cli.app, ["config", "check"])
    assert result.exit_code == 1
    assert result.stderr.splitlines() == [
        f"{config}: tts.provider: 'claude' is an 'anthropic' provider; a voice needs an"
        + " 'openai' one, which serves /audio/speech"
    ]
    keyless = ANTHROPIC.replace('"cloud"\napi_key = "secret:provider=anthropic"', '"lan"')
    write(config, keyless)
    result = CliRunner().invoke(cli.app, ["config", "check"])
    assert result.exit_code == 1
    assert result.stderr.splitlines() == [
        f"{config}: providers.claude.trust: an 'anthropic' provider is 'cloud', not 'lan'",
        f"{config}: providers.claude.api_key: an 'anthropic' provider needs one",
    ]


UNITS = """
[providers.agent]
kind = "openai"
base_url = "http://127.0.0.1:8081/v1"
trust = "local"
unit = "agent"

[layers.agent]
provider = "agent"
model = "qwen3-14b"
"""


def test_check_shows_the_unit_behind_a_provider(config: Path) -> None:
    write(config, UNITS)
    result = CliRunner().invoke(cli.app, ["config", "check"])
    assert result.exit_code == 0
    assert lines(result.stdout)["providers.agent.unit"] == '"orfeo-llm@agent"'


def test_check_rejects_a_bad_unit(config: Path) -> None:
    write(
        config,
        UNITS.replace('unit = "agent"', 'unit = "agent.service"')
        + """
[providers.homelab]
kind = "ollama"
base_url = "http://10.0.0.5:11434"
trust = "lan"
unit = "home"

[providers.twin]
kind = "openai"
base_url = "http://127.0.0.1:8082/v1"
trust = "local"
unit = "same"

[providers.triplet]
kind = "openai"
base_url = "http://127.0.0.1:8083/v1"
trust = "local"
unit = "same"
""",
    )
    result = CliRunner().invoke(cli.app, ["config", "check"])
    assert result.exit_code == 1
    assert result.stderr.splitlines() == [
        f"{config}: providers.agent.unit: 'agent.service' is not a unit name: up to 32"
        + " lower-case letters, digits, '-' and '_', starting with a letter",
        f"{config}: providers.homelab.unit: only an 'openai' provider (llama-server) runs in"
        + " a unit",
        f"{config}: providers.homelab.unit: a unit runs on this machine, so trust must be"
        + " 'local'",
        f"{config}: providers: unit 'same' is declared by more than one provider: triplet,"
        + " twin",
    ]


def test_check_lists_every_badly_written_fallback(config: Path) -> None:
    write(
        config,
        CHAIN.replace(
            '"ollama:qwen3:4b"]', '"homelab", ":m", "ollama:gemma4", "homelab:qwen3:14b"]'
        ),
    )
    result = CliRunner().invoke(cli.app, ["config", "check"])
    assert result.exit_code == 1
    assert result.stderr.splitlines() == [
        f"{config}: layers.slot.fallback: 'homelab:' is not 'provider:model'",
        f"{config}: layers.slot.fallback: ':m' is not 'provider:model'",
        f"{config}: layers.slot.fallback: 'ollama:gemma4' is the layer's own provider and model",
        f"{config}: layers.slot.fallback: 'homelab:qwen3:14b' is listed twice",
    ]


def test_check_shows_the_profile_in_state(config: Path, state: Path) -> None:
    write(config, GAMING)
    write(state, 'profile = "gaming"\nwake_word = false\n')
    result = CliRunner().invoke(cli.app, ["config", "check"])
    assert result.exit_code == 0
    shown = lines(result.stdout)
    assert shown["profile"] == "gaming"
    assert (shown["stt.device"], shown["earcons"]) == ('"cpu"', "false")
    assert shown["wake_word.enabled"] == "false"
    assert shown["dictation.paste_classes"] == '["kitty"]'
    assert '"beeper"' in shown["dictation.chat.classes"]
    assert '"slack"' in shown["dictation.chat.classes"]


def test_check_shows_the_voice_and_sounds_switches_in_state(config: Path, state: Path) -> None:
    write(config, GAMING)
    write(state, 'profile = "gaming"\ntts = true\nearcons = true\n')
    result = CliRunner().invoke(cli.app, ["config", "check"])
    assert result.exit_code == 0
    shown = lines(result.stdout)
    assert (shown["tts.enabled"], shown["earcons"]) == ("true", "true")


def test_check_shows_a_named_profile_without_the_state(config: Path, state: Path) -> None:
    write(config, GAMING)
    write(state, "wake_word = true\n")
    result = CliRunner().invoke(cli.app, ["config", "check", "--profile", "gaming"])
    assert result.exit_code == 0
    shown = lines(result.stdout)
    assert (shown["profile"], shown["wake_word.enabled"]) == ("gaming", "false")


def test_check_lists_every_problem_and_fails(config: Path) -> None:
    write(config, "earcons = 1\n[stt]\ndevice = 'tpu'\n")
    result = CliRunner().invoke(cli.app, ["config", "check"])
    assert result.exit_code == 1
    assert result.stdout == ""
    assert result.stderr.splitlines() == [
        f"{config}: stt.device: Input should be 'cuda' or 'cpu'",
        f"{config}: earcons: Input should be a valid boolean",
    ]


def test_check_shows_the_auto_rule_each_profile_has(config: Path) -> None:
    write(
        config,
        '[auto_profile]\nprofile = "gaming"\nclasses = ["steam_app_*", "CS2"]\n\n'
        + "[profiles.gaming]\n[profiles.work.auto_profile]\nclasses = []\n",
    )
    default = lines(CliRunner().invoke(cli.app, ["config", "check"]).stdout)
    work = lines(CliRunner().invoke(cli.app, ["config", "check", "--profile", "work"]).stdout)
    assert default["auto_profile.profile"] == '"gaming"'
    assert default["auto_profile.classes"] == '["steam_app_*", "cs2"]'
    assert work["auto_profile"] == "off (no classes)"


def test_check_lists_every_problem_of_the_auto_rule(config: Path) -> None:
    write(
        config,
        '[auto_profile]\nprofile = "gamer"\nclasses = ["cs2"]\n\n'
        + '[profiles.work.auto_profile]\nprofile = "gaming"\nclasses = [""]\n'
        + "[profiles.night.auto_profile]\nclasses = 3\n",
    )
    result = CliRunner().invoke(cli.app, ["config", "check"])
    assert result.exit_code == 1
    assert result.stderr.splitlines() == [
        f"{config}: profiles.night.auto_profile.classes: Input should be a valid list",
    ]
    write(
        config,
        '[auto_profile]\nprofile = "gamer"\nclasses = ["cs2"]\n\n'
        + '[profiles.work.auto_profile]\nprofile = "gaming"\nclasses = [""]\n',
    )
    result = CliRunner().invoke(cli.app, ["config", "check"])
    assert result.exit_code == 1
    assert result.stderr.splitlines() == [
        f"{config}: auto_profile.profile: no profile 'gamer' (known: default, work)",
        f"{config}: profiles.work.auto_profile.classes: a window class must not be empty",
    ]


def test_check_shows_where_a_search_goes_and_each_site(config: Path) -> None:
    default = lines(CliRunner().invoke(cli.app, ["config", "check"]).stdout)
    assert default["web.search_url"] == '"https://www.google.com/search?q={q}"'
    write(
        config,
        '[web]\nsearch_url = "https://duckduckgo.com/?q={q}"\n'
        + '[web.sites]\nGitHub = "https://github.com"\n',
    )
    shown = lines(CliRunner().invoke(cli.app, ["config", "check"]).stdout)
    assert shown["web.search_url"] == '"https://duckduckgo.com/?q={q}"'
    assert shown['web.sites."github"'] == '"https://github.com"'


def test_check_shows_where_a_lookup_goes_or_that_none_is_made(config: Path) -> None:
    default = lines(CliRunner().invoke(cli.app, ["config", "check"]).stdout)
    assert default["search"] == "off (no [search]: nothing is looked up)"
    write(config, '[search]\nresults = 3\nlocales = { es = "es-CO" }\n')
    shown = lines(CliRunner().invoke(cli.app, ["config", "check"]).stdout)
    assert shown["search.kind"] == '"searxng"'
    assert shown["search.base_url"] == '"http://127.0.0.1:8888"'
    assert shown["search.trust"] == '"local"'
    assert shown["search.timeout_seconds"] == "5.0"
    assert shown["search.results"] == "3"
    assert shown["search.locales.es"] == '"es-CO"'
    assert "search.locales.en" not in shown


def test_check_lists_every_search_problem(config: Path) -> None:
    write(config, '[search]\nbase_url = "http://10.0.0.5:8888"\ntrust = "cloud"\n')
    result = CliRunner().invoke(cli.app, ["config", "check"])
    assert result.exit_code == 1
    assert result.stderr.splitlines() == [
        f"{config}: search.trust: cloud, but privacy.max_trust.search is local"
    ]


def test_check_shows_each_scene_built_in_or_written(config: Path) -> None:
    default = lines(CliRunner().invoke(cli.app, ["config", "check"]).stdout)
    assert default["scenes.gaming.profile"] == "none (keeps the one in force)"
    assert default["scenes.gaming.steps"] == '["dnd_on"]'
    assert default["scenes.work.profile"] == '"default"'
    write(
        config,
        "[profiles.gaming]\nearcons = false\n"
        + '[scenes.movie]\nprofile = "gaming"\nphrases = ["cine"]\n'
        + 'steps = ["dnd_on", { intent = "workspace_go", slots = { ws = 3 } }]\n',
    )
    shown = lines(CliRunner().invoke(cli.app, ["config", "check"]).stdout)
    assert shown["scenes.gaming.profile"] == '"gaming"'
    assert shown["scenes.movie.profile"] == '"gaming"'
    assert shown["scenes.movie.steps"] == '["dnd_on", "workspace_go(ws=3)"]'
    assert shown["scenes.movie.phrases"] == '["cine"]'


def test_check_finds_a_scene_step_the_built_in_catalog_cannot_run(config: Path) -> None:
    write(
        config,
        '[scenes.movie]\nsteps = ["lock", "help", { intent = "workspace_go", slots = { n = 3 } },'
        + ' "plugin_thing"]\n',
    )
    result = CliRunner().invoke(cli.app, ["config", "check"])
    assert result.exit_code == 1
    assert result.stderr.splitlines() == [
        "scenes.movie.steps: help: a scene runs no meta intent",
        "scenes.movie.steps: workspace_go(n=3): workspace_go has no slot n",
    ]


def test_check_shows_each_browser_and_the_keys_it_presses_instead(config: Path) -> None:
    default = lines(CliRunner().invoke(cli.app, ["config", "check"]).stdout)
    assert default['browsers."zen".engine'] == '"gecko"'
    assert default['browsers."google-chrome".engine'] == '"chromium"'
    assert not any(".keys." in key for key in default)
    write(
        config,
        '[browsers]\nzen = { engine = "gecko", keys = { tab_go = "ctrl", tab_reopen = "'
        + 'shift+CTRL+t" } }\n',
    )
    shown = lines(CliRunner().invoke(cli.app, ["config", "check"]).stdout)
    assert shown['browsers."zen".keys.tab_go'] == '"CTRL"'
    assert shown['browsers."zen".keys.tab_reopen'] == '"CTRL+SHIFT+t"'


def test_check_lists_every_browsers_problem(config: Path) -> None:
    write(config, '[browsers]\nzen = { engine = "gecko", keys = { tab_go = "ALT+1" } }\n')
    result = CliRunner().invoke(cli.app, ["config", "check"])
    assert result.exit_code == 1
    assert result.stderr.splitlines() == [
        f"{config}: browsers.zen.keys.tab_go: '1' is not a modifier (CTRL, SHIFT, ALT, SUPER)"
    ]


def test_check_lists_every_web_problem(config: Path) -> None:
    write(
        config,
        '[web]\nsearch_url = "http://example.com/"\n[web.sites]\nhome = "http://router"\n',
    )
    result = CliRunner().invoke(cli.app, ["config", "check"])
    assert result.exit_code == 1
    assert result.stderr.splitlines() == [
        f"{config}: web.search_url: 'http://example.com/' must be an https:// URL",
        f"{config}: web.search_url: must hold {{q}} exactly once, where the query goes"
        + " (it holds it 0 times)",
        f"{config}: web.sites: 'home': 'http://router' must be an https:// URL",
    ]


def test_check_fails_on_an_unknown_profile_or_a_broken_state(config: Path, state: Path) -> None:
    write(config, GAMING)
    unknown = CliRunner().invoke(cli.app, ["config", "check", "--profile", "heavy"])
    assert unknown.exit_code == 1
    assert "profile 'heavy' is not in the config" in unknown.stderr
    write(state, "profile = \n")
    broken = CliRunner().invoke(cli.app, ["config", "check"])
    assert broken.exit_code == 1
    assert lines(broken.stdout)["profile"] == "default"
    assert f"ignoring {state}: " in broken.stderr


# --- orfeo daemon and orfeo transcribe --------------------------------------------------


class Launch:
    """What `orfeo daemon` would have started with, captured instead of serving."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.speech: list[tuple[Device, frozenset[str], frozenset[str]]] = []
        self.microphones: list[str | None] = []
        self.sounds: list[object] = []
        self.overrides: list[object] = []
        self.settings: list[LiveSettings] = []

        def factory(
            device: Device,
            paste_classes: frozenset[str],
            chat_classes: frozenset[str],
            microphone: str | None,
        ) -> SpeechFactory:
            self.speech.append((device, paste_classes, chat_classes))
            self.microphones.append(microphone)
            return lambda: pytest.fail("speech loaded")

        async def run(
            *args: object, settings: LiveSettings, overrides: Overrides, **_: object
        ) -> None:
            self.sounds.append(args[3])
            self.settings.append(settings)
            self.overrides.append(overrides)

        monkeypatch.setattr(cli, "speech_factory", factory)
        monkeypatch.setattr(cli, "run_daemon", run)

    def invoke(self, *flags: str) -> int:
        return CliRunner().invoke(cli.app, ["daemon", *flags]).exit_code


def test_daemon_without_a_config_runs_as_before(monkeypatch: pytest.MonkeyPatch) -> None:
    launch = Launch(monkeypatch)
    assert launch.invoke() == 0
    assert launch.speech == [(Device.CUDA, PASTE_CLASSES, CHAT_CLASSES)]
    assert launch.microphones == [None]
    assert isinstance(launch.sounds[0], PwPlay)


def test_daemon_takes_its_settings_from_the_active_profile(
    monkeypatch: pytest.MonkeyPatch, config: Path, state: Path
) -> None:
    write(config, GAMING)
    write(state, 'profile = "gaming"\n')
    launch = Launch(monkeypatch)
    assert launch.invoke() == 0
    assert launch.speech == [(Device.CPU, frozenset({"kitty"}), CHAT_CLASSES | {"beeper"})]
    assert isinstance(launch.sounds[0], PwPlay)
    assert launch.overrides == [Overrides()]
    (settings,) = launch.settings
    assert (settings.effective.profile, settings.effective.settings.earcons) == ("gaming", False)


def test_daemon_records_from_the_source_the_config_names(
    monkeypatch: pytest.MonkeyPatch, config: Path
) -> None:
    write(config, '[audio]\nsource = "orfeo.echo-cancel"\n')
    launch = Launch(monkeypatch)
    assert launch.invoke() == 0
    assert launch.microphones == ["orfeo.echo-cancel"]


def test_daemon_flags_override_the_config(
    monkeypatch: pytest.MonkeyPatch, config: Path, state: Path
) -> None:
    write(config, GAMING)
    write(state, 'profile = "gaming"\n')
    launch = Launch(monkeypatch)
    assert launch.invoke("--device", "cuda", "--sounds") == 0
    assert launch.speech == [(Device.CUDA, frozenset({"kitty"}), CHAT_CLASSES | {"beeper"})]
    assert isinstance(launch.sounds[0], PwPlay)
    assert launch.overrides == [Overrides(earcons=True, device=Device.CUDA)]


def test_daemon_without_sounds_builds_no_player(monkeypatch: pytest.MonkeyPatch) -> None:
    launch = Launch(monkeypatch)
    assert launch.invoke("--no-audio", "--no-sounds") == 0
    assert launch.sounds == [None]
    assert launch.overrides == [Overrides(earcons=False)]


def test_daemon_refuses_a_bad_config(monkeypatch: pytest.MonkeyPatch, config: Path) -> None:
    write(config, "earcons = 1\n")
    launch = Launch(monkeypatch)
    result = CliRunner().invoke(cli.app, ["daemon"])
    assert result.exit_code == 1
    assert f"{config}: earcons: Input should be a valid boolean" in result.stderr
    assert launch.sounds == []


def test_daemon_starts_on_a_broken_state(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, state: Path
) -> None:
    write(state, "profile = \n")
    launch = Launch(monkeypatch)
    assert launch.invoke("--no-audio") == 0
    assert launch.speech == []
    assert any(f"ignoring {state}" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize(
    ("flags", "device"), [([], Device.CPU), (["--device", "cuda"], Device.CUDA)]
)
def test_transcribe_runs_where_the_config_says(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, config: Path, flags: list[str], device: Device
) -> None:
    write(config, '[stt]\ndevice = "cpu"\n')
    clip = tmp_path / "clip.wav"
    with wave.open(str(clip), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16_000)
        wav.writeframes(bytes(3200))
    asked: list[Device] = []

    def models(device: Device) -> SpeechModels:
        asked.append(device)
        return build_speech_models(device)

    monkeypatch.setattr(cli, "build_speech_models", models)
    result = CliRunner().invoke(cli.app, ["transcribe", str(clip), *flags])
    assert result.exit_code == 1
    assert "orfeo models pull" in result.stderr
    assert asked == [device]


def wake_on(model: str) -> str:
    return f'[wake_word]\nenabled = true\nmodel = "{model}"\n'


def pulled_features() -> None:
    store = build_model_store()
    directory = store.directory(OPENWAKEWORD_FEATURES)
    directory.mkdir(parents=True)
    for name in OPENWAKEWORD_FEATURES.files:
        _ = (directory / name).write_bytes(b"onnx")


@pytest.mark.parametrize(
    ("model", "said"),
    [
        ("hey_alexa", "no stock wake word 'hey_alexa'"),
        ("/nowhere/orfeo.onnx", "no wake word model at /nowhere/orfeo.onnx"),
        ("hey_jarvis", "run `orfeo models pull openwakeword-features wakeword-hey-jarvis`"),
    ],
)
def test_check_fails_on_a_wake_model_it_cannot_load(config: Path, model: str, said: str) -> None:
    write(config, wake_on(model))
    result = CliRunner().invoke(cli.app, ["config", "check"])
    assert result.exit_code == 1
    assert said in result.stderr


def test_check_accepts_a_trained_wake_model_by_path(config: Path, tmp_path: Path) -> None:
    pulled_features()
    trained = tmp_path / "orfeo.onnx"
    _ = trained.write_bytes(b"onnx")
    write(config, wake_on(str(trained)))
    result = CliRunner().invoke(cli.app, ["config", "check"])
    assert (result.exit_code, result.stderr) == (0, "")


def test_check_ignores_the_wake_model_while_the_wake_word_is_off(config: Path) -> None:
    write(config, '[wake_word]\nmodel = "hey_alexa"\n')
    assert CliRunner().invoke(cli.app, ["config", "check"]).exit_code == 0


def test_check_shows_the_notes_vault_or_that_nothing_is_noted(config: Path) -> None:
    default = lines(CliRunner().invoke(cli.app, ["config", "check"]).stdout)
    assert default["notes"] == "off (no [notes] vault: nothing is noted)"
    write(config, '[notes]\nvault = "/v"\nsearch = ["notes", "concepts"]\n')
    shown = lines(CliRunner().invoke(cli.app, ["config", "check"]).stdout)
    assert shown["notes.vault"] == '"/v"'
    assert shown["notes.folder"] == '"notes/inbox"'
    assert shown["notes.search"] == '["notes", "concepts"]'
    assert shown["notes.tags"] == '["voice"]'
    assert "notes" not in shown


def test_check_lists_every_notes_problem(config: Path) -> None:
    write(config, '[notes]\nvault = ""\nfolder = "."\nsearch = []\n')
    result = CliRunner().invoke(cli.app, ["config", "check"])
    assert result.exit_code == 1
    assert result.stderr.splitlines() == [
        f"{config}: notes.vault: must not be empty",
        f"{config}: notes.folder: must be a folder inside the vault, not its root",
        f"{config}: notes.search: must name at least one folder",
    ]
