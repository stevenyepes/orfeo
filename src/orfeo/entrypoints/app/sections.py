"""The sidebar's sections (D-210, D-213): each a page module under `ui/pages/`, so a
later phase adds its module and one line here. A section without a module shows that
it comes in a later phase."""

from dataclasses import dataclass
from enum import StrEnum


class Group(StrEnum):
    MAIN = "main"
    SETTINGS = "settings"


@dataclass(frozen=True, slots=True)
class Section:
    id: str
    """Its title's key is `section.<id>`."""
    group: Group
    icon: str
    """A symbolic icon of the icon theme."""
    module: str | None = None
    """Its page: `orfeo.entrypoints.app.ui.pages.<module>`, whose `build` makes it."""


SECTIONS: tuple[Section, ...] = (
    Section("home", Group.MAIN, "go-home-symbolic", "home"),
    Section("chat", Group.MAIN, "chat-message-new-symbolic", "chat"),
    Section("inbox", Group.MAIN, "mail-send-receive-symbolic", "inbox"),
    Section("tasks", Group.MAIN, "checkbox-checked-symbolic", "tasks"),
    Section("reminders", Group.MAIN, "alarm-symbolic", "reminders"),
    Section("notes", Group.MAIN, "document-edit-symbolic"),
    Section("mail", Group.MAIN, "mail-unread-symbolic"),
    Section("models", Group.SETTINGS, "system-run-symbolic", "models"),
    Section("providers", Group.SETTINGS, "network-server-symbolic", "providers"),
    Section("plugins", Group.SETTINGS, "application-x-addon-symbolic", "plugins"),
    Section("privacy", Group.SETTINGS, "security-high-symbolic"),
    Section("voice", Group.SETTINGS, "audio-input-microphone-symbolic"),
)

FIRST = "home"
"""The section the window opens on (D-214)."""


def section(section_id: str) -> Section:
    return next(found for found in SECTIONS if found.id == section_id)
