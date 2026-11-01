"""The production Engines: ffmpeg media wiring plus one agent invocation.

``propose`` delegates to ``agent.run``; without a provider bundle it raises the same non-retryable
``ProviderError`` that preprocess raises without a transcriber. Stub proposals survive only in
``FixtureEngines`` and the fixture tests.
"""

from pathlib import Path
from typing import Protocol, cast, runtime_checkable

from app.agent import run as agent_run
from app.agent.state import Bundle, make_call
from app.contracts.enums import VoiceMode
from app.contracts.pipeline import FixOptions, PreprocessResult, Proposal, Word
from app.pipeline import media
from app.pipeline.engines import AgentOutput
from app.pipeline.media import Transcriber
from app.providers.bundle import Call, Clip, Providers
from app.providers.errors import ProviderError
from app.runs.lifecycle import RunRef
from app.shared.storage import GcsStorage


@runtime_checkable
class _CanSpeak(Protocol):
    def synthesize(self, call: Call, text: str, voice_id: str) -> Clip: ...


class MediaEngines:
    def __init__(
        self,
        storage: GcsStorage,
        bundle: Bundle | Providers | None = None,
        *,
        transcribe: Transcriber | None = None,
    ) -> None:
        self._storage = storage
        self._bundle = bundle
        self._transcribe = transcribe

    async def preprocess(self, run: RunRef, raw_uri: str) -> PreprocessResult:
        transcribe = self._transcribe
        if transcribe is None:
            bundle = self._bundle
            if bundle is None or not callable(getattr(bundle, "transcribe", None)):
                raise ProviderError("transcriber is not configured for media preprocessing", retryable=False)

            def from_audio(path: Path) -> list[Word]:
                return bundle.transcribe(
                    make_call(str(run.workspace_id), str(run.id), "transcribe"), str(path)
                )

            transcribe = from_audio
        return await media.preprocess(self._storage, run, raw_uri, transcribe=transcribe)

    async def propose(
        self,
        run: RunRef,
        pre: PreprocessResult,
        *,
        voice: VoiceMode = "original",
        fix_options: FixOptions | None = None,
    ) -> AgentOutput:
        bundle = self._bundle
        if bundle is None:
            raise ProviderError("provider bundle is not configured for the agent stage", retryable=False)
        draft = await agent_run.run(run, pre, cast(Bundle, bundle), voice=voice, fix_options=fix_options)
        return AgentOutput(
            script=draft.script,
            edit_plan=draft.edit_plan,
            seg_contexts=draft.seg_contexts,
            transcript_ctx=draft.transcript_ctx,
            checks=draft.checks,
            flags=draft.flags,
            accepted=draft.accepted,
            spots=draft.spots,
        )

    async def render(
        self,
        run: RunRef,
        proposal: Proposal,
        output_uri: str,
        *,
        voice: VoiceMode = "original",
        voice_id: str | None = None,
    ) -> None:
        speaker = self._speech(run, voice_id) if voice == "ai" else None
        await media.render(self._storage, run, proposal, output_uri, voice=voice, speaker=speaker)

    def _speech(self, run: RunRef, voice_id: str | None) -> media.Speaker | None:
        bundle = self._bundle
        if not isinstance(bundle, _CanSpeak):
            return None

        def speak(text: str) -> tuple[bytes, float]:
            # the run's chosen voice; "" falls back to the configured speech voice
            call = make_call(str(run.workspace_id), str(run.id), "voice")
            clip = bundle.synthesize(call, text, voice_id or "")
            return clip.audio, clip.duration_s

        return speak
