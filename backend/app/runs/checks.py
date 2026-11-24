"""Mechanical checks the review API re-runs on every edit and before approval.

Judgement stays with the agent. Only global limits live here.
"""

import hashlib
import math
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING

from app.contracts.enums import ProposalSource, VoiceMode
from app.contracts.pipeline import (
    Agent,
    AgentState,
    CheckResult,
    Drop,
    EditPlan,
    EDLEntry,
    FixOptions,
    Issue,
    PreprocessResult,
    Script,
    ScriptBlock,
    SegContext,
    Segment,
    Span,
    Spot,
    TranscriptContext,
    Word,
)
from app.runs.packet import Scene, ScenePacket, build_packet, is_idle, scenes_in

if TYPE_CHECKING:
    from app.runs.timeline import Unit

EDL_VALID = "edl_valid"
# Advisory pseudo check carrying the reviewer's open issues onto the proposal; never blocks approval.
REVIEWER_CHECK = "reviewer"
NO_REPETITION = "no_repetition"
FIX_OPTIONS_RESPECTED = "fix_options_respected"
HOLD_BOUNDED = "hold_bounded"
MAX_SPEED = 2.0
MIN_DUR = 0.3
# Assumed speaking rate (words/s) until a measured rate per voice is stored.
VOICE_WPS = 2.0
MIN_LINE_S = 2.5  # 5 words at VOICE_WPS: the shortest stretch that can carry one spoken line
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_URL = re.compile(r"https?://\S+|www\.\S+")
_QUOTE = re.compile(r'"([^"]+)"')
_WORD = re.compile(r"[\w']+")
_SENTENCE_END = re.compile(r"[.!?]+")
_PHRASE_WORDS = 5
_INTERNAL_ID = re.compile(r"\b(?:seg|block|step|frame)_\w+\b", re.IGNORECASE)
_CHECK_NAMES = (
    "script_references",
    "length_fit",
    "one_scene_per_block",
    NO_REPETITION,
    "key_terms_kept",
    "coverage_order",
    "nothing_invented",
    "clean_only",
    EDL_VALID,
    "edl_covers_script",
    "cuts_spare_must_keep",
    HOLD_BOUNDED,
    FIX_OPTIONS_RESPECTED,
    "reasons_plain",
)


def estimate_script(script: Script, voice_wps: float = VOICE_WPS) -> Script:
    return script.model_copy(
        update={
            "blocks": [
                block.model_copy(update={"est_dur": round(len(block.text.split()) / voice_wps, 3)})
                for block in script.blocks
            ]
        }
    )


def script_references(
    script: Script, segments: Sequence[Segment], seg_contexts: Sequence[SegContext] = ()
) -> CheckResult:
    spans = {seg.seg_id: (seg.start, seg.end) for seg in segments}
    known = set(spans) or {ctx.seg_id for ctx in seg_contexts}
    issues: list[Issue] = []
    for block in script.blocks:
        unknown = set(block.seg_ids) - known
        if not block.seg_ids or unknown or len(set(block.seg_ids)) != len(block.seg_ids):
            issues.append(
                _issue(
                    "script_references",
                    block.block_id,
                    block.source_span,
                    "This line is not linked to valid scenes in the recording.",
                    evidence="Unknown scene references: "
                    + (", ".join(sorted(unknown)) or "empty or repeated references"),
                    fix=f"Copy the exact seg_id values from the scenes. Allowed: {', '.join(sorted(known))}.",
                    structural=True,
                )
            )
        elif spans:
            expected = (min(spans[s][0] for s in block.seg_ids), max(spans[s][1] for s in block.seg_ids))
            if not expected[0] - 0.001 <= block.source_span[0] < block.source_span[1] <= expected[1] + 0.001:
                issues.append(
                    _issue(
                        "script_references",
                        block.block_id,
                        block.source_span,
                        "This line's time range does not match its scenes.",
                        fix=f"Set source_span within the exact scene range {expected}.",
                        structural=True,
                    )
                )
    return _script("script_references", issues)


