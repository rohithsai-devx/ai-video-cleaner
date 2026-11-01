"""ElevenLabs scribe_v2 speech-to-text with native word timestamps."""

from pathlib import Path

import httpx
from pydantic import SecretStr, ValidationError

from app.contracts.pipeline import Word
from app.providers.errors import ProviderError
from app.providers.http import post
from app.providers.openai import TRANSCRIBE_TIMEOUT_S


def client(api_key: SecretStr, transport: httpx.BaseTransport | None) -> httpx.Client:
    key = api_key.get_secret_value()
    return httpx.Client(
        transport=transport,
        headers={"xi-api-key": key} if key else {},
        timeout=60.0,
        trust_env=False,
    )


def transcribe(http: httpx.Client, *, audio: Path) -> list[Word]:
    response = post(
        http,
        "https://api.elevenlabs.io/v1/speech-to-text",
        data={"model_id": "scribe_v2"},
        files={"file": (audio.name, audio.read_bytes(), "audio/mpeg")},
        timeout=TRANSCRIBE_TIMEOUT_S,
    )
    try:
        items = response.json()["words"]
        if not isinstance(items, list):
            raise ValueError("words is not a list")
        # scribe interleaves "spacing" and "audio_event" items with the spoken words.
        return [
            Word(w=item["text"], start=item["start"], end=item["end"])
            for item in items
            if item.get("type", "word") == "word"
        ]
    except (ValueError, TypeError, KeyError, ValidationError) as exc:
        raise ProviderError("transcription has no usable word timestamps", retryable=True) from exc
