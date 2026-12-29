"""The shipped manifests are part of the product: they must always load and match.

Apps and windows come from fakes, so nothing here depends on what this machine has
installed or open.
"""

from pathlib import Path

import pytest
from hassil.parse_expression import parse_sentence
from hassil.sample import sample_sentence
from typer.testing import CliRunner

from orfeo.adapters.agents.herdr import VOICE_PROMPT
from orfeo.adapters.config.toml_files import TomlConfig
from orfeo.adapters.manifests.yaml_directory import YamlManifestDirectory
from orfeo.application.browser import browser_handlers
from orfeo.application.cheatsheet import cheat_sheet, said_as
from orfeo.application.config import ProfileNames
from orfeo.application.interpret import Alternatives, Interpretation, interpret
from orfeo.application.llm_matcher import build_offer, offered
from orfeo.application.ports import Failure, IntentMatcher
from orfeo.domain.agent import never_a_tool
from orfeo.domain.apps import App
from orfeo.domain.catalog import Layer, Match
from orfeo.domain.clipboard import CopiedText
from orfeo.domain.config import Config, profile_phrases
from orfeo.domain.intent import Command, Handler, MetaKind, Risk, ask_text
from orfeo.domain.items import Role
from orfeo.domain.language import Language
from orfeo.domain.media import NowPlaying, PlayerStatus
from orfeo.domain.outputs import Output
from orfeo.domain.playing import resumes_player
from orfeo.domain.projects import Project, SessionSettings
from orfeo.domain.scenes import Scene, SceneStep
from orfeo.domain.system import Process, ProcessSample, SystemStatus, Usage
from orfeo.domain.web import Web
from orfeo.entrypoints import cli
from orfeo.entrypoints.bootstrap import build_builtins, build_catalog, build_matcher
from tests.fakes import (
    FIREFOX,
    KITTY,
    NAUTILUS,
    FixedApps,
    FixedBrowser,
    FixedClipboard,
    FixedOutputs,
    FixedPlayers,
    FixedProcesses,
    FixedSystem,
    FixedValues,
    FixedWindows,
    open_windows,
    returning,
)

YOUTUBE = App(desktop_id="youtube.desktop", name="YouTube")
APPS = FixedApps(
    FIREFOX,
    KITTY,
    NAUTILUS,
    YOUTUBE,
    phrases={
        "firefox": FIREFOX.desktop_id,
        "kitty": KITTY.desktop_id,
        "files": NAUTILUS.desktop_id,
        "nautilus": NAUTILUS.desktop_id,
        "youtube": YOUTUBE.desktop_id,
    },
)
# Built at import, before any fixture hides the user's config.toml: never read it.
NO_CONFIG = ProfileNames(TomlConfig(Path("/nonexistent/orfeo/config.toml")))
PLAYING = FixedPlayers([NowPlaying("spotify", PlayerStatus.PLAYING, "La Tóxica", "Farruko")])
OUTPUTS = FixedOutputs(
    [Output(53, "E2x2 Analog Surround 2.1", default=True), Output(55, "HDMI [Odyssey G80SD]")]
)
OUTPUT_NAMES = FixedValues({"altavoces": "E2x2", "speakers": "E2x2", "monitor": "Odyssey"})
WEB = Config(
    web=Web(
        sites={
            "github": "https://github.com",
            "YouTube": "https://www.youtube.com",
            "hacker news": "https://news.ycombinator.com",
        }
    )
)
GB = 1 << 30
MACHINE = FixedSystem(SystemStatus(12.0, Usage(GB, 4 * GB), 3700.0))
PROCESSES = FixedProcesses(
    ProcessSample(
        [Process(1, "firefox", 0, GB), Process(2, "kitty", 0, 2 * GB)],
        [Process(1, "firefox", 30, GB), Process(2, "kitty", 10, 2 * GB)],
        seconds=1.0,
        cpus=1,
        ticks_per_second=100,
    )
)
BUILTINS = build_builtins(
    APPS,
    FixedWindows(open_windows("kitty", "org.gnome.Nautilus")),
    NO_CONFIG,
    players=PLAYING,
    outputs=OUTPUTS,
    output_names=OUTPUT_NAMES,
    clipboard=FixedClipboard(CopiedText("hola\nmundo")),
    config=lambda: WEB,
    browser=FixedBrowser(None),
    system=MACHINE,
    processes=PROCESSES,
)
CATALOG = build_catalog(builtins=BUILTINS)
MATCHER = build_matcher(CATALOG, BUILTINS)
FOCUS_KITTY = ("hyprctl", "dispatch", 'hl.dsp.focus({ window = "address:0x1" })')
LAUNCH_FIREFOX = ("gtk-launch", "firefox.desktop")
FULLSCREEN = ("hyprctl", "dispatch", 'hl.dsp.window.fullscreen({ mode = "fullscreen" })')
NEXT_WORKSPACE = ("hyprctl", "dispatch", 'hl.dsp.focus({ workspace = "e+1" })')
PREV_WORKSPACE = ("hyprctl", "dispatch", 'hl.dsp.focus({ workspace = "e-1" })')
CLOSE = ("hyprctl", "dispatch", "hl.dsp.window.close()")
FLOAT = ("hyprctl", "dispatch", 'hl.dsp.window.float({ action = "toggle" })')
SPECIAL = ("hyprctl", "dispatch", "hl.dsp.workspace.toggle_special()")
PIN = ("hyprctl", "dispatch", "hl.dsp.window.pin()")


SET_SPEAKERS = ("wpctl", "set-default", "53")
SET_HDMI = ("wpctl", "set-default", "55")


def dms(*call: str) -> tuple[str, ...]:
    return ("dms", "ipc", "call", *call)


def resize(delta: str) -> tuple[str, ...]:
    return ("hyprctl", "dispatch", f"hl.dsp.window.resize({{ {delta}, relative = true }})")


DND_ON = dms("notifications", "enableDoNotDisturbIndefinitely")
DND_OFF = dms("notifications", "disableDoNotDisturb")
OVERVIEW = dms("hypr", "toggleOverview")
CLIPBOARD = dms("clipboard", "toggle")
WIDER = resize("x = 100, y = 0")
NARROWER = resize("x = -100, y = 0")
TALLER = resize("x = 0, y = 100")
SHORTER = resize("x = 0, y = -100")
GROUP_NEXT = ("hyprctl", "dispatch", "hl.dsp.group.next()")
GROUP_PREV = ("hyprctl", "dispatch", "hl.dsp.group.prev()")


def focus_dir(d: str) -> tuple[str, ...]:
    return ("hyprctl", "dispatch", f'hl.dsp.focus({{ direction = "{d}" }})')


def move_dir(d: str) -> tuple[str, ...]:
    return ("hyprctl", "dispatch", f'hl.dsp.window.move({{ direction = "{d}" }})')


def move_monitor(d: str) -> tuple[str, ...]:
    return ("hyprctl", "dispatch", f'hl.dsp.window.move({{ monitor = "{d}" }})')


def test_every_builtin_manifest_loads() -> None:
    assert len(CATALOG) > 0


QUESTIONS = [
    "¿cuál es la capital de Australia?",
    "Orfeo, ¿cuánto es el 15 % de 80?",
    "what's the capital of Australia?",
    "what's 15% of 80",
    "qué hora es",
    "how many ounces are in a pound",
]


@pytest.mark.parametrize("text", QUESTIONS)
def test_no_template_takes_a_question(text: str) -> None:
    """Questions reach ask_general only through the slot LLM (D-070)."""
    assert interpret(text, MATCHER) is None


def test_ask_general_is_shown_by_examples_and_offered_to_the_slot_llm() -> None:
    ask = CATALOG.get("ask_general")
    assert ask.templates == {}
    assert all(ask.examples[language] for language in Language)
    assert ask in offered(CATALOG)
    assert "ask_general" in build_offer(CATALOG, BUILTINS.value_sources).system
    english = {entry.intent_id: entry.phrases for entry in cheat_sheet(CATALOG, Language.EN)}
    assert english["ask_general"][0] == "what's the capital of Australia?"