def edl_valid(
    plan: EditPlan, seg_contexts: list[SegContext], duration_s: float | None, segments: Sequence[Segment] = ()
) -> CheckResult:
    issues: list[Issue] = []
    known = {s.seg_id for s in seg_contexts}
    bounds = {s.seg_id: (s.start, s.end) for s in segments}
    prev_end = 0.0
    for e in sorted(plan.entries, key=lambda e: e.src[0]):
        start, end = e.src
        bad: list[str] = []
        if e.seg_id not in known:
            bad.append("unknown segment")
        if e.seg_id in bounds:
            left, right = bounds[e.seg_id]
            if not left - 0.001 <= start < end <= right + 0.001:
                bad.append("outside its scene")
        if start < 0 or end <= start or (duration_s is not None and end > duration_s + 1e-6):
            bad.append(f"span {start}-{end} outside the video")
        if start < prev_end - 1e-6:
            bad.append("overlaps the previous entry")
        if e.action != "cut":
            if not 0 < e.speed <= MAX_SPEED:
                bad.append(f"speed {e.speed} outside (0, {MAX_SPEED}]")
            elif e.freeze_s < 0:
                bad.append("freeze_s is negative")
            elif (end - start) / e.speed + e.freeze_s < MIN_DUR:
                bad.append(f"edited duration below {MIN_DUR}s")
        if bad:
            issues.append(
                _issue(
                    EDL_VALID,
                    e.seg_id,
                    (start, end),
                    f"This cut can't be rendered ({', '.join(bad)}).",
                    fix="Keep this part within its scene and the video, in order, at a playable speed.",
                    structural="unknown segment" in bad,
                )
            )
        prev_end = max(prev_end, end)
    if not plan.entries:
        issues.append(
            _issue(EDL_VALID, "plan", (0.0, duration_s or 0.0), "The edit is empty.", structural=True)
        )
    return _result(EDL_VALID, "video_editor", issues)


def length_fit(
    script: Script,
    voice_wps: float,
    *,
    voice: VoiceMode = "ai",
    scenes: Sequence[Scene] | None = None,
    clip_seconds: Mapping[str, float] | None = None,
) -> CheckResult:
    """AI narration must fill what its scenes can play: shorter leaves dead air, longer holds frames.

    With ``scenes`` the band comes from code, not from the writer's own target. An idle scene is 0–0
    when this run may cut pauses, and its picture length when pauses must stay. The original voice
    is never spoken from the script, so it is skipped.
    """
    issues: list[Issue] = []
    if voice == "original":
        return _script("length_fit", issues)
    # Speech is quantized to whole words (steps of 1/voice_wps), so a band finer than half a step
    # cannot be hit by any text; a single-value target (10.777..10.777) is checked with that slack.
    tolerance = 0.5 / voice_wps
    for block in script.blocks:
        low, high = _band(block, scenes)
        measured = None if clip_seconds is None else clip_seconds.get(block.block_id)
        duration = len(block.text.split()) / voice_wps if measured is None else measured
        if duration < low - tolerance or duration > high + tolerance:
            short = duration < low
            words = round(abs((low if short else high) - duration) * voice_wps) or 1
            covered = [] if scenes is None else scenes_in(scenes, block.seg_ids)
            impossible = high <= 0 < len(block.text.split())
            issues.append(
                _issue(
                    "length_fit",
                    block.block_id,
                    block.source_span,
                    f"{_s(duration)} s of narration for {_s(low)}–{_s(high)} s of picture.",
                    evidence=_evidence(covered),
                    fix=(
                        f"{'Measured' if measured is not None else 'About'} {_s(duration)} s for "
                        f"{_s(low)}–{_s(high)} s of picture; "
                        + (
                            f"add about {words} words about what happens on screen here."
                            if short
                            else f"cut about {words} words; keep what the screen shows."
                        )
                    ),
                    structural=impossible,
                )
            )
    return _script("length_fit", issues)


def one_scene_per_block(
    script: Script, scenes: Sequence[Scene] | None, *, voice: VoiceMode = "ai"
) -> CheckResult:
    """AI narration speaks one scene per line, so the picture can follow the voice scene by scene.

    A scene may join a neighbour only when it is idle or too short to carry a line (narration limit
    below MIN_LINE_S). The original voice is the speaker's own grouping, so it is skipped.
    """
    issues: list[Issue] = []
    if voice == "original" or not scenes:
        return _script("one_scene_per_block", issues)
    for block in script.blocks:
        speakable = [
            scene
            for scene in scenes_in(scenes, block.seg_ids)
            if not scene.limits.idle and scene.limits.narration[1] >= MIN_LINE_S
        ]
        if len(speakable) < 2:
            continue
        split_at = speakable[1]
        issues.append(
            _issue(
                "one_scene_per_block",
                block.block_id,
                block.source_span,
                f"This part talks over {len(speakable)} scenes; give the {_scene_name(split_at)} scene "
                "its own line.",
                evidence=_evidence(speakable),
                fix=f"Split this block where the {_scene_name(split_at)} scene starts "
                f"({_s(split_at.at[0])} s); each part describes only its own scene.",
            )
        )
    return _script("one_scene_per_block", issues)


