import pytest

from orfeo.domain.apps import (
    App,
    Kill,
    Window,
    exec_program,
    focus_argv,
    key_argv,
    kill_plan,
    kill_text,
    open_argv,
    open_on_argvs,
    paste_argvs,
    tap_argvs,
    window_close_argv,
    workspace_argv,
)
from orfeo.domain.errors import AppError
from orfeo.domain.language import Language
from tests.fakes import FIREFOX, NAUTILUS, open_windows


def focus(address: str) -> tuple[str, ...]:
    return ("hyprctl", "dispatch", f'hl.dsp.focus({{ window = "address:{address}" }})')


@pytest.mark.parametrize(
    ("app", "window_class"),
    [
        (FIREFOX, "firefox"),
        (FIREFOX, "Firefox"),
        (NAUTILUS, "org.gnome.Nautilus"),
        (NAUTILUS, "nautilus"),
        (App(desktop_id="code.desktop", name="Code", wm_class="Code-OSS"), "code-oss"),
    ],
)
def test_app_owns_windows_by_wm_class_desktop_id_or_its_last_component(
    app: App, window_class: str
) -> None:
    assert app.owns(window_class)


@pytest.mark.parametrize("window_class", ["firefox-esr", "fire", "org.mozilla.firefox", ""])
def test_app_does_not_own_other_classes(window_class: str) -> None:
    assert not FIREFOX.owns(window_class)


@pytest.mark.parametrize("desktop_id", ["-x.desktop", "firefox", "a b.desktop", ".desktop"])
def test_unusable_desktop_ids_are_rejected(desktop_id: str) -> None:
    with pytest.raises(AppError):
        App(desktop_id=desktop_id, name="x")


@pytest.mark.parametrize("address", ["0x563797b3d560", "0xABCdef0", "0x1"])
def test_window_addresses_are_hex(address: str) -> None:
    assert Window(window_class="kitty", address=address).address == address


@pytest.mark.parametrize(
    "address",
    ["", "0x", "563797b3d560", "0xg1", '0x1" }) hl.exec_cmd("x', "0x1 ", " 0x1", "0x1\n"],
)
def test_anything_but_a_hex_address_is_rejected(address: str) -> None:
    with pytest.raises(AppError):
        Window(window_class="kitty", address=address)


def test_focus_targets_the_first_owned_window_by_address() -> None:
    windows = open_windows("kitty", "firefox", "firefox")
    assert focus_argv(FIREFOX, windows) == focus("0x2")


@pytest.mark.parametrize("window_class", ['c" }) hl.exec_cmd("rm', "c\\", 'c\\"', "c'"])
def test_a_window_class_never_reaches_the_argv(window_class: str) -> None:
    app = App(desktop_id="c.desktop", name="C", wm_class=window_class)
    argv = focus_argv(app, [Window(window_class=window_class, address="0xbeef")])
    assert argv == focus("0xbeef")


def test_a_window_is_closed_by_its_address_not_killed() -> None:
    window = Window(window_class='c" }) hl.exec_cmd("rm', address="0xbeef")
    assert window_close_argv(window) == (
        "hyprctl",
        "dispatch",
        'hl.dsp.window.close({ window = "address:0xbeef" })',
    )


def test_focus_without_a_window_is_none() -> None:
    assert focus_argv(FIREFOX, open_windows("kitty")) is None


@pytest.mark.parametrize(
    ("running", "new_window", "argv"),
    [
        (("kitty", "firefox"), False, focus("0x2")),
        (("kitty",), False, ("gtk-launch", "firefox.desktop")),
        (("firefox",), True, ("gtk-launch", "firefox.desktop")),
        ((), True, ("gtk-launch", "firefox.desktop")),
    ],
)
def test_open_focuses_a_running_app_unless_a_new_window_is_asked(
    running: tuple[str, ...], new_window: bool, argv: tuple[str, ...]
) -> None:
    assert open_argv(FIREFOX, open_windows(*running), new_window=new_window) == argv


