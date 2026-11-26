"""Runtime context for the graph. It is not checkpointed."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from pydantic import BaseModel

from app.contracts.pipeline import SegContext, Word
from app.providers import Call, Decision

__all__ = ["Bundle", "Ctx", "Decision", "make_call"]


@dataclass(frozen=True)
class Ctx:
    bundle: "Bundle"
    workspace_id: str
    reviewer: "Bundle | None" = None  # REVIEWER_MODEL; a different model from the writer
    accept_threshold: float = 0.7
    max_attempts: int = 3  # provider repair retries; transcript_context redos
    max_turns: int = 6  # writer and editor turns together; the writer leaves 2 for the editor
    speak: Callable[[str], float] | None = None  # AI voice: store the line and return its measured seconds
    # Anchored AI voice: store one line's clip (its trailing pause trimmed) and return its seconds.
    speak_line: Callable[[str], float] | None = None


class Bundle(Protocol):
    def complete[T: BaseModel](
        self, call: Call, messages: list[Any], schema: type[T], tools: list[dict[str, Any]] | None = None
    ) -> T: ...

    def describe(
        self, call: Call, frame_uris: list[str], transcript: str, hints: dict[str, Any], *, instructions: str
    ) -> SegContext: ...

    def transcribe(self, call: Call, audio_uri: str) -> list[Word]: ...

    def yes_no(self, call: Call, question: str, ctx: str) -> Decision: ...

    def see[T: BaseModel](
        self, call: Call, instructions: str, parts: list[dict[str, str]], schema: type[T]
    ) -> T: ...


def make_call(workspace_id: str, run_id: str, stage: str) -> Call:
    return Call(workspace_id=workspace_id, run_id=run_id, stage=stage)