def _scene_name(scene: Scene) -> str:
    screen = scene.screen
    name = next((text for text in (*screen.headings, screen.label, scene.step or "") if text.strip()), "")
    return f"“{name.strip()}”" if name else "next"


def no_repetition(script: Script, voice: VoiceMode = "ai") -> CheckResult:
    """AI narration never repeats a 5-word phrase or a sentence inside a block (padding to fit time)."""
    issues: list[Issue] = []
    if voice == "original":
        return _script(NO_REPETITION, issues)
    for block in script.blocks:
        repeated = _repeated(block.text)
        if repeated is not None:
            issues.append(
                _issue(
                    NO_REPETITION,
                    block.block_id,
                    block.source_span,
                    f'The narration repeats "{repeated}".',
                    evidence=f'Repeated: "{repeated}"',
                    fix="Say something new from this part of the video, or say less.",
                )
            )
    return _script(NO_REPETITION, issues)


def key_terms_kept(
    script: Script,
    key_terms: list[str],
    words: list[Word],
    *,
    scenes: Sequence[Scene] | None = None,
) -> CheckResult:
    issues: list[Issue] = []
    for block in script.blocks:
        if scenes is not None:
            spoken = _vocabulary(scenes_in(scenes, block.seg_ids))
        else:
            spoken = _span_text(words, block.source_span)
        missing = [term for term in key_terms if _has_term(term, spoken) and not _has_term(term, block.text)]
        if missing:
            issues.append(
                _issue(
                    "key_terms_kept",
                    block.block_id,
                    block.source_span,
                    f"The narration drops {', '.join(missing)}, which the speaker said here.",
                    evidence=spoken[:200],
                    fix=f"Keep {', '.join(missing)} in this part.",
                )
            )
    return _script("key_terms_kept", issues)


def coverage_order(
    script: Script, segments: list[Segment], seg_contexts: Sequence[SegContext] | None = None
) -> CheckResult:
    """Every non-idle segment is narrated once, in order. Without ``seg_contexts`` the pixel flag
    decides idle (packet.is_idle with no context)."""
    issues: list[Issue] = []
    contexts = {ctx.seg_id: ctx for ctx in seg_contexts or []}
    spans = {seg.seg_id: (seg.start, seg.end) for seg in segments}
    used: dict[str, int] = {}
    for block in script.blocks:
        for seg_id in set(block.seg_ids):
            used[seg_id] = used.get(seg_id, 0) + 1
    for seg in segments:
        if not is_idle(seg, contexts.get(seg.seg_id)) and used.get(seg.seg_id, 0) == 0:
            issues.append(
                _issue(
                    "coverage_order",
                    seg.seg_id,
                    (seg.start, seg.end),
                    "This part of the video has no narration.",
                    fix="Give this part a line in the script.",
                    structural=True,
                )
            )
    for seg_id, count in used.items():
        if count > 1:
            issues.append(
                _issue(
                    "coverage_order",
                    seg_id,
                    spans.get(seg_id, (0.0, 0.0)),
                    "Two lines of the script talk over the same part of the video.",
                    fix="Narrate this part once.",
                    structural=True,
                )
            )
    prev: float | None = None
    for block in script.blocks:
        start = block.source_span[0]
        if prev is not None and start < prev:
            issues.append(
                _issue(
                    "coverage_order",
                    block.block_id,
                    block.source_span,
                    "This line is out of order with the video.",
                    fix="Put the lines in the order things happen on screen.",
                    structural=True,
                )
            )
        prev = start
    return _script("coverage_order", issues)


def nothing_invented(
    script: Script,
    words: list[Word],
    seg_contexts: list[SegContext],
    *,
    scenes: Sequence[Scene] | None = None,
) -> CheckResult:
    """Numbers, URLs and quotes must come from the source.

    With ``scenes`` the allowed vocabulary is the packet for the block's scenes: the speech that was
    kept (removed filler excluded), screen actions, headings, screen text and the scene label.
    """
    issues: list[Issue] = []
    contexts = {s.seg_id: s for s in seg_contexts}
    for block in script.blocks:
        if scenes is not None:
            transcript = ""
            screen = _vocabulary(scenes_in(scenes, block.seg_ids))
        else:
            transcript = _span_text(words, block.source_span)
            screen_parts: list[str] = []
            for seg_id in block.seg_ids:
                ctx = contexts.get(seg_id)
                if ctx is not None:
                    screen_parts.extend(ctx.screen_text)
            screen = "\n".join(screen_parts)
        invented = [
            token
            for token in _claims(block.text)
            if not _has_term(token, transcript) and not _has_term(token, screen)
        ]
        if invented:
            issues.append(
                _issue(
                    "nothing_invented",
                    block.block_id,
                    block.source_span,
                    f"The narration says {', '.join(invented)}, which is not said or shown here.",
                    evidence=(transcript or screen)[:200],
                    fix="Use only what is said or on screen in this part.",
                )
            )
    return _script("nothing_invented", issues)


