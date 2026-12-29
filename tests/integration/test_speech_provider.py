"""The remote voice (D-097) against a fake server: nothing leaves the machine."""

import json
from dataclasses import replace
from pathlib import Path

import httpx

from orfeo.adapters.llm.speech import PCM_RATE, OpenAiSpeech
from orfeo.application.llm_matcher import LayerChoice
from orfeo.application.ports import Failure, Json
from orfeo.domain.audio import Device
from orfeo.domain.config import Effective, Settings
from orfeo.domain.language import Language
from orfeo.domain.providers import LayerSettings, Provider, ProviderKind, Trust
from orfeo.domain.voice import Sound
from orfeo.entrypoints.bootstrap import build_remote_voice, build_voice
from tests.integration.test_llm_adapters import Handler, Server

PCM = bytes(range(200)) * 10


def speech(server: Server, api_key: str | None = None) -> OpenAiSpeech:
    return OpenAiSpeech(
        "homelab",
        "http://192.168.1.20:8880/v1",
        "kokoro",
        timeout=4.0,
        api_key=api_key,
        transport=server.transport(),
    )


def audio(pcm: bytes) -> Handler:
    return lambda _: httpx.Response(200, content=pcm, headers={"content-type": "audio/pcm"})


def test_asks_for_raw_pcm_in_the_voice_and_gets_a_24_khz_sound() -> None:
    server = Server(audio(PCM))
    assert speech(server, "k3y").synthesize("Doce.", Language.ES, "ef_dora") == Sound(PCM, PCM_RATE)
    [request] = server.requests
    assert str(request.url) == "http://192.168.1.20:8880/v1/audio/speech"
    assert request.headers["authorization"] == "Bearer k3y"
    sent: Json = json.loads(request.content)  # pyright: ignore[reportAny]
    assert sent == {
        "model": "kokoro",
        "input": "Doce.",
        "voice": "ef_dora",
        "response_format": "pcm",
    }


def test_without_a_key_no_authorization_is_sent() -> None:
    server = Server(audio(PCM))
    _ = speech(server).synthesize("Twelve.", Language.EN, "af_heart")
    assert "authorization" not in server.requests[0].headers


def test_a_cut_off_last_sample_is_dropped() -> None:
    sound = speech(Server(audio(PCM + b"\x01"))).synthesize("Doce.", Language.ES, "ef_dora")
    assert sound == Sound(PCM, PCM_RATE)


def test_errors_name_the_provider_never_the_text_or_key() -> None:
    cases: list[tuple[Handler, str]] = [
        (lambda _: httpx.Response(404, text="voice not found"), "HTTP 404: voice not found"),
        (lambda _: httpx.Response(200, json={"detail": "x"}), "the reply is not audio"),
        (audio(b""), "the voice came back empty"),
    ]
    for reply, message in cases:
        failure = speech(Server(reply), "k3y").synthesize("secreto", Language.ES, "ef_dora")
        assert failure == Failure(f"homelab: {message}")


def test_a_server_that_does_not_answer_is_a_failure() -> None:
    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    assert speech(Server(slow)).synthesize("x", Language.EN, "af_heart") == Failure(
        "homelab: no voice from kokoro within 4s"
    )
    assert speech(Server(down)).synthesize("x", Language.EN, "af_heart") == Failure(
        "homelab: ConnectError at http://192.168.1.20:8880/v1/audio/speech"
    )


def test_loading_asks_nothing_of_the_server() -> None:
    server = Server(audio(PCM))
    assert speech(server).load() is None
    assert server.requests == []


# --- building it (bootstrap) ------------------------------------------------------------

HOMELAB = Provider(
    name="homelab",
    kind=ProviderKind.OPENAI,
    base_url="http://192.168.1.20:8880/v1",
    trust=Trust.LAN,
    api_key="env:HOMELAB_KEY",
)


def test_a_provider_voice_is_built_with_its_key() -> None:
    choice = LayerChoice(LayerSettings("homelab", "kokoro"), HOMELAB)
    assert isinstance(build_remote_voice(choice, {"HOMELAB_KEY": "k3y"}), OpenAiSpeech)


def test_a_provider_voice_that_cannot_be_built_says_why() -> None:
    layer = LayerSettings("homelab", "kokoro")
    ollama = replace(HOMELAB, kind=ProviderKind.OLLAMA, api_key=None)
    assert build_remote_voice(LayerChoice(layer, None), {}) == Failure("no provider 'homelab'")
    assert build_remote_voice(LayerChoice(layer, ollama), {}) == Failure(
        "homelab: a voice needs an 'openai' provider"
    )
    failure = build_remote_voice(LayerChoice(layer, HOMELAB), {})
    assert isinstance(failure, Failure)
    assert str(failure).startswith("homelab: ")
    assert "HOMELAB_KEY" in str(failure)


def test_the_daemon_voice_is_local_until_tts_names_a_provider(tmp_path: Path) -> None:
    store = {"XDG_DATA_HOME": str(tmp_path)}
    narrator = build_voice(lambda: Effective("default", Settings()), Device.CPU, store)
    failure = narrator.warm()
    assert isinstance(failure, Failure)
    assert "speech model kokoro-82m-v1.0 is missing" in str(failure)
