"""The port for what the pipeline stages compute. Phase 3 backs it with the provider factory.

Stages own the transactions and the status moves; an engine only computes. ``render`` writes its output
object before returning, so the caller can commit the row that points to it.
"""

from collections.abc import Sequence
from typing import Protocol

from pydantic import BaseModel

from app.contracts.enums import VoiceMode
from app.contracts.pipeline import (
    CheckResult,
    EditPlan,
    FixOptions,
    Issue,
    PreprocessResult,
    Proposal,
    Script,
    SegContext,
    Segment,
    Spot,
    TranscriptContext,
)
from app.runs.lifecycle import RunRef


class AgentOutput(BaseModel):
    script: Script
    edit_plan: EditPlan
    seg_contexts: list[SegContext]
    transcript_ctx: TranscriptContext
    checks: list[CheckResult]
    flags: list[str] = []
    accepted: bool = True  # false when the agent hit its attempt cap
    spots: list[Spot] = []
    summary: str = ""  # the whole-video summary; "" when the analyst's call failed
    widened: list[str] = []  # a scoped fix: blocks reworded beyond its cards because a check failed there


class Engines(Protocol):
    async def preprocess(
        self, run: RunRef, raw_uri: str, *, self_spans: Sequence[Sequence[float]] | None = None
    ) -> PreprocessResult: ...

    async def propose(
        self,
        run: RunRef,
        pre: PreprocessResult,
        *,
        voice: VoiceMode = "original",
        fix_options: FixOptions | None = None,
        voice_id: str | None = None,
    ) -> AgentOutput: ...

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
        """Fix with AI: revise the stored proposal for these issues."""
        ...

    async def render(
        self,
        run: RunRef,
        proposal: Proposal,
        output_uri: str,
        *,
        voice: VoiceMode = "original",
        voice_id: str | None = None,
        segments: Sequence[Segment],
    ) -> None: ...

    async def voice(self, run: RunRef, proposal: Proposal, *, voice_id: str | None = None) -> None: ...