def clean_only(script: Script, words: list[Word], voice: VoiceMode) -> CheckResult:
    if voice == "ai":
        return _script("clean_only", [])
    source = {token.casefold() for word in words for token in word.w.split()}
    issues: list[Issue] = []
    for block in script.blocks:
        missing = [token for token in block.text.split() if token.casefold() not in source]
        if missing:
            issues.append(
                _issue(
                    "clean_only",
                    block.block_id,
                    block.source_span,
                    f"With your own voice the script must be what you said; {', '.join(missing)} was not.",
                    evidence=_span_text(words, block.source_span)[:200],
                    fix="Use only the words spoken here.",
                )
            )
    return _script("clean_only", issues)


def fix_options_respected(state: AgentState, source: ProposalSource = "agent") -> CheckResult:
    """Check that agent decisions follow the run's allowed fixes; user edits are intentional overrides."""
    return _fix_options_check(
        state.transcript_ctx or TranscriptContext(steps=[], key_terms=[], drops=[]),
        state.edit_plan,
        state.pre.segments,
        state.fix_options,
        source,
        state.seg_contexts,
    )


def reasons_plain(state: AgentState) -> CheckResult:
    return _plain_reasons(state.transcript_ctx, state.edit_plan, state.spots)


def _plain_reasons(
    transcript: TranscriptContext | None, plan: EditPlan | None, spots: list[Spot] | None = None
) -> CheckResult:
    problem: str | None = None
    target: Agent = "transcript_context"
    if transcript is not None:
        copy = next(
            (
                text
                for text in [
                    *(step.title for step in transcript.steps),
                    *(drop.reason for drop in transcript.drops),
                ]
                if _contains_internal_copy(text)
            ),
            None,
        )
        problem = copy
    if problem is None and plan is not None:
        target = "video_editor"
        problem = next(
            (entry.reasoning for entry in plan.entries if _contains_internal_copy(entry.reasoning)), None
        )
    if problem is None and spots:
        target = "spot_writer"
        problem = next(
            (
                text
                for text in [
                    *(spot.question for spot in spots),
                    *(fix.label for spot in spots for fix in spot.fixes),
                ]
                if _contains_internal_copy(text)
            ),
            None,
        )
    issues = (
        []
        if problem is None
        else [_issue("reasons_plain", "", (0.0, 0.0), "Write reasons for the viewer, without ids.")]
    )
    return _result("reasons_plain", target, issues)


def _contains_internal_copy(text: str) -> bool:
    folded = text.casefold()
    return _INTERNAL_ID.search(text) is not None or any(name in folded for name in _CHECK_NAMES)


# Checks that steer the agent only. The user cannot edit the text they judge, so review never shows
# them and approve never blocks on them; the API swaps that text for plain copy instead (plain_copy).
# A user who cuts a must_keep span in review means it; only the agent is held to it.
AGENT_ONLY_CHECKS = frozenset({"reasons_plain", "cuts_spare_must_keep"})


def plain_copy(text: str, fallback: str) -> str:
    """Agent text for the viewer, or the fallback when it names an internal id or check."""
    return fallback if not text.strip() or _contains_internal_copy(text) else text


def _fix_options_check(
    transcript: TranscriptContext,
    plan: EditPlan | None,
    segments: list[Segment],
    options: FixOptions,
    source: ProposalSource,
    seg_contexts: Sequence[SegContext] = (),
) -> CheckResult:
    target: Agent = "script_writer"
    problems: list[str] = []
    if source == "agent":
        for drop in transcript.drops:
            if drop.kind == "filler" and not options.filler:
                problems.append("Filler removal is off for this run; keep filler words in the transcript.")
                break
            if drop.kind in ("false_start", "retake") and not options.retakes:
                problems.append(
                    "Retake removal is off for this run; keep restarts and retakes in the transcript."
                )
                break
        if not problems and plan is not None:
            target = "video_editor"
            by_id = {segment.seg_id: segment for segment in segments}
            contexts = {ctx.seg_id: ctx for ctx in seg_contexts}
            for entry in plan.entries:
                segment = by_id.get(entry.seg_id)
                if (
                    entry.action == "cut"
                    and segment is not None
                    and is_idle(segment, contexts.get(segment.seg_id))
                    and not options.pauses
                ):
                    problems.append("Removing long pauses is off for this run; keep idle segments.")
                    break
                if entry.action == "speed" and not options.slow_parts:
                    problems.append("Speed-ups are turned off for this run; use keep or cut.")
                    break
    elif plan is not None:
        target = "video_editor"
    return _result(
        FIX_OPTIONS_RESPECTED, target, [_issue(FIX_OPTIONS_RESPECTED, "", (0.0, 0.0), p) for p in problems]
    )


