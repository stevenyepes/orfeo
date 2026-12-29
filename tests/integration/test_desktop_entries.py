from pathlib import Path

import pytest

from orfeo.adapters.desktop.desktop_entries import DesktopEntries, xdg_application_dirs
from orfeo.domain.apps import App


def entry(root: Path, rel: str, *lines: str, kind: str = "Application") -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    body = ["[Desktop Entry]", f"Type={kind}", *lines]
    path.write_text("\n".join(body) + "\n", encoding="utf-8")


@pytest.fixture
def dirs(tmp_path: Path) -> tuple[Path, Path]:
    return tmp_path / "home/applications", tmp_path / "system/applications"


def test_names_localized_names_and_id_stem_map_to_the_desktop_id(
    dirs: tuple[Path, Path],
) -> None:
    home, _ = dirs
    entry(
        home,
        "org.gnome.Nautilus.desktop",
        "# a comment",
        "Name=Files",
        "Name[es]=Archivos",
        "Name[en]=File   Manager",
        "Name[de]=Dateien",
        "StartupWMClass=org.gnome.Nautilus",
        "[Desktop Action new-window]",
        "Name=New Window",
    )
    apps = DesktopEntries([home])
    nautilus = "org.gnome.Nautilus.desktop"
    assert apps.values() == {
        "files": nautilus,
        "archivos": nautilus,
        "file manager": nautilus,
        "nautilus": nautilus,
    }
    assert apps.app(nautilus) == App(
        desktop_id=nautilus, name="Files", wm_class="org.gnome.Nautilus"
    )


def test_earlier_directory_wins_even_when_it_hides_the_app(dirs: tuple[Path, Path]) -> None:
    home, system = dirs
    entry(home, "firefox.desktop", "Name=Firefox Nightly")
    entry(system, "firefox.desktop", "Name=Firefox")
    entry(home, "steam.desktop", "Name=Steam", "Hidden=true")
    entry(system, "steam.desktop", "Name=Steam")
    apps = DesktopEntries([home, system])
    assert apps.values() == {"firefox nightly": "firefox.desktop", "firefox": "firefox.desktop"}
    assert apps.app("steam.desktop") is None


def test_hidden_nodisplay_and_non_applications_are_skipped(dirs: tuple[Path, Path]) -> None:
    home, _ = dirs
    entry(home, "a.desktop", "Name=Alpha", "NoDisplay=true")
    entry(home, "b.desktop", "Name=Beta", "Hidden=true")
    entry(home, "c.desktop", "Name=Gamma", kind="Link")
    entry(home, "d.desktop", "Comment=no name")
    entry(home, "-evil.desktop", "Name=Evil")
    assert DesktopEntries([home]).values() == {}


def test_subdirectory_becomes_part_of_the_desktop_id(dirs: tuple[Path, Path]) -> None:
    home, _ = dirs
    entry(home, "kde4/kate.desktop", "Name=Kate")
    apps = DesktopEntries([home])
    assert apps.values() == {"kate": "kde4-kate.desktop", "kde4-kate": "kde4-kate.desktop"}
    assert apps.app("kde4-kate.desktop") is not None


def test_a_phrase_two_apps_share_is_dropped(dirs: tuple[Path, Path]) -> None:
    home, _ = dirs
    entry(home, "org.kde.dolphin.desktop", "Name=Files")
    entry(home, "org.gnome.Nautilus.desktop", "Name=Files")
    assert DesktopEntries([home]).values() == {
        "dolphin": "org.kde.dolphin.desktop",
        "nautilus": "org.gnome.Nautilus.desktop",
    }


@pytest.mark.parametrize("name", ["Calc (LibreOffice)", "A|B", "Edit[or]", "<x>", "{y}", "   "])
def test_phrases_with_template_syntax_or_nothing_are_dropped(
    dirs: tuple[Path, Path], name: str
) -> None:
    home, _ = dirs
    entry(home, "app.desktop", "Name=App", f"Name[es]={name}", f"Name[en]={name}")
    assert DesktopEntries([home]).values() == {"app": "app.desktop"}


def test_escapes_are_decoded_and_missing_dirs_ignored(dirs: tuple[Path, Path]) -> None:
    home, system = dirs
    entry(home, "x.desktop", r"Name=Big\sApp")
    assert DesktopEntries([system, home]).values() == {"big app": "x.desktop", "x": "x.desktop"}


def test_xdg_dirs_come_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", "/h")
    monkeypatch.setenv("XDG_DATA_DIRS", "/a:/b")
    assert xdg_application_dirs() == [
        Path("/h/applications"),
        Path("/a/applications"),
        Path("/b/applications"),
    ]
    monkeypatch.delenv("XDG_DATA_DIRS")
    assert xdg_application_dirs()[1:] == [
        Path("/usr/local/share/applications"),
        Path("/usr/share/applications"),
    ]


def test_the_program_is_read_from_exec_and_a_wrapper_names_none(dirs: tuple[Path, Path]) -> None:
    """D-135: a link on a workspace runs the program itself with `--new-window`; an
    action's Exec, in a group of its own, is never read."""
    home, _ = dirs
    entry(
        home,
        "zen.desktop",
        "Name=Zen Browser",
        "Exec=/opt/zen-browser-bin/zen-bin %u",
        "StartupWMClass=zen",
        "[Desktop Action new-private-window]",
        "Exec=/opt/zen-browser-bin/zen-bin --private-window %u",
    )
    entry(home, "flatfox.desktop", "Name=Flatfox", "Exec=env MOZ_X=1 firefox %u")
    apps = DesktopEntries([home])
    assert apps.app("zen.desktop") == App(
        desktop_id="zen.desktop",
        name="Zen Browser",
        wm_class="zen",
        program="/opt/zen-browser-bin/zen-bin",
    )
    flatfox = apps.app("flatfox.desktop")
    assert flatfox is not None
    assert flatfox.program is None


def test_orfeos_own_entry_opens_its_app_by_name_and_owns_its_window() -> None:
    apps = DesktopEntries([Path(__file__).parents[2] / "contrib" / "app"])
    assert apps.values()["orfeo"] == "dev.orfeo.App.desktop"
    app = apps.app("dev.orfeo.App.desktop")
    assert app is not None
    assert app.owns("dev.orfeo.App")
