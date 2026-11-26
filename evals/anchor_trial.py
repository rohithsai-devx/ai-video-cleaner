"""Line-anchored narration, phase A: an offline trial. Product code is unchanged.

    cd backend && uv run python ../evals/anchor_trial.py changes CASE [CASE ...]   # change distribution
    cd backend && uv run python ../evals/anchor_trial.py run CASE [CASE ...]       # baseline + anchored
    cd backend && uv run python ../evals/anchor_trial.py report                    # report tables

``CASE`` is an eval case under ``evals/renders/<case>/`` or ``video1`` (run 1500927f, its latest
proposal, read from the local DB and GCS emulator). For each video:

1. baseline: the same proposal rendered with today's code (``media.render``), AI voice, same voice;
2. anchored: candidate moments (code) -> names (vision model) -> lines (text model, validated and
   timing-checked by ``app.runs.anchoring``) -> one clip per line -> ``place_block`` -> the existing
   stitcher (``media._encode``), through the small adapter here;
3. both scored by ``sync_eval.run`` into ``OUT/{baseline,anchored}/<name>/``.

Every model call is cached under ``OUT/cache/<name>/`` (and clips in the eval store by content), so a
rerun is free. ``OUT/<name>.trial.json`` keeps the per-video counts.
"""

import argparse
import asyncio
import base64
import hashlib
import json
import math
import shutil
import statistics
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID

from pydantic import BaseModel

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parent.parent / "backend")]

import sync_eval  # noqa: E402
from harness.store import LocalStore  # noqa: E402

import app.pipeline.media as media  # noqa: E402
from app.agent.revise import call_with_repair, repair_feedback  # noqa: E402
from app.agent.state import make_call  # noqa: E402
from app.contracts.pipeline import (  # noqa: E402
    AgentState,
    EDLEntry,
    PreprocessResult,
    Proposal,
    SegContext,
)
from app.providers.errors import InvalidResponse, NodeRetriesExhausted  # noqa: E402
from app.providers.openai import chat, open_client  # noqa: E402
from app.runs.anchoring import (  # noqa: E402
    EVENT_CHANGE,
    LEAD_S,
    BlockPlacement,
    Line,
    candidate_moments,
    kept_seconds,
    line_on_time,
    moment_budgets,
    place_block,
    validate_lines,
    word_budget,
)
from app.runs.holds import MAX_HOLD_S  # noqa: E402
from app.runs.lifecycle import RunRef  # noqa: E402
from app.runs.timeline import Unit, plan_render  # noqa: E402
from app.runs.voice_clips import clip_uri, read_clip, sidecar  # noqa: E402
from app.shared.config import get_settings  # noqa: E402

_EVALS = Path(__file__).resolve().parent
OUT = _EVALS / "renders" / "_anchor" / "2026-11-26"
_STORE = _EVALS / "data" / "store"
_RENDERS = _EVALS / "renders"
VIDEO1_RUN = UUID("1500927f-4a22-4efd-a976-94aa5560aa66")
BUILD = [
    "video1",
    "photoshop-Photoshop_A_Task_1_9_3_25_5_19-840",
    "google-sheets-Google_Sheets_B_Task_2_8_13_2025_13_47_36-570",
    "figma-Figma_A_Task_1_8_13_2025_19_27_25-1020",
]
HELD_OUT = [
    "excel-Excel_B_Task_1_8_30_25_3_54-840",
    "google-slides-Google_Slides_B_Task_2_8_12_2025_11_41_01-2010",
]
# Deviation from the spec ("measured as today"): a line clip's own trailing pause (0.5-1.3 s from this
# TTS) would be paid once per line instead of once per block, so the trial trims it to TAIL_S.
TAIL_S = 0.15
MAX_ATTEMPTS = 3  # the agent's attempt budget (app.agent.agent: max_attempts=3)
SPEECH_S = 2.0  # the speaker's own words within this far of a moment go to the writer
_GRAY_W = 64
_NAME_W = 768

NAME_PROMPT = """You name moments in a screen recording for a narrator.
You get, per candidate moment, two frames: the sample just before it and the one at or just after
it, each labelled with its time, plus what an analyst already wrote about this part of the video.
For each candidate time give:
- t: the candidate's time, copied exactly as given. Answer only for the times you were given.
- what: a few words a narrator can say about what changed between the two frames
  ("opens the Export dialog", "scrolls to Open roles", "selects cell B4"). Describe only what
  changed between the two frames. Use on-screen names exactly as shown.
- narratable: false when the change is only a cursor move, loading flicker, an animation or a video
  playing on the page, or nothing a viewer would notice; true otherwise.
Recorder chrome and the Stepwise recorder page (a recording timer, a Stop button) are never an
event: mark them narratable false."""