def edl_covers_script(
    script: Script,
    plan: EditPlan,
    voice: VoiceMode = "ai",
    seg_contexts: Sequence[SegContext] = (),
    *,
    segments: Sequence[Segment],
    drops: Sequence[Drop],
    clip_seconds: Mapping[str, float] | None = None,
) -> CheckResult:
    """Every block keeps picture the fitter can play.

    AI voice uses that fitted picture: speed reset to 1, a cuttable span trimmed, a shortfall held.
    It fails when a block has no picture, or a must-keep span would be cut. The original voice only
    needs some kept picture, because picture and sound are cut together.
    """
    if voice == "ai":
        return _fitted_cover(script, plan, seg_contexts, segments, drops, clip_seconds)
    issues: list[Issue] = []
    entries: dict[str, list[EDLEntry]] = {}
    for entry in plan.entries:
        entries.setdefault(entry.seg_id, []).append(entry)
    for block in script.blocks:
        edited = _edited(block, entries)
        if edited is None or edited <= 0:
            issues.append(
                _issue(
                    "edl_covers_script",
                    block.block_id,
                    block.source_span,
                    "This line has no picture left under it.",
                    fix="Fit the source span or speed to the narration. Stay within the scene.",
                    structural=True,
                )
            )
    return _result("edl_covers_script", "video_editor", issues)


def _fitted_cover(
    script: Script,
    plan: EditPlan,
    seg_contexts: Sequence[SegContext],
    segments: Sequence[Segment],
    drops: Sequence[Drop],
    clip_seconds: Mapping[str, float] | None = None,
) -> CheckResult:
    # Imported here: timeline already imports MAX_SPEED from this module.
    from app.runs.timeline import narrated_units

    clips = {block.block_id: block.est_dur for block in script.blocks} | dict(clip_seconds or {})
    units = narrated_units(plan.entries, seg_contexts, clips, 0, bounds=segment_bounds(segments), drops=drops)
    by_block: dict[str, list[Span]] = {}
    for unit in units:
        if unit.block_id is None:
            continue
        by_block.setdefault(unit.block_id, []).extend(piece.src for piece in unit.pieces)
    contexts = {ctx.seg_id: ctx for ctx in seg_contexts}
    issues: list[Issue] = []
    for block in script.blocks:
        spans = by_block.get(block.block_id, [])
        if not spans or sum(end - start for start, end in spans) <= 0:
            issues.append(
                _issue(
                    "edl_covers_script",
                    block.block_id,
                    block.source_span,
                    "This line has no picture left under it.",
                    fix="Fit the source span or speed to the narration. Stay within the scene.",
                    structural=True,
                )
            )
            continue
        missed = _uncovered_must_keep(block, spans, contexts)
        if missed is not None:
            issues.append(
                _issue(
                    "edl_covers_script",
                    block.block_id,
                    missed,
                    "This picture drops a moment that must stay.",
                    fix="Keep this moment.",
                )
            )
    return _result("edl_covers_script", "video_editor", issues)


def _uncovered_must_keep(
    block: ScriptBlock, spans: Sequence[Span], contexts: dict[str, SegContext]
) -> Span | None:
    for seg_id in block.seg_ids:
        ctx = contexts.get(seg_id)
        if ctx is None:
            continue
        for must in ctx.must_keep:
            if not _spans_cover(spans, must):
                return must
    return None


def _spans_cover(spans: Sequence[Span], needed: Span) -> bool:
    cursor, end = needed
    for start, stop in sorted(spans):
        if stop <= cursor + 1e-6:
            continue
        if start > cursor + 1e-6:
            return False
        cursor = stop
        if cursor >= end - 1e-6:
            return True
    return cursor >= end - 1e-6


