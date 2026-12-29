"""`HyprctlClients` against a stub program; never the real hyprctl."""

from pathlib import Path

from orfeo.adapters.desktop.hyprctl_clients import HyprctlClients
from orfeo.application.ports import Failure, WindowsNow
from orfeo.domain.apps import Window
from orfeo.domain.desktop import OpenWindow


def stub(tmp_path: Path, stdout: str, status: int = 0) -> str:
    out = tmp_path / "out.txt"
    out.write_text(stdout, encoding="utf-8")
    program = tmp_path / "hyprctl"
    program.write_text(
        f"#!/bin/sh\n[ \"$1 $2\" = 'clients -j' ] || exit 9\ncat '{out}'\nexit {status}\n",
        encoding="utf-8",
    )
    program.chmod(0o755)
    return str(program)


def test_lists_each_client_with_its_class_and_address(tmp_path: Path) -> None:
    clients = (
        '[{"class": "kitty", "address": "0x5637a1", "title": "x"},'
        ' {"class": "firefox", "address": "0xBEEF"}, {"class": "", "address": "0x2"},'
        ' {"class": "zen"}, {"pid": 1}]'
    )
    assert HyprctlClients(stub(tmp_path, clients)).windows() == [
        Window(window_class="kitty", address="0x5637a1"),
        Window(window_class="firefox", address="0xBEEF"),
    ]


def test_the_most_recently_focused_window_comes_first(tmp_path: Path) -> None:
    clients = (
        '[{"class": "kitty", "address": "0x1", "focusHistoryID": 2},'
        ' {"class": "zen", "address": "0x2"},'
        ' {"class": "zen", "address": "0x3", "focusHistoryID": 0},'
        ' {"class": "kitty", "address": "0x4", "focusHistoryID": 1}]'
    )
    windows = HyprctlClients(stub(tmp_path, clients)).windows()
    assert not isinstance(windows, Failure)
    assert [w.address for w in windows] == [
        "0x3",
        "0x4",
        "0x1",
        "0x2",
    ]


def test_a_client_whose_address_is_not_hex_is_skipped(tmp_path: Path) -> None:
    clients = (
        '[{"class": "evil", "address": "0x1\\" }) hl.exec_cmd(\\"x"},'
        ' {"class": "kitty", "address": 7}, {"class": "zen", "address": "0x3"}]'
    )
    assert HyprctlClients(stub(tmp_path, clients)).windows() == [
        Window(window_class="zen", address="0x3")
    ]


def test_unreadable_output_is_a_failure(tmp_path: Path) -> None:
    result = HyprctlClients(stub(tmp_path, "not json")).windows()
    assert isinstance(result, Failure)
    assert "unreadable client list" in result.message


def test_non_list_output_is_a_failure(tmp_path: Path) -> None:
    program = stub(tmp_path, '{"class": "kitty"}')
    assert HyprctlClients(program).windows() == Failure(
        f"{program}: client list is not a JSON array"
    )


def test_failing_or_missing_program_is_a_failure(tmp_path: Path) -> None:
    program = stub(tmp_path, "[]", status=1)
    assert HyprctlClients(program).windows() == Failure(f"{program}: exit status 1")
    assert HyprctlClients("orfeo-no-such-hyprctl").windows() == Failure(
        "orfeo-no-such-hyprctl: program not found"
    )


def active_stub(tmp_path: Path, stdout: str) -> str:
    out = tmp_path / "active.txt"
    out.write_text(stdout, encoding="utf-8")
    program = tmp_path / "hyprctl-active"
    program.write_text(
        f"#!/bin/sh\n[ \"$1 $2\" = 'activewindow -j' ] || exit 9\ncat '{out}'\n",
        encoding="utf-8",
    )
    program.chmod(0o755)
    return str(program)


def test_the_focused_window_comes_from_activewindow(tmp_path: Path) -> None:
    program = active_stub(tmp_path, '{"class": "xfreerdp", "address": "0x5f3a", "title": "W"}')
    assert HyprctlClients(program).focused() == Window(window_class="xfreerdp", address="0x5f3a")


def test_no_focused_window_is_none(tmp_path: Path) -> None:
    assert HyprctlClients(active_stub(tmp_path, "{}")).focused() is None


def test_an_unreadable_focused_window_is_a_failure(tmp_path: Path) -> None:
    result = HyprctlClients(active_stub(tmp_path, "nope")).focused()
    assert isinstance(result, Failure)
    assert "unreadable active window" in str(result)


def test_a_failing_hyprctl_has_no_focused_window(tmp_path: Path) -> None:
    program = stub(tmp_path, "", status=1)
    assert HyprctlClients(program).focused() == Failure(f"{program}: exit status 9")


def test_each_window_names_its_process_when_hyprland_knows_it(tmp_path: Path) -> None:
    clients = (
        '[{"class": "kitty", "address": "0x1", "pid": 4242},'
        ' {"class": "zen", "address": "0x2", "pid": -1},'
        ' {"class": "zen", "address": "0x3", "pid": "7"},'
        ' {"class": "zen", "address": "0x4", "pid": true}]'
    )
    assert HyprctlClients(stub(tmp_path, clients)).windows() == [
        Window(window_class="kitty", address="0x1", pid=4242),
        Window(window_class="zen", address="0x2"),
        Window(window_class="zen", address="0x3"),
        Window(window_class="zen", address="0x4"),
    ]


def desktop_stub(tmp_path: Path, clients: str, active: str) -> str:
    (tmp_path / "clients").write_text(clients, encoding="utf-8")
    (tmp_path / "activewindow").write_text(active, encoding="utf-8")
    program = tmp_path / "hyprctl"
    program.write_text(f'#!/bin/sh\n[ "$2" = -j ] || exit 9\ncat \'{tmp_path}\'/"$1"\n')
    program.chmod(0o755)
    return str(program)


CLIENTS = (
    '[{"class": "kitty", "title": "~", "workspace": {"id": 1, "name": "1"}, "focusHistoryID": 1},'
    ' {"class": "zen", "title": "News", "workspace": {"id": 3, "name": "3"}, "focusHistoryID": 0},'
    ' {"class": "", "title": "", "workspace": {"id": 3, "name": "3"}}, {"class": "odd"}]'
)
OPEN = [OpenWindow("zen", "3", "News"), OpenWindow("kitty", "1", "~")]


def test_open_windows_have_their_title_and_workspace(tmp_path: Path) -> None:
    active = '{"class": "zen", "title": "News", "workspace": {"id": 3, "name": "3"}}'
    found = HyprctlClients(desktop_stub(tmp_path, CLIENTS, active)).open_windows()
    assert found == WindowsNow(OPEN[0], OPEN)


def test_an_empty_workspace_has_no_window_in_focus(tmp_path: Path) -> None:
    """The last window focused still ranks first in `clients`: it is not in focus."""
    found = HyprctlClients(desktop_stub(tmp_path, CLIENTS, "{}")).open_windows()
    assert found == WindowsNow(None, OPEN)


def test_open_windows_unreadable_are_a_failure(tmp_path: Path) -> None:
    assert isinstance(
        HyprctlClients(desktop_stub(tmp_path, CLIENTS, "not json")).open_windows(), Failure
    )
    assert isinstance(HyprctlClients(desktop_stub(tmp_path, "{}", "{}")).open_windows(), Failure)
