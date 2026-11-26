"""The bundle the rest of the app calls. Plugins own the HTTP."""

import logging
import time
from base64 import b64encode
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel

from app.contracts.pipeline import SegContext, Word
from app.providers.elevenlabs import client as elevenlabs_client
from app.providers.elevenlabs import transcribe as elevenlabs_transcribe
from app.providers.errors import ProviderError
from app.providers.openai import chat, describe, open_client, synthesize
from app.providers.openai import transcribe as openai_transcribe
from app.shared.config import Settings

log = logging.getLogger(__name__)


class Call(BaseModel):
    workspace_id: str
    run_id: str
    stage: str


class CallLog(BaseModel):
    provider: str
    model: str
    stage: str
    workspace_id: str
    run_id: str
    ok: bool
    latency_ms: int
    error: str | None = None


class Decision(BaseModel):
    p_yes: float


class Clip(BaseModel):
    audio: bytes
    duration_s: float


Recorder = Callable[[CallLog], None]
FrameReader = Callable[[str], bytes]


class Providers:
    def __init__(
        self,
        settings: Settings,
        openai_http: httpx.Client,
        gemma_http: httpx.Client,
        elevenlabs_http: httpx.Client,
        frame_reader: FrameReader | None,
        recorder: Recorder,
    ) -> None:
        self._settings = settings
        self._openai_http = openai_http
        self._gemma_http = gemma_http
        self._elevenlabs_http = elevenlabs_http
        self._frame_reader = frame_reader
        self._recorder = recorder

    def complete[T: BaseModel](
        self,
        call: Call,
        messages: list[Any],
        schema: type[T],
        tools: list[dict[str, Any]] | None = None,
    ) -> T:
        model = self._settings.openai_chat_model
        started = time.perf_counter()
        ok = False
        error: Exception | None = None
        try:
            result = chat(
                self._openai_http,
                base_url=self._settings.openai_base_url,
                model=model,
                messages=messages,
                schema=schema,
                tools=tools,
            )
            ok = True
            return result
        except Exception as exc:
            error = exc
            raise
        finally:
            self._log(call, "openai", model, ok, started, error)

    def describe(
        self,
        call: Call,
        frame_uris: list[str],
        transcript: str,
        hints: dict[str, Any],
        *,
        instructions: str,
    ) -> SegContext:
        started = time.perf_counter()
        ok = False
        error: Exception | None = None
        try:
            if not self._settings.gemma_base_url.strip():
                raise ProviderError("GEMMA_BASE_URL is empty", retryable=False)
            result = describe(
                self._gemma_http,
                base_url=self._settings.gemma_base_url,
                frame_urls=[self._frame_url(uri) for uri in frame_uris],
                model=self._settings.gemma_model,
                transcript=transcript,
                hints=hints,
                instructions=instructions,
            )
            ok = True
            return result
        except Exception as exc:
            error = exc
            raise
        finally:
            self._log(call, "gemma", self._settings.gemma_model, ok, started, error)

    def see[T: BaseModel](
        self, call: Call, instructions: str, parts: list[dict[str, str]], schema: type[T]
    ) -> T:
        """A structured chat call with frames: ``parts`` are {"text": ...} or {"frame": uri}."""
        content: list[dict[str, Any]] = [
            {"type": "image_url", "image_url": {"url": self._frame_url(part["frame"])}}
            if "frame" in part
            else {"type": "text", "text": part.get("text", "")}
            for part in parts
        ]
        messages = [{"role": "system", "content": instructions}, {"role": "user", "content": content}]
        return self.complete(call, messages, schema)

    def _frame_url(self, uri: str) -> str:
        if not uri.startswith("gs://"):
            return uri
        if self._frame_reader is None:
            raise ProviderError("GCS frame reader is not configured", retryable=False)
        image = self._frame_reader(uri)
        return f"data:image/jpeg;base64,{b64encode(image).decode('ascii')}"

    def synthesize(
        self,
        call: Call,
        text: str,
        voice_id: str,
    ) -> Clip:
        voice = voice_id or self._settings.openai_speech_voice
        model = self._settings.openai_speech_model
        started = time.perf_counter()
        ok = False
        error: Exception | None = None
        try:
            audio, duration_s = synthesize(
                self._openai_http,
                base_url=self._settings.openai_base_url,
                model=model,
                voice=voice,
                text=text,
            )
            ok = True
            return Clip(audio=audio, duration_s=duration_s)
        except Exception as exc:
            error = exc
            raise
        finally:
            self._log(call, "openai", model, ok, started, error)

    def transcribe(self, call: Call, audio_uri: str) -> list[Word]:
        provider = self._settings.transcribe_provider
        model = "whisper-1" if provider == "openai" else "scribe_v2"
        started = time.perf_counter()
        ok = False
        error: Exception | None = None
        try:
            if provider == "openai":
                result = openai_transcribe(
                    self._openai_http, base_url=self._settings.openai_base_url, audio=Path(audio_uri)
                )
            else:
                if not self._settings.elevenlabs_api_key.get_secret_value():
                    raise ProviderError("ELEVENLABS_API_KEY is empty", retryable=False)
                result = elevenlabs_transcribe(self._elevenlabs_http, audio=Path(audio_uri))
            ok = True
            return result
        except Exception as exc:
            error = exc
            raise
        finally:
            self._log(call, provider, model, ok, started, error)

    def yes_no(self, call: Call, question: str, ctx: str) -> Decision:
        messages = [{"role": "system", "content": question}, {"role": "user", "content": ctx}]
        return self.complete(call, messages, Decision)

    def _log(
        self, call: Call, provider: str, model: str, ok: bool, started: float, error: Exception | None
    ) -> None:
        try:
            self._recorder(
                CallLog(
                    provider=provider,
                    model=model,
                    stage=call.stage,
                    workspace_id=call.workspace_id,
                    run_id=call.run_id,
                    ok=ok,
                    latency_ms=int((time.perf_counter() - started) * 1000),
                    error=None if error is None else f"{type(error).__name__}: {error}"[:2000],
                )
            )
        except Exception:
            log.warning("could not record provider call for run %s", call.run_id, exc_info=True)


def build(
    settings: Settings,
    *,
    transport: httpx.BaseTransport | None = None,
    frame_reader: FrameReader | None = None,
    recorder: Recorder | None = None,
) -> Providers:
    return Providers(
        settings,
        open_client(settings.openai_api_key, transport),
        open_client(settings.gemma_bearer_token, transport),
        elevenlabs_client(settings.elevenlabs_api_key, transport),
        frame_reader,
        recorder or (lambda _row: None),
    )
