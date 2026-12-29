"""The llama-server units' adapter (D-120) over a scripted systemctl, and their health
check against a scripted HTTP server. No real unit is started."""

from collections.abc import Sequence

import httpx
import pytest

from orfeo.adapters.llm.llama_health import CHECK_TIMEOUT, LlamaHealth, health_url
from orfeo.adapters.system.systemd_units import CHANGE_TIMEOUT, QUERY_TIMEOUT, SystemdUnits
from orfeo.application.ports import Failure
from orfeo.domain.providers import Provider, ProviderKind, Trust
from tests.integration.test_llm_adapters import Server

SHOW = ("systemctl", "--user", "show", "--property=LoadState,ActiveState")


class Systemctl:
    """Answers only the argv it was given a reply for, with that timeout; anything else
    fails the test."""

    def __init__(self, replies: dict[tuple[str, ...], tuple[float, str | Failure]]) -> None:
        self._replies: dict[tuple[str, ...], tuple[float, str | Failure]] = replies
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, argv: Sequence[str], timeout: float) -> str | Failure:
        key = tuple(argv)
        if key not in self._replies:
            pytest.fail(f"unexpected argv {key}")
        expected, reply = self._replies[key]
        assert timeout == expected
        self.calls.append(key)
        return reply


def shown(state: str | Failure) -> Systemctl:
    return Systemctl({(*SHOW, "orfeo-llm@agent.service"): (QUERY_TIMEOUT, state)})


@pytest.mark.parametrize(
    ("state", "active"),
    [
        ("LoadState=loaded\nActiveState=active\n", True),
        ("ActiveState=activating\nLoadState=loaded\n", True),
        ("LoadState=loaded\nActiveState=inactive\n", False),
        ("LoadState=loaded\nActiveState=failed\n", False),
        ("LoadState=loaded\nActiveState=deactivating\n", False),
    ],
)
def test_a_units_state_is_read_from_systemctl_show(state: str, active: bool) -> None:
    systemctl = shown(state)
    assert SystemdUnits(systemctl).active("agent") is active
    assert systemctl.calls == [(*SHOW, "orfeo-llm@agent.service")]


def test_a_unit_whose_template_is_not_installed_says_how_to_install_it() -> None:
    systemctl = shown("LoadState=not-found\nActiveState=inactive\n")
    assert SystemdUnits(systemctl).active("agent") == Failure(
        "orfeo-llm@agent.service is not installed: mise run llm-unit-install"
    )


def test_a_unit_that_does_not_load_is_a_failure() -> None:
    systemctl = shown("LoadState=bad-setting\nActiveState=inactive\n")
    assert SystemdUnits(systemctl).active("agent") == Failure(
        "orfeo-llm@agent.service: LoadState=bad-setting"
    )


def test_systemctl_failing_is_the_states_failure() -> None:
    systemctl = shown(Failure("systemctl: program not found"))
    assert SystemdUnits(systemctl).active("agent") == Failure("systemctl: program not found")


def test_a_unit_is_started_and_stopped_with_systemctl_user() -> None:
    systemctl = Systemctl(
        {
            ("systemctl", "--user", "start", "orfeo-llm@agent.service"): (CHANGE_TIMEOUT, ""),
            ("systemctl", "--user", "stop", "orfeo-llm@vision.service"): (
                CHANGE_TIMEOUT,
                Failure("systemctl: exit status 5: Unit not loaded."),
            ),
        }
    )
    units = SystemdUnits(systemctl)
    assert units.start("agent") is None
    assert units.stop("vision") == Failure("systemctl: exit status 5: Unit not loaded.")


AGENT = Provider(
    name="agent",
    kind=ProviderKind.OPENAI,
    base_url="http://127.0.0.1:8081/v1",
    trust=Trust.LOCAL,
    unit="agent",
)


@pytest.mark.parametrize(
    ("base_url", "url"),
    [
        ("http://127.0.0.1:8081/v1", "http://127.0.0.1:8081/health"),
        ("http://localhost:8081", "http://localhost:8081/health"),
        ("http://[::1]:9000/v1/", "http://[::1]:9000/health"),
    ],
)
def test_health_is_at_the_servers_root(base_url: str, url: str) -> None:
    assert health_url(base_url) == url


def test_a_server_that_answers_health_is_ready() -> None:
    server = Server(lambda _: httpx.Response(200, json={"status": "ok"}))
    assert LlamaHealth(server.transport()).ready(AGENT) is None
    request = server.requests[0]
    assert (request.method, str(request.url)) == ("GET", "http://127.0.0.1:8081/health")
    assert request.extensions["timeout"]["read"] == CHECK_TIMEOUT
    assert "authorization" not in request.headers


def test_a_server_still_loading_is_not_ready() -> None:
    server = Server(lambda _: httpx.Response(503, json={"error": {"message": "Loading model"}}))
    failure = LlamaHealth(server.transport()).ready(AGENT)
    assert isinstance(failure, Failure)
    assert failure.message.startswith("agent: HTTP 503: ")
    assert "Loading model" in failure.message


def test_a_server_not_listening_is_not_ready() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    assert LlamaHealth(Server(refuse).transport()).ready(AGENT) == Failure(
        "agent: ConnectError at http://127.0.0.1:8081/health"
    )


def test_a_server_that_does_not_answer_in_time_is_not_ready() -> None:
    def hang(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    assert LlamaHealth(Server(hang).transport()).ready(AGENT) == Failure(
        "agent: no answer from http://127.0.0.1:8081/health within 2s"
    )