@pytest.mark.parametrize(
    ("text", "argv"),
    [
        ("ve al escritorio 2", ("hyprctl", "dispatch", "hl.dsp.focus({ workspace = 2 })")),
        (
            "send the window to workspace 4",
            ("hyprctl", "dispatch", "hl.dsp.window.move({ workspace = 4 })"),
        ),
        (
            "pon el volumen al cincuenta por ciento",
            ("wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "50%"),
        ),
        ("pausa la música", ("playerctl", "pause")),
        ("mute", ("wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle")),
        ("sube el volumen", ("wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", "5%+")),
        (
            "bájale un poco el volumen",
            ("wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", "5%-"),
        ),
        ("turn the volume up", ("wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", "5%+")),
        ("volume down", ("wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", "5%-")),
        ("pantalla completa", FULLSCREEN),
        ("quita pantalla completa", FULLSCREEN),
        ("exit fullscreen", FULLSCREEN),
        ("Cambia escritorio cuatro.", ("hyprctl", "dispatch", "hl.dsp.focus({ workspace = 4 })")),
        ("cambia de escritorio a dos", ("hyprctl", "dispatch", "hl.dsp.focus({ workspace = 2 })")),
        ("Switch to desktop four.", ("hyprctl", "dispatch", "hl.dsp.focus({ workspace = 4 })")),
        ("switch desktop 3", ("hyprctl", "dispatch", "hl.dsp.focus({ workspace = 3 })")),
        (
            "move this to desktop 5",
            ("hyprctl", "dispatch", "hl.dsp.window.move({ workspace = 5 })"),
        ),
        ("ve al siguiente escritorio", NEXT_WORKSPACE),
        ("next workspace", NEXT_WORKSPACE),
        ("next desktop", NEXT_WORKSPACE),
        ("go back to the previous desktop", PREV_WORKSPACE),
        ("vuelve al escritorio anterior", PREV_WORKSPACE),
        ("go back to the previous workspace", PREV_WORKSPACE),
        ("cierra la ventana", CLOSE),
        ("ciérrala", CLOSE),
        ("close this window", CLOSE),
        ("pon la ventana flotante", FLOAT),
        ("make this window float", FLOAT),
        ("muestra el scratchpad", SPECIAL),
        ("toggle the scratchpad", SPECIAL),
        ("fija esta ventana", PIN),
        ("pin this window", PIN),
        ("ve a la ventana de la izquierda", focus_dir("l")),
        ("enfoca la ventana de arriba", focus_dir("u")),
        ("foco abajo", focus_dir("d")),
        ("mueve el foco a la derecha", focus_dir("r")),
        ("focus the left window", focus_dir("l")),
        ("go to the window below", focus_dir("d")),
        ("move focus up", focus_dir("u")),
        ("mueve la ventana a la derecha", move_dir("r")),
        ("manda esto hacia abajo", move_dir("d")),
        ("move this window left", move_dir("l")),
        ("move the window to the right", move_dir("r")),
        ("move it up", move_dir("u")),
        ("mueve esto al monitor de la izquierda", move_monitor("l")),
        ("manda la ventana a la pantalla derecha", move_monitor("r")),
        ("move this to the left monitor", move_monitor("l")),
        ("send it to the screen on the right", move_monitor("r")),
        ("cambia la salida de audio", SET_HDMI),
        ("switch the audio output", SET_HDMI),
        ("pon el audio en los altavoces", SET_SPEAKERS),
        ("cambia la salida de audio al monitor", SET_HDMI),
        ("manda el sonido al monitor", SET_HDMI),
        ("switch the audio to the speakers", SET_SPEAKERS),
        ("play the sound through the monitor", SET_HDMI),
        ("use the speakers for audio", SET_SPEAKERS),
        ("pon el brillo al 40", dms("brightness", "set", "40", "")),
        ("brillo al setenta por ciento", dms("brightness", "set", "70", "")),
        ("set brightness to 40", dms("brightness", "set", "40", "")),
        ("brightness 25 percent", dms("brightness", "set", "25", "")),
        ("sube el brillo", dms("brightness", "increment", "10", "")),
        ("bájale un poco el brillo", dms("brightness", "decrement", "10", "")),
        ("brightness up", dms("brightness", "increment", "10", "")),
        ("turn the brightness down", dms("brightness", "decrement", "10", "")),
        ("activa no molestar", DND_ON),
        ("modo no molestar", DND_ON),
        ("turn on do not disturb", DND_ON),
        ("do not disturb", DND_ON),
        ("desactiva no molestar", DND_OFF),
        ("quita el modo no molestar", DND_OFF),
        ("turn off do not disturb", DND_OFF),
        ("do not disturb off", DND_OFF),
        ("no molestar durante 30 minutos", dms("notifications", "enableDoNotDisturbFor", "30")),
        ("no me molestes por veinte minutos", dms("notifications", "enableDoNotDisturbFor", "20")),
        ("do not disturb for 45 minutes", dms("notifications", "enableDoNotDisturbFor", "45")),
        ("don't disturb me for 10 minutes", dms("notifications", "enableDoNotDisturbFor", "10")),
        ("no molestar durante una hora", dms("notifications", "enableDoNotDisturbFor", "60")),
        ("activa no molestar por media hora", dms("notifications", "enableDoNotDisturbFor", "30")),
        ("do not disturb for an hour", dms("notifications", "enableDoNotDisturbFor", "60")),
        ("don't disturb me for two hours", dms("notifications", "enableDoNotDisturbFor", "120")),
        ("descarta la notificación", dms("notifications", "dismiss")),
        ("cierra la última notificación", dms("notifications", "dismiss")),
        ("dismiss the notification", dms("notifications", "dismiss")),
        ("close the last notification", dms("notifications", "dismiss")),
        ("borra todas las notificaciones", dms("notifications", "clearAll")),
        ("limpia las notificaciones", dms("notifications", "clearAll")),
        ("clear all notifications", dms("notifications", "clearAll")),
        ("clear the notifications", dms("notifications", "clearAll")),
        ("muestra la vista general", OVERVIEW),
        ("abre el overview", OVERVIEW),
        ("toggle the overview", OVERVIEW),
        ("show me all the windows", OVERVIEW),
        ("muestra el historial del portapapeles", CLIPBOARD),
        ("abre el portapapeles", CLIPBOARD),
        ("show the clipboard history", CLIPBOARD),
        ("open my clipboard", CLIPBOARD),
        ("hazla más ancha", WIDER),
        ("haz esta ventana más estrecha", NARROWER),
        ("ponla un poco más alta", TALLER),
        ("hazla un poco más baja", SHORTER),
        ("hazlo más ancho", WIDER),
        ("make it wider", WIDER),
        ("make this window a bit narrower", NARROWER),
        ("make the window taller", TALLER),
        ("make it a bit less tall", SHORTER),
        ("agrupa las ventanas", ("hyprctl", "dispatch", "hl.dsp.group.toggle()")),
        ("crea un grupo", ("hyprctl", "dispatch", "hl.dsp.group.toggle()")),
        ("group these windows", ("hyprctl", "dispatch", "hl.dsp.group.toggle()")),
        ("desagrupa esta ventana", ("hyprctl", "dispatch", "hl.dsp.group.toggle()")),
        ("ungroup this", ("hyprctl", "dispatch", "hl.dsp.group.toggle()")),
        ("toggle the group", ("hyprctl", "dispatch", "hl.dsp.group.toggle()")),
        ("siguiente ventana del grupo", GROUP_NEXT),
        ("pasa a la siguiente pestaña del grupo", GROUP_NEXT),
        ("next window in the group", GROUP_NEXT),
        ("next group tab", GROUP_NEXT),
        ("vuelve a la ventana anterior del grupo", GROUP_PREV),
        ("previous tab in the group", GROUP_PREV),
        ("go back to the previous window in the group", GROUP_PREV),
        ("siguiente canción", ("playerctl", "next")),
        ("salta esta canción", ("playerctl", "next")),
        ("skip this track", ("playerctl", "next")),
        ("pon la canción anterior", ("playerctl", "previous")),
        ("siguiente", ("playerctl", "next")),
        ("la siguiente", ("playerctl", "next")),
        ("next", ("playerctl", "next")),
        ("next one", ("playerctl", "next")),
        ("skip", ("playerctl", "next")),
        ("anterior", ("playerctl", "previous")),
        ("la anterior", ("playerctl", "previous")),
        ("previous", ("playerctl", "previous")),
        ("previous one", ("playerctl", "previous")),
        ("play", ("playerctl", "play")),
        ("dale play", ("playerctl", "play")),
        ("dale al play", ("playerctl", "play")),
        ("reanuda", ("playerctl", "play")),
        ("continúa", ("playerctl", "play")),
        ("quita la pausa", ("playerctl", "play")),
        ("reanuda la música", ("playerctl", "play")),
        ("continúa la canción", ("playerctl", "play")),
        ("pon la música", ("playerctl", "play")),
        ("resume", ("playerctl", "play")),
        ("unpause the music", ("playerctl", "play")),
        ("play the song", ("playerctl", "play")),
        ("keep playing", ("playerctl", "play")),
        ("continue the playback", ("playerctl", "play")),
        ("pausa", ("playerctl", "pause")),
        ("pause", ("playerctl", "pause")),
        ("ponlo en pausa", ("playerctl", "pause")),
        ("pausa la canción", ("playerctl", "pause")),
        ("para la música", ("playerctl", "pause")),
        ("detén la reproducción", ("playerctl", "pause")),
        ("pause the music", ("playerctl", "pause")),
        ("stop the music", ("playerctl", "pause")),
        ("previous track", ("playerctl", "previous")),
        ("silencia el micro", ("wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", "toggle")),
        ("mute my mic", ("wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", "toggle")),
        ("haz una captura de pantalla", ("grimblast", "copysave", "output")),
        ("take a screenshot", ("grimblast", "copysave", "output")),
        ("bloquea la pantalla", ("loginctl", "lock-session")),
        ("lock the screen", ("loginctl", "lock-session")),
        ("abre firefox", LAUNCH_FIREFOX),
        ("abre el firefox", LAUNCH_FIREFOX),
        ("lanza firefox", LAUNCH_FIREFOX),
        ("open firefox", LAUNCH_FIREFOX),
        ("launch firefox", LAUNCH_FIREFOX),
        ("abre kitty", FOCUS_KITTY),
        ("open kitty", FOCUS_KITTY),
        ("abre una nueva ventana de kitty", ("gtk-launch", "kitty.desktop")),
        ("abre otra ventana de kitty", ("gtk-launch", "kitty.desktop")),
        ("abre kitty en una ventana nueva", ("gtk-launch", "kitty.desktop")),
        ("open a new kitty window", ("gtk-launch", "kitty.desktop")),
        ("open a new window of kitty", ("gtk-launch", "kitty.desktop")),
        ("ve a kitty", FOCUS_KITTY),
        ("cambia a kitty", FOCUS_KITTY),
        ("enfoca kitty", FOCUS_KITTY),
        ("switch to kitty", FOCUS_KITTY),
        ("focus kitty", FOCUS_KITTY),
        ("go to kitty", FOCUS_KITTY),
        (
            "cambia a nautilus",
            ("hyprctl", "dispatch", 'hl.dsp.focus({ window = "address:0x2" })'),
        ),
    ],
)
def test_builtin_phrases_resolve(text: str, argv: tuple[str, ...]) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert result.argv == argv


@pytest.mark.parametrize(
    ("text", "intent_id"),
    [
        ("silencia", "mute"),
        ("mute the sound", "mute"),
        ("silencia el micro", "mic_mute"),
        ("mute the mic", "mic_mute"),
        ("pausa", "pause"),
        ("pon la siguiente", "next"),
        ("workspace 3", "workspace_go"),
        ("go to workspace 3", "workspace_go"),
        ("ve a 3", "workspace_go"),
        ("go to 3", "workspace_go"),
        ("cambia al escritorio 2", "workspace_go"),
        ("go to the next workspace", "workspace_next"),
        ("siguiente escritorio", "workspace_next"),
        ("maximiza la ventana", "fullscreen"),
        ("ventana flotante", "float"),
        ("cierra el scratchpad", "special_toggle"),
        ("abre el scratchpad", "special_toggle"),
        ("open the scratchpad", "special_toggle"),
        ("cierra esto", "window_close"),
        ("abre files", "app_open"),
        ("ve a firefox", "window_focus_app"),
        ("sube el volumen", "volume_step"),
        ("sube el brillo", "brightness_step"),
        ("pon el volumen al 40", "volume_set"),
        ("pon el brillo al 40", "brightness_set"),
        ("no molestar", "dnd_on"),
        ("no molestar durante 5 minutos", "dnd_for"),
        ("no molestar durante una hora", "dnd_for_hours"),
        ("make it float", "float"),
        ("make it wider", "window_resize"),
        ("siguiente ventana del grupo", "group_next"),
        ("cierra la notificación", "notification_dismiss"),
        ("cierra las notificaciones", "notification_clear"),
        ("haz una captura de pantalla", "screenshot"),
        ("take a screenshot", "screenshot"),
        ("corrige esto", "dictate_edit"),
        ("fix this", "dictate_edit"),
        ("explícame esto mejor", "ask_more"),
        ("explain this better", "ask_more"),
    ],
)
def test_near_phrases_resolve_to_their_own_intent(text: str, intent_id: str) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert result.match.intent.id == intent_id


@pytest.mark.parametrize(
    ("text", "reply"),
    [
        ("¿qué está sonando?", "Suena: La Tóxica — Farruko"),
        ("Orfeo, ¿qué suena ahora?", "Suena: La Tóxica — Farruko"),
        ("¿cómo se llama esta canción?", "Suena: La Tóxica — Farruko"),
        ("quién canta esto", "Suena: La Tóxica — Farruko"),
        ("what's playing right now", "Playing: La Tóxica — Farruko"),
        ("what song is this", "Playing: La Tóxica — Farruko"),
        ("what am I listening to", "Playing: La Tóxica — Farruko"),
        ("who's singing", "Playing: La Tóxica — Farruko"),
    ],
)
def test_now_playing_replies_without_argv(text: str, reply: str) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert (result.match.intent.id, result.argv, result.reply) == ("now_playing", None, reply)


@pytest.mark.parametrize(
    ("text", "reply"),
    [
        ("¿qué tengo copiado?", "Tienes copiado: «hola mundo»"),
        ("Orfeo, ¿qué hay en el portapapeles?", "Tienes copiado: «hola mundo»"),
        ("léeme el portapapeles", "Tienes copiado: «hola mundo»"),
        ("dime lo que copié", "Tienes copiado: «hola mundo»"),
        ("what's on my clipboard?", "On your clipboard: “hola mundo”"),
        ("what did I just copy", "On your clipboard: “hola mundo”"),
        ("read me my clipboard", "On your clipboard: “hola mundo”"),
        ("what do I have copied", "On your clipboard: “hola mundo”"),
    ],
)
def test_clipboard_read_replies_without_argv(text: str, reply: str) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert (result.match.intent.id, result.argv, result.reply) == ("clipboard_read", None, reply)


@pytest.mark.parametrize("text", ["muestra el portapapeles", "show my clipboard"])
def test_showing_the_clipboard_opens_the_panel_and_reads_nothing(text: str) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert result.match.intent.id == "clipboard_history"


def test_focusing_an_app_without_a_window_fails_without_argv() -> None:
    result = interpret("ve a firefox", MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert (result.argv, result.failure) == (None, Failure("Firefox is not running"))


@pytest.mark.parametrize(
    "text",
    [
        "atrás",
        "back",
        "cierra",
        "cierra firefox",
        "abre gimp",
        "abre algo raro",
        "open the pod bay doors",
        "ve a la tienda",
        "go to sleep",
        "group",
        "ungroup",
        "agrupa",
        "desagrupa",
        "ponlo más alto",
        "ponlo más bajo",
        "hazlo más alto",
        "hazlo un poco más bajo",
    ],
)
def test_bare_or_unknown_words_do_not_match(text: str) -> None:
    assert interpret(text, MATCHER, handlers=BUILTINS.handlers) is None


def test_play_and_pause_each_undo_the_other_and_nothing_toggles() -> None:
    """D-105: "play" while playing must not pause, so there is no play-pause intent."""
    play, pause = CATALOG.get("play"), CATALOG.get("pause")
    assert (play.risk, play.action, play.undo) == (
        "green",
        Command(("playerctl", "play")),
        Command(("playerctl", "pause")),
    )
    assert (pause.risk, pause.action, pause.undo) == (
        "green",
        Command(("playerctl", "pause")),
        Command(("playerctl", "play")),
    )
    assert "play_pause" not in CATALOG
    assert not [
        i.id for i in CATALOG if isinstance(i.action, Command) and "play-pause" in i.action.argv
    ]


def test_destructive_window_and_session_intents_are_yellow() -> None:
    assert CATALOG.get("window_close").risk == "yellow"
    assert CATALOG.get("lock").risk == "yellow"
    assert CATALOG.get("notification_clear").risk == "yellow"


def test_the_window_intents_act_on_this_window_and_the_relative_ones_do_not() -> None:
    """D-166: what acts on the focused window goes back to the one spoken over; what
    moves the focus or the workspace from where it is does not."""
    assert {i.id for i in CATALOG if i.this_window} == {
        "window_close",
        "float",
        "fullscreen",
        "window_pin",
        "window_resize",
        "window_move_dir",
        "window_move_ws",
        "window_move_monitor",
        "group_toggle",
        "group_next",
        "group_prev",
    }


def test_dms_is_only_ever_an_ipc_call() -> None:
    """dms is in the catalog only as `dms ipc call <target> <function> [args]` (D-076)."""
    commands = [
        command
        for intent in CATALOG
        for command in (intent.action, intent.undo)
        if isinstance(command, Command) and command.argv[0] == "dms"
    ]
    assert len(commands) > 0
    assert all(command.argv[1:3] == ("ipc", "call") for command in commands)


def test_app_intents_are_green_handlers() -> None:
    assert CATALOG.get("app_open").risk == "green"
    assert CATALOG.get("app_open_on").risk == "green"
    assert CATALOG.get("window_focus_app").risk == "green"


def on_workspace(ws: int) -> tuple[str, ...]:
    return ("hyprctl", "dispatch", f"hl.dsp.focus({{ workspace = {ws} }})")


@pytest.mark.parametrize(
    ("text", "argvs"),
    [
        ("abre firefox en el workspace 3", (on_workspace(3), LAUNCH_FIREFOX)),
        ("lanza firefox en el escritorio tres", (on_workspace(3), LAUNCH_FIREFOX)),
        ("Orfeo, ¿puedes abrir firefox en el workspace 2?", (on_workspace(2), LAUNCH_FIREFOX)),
        ("open firefox on workspace 3", (on_workspace(3), LAUNCH_FIREFOX)),
        ("launch firefox on desktop 10", (on_workspace(10), LAUNCH_FIREFOX)),
        ("abre kitty en el workspace 2", (FOCUS_KITTY,)),
        ("open kitty on workspace 2", (FOCUS_KITTY,)),
        (
            "abre una nueva ventana de kitty en el workspace 2",
            (on_workspace(2), ("gtk-launch", "kitty.desktop")),
        ),
        (
            "abre kitty en una nueva ventana en el workspace 2",
            (on_workspace(2), ("gtk-launch", "kitty.desktop")),
        ),
        (
            "open a new kitty window on workspace 4",
            (on_workspace(4), ("gtk-launch", "kitty.desktop")),
        ),
    ],
)
def test_app_open_on_switches_then_launches_or_focuses_a_running_app(
    text: str, argvs: tuple[tuple[str, ...], ...]
) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert result.match.intent.id == "app_open_on"
    assert (*result.before, result.argv) == argvs


@pytest.mark.parametrize("text", ["abre firefox en el workspace 11", "open firefox on workspace 0"])
def test_app_open_on_a_workspace_out_of_range_does_not_match(text: str) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert not (isinstance(result, Interpretation) and result.match.intent.id == "app_open_on")


def search(query: str) -> tuple[str, ...]:
    return ("xdg-open", f"https://www.google.com/search?q={query}")


@pytest.mark.parametrize(
    ("text", "argv"),
    [
        ("busca recetas de pasta", search("recetas+de+pasta")),
        ("búscame la canción de Shakira en google", search("la+canci%C3%B3n+de+Shakira")),
        ("hazme una búsqueda sobre agujeros negros", search("agujeros+negros")),
        ("buscame recetas", search("recetas")),
        ("haz una busqueda de gatos", search("gatos")),
        ("buscame la canción de Shakira", search("la+canci%C3%B3n+de+Shakira")),
        ("search for rust tutorials", search("rust+tutorials")),
    ],
)
def test_web_search_sends_what_was_said_to_the_search_engine(
    text: str, argv: tuple[str, ...]
) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert (result.match.intent.id, result.argv) == ("web_search", argv)


@pytest.mark.parametrize(
    ("text", "query", "language"),
    [
        ("busca en internet recetas de pasta", "recetas de pasta", "es"),
        ("busca en internet el tiempo en Bogotá", "el tiempo en Bogotá", "es"),
        ("mira en la web quién ganó el partido", "quién ganó el partido", "es"),
        ("averigua el horario del museo en internet", "el horario del museo", "es"),
        ("search the web for C++ templates", "C++ templates", "en"),
        ("look up who won the game last night", "who won the game last night", "en"),
        ("search rust tutorials online", "rust tutorials", "en"),
    ],
)
def test_a_question_to_look_up_on_the_web_is_ask_web(text: str, query: str, language: str) -> None:
    """D-127: "busca en internet …" / "look up …" answer from a search; "busca …" alone
    still opens the browser on the results."""
    found = MATCHER.match(text)
    assert isinstance(found, Match)
    assert (found.intent.id, found.slots, found.language) == ("ask_web", {"query": query}, language)


@pytest.mark.parametrize(
    "text",
    [
        "busca la web oficial de Hyperland y ábrela en el escritorio dos",
        "búscame el manual de Hyprland y ábrelo en el 2",
        "busca la documentación de Rust y abre el primer resultado",
        "busca en internet la web oficial de Hyprland y luego ábrela",
        "abre el enlace hyprland.org y ponlo en el escritorio 2",
        "search for the Hyprland website and open it on workspace 2",
        "look up the Hyprland docs and put them on workspace 2",
        "google the arch wiki then move it to workspace 3",
    ],
)
def test_free_text_that_adds_an_action_leaves_the_templates(text: str) -> None:
    """D-131: seen live, "busca …" took "… y ábrela en el escritorio dos" as part of
    the query, and the slot LLM, which plans both, was never asked."""
    assert MATCHER.match(text) is None


@pytest.mark.parametrize(
    ("text", "intent_id"),
    [
        ("busca recetas de arroz y frijoles", "web_search"),
        ("busca tom y jerry", "web_search"),
        ("busca la marea alta y baja", "web_search"),
        ("search for salt and pepper", "web_search"),
        ("search for copy and paste shortcuts", "web_search"),
        ("look up black and white movies", "ask_web"),
        ("recuérdame en 10 minutos sacar la ropa y ponla a secar", "remind"),
        ("remind me in 10 minutes to check the oven and turn it off", "remind"),
        ("traduce al inglés abre la puerta y ciérrala", "translate_type"),
        ("reescríbelo como una carta formal y cópialo", "dictate_edit"),
        ("lee la selección y ábrelo", "act"),
    ],
)
def test_free_text_with_a_conjunction_alone_keeps_its_template(text: str, intent_id: str) -> None:
    found = MATCHER.match(text)
    assert isinstance(found, Match)
    assert (found.intent.id, found.layer) == (intent_id, Layer.TEMPLATE)


@pytest.mark.parametrize(
    ("text", "language"),
    [
        ("busca lo seleccionado", "es"),
        ("búscame esto", "es"),
        ("busca lo que tengo seleccionado", "es"),
        ("search for what I selected", "en"),
        ("mira la pantalla y busca el error", "es"),
        ("mira la ventana y pon ese temporizador", "es"),
        ("lee lo seleccionado y búscalo", "es"),
        ("lee la selección y ábrelo", "es"),
        ("look at the screen and search for the error", "en"),
        ("look at the window and set that timer", "en"),
        ("read the selection and search for it", "en"),
        ("read what I selected and open it", "en"),
    ],
)
def test_a_request_that_must_look_first_is_a_plan_from_the_templates(
    text: str, language: str
) -> None:
    """D-124: a search for a pointer, or a trigger, starts a plan with no model asked."""
    found = MATCHER.match(text)
    assert isinstance(found, Match)
    assert (found.intent.id, found.layer, found.language) == ("act", Layer.TEMPLATE, language)


GITHUB = ("xdg-open", "https://github.com")
YOUTUBE_SITE = ("xdg-open", "https://www.youtube.com")


@pytest.mark.parametrize(
    ("text", "argv"),
    [
        ("abre github", GITHUB),
        ("ve a github", GITHUB),
        ("entra en hacker news", ("xdg-open", "https://news.ycombinator.com")),
        ("abre la página de youtube", YOUTUBE_SITE),
        ("abre youtube en el navegador", YOUTUBE_SITE),
        ("open github", GITHUB),
        ("go to github", GITHUB),
        ("open the youtube website", YOUTUBE_SITE),
        ("take me to the site youtube", YOUTUBE_SITE),
        ("open youtube in the browser", YOUTUBE_SITE),
    ],
)
def test_open_url_opens_a_configured_site(text: str, argv: tuple[str, ...]) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert (result.match.intent.id, result.argv) == ("open_url", argv)


@pytest.mark.parametrize(
    ("text", "slots"),
    [
        ("abre github en el escritorio 3", {"bare_site": "github", "workspace": 3}),
        ("open github on desktop five", {"bare_site": "github", "workspace": 5}),
        ("abre la página de youtube en el workspace 2", {"site": "youtube", "workspace": 2}),
        ("open the youtube website on workspace 2", {"site": "youtube", "workspace": 2}),
        ("abre la web de gitlab en el escritorio 4", {"name": "gitlab", "workspace": 4}),
        ("open the Crunchyroll website on desktop 5", {"name": "Crunchyroll", "workspace": 5}),
    ],
)
def test_a_site_said_with_a_workspace_is_open_url_on_it(
    text: str, slots: dict[str, str | int]
) -> None:
    """D-256: the workspace is never dropped, nor read as part of the site's name."""
    found = MATCHER.match(text)
    assert isinstance(found, Match)
    assert (found.intent.id, dict(found.slots)) == ("open_url", slots)


@pytest.mark.parametrize("text", ["abre youtube", "open youtube", "abre firefox", "open files"])
def test_an_app_keeps_its_name_from_a_site_said_alone(text: str) -> None:
    """D-083: "abre youtube" opens an installed YouTube app; the site needs "la página"."""
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert result.match.intent.id == "app_open"


@pytest.mark.parametrize("text", ["open the site reddit", "busca", "search for"])
def test_an_unknown_site_or_an_empty_search_is_no_match(text: str) -> None:
    assert interpret(text, MATCHER, handlers=BUILTINS.handlers) is None


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("abre la página de gitlab", "gitlab"),
        ("abre netflix en el navegador", "netflix"),
        ("open the Crunchyroll website", "Crunchyroll"),
    ],
)
def test_a_site_said_as_one_but_not_listed_is_open_url_by_name(text: str, name: str) -> None:
    """D-233: the handler looks it up; without `[search]` it fails, never guesses."""
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert (result.match.intent.id, dict(result.match.slots)) == ("open_url", {"name": name})


