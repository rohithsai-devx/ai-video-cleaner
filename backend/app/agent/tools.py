"""Editor tools. Callbacks own I/O; this module neither connects to DB nor calls providers."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from langchain_core.tools import BaseTool, tool
from pydantic import BaseModel

from app.contracts import editdoc as e
from app.contracts.errors import InvalidOp
from app.contracts.jobs import Job
from app.edits.playback import issues_for
from app.edits.schemas import DraftPatch, DraftPatched, DraftView, StaleRev
from app.shared.config import VOICES


class Utterance(BaseModel):
    id: str
    start: float
    end: float
    text: str


class SpeechMatch(BaseModel):
    src: tuple[float, float]
    out: tuple[float, float] | None
    utt_id: str
    text: str


class TimeMatch(BaseModel):
    src_t: float | None = None
    out_t: float | None = None
    clip_id: str | None = None


class Selection(BaseModel):
    kind: str
    ids: list[str]


class FocusEvent(BaseModel):
    out_t: float
    selection: Selection | None = None
    label: str


class Voice(BaseModel):
    id: str
    label: str
    hint: str
    sample_url: str
    wps: float


@dataclass(frozen=True)
class EditorDeps:
    read_draft: Callable[[], DraftView]
    apply: Callable[[DraftPatch], DraftPatched | StaleRev | InvalidOp]
    look: Callable[[list[float], bool], list[str] | dict[str, object]]
    speak: Callable[[str, e.VoiceId], float | dict[str, object]]
    utterances: Callable[[], list[Utterance]]
    focus: Callable[[FocusEvent], None]
    job_status: Callable[[str], Job | dict[str, object]]
    cancel_job: Callable[[str], Job | Literal["not_cancellable"]]
    index_slice: Callable[[float, float], dict[str, object]] = lambda _start, _end: {}


def _map_source(plan: e.PlaybackPlan, src_t: float) -> TimeMatch:
    for unit in plan.units:
        if unit.src[0] <= src_t < unit.src[1]:
            return TimeMatch(
                src_t=src_t,
                out_t=round(unit.out_start + (src_t - unit.src[0]) / unit.speed, 3),
                clip_id=unit.clip_id,
            )
    return TimeMatch(src_t=src_t)


def _map_output(plan: e.PlaybackPlan, out_t: float) -> TimeMatch:
    for unit in plan.units:
        if unit.out_start <= out_t < unit.out_end:
            src_t = min(unit.src[1], unit.src[0] + (out_t - unit.out_start) * unit.speed)
            return TimeMatch(src_t=round(src_t, 3), out_t=out_t, clip_id=unit.clip_id)
    return TimeMatch(out_t=out_t)


def editor_tools(deps: EditorDeps) -> list[BaseTool]:
    @tool(
        description="Return {rev, doc, issues} with line audio status and durations. "
        "Ids and rev go stale after any write: read again rather than reusing ids from an earlier turn."
    )
    def get_draft() -> dict[str, object]:
        view = deps.read_draft()
        return {
            "rev": view.rev,
            "doc": view.doc.model_dump(mode="json", by_alias=True),
            "issues": [issue.model_dump(mode="json") for issue in view.issues],
        }

    @tool(
        description="Apply a batch to the draft, with optional dry run. Name new items with temp_id "
        "and use created for their real ids; dry-run ids are placeholders (new:N) and must not be reused."
    )
    def apply_ops(base_rev: int, ops: list[e.Op], dry_run: bool = False) -> dict[str, object]:
        result = deps.apply(DraftPatch(base_rev=base_rev, ops=ops, dry_run=dry_run))
        if isinstance(result, StaleRev):
            return {
                "error": "stale_rev",
                "rev": result.rev,
                "conflicts": [conflict.model_dump(mode="json") for conflict in result.conflicts],
            }
        if isinstance(result, InvalidOp):
            return {"error": "invalid_op", "index": result.index, "message": result.message}
        return result.model_dump(mode="json", by_alias=True)

    @tool(
        description="Report advisory issues for the whole draft; never blocks an edit. React to "
        "introduced issues from your last write; existing ones may be intentional."
    )
    def check_draft() -> list[dict[str, object]]:
        view = deps.read_draft()
        return [issue.model_dump(mode="json") for issue in issues_for(view.doc, view.playback)]

    @tool(
        description="Render up to 12 output frames, or one sheet. Pass out_t, or start, end, and every. "
        "Frames are the edit after cuts, zoom, blur, captions, and titles. Use output seconds."
    )
    def look(
        out_t: list[float] | None = None,
        start: float | None = None,
        end: float | None = None,
        every: float | None = None,
        sheet: bool = False,
    ) -> list[str] | dict[str, object]:
        times = [float(item) for item in out_t or []]
        if start is not None and end is not None:
            step = every if every and every > 0 else 1.0
            cursor = start
            while cursor < end and len(times) < 12:
                times.append(round(cursor, 3))
                cursor += step
        if len(times) > 12 or not times:
            raise ValueError("look needs 1 to 12 output times")
        plan = deps.read_draft().playback
        if any(t < 0 or t >= plan.duration for t in times):
            raise ValueError("output times must be inside the playback duration")
        return deps.look(times, sheet)

    @tool(
        description=(
            "List voices with measured words per second. "
            "Use speak_test for a real length; wps is only an estimate."
        )
    )
    def list_voices() -> list[dict[str, object]]:
        return [
            Voice(
                id=v["id"], label=v["label"], hint=v["hint"], sample_url=v["sample_path"], wps=v["wps"]
            ).model_dump()
            for v in VOICES
        ]

    @tool(
        description=(
            "Test the real synthesized length. "
            "Each new text is a paid synthesis: test the final wording, not every draft."
        )
    )
    def speak_test(text: str, voice_id: e.VoiceId) -> dict[str, object]:
        spoken = deps.speak(text, voice_id)
        return spoken if isinstance(spoken, dict) else {"dur": spoken}

    @tool(
        description=(
            "Map one source or output second through the current draft. "
            "Source time that was cut has no output time."
        )
    )
    def map_time(src_t: float | None = None, out_t: float | None = None) -> dict[str, float | str | None]:
        if (src_t is None) == (out_t is None):
            raise ValueError("pass exactly one of src_t and out_t")
        plan = deps.read_draft().playback
        if src_t is not None:
            match = _map_source(plan, src_t)
        else:
            assert out_t is not None
            match = _map_output(plan, out_t)
        mapped: dict[str, float | str | None] = {"out_t": match.out_t}
        if match.src_t is not None:
            mapped["src_t"] = match.src_t
        if match.clip_id is not None:
            mapped["clip_id"] = match.clip_id
        return mapped

    @tool(
        description=(
            "Search recording utterances. Matches are on the recording's words, not on narration lines."
        )
    )
    def find_speech(text: str) -> list[dict[str, object]]:
        plan = deps.read_draft().playback
        return [
            SpeechMatch(
                src=(utt.start, utt.end),
                out=(start.out_t, end.out_t) if start.out_t is not None and end.out_t is not None else None,
                utt_id=utt.id,
                text=utt.text,
            ).model_dump()
            for utt in deps.utterances()
            if text.casefold() in utt.text.casefold()
            for start, end in [(_map_source(plan, utt.start), _map_source(plan, utt.end))]
        ]

    @tool(
        description=(
            "Show the user the result of your last edit, once per edit. "
            "The user may be watching, so the client may not move."
        )
    )
    def focus(label: str, out_t: float | None = None, id: str | None = None) -> dict[str, object]:
        if (out_t is None) == (id is None):
            raise ValueError("pass exactly one of out_t and id")
        view = deps.read_draft()
        if id is not None:
            unit = next((unit for unit in view.playback.units if unit.clip_id == id), None)
            line = next((line for line in view.playback.lines if line.line_id == id), None)
            if unit is None and line is None:
                raise ValueError(f"id {id} is not on the output timeline")
            out_t = unit.out_start if unit is not None else line.out_start  # pyright: ignore[reportOptionalMemberAccess]
        assert out_t is not None
        event = FocusEvent(
            out_t=out_t,
            selection=Selection(kind="clip", ids=[id]) if id else None,
            label=label,
        )
        deps.focus(event)
        return event.model_dump(exclude_none=True)

    @tool(
        description=(
            "Read a durable job. A job id stays valid across turns: poll it, do not start the work again."
        )
    )
    def job_status(job_id: str) -> dict[str, object]:
        found = deps.job_status(job_id)
        return found if isinstance(found, dict) else found.model_dump(mode="json")

    @tool(
        description=(
            "Cancel a durable job when it can still be stopped. "
            "A job id stays valid across turns: poll it, do not start the work again."
        )
    )
    def cancel_job(job_id: str) -> dict[str, object]:
        result = deps.cancel_job(job_id)
        return {"error": "not_cancellable"} if result == "not_cancellable" else result.model_dump(mode="json")

    @tool(
        description=(
            "Read one source range of the context index: timeline rows, utterances, and clicks. "
            "Use this instead of loading the whole index."
        )
    )
    def context_slice(start: float, end: float) -> dict[str, object]:
        if end <= start:
            raise ValueError("end must be after start")
        return deps.index_slice(start, end)

    return [
        get_draft,
        apply_ops,
        check_draft,
        look,
        list_voices,
        speak_test,
        map_time,
        find_speech,
        focus,
        job_status,
        cancel_job,
        context_slice,
    ]