def cuts_spare_must_keep(plan: EditPlan, seg_contexts: list[SegContext]) -> CheckResult:
    """A cut entry never covers a span the screen analyst (or the user) marked must_keep."""
    keep = {ctx.seg_id: ctx.must_keep for ctx in seg_contexts}
    issues: list[Issue] = []
    for entry in plan.entries:
        if entry.action != "cut":
            continue
        start, end = entry.src
        hit = [span for span in keep.get(entry.seg_id, []) if span[0] < end and span[1] > start]
        if hit:
            issues.append(
                _issue(
                    "cuts_spare_must_keep",
                    entry.seg_id,
                    hit[0],
                    "This cut removes a moment that must stay in the video.",
                    fix="Keep this moment.",
                )
            )
    return _result("cuts_spare_must_keep", "video_editor", issues)


def hold_bounded(
    script: Script,
    plan: EditPlan,
    seg_contexts: Sequence[SegContext],
    segments: Sequence[Segment],
    voice: VoiceMode,
    voice_wps: float,
    *,
    drops: Sequence[Drop],
    scenes: Sequence[Scene] | None = None,
    clip_seconds: Mapping[str, float] | None = None,
) -> list[CheckResult]:
    """AI narration must not freeze the picture longer than MAX_HOLD_S once the render fits it.

    Each hold goes to the step that can fix it: the video editor when the plan cut enough of the
    block's own picture to cover the gap, the script writer otherwise. One result per target, so a
    result never carries mixed targets; none at all when nothing holds too long. The original voice
    plays its own picture and never holds.
    """
    if voice != "ai":
        return []
    from app.runs.holds import MAX_HOLD_S, long_holds  # holds -> timeline -> checks

    clips, units = _narration(script, plan, seg_contexts, clip_seconds, segments, drops)
    blocks = {block.block_id: block for block in script.blocks}
    by_target: dict[Agent, list[Issue]] = {}
    for hold in long_holds(units, plan.entries, seg_contexts, segments):
        block = blocks.get(hold.block_id)
        covered = [] if scenes is None else scenes_in(scenes, hold.seg_ids)
        clip = clips.get(hold.block_id, 0.0)
        excess = hold.hold_s - MAX_HOLD_S
        target: Agent
        if hold.spare_s >= excess - 1e-9:
            target = "video_editor"
            name = _scene_name(covered[0]) if covered else "next"
            fix = (
                f"Keep about {_s(min(hold.spare_s, hold.hold_s))} s more of "
                f"{'this scene' if name == 'next' else name}."
            )
        else:
            target = "script_writer"
            measured = clip_seconds is not None and hold.block_id in clip_seconds
            words = math.ceil(excess * voice_wps - 1e-9) or 1
            fix = (
                f"{'Measured' if measured else 'About'} {_s(clip)} s for "
                f"{_s(max(0.0, clip - hold.hold_s))} s of picture; cut about {words} words."
            )
        by_target.setdefault(target, []).append(
            _issue(
                HOLD_BOUNDED,
                hold.block_id,
                block.source_span if block is not None else (0.0, 0.0),
                f"The picture freezes for {_s(hold.hold_s)} s while the narration finishes.",
                evidence=_evidence(covered),
                fix=fix,
            )
        )
    return [_result(HOLD_BOUNDED, target, issues) for target, issues in by_target.items()]


def plays(
    script: Script,
    plan: EditPlan,
    seg_contexts: Sequence[SegContext],
    scenes: Sequence[Scene],
    clip_seconds: Mapping[str, float] | None = None,
    *,
    segments: Sequence[Segment],
    drops: Sequence[Drop],
) -> list[dict[str, object]]:
    """What will play, one row per narrated unit: the line, its clip, its picture and its hold."""
    clips, units = _narration(script, plan, seg_contexts, clip_seconds, segments, drops)
    lines = {block.block_id: block.text for block in script.blocks}
    rows: list[dict[str, object]] = []
    for unit in units:
        if unit.audio != "clip" or unit.block_id is None:
            continue
        hold = sum(piece.freeze_s for piece in unit.pieces)
        seg_ids = [e.seg_id for e in plan.entries if e.block_id == unit.block_id and e.action != "cut"]
        covered = scenes_in(scenes, seg_ids)
        name = _scene_name(covered[0]).strip("“”") if covered else ""
        rows.append(
            {
                "block_id": unit.block_id,
                "scene": "" if name == "next" else name,
                "line": lines.get(unit.block_id, ""),
                "clip_s": round(clips.get(unit.block_id, 0.0), 2),
                "picture_s": round(unit.seconds - hold, 2),
                "hold_s": round(hold, 2),
            }
        )
    return rows