@pytest.mark.parametrize(
    ("text", "kind", "site"),
    [
        ("olvida mi perfil de Netflix", "profile", "Netflix"),
        ("Olvida mi cuenta de Google.", "account", "Google"),
        ("olvida la dirección de Amazon", "address", "Amazon"),
        ("olvídate de mi perfil en Disney Plus", "profile", "Disney Plus"),
        ("olvida qué cuenta uso en amazon.es", "account", "amazon.es"),
        ("forget my Netflix profile", "profile", "Netflix"),
        ("forget my profile on Netflix", "profile", "Netflix"),
        ("forget which address I use on Amazon", "address", "Amazon"),
    ],
)
def test_choice_forget_takes_the_kind_and_the_site(text: str, kind: str, site: str) -> None:
    """D-249: matched without a store, it says so and forgets nothing."""
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert result.match.intent.id == "choice_forget"
    assert dict(result.match.slots) == {"kind": kind, "site": site}
    assert isinstance(result.failure, Failure)


@pytest.mark.parametrize(
    ("text", "intent_id"),
    [("forget it", "cancel"), ("ya no me lo recuerdes", "todo_stop")],
)
def test_choice_forget_leaves_other_ways_to_forget_alone(text: str, intent_id: str) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert result.match.intent.id == intent_id


def test_choice_forget_is_green_and_no_plans_tool() -> None:
    """Its handler forgets as it resolves: red, it would before "confirmo" (D-249)."""
    intent = CATALOG.get("choice_forget")
    assert intent.risk is Risk.GREEN
    assert never_a_tool(intent) is not None


@pytest.mark.parametrize(
    ("text", "url"),
    [
        ("abre el enlace https://hyprland.org", "https://hyprland.org"),
        ("ve a la dirección hyprland.org", "https://hyprland.org"),
        (
            "sigue ese link https://wiki.hyprland.org/Configuring/",
            "https://wiki.hyprland.org/Configuring/",
        ),
        ("open the link https://hyprland.org/news?page=2", "https://hyprland.org/news?page=2"),
        ("go to the address wiki.hyprland.org", "https://wiki.hyprland.org"),
    ],
)
def test_open_link_opens_the_link_said_whole(text: str, url: str) -> None:
    """D-127: a link said in full opens as said; a bare host as https."""
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert (result.match.intent.id, result.argv) == ("open_link", ("xdg-open", url))


