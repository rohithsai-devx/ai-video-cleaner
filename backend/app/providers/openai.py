"""OpenAI and OpenAI-compatible Gemma calls. One POST each; no retry and no sleep."""

import io
import json
import wave
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel, SecretStr, ValidationError

from app.contracts.pipeline import Word
from app.providers.errors import InvalidResponse, ProviderError
from app.providers.http import post

# A 15-minute recording uploads ~2.7 MB and transcribes for minutes, not the 60 s chat budget.
TRANSCRIBE_TIMEOUT_S = 600.0


def open_client(api_key: SecretStr, transport: httpx.BaseTransport | None) -> httpx.Client:
    headers: dict[str, str] = {}
    key = api_key.get_secret_value()
    if key:
        headers["Authorization"] = f"Bearer {key}"
    return httpx.Client(transport=transport, headers=headers, timeout=60.0, trust_env=False)


def chat[T: BaseModel](
    client: httpx.Client,
    *,
    base_url: str,
    model: str,
    messages: list[Any],
    schema: type[T],
    tools: list[dict[str, Any]] | None = None,
    reasoning: bool = True,
) -> T:
    body: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": schema.__name__, "schema": schema.model_json_schema()},
        },
    }
    if reasoning:
        # gpt-6-luna accepts tools only with reasoning_effort none.
        body["reasoning_effort"] = "none" if tools else "low"
    if tools:
        body["tools"] = tools
    response = post(client, _join(base_url, "chat/completions"), json=body)
    return _parse(response, schema)


def describe[T: BaseModel](
    client: httpx.Client,
    *,
    base_url: str,
    frame_urls: list[str],
    model: str,
    transcript: str,
    hints: dict[str, Any],
    instructions: str,
    schema: type[T],
) -> T:
    if not base_url.strip():
        raise ProviderError("GEMMA_BASE_URL is empty", retryable=False)
    content: list[dict[str, Any]] = [
        {"type": "text", "text": json.dumps({"transcript": transcript, "hints": hints})},
        *[{"type": "image_url", "image_url": {"url": url}} for url in frame_urls],
    ]
    return chat(
        client,
        base_url=base_url,
        model=model,
        messages=[{"role": "system", "content": instructions}, {"role": "user", "content": content}],
        schema=schema,
        reasoning=False,
    )


def synthesize(
    client: httpx.Client,
    *,
    base_url: str,
    model: str,
    voice: str,
    text: str,
) -> tuple[bytes, float]:
    response = post(
        client,
        _join(base_url, "audio/speech"),
        json={"model": model, "voice": voice, "input": text, "response_format": "wav"},
    )
    audio = response.content
    return audio, _wav_seconds(audio)


def transcribe(client: httpx.Client, *, base_url: str, audio: Path) -> list[Word]:
    response = post(
        client,
        _join(base_url, "audio/transcriptions"),
        data={
            "model": "whisper-1",
            "response_format": "verbose_json",
            "timestamp_granularities[]": "word",
        },
        files={"file": (audio.name, audio.read_bytes(), "audio/mpeg")},
        timeout=TRANSCRIBE_TIMEOUT_S,
    )
    try:
        payload = response.json()
        # A silent recording transcribes to no words: that is "no speech", not a failure.
        words = payload["words"]
        if not isinstance(words, list):
            raise ValueError("words is not a list")
        return [Word(w=item["word"], start=item["start"], end=item["end"]) for item in words]
    except (ValueError, TypeError, KeyError, ValidationError) as exc:
        raise ProviderError("transcription has no usable word timestamps", retryable=True) from exc


def _join(base: str, path: str) -> str:
    return f"{base.rstrip('/')}/{path}"


def _parse[T: BaseModel](response: httpx.Response, schema: type[T]) -> T:
    try:
        payload = response.json()
        content = payload["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise InvalidResponse(
            "Expected choices[0].message.content containing the requested JSON.", response.text
        ) from exc
    if isinstance(content, list):
        if any(not isinstance(part, dict) or not isinstance(part.get("text"), str) for part in content):
            raise InvalidResponse("Each content block must contain string text.", json.dumps(content))
        content = "".join(part["text"] for part in content)
    try:
        if isinstance(content, str):
            return schema.model_validate_json(content)
        return schema.model_validate(content)
    except ValidationError as exc:
        feedback = json.dumps(exc.errors(include_input=False, include_url=False), default=str)
        raise InvalidResponse(feedback, content if isinstance(content, str) else json.dumps(content)) from exc


def _wav_seconds(audio: bytes) -> float:
    try:
        with wave.open(io.BytesIO(audio)) as wf:
            rate = wf.getframerate()
            width = wf.getsampwidth()
            channels = wf.getnchannels()
            # Streamed wavs carry placeholder sizes (OpenAI writes 0xffffffff), so the header's
            # nframes can lie; the payload that was actually sent is the truth.
            payload = wf.readframes(wf.getnframes())
    except wave.Error as exc:
        raise ProviderError("speech response is not a wav", retryable=False) from exc
    if rate <= 0 or width <= 0 or channels <= 0:
        raise ProviderError("wav sample rate is zero", retryable=False)
    frames = len(payload) // (width * channels)
    if frames <= 0:
        raise ProviderError("wav has no samples", retryable=False)
    return frames / rate
