"""The production Engines: the provider bundle wired into ffmpeg media and one agent invocation.

A missing bundle is never a silent fake: preprocess, propose and an AI-voice render each raise a
non-retryable ``ProviderError``.
"""

from collections.abc import Callable, Sequence
from pathlib import Path

from app.agent import run as agent_run
from app.agent.state import make_call
from app.contracts.enums import VoiceMode
from app.contracts.pipeline import FixOptions, Issue, PreprocessResult, Proposal, Segment, Word
from app.pipeline import media
from app.pipeline.engines import AgentOutput
from app.providers.bundle import Providers
from app.providers.errors import ProviderError
from app.runs.lifecycle import RunRef
from app.runs.voice_clips import resolve_voice
from app.shared.storage import GcsStorage


class MediaEngines:
    def __init__(
        self, storage: GcsStorage, bundle: Providers | None = None, reviewer: Providers | None = None
    ) -> None:
        self._storage = storage
        self._bundle = bundle
        self._reviewer = reviewer  # REVIEWER_MODEL on the same wire; None reuses the writer's bundle

    async def preprocess(
        self, run: RunRef, raw_uri: str, *, self_spans: Sequence[Sequence[float]] | None = None
    ) -> PreprocessResult:
        bundle = self._bundle

        def transcribe(path: Path) -> list[Word]:
            assert bundle is not None
            return bundle.transcribe(make_call(str(run.workspace_id), str(run.id), "transcribe"), str(path))

        return await media.preprocess(
            self._storage,
            run,
            raw_uri,
            transcribe=None if bundle is None else transcribe,
            self_spans=self_spans,
        )

    def _speak(self, run: RunRef, voice_id: str | None) -> Callable[[str], float]:
        bundle = self._bundle
        assert bundle is not None

        def speak(text: str) -> float:
            def once(line: str) -> tuple[bytes, float]:
                clip = bundle.synthesize(
                    make_call(str(run.workspace_id), str(run.id), "voice"), line, voice_id or ""
                )
                return clip.audio, clip.duration_s

            return media.speak_block(self._storage, run.id, voice_id, once, text)

        return speak

    def _speak_line(self, run: RunRef, voice_id: str | None) -> Callable[[str], float]:
        bundle = self._bundle
        assert bundle is not None

        def speak(text: str) -> float:
            def once(line: str) -> tuple[bytes, float]:
                clip = bundle.synthesize(
                    make_call(str(run.workspace_id), str(run.id), "voice"), line, voice_id or ""
                )
                return clip.audio, clip.duration_s

            return media.speak_line(self._storage, run.id, voice_id, once, text)

        return speak

    async def propose(
        self,
        run: RunRef,
        pre: PreprocessResult,
        *,
        voice: VoiceMode = "original",
        fix_options: FixOptions | None = None,
        voice_id: str | None = None,
    ) -> AgentOutput:
        if self._bundle is None:
            raise ProviderError("provider bundle is not configured for the agent stage", retryable=False)
        draft = await agent_run.run(
            run,
            pre,
            self._bundle,
            voice=voice,
            fix_options=fix_options,
            reviewer=self._reviewer,
            speak=self._speak(run, voice_id) if voice == "ai" else None,
            speak_line=self._speak_line(run, voice_id) if voice == "ai" else None,
        )
        return AgentOutput(**vars(draft))

    async def fix(
        self,
        run: RunRef,
        pre: PreprocessResult,
        proposal: Proposal,
        issues: list[Issue],
        *,
        voice: VoiceMode = "original",
        fix_options: FixOptions | None = None,
        voice_id: str | None = None,
    ) -> AgentOutput:
        if self._bundle is None:
            raise ProviderError("provider bundle is not configured for the agent stage", retryable=False)
        draft = await agent_run.fix(
            run,
            pre,
            proposal,
            issues,
            self._bundle,
            voice=voice,
            fix_options=fix_options or FixOptions(),
            reviewer=self._reviewer,
            speak=self._speak(run, voice_id) if voice == "ai" else None,
            speak_line=self._speak_line(run, voice_id) if voice == "ai" else None,
        )
        return AgentOutput(**vars(draft))

    async def render(
        self,
        run: RunRef,
        proposal: Proposal,
        output_uri: str,
        *,
        voice: VoiceMode = "original",
        voice_id: str | None = None,
        segments: Sequence[Segment],
    ) -> None:
        bundle = self._bundle

        def speak(text: str) -> tuple[bytes, float]:
            assert bundle is not None
            # the run's chosen voice; "" falls back to the configured speech voice
            clip = bundle.synthesize(
                make_call(str(run.workspace_id), str(run.id), "voice"), text, voice_id or ""
            )
            return clip.audio, clip.duration_s

        speaker = speak if voice == "ai" and bundle is not None else None
        await media.render(
            self._storage,
            run,
            proposal,
            output_uri,
            voice=voice,
            segments=segments,
            speaker=speaker,
            voice_id=resolve_voice(voice_id),
        )

    async def voice(self, run: RunRef, proposal: Proposal, *, voice_id: str | None = None) -> None:
        """Make the review clips for every block whose clip does not exist yet."""
        bundle = self._bundle
        if bundle is None:
            raise ProviderError("speaker is not configured for the review voice", retryable=False)

        def speak(text: str) -> tuple[bytes, float]:
            clip = bundle.synthesize(
                make_call(str(run.workspace_id), str(run.id), "voice"), text, voice_id or ""
            )
            return clip.audio, clip.duration_s

        await media.ensure_clips(
            self._storage,
            run.id,
            proposal,
            voice_id=resolve_voice(voice_id),
            speaker=speak,
            record_failures=True,
        )