def test_open_link_refuses_any_other_scheme() -> None:
    result = interpret("abre el enlace file:///etc/passwd", MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert (result.match.intent.id, result.argv) == ("open_link", None)
    assert result.failure == Failure("'file:///etc/passwd' is not an http or https link")


def test_open_link_in_a_plan_opens_in_the_browser_the_plan_opened() -> None:
    """D-133: through the launcher app_open already runs, no new program."""
    link = interpret("abre el enlace https://hypr.land/", MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(link, Interpretation)
    after = BUILTINS.plan_handlers["orfeo.web:link"]
    assert after is BUILTINS.handlers["orfeo.web:link"]
    resolved = after.resolve_after(link.match, (LAUNCH_FIREFOX[1],))
    assert resolved == (*LAUNCH_FIREFOX, "https://hypr.land/")


@pytest.mark.parametrize(
    ("text", "url", "workspace"),
    [
        ("abre hyprland.org en el escritorio 2", "hyprland.org", 2),
        ("abre hyprland.org en el 3", "hyprland.org", 3),
        ("ábreme https://hypr.land/ en el workspace 4", "https://hypr.land/", 4),
        ("abre el enlace hyprland.org en el escritorio tres", "hyprland.org", 3),
        ("visita la dirección wiki.hyprland.org al escritorio 5", "wiki.hyprland.org", 5),
        ("open hyprland.org on workspace 2", "hyprland.org", 2),
        ("open the link https://hypr.land/ on desktop 5", "https://hypr.land/", 5),
        ("follow this link wiki.hyprland.org on 3", "wiki.hyprland.org", 3),
        ("visit the address hyprland.org/news in workspace seven", "hyprland.org/news", 7),
    ],
)
def test_a_link_said_with_a_workspace_is_open_link_on_it(
    text: str, url: str, workspace: int
) -> None:
    """D-135. "en el escritorio 2" holds no second action, so D-131 keeps the
    template."""
    found = MATCHER.match(text)
    assert isinstance(found, Match)
    assert (found.intent.id, found.slots) == ("open_link", {"url": url, "workspace": workspace})


@pytest.mark.parametrize(
    "text",
    ["abre firefox en el 3", "abre el navegador en el escritorio 2", "open kitty on desktop 2"],
)
def test_text_that_is_no_link_is_no_open_link_reading(text: str) -> None:
    """D-135: "abre {url} en el {workspace}" would read any app's name as a link and
    fail; the reading steps aside, for app_open_on's templates or the slot LLM."""
    found = MATCHER.match(text)
    assert not isinstance(found, Match) or found.intent.id != "open_link"


def test_a_link_on_a_workspace_opens_in_a_new_window_of_the_default_browser() -> None:
    zen = App(desktop_id="zen.desktop", name="Zen", wm_class="zen", program="/opt/zen/zen-bin")
    builtins = build_builtins(
        FixedApps(zen),
        FixedWindows(open_windows("kitty", "zen")),
        NO_CONFIG,
        config=lambda: WEB,
        browser=FixedBrowser(zen),
    )
    result = interpret("abre hyprland.org en el escritorio 2", MATCHER, handlers=builtins.handlers)
    assert isinstance(result, Interpretation)
    assert (result.before, result.argv, result.note) == (
        (("hyprctl", "dispatch", "hl.dsp.focus({ workspace = 2 })"),),
        ("/opt/zen/zen-bin", "--new-window", "https://hyprland.org"),
        None,
    )


def test_with_no_default_browser_a_link_on_a_workspace_opens_as_without_one_and_says_so() -> None:
    result = interpret("abre hyprland.org en el 3", MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert (result.before, result.argv) == ((), ("xdg-open", "https://hyprland.org"))
    assert result.note == (
        "the default browser cannot open a new window on workspace 3, "
        + "so the link opened in its open window"
    )


def test_web_intents_are_green_handlers_that_open_only_with_xdg_open() -> None:
    for intent_id in ("web_search", "open_url", "open_link"):
        intent = CATALOG.get(intent_id)
        assert (intent.risk, intent.undo) == ("green", None)
        assert isinstance(intent.action, Handler)


# --- browser tabs (D-089) ----------------------------------------------------------------

BROWSING = {
    **BUILTINS.handlers,
    **browser_handlers(lambda: WEB, FixedWindows(open_windows("kitty", "zen", "google-chrome"))),
}
"""kitty is focused; zen, a Gecko browser at 0x2, was focused before it."""


def in_zen(mods: str, key: str) -> tuple[tuple[str, ...], ...]:
    return tuple(
        (
            "hyprctl",
            "dispatch",
            f'hl.dsp.send_key_state({{ mods = "{mods}", key = "{key}", state = "{state}",'
            + ' window = "address:0x2" })',
        )
        for state in ("down", "up")
    )


@pytest.mark.parametrize(
    ("text", "intent_id", "argvs"),
    [
        ("siguiente pestaña", "tab_next", in_zen("CTRL", "Page_Down")),
        ("ve a la pestaña siguiente", "tab_next", in_zen("CTRL", "Page_Down")),
        ("next tab", "tab_next", in_zen("CTRL", "Page_Down")),
        ("switch to the next tab", "tab_next", in_zen("CTRL", "Page_Down")),
        ("pestaña anterior", "tab_prev", in_zen("CTRL", "Page_Up")),
        ("vuelve a la pestaña anterior", "tab_prev", in_zen("CTRL", "Page_Up")),
        ("previous tab", "tab_prev", in_zen("CTRL", "Page_Up")),
        ("go back to the previous tab", "tab_prev", in_zen("CTRL", "Page_Up")),
        ("ve a la pestaña 3", "tab_go", in_zen("ALT", "3")),
        ("pestaña número cinco", "tab_go", in_zen("ALT", "5")),
        ("ve a la tercera pestaña", "tab_go", in_zen("ALT", "3")),
        ("la última pestaña", "tab_go", in_zen("ALT", "9")),
        ("go to tab 2", "tab_go", in_zen("ALT", "2")),
        ("tab eight", "tab_go", in_zen("ALT", "8")),
        ("go to the first tab", "tab_go", in_zen("ALT", "1")),
        ("the last tab", "tab_go", in_zen("ALT", "9")),
        ("cierra la pestaña", "tab_close", in_zen("CTRL", "w")),
        ("Orfeo, cierra esta pestaña, por favor", "tab_close", in_zen("CTRL", "w")),
        ("close this tab", "tab_close", in_zen("CTRL", "w")),
        ("reabre la última pestaña cerrada", "tab_reopen", in_zen("CTRLSHIFT", "t")),
        ("vuelve a abrir la pestaña", "tab_reopen", in_zen("CTRLSHIFT", "t")),
        ("reopen the closed tab", "tab_reopen", in_zen("CTRLSHIFT", "t")),
        ("bring back the last closed tab", "tab_reopen", in_zen("CTRLSHIFT", "t")),
        ("abre una pestaña nueva", "tab_new", in_zen("CTRL", "t")),
        ("abre una pestaña", "tab_new", in_zen("CTRL", "t")),
        ("nueva pestaña", "tab_new", in_zen("CTRL", "t")),
        ("open a new tab", "tab_new", in_zen("CTRL", "t")),
        ("new tab", "tab_new", in_zen("CTRL", "t")),
        ("recarga la página", "page_reload", in_zen("", "F5")),
        ("refresca", "page_reload", in_zen("", "F5")),
        ("reload the page", "page_reload", in_zen("", "F5")),
        ("refresh", "page_reload", in_zen("", "F5")),
        ("vuelve atrás", "page_back", in_zen("ALT", "Left")),
        ("página anterior", "page_back", in_zen("ALT", "Left")),
        ("go back a page", "page_back", in_zen("ALT", "Left")),
        ("go back", "page_back", in_zen("ALT", "Left")),
        ("ve hacia adelante", "page_forward", in_zen("ALT", "Right")),
        ("página siguiente", "page_forward", in_zen("ALT", "Right")),
        ("go forward", "page_forward", in_zen("ALT", "Right")),
        ("next page", "page_forward", in_zen("ALT", "Right")),
    ],
)
def test_browser_intents_press_their_keys_in_the_last_browser(
    text: str, intent_id: str, argvs: tuple[tuple[str, ...], ...]
) -> None:
    result = interpret(text, MATCHER, handlers=BROWSING)
    assert isinstance(result, Interpretation)
    assert result.match.intent.id == intent_id
    assert (*result.before, result.argv) == argvs


@pytest.mark.parametrize(
    ("text", "intent_id"),
    [
        ("cierra la ventana", "window_close"),
        ("close the window", "window_close"),
        ("siguiente pestaña del grupo", "group_next"),
        ("next tab in the group", "group_next"),
        ("previous tab in the group", "group_prev"),
        ("siguiente canción", "next"),
        ("next song", "next"),
        ("last song", "prev"),
        ("adelante", "confirm"),
        ("abre firefox", "app_open"),
        ("go back to firefox", "window_focus_app"),
        ("go back to the previous workspace", "workspace_prev"),
    ],
)
def test_browser_phrases_leave_other_intents_alone(text: str, intent_id: str) -> None:
    result = interpret(text, MATCHER, handlers=BROWSING)
    assert isinstance(result, Interpretation)
    assert result.match.intent.id == intent_id


@pytest.mark.parametrize(
    ("text", "intent_id"),
    [
        ("siguiente", "next"),
        ("next", "next"),
        ("anterior", "prev"),
        ("previous", "prev"),
        ("ve a la siguiente pestaña", "tab_next"),
        ("pestaña siguiente", "tab_next"),
        ("pestaña anterior", "tab_prev"),
        ("next tab", "tab_next"),
        ("previous tab", "tab_prev"),
        ("siguiente escritorio", "workspace_next"),
        ("escritorio anterior", "workspace_prev"),
        ("next workspace", "workspace_next"),
        ("previous workspace", "workspace_prev"),
        ("página siguiente", "page_forward"),
        ("página anterior", "page_back"),
        ("next page", "page_forward"),
        ("previous page", "page_back"),
        ("siguiente ventana del grupo", "group_next"),
        ("stop", "cancel"),
        ("para el temporizador", "timer_cancel"),
        ("resume listening", "wake_word_on"),
        ("quita el silencio", "mute"),
    ],
)
def test_bare_track_words_leave_their_neighbours_alone(text: str, intent_id: str) -> None:
    """A bare "siguiente" / "next" is the track (D-105); with a noun it is that noun's."""
    result = interpret(text, MATCHER, handlers=BROWSING)
    assert isinstance(result, Interpretation)
    assert result.match.intent.id == intent_id


@pytest.mark.parametrize(
    "text",
    ["pestaña", "tab", "pestaña 9", "tab 0", "atrás", "back"],
)
def test_a_bare_word_or_a_tab_without_a_key_is_no_match(text: str) -> None:
    """The 9 key is the last tab in both engines, so tab numbers stop at 8."""
    assert interpret(text, MATCHER, handlers=BROWSING) is None


def test_tab_close_is_yellow_and_undone_by_reopening_the_tab() -> None:
    assert CATALOG.get("tab_close").risk == "yellow"
    assert CATALOG.get("tab_close").undo == Handler("orfeo.browser:tab_reopen")
    for intent_id in (
        "tab_next",
        "tab_prev",
        "tab_go",
        "tab_reopen",
        "tab_new",
        "page_reload",
        "page_back",
        "page_forward",
    ):
        intent = CATALOG.get(intent_id)
        assert (intent.risk, intent.undo, intent.action) == (
            "green",
            None,
            Handler(f"orfeo.browser:{intent_id}"),
        )


def test_without_a_browser_window_a_browser_intent_says_so() -> None:
    result = interpret("siguiente pestaña", MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert (result.argv, result.failure) == (None, Failure("no browser window is open"))


def test_cli_catalog_check_and_match(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "build_builtins", returning(BUILTINS))
    runner = CliRunner()
    assert runner.invoke(cli.app, ["catalog", "check"]).exit_code == 0
    matched = runner.invoke(cli.app, ["match", "workspace 3"])
    assert matched.exit_code == 0
    assert "workspace_go" in matched.output
    assert runner.invoke(cli.app, ["match", "haz café"]).exit_code == 2
    assert runner.invoke(cli.app, ["match", "abre algo raro"]).exit_code == 2


def test_cli_match_shows_a_handler_argv_or_why_it_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "build_builtins", returning(BUILTINS))
    runner = CliRunner()
    opened = runner.invoke(cli.app, ["match", "abre kitty"])
    assert (opened.exit_code, opened.stdout) == (
        0,
        "intent  app_open [green] (es)\nlayer   template\nslots   app=kitty.desktop\n"
        + f"argv    {list(FOCUS_KITTY)}\n",
    )
    launched = runner.invoke(cli.app, ["match", "open firefox on workspace 3"])
    assert launched.stdout.endswith(
        f"argv    {list(on_workspace(3))}\nargv    {list(LAUNCH_FIREFOX)}\n"
    )
    focused = runner.invoke(cli.app, ["match", "focus firefox"])
    assert focused.exit_code == 0
    assert focused.stdout.endswith("fails   Firefox is not running\n")


@pytest.mark.parametrize(
    ("text", "kind", "language"),
    [
        ("otra vez", MetaKind.REPEAT, "es"),
        ("¿Otra vez?", MetaKind.REPEAT, "es"),
        ("de nuevo", MetaKind.REPEAT, "es"),
        ("repite", MetaKind.REPEAT, "es"),
        ("repite eso", MetaKind.REPEAT, "es"),
        ("repítelo", MetaKind.REPEAT, "es"),
        ("hazlo otra vez", MetaKind.REPEAT, "es"),
        ("again", MetaKind.REPEAT, "en"),
        ("repeat that", MetaKind.REPEAT, "en"),
        ("do it again", MetaKind.REPEAT, "en"),
        ("eso no", MetaKind.MISROUTE, "es"),
        ("no era eso", MetaKind.MISROUTE, "es"),
        ("te equivocaste", MetaKind.MISROUTE, "es"),
        ("that's wrong", MetaKind.MISROUTE, "en"),
        ("wrong one", MetaKind.MISROUTE, "en"),
        ("not that", MetaKind.MISROUTE, "en"),
        ("¿qué puedo decir?", MetaKind.HELP, "es"),
        ("qué puedo decir", MetaKind.HELP, "es"),
        ("que puedo decir", MetaKind.HELP, "es"),
        ("Qué puedo decir.", MetaKind.HELP, "es"),
        ("ayuda", MetaKind.HELP, "es"),
        ("what can I say?", MetaKind.HELP, "en"),
        ("help", MetaKind.HELP, "en"),
        ("comienza el dictado", MetaKind.DICTATE_START, "es"),
        ("comienza dictado", MetaKind.DICTATE_START, "es"),
        ("Empieza el dictado.", MetaKind.DICTATE_START, "es"),
        ("inicia el dictado", MetaKind.DICTATE_START, "es"),
        ("comienza a dictar", MetaKind.DICTATE_START, "es"),
        ("empieza a dictar", MetaKind.DICTATE_START, "es"),
        ("Dicta.", MetaKind.DICTATE_START, "es"),
        ("Dictado.", MetaKind.DICTATE_START, "es"),
        ("modo dictado", MetaKind.DICTATE_START, "es"),
        ("start dictation", MetaKind.DICTATE_START, "en"),
        ("start dictating", MetaKind.DICTATE_START, "en"),
        ("begin dictation", MetaKind.DICTATE_START, "en"),
        ("dictation mode", MetaKind.DICTATE_START, "en"),
        ("envía el mensaje", MetaKind.PRESS_ENTER, "es"),
        ("Envíalo.", MetaKind.PRESS_ENTER, "es"),
        ("Envía.", MetaKind.PRESS_ENTER, "es"),
        ("presiona enter", MetaKind.PRESS_ENTER, "es"),
        ("dale enter", MetaKind.PRESS_ENTER, "es"),
        ("pulsa intro", MetaKind.PRESS_ENTER, "es"),
        ("press enter", MetaKind.PRESS_ENTER, "en"),
        ("hit enter", MetaKind.PRESS_ENTER, "en"),
        ("send it", MetaKind.PRESS_ENTER, "en"),
        ("send the message", MetaKind.PRESS_ENTER, "en"),
        ("¿Qué significa esto?", MetaKind.ASK_SELECTION, "es"),
        ("qué quiere decir esta palabra", MetaKind.ASK_SELECTION, "es"),
        ("explícame lo seleccionado", MetaKind.ASK_SELECTION, "es"),
        ("¿Está bien escrito esto?", MetaKind.ASK_SELECTION, "es"),
        ("cómo se dice esto en inglés", MetaKind.ASK_SELECTION, "es"),
        ("What does this mean?", MetaKind.ASK_SELECTION, "en"),
        ("explain the selected text", MetaKind.ASK_SELECTION, "en"),
        ("is the selected text correct", MetaKind.ASK_SELECTION, "en"),
        ("how do you say this in french", MetaKind.ASK_SELECTION, "en"),
        ("sobre lo seleccionado, ¿de qué año es?", MetaKind.ASK_SELECTION, "es"),
        ("acerca de la selección qué opinas", MetaKind.ASK_SELECTION, "es"),
        ("about the selection, is this a date", MetaKind.ASK_SELECTION, "en"),
        ("mira la pantalla dime qué dice el error", MetaKind.ASK_SCREEN, "es"),
        ("¿Qué hay en la pantalla?", MetaKind.ASK_SCREEN, "es"),
        ("qué dice este error", MetaKind.ASK_SCREEN, "es"),
        ("describe esta ventana", MetaKind.ASK_SCREEN, "es"),
        ("mira la pantalla y dime qué botón pulso", MetaKind.ASK_SCREEN, "es"),
        ("What's on my screen?", MetaKind.ASK_SCREEN, "en"),
        ("what does this error say", MetaKind.ASK_SCREEN, "en"),
        ("look at the screen and tell me which button to press", MetaKind.ASK_SCREEN, "en"),
    ],
)
def test_meta_phrases_resolve_without_argv(text: str, kind: MetaKind, language: str) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert (result.meta, result.argv, result.match.language) == (kind, None, language)
    assert result.match.intent.id == kind.value


@pytest.mark.parametrize(
    ("text", "option", "language"),
    [
        ("uno", "1", "es"),
        ("Uno.", "1", "es"),
        ("la primera", "1", "es"),
        ("el primero", "1", "es"),
        ("la opción uno", "1", "es"),
        ("la primera opción", "1", "es"),
        ("dos", "2", "es"),
        ("la segunda", "2", "es"),
        ("elijo la dos", "2", "es"),
        ("prefiero la segunda opción", "2", "es"),
        ("2", "2", "es"),
        ("one", "1", "en"),
        ("the first one", "1", "en"),
        ("option one", "1", "en"),
        ("two", "2", "en"),
        ("the second one", "2", "en"),
        ("pick the second option", "2", "en"),
        ("number two", "2", "en"),
        # Three and four name an option of the coding agent's questions (D-168).
        ("tres", "3", "es"),
        ("la cuarta opción", "4", "es"),
        ("the third one", "3", "en"),
        ("option four", "4", "en"),
        # Past four, a number picks a listed item (D-201).
        ("la tres", "3", "es"),
        ("el tres", "3", "es"),
        ("número tres", "3", "es"),
        ("la séptima", "7", "es"),
        ("la doce", "12", "es"),
        ("la veinte", "20", "es"),
        ("the tenth one", "10", "en"),
        ("number twelve", "12", "en"),
    ],
)
def test_a_pick_names_its_option(text: str, option: str, language: str) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert (result.meta, result.match.slots, result.match.language) == (
        MetaKind.CHOOSE_OPTION,
        {"option": option},
        language,
    )


@pytest.mark.parametrize("language", list(Language))
@pytest.mark.parametrize("option", ["1", "2", "3"])
def test_the_phrase_an_offer_is_taken_by_picks_its_number(language: Language, option: str) -> None:
    choose = CATALOG.get("choose_option")
    take = said_as(Match(choose, {"option": option}, language.value))
    assert take is not None
    result = interpret(take, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert (result.meta, result.match.slots) == (MetaKind.CHOOSE_OPTION, {"option": option})


@pytest.mark.parametrize(
    "text", ["veintiuno", "the twenty first one", "ve al dos", "workspace dos", "dos cervezas"]
)
def test_what_is_not_a_pick_does_not_reach_choose_option(text: str) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert result is None or (
        isinstance(result, Interpretation) and result.meta is not MetaKind.CHOOSE_OPTION
    )


@pytest.mark.parametrize(
    ("text", "intent_id"),
    [
        ("Orfeo, abre kitty.", "app_open"),
        ("¿Puedes abrir kitty?", "app_open"),
        ("abre kitty, por favor", "app_open"),
        ("Abré kitty", "app_open"),
        ("can you switch to kitty please", "window_focus_app"),
        ("Orfeo pausa", "pause"),
        ("bajale un poco el volumen", "volume_step"),
    ],
)
def test_wake_word_courtesy_and_stray_accents_reach_the_intent(text: str, intent_id: str) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert result.match.intent.id == intent_id


@pytest.mark.parametrize("text", ["Orfeo", "por favor", "orfeo esto es un dictado"])
def test_address_without_a_command_is_no_match(text: str) -> None:
    assert interpret(text, MATCHER, handlers=BUILTINS.handlers) is None


@pytest.mark.parametrize(
    "text",
    [
        "otra",
        "eso",
        "nuevo",
        "repite la canción",
        "ayuda con esto",
        "ayúdame",
        "help me",
        "wrong",
        "not",
        # D-042: a choice phrase works only in its own language's templates.
        "turn the volume sube",
        "volumen up",
        "open a nueva ventana of kitty",
        "abre una new window de kitty",
    ],
)
def test_meta_and_choice_near_misses_do_not_match(text: str) -> None:
    assert interpret(text, MATCHER, handlers=BUILTINS.handlers) is None


@pytest.mark.parametrize(
    ("text", "intent_id"), [("pausa", "pause"), ("play", "play"), ("silencia", "mute")]
)
def test_short_commands_keep_their_intent_beside_meta_ones(text: str, intent_id: str) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert result.match.intent.id == intent_id


def test_cli_match_shows_meta_kind_instead_of_argv(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "build_builtins", returning(BUILTINS))
    result = CliRunner().invoke(cli.app, ["match", "otra vez"])
    assert (result.exit_code, result.stdout) == (
        0,
        "intent  repeat [green] (es)\nlayer   template\nmeta    repeat\n",
    )


SPANISH_CHOICES = {"sube", "súbele", "aumenta", "baja", "bájale", "reduce", "nueva", "otra"}


def test_english_cheat_sheet_uses_english_choice_phrases() -> None:
    sheet = {e.intent_id: e.phrases for e in cheat_sheet(CATALOG, Language.EN)}
    assert sheet["volume_step"][0] == "turn volume up"
    assert sheet["app_open"][1] == "open new window of <app>"
    words = {w for i in ("volume_step", "app_open") for p in sheet[i] for w in p.split()}
    assert not words & SPANISH_CHOICES


def test_spanish_cheat_sheet_uses_spanish_choice_phrases() -> None:
    sheet = {e.intent_id: e.phrases for e in cheat_sheet(CATALOG, Language.ES)}
    assert sheet["volume_step"][0] == "sube volumen"
    assert sheet["app_open"][1] == "abre nueva ventana de <app>"


BACK = ("hyprctl", "dispatch", 'hl.dsp.focus({ workspace = "previous" })')
MUTE = ("wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle")
MIC_MUTE = ("wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", "toggle")
VOLUME_DOWN = ("wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", "5%-")
VOLUME_UP = ("wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", "5%+")
PLAY = ("playerctl", "play")
PAUSE = ("playerctl", "pause")


@pytest.mark.parametrize(
    ("text", "undo"),
    [
        ("pantalla completa", FULLSCREEN),
        ("toggle fullscreen", FULLSCREEN),
        ("pon la ventana flotante", FLOAT),
        ("make this window float", FLOAT),
        ("fija esta ventana", PIN),
        ("pin this window", PIN),
        ("muestra el scratchpad", SPECIAL),
        ("toggle the scratchpad", SPECIAL),
        ("silencia", MUTE),
        ("mute the sound", MUTE),
        ("silencia el micro", MIC_MUTE),
        ("mute my mic", MIC_MUTE),
        ("pausa la música", PLAY),
        ("pause the music", PLAY),
        ("reanuda la música", PAUSE),
        ("resume", PAUSE),
        ("ve al escritorio 2", BACK),
        ("go to workspace 2", BACK),
        ("ve al siguiente escritorio", BACK),
        ("next workspace", BACK),
        ("vuelve al escritorio anterior", BACK),
        ("go back to the previous workspace", BACK),
        ("sube el brillo", dms("brightness", "decrement", "10", "")),
        ("brightness down", dms("brightness", "increment", "10", "")),
        ("activa no molestar", DND_OFF),
        ("do not disturb for 30 minutes", DND_OFF),
        ("no molestar durante una hora", DND_OFF),
        ("turn off do not disturb", DND_ON),
        ("abre el overview", OVERVIEW),
        ("show the clipboard history", CLIPBOARD),
        ("hazla más ancha", NARROWER),
        ("make it narrower", WIDER),
        ("ponla más alta", SHORTER),
        ("make it less tall", TALLER),
        ("siguiente ventana del grupo", GROUP_PREV),
        ("previous tab in the group", GROUP_NEXT),
        ("sube el volumen", VOLUME_DOWN),
        ("bájale un poco el volumen", VOLUME_UP),
        ("turn the volume up", VOLUME_DOWN),
        ("volume down", VOLUME_UP),
    ],
)
def test_undo_renders_with_the_slots_of_the_original_match(
    text: str, undo: tuple[str, ...]
) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert isinstance(result.match.intent.undo, Command)
    assert result.match.intent.undo.render(result.match.slots) == undo


@pytest.mark.parametrize(
    "intent_id",
    [
        "window_close",
        "lock",
        "screenshot",
        "app_open",
        "app_open_on",
        "window_focus_app",
        "window_move_ws",
        "window_focus_dir",
        "window_move_dir",
        "window_move_monitor",
        "now_playing",
        "clipboard_read",
        "audio_output_switch",
        "web_search",
        "open_url",
        "volume_set",
        "brightness_set",
        "notification_dismiss",
        "notification_clear",
        "group_toggle",
        "next",
        "prev",
    ],
)
def test_intents_without_a_cheap_undo_declare_none(intent_id: str) -> None:
    assert CATALOG.get(intent_id).undo is None


def test_meta_intents_are_green_but_a_rewrite_in_place_and_a_send() -> None:
    risks = {k: CATALOG.get(k.value).risk for k in MetaKind}
    # A note is written into a vault that is pushed: shown, undone (D-200).
    assert risks.pop(MetaKind.NOTE_ADD) == "yellow"
    # dictate_edit replaces text the user wrote, a selection perhaps: shown (D-092).
    assert risks.pop(MetaKind.DICTATE_EDIT) == "yellow"
    # Return runs a terminal's line, and a message sent cannot be unsent (D-104).
    assert risks.pop(MetaKind.PRESS_ENTER) == "yellow"
    # Auto mode lets the agent run most tool calls unasked (D-167).
    assert risks.pop(MetaKind.SESSION_AUTO_ON) == "red"
    # A form sent is not unsent; its send is held for "confirmo" anyway (D-226).
    assert risks.pop(MetaKind.FORM_SUBMIT) == "yellow"
    assert set(risks.values()) == {"green"}


# --- confirm, cancel, undo (D-048) ------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "kind", "language"),
    [
        ("sí", MetaKind.CONFIRM, "es"),
        ("Sí.", MetaKind.CONFIRM, "es"),
        ("si", MetaKind.CONFIRM, "es"),
        ("confirma", MetaKind.CONFIRM, "es"),
        ("hazlo", MetaKind.CONFIRM, "es"),
        ("sí, hazlo", MetaKind.CONFIRM, "es"),
        ("yes", MetaKind.CONFIRM, "en"),
        ("confirm", MetaKind.CONFIRM, "en"),
        ("do it", MetaKind.CONFIRM, "en"),
        ("no", MetaKind.CANCEL, "es"),
        ("No.", MetaKind.CANCEL, "es"),
        ("cancela", MetaKind.CANCEL, "es"),
        ("déjalo", MetaKind.CANCEL, "es"),
        ("no lo hagas", MetaKind.CANCEL, "es"),
        ("cancel", MetaKind.CANCEL, "en"),
        ("never mind", MetaKind.CANCEL, "en"),
        ("stop", MetaKind.CANCEL, "en"),
        ("deshaz", MetaKind.UNDO, "es"),
        ("deshaz eso", MetaKind.UNDO, "es"),
        ("deshacer", MetaKind.UNDO, "es"),
        ("undo", MetaKind.UNDO, "en"),
        ("undo that", MetaKind.UNDO, "en"),
        ("Reviértelo.", MetaKind.UNDO, "es"),
        ("anula eso", MetaKind.UNDO, "es"),
        ("vuelve como estaba", MetaKind.UNDO, "es"),
        ("revert that", MetaKind.UNDO, "en"),
        ("put it back", MetaKind.UNDO, "en"),
    ],
)
def test_confirmation_and_undo_phrases(text: str, kind: MetaKind, language: str) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert (result.meta, result.match.language) == (kind, language)


@pytest.mark.parametrize(
    ("text", "intent_id"),
    [("hazlo otra vez", "repeat"), ("do it again", "repeat"), ("eso no", "misroute")],
)
def test_longer_meta_phrases_keep_their_intent(text: str, intent_id: str) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert result.match.intent.id == intent_id


@pytest.mark.parametrize(
    "text",
    [
        "no sé qué decir",
        "no, gracias",
        "sí, claro que sí",
        "yes I think so",
        "deshaz el nudo",
        "stop the music please now",
        "confirmo que llego tarde",
    ],
)
def test_sentences_around_yes_and_no_stay_dictation(text: str) -> None:
    assert interpret(text, MATCHER, handlers=BUILTINS.handlers) is None


# --- wake word and profiles (M6) --------------------------------------------------------

PROFILES = build_builtins(
    APPS, FixedWindows([]), FixedValues(profile_phrases(("default", "gaming", "late_night")))
)
PROFILE_MATCHER = build_matcher(build_catalog(builtins=PROFILES), PROFILES)


@pytest.mark.parametrize(
    ("text", "kind", "language"),
    [
        ("activa la palabra de activación", MetaKind.WAKE_WORD_ON, "es"),
        ("enciende la escucha", MetaKind.WAKE_WORD_ON, "es"),
        ("vuelve a escuchar", MetaKind.WAKE_WORD_ON, "es"),
        ("turn on the wake word", MetaKind.WAKE_WORD_ON, "en"),
        ("Start listening.", MetaKind.WAKE_WORD_ON, "en"),
        ("desactiva la palabra de activación", MetaKind.WAKE_WORD_OFF, "es"),
        ("Deja de escuchar.", MetaKind.WAKE_WORD_OFF, "es"),
        ("no escuches", MetaKind.WAKE_WORD_OFF, "es"),
        ("turn the wake word off", MetaKind.WAKE_WORD_OFF, "en"),
        ("stop listening", MetaKind.WAKE_WORD_OFF, "en"),
    ],
)
def test_wake_word_phrases(text: str, kind: MetaKind, language: str) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert (result.meta, result.argv, result.match.language) == (kind, None, language)


@pytest.mark.parametrize(
    ("text", "kind", "language"),
    [
        ("activa la voz", MetaKind.VOICE_ON, "es"),
        ("Pon la voz de Orfeo.", MetaKind.VOICE_ON, "es"),
        ("contesta en voz alta", MetaKind.VOICE_ON, "es"),
        ("turn the voice on", MetaKind.VOICE_ON, "en"),
        ("enable voice", MetaKind.VOICE_ON, "en"),
        ("answer out loud", MetaKind.VOICE_ON, "en"),
        ("desactiva la voz", MetaKind.VOICE_OFF, "es"),
        ("silencia la voz de orfeo", MetaKind.VOICE_OFF, "es"),
        ("no respondas en voz alta", MetaKind.VOICE_OFF, "es"),
        ("turn the voice off", MetaKind.VOICE_OFF, "en"),
        ("mute the voice", MetaKind.VOICE_OFF, "en"),
        ("activa los sonidos", MetaKind.SOUNDS_ON, "es"),
        ("enciende los pitidos de orfeo", MetaKind.SOUNDS_ON, "es"),
        ("turn the sounds on", MetaKind.SOUNDS_ON, "en"),
        ("unmute the beeps", MetaKind.SOUNDS_ON, "en"),
        ("silencia los sonidos", MetaKind.SOUNDS_OFF, "es"),
        ("Apaga los pitidos.", MetaKind.SOUNDS_OFF, "es"),
        ("mute the sounds", MetaKind.SOUNDS_OFF, "en"),
        ("turn off the earcons", MetaKind.SOUNDS_OFF, "en"),
    ],
)
def test_voice_and_sounds_phrases(text: str, kind: MetaKind, language: str) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert (result.meta, result.argv, result.match.language) == (kind, None, language)


@pytest.mark.parametrize(
    ("text", "intent_id"),
    [
        ("silencia", "mute"),
        ("activa el sonido", "mute"),
        ("mute the sound", "mute"),
        ("unmute", "mute"),
        ("silencia el micrófono", "mic_mute"),
    ],
)
def test_the_system_mute_keeps_its_phrases_beside_orfeos_sounds(text: str, intent_id: str) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert result.match.intent.id == intent_id


@pytest.mark.parametrize(
    ("text", "profile", "language"),
    [
        ("cambia al perfil gaming", "gaming", "es"),
        ("Perfil late night.", "late_night", "es"),
        ("vuelve al perfil normal", "default", "es"),
        ("pon el perfil por defecto", "default", "es"),
        ("switch to the gaming profile", "gaming", "en"),
        ("use the late night profile", "late_night", "en"),
        ("go to the default profile", "default", "en"),
        ("profile default", "default", "en"),
    ],
)
def test_profile_phrases_name_a_configured_profile(text: str, profile: str, language: str) -> None:
    result = interpret(text, PROFILE_MATCHER, handlers=PROFILES.handlers)
    assert isinstance(result, Interpretation)
    assert (result.meta, result.argv, result.match.language) == (
        MetaKind.PROFILE_SET,
        None,
        language,
    )
    assert result.match.slots == {"profile": profile}


@pytest.mark.parametrize(
    "text", ["perfil oficina", "switch to the office profile", "perfil", "stop listening to me"]
)
def test_an_unknown_profile_or_a_near_miss_is_no_match(text: str) -> None:
    assert interpret(text, PROFILE_MATCHER, handlers=PROFILES.handlers) is None


def test_without_a_config_only_the_default_profile_can_be_named() -> None:
    assert interpret("perfil gaming", MATCHER, handlers=BUILTINS.handlers) is None
    result = interpret("perfil normal", MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert result.match.slots == {"profile": "default"}


# --- scenes (D-112) ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "scene", "language"),
    [
        ("modo juego", "gaming", "es"),
        ("Activa el modo de juego.", "gaming", "es"),
        ("pon el modo gaming", "gaming", "es"),
        ("modo trabajo", "work", "es"),
        ("vuelve al modo trabajo", "work", "es"),
        ("modo concentración", "focus", "es"),
        ("modo concentracion", "focus", "es"),
        ("escena enfoque", "focus", "es"),
        ("gaming mode", "gaming", "en"),
        ("Switch to game mode.", "gaming", "en"),
        ("work mode", "work", "en"),
        ("start the focus scene", "focus", "en"),
        ("enter focus mode", "focus", "en"),
    ],
)
def test_scene_phrases_name_a_scene(text: str, scene: str, language: str) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert (result.meta, result.argv, result.match.language) == (
        MetaKind.SCENE_SET,
        None,
        language,
    )
    assert result.match.slots == {"scene": scene}


@pytest.mark.parametrize(
    ("text", "intent_id"),
    [
        ("modo no molestar", "dnd_on"),
        ("activa el modo no molestar", "dnd_on"),
        ("do not disturb mode", "dnd_on"),
        ("perfil gaming", None),
        ("modo cine", None),
    ],
)
def test_a_scene_takes_no_phrase_of_another_intent(text: str, intent_id: str | None) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert not isinstance(result, Alternatives)
    assert (None if result is None else result.match.intent.id) == intent_id


def test_a_written_scene_is_said_by_its_phrases() -> None:
    movie = Scene(name="movie", steps=(SceneStep("dnd_on"),), phrases=("cine", "movie"))
    builtins = build_builtins(
        APPS, FixedWindows([]), NO_CONFIG, config=lambda: Config(scenes={"movie": movie})
    )
    matcher = build_matcher(build_catalog(builtins=builtins), builtins)
    for text in ("modo cine", "movie mode"):
        result = interpret(text, matcher, handlers=builtins.handlers)
        assert isinstance(result, Interpretation)
        assert result.match.slots == {"scene": "movie"}


# --- timers and reminders (D-085) -------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "language", "slots"),
    [
        ("pon un temporizador de 5 minutos", "es", {"amount": 5, "unit": "min"}),
        ("Pon un temporizador de cinco minutos.", "es", {"amount": 5, "unit": "min"}),
        ("temporizador de media hora", "es", {"length": "1800"}),
        ("avísame en una hora", "es", {"amount": 1, "unit": "h"}),
        ("pon una alarma dentro de 90 segundos", "es", {"amount": 90, "unit": "s"}),
        ("recuérdame en 20 minutos", "es", {"amount": 20, "unit": "min"}),
        ("set a timer for 10 minutes", "en", {"amount": 10, "unit": "min"}),
        ("set a 10 minute timer", "en", {"amount": 10, "unit": "min"}),
        ("set a timer for half an hour", "en", {"length": "1800"}),
        ("remind me in an hour", "en", {"length": "3600"}),
        ("timer for 2 hours", "en", {"amount": 2, "unit": "h"}),
        (
            "pon un temporizador de 1 hora y 30 minutos",
            "es",
            {"amount": 1, "unit": "h", "amount2": 30, "unit2": "min"},
        ),
        (
            "pon un temporizador de 2 minutos y medio",
            "es",
            {"amount": 2, "unit": "min", "half": "half"},
        ),
        ("avísame en dos horas y media", "es", {"amount": 2, "unit": "h", "half": "half"}),
        (
            "set a timer for 1 hour and 10 minutes",
            "en",
            {"amount": 1, "unit": "h", "amount2": 10, "unit2": "min"},
        ),
        (
            "set a timer for two and a half minutes",
            "en",
            {"amount": 2, "half": "half", "unit": "min"},
        ),
        ("set an alarm in 2 hours", "en", {"amount": 2, "unit": "h"}),
    ],
)
def test_timer_phrases(text: str, language: str, slots: dict[str, object]) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert (result.meta, result.argv, result.match.language) == (
        MetaKind.TIMER_SET,
        None,
        language,
    )
    assert result.match.slots == slots


@pytest.mark.parametrize(
    ("text", "language", "slots"),
    [
        (
            "recuérdame en 20 minutos sacar la ropa",
            "es",
            {"amount": 20, "unit": "min", "note": "sacar la ropa"},
        ),
        (
            "Recuerdame sacar la ropa en 20 minutos.",
            "es",
            {"note": "sacar la ropa", "amount": 20, "unit": "min"},
        ),
        (
            "recuérdame dentro de media hora que tengo reunión",
            "es",
            {"length": "1800", "note": "tengo reunión"},
        ),
        ("remind me in an hour to call mom", "en", {"length": "3600", "note": "call mom"}),
        (
            "recuérdame en 1 hora y 20 minutos sacar la ropa",
            "es",
            {"amount": 1, "unit": "h", "amount2": 20, "unit2": "min", "note": "sacar la ropa"},
        ),
        (
            "remind me in 1 hour and 15 minutes to call mom",
            "en",
            {"amount": 1, "unit": "h", "amount2": 15, "unit2": "min", "note": "call mom"},
        ),
        (
            "remind me to call Mom in 15 minutes",
            "en",
            {"note": "call Mom", "amount": 15, "unit": "min"},
        ),
    ],
)
def test_reminder_phrases_keep_what_to_remind(
    text: str, language: str, slots: dict[str, object]
) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert (result.meta, result.match.language) == (MetaKind.REMIND, language)
    assert result.match.slots == slots


@pytest.mark.parametrize(
    ("text", "kind", "language", "slots"),
    [
        ("cancela el temporizador", MetaKind.TIMER_CANCEL, "es", {"which": "last"}),
        ("para la alarma", MetaKind.TIMER_CANCEL, "es", {"which": "last"}),
        ("borra todos los recordatorios", MetaKind.TIMER_CANCEL, "es", {"which": "all"}),
        ("stop the timer", MetaKind.TIMER_CANCEL, "en", {"which": "last"}),
        ("cancel all timers", MetaKind.TIMER_CANCEL, "en", {"which": "all"}),
        ("¿Cuánto falta?", MetaKind.TIMER_STATUS, "es", {}),
        ("cuánto le queda al temporizador", MetaKind.TIMER_STATUS, "es", {}),
        ("qué temporizadores tengo", MetaKind.TIMER_STATUS, "es", {}),
        ("how much time is left", MetaKind.TIMER_STATUS, "en", {}),
        ("how long left on the timer?", MetaKind.TIMER_STATUS, "en", {}),
        ("what timers do i have", MetaKind.TIMER_STATUS, "en", {}),
    ],
)
def test_timer_cancel_and_status_phrases(
    text: str, kind: MetaKind, language: str, slots: dict[str, object]
) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert (result.meta, result.match.language, result.match.slots) == (kind, language, slots)


@pytest.mark.parametrize(
    "text", ["pon una alarma a las 7", "set an alarm for 7 am", "set an alarm for 7 hours"]
)
def test_an_alarm_at_a_time_of_day_is_no_template(text: str) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert not isinstance(result, Interpretation)


@pytest.mark.parametrize(
    ("text", "kind"),
    [("cancela", MetaKind.CANCEL), ("stop", MetaKind.CANCEL), ("para", None)],
)
def test_bare_cancel_words_are_not_a_timer(text: str, kind: MetaKind | None) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert (result.meta if isinstance(result, Interpretation) else None) == kind


# --- to-dos and notes (D-200) ----------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "kind", "language", "slots"),
    [
        ("¿Qué tengo pendiente?", MetaKind.TODO_LIST, "es", {}),
        ("cuántos pendientes tengo", MetaKind.TODO_LIST, "es", {}),
        ("léeme mis pendientes", MetaKind.TODO_LIST, "es", {}),
        ("what's on my to-do list?", MetaKind.TODO_LIST, "en", {}),
        ("show me my todos", MetaKind.TODO_LIST, "en", {}),
        (
            "recuérdame llamar a Ana mañana a las nueve",
            MetaKind.TODO_ADD,
            "es",
            {"title": "llamar a Ana", "when": "mañana a las nueve"},
        ),
        (
            "recuérdame mañana a las nueve llamar a Ana",
            MetaKind.TODO_ADD,
            "es",
            {"title": "llamar a Ana", "when": "mañana a las nueve"},
        ),
        (
            "recuérdame pagar la luz el viernes a las 3 de la tarde",
            MetaKind.TODO_ADD,
            "es",
            {"title": "pagar la luz", "when": "el viernes a las 3 de la tarde"},
        ),
        # Speech-to-text writes "a.m." as "a m": without it, the hour fell into the title.
        (
            "Recuérdame mañana mi cita en la notaría Uno de Oviedo mañana a las diez a m.",
            MetaKind.TODO_ADD,
            "es",
            {
                "title": "mañana mi cita en la notaría Uno de Oviedo",
                "when": "mañana a las diez a m",
            },
        ),
        (
            "recuérdame cerrar la oficina hoy a las 7 p m",
            MetaKind.TODO_ADD,
            "es",
            {"title": "cerrar la oficina", "when": "hoy a las 7 p m"},
        ),
        (
            "remind me to call Ana tomorrow at 9 a m",
            MetaKind.TODO_ADD,
            "en",
            {"title": "call Ana", "when": "tomorrow at 9 a m"},
        ),
        (
            "añade comprar leche a mis pendientes",
            MetaKind.TODO_ADD,
            "es",
            {"title": "comprar leche"},
        ),
        (
            "añade pagar el arriendo a mis pendientes para mañana a las nueve y media",
            MetaKind.TODO_ADD,
            "es",
            {"title": "pagar el arriendo", "when": "para mañana a las nueve y media"},
        ),
        (
            "añade pagar el arriendo a mis pendientes en dos días",
            MetaKind.TODO_ADD,
            "es",
            {"title": "pagar el arriendo", "when": "en dos días"},
        ),
        (
            "remind me to call Ana tomorrow at nine",
            MetaKind.TODO_ADD,
            "en",
            {"title": "call Ana", "when": "tomorrow at nine"},
        ),
        (
            "remind me to pay rent on friday at 3 pm",
            MetaKind.TODO_ADD,
            "en",
            {"title": "pay rent", "when": "on friday at 3 pm"},
        ),
        ("add buy milk to my to-do list", MetaKind.TODO_ADD, "en", {"title": "buy milk"}),
        (
            "recuérdame sacar la basura cada martes a las 8",
            MetaKind.TODO_ADD,
            "es",
            {"title": "sacar la basura", "when": "cada martes a las 8"},
        ),
        (
            "añade pagar el arriendo a mis pendientes cada mes el 5",
            MetaKind.TODO_ADD,
            "es",
            {"title": "pagar el arriendo", "when": "cada mes el 5"},
        ),
        (
            "recuérdame regar las plantas todos los días",
            MetaKind.TODO_ADD,
            "es",
            {"title": "regar las plantas", "when": "todos los días"},
        ),
        (
            "recuérdame ir al gimnasio los días laborables a las 7",
            MetaKind.TODO_ADD,
            "es",
            {"title": "ir al gimnasio", "when": "los días laborables a las 7"},
        ),
        (
            "remind me every monday at 9 to write the standup notes",
            MetaKind.TODO_ADD,
            "en",
            {"title": "write the standup notes", "when": "every monday at 9"},
        ),
        (
            "remind me to change the filter every two weeks",
            MetaKind.TODO_ADD,
            "en",
            {"title": "change the filter", "when": "every two weeks"},
        ),
        ("ya no me lo recuerdes", MetaKind.TODO_STOP, "es", {}),
        ("deja de repetir ese pendiente", MetaKind.TODO_STOP, "es", {}),
        ("stop repeating that to-do", MetaKind.TODO_STOP, "en", {}),
        ("don't remind me about it anymore", MetaKind.TODO_STOP, "en", {}),
        ("tacha ese pendiente", MetaKind.TODO_DONE, "es", {}),
        ("marca ese pendiente como hecho", MetaKind.TODO_DONE, "es", {}),
        ("mark that to-do as done", MetaKind.TODO_DONE, "en", {}),
        ("pospón ese pendiente", MetaKind.TODO_LATER, "es", {}),
        (
            "pospón ese pendiente para el viernes",
            MetaKind.TODO_LATER,
            "es",
            {"when": "para el viernes"},
        ),
        ("postpone that to-do", MetaKind.TODO_LATER, "en", {}),
        (
            "snooze that task for 2 hours",
            MetaKind.TODO_LATER,
            "en",
            {"when": "for 2 hours"},
        ),
        ("Más tarde.", MetaKind.LATER, "es", {}),
        ("recuérdamelo mañana", MetaKind.LATER, "es", {"when": "mañana"}),
        ("déjalo para el lunes", MetaKind.LATER, "es", {"when": "el lunes"}),
        ("later", MetaKind.LATER, "en", {}),
        ("remind me tomorrow", MetaKind.LATER, "en", {"when": "tomorrow"}),
        (
            "apunta que el router se reinicia los martes",
            MetaKind.NOTE_ADD,
            "es",
            {"text": "el router se reinicia los martes"},
        ),
        (
            "toma nota de que el wifi es lento",
            MetaKind.NOTE_ADD,
            "es",
            {"text": "el wifi es lento"},
        ),
        (
            "note that the router restarts on Tuesdays",
            MetaKind.NOTE_ADD,
            "en",
            {"text": "the router restarts on Tuesdays"},
        ),
        ("¿Qué apunté sobre el router?", MetaKind.NOTE_SEARCH, "es", {"query": "el router"}),
        ("busca en mis notas el router", MetaKind.NOTE_SEARCH, "es", {"query": "el router"}),
        ("what did I note about the router?", MetaKind.NOTE_SEARCH, "en", {"query": "the router"}),
    ],
)
def test_to_do_and_note_phrases(
    text: str, kind: MetaKind, language: str, slots: dict[str, object]
) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert (result.meta, result.match.language, result.match.slots) == (kind, language, slots)


@pytest.mark.parametrize(
    ("text", "intent_id", "slots"),
    [
        ("pon la tres para el viernes", "item_act", {"number": "3", "when": "para el viernes"}),
        ("la dos para el lunes a las 3", "item_act", {"number": "2", "when": "el lunes a las 3"}),
        ("move number two to monday", "item_act", {"number": "2", "when": "monday"}),
        # A role said keeps the phrase it had: "para mañana" is the act's.
        ("la tres para mañana", "item_act", {"number": "3", "act": "later"}),
        ("muévelo al 15", "later", {"when": "al 15"}),
        ("move it to next monday", "later", {"when": "next monday"}),
        ("pospón ese pendiente al 15 de diciembre", "todo_later", {"when": "al 15 de diciembre"}),
        (
            "recuérdame pagar la luz el 15 de diciembre a las 9",
            "todo_add",
            {"title": "pagar la luz", "when": "el 15 de diciembre a las 9"},
        ),
        (
            "añade llamar al banco a mis pendientes para el próximo lunes",
            "todo_add",
            {"title": "llamar al banco", "when": "para el próximo lunes"},
        ),
        (
            "remind me to call Ana December 15th at 3 pm",
            "todo_add",
            {"title": "call Ana", "when": "December 15th at 3 pm"},
        ),
        (
            "recuérdame regar las plantas esta tarde",
            "todo_add",
            {"title": "regar las plantas", "when": "esta tarde"},
        ),
        (
            "recuérdame sacar la basura a fin de mes",
            "todo_add",
            {"title": "sacar la basura", "when": "a fin de mes"},
        ),
        # A length a reminder takes stays the reminder's (D-200); one it cannot, a to-do's.
        (
            "Recuerdame sacar la ropa en 20 minutos.",
            "remind",
            {"note": "sacar la ropa", "amount": 20, "unit": "min"},
        ),
        (
            "remind me in 20 minutes to call Ana",
            "remind",
            {"amount": 20, "unit": "min", "note": "call Ana"},
        ),
        (
            "recuérdame llamar a Ana en una semana",
            "todo_add",
            {"title": "llamar a Ana", "when": "en una semana"},
        ),
    ],
)
def test_a_date_said_anywhere_fills_the_date_slot(
    text: str, intent_id: str, slots: dict[str, object]
) -> None:
    found = MATCHER.match(text)
    assert isinstance(found, Match), text
    assert (found.intent.id, found.slots) == (intent_id, slots)


@pytest.mark.parametrize(
    ("text", "intent_id"),
    [
        # Words that are no date never fill a date slot, so no template steals them.
        ("la tres para pagar", None),
        ("recuérdame pagar la luz", None),
        ("pon la dos", None),
        ("abre firefox en el 2", None),
        ("muévelo al escritorio 2", None),
        ("mueve esto al workspace 3", "window_move_ws"),
        # A date inside a title stays the title's when no template has it at the end.
        ("añade el 15 a mis pendientes", "todo_add"),
    ],
)
def test_words_that_are_no_date_never_reach_a_date_slot(text: str, intent_id: str | None) -> None:
    found = MATCHER.match(text)
    assert found is None or isinstance(found, Match)
    assert (None if found is None else found.intent.id) == intent_id
    assert found is None or "when" not in found.slots


@pytest.mark.parametrize(
    ("text", "intent_id"),
    [
        # A length from now is a reminder; only "… a mis pendientes" takes one (D-200).
        ("recuérdame en 20 minutos sacar la ropa", "remind"),
        ("recuérdame llamar a Ana en dos horas", "remind"),
        ("remind me in 20 minutes to take out the laundry", "remind"),
        ("recuérdame en 20 minutos", "timer_set"),
        ("remind me in an hour", "timer_set"),
        # Reminders are timers; to-dos are "pendientes".
        ("¿cuántos recordatorios tengo?", "timer_status"),
        ("qué recordatorios tengo pendientes", "timer_status"),
        ("how many reminders do I have", "timer_status"),
        ("borra todos los recordatorios", "timer_cancel"),
        ("busca recetas de pasta", "web_search"),
        ("cancela", "cancel"),
    ],
)
def test_phrases_near_the_to_dos_and_notes_keep_their_own_intent(text: str, intent_id: str) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert result.match.intent.id == intent_id


@pytest.mark.parametrize(
    ("text", "note"),
    [
        ("recuérdame en dos minutos sacar la ropa", "sacar la ropa"),
        ("recuerdame en dos minutos sacar la ropa", "sacar la ropa"),
        # Said twice, where it is cannot be told: Hassil's own value is taken.
        ("recuérdame en dos minutos dos", "dos"),
    ],
)
def test_a_wildcard_after_a_number_word_keeps_its_first_letters(text: str, note: str) -> None:
    # Hassil's span of a wildcard is off after a number word it read as a number.
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert result.match.slots == {"amount": 2, "unit": "min", "note": note}


def test_the_to_do_intents_act_on_the_to_dos_and_offer_done_and_tomorrow() -> None:
    offered = {
        intent.id: (intent.role, intent.offer[Language.ES])
        for intent in CATALOG
        if intent.acts_on == "todo.item@orfeo" and intent.offer
    }
    assert offered == {
        "todo_done": (Role.DONE, "Hecho: «{item}»"),
        "todo_later": (Role.LATER, "Mañana: «{item}»"),
    }
    assert CATALOG.get("todo_list").role is Role.LIST
    assert CATALOG.get("later").acts_on == ""


# --- translate_type (D-091) -------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "language", "slots"),
    [
        ("Traduce al inglés: hola, ¿qué tal?", "es", {"lang": "en", "text": "hola, ¿qué tal"}),
        ("traduce al ingles hola que tal", "es", {"lang": "en", "text": "hola que tal"}),
        ("traduce a inglés hola que tal", "es", {"lang": "en", "text": "hola que tal"}),
        ("tradúceme hasta mañana al inglés", "es", {"lang": "en", "text": "hasta mañana"}),
        (
            "ponlo en francés nos vemos a las nueve",
            "es",
            {"lang": "fr", "text": "nos vemos a las nueve"},
        ),
        (
            "Translate to Spanish: see you tomorrow.",
            "en",
            {"lang": "es", "text": "see you tomorrow"},
        ),
        (
            "translate see you tomorrow into spanish",
            "en",
            {"lang": "es", "text": "see you tomorrow"},
        ),
        ("say it in german: good morning", "en", {"lang": "de", "text": "good morning"}),
    ],
)
def test_translate_phrases_name_the_language_and_keep_the_text(
    text: str, language: str, slots: dict[str, object]
) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert (result.meta, result.match.language) == (MetaKind.TRANSLATE_TYPE, language)
    assert result.match.slots == slots