SWITCH_3 = ("hyprctl", "dispatch", "hl.dsp.focus({ workspace = 3 })")


@pytest.mark.parametrize(
    ("running", "new_window", "argvs"),
    [
        (("kitty",), False, (SWITCH_3, ("gtk-launch", "firefox.desktop"))),
        (("kitty", "firefox"), False, (focus("0x2"),)),
        (("firefox",), True, (SWITCH_3, ("gtk-launch", "firefox.desktop"))),
    ],
)
def test_open_on_switches_then_launches_unless_a_running_app_is_focused(
    running: tuple[str, ...], new_window: bool, argvs: tuple[tuple[str, ...], ...]
) -> None:
    windows = open_windows(*running)
    assert open_on_argvs(FIREFOX, windows, 3, new_window=new_window) == argvs


def test_a_workspace_number_reaches_lua_as_a_plain_number() -> None:
    assert workspace_argv(True) == ("hyprctl", "dispatch", "hl.dsp.focus({ workspace = 1 })")


@pytest.mark.parametrize("workspace", [0, -1])
def test_a_workspace_below_one_is_refused(workspace: int) -> None:
    with pytest.raises(AppError):
        _ = open_on_argvs(FIREFOX, (), workspace, new_window=True)


def test_a_key_event_goes_to_one_window_by_its_address() -> None:
    window = Window(window_class="xfreerdp", address="0x5f3a")
    assert key_argv(window, "v", "down", "CTRL") == (
        "hyprctl",
        "dispatch",
        'hl.dsp.send_key_state({ mods = "CTRL", key = "v", state = "down",'
        + ' window = "address:0x5f3a" })',
    )


def test_a_paste_presses_ctrl_as_a_key_of_its_own() -> None:
    window = Window(window_class="xfreerdp", address="0x1")
    assert paste_argvs(window) == [
        key_argv(window, "Control_L", "down"),
        key_argv(window, "v", "down", "CTRL"),
        key_argv(window, "v", "up", "CTRL"),
        key_argv(window, "Control_L", "up"),
    ]
    assert tap_argvs(window, "Return") == [
        key_argv(window, "Return", "down"),
        key_argv(window, "Return", "up"),
    ]


@pytest.mark.parametrize(
    ("mods", "key", "state"),
    [
        ("CTRL", 'v" }) hl.dsp.exit() --', "down"),
        ('CTRL"', "v", "down"),
        ("CTRL", "", "down"),
        ("ctrl+shift", "v", "down"),
        ("CTRL", "v", "repeat"),
    ],
)
def test_a_key_event_never_splices_anything_but_names_into_lua(
    mods: str, key: str, state: str
) -> None:
    with pytest.raises(AppError):
        _ = key_argv(Window(window_class="xfreerdp", address="0x1"), key, state, mods)


def kill(address: str) -> tuple[str, ...]:
    return ("hyprctl", "dispatch", f'hl.dsp.window.kill({{ window = "address:{address}" }})')


def window(window_class: str, address: str, pid: int | None) -> Window:
    return Window(window_class=window_class, address=address, pid=pid)


def test_kill_takes_each_process_of_the_app_once_through_its_first_window() -> None:
    windows = [
        window("firefox", "0x1", 400),
        window("kitty", "0x2", 500),
        window("firefox", "0x3", 400),
        window("firefox", "0x4", 401),
    ]
    assert kill_plan(FIREFOX, windows) == Kill(FIREFOX, (400, 401), 3, (kill("0x1"), kill("0x4")))


def test_kill_counts_and_names_every_window_its_processes_take() -> None:
    gmail = App(desktop_id="chrome-abc-Default.desktop", name="Gmail", wm_class="crx_abc")
    windows = [
        window("google-chrome", "0x1", 500),
        window("crx_abc", "0x2", 500),
        window("google-chrome", "0x3", 500),
        window("kitty", "0x4", 600),
    ]
    assert kill_plan(gmail, windows) == Kill(
        gmail, (500,), 3, (kill("0x2"),), others=("google-chrome",)
    )


