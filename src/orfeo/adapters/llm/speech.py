"""A voice from a provider (D-097): OpenAI-compatible `/audio/speech`, raw PCM back.

Kokoro-FastAPI, Speaches and OpenAI itself answer `response_format: "pcm"` with mono
signed 16-bit little-endian samples at 24 kHz and no header.
"""

import httpx

from orfeo.application.ports import Failure
from orfeo.domain.language import Language
from orfeo.domain.voice import Sound

PCM_RATE = 24_000
_DETAIL = 200


class OpenAiSpeech:
    """A `Synthesizer` at a provider. The text is sent, never logged; a failure names
    the provider and URL, never the request, whose headers hold the key."""

    def __init__(  # noqa: PLR0913 - one value per provider and tts setting
        self,
        name: str,
        base_url: str,
        model: str,
        *,
        timeout: float,
        api_key: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        headers = {} if api_key is None else {"Authorization": f"Bearer {api_key}"}
        self._client: httpx.Client = httpx.Client(
            base_url=base_url, headers=headers, transport=transport
        )
        self._name: str = name
        self._model: str = model
        self._timeout: float = timeout

    def synthesize(self, text: str, language: Language, voice: str) -> Sound | Failure:
        # The voice carries the language at these servers (Kokoro's "ef_" is Spanish);
        # OpenAI's own API has no language field and rejects unknown ones.
        _ = language
        body = {"model": self._model, "input": text, "voice": voice, "response_format": "pcm"}
        try:
            response = self._client.post("/audio/speech", json=body, timeout=self._timeout)
        except httpx.TimeoutException:
            return Failure(f"{self._name}: no voice from {self._model} within {self._timeout:g}s")
        except httpx.HTTPError as error:
            return Failure(f"{self._name}: {type(error).__name__} at {error.request.url}")
        if response.is_error:
            detail = response.text.strip()[:_DETAIL]
            return Failure(f"{self._name}: HTTP {response.status_code}: {detail}")
        kind: str = response.headers.get("content-type", "")  # pyright: ignore[reportAny]
        if kind.startswith(("application/json", "text/")):
            return Failure(f"{self._name}: the reply is not audio")
        pcm = response.content
        if not pcm:
            return Failure(f"{self._name}: the voice came back empty")
        # An odd byte is a cut-off last sample: drop it rather than refuse the answer.
        return Sound(pcm[: len(pcm) - len(pcm) % 2], PCM_RATE)

    def load(self) -> Failure | None:
        """Nothing to do: the server holds its model."""
        return None