@pytest.mark.parametrize("text", ["traduce", "translate to english", "traduce al inglés"])
def test_translate_with_nothing_to_translate_does_not_match(text: str) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert not isinstance(result, Interpretation) or result.meta is not MetaKind.TRANSLATE_TYPE


# --- dictate_edit (D-092) ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "language"),
    [
        ("Hazlo más formal.", "es"),
        ("hazlo un poco más corto", "es"),
        ("ponlo menos casual", "es"),
        ("corrige la ortografía", "es"),
        ("Corrige las faltas.", "es"),
        ("reescríbelo como un correo para mi jefe", "es"),
        ("reescríbelo en inglés", "es"),
        ("resúmelo", "es"),
        ("make it more formal", "en"),
        ("make it a bit friendlier", "en"),
        ("make it more concise", "en"),
        ("make it shorter", "en"),
        ("make it a bit shorter", "en"),
        ("fix the spelling", "en"),
        ("fix the grammar", "en"),
        ("rewrite it as an email", "en"),
        ("shorten it", "en"),
        ("clean it up", "en"),
    ],
)
def test_edit_phrases_rewrite_the_text(text: str, language: str) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert (result.meta, result.match.language) == (MetaKind.DICTATE_EDIT, language)


@pytest.mark.parametrize(
    ("text", "language", "lang"),
    [
        ("Tradúcelo al inglés.", "es", "en"),
        ("tradúcemelo al francés", "es", "fr"),
        ("traduce esto al inglés", "es", "en"),
        ("Traducelo a inglés.", "es", "en"),
        ("pásalo a francés", "es", "fr"),
        ("traduce lo seleccionado a inglés", "es", "en"),
        ("traduce lo que escribí al alemán", "es", "de"),
        ("traduce lo seleccionado al inglés", "es", "en"),
        ("pásalo al inglés", "es", "en"),
        ("ponlo en inglés", "es", "en"),
        ("translate it into Spanish", "en", "es"),
        ("translate that to French", "en", "fr"),
        ("translate this into english", "en", "en"),
        ("translate the selection into German", "en", "de"),
        ("put it in Spanish", "en", "es"),
    ],
)
def test_translating_what_was_typed_is_an_edit(text: str, language: str, lang: str) -> None:
    # Nothing follows the language: the text is the one just typed, or the selection.
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert (result.meta, result.match.language) == (MetaKind.DICTATE_EDIT, language)
    assert result.match.slots.get("lang") == lang


