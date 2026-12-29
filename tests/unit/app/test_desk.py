"""The window's state without its widgets (D-213): every request through the socket,
the daemon's verdict kept as it said it, and a key let go of once in the keyring."""

import asyncio
from collections.abc import Coroutine

import pytest

from orfeo.adapters.ipc.async_client import Connected, Disconnected, Event
from orfeo.adapters.ipc.protocol import Json
from orfeo.application.ports import Failure
from orfeo.entrypoints.app.desk import Changed, Desk, Verdict
from orfeo.entrypoints.app.providers_model import NewProvider
from orfeo.entrypoints.app.strings import Lang, Strings
from tests.unit.app.answers import CONFIG_GET, PLUGINS, PROFILE, STATUS, Daemon, Reply

EDIT: list[Json] = [{"op": "set", "path": "layers.slot.model", "value": "qwen3"}]


def run[T](coroutine: Coroutine[None, None, T]) -> T:
    return asyncio.run(coroutine)


def desk_of(daemon: Daemon) -> tuple[Desk, list[Changed]]:
    desk = Desk(daemon, Strings(Lang.ES))
    told: list[Changed] = []
    _ = desk.listen(told.append)
    return desk, told


def refreshed() -> tuple[tuple[dict[str, Json], Reply], ...]:
    return (
        ({"cmd": "config_get"}, CONFIG_GET),
        ({"cmd": "plugins"}, PLUGINS),
        ({"cmd": "status"}, STATUS),
        ({"cmd": "profile"}, PROFILE),
    )


def test_a_refresh_reads_the_settings_the_plugins_and_the_daemon_s_state() -> None:
    daemon = Daemon(*refreshed())
    desk, told = desk_of(daemon)
    run(desk.refresh())
    daemon.done()
    assert desk.snapshot is not None
    assert desk.snapshot.profiles == ("default", "gaming")
    assert desk.state.up
    assert desk.profiles.names == ("default", "gaming")
    assert set(told) == {Changed.SETTINGS, Changed.PLUGINS, Changed.STATUS}


def test_a_daemon_that_does_not_answer_is_said_as_such() -> None:
    down = Failure("the daemon is not running")
    daemon = Daemon(
        ({"cmd": "config_get"}, down),
        ({"cmd": "plugins"}, {"ok": False, "error": "this daemon has no settings to change"}),
        ({"cmd": "status"}, down),
        ({"cmd": "profile"}, down),
    )
    desk, _ = desk_of(daemon)
    run(desk.refresh())
    assert desk.snapshot is None
    assert desk.settings_error == "the daemon is not running"
    assert desk.plugins_error == "this daemon has no settings to change"
    assert not desk.state.up
    assert desk.profiles.active is None


def test_a_change_with_problems_is_checked_and_never_set() -> None:
    problems = ["x: layers.slot.model: must not be empty"]
    daemon = Daemon(
        *refreshed(),
        (
            {"cmd": "config_check", "edit": EDIT},
            {"ok": True, "valid": False, "problems": problems, "warnings": ["w"]},
        ),
    )
    desk, told = desk_of(daemon)
    run(desk.refresh())
    desk.set("layers.slot.model", "qwen3")
    verdict = run(desk.apply())
    daemon.done()
    assert verdict == Verdict(tuple(problems), ("w",))
    assert desk.verdict == verdict
    assert len(desk.draft) == 1
    assert Changed.VERDICT in told


def test_a_valid_change_is_set_then_read_again() -> None:
    daemon = Daemon(
        *refreshed(),
        ({"cmd": "config_check", "edit": EDIT}, {"ok": True, "valid": True, "problems": []}),
        ({"cmd": "config_set", "edit": EDIT}, {"ok": True, "catalog": 3, "warnings": ["w"]}),
        ({"cmd": "config_get"}, CONFIG_GET),
        ({"cmd": "plugins"}, PLUGINS),
    )
    desk, _ = desk_of(daemon)
    run(desk.refresh())
    desk.set("layers.slot.model", "qwen3")
    verdict = run(desk.apply())
    daemon.done()
    assert verdict == Verdict(warnings=("w",), applied=True)
    assert len(desk.draft) == 0