WRITE_PROMPT = """You rewrite one narration block of a screen-recording tutorial into spoken lines,
each line starting at a moment on screen. This is a rewrite, not new writing: no new facts.
Input:
- MOMENTS: [{t, what, budget_words, speech}] in time order. what is what changes on screen at t;
  speech is what the original speaker said near t (may be empty).
- TEXT: the block's current narration: the source of facts and wording.
- KEY_TERMS: terms to keep when the text uses them.
- INTRO_BUDGET_WORDS: room for an intro line before the first moment (0 = no room).
Return lines: [{text, event_t}] where event_t is a moment's t copied exactly, or null.
Rules:
- One line per moment you narrate. You may skip minor moments. Prefer fewer, fuller lines: use a
  moment when there is something worth saying about what is on screen then, and let that line run
  on over the moments you skip. A bare caption ("Menu opens.") is too thin: say what the viewer
  should notice, in TEXT's words.
- Lines in time order; each line is about what is on screen at its moment. Keep the on-screen names
  and facts of TEXT that fit, each in the line whose moment shows it; never name in a line what only
  appears at a later moment.
- Each line fits its budget_words. When you skip the moments after a line, that line may also use
  their budgets: its room runs until the next moment you use. When a line does not fit, skip the
  moment after it (so the line gets its room) or cut words; do not just restate it.
- At most one null line, and only as the first line: an intro at the block start, within
  INTRO_BUDGET_WORDS. Use none when INTRO_BUDGET_WORDS is 0.
- Keep the current text's facts and key terms, and add none. Same language and voice as TEXT
  (first person stays first person). Use on-screen names as given in what.
- Each line is a complete sentence that ends with a period, question mark or exclamation mark."""


# ---------- schemas ----------


class _Event(BaseModel):
    t: float
    what: str
    narratable: bool


class _Events(BaseModel):
    events: list[_Event]


class _Line(BaseModel):
    text: str
    event_t: float | None


class Lines(BaseModel):
    lines: list[_Line]


# ---------- pure parts (tested in evals/tests/test_anchor_trial.py) ----------


def changes_from_gray(raw: bytes, width: int, height: int) -> list[tuple[float, float]]:
    """``(t, change)`` per 1 fps grayscale sample: mean absolute difference to the previous, 0..1."""
    size = width * height
    frames = [raw[i : i + size] for i in range(0, len(raw) - size + 1, size)]
    out: list[tuple[float, float]] = []
    for k, frame in enumerate(frames):
        if k == 0:
            out.append((0.0, 0.0))
            continue
        prev = frames[k - 1]
        out.append((float(k), sum(abs(a - b) for a, b in zip(frame, prev, strict=True)) / (255 * size)))
    return out


def groups_of(entries: Sequence[EDLEntry]) -> list[list[EDLEntry]]:
    """Kept entries grouped the way ``timeline.narrated_units`` groups them: one unit per group."""
    kept = [e for e in sorted(entries, key=lambda e: e.src[0]) if e.action != "cut"]
    out: list[list[EDLEntry]] = []
    for entry in kept:
        if out and entry.block_id is not None and out[-1][-1].block_id == entry.block_id:
            out[-1].append(entry)
        else:
            out.append([entry])
    return out


def plan_units(
    today: Sequence[Unit], groups: Sequence[Sequence[EDLEntry]], placed: Mapping[str, BlockPlacement]
) -> list[Unit]:
    """Today's units with each placed block's unit swapped for its per-line units."""
    if len(today) != len(groups):
        raise ValueError("today's units and the groups must line up")
    out: list[Unit] = []
    for unit, group in zip(today, groups, strict=True):
        block_id = group[0].block_id
        if block_id is not None and block_id in placed and unit.audio == "clip":
            out.extend(placed[block_id].units)
        else:
            out.append(unit)
    return out


def sample_pool(proposal: Proposal, segments: Sequence[Any], times: Sequence[float]) -> list[float]:
    """The sample times a candidate could come from: kept, narrated, non-idle picture outside drops."""
    from app.runs.packet import is_idle

    by_ctx = {ctx.seg_id: ctx for ctx in proposal.seg_contexts}
    idle = {seg.seg_id for seg in segments if is_idle(seg, by_ctx.get(seg.seg_id))}
    kept = [
        e.src for e in proposal.edit_plan.entries if e.action != "cut" and e.block_id and e.seg_id not in idle
    ]
    holes = [e.src for e in proposal.edit_plan.entries if e.action == "cut"]
    holes += [d.span for d in proposal.transcript_ctx.drops]

    def inside(t: float, spans: Sequence[tuple[float, float]]) -> bool:
        return any(a <= t < b for a, b in spans)

    return [t for t in times if inside(t, kept) and not inside(t, holes)]