def test_translating_spoken_text_still_types_a_translation() -> None:
    result = interpret("traduce esto al inglés buenos días", MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert result.meta is MetaKind.TRANSLATE_TYPE


# --- a rewrite to the clipboard, and a bare translation (D-125) -------------------------


@pytest.mark.parametrize(
    ("text", "language", "lang"),
    [
        ("Traduce al inglés.", "es", "en"),
        ("tradúceme al inglés", "es", "en"),
        ("traducir al francés", "es", "fr"),
        ("translate to English", "en", "en"),
        ("translate into Spanish", "en", "es"),
    ],
)
def test_a_bare_translation_is_an_edit_of_the_text(text: str, language: str, lang: str) -> None:
    # Seen live: "Traduce al inglés." with text selected matched nothing.
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert (result.meta, result.match.language) == (MetaKind.DICTATE_EDIT, language)
    assert result.match.slots.get("lang") == lang


@pytest.mark.parametrize(
    ("text", "language"),
    [
        ("hazlo más formal y cópialo", "es"),
        ("Hazlo más formal y cópialo al portapapeles.", "es"),
        ("corrige la ortografía y déjalo en el portapapeles", "es"),
        ("reescríbelo como un correo y ponlo en el portapapeles", "es"),
        ("mejora el texto seleccionado y cópialo", "es"),
        ("tradúcelo al inglés y copialo", "es"),
        ("traduce al inglés y cópialo", "es"),
        ("resúmelo y cópialo en el clipboard", "es"),
        ("make it more formal and copy it", "en"),
        ("fix the grammar and copy it", "en"),
        ("fix the grammar and copy it to the clipboard", "en"),
        ("translate it to English and copy it", "en"),
        ("shorten it and put it in the clipboard", "en"),
        ("rewrite it as an email and leave it in the clipboard", "en"),
    ],
)
def test_an_edit_with_the_clipboard_tail_goes_to_the_clipboard(text: str, language: str) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert (result.meta, result.match.language) == (MetaKind.DICTATE_EDIT, language)
    assert result.match.slots.get("to") == "clipboard"


@pytest.mark.parametrize("text", ["hazlo más formal", "tradúcelo al inglés", "fix the grammar"])
def test_an_edit_without_the_tail_is_typed(text: str) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert result.meta is MetaKind.DICTATE_EDIT
    assert "to" not in result.match.slots


LIVE_REWRITE = (
    "Mira la pantalla y mira el texto que tengo seleccionado. Quiero mejorar ese mensaje con"
    " una forma más formal. Hazlo y copialo en el clipboard."
)


@pytest.mark.parametrize(
    ("text", "to"),
    [
        (LIVE_REWRITE, "clipboard"),
        ("mira la pantalla y hazlo más formal", None),
        ("lee lo seleccionado y corrígelo", None),
        ("lee lo seleccionado y tradúcelo al inglés y cópialo", "clipboard"),
        ("look at the screen and fix the grammar and copy it", "clipboard"),
        ("read the selection and make it more polite", None),
    ],
)
def test_a_trigger_followed_by_a_rewrite_is_the_edit(text: str, to: str | None) -> None:
    """Seen live: the request became a plan, which cannot rewrite text, and stalled."""
    found = MATCHER.match(text)
    assert isinstance(found, Match)
    assert (found.intent.id, found.layer) == ("dictate_edit", Layer.TEMPLATE)
    assert found.slots.get("to") == to


@pytest.mark.parametrize(
    ("text", "intent_id"),
    [
        ("mira la pantalla y si hay un error búscalo", "act"),
        ("lee lo seleccionado y búscalo", "act"),
        ("busca lo seleccionado", "act"),
        ("mira la pantalla y resúmeme lo que dice", "act"),
        ("mira la pantalla y dime qué botón pulso", "ask_screen"),
    ],
)
def test_a_trigger_followed_by_anything_else_keeps_its_route(text: str, intent_id: str) -> None:
    found = MATCHER.match(text)
    assert isinstance(found, Match)
    assert found.intent.id == intent_id


@pytest.mark.parametrize("text", ["cópialo", "copia esto", "copy it", "cópialo al portapapeles"])
def test_a_copy_alone_is_no_edit(text: str) -> None:
    # The tail only says where a rewrite goes; alone it is the slot LLM's, as before.
    found = MATCHER.match(text)
    assert not isinstance(found, Match) or found.intent.id != "dictate_edit"


@pytest.mark.parametrize(
    ("text", "intent_id"),
    [
        # A size of the window, not a style of text (D-077, D-078).
        ("make it wider", "window_resize"),
        ("ponla más alta", "window_resize"),
        ("hazlo", "confirm"),
        ("hazlo otra vez", "repeat"),
        ("déjalo", "cancel"),
        ("ponlo como estaba", "undo"),
    ],
)
def test_phrases_near_an_edit_keep_their_own_intent(text: str, intent_id: str) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert result.match.intent.id == intent_id


@pytest.mark.parametrize(
    "text",
    ["The Sass.", "Des as.", "Desas.", "The Sas Law.", "the sass", "This has", "This has lo."],
)
def test_deshaz_as_parakeet_hears_it_is_still_undo(text: str) -> None:
    # Spellings from the history, as D-137 takes Claude's (D-209).
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert result.match.intent.id == "undo"


# --- long answers, follow-ups, the panel (D-094) ----------------------------------------


@pytest.mark.parametrize(
    ("text", "kind", "language"),
    [
        ("Explícame en detalle cómo funciona la fotosíntesis.", MetaKind.ASK_DETAIL, "es"),
        ("explica a fondo qué es un contenedor de docker", MetaKind.ASK_DETAIL, "es"),
        ("explícame la relatividad en detalle", MetaKind.ASK_DETAIL, "es"),
        ("dame una explicación detallada de la revolución francesa", MetaKind.ASK_DETAIL, "es"),
        ("cuéntame en detalle sobre los agujeros negros", MetaKind.ASK_DETAIL, "es"),
        ("Explain in detail how TCP congestion control works.", MetaKind.ASK_DETAIL, "en"),
        ("explain git rebase in depth", MetaKind.ASK_DETAIL, "en"),
        ("give me a detailed explanation of inflation", MetaKind.ASK_DETAIL, "en"),
        ("tell me in detail about black holes", MetaKind.ASK_DETAIL, "en"),
        ("Cuéntame más.", MetaKind.ASK_MORE, "es"),
        ("cuéntame más sobre eso", MetaKind.ASK_MORE, "es"),
        ("dame más detalles", MetaKind.ASK_MORE, "es"),
        ("explícamelo mejor", MetaKind.ASK_MORE, "es"),
        ("explícame eso en detalle", MetaKind.ASK_MORE, "es"),
        ("profundiza", MetaKind.ASK_MORE, "es"),
        ("Tell me more.", MetaKind.ASK_MORE, "en"),
        ("give me more details", MetaKind.ASK_MORE, "en"),
        ("explain it in detail", MetaKind.ASK_MORE, "en"),
        ("elaborate on that", MetaKind.ASK_MORE, "en"),
        ("cierra la respuesta", MetaKind.ANSWER_CLOSE, "es"),
        ("oculta la respuesta", MetaKind.ANSWER_CLOSE, "es"),
        ("close the answer", MetaKind.ANSWER_CLOSE, "en"),
        ("dismiss the answer panel", MetaKind.ANSWER_CLOSE, "en"),
        ("cierra la lista", MetaKind.ANSWER_CLOSE, "es"),
        ("cierra el panel", MetaKind.ANSWER_CLOSE, "es"),
        ("close the list", MetaKind.ANSWER_CLOSE, "en"),
        ("hide the panel", MetaKind.ANSWER_CLOSE, "en"),
    ],
)
def test_answer_phrases(text: str, kind: MetaKind, language: str) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert (result.meta, result.match.language) == (kind, language)


@pytest.mark.parametrize(
    ("text", "intent_id"),
    [
        # The daemon cannot know whether the panel is open: "eso" is still the window.
        ("cierra eso", "window_close"),
        ("close it", "window_close"),
        ("cierra la ventana", "window_close"),
        ("cierra la pestaña", "tab_close"),
        ("close the tab", "tab_close"),
        ("hazlo más detallado", "dictate_edit"),
        ("make it more detailed", "dictate_edit"),
        ("otra vez", "repeat"),
    ],
)
def test_phrases_near_an_answer_keep_their_own_intent(text: str, intent_id: str) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert result.match.intent.id == intent_id


DPMS_OFF = ("hyprctl", "dispatch", 'hl.dsp.dpms({ action = "disable" })')
DPMS_ON = ("hyprctl", "dispatch", 'hl.dsp.dpms({ action = "enable" })')
EXIT = ("hyprctl", "dispatch", "hl.dsp.exit()")
REBOOT = ("systemctl", "reboot")
POWEROFF = ("systemctl", "poweroff")


@pytest.mark.parametrize(
    ("text", "intent_id", "argv"),
    [
        ("apaga la pantalla", "screen_off", DPMS_OFF),
        ("apágame los monitores", "screen_off", DPMS_OFF),
        ("turn off the screen", "screen_off", DPMS_OFF),
        ("switch the displays off", "screen_off", DPMS_OFF),
        ("enciende la pantalla", "screen_on", DPMS_ON),
        ("despierta el monitor", "screen_on", DPMS_ON),
        ("turn on the screen", "screen_on", DPMS_ON),
        ("wake up the monitors", "screen_on", DPMS_ON),
        ("cierra la sesión", "logout", EXIT),
        ("sal de mi sesión", "logout", EXIT),
        ("log out", "logout", EXIT),
        ("sign me out", "logout", EXIT),
        ("end my session", "logout", EXIT),
        ("reinicia el ordenador", "reboot", REBOOT),
        ("Orfeo, reinicia el equipo", "reboot", REBOOT),
        ("reboot the computer", "reboot", REBOOT),
        ("restart the system", "reboot", REBOOT),
        ("reboot", "reboot", REBOOT),
        ("apaga el ordenador", "poweroff", POWEROFF),
        ("apaga la computadora", "poweroff", POWEROFF),
        ("shut down the computer", "poweroff", POWEROFF),
        ("turn the pc off", "poweroff", POWEROFF),
        ("shut down", "poweroff", POWEROFF),
        ("power off", "poweroff", POWEROFF),
    ],
)
def test_screen_and_session_phrases(text: str, intent_id: str, argv: tuple[str, ...]) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert (result.match.intent.id, result.argv) == (intent_id, argv)


@pytest.mark.parametrize(
    ("text", "intent_id"),
    [
        ("apaga el micro", "mic_mute"),
        ("bloquea la pantalla", "lock"),
        ("lock the session", "lock"),
        ("cierra la ventana", "window_close"),
        ("desactiva no molestar", "dnd_off"),
        ("apaga la palabra de activación", "wake_word_off"),
        ("recarga la página", "page_reload"),
        ("cierra firefox a la fuerza", "app_kill"),
    ],
)
def test_phrases_near_the_system_intents_keep_their_own_intent(text: str, intent_id: str) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert result.match.intent.id == intent_id


@pytest.mark.parametrize("text", ["apaga", "reinicia", "mata", "kill", "cierra firefox"])
def test_a_bare_verb_reaches_no_system_intent(text: str) -> None:
    assert interpret(text, MATCHER, handlers=BUILTINS.handlers) is None


def test_ending_the_session_or_killing_an_app_is_red_and_screen_off_is_undone() -> None:
    assert {i.id for i in CATALOG if i.risk == "red"} == {
        "app_kill",
        "logout",
        "reboot",
        "poweroff",
        "session_auto_on",
    }
    screen_off = CATALOG.get("screen_off")
    assert screen_off.risk == "yellow"
    assert isinstance(screen_off.undo, Command)
    assert screen_off.undo.render({}) == DPMS_ON
    assert CATALOG.get("screen_on").risk == "green"
    assert CATALOG.get("app_kill").action == Handler("orfeo.apps:kill")


@pytest.mark.parametrize(
    ("text", "app"),
    [
        ("mata kitty", "kitty.desktop"),
        ("mata los procesos de firefox", "firefox.desktop"),
        ("fuerza el cierre de files", "org.gnome.Nautilus.desktop"),
        ("kill kitty", "kitty.desktop"),
        ("force quit firefox", "firefox.desktop"),
        ("kill the processes of nautilus", "org.gnome.Nautilus.desktop"),
        ("force kitty to close", "kitty.desktop"),
    ],
)
def test_app_kill_phrases_name_the_app(text: str, app: str) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert (result.match.intent.id, result.match.slots) == ("app_kill", {"app": app})


def test_app_kill_without_a_window_that_names_its_process_kills_nothing() -> None:
    """The fake windows carry no pid, as a client Hyprland cannot place."""
    result = interpret("mata kitty", MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert (result.argv, result.failure) == (None, Failure("no window of kitty names its process"))


@pytest.mark.parametrize(
    ("text", "reply"),
    [
        ("¿cómo va el sistema?", "CPU 12 % · RAM 1,0/4,0 GB · encendido 1 h 1 min"),
        ("estado del sistema", "CPU 12 % · RAM 1,0/4,0 GB · encendido 1 h 1 min"),
        ("cuánta memoria queda", "CPU 12 % · RAM 1,0/4,0 GB · encendido 1 h 1 min"),
        ("system status", "CPU 12% · RAM 1.0/4.0 GB · up 1 h 1 min"),
        ("how's the computer doing", "CPU 12% · RAM 1.0/4.0 GB · up 1 h 1 min"),
        ("how much memory is left", "CPU 12% · RAM 1.0/4.0 GB · up 1 h 1 min"),
    ],
)
def test_system_status_replies_without_argv(text: str, reply: str) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert (result.match.intent.id, result.argv, result.reply) == ("system_status", None, reply)


@pytest.mark.parametrize(
    ("text", "reply"),
    [
        ("¿qué está usando tanta memoria?", "Más memoria: kitty 2,0 GB, firefox 1,0 GB"),
        ("qué consume la cpu", "Más CPU: firefox 30 %, kitty 10 %"),
        ("qué procesos usan más", "Más CPU: firefox 30 %, kitty 10 %"),
        ("muéstrame los procesos", "Más CPU: firefox 30 %, kitty 10 %"),
        ("los procesos que más consumen ram", "Más memoria: kitty 2,0 GB, firefox 1,0 GB"),
        ("what's eating my memory", "Top memory: kitty 2.0 GB, firefox 1.0 GB"),
        ("what is using the cpu", "Top CPU: firefox 30%, kitty 10%"),
        ("which apps use the most ram", "Top memory: kitty 2.0 GB, firefox 1.0 GB"),
        ("show me the top processes", "Top CPU: firefox 30%, kitty 10%"),
        ("top processes by memory", "Top memory: kitty 2.0 GB, firefox 1.0 GB"),
    ],
)
def test_process_list_replies_by_cpu_or_memory(text: str, reply: str) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert (result.match.intent.id, result.argv, result.reply) == ("process_list", None, reply)


@pytest.mark.parametrize(
    ("text", "intent_id", "slots"),
    [
        # As Parakeet wrote them (D-137): it rarely spells "Claude".
        (
            "Por favor una sesión de Cloud Code sobre el sistema Logs.",
            "session_open",
            {"title": "el sistema Logs"},
        ),
        (
            "Orfeo, abre una sesión de Clockcode sobre los logs del sistema.",
            "session_open",
            {"title": "los logs del sistema"},
        ),
        ("abre una sesión con Claude", "session_open", {}),
        ("open a Cloud Code session about the build", "session_open", {"title": "the build"}),
        ("habla con Clod", "session_open", {}),
        ("Termina la sesión de Cloud Code.", "session_end", {}),
        ("adiós Claude", "session_end", {}),
        ("end the Claude session", "session_end", {}),
        ("Termina la conversación.", "session_end", {}),
        ("cierra la conversación con Cloud Code", "session_end", {}),
        ("sal de la conversación", "session_end", {}),
        ("end the conversation", "session_end", {}),
        ("close this conversation with Claude", "session_end", {}),
        ("retoma la sesión de Cloud Code sobre los logs", "session_resume", {"title": "los logs"}),
        ("retoma la sesión", "session_resume", {}),
        ("resume the last session", "session_resume", {}),
        ("Retorna la sesión.", "session_resume", {}),
        ("resume la sesión", "session_resume", {}),
        ("reanuda la sesión de los logs", "session_resume", {"title": "los logs"}),
        ("Abre la última sesión con Cloud Code.", "session_resume", {}),
        ("open the last Cloud session", "session_resume", {}),
        ("open the last session with Claude", "session_resume", {}),
        ("Muestra la sesión con Cloud Code.", "session_show", {}),
        ("enséñame la conversación", "session_show", {}),
        ("show me the Claude session", "session_show", {}),
        ("show me Claude", "session_show", {}),
        ("Oculta la sesión.", "session_hide", {}),
        ("esconde la conversación con Clod", "session_hide", {}),
        ("cierra la ventana de la sesión", "session_hide", {}),
        ("hide the Claude Code session", "session_hide", {}),
        ("close the session window", "session_hide", {}),
        ("close the Claude session", "session_end", {}),
        ("Activa el modo auto.", "session_auto_on", {}),
        ("pon el modo automático con Cloud Code", "session_auto_on", {}),
        ("cambia al modo auto", "session_auto_on", {}),
        ("enable auto mode", "session_auto_on", {}),
        ("switch to auto mode", "session_auto_on", {}),
        ("Desactiva el modo auto.", "session_auto_off", {}),
        ("vuelve al modo normal", "session_auto_off", {}),
        ("sal del modo automático", "session_auto_off", {}),
        ("disable auto mode", "session_auto_off", {}),
        ("go back to default mode", "session_auto_off", {}),
        ("activa el modo no molestar", "dnd_on", {}),
        ("modo dictado", "dictate_start", {}),
        ("termina la sesión", "logout", {}),
        ("end the session", "logout", {}),
    ],
)
def test_voice_session_phrases(text: str, intent_id: str, slots: dict[str, str]) -> None:
    result = interpret(text, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert (result.match.intent.id, dict(result.match.slots)) == (intent_id, slots)


@pytest.mark.parametrize("phrase", ["termina la conversación", "end the conversation"])
def test_the_phrase_claude_is_told_to_suggest_ends_the_session(phrase: str) -> None:
    assert f'"{phrase}"' in VOICE_PROMPT
    result = interpret(phrase, MATCHER, handlers=BUILTINS.handlers)
    assert isinstance(result, Interpretation)
    assert result.match.intent.id == "session_end"


PROJECTS = build_builtins(
    APPS,
    FixedWindows([]),
    NO_CONFIG,
    config=lambda: Config(
        session=SessionSettings(
            None,
            (
                Project(name="demeteo", path="/p/demeteo", say=("dimitrio", "demetrio")),
                Project(name="my_app", path="/p/app"),
            ),
        )
    ),
)
PROJECT_MATCHER = build_matcher(build_catalog(builtins=PROJECTS), PROJECTS)


@pytest.mark.parametrize(
    ("text", "slots"),
    [
        # As Parakeet wrote it (D-137).
        ("Abre una sesión de Cloud Code en el proyecto Dimitrio.", {"project": "demeteo"}),
        ("sesión con Claude en proyecto demeteo", {"project": "demeteo"}),
        (
            "abre una sesión de Clockcode en el proyecto demetrio sobre los tests",
            {"project": "demeteo", "title": "los tests"},
        ),
        ("open a session with Claude in the my app project", {"project": "my_app"}),
        ("start a Cloud Code session in project Dimitrio", {"project": "demeteo"}),
        ("open a session with Cloud Code in project demeteo", {"project": "demeteo"}),
        (
            "open a claude session in the demeteo project about the build",
            {"project": "demeteo", "title": "the build"},
        ),
        ("abre una sesión con Claude", {}),
        ("open a Cloud Code session about the build", {"title": "the build"}),
    ],
)
def test_a_session_opens_in_a_project_said_as_configured(text: str, slots: dict[str, str]) -> None:
    result = interpret(text, PROJECT_MATCHER, handlers=PROJECTS.handlers)
    assert isinstance(result, Interpretation)
    assert (result.match.intent.id, dict(result.match.slots)) == ("session_open", slots)


@pytest.mark.parametrize(
    ("matcher", "text"),
    [
        (PROJECT_MATCHER, "abre una sesión de Cloud Code en el proyecto Zeus"),
        (MATCHER, "abre una sesión de Cloud Code en el proyecto Dimitrio"),
    ],
)
def test_a_project_not_configured_opens_no_session(matcher: IntentMatcher, text: str) -> None:
    result = interpret(text, matcher, handlers=PROJECTS.handlers)
    assert not isinstance(result, Interpretation) or result.match.intent.id != "session_open"


@pytest.mark.parametrize(
    ("text", "intent_id", "slots"),
    [
        ("Cambia a la sesión de Dimitrio.", "session_switch", {"project": "demeteo"}),
        ("pásate a demeteo", "session_switch", {"project": "demeteo"}),
        ("habla con demetrio", "session_switch", {"project": "demeteo"}),
        ("cambia a la sesión de los logs", "session_switch", {"title": "los logs"}),
        ("Cambia la sesión de Dimitrio.", "session_switch", {"project": "demeteo"}),
        ("cambia de sesión a demeteo", "session_switch", {"project": "demeteo"}),
        ("cambia la sesión sobre los logs", "session_switch", {"title": "los logs"}),
        ("Muestra la sesión de Dimitrio.", "session_show", {"project": "demeteo"}),
        ("enséñame la sesión de demeteo", "session_show", {"project": "demeteo"}),
        ("tráeme la sesión de demetrio", "session_show", {"project": "demeteo"}),
        ("show me the demeteo session", "session_show", {"project": "demeteo"}),
        ("show the session for dimitrio", "session_show", {"project": "demeteo"}),
        ("muestra la sesión de Claude", "session_show", {}),
        ("show me the claude session", "session_show", {}),
        ("switch to the Demeteo session", "session_switch", {"project": "demeteo"}),
        ("talk to dimitrio", "session_switch", {"project": "demeteo"}),
        ("switch to the session about the build", "session_switch", {"title": "the build"}),
        ("Cierra la sesión de Demeteo.", "session_close", {"project": "demeteo"}),
        ("cierra la sesión sobre los logs", "session_close", {"title": "los logs"}),
        ("close the demeteo session", "session_close", {"project": "demeteo"}),
        ("stop the session about the build", "session_close", {"title": "the build"}),
        ("¿Qué sesiones hay?", "session_list", {}),
        ("cuántas sesiones hay abiertas", "session_list", {}),
        ("what sessions are running?", "session_list", {}),
        ("list my sessions", "session_list", {}),
        ("¿Qué dijo Demeteo?", "session_said", {"project": "demeteo"}),
        ("qué respondió la sesión de dimitrio", "session_said", {"project": "demeteo"}),
        ("What did Demeteo say?", "session_said", {"project": "demeteo"}),
        ("tell me what demeteo said", "session_said", {"project": "demeteo"}),
        # Claude's own and the desktop's keep their phrases (D-137).
        ("cierra la sesión de Claude", "session_end", {}),
        ("termina la sesión con Claude", "session_end", {}),
        ("cierra la sesión", "logout", {}),
    ],
)
def test_running_sessions_are_named_switched_closed_listed_and_heard(
    text: str, intent_id: str, slots: dict[str, str]
) -> None:
    result = interpret(text, PROJECT_MATCHER, handlers=PROJECTS.handlers)
    assert isinstance(result, Interpretation)
    assert (result.match.intent.id, dict(result.match.slots)) == (intent_id, slots)


@pytest.mark.parametrize("text", ["qué dijo einstein", "what did the teacher say"])
def test_what_someone_said_is_no_sessions_unless_a_project_is_named(text: str) -> None:
    result = interpret(text, PROJECT_MATCHER, handlers=PROJECTS.handlers)
    assert not isinstance(result, Interpretation) or result.match.intent.id != "session_said"


@pytest.mark.parametrize(
    ("intent_id", "es", "en"),
    [
        ("logout", "¿Cerrar la sesión?", "Log out?"),
        ("reboot", "¿Reiniciar el equipo?", "Restart the computer?"),
        ("poweroff", "¿Apagar el equipo?", "Shut down the computer?"),
        (
            "session_auto_on",
            "¿Reiniciar la sesión de Claude Code en modo auto?",
            "Restart the Claude Code session in auto mode?",
        ),
    ],
)
def test_a_red_intent_without_slots_asks_in_words_in_each_language(
    intent_id: str, es: str, en: str
) -> None:
    intent = CATALOG.get(intent_id)
    assert (ask_text(intent, Language.ES, {}), ask_text(intent, Language.EN, {})) == (es, en)


def test_every_phrase_of_a_red_tool_says_a_word_that_asks_for_it() -> None:
    """D-245: a plan takes a red tool only then, so a phrase missing one is refused."""
    contrib = Path(__file__).parents[2] / "contrib"
    red = [
        intent
        for directory in (
            contrib / "demo-plugin",
            contrib / "plugins" / "mailspring",
            contrib / "plugins" / "demeteo",
        )
        for intent in YamlManifestDirectory(directory).load().intents
        if intent.risk is Risk.RED
    ]
    red += [i for i in CATALOG if i.risk is Risk.RED and never_a_tool(i) is None]
    assert {i.id for i in red} >= {"app_kill", "poweroff", "mail_trash", "demeteo_start"}
    unsaid = [
        (intent.id, said)
        for intent in red
        for phrases in (*intent.templates.values(), *intent.examples.values())
        for phrase in phrases
        for said in sample_sentence(
            parse_sentence(phrase.replace("{", "<").replace("}", ">")),
            expansion_rules={name: parse_sentence("x") for name in intent.slots},
        )
        if not intent.asked_in(said)
    ]
    assert unsaid == []


def test_play_is_the_one_intent_that_resumes_the_active_player() -> None:
    assert [intent.id for intent in CATALOG if resumes_player(intent)] == ["play"]
