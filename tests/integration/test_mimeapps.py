from pathlib import Path

import pytest

from orfeo.adapters.desktop.mimeapps import MimeAppsBrowser, xdg_mimeapps_lists
from tests.fakes import FIREFOX, KITTY, FixedApps

ZEN_GONE = "[Default Applications]\nx-scheme-handler/https=zen.desktop;firefox.desktop;\n"


def mimeapps(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_the_first_installed_https_handler_is_the_browser(tmp_path: Path) -> None:
    lists = [mimeapps(tmp_path / "user.list", ZEN_GONE)]
    assert MimeAppsBrowser(FixedApps(FIREFOX, KITTY), lists).browser() == FIREFOX


def test_an_earlier_list_wins_and_other_sections_and_schemes_are_ignored(
    tmp_path: Path,
) -> None:
    lines = (
        "[Added Associations]",
        "x-scheme-handler/https=kitty.desktop;",
        "[Default Applications]",
        "x-scheme-handler/http=kitty.desktop",
        "x-scheme-handler/https = firefox.desktop",
    )
    user = mimeapps(tmp_path / "user.list", "\n".join(lines) + "\n")
    system = mimeapps(
        tmp_path / "system.list", "[Default Applications]\nx-scheme-handler/https=kitty.desktop\n"
    )
    assert MimeAppsBrowser(FixedApps(FIREFOX, KITTY), [user, system]).browser() == FIREFOX


def test_missing_unreadable_or_unset_lists_name_no_browser(tmp_path: Path) -> None:
    unset = mimeapps(tmp_path / "unset.list", "[Default Applications]\ntext/html=kitty.desktop\n")
    binary = tmp_path / "binary.list"
    binary.write_bytes(b"\xff\xfe")
    lists = [tmp_path / "missing.list", binary, unset]
    assert MimeAppsBrowser(FixedApps(FIREFOX, KITTY), lists).browser() is None


def test_lists_follow_the_xdg_lookup_order(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", "/c")
    monkeypatch.setenv("XDG_CONFIG_DIRS", "/etc/xdg")
    monkeypatch.setenv("XDG_DATA_HOME", "/d")
    monkeypatch.setenv("XDG_DATA_DIRS", "/usr/share")
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "Hyprland")
    assert xdg_mimeapps_lists() == [
        Path("/c/hyprland-mimeapps.list"),
        Path("/c/mimeapps.list"),
        Path("/etc/xdg/hyprland-mimeapps.list"),
        Path("/etc/xdg/mimeapps.list"),
        Path("/d/applications/hyprland-mimeapps.list"),
        Path("/d/applications/mimeapps.list"),
        Path("/usr/share/applications/hyprland-mimeapps.list"),
        Path("/usr/share/applications/mimeapps.list"),
    ]
