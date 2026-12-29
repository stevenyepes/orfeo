from orfeo.application.feedback import Presence, UnlessWatched
from orfeo.application.ports import Failure
from tests.fakes import ScriptedNotifier


def test_without_a_ui_toasts_go_through_failures_included() -> None:
    inner = ScriptedNotifier(None, Failure("notify-send: program not found"))
    notifier = UnlessWatched(inner, Presence())
    assert notifier.notify("Orfeo", "Ran mute") is None
    assert notifier.notify("Orfeo", "Ran lock") == Failure("notify-send: program not found")
    assert inner.calls == [("Orfeo", "Ran mute"), ("Orfeo", "Ran lock")]


def test_while_a_ui_watches_no_toast_is_shown_and_none_failed() -> None:
    presence = Presence()
    notifier = UnlessWatched(ScriptedNotifier(), presence)
    with presence.watching():
        assert presence.watched
        assert notifier.notify("Orfeo", "Ran mute") is None


def test_toasts_resume_only_when_the_last_ui_leaves() -> None:
    presence = Presence()
    inner = ScriptedNotifier(None)
    notifier = UnlessWatched(inner, presence)
    with presence.watching():
        with presence.watching():
            pass
        assert notifier.notify("Orfeo", "while one is left") is None
    assert not presence.watched
    assert notifier.notify("Orfeo", "after") is None
    assert inner.calls == [("Orfeo", "after")]