def test_kill_never_targets_a_window_whose_process_is_unknown_or_everyone() -> None:
    windows = [
        window("firefox", "0x1", None),
        window("firefox", "0x2", -1),
        window("firefox", "0x3", 1),
        window("firefox", "0x4", 0),
        window("firefox", "0x5", 77),
    ]
    assert kill_plan(FIREFOX, windows) == Kill(FIREFOX, (77,), 1, (kill("0x5"),))


def test_kill_with_only_unknown_processes_is_refused() -> None:
    with pytest.raises(AppError, match="no window of Firefox names its process"):
        _ = kill_plan(FIREFOX, [window("firefox", "0x1", None), window("firefox", "0x2", -1)])


def test_kill_of_an_app_without_a_window_is_none() -> None:
    assert kill_plan(FIREFOX, [window("kitty", "0x1", 9)]) is None


def test_the_kill_says_what_it_kills_in_the_language_asked() -> None:
    two = Kill(FIREFOX, (400, 401), 3, (kill("0x1"), kill("0x4")))
    assert kill_text(two, Language.ES) == (
        "Firefox: mata 2 procesos (pid 400, 401) con 3 ventanas, sin esperar: "
        + "lo no guardado se pierde"
    )
    one = Kill(FIREFOX, (77,), 1, (kill("0x5"),))
    assert kill_text(one, Language.EN) == (
        "Firefox: kills 1 process (pid 77) with 1 window, without waiting: unsaved work is lost"
    )
    shared = Kill(FIREFOX, (500,), 3, (kill("0x2"),), others=("google-chrome", "kitty"))
    assert kill_text(shared, Language.EN) == (
        "Firefox: kills 1 process (pid 500) with 3 windows, also of google-chrome, kitty, "
        + "without waiting: unsaved work is lost"
    )
    assert kill_text(shared, Language.ES) == (
        "Firefox: mata 1 proceso (pid 500) con 3 ventanas, también de google-chrome, kitty, "
        + "sin esperar: lo no guardado se pierde"
    )


@pytest.mark.parametrize(
    ("command", "program"),
    [
        ("/usr/lib/firefox/firefox %u", "/usr/lib/firefox/firefox"),
        ("/opt/zen-browser-bin/zen-bin %u", "/opt/zen-browser-bin/zen-bin"),
        ("/usr/bin/google-chrome-stable %U", "/usr/bin/google-chrome-stable"),
        ("chromium %U", "chromium"),
        ("librewolf", "librewolf"),
        ('"/opt/brave.com/brave/brave" %U', "/opt/brave.com/brave/brave"),
        ("  brave   %U  %i ", "brave"),
    ],
)
def test_the_program_is_the_first_word_of_exec_with_field_codes_dropped(
    command: str, program: str
) -> None:
    """D-135: what a link on a workspace runs with `--new-window`."""
    assert exec_program(command) == program


@pytest.mark.parametrize(
    "command",
    [
        "",
        "env MOZ_ENABLE_WAYLAND=1 firefox %u",
        "/usr/bin/flatpak run --branch=stable org.mozilla.firefox @@u %u @@",
        "firefox --private-window %u",
        "-firefox %u",
        "--new-window %u",
        "bin/firefox %u",
        "./firefox %u",
        "sh -c 'firefox %u'",
        '"/opt/my browser/bin" %u',
        '"/usr/bin/firefox %u',
        "/ %u",
    ],
)
def test_exec_with_anything_but_a_plain_program_and_field_codes_names_none(
    command: str,
) -> None:
    """A wrapper's first word is not the app, an option is never argv[0], a relative
    path depends on where Orfeo runs, and an open quote is no command."""
    assert exec_program(command) is None


@pytest.mark.parametrize(
    "program", ["-x", "--new-window", "bin/firefox", "fire fox", "/a\tb", "/usr/bin/fire\x00fox"]
)
def test_an_app_refuses_a_program_that_is_no_plain_name_or_absolute_path(program: str) -> None:
    with pytest.raises(AppError):
        _ = App(desktop_id="x.desktop", name="X", program=program)