def test_a_set_refused_after_its_check_keeps_the_change() -> None:
    daemon = Daemon(
        *refreshed(),
        ({"cmd": "config_check", "edit": EDIT}, {"ok": True, "valid": True}),
        (
            {"cmd": "config_set", "edit": EDIT},
            {
                "ok": False,
                "error": "the settings have problems; nothing written",
                "problems": ["p"],
            },
        ),
    )
    desk, _ = desk_of(daemon)
    run(desk.refresh())
    desk.set("layers.slot.model", "qwen3")
    assert run(desk.apply()) == Verdict(("p",))
    assert len(desk.draft) == 1


@pytest.mark.parametrize(
    ("check", "written", "error"),
    [
        (Failure("the daemon hung up"), None, "the daemon hung up"),
        ({"ok": False, "error": "no settings"}, None, "no settings"),
        ({"ok": True, "valid": True}, Failure("timed out"), "timed out"),
        ({"ok": True, "valid": True}, {"ok": False, "error": "busy"}, "busy"),
    ],
)
def test_a_change_the_daemon_could_not_judge_says_why(
    check: Reply, written: Reply | None, error: str
) -> None:
    script: list[tuple[dict[str, Json], Reply]] = [({"cmd": "config_check", "edit": EDIT}, check)]
    if written is not None:
        script.append(({"cmd": "config_set", "edit": EDIT}, written))
    daemon = Daemon(*refreshed(), *script)
    desk, _ = desk_of(daemon)
    run(desk.refresh())
    desk.set("layers.slot.model", "qwen3")
    assert run(desk.apply()).error == error
    daemon.done()


def test_changes_need_the_settings_and_a_discard_forgets_them_and_the_verdict() -> None:
    daemon = Daemon(*refreshed())
    desk, told = desk_of(daemon)
    desk.set("layers.slot.model", "qwen3")
    desk.clear("layers.slot.model")
    assert len(desk.draft) == 0
    run(desk.refresh())
    desk.set("layers.slot.model", "qwen3")
    desk.clear("layers.slot.model")
    assert desk.draft.edit() == [{"op": "clear", "path": "layers.slot.model"}]
    desk.drop("layers.slot.model")
    desk.set("layers.agent.model", "x")
    desk.discard()
    assert len(desk.draft) == 0
    assert desk.verdict == Verdict()
    assert told.count(Changed.DRAFT) == 5


def test_a_provider_s_models_are_kept_until_asked_again() -> None:
    asked: dict[str, Json] = {"cmd": "provider_models", "provider": "ollama"}
    daemon = Daemon(
        (asked, {"ok": True, "provider": "ollama", "models": ["a", "b"]}),
        (asked, {"ok": False, "error": "http://127.0.0.1:11434 did not answer"}),
    )
    desk, _ = desk_of(daemon)
    assert run(desk.provider_models("ollama")) == ["a", "b"]
    assert run(desk.provider_models("ollama")) == ["a", "b"]
    found = run(desk.provider_models("ollama", again=True))
    assert found == Failure("http://127.0.0.1:11434 did not answer")
    daemon.done()


def test_a_key_goes_to_the_keyring_and_only_its_reference_comes_back() -> None:
    daemon = Daemon(
        (
            {"cmd": "secret_store", "name": "or", "value": "sk-1"},
            {"ok": True, "reference": "secret:provider=or"},
        ),
        ({"cmd": "secret_store", "name": "or", "value": "sk-2"}, {"ok": False, "error": "locked"}),
        ({"cmd": "secret_store", "name": "or", "value": "sk-3"}, {"ok": True}),
    )
    desk, _ = desk_of(daemon)
    provider = NewProvider("openai", " or ", "https://x/v1", "cloud")
    kept = run(desk.keep_key(provider, "sk-1"))
    assert isinstance(kept, NewProvider)
    assert kept.reference == "secret:provider=or"
    assert "sk-1" not in repr(kept)
    assert run(desk.keep_key(provider, "sk-2")) == Failure("locked")
    assert isinstance(run(desk.keep_key(provider, "sk-3")), Failure)
    daemon.done()