def owner_segment(group: Sequence[EDLEntry], t: float) -> str:
    """The segment of the kept entry that shows source time ``t`` (the nearest one at an edge)."""

    def distance(entry: EDLEntry) -> tuple[bool, float]:
        start, end = entry.src
        inside = start - 1e-6 <= t < end
        return (not inside, 0.0 if inside else min(abs(t - start), abs(t - end)))

    return min(group, key=distance).seg_id


def longest_hold(units: Sequence[Unit]) -> float:
    return max((sum(p.freeze_s for p in u.pieces) for u in units), default=0.0)


def long_holds(units: Sequence[Unit]) -> list[float]:
    holds = [sum(p.freeze_s for p in u.pieces) for u in units]
    return [round(h, 2) for h in holds if h > MAX_HOLD_S + 1e-9]


def win_bar(base: Sequence[Mapping[str, Any]], anch: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The spec's win-bar conditions over paired held-out results (score.json merged with trial.json).

    Each row: condition, baseline value, anchored value, passed. The owner's watch-through is the
    sixth condition and is never decided here.
    """

    def mean(rows: Sequence[Mapping[str, Any]], key: str) -> float:
        return statistics.fmean(float(r[key] or 0.0) for r in rows)

    rows: list[dict[str, Any]] = []
    b_sp, a_sp = mean(base, "strict_precision"), mean(anch, "strict_precision")
    rows.append(
        {
            "condition": "strict precision +10 pts (mean)",
            "baseline": b_sp,
            "anchored": a_sp,
            "passed": a_sp - b_sp >= 0.10 - 1e-9,
        }
    )
    b_ahead = sum(int(r["ahead"]) for r in base)
    a_ahead = sum(int(r["ahead"]) for r in anch)
    rows.append(
        {
            "condition": "ahead >1 s at least halved",
            "baseline": b_ahead,
            "anchored": a_ahead,
            "passed": a_ahead * 2 <= b_ahead if b_ahead else a_ahead == 0,
        }
    )
    misses = [float(r["mean_miss"] or 0.0) for r in anch]
    rows.append(
        {
            "condition": "mean_miss < 1.5 s (each video)",
            "baseline": [r["mean_miss"] for r in base],
            "anchored": [r["mean_miss"] for r in anch],
            "passed": all(m < 1.5 for m in misses),
        }
    )
    new_holds = []
    for b, a in zip(base, anch, strict=True):
        allowed = sorted(b["long_holds"], reverse=True)
        mine = sorted(a["long_holds"], reverse=True)
        # each anchored hold over MAX_HOLD_S needs a baseline hold at least as long to pair with
        new_holds.append(
            len(mine) > len(allowed) or any(m > n + 1e-9 for m, n in zip(mine, allowed, strict=False))
        )
    rows.append(
        {
            "condition": f"no new hold > {MAX_HOLD_S:.0f} s",
            "baseline": [r["long_holds"] for r in base],
            "anchored": [r["long_holds"] for r in anch],
            "passed": not any(new_holds),
        }
    )
    b_len = sum(float(r["total_s"]) for r in base)
    a_len = sum(float(r["total_s"]) for r in anch)
    rows.append(
        {
            "condition": "total length at most +10 %",
            "baseline": b_len,
            "anchored": a_len,
            "passed": a_len <= b_len * 1.10 + 1e-9,
        }
    )
    rows.append({"condition": "owner's watch-through agrees", "baseline": "", "anchored": "", "passed": None})
    return rows


def _hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()[:20]


# ---------- the video ----------


@dataclass
class Video:
    name: str
    run: RunRef
    store: LocalStore
    pre: PreprocessResult
    proposal: Proposal
    voice_id: str
    wps: float

    @property
    def mezz(self) -> Path:
        return self.store.local_path(self.store.mezz_uri(self.run.id))


@dataclass
class BlockLog:
    block_id: str
    candidates: list[float] = field(default_factory=lambda: [])
    named: list[dict[str, Any]] = field(default_factory=lambda: [])
    lines: list[dict[str, Any]] = field(default_factory=lambda: [])
    attempts: int = 0
    notes: list[list[str]] = field(default_factory=lambda: [])
    timing_failures: list[str] = field(default_factory=lambda: [])
    outcome: str = ""  # anchored | fallback | no_moments | split | silent


def _load_case(name: str) -> Video:
    state = AgentState.model_validate(json.loads((_RENDERS / name / "result.json").read_text())["state"])
    assert state.script is not None and state.edit_plan is not None and state.transcript_ctx is not None
    proposal = Proposal(
        run_id=state.run_id,
        version=1,
        source="agent",
        script=state.script,
        edit_plan=state.edit_plan,
        seg_contexts=list(state.seg_contexts),
        transcript_ctx=state.transcript_ctx,
        checks=[],
        flags=[],
    )
    workspace = UUID("00000000-0000-0000-0000-0000000000e1")  # the harness's eval workspace
    run = RunRef(
        id=UUID(state.run_id),
        workspace_id=workspace,
        video_id=UUID(int=0),
        status="agent_running",
        stage=None,
        attempt=1,
        mode="review",
        duration_s=state.pre.duration,
    )
    voice = get_settings().openai_speech_voice  # the harness renders with the default voice
    return Video(name, run, LocalStore(_STORE), state.pre, proposal, voice, state.voice_wps)


async def _load_video1() -> Video:
    """Run 1500927f's latest proposal, read-only; its mezz and clips are copied into the eval store."""
    import os

    import psycopg

    from app.pipeline import stages
    from app.runs import lifecycle, review
    from app.runs.checks import VOICE_WPS
    from app.shared import db
    from app.shared.storage import get_storage

    settings = get_settings()
    with psycopg.connect(os.environ["DATABASE_URL_ADMIN"]) as conn:
        row = conn.execute("select workspace_id from runs where id = %s", (VIDEO1_RUN,)).fetchone()
        assert row is not None
        workspace = row[0]
    assert settings.database_url_worker is not None
    await db.open_worker_pool(settings.database_url_worker)
    try:
        async with db.worker_tx(workspace) as conn:
            run = await lifecycle.load(conn, VIDEO1_RUN, for_update=False)
            assert run is not None
            latest = await review.latest(conn, run)
            assert latest is not None
            proposal = latest[1]
            pre = await stages._pre_result(conn, run.id)
            voice_id = await stages._voice_id(conn, run.id) or settings.openai_speech_voice
    finally:
        await db.close_worker_pool()
    gcs = get_storage()
    store = LocalStore(_STORE)
    mezz = store.local_path(store.mezz_uri(run.id))
    if not mezz.is_file():
        mezz.parent.mkdir(parents=True, exist_ok=True)
        await gcs.download_to(gcs.mezz_uri(run.id), mezz)
    for block in proposal.script.blocks:
        local = clip_uri(store, run.id, voice_id, block.text)
        if store.exists_sync(sidecar(local)):
            continue
        remote = clip_uri(gcs, run.id, voice_id, block.text)
        if await read_clip(gcs, remote) is None:
            continue
        for src, dst in ((remote, local), (sidecar(remote), sidecar(local))):
            target = store.local_path(dst)
            target.parent.mkdir(parents=True, exist_ok=True)
            await gcs.download_to(src, target)
    return Video("video1", run, store, pre, proposal, voice_id, VOICE_WPS)


async def load(name: str) -> Video:
    return await _load_video1() if name == "video1" else _load_case(name)


# ---------- step 1: samples ----------


def _run(*args: str) -> bytes:
    return subprocess.run(args, check=True, capture_output=True).stdout


def samples(video: Video, cache: Path) -> list[tuple[float, float]]:
    path = cache / "changes.json"
    if not path.exists():
        height = max(2, round(_GRAY_W * video.pre.height / max(video.pre.width, 1) / 2) * 2)
        raw = _run(
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(video.mezz),
            "-vf",
            f"fps=1,scale={_GRAY_W}:{height},format=gray",
            "-f",
            "rawvideo",
            "pipe:",
        )
        path.write_text(json.dumps(changes_from_gray(raw, _GRAY_W, height)))
    return [(float(t), float(c)) for t, c in json.loads(path.read_text())]


def frame_files(video: Video, cache: Path) -> list[Path]:
    dest = cache / "frames"
    dest.mkdir(parents=True, exist_ok=True)
    files = sorted(dest.glob("*.jpg"))
    if not files:
        _run(
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(video.mezz),
            "-vf",
            f"fps=1,scale={_NAME_W}:-2",
            "-q:v",
            "4",
            str(dest / "%05d.jpg"),
        )
        files = sorted(dest.glob("*.jpg"))
    return files


# ---------- model calls, cached ----------


class _Cache:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.data: dict[str, Any] = json.loads(path.read_text()) if path.exists() else {}

    def get(self, key: str) -> Any:
        return self.data.get(key)

    def put(self, key: str, value: Any) -> None:
        self.data[key] = value
        self.path.write_text(json.dumps(self.data, indent=1, ensure_ascii=False))


def _client() -> tuple[Any, Any]:
    settings = get_settings()
    http = open_client(settings.openai_api_key, None)
    http.timeout = 180.0
    return http, settings


def _chat(messages: list[dict[str, Any]], schema: type[BaseModel]) -> Any:
    http, settings = _client()
    return chat(
        http,
        base_url=settings.openai_base_url,
        model=settings.openai_chat_model,
        messages=messages,
        schema=schema,
    )


def _image(path: Path) -> dict[str, Any]:
    data = base64.b64encode(path.read_bytes()).decode()
    return {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{data}"}}


def name_moments(
    ctx: SegContext | None, times: Sequence[float], files: Sequence[Path], cache: _Cache
) -> list[dict[str, Any]]:
    """One vision call per segment: ``{t, what, narratable}`` for offered times only."""
    key = _hash({"prompt": NAME_PROMPT, "label": ctx.label if ctx else "", "times": list(times)})
    found = cache.get(key)
    if found is None:
        last = len(files) - 1
        content: list[dict[str, Any]] = [
            {
                "type": "text",
                "text": "ANALYST LABEL: "
                + (ctx.label if ctx else "")
                + "\nSCREEN TEXT: "
                + json.dumps(ctx.screen_text if ctx else [])
                + "\nCANDIDATE TIMES: "
                + json.dumps(list(times)),
            }
        ]
        for t in times:
            after = min(last, math.ceil(t - 1e-6))
            before = max(0, min(last, math.floor(t + 1e-6) - 1 if float(t).is_integer() else math.floor(t)))
            content.append({"type": "text", "text": f"Candidate t={t}: before (frame at {before} s)"})
            content.append(_image(files[before]))
            content.append({"type": "text", "text": f"Candidate t={t}: after (frame at {after} s)"})
            content.append(_image(files[after]))
        result = _chat(
            [{"role": "system", "content": NAME_PROMPT}, {"role": "user", "content": content}], _Events
        )
        found = [event.model_dump() for event in result.events]
        cache.put(key, found)
    offered = {round(t, 2) for t in times}
    seen: set[float] = set()
    out: list[dict[str, Any]] = []
    for event in found:
        t = round(float(event["t"]), 2)
        if t in offered and t not in seen:
            seen.add(t)
            out.append({"t": t, "what": str(event["what"]), "narratable": bool(event["narratable"])})
    return out


def _speech(video: Video, t: float) -> str:
    return " ".join(w.w.strip() for w in video.pre.words if t - SPEECH_S <= w.start <= t + SPEECH_S)


# ---------- the anchored plan ----------


@dataclass
class Placed:
    placement: BlockPlacement
    lines: list[Line]


def _write_block(
    video: Video,
    group: Sequence[EDLEntry],
    moments: list[dict[str, Any]],
    text: str,
    speak: Callable[[str], float],
    all_entries: Sequence[EDLEntry],
    fps: float,
    cache: _Cache,
    log: BlockLog,
) -> Placed | None:
    times = [m["t"] for m in moments]
    budgets = moment_budgets(times, group, video.wps)
    block_start = min(e.src[0] for e in group)
    intro = (
        word_budget(kept_seconds(group, block_start, times[0]), video.wps) if times[0] > block_start else 0
    )
    body = {
        "MOMENTS": [
            {"t": m["t"], "what": m["what"], "budget_words": b, "speech": _speech(video, m["t"])}
            for m, b in zip(moments, budgets, strict=True)
        ],
        "TEXT": text,
        "KEY_TERMS": video.proposal.transcript_ctx.key_terms,
        "INTRO_BUDGET_WORDS": intro,
    }
    messages = [
        {"role": "system", "content": WRITE_PROMPT},
        {"role": "user", "content": json.dumps(body, ensure_ascii=False, indent=1)},
    ]
    bounds = {seg.seg_id: (seg.start, seg.end) for seg in video.pre.segments}
    result: dict[str, Placed] = {}

    def attempt(error: InvalidResponse | None) -> Placed:
        log.attempts += 1
        current = (
            messages
            if error is None
            else [*messages, {"role": "user", "content": repair_feedback(error, "Lines")}]
        )
        key = _hash({"messages": current})
        raw = cache.get(key)
        if raw is None:
            raw = _chat(current, Lines).model_dump()
            cache.put(key, raw)
        lines = [Line(item["text"].strip(), item["event_t"]) for item in raw["lines"]]
        content = json.dumps(raw, ensure_ascii=False)
        notes = validate_lines(lines, times, group, video.wps) if lines else ["no lines"]
        if notes:
            log.notes.append(notes)
            raise InvalidResponse("\n".join(notes), content)
        lines = [Line(ln.text, None if ln.event_t is None else round(ln.event_t, 2)) for ln in lines]
        clips = [speak(ln.text) for ln in lines]
        ids = [f"{group[0].block_id}#{i}" for i in range(len(lines))]
        try:
            placement = place_block(
                lines,
                clips,
                ids,
                group,
                video.proposal.seg_contexts,
                fps,
                all_entries=all_entries,
                bounds=bounds,
                drops=video.proposal.transcript_ctx.drops,
            )
        except ValueError as exc:
            log.notes.append([str(exc)])
            raise InvalidResponse(str(exc), content) from exc
        timing = line_on_time(placement, video.wps, [len(ln.text.split()) for ln in lines])
        log.lines = [
            {"text": ln.text, "event_t": ln.event_t, "clip_s": c} for ln, c in zip(lines, clips, strict=True)
        ]
        if timing:
            log.timing_failures.extend(timing)
            log.notes.append(timing)
            raise InvalidResponse("\n".join(timing), content)
        result["placed"] = Placed(placement, lines)
        return result["placed"]

    try:
        return call_with_repair("anchor_writer", attempt, MAX_ATTEMPTS)
    except NodeRetriesExhausted:
        return None


def _speaker(video: Video) -> Callable[[str], tuple[bytes, float]]:
    from app.providers.bundle import build

    bundle = build(get_settings(), frame_reader=video.store.download_bytes)

    def speak_line(text: str) -> tuple[bytes, float]:
        clip = bundle.synthesize(
            make_call(str(video.run.workspace_id), str(video.run.id), "voice"), text, video.voice_id
        )
        return clip.audio, clip.duration_s

    return speak_line


def _trim_tail(src: Path, dest: Path) -> None:
    """The clip without the pause the voice leaves after its last word, beyond ``TAIL_S``."""
    if not dest.exists():
        quiet = f"silenceremove=start_periods=1:start_silence={TAIL_S}:start_threshold=-40dB"
        _run("ffmpeg", "-v", "error", "-y", "-i", str(src), "-af", f"areverse,{quiet},areverse", str(dest))


def _seconds(path: Path) -> float:
    out = _run("ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path))
    return float(out.decode().strip())


def _lead_wav(src: Path, dest: Path) -> None:
    """The line's audio: LEAD_S of silence, then its clip."""
    if not dest.exists():
        ms = round(LEAD_S * 1000)
        _run("ffmpeg", "-v", "error", "-y", "-i", str(src), "-af", f"adelay={ms}:all=1", str(dest))


async def run_video(name: str) -> dict[str, Any]:
    video = await load(name)
    cache_dir = OUT / "cache" / name
    cache_dir.mkdir(parents=True, exist_ok=True)
    videos = OUT / "videos" / name
    videos.mkdir(parents=True, exist_ok=True)
    speaker = _speaker(video)
    fps = (await media.probe(video.mezz)).fps
    proposal = video.proposal
    segments = video.pre.segments

    # 1. baseline: today's render of the same proposal
    baseline_mp4 = videos / "baseline.mp4"
    base_uri = f"gs://{video.store.bucket_name}/runs/{video.run.id}/post/anchor/baseline.mp4"
    if not baseline_mp4.exists():
        await media.render(
            video.store,
            video.run,
            proposal,
            base_uri,
            voice="ai",
            segments=segments,
            speaker=speaker,
            voice_id=video.voice_id,
        )
        await video.store.download_to(base_uri, baseline_mp4)
    block_clips: dict[str, float] = {}
    block_wavs: dict[str, Path] = {}
    for block in proposal.script.blocks:
        ref = await read_clip(video.store, clip_uri(video.store, video.run.id, video.voice_id, block.text))
        if ref is not None:
            block_clips[block.block_id] = ref.duration_s
            block_wavs[block.block_id] = video.store.local_path(ref.uri)
    today = plan_render(proposal, voice="ai", fps=fps, segments=segments, clip_seconds=block_clips)

    # 2. anchored
    changes = samples(video, cache_dir)
    files = frame_files(video, cache_dir)
    names = _Cache(cache_dir / "names.json")
    writes = _Cache(cache_dir / "lines.json")
    entries = proposal.edit_plan.entries
    cuts = [e for e in entries if e.action == "cut"]
    by_ctx = {ctx.seg_id: ctx for ctx in proposal.seg_contexts}
    by_block = {b.block_id: b for b in proposal.script.blocks}
    groups = groups_of(entries)
    counts: dict[str, int] = {}
    for group in groups:
        if group[0].block_id is not None:
            counts[group[0].block_id] = counts.get(group[0].block_id, 0) + 1

    pads = cache_dir / "audio"
    pads.mkdir(exist_ok=True)
    trimmed: dict[str, Path] = {}

    def speak(text: str) -> float:
        """One clip per line through today's speaker, its trailing pause trimmed (see TAIL_S)."""
        media.speak_block(video.store, video.run.id, video.voice_id, speaker, text)
        src = video.store.local_path(clip_uri(video.store, video.run.id, video.voice_id, text))
        dest = pads / f"{src.stem}-trim.wav"
        _trim_tail(src, dest)
        trimmed[text] = dest
        return _seconds(dest)

    logs: list[BlockLog] = []
    placed: dict[str, Placed] = {}
    for group, unit in zip(groups, today, strict=True):
        block_id = group[0].block_id
        if block_id is None or unit.audio != "clip" or block_id not in by_block:
            continue
        log = BlockLog(block_id)
        logs.append(log)
        if counts[block_id] > 1:
            log.outcome = "split"
            continue
        log.candidates = candidate_moments(
            changes, segments, proposal.seg_contexts, [*group, *cuts], proposal.transcript_ctx.drops
        )
        per_seg: dict[str, list[float]] = {}
        for t in log.candidates:
            owner = owner_segment(group, t)
            per_seg.setdefault(owner, []).append(t)
        named: list[dict[str, Any]] = []
        for seg_id, times in per_seg.items():
            named += await asyncio.to_thread(name_moments, by_ctx.get(seg_id), times, files, names)
        log.named = sorted(named, key=lambda m: m["t"])
        moments = [m for m in log.named if m["narratable"]]
        if not moments:
            log.outcome = "no_moments"
            continue
        result = await asyncio.to_thread(
            _write_block, video, group, moments, by_block[block_id].text, speak, entries, fps, writes, log
        )
        if result is None:
            log.outcome = "fallback"
            continue
        log.outcome = "anchored"
        placed[block_id] = result
    units = plan_units(today, groups, {k: v.placement for k, v in placed.items()})
    anchored_mp4 = videos / "anchored.mp4"
    audio: dict[str, Path] = dict(block_wavs)
    for block_id, item in placed.items():
        for line_place in item.placement.lines:
            key = f"{block_id}#{line_place.index}"
            src = trimmed[item.lines[line_place.index].text]
            if line_place.lead_s > 0:
                dest = pads / f"{src.stem}-lead.wav"
                await asyncio.to_thread(_lead_wav, src, dest)
                audio[key] = dest
            else:
                audio[key] = src
    used = {u.block_id for u in units if u.audio == "clip"}
    audio = {k: v for k, v in audio.items() if k in used}
    plan_key = _hash([asdict(u) for u in units])
    stamp = cache_dir / "anchored.plan"
    if not anchored_mp4.exists() or not stamp.exists() or stamp.read_text() != plan_key:
        await media._encode(video.mezz, audio, units, anchored_mp4, fps)
        stamp.write_text(plan_key)
        shutil.rmtree(OUT / "anchored" / name, ignore_errors=True)  # its scores were for the old render

    trial = {
        "name": name,
        "event_change": EVENT_CHANGE,
        "candidates_found": sum(len(log.candidates) for log in logs),
        "candidates_named": sum(1 for log in logs for m in log.named if m["narratable"]),
        "candidates_not_narratable": sum(1 for log in logs for m in log.named if not m["narratable"]),
        "candidates_used": sum(1 for b in placed.values() for ln in b.lines if ln.event_t is not None),
        "writer_repairs": sum(max(0, log.attempts - 1) for log in logs),
        "fallback_blocks": [log.block_id for log in logs if log.outcome in ("fallback", "split")],
        "no_moment_blocks": [log.block_id for log in logs if log.outcome == "no_moments"],
        "anchored_blocks": [log.block_id for log in logs if log.outcome == "anchored"],
        "baseline": {
            "total_s": sum(u.seconds for u in today),
            "longest_hold": longest_hold(today),
            "long_holds": long_holds(today),
        },
        "anchored": {
            "total_s": sum(u.seconds for u in units),
            "longest_hold": longest_hold(units),
            "long_holds": long_holds(units),
        },
        "line_on_time_failures": [f"{log.block_id}: {note}" for log in logs for note in log.timing_failures],
        "final_line_on_time": [
            f"{block_id}: {note}"
            for block_id, b in placed.items()
            for note in line_on_time(b.placement, video.wps, [len(ln.text.split()) for ln in b.lines])
        ],
        "blocks": [asdict(log) for log in logs],
        "videos": {"baseline": str(baseline_mp4), "anchored": str(anchored_mp4)},
    }
    (OUT / f"{name}.trial.json").write_text(json.dumps(trial, indent=1, ensure_ascii=False))

    # 3. score both with the part 1 metric
    for kind, mp4 in (("baseline", baseline_mp4), ("anchored", anchored_mp4)):
        await asyncio.to_thread(sync_eval.run, mp4, OUT / kind, name)
    return trial


# ---------- change distribution ----------


async def change_distribution(names: Sequence[str]) -> dict[str, Any]:
    """Changes of the samples inside kept, non-idle picture of narrated blocks, per video and pooled."""
    pooled: list[float] = []
    per: dict[str, Any] = {}
    for name in names:
        video = await load(name)
        cache_dir = OUT / "cache" / name
        cache_dir.mkdir(parents=True, exist_ok=True)
        changes = samples(video, cache_dir)
        values = [c for t, c in changes if t in sample_pool(video.proposal, video.pre.segments, [t])]
        pooled += values
        per[name] = _quantiles(values)
    out = {"per_video": per, "pooled": _quantiles(pooled), "values": sorted(pooled)}
    (OUT / "changes.json").write_text(json.dumps(out, indent=1))
    return out


def _quantiles(values: Sequence[float]) -> dict[str, float]:
    if not values:
        return {}
    qs = statistics.quantiles(values, n=20, method="inclusive")
    return {
        "n": len(values),
        "min": min(values),
        **{f"p{5 * (i + 1)}": q for i, q in enumerate(qs)},
        "max": max(values),
    }


# ---------- report ----------


def _score(kind: str, name: str) -> dict[str, Any]:
    return json.loads((OUT / kind / name / "score.json").read_text())


def _pct(value: Any) -> str:
    return "–" if value is None else f"{float(value):.0%}"


def _sec(value: Any) -> str:
    return "–" if value is None else f"{float(value):.1f}s"


def table(names: Sequence[str]) -> list[str]:
    lines = [
        "| video | kind | strict precision | precision | ahead >1s | behind >1s | mean miss "
        "| unseen/mentions | total length | longest hold | holds >1s |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for name in names:
        trial = json.loads((OUT / f"{name}.trial.json").read_text())
        for kind in ("baseline", "anchored"):
            s, t = _score(kind, name), trial[kind]
            lines.append(
                f"| {name} | {kind} | {_pct(s['strict_precision'])} | {_pct(s['precision'])} | {s['ahead']} "
                f"| {s['behind']} | {_sec(s['mean_miss'])} | {s['unseen']}/{s['mentions']} "
                f"| {t['total_s']:.1f}s | {t['longest_hold']:.2f}s | {t['long_holds']} |"
            )
    return lines


def counts_table(names: Sequence[str]) -> list[str]:
    lines = [
        "| video | candidates found | named narratable | not narratable | used | writer repairs "
        "| fallback blocks | no-moment blocks | anchored blocks | line_on_time failures (all attempts) |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for name in names:
        t = json.loads((OUT / f"{name}.trial.json").read_text())
        lines.append(
            f"| {name} | {t['candidates_found']} | {t['candidates_named']} "
            f"| {t['candidates_not_narratable']} | {t['candidates_used']} | {t['writer_repairs']} "
            f"| {t['fallback_blocks'] or '–'} | {t['no_moment_blocks'] or '–'} "
            f"| {len(t['anchored_blocks'])} | {len(t['line_on_time_failures'])} |"
        )
    return lines


def win_table(names: Sequence[str]) -> list[str]:
    base, anch = [], []
    for name in names:
        trial = json.loads((OUT / f"{name}.trial.json").read_text())
        base.append({**_score("baseline", name), **trial["baseline"]})
        anch.append({**_score("anchored", name), **trial["anchored"]})
    lines = ["| condition | baseline | anchored | pass |", "|---|---|---|---|"]
    for row in win_bar(base, anch):

        def fmt(v: Any) -> str:
            if isinstance(v, float):
                return f"{v:.3f}"
            if isinstance(v, list):
                return ", ".join(
                    "–" if x is None else (f"{x:.2f}" if isinstance(x, float) else str(x)) for x in v
                )
            return str(v)

        verdict = "owner" if row["passed"] is None else ("PASS" if row["passed"] else "FAIL")
        lines.append(f"| {row['condition']} | {fmt(row['baseline'])} | {fmt(row['anchored'])} | {verdict} |")
    return lines


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["changes", "run", "report"])
    parser.add_argument("cases", nargs="*")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    if args.command == "changes":
        result = asyncio.run(change_distribution(args.cases or BUILD))
        print(json.dumps({"per_video": result["per_video"], "pooled": result["pooled"]}, indent=1))
    elif args.command == "run":
        for name in args.cases:
            print(f"{name}: running", flush=True)
            trial = asyncio.run(run_video(name))
            summary = {k: v for k, v in trial.items() if k not in ("blocks",)}
            print(json.dumps(summary, indent=1, ensure_ascii=False), flush=True)
    else:
        names = args.cases or BUILD
        print("\n".join(table(names)))
        print()
        print("\n".join(counts_table(names)))
        if all((OUT / f"{n}.trial.json").exists() for n in HELD_OUT):
            print()
            print("\n".join(win_table(HELD_OUT)))


if __name__ == "__main__":
    main()
