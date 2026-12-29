"""A provider's models listed for the app, and its key kept in the keyring (D-211)."""

import os
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from orfeo.adapters.llm.chat import ANTHROPIC_VERSION
from orfeo.adapters.llm.models import HttpModelLister
from orfeo.adapters.llm.secrets import KeyringSecrets
from orfeo.application.ports import Failure
from orfeo.domain.providers import Provider, ProviderKind, Trust

KEY = "sk-very-secret-key"
ENVIRON = {"LISTER_KEY": KEY}

type Handler = Callable[[httpx.Request], httpx.Response]


class Server:
    def __init__(self, reply: Handler) -> None:
        self.requests: list[httpx.Request] = []
        self._reply: Handler = reply

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self._reply(request)

    def lister(self) -> HttpModelLister:
        return HttpModelLister(ENVIRON, httpx.MockTransport(self))


def provider(kind: ProviderKind, base_url: str, *, key: str | None = None) -> Provider:
    trust = Trust.LOCAL if "127.0.0.1" in base_url else Trust.CLOUD
    return Provider(name="p", kind=kind, base_url=base_url, trust=trust, api_key=key)


def test_ollama_lists_its_tags() -> None:
    server = Server(
        lambda _: httpx.Response(200, json={"models": [{"name": "qwen3:8b"}, {"name": "gemma4"}]})
    )
    found = server.lister().models(
        provider(ProviderKind.OLLAMA, "http://127.0.0.1:11434"), timeout=5.0
    )
    assert found == ["gemma4", "qwen3:8b"]
    assert str(server.requests[0].url) == "http://127.0.0.1:11434/api/tags"
    assert "authorization" not in server.requests[0].headers


def test_an_openai_compatible_server_lists_its_models_with_the_key_resolved() -> None:
    server = Server(lambda _: httpx.Response(200, json={"data": [{"id": "b"}, {"id": "a"}, {}]}))
    found = server.lister().models(
        provider(ProviderKind.OPENAI, "https://openrouter.ai/api/v1", key="env:LISTER_KEY"),
        timeout=5.0,
    )
    assert found == ["a", "b"]
    request = server.requests[0]
    assert str(request.url) == "https://openrouter.ai/api/v1/models"
    assert request.headers["authorization"] == f"Bearer {KEY}"


def test_anthropic_lists_its_models_with_the_chat_adapter_s_headers() -> None:
    server = Server(lambda _: httpx.Response(200, json={"data": [{"id": "claude-opus-5-5"}]}))
    found = server.lister().models(
        provider(ProviderKind.ANTHROPIC, "https://api.anthropic.com/v1", key="env:LISTER_KEY"),
        timeout=5.0,
    )
    assert found == ["claude-opus-5-5"]
    request = server.requests[0]
    assert str(request.url) == "https://api.anthropic.com/v1/models?limit=1000"
    assert request.headers["x-api-key"] == KEY
    assert request.headers["anthropic-version"] == ANTHROPIC_VERSION


def unauthorized(_: httpx.Request) -> httpx.Response:
    return httpx.Response(401, text=f"bad key {KEY}")


def not_json(_: httpx.Request) -> httpx.Response:
    return httpx.Response(200, text="<html>")


def no_list(_: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"models": []})


FAILURES: list[tuple[Handler, str]] = [
    (unauthorized, "p: HTTP 401 listing its models"),
    (not_json, "p: the model list is not JSON"),
    (no_list, "p: the reply has no 'data' list"),
]


@pytest.mark.parametrize(("reply", "error"), FAILURES)
def test_a_failure_never_says_the_key(reply: Handler, error: str) -> None:
    found = (
        Server(reply)
        .lister()
        .models(
            provider(ProviderKind.OPENAI, "https://x.example/v1", key="env:LISTER_KEY"), timeout=5.0
        )
    )
    assert found == Failure(error)


def test_no_answer_in_time_and_no_connection_are_failures() -> None:
    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    def refused(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    local = provider(ProviderKind.OLLAMA, "http://127.0.0.1:11434")
    assert Server(slow).lister().models(local, timeout=5.0) == Failure("p: no answer within 5s")
    assert Server(refused).lister().models(local, timeout=5.0) == Failure(
        "p: ConnectError at http://127.0.0.1:11434/api/tags"
    )


def test_a_key_that_cannot_be_had_asks_nothing() -> None:
    def never(_: httpx.Request) -> httpx.Response:
        pytest.fail("nothing may be asked without the key")

    found = (
        Server(never)
        .lister()
        .models(provider(ProviderKind.OPENAI, "https://x.example/v1", key="env:UNSET"), timeout=5.0)
    )
    assert found == Failure("p: api_key: environment variable UNSET is not set")


KEYRING = """\
#!/bin/sh
printf '%s\\n' "$*" >> "{store}/argv.log"
cat > "{store}/stdin"
[ -f "{store}/locked" ] && exit 1
exit 0
"""


@pytest.fixture
def keyring(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A `secret-tool` that keeps its argv and its stdin, and fails while locked."""
    tools, store = tmp_path / "bin", tmp_path / "keyring"
    tools.mkdir()
    store.mkdir()
    program = tools / "secret-tool"
    _ = program.write_text(KEYRING.format(store=store), encoding="utf-8")
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}{os.environ['PATH']}")
    return store


def test_a_key_goes_to_the_keyring_on_stdin_and_its_reference_comes_back(keyring: Path) -> None:
    assert KeyringSecrets().store("openrouter", KEY) == "secret:provider=openrouter"
    argv = (keyring / "argv.log").read_text(encoding="utf-8")
    assert argv == "store --label=Orfeo: openrouter provider openrouter\n"
    assert (keyring / "stdin").read_text(encoding="utf-8") == KEY


def test_a_locked_keyring_is_a_failure_that_never_says_the_key(keyring: Path) -> None:
    _ = (keyring / "locked").write_text("", encoding="utf-8")
    failure = KeyringSecrets().store("openrouter", KEY)
    assert failure == Failure(
        "providers.openrouter.api_key: secret-tool could not store it (is the keyring locked?)"
    )