def test_a_new_provider_is_tried_and_each_layer_checked_by_the_daemon() -> None:
    provider = NewProvider("ollama", "box", "http://10.0.0.2:11434", "lan")
    written = provider.edit()

    def probe(layer: str) -> dict[str, Json]:
        return {
            "cmd": "config_check",
            "edit": [
                *written,
                {"op": "set", "path": f"layers.{layer}.provider", "value": "box"},
                {"op": "set", "path": f"layers.{layer}.model", "value": "m1"},
            ],
        }

    refusal = "x: layers.reader.provider: 'box' is trust lan; the reader runs only locally"
    clean: Reply = {"ok": True, "problems": []}
    listed: dict[str, Json] = {"cmd": "provider_models", "candidate": provider.candidate()}
    daemon = Daemon(
        (listed, {"ok": True, "models": ["m1", "m2"]}),
        ({"cmd": "config_check", "edit": written}, {"ok": True, "valid": True, "problems": []}),
        *((probe(layer), clean) for layer in ("slot", "agent", "text", "vision")),
        (probe("reader"), {"ok": True, "problems": [refusal]}),
    )
    desk, _ = desk_of(daemon)
    tested = run(desk.test_provider(provider))
    daemon.done()
    assert tested.models == ["m1", "m2"]
    assert tested.allowance is not None
    assert tested.allowance.allowed == ("slot", "agent", "text", "vision")
    assert tested.allowance.refused == {"reader": (refusal,)}


def test_a_provider_that_cannot_be_tried_says_why() -> None:
    provider = NewProvider("ollama", "box", "http://10.0.0.2:11434", "local")
    daemon = Daemon(
        (
            {"cmd": "provider_models", "candidate": provider.candidate()},
            {"ok": False, "error": "the provider has problems", "problems": ["not local"]},
        ),
        ({"cmd": "provider_models", "candidate": provider.candidate()}, Failure("timed out")),
        ({"cmd": "provider_models", "candidate": provider.candidate()}, {"ok": True, "models": []}),
        ({"cmd": "config_check", "edit": provider.edit()}, Failure("hung up")),
    )
    desk, _ = desk_of(daemon)
    refused = run(desk.test_provider(provider))
    assert refused.models == Failure("the provider has problems")
    assert refused.problems == ("not local",)
    assert run(desk.test_provider(provider)).models == Failure("timed out")
    unchecked = run(desk.test_provider(provider))
    assert unchecked.models == []
    assert unchecked.allowance is None
    daemon.done()


def test_a_provider_saved_is_read_back() -> None:
    provider = NewProvider("ollama", "box", "http://127.0.0.1:11434", "local")
    daemon = Daemon(
        ({"cmd": "config_check", "edit": provider.edit()}, {"ok": True, "valid": True}),
        ({"cmd": "config_set", "edit": provider.edit()}, {"ok": True}),
        ({"cmd": "config_get"}, CONFIG_GET),
    )
    desk, _ = desk_of(daemon)
    assert run(desk.save_provider(provider)).applied
    daemon.done()


def test_a_profile_switch_and_its_refusal() -> None:
    daemon = Daemon(
        ({"cmd": "profile", "name": "gaming"}, {**PROFILE, "profile": "gaming"}),
        ({"cmd": "profile", "name": "nope"}, {"ok": False, "error": "no profile 'nope'"}),
    )
    desk, _ = desk_of(daemon)
    assert run(desk.switch_profile("gaming")) is None
    assert desk.profiles.active == "gaming"
    assert run(desk.switch_profile("nope")) == Failure("no profile 'nope'")
    daemon.done()


def test_the_event_stream_keeps_the_window_current() -> None:
    daemon = Daemon(
        ({"cmd": "inbox"}, {"ok": True, "items": [], "decided": []}),
        *refreshed(),
        *refreshed(),
        ({"cmd": "status"}, STATUS),
        ({"cmd": "profile"}, PROFILE),
        ({"cmd": "plugins"}, PLUGINS),
    )
    desk, _ = desk_of(daemon)
    run(desk.heard(Connected()))
    run(desk.heard(Disconnected("the daemon closed the event stream")))
    assert not desk.state.up
    assert desk.state.detail == "the daemon closed the event stream"
    run(desk.heard(Event({"event": "reloaded", "via": "watch"})))
    run(desk.heard(Event({"event": "profile", "name": "gaming"})))
    run(desk.heard(Event({"event": "sign_in_needed", "plugin": "demeteo"})))
    run(desk.heard(Event({"event": "heard", "text": "hola"})))
    run(desk.heard(Event({"no": "name"})))
    daemon.done()


def test_a_listener_can_stop_listening() -> None:
    desk, told = desk_of(Daemon())
    stop = desk.listen(told.append)
    stop()
    desk.drop("x")
    assert told == [Changed.DRAFT]