def _narration(
    script: Script,
    plan: EditPlan,
    seg_contexts: Sequence[SegContext],
    clip_seconds: Mapping[str, float] | None,
    segments: Sequence[Segment],
    drops: Sequence[Drop],
) -> tuple[dict[str, float], list["Unit"]]:
    """The AI-voice units as plan_render builds them: measured clips, the estimate for the rest."""
    from app.runs.timeline import narrated_units  # timeline imports checks

    clips = {block.block_id: block.est_dur for block in script.blocks} | dict(clip_seconds or {})
    # No frame grid here: the checks judge the plan's seconds, the renderer snaps them.
    units = narrated_units(
        plan.entries, seg_contexts, clips, 0.0, bounds=segment_bounds(segments), drops=drops
    )
    return clips, units


def segment_bounds(segments: Sequence[Segment]) -> dict[str, Span]:
    """Each segment's source span by id: how far the fitter may extend a block's picture."""
    return {seg.seg_id: (seg.start, seg.end) for seg in segments}


def matching_clips(
    spoken: Script, candidate: Script, clips: Mapping[str, float] | None
) -> dict[str, float] | None:
    """Keep a measured length only while the line text is still the text that was spoken."""
    if not clips:
        return None
    text = {block.block_id: block.text for block in spoken.blocks}
    kept = {
        block.block_id: clips[block.block_id]
        for block in candidate.blocks
        if block.block_id in clips and text.get(block.block_id) == block.text
    }
    return kept or None


def recheck(
    script: Script,
    plan: EditPlan,
    seg_contexts: list[SegContext],
    transcript: TranscriptContext,
    words: list[Word],
    segments: list[Segment],
    duration_s: float | None,
    voice: VoiceMode,
    voice_wps: float,
    fix_options: FixOptions | None = None,
    source: ProposalSource = "agent",
    *,
    for_review: bool = False,
    scenes: Sequence[Scene] | None = None,
    clip_seconds: Mapping[str, float] | None = None,
) -> list[CheckResult]:
    """Recompute every check from the current proposal. Stale script checks are not kept.

    ``for_review`` leaves out AGENT_ONLY_CHECKS: in review they would block a run the user cannot fix.
    ``scenes`` is the scene packet; it is rebuilt from the other inputs when not given.
    """
    if scenes is None:
        scenes = scene_packet(
            words,
            segments,
            seg_contexts,
            transcript,
            pauses=True if fix_options is None else fix_options.pauses,
        )
    references = script_references(script, segments, seg_contexts)
    if not references.passed:
        return [references]
    script = estimate_script(script, voice_wps)
    results = [
        length_fit(script, voice_wps, voice=voice, scenes=scenes, clip_seconds=clip_seconds),
        one_scene_per_block(script, scenes, voice=voice),
        no_repetition(script, voice),
        key_terms_kept(script, transcript.key_terms, words, scenes=scenes),
        coverage_order(script, segments, seg_contexts),
        nothing_invented(script, words, seg_contexts, scenes=scenes),
        clean_only(script, words, voice),
        edl_valid(plan, seg_contexts, duration_s, segments),
        edl_covers_script(
            script,
            plan,
            voice,
            seg_contexts,
            segments=segments,
            drops=transcript.drops,
            clip_seconds=clip_seconds,
        ),
        cuts_spare_must_keep(plan, seg_contexts),
        *hold_bounded(
            script,
            plan,
            seg_contexts,
            segments,
            voice,
            voice_wps,
            drops=transcript.drops,
            scenes=scenes,
            clip_seconds=clip_seconds,
        ),
        _fix_options_check(transcript, plan, segments, fix_options or FixOptions(), source, seg_contexts),
        _plain_reasons(transcript, plan),
    ]
    return [r for r in results if r.name not in AGENT_ONLY_CHECKS] if for_review else results


def scene_packet(
    words: list[Word],
    segments: list[Segment],
    seg_contexts: list[SegContext],
    transcript: TranscriptContext | None,
    intent: str | None = None,
    summary: str | None = None,
    *,
    pauses: bool = True,
) -> ScenePacket:
    """The packet from the parts a stored proposal keeps (build_packet reads only words and segments).

    ``intent`` and ``summary`` thread through to build_packet so a packet built here is the same shape
    as the graph's; no check reads them (they are judgement, not mechanical rules).
    """
    pre = PreprocessResult.model_construct(words=words, segments=segments)
    return build_packet(pre, seg_contexts, transcript, intent, summary, pauses=pauses)


