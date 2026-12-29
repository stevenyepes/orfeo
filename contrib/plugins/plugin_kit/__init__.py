"""What Orfeo's data plugins share (D-155), standard library only.

A handler in `contrib/plugins/<name>/handler.py` runs with its own directory as the
working directory and on `sys.path`, so it finds this package by putting the parent
first:

    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

    from plugin_kit import Request, reply, serve  # noqa: E402 - found through the line above
"""

from plugin_kit.answer import MAX_SOURCES, PluginError, Request, Source, error, reply, serve
from plugin_kit.fallback import AllFailed, Answered, Attempt, Deadline, first_answer
from plugin_kit.spoken import BOGOTA, as_of, number, today
from plugin_kit.web import USER_AGENT, VERSION, FetchError, Opener, get_json, post_json

__all__ = [
    "BOGOTA",
    "MAX_SOURCES",
    "USER_AGENT",
    "VERSION",
    "AllFailed",
    "Answered",
    "Attempt",
    "Deadline",
    "FetchError",
    "Opener",
    "PluginError",
    "Request",
    "Source",
    "as_of",
    "error",
    "first_answer",
    "get_json",
    "number",
    "post_json",
    "reply",
    "serve",
    "today",
]