def _band(block: ScriptBlock, scenes: Sequence[Scene] | None) -> tuple[float, float]:
    covered = [] if scenes is None else scenes_in(scenes, block.seg_ids)
    if not covered:
        return block.target_min, block.target_max
    low = sum(scene.limits.narration[0] for scene in covered)
    high = sum(scene.limits.narration[1] for scene in covered)
    return round(low, 3), round(high, 3)


def _repeated(text: str) -> str | None:
    tokens = [token.casefold() for token in _WORD.findall(text)]
    grams = Counter(tuple(tokens[i : i + _PHRASE_WORDS]) for i in range(len(tokens) - _PHRASE_WORDS + 1))
    phrase = next((gram for gram, count in grams.items() if count > 1), None)
    if phrase is not None:
        return " ".join(phrase)
    sentences = Counter(
        " ".join(token.casefold() for token in _WORD.findall(part)) for part in _SENTENCE_END.split(text)
    )
    return next((sentence for sentence, count in sentences.items() if sentence and count > 1), None)


def _vocabulary(scenes: Sequence[Scene]) -> str:
    parts: list[str] = []
    for scene in scenes:
        if scene.speech is not None:
            parts.append(scene.speech.text)
        screen = scene.screen
        parts.extend([screen.label, *screen.actions, *screen.headings, *screen.screen_text])
    return "\n".join(parts)


def _script(name: str, issues: list[Issue]) -> CheckResult:
    return _result(name, "script_writer", issues)


def _result(name: str, target: Agent, issues: list[Issue]) -> CheckResult:
    """The check's verdict; ``message`` is derived from its issues for older readers."""
    return CheckResult(
        name=name,
        passed=not issues,
        target=target,
        message="; ".join(
            f"{issue.where}: {issue.problem}" if issue.where else issue.problem for issue in issues
        ),
        ref_id=next((issue.where for issue in issues if issue.where), None),
        issues=issues,
    )


def issue_id(source: str, name: str, where: str, n: int | str = 0) -> str:
    """Stable id for an issue: the same problem at the same place keeps its id across rechecks."""
    return hashlib.sha256(f"{source}:{name}:{where}:{n}".encode()).hexdigest()[:16]


def _issue(
    name: str,
    where: str,
    span: Span,
    problem: str,
    *,
    evidence: str = "",
    fix: str = "",
    structural: bool = False,
) -> Issue:
    return Issue(
        issue_id=issue_id("check", name, where, problem),
        where=where,
        span=(round(span[0], 3), round(span[1], 3)),
        problem=problem,
        evidence=evidence,
        fix=fix,
        source="check",
        check=name,
        structural=structural,
    )


def _s(seconds: float) -> str:
    """One decimal, no trailing .0: 13.090000000000002 -> 13.1, 6.0 -> 6."""
    text = f"{seconds:.1f}"
    return text.removesuffix(".0")


def _evidence(scenes: Sequence[Scene]) -> str:
    """What the packet says about these scenes, for the writer and the review card."""
    parts: list[str] = []
    for scene in scenes:
        screen = scene.screen
        bits = [screen.label, *screen.headings[:4], *screen.actions[:4]]
        if scene.speech is not None and scene.speech.text:
            bits.append(f'said: "{scene.speech.text[:120]}"')
        parts.append("; ".join(bit for bit in bits if bit))
    return " | ".join(part for part in parts if part)[:400]


def _span_text(words: list[Word], span: tuple[float, float]) -> str:
    start, end = span
    return " ".join(word.w for word in words if start <= word.start < end)


def _has_term(term: str, text: str) -> bool:
    """A number, URL, or quote matches as its own token. ``C++`` matches ``C++``; ``20`` is not ``2026``."""
    if _NUMBER.fullmatch(term):
        return term.casefold() in {number.casefold() for number in _NUMBER.findall(text)}
    if _URL.fullmatch(term):
        return term.casefold() in {url.casefold() for url in _URL.findall(text)}
    return re.search(rf"(?<![\w]){re.escape(term)}(?![\w])", text, re.IGNORECASE) is not None


def _claims(text: str) -> list[str]:
    return [*_NUMBER.findall(text), *_URL.findall(text), *_QUOTE.findall(text)]


def _edited(
    block: ScriptBlock, entries: dict[str, list[EDLEntry]], *, require_block: bool = False
) -> float | None:
    total = 0.0
    for seg_id in dict.fromkeys(block.seg_ids):
        for entry in entries.get(seg_id, []):
            if entry.action == "cut" or (require_block and entry.block_id != block.block_id):
                continue
            if entry.speed <= 0:
                return None
            start, end = entry.src
            total += (end - start) / entry.speed + entry.freeze_s
    return total
