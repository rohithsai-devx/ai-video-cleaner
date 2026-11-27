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
    IssueItem,
    PreprocessResult,
    Script,
    ScriptBlock,
    SegContext,
    Segment,
    Span,
    TranscriptContext,
    Word,
)
from app.runs.packet import Scene, ScenePacket, build_packet, is_idle, scenes_in
from app.shared.config import get_settings

if TYPE_CHECKING:
    from app.contracts.pipeline import Line
    from app.runs.timeline import Unit

EDL_VALID = "edl_valid"
# Advisory pseudo check carrying the reviewer's open issues onto the proposal; never blocks approval.
REVIEWER_CHECK = "reviewer"
NO_REPETITION = "no_repetition"
FIX_OPTIONS_RESPECTED = "fix_options_respected"
HOLD_BOUNDED = "hold_bounded"
DEAD_AIR = "dead_air"
DEAD_AIR_S = 5.0  # the longest silence the AI voice may leave (the eval's dead_air gate)
# Timing hints aim this far inside a limit, not exactly at it (a line cut to the limit came back
# just over it, turn after turn).
TIMING_MARGIN_S = 1.0
# Agent-only, script stage: a line no picture of its scenes could carry (too long or too short).
SCRIPT_TIMING = "script_timing"
LINE_ON_TIME = "line_on_time"
CONTENT_KEPT = "content_kept"
# Findings that never block approve, a Fix with AI or a spot fix: evidence for the writer, not limits.
# length_fit and reasons_plain no longer run (one_scene_per_block only with anchored narration off);
# their names stay so old stored rows do not block.
SOFT_CHECKS = frozenset(
    {
        "key_terms_kept",
        "one_scene_per_block",
        "coverage_complete",
        "length_fit",
        "reasons_plain",
        CONTENT_KEPT,
    }
)
MAX_SPEED = 2.0
MIN_DUR = 0.3
# Assumed speaking rate (words/s) until a measured rate per voice is stored.
VOICE_WPS = 2.0
MIN_LINE_S = 2.5  # 5 words at VOICE_WPS: the shortest stretch that can carry one spoken line
# A thousands-grouped number ("2,200") is one token; _numbers drops the commas. Currency signs are
# never part of a match, so "$2,200" and "2,200" compare equal.
_NUMBER = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")
_URL = re.compile(r"https?://\S+|www\.\S+")
_QUOTE = re.compile(r'"([^"]+)"')
_WORD = re.compile(r"[\w']+")
_SENTENCE_END = re.compile(r"[.!?]+")
_PHRASE_WORDS = 5
_PLAIN_TERM = re.compile(r"[\w' -]+")  # words only: a stem match never stands in for "C++"
KEY_TERMS_KEPT = "key_terms_kept"
KEY_TERMS_FOR_WRITER = 5  # missing key terms that ride along on a writer redo
_INTERNAL_ID = re.compile(r"\b(?:seg|block|step|frame)_\w+\b", re.IGNORECASE)
_CHECK_NAMES = (
    "script_references",
    "length_fit",
    "one_scene_per_block",
    NO_REPETITION,
    "key_terms_kept",
    "coverage_order",
    "coverage_complete",
    DEAD_AIR,
    SCRIPT_TIMING,
    "nothing_invented",
    "clean_only",
    EDL_VALID,
    "edl_covers_script",
    "cuts_spare_must_keep",
    HOLD_BOUNDED,
    LINE_ON_TIME,
    CONTENT_KEPT,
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


def one_scene_per_block(
    script: Script, scenes: Sequence[Scene] | None, *, voice: VoiceMode = "ai"
) -> CheckResult:
    """AI narration speaks one scene per line, so the picture can follow the voice scene by scene.

    A scene may join a neighbour only when it is idle or too short to carry a line (narration limit
    below MIN_LINE_S). The original voice is the speaker's own grouping, so it is skipped. Runs only
    with anchored narration off: anchored lines start on their own moments instead (spec B3).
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
    """AI narration never repeats a 5-word phrase or a sentence inside a block, or a 5-word phrase of
    an earlier block (padding to fit time). A repeat across blocks is placed on the later block."""
    issues: list[Issue] = []
    if voice == "original":
        return _script(NO_REPETITION, issues)
    said: set[tuple[str, ...]] = set()
    for block in script.blocks:
        grams = _grams(block.text)
        repeated = _repeated(block.text) or next((" ".join(g) for g in grams if g in said), None)
        said.update(grams)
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


KEY_TERMS_WHERE = "script"  # the grouped key-term card is about the whole script, item by item


def key_terms_kept(
    script: Script,
    key_terms: list[str],
    words: list[Word],
    *,
    scenes: Sequence[Scene] | None = None,
) -> CheckResult:
    """Soft: the key terms the speaker said that the whole script never says, in any word form.

    Coverage is over the script, not per block: a term said in one part and narrated in another is
    kept. Only speech counts (screen text is the analyst's, and the transcript analyst already chose
    which spoken terms matter). One grouped issue, one item per block where its terms were first said.
    """
    narration = "\n".join(block.text for block in script.blocks)
    items: list[IssueItem] = []
    evidence: list[str] = []
    asked: set[tuple[str, ...]] = set()
    for block in script.blocks:
        if scenes is not None:
            spoken = "\n".join(
                scene.speech.text for scene in scenes_in(scenes, block.seg_ids) if scene.speech is not None
            )
        else:
            spoken = _span_text(words, block.source_span)
        missing: list[str] = []
        for term in key_terms:
            key = tuple(_stems(term)) or (term.casefold(),)
            if key in asked or not _said(term, spoken) or _said(term, narration):
                continue
            asked.add(key)
            missing.append(term)
        if missing:
            span = (round(block.source_span[0], 3), round(block.source_span[1], 3))
            items.append(IssueItem(where=block.block_id, span=span, detail=", ".join(missing)))
            evidence.append(spoken[:200])
    if not items:
        return _script("key_terms_kept", [])
    if len(items) == 1:
        problem = f"The narration never says {items[0].detail}, which the speaker said here."
    else:
        problem = f"The narration never says terms the speaker said, in {len(items)} parts."
    issue = _issue(
        "key_terms_kept",
        KEY_TERMS_WHERE,
        (items[0].span[0], items[-1].span[1]),
        problem,
        evidence="\n".join(evidence)[:400],
        fix="Say these terms where they come up.",
    )
    issue = issue.model_copy(
        update={
            # Keyed by the blocks it lists: a dismissal does not hide new drops elsewhere.
            "issue_id": issue_id(
                "check", "key_terms_kept", KEY_TERMS_WHERE, ",".join(item.where for item in items)
            ),
            "items": items,
        }
    )
    return _script("key_terms_kept", [issue])


def key_terms_for_writer(issue: Issue, limit: int = KEY_TERMS_FOR_WRITER) -> Issue:
    """The grouped key-term issue cut to its first ``limit`` terms, so it rides along on a redo
    without crowding out the feedback that triggered it."""
    items: list[IssueItem] = []
    left = limit
    for item in issue.items:
        terms = item.detail.split(", ")[:left]
        if not terms:
            break
        items.append(item.model_copy(update={"detail": ", ".join(terms)}))
        left -= len(terms)
    return issue.model_copy(update={"items": items})


def _said(term: str, text: str) -> bool:
    """``_has_term``, or the same words in another form ("formatting" says "format")."""
    if _has_term(term, text):
        return True
    if _NUMBER.fullmatch(term) or _URL.fullmatch(term) or not _PLAIN_TERM.fullmatch(term):
        return False
    wanted = _stems(term)
    said = _stems(text)
    n = len(wanted)
    return n > 0 and any(said[i : i + n] == wanted for i in range(len(said) - n + 1))


def _stems(text: str) -> list[str]:
    return [_stem(token) for token in _WORD.findall(text)]


def _stem(token: str) -> str:
    """A light, rule-based word stem: enough that plural, -ing and -ed forms of one word compare equal."""
    word = token.casefold().removesuffix("'s")
    for suffix, replacement in (("ies", "y"), ("ing", ""), ("ed", ""), ("es", ""), ("s", ""), ("e", "")):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            word = word[: len(word) - len(suffix)] + replacement
            break
    if len(word) > 3 and word[-1] == word[-2] and word[-1] not in "aeiou":
        word = word[:-1]  # formatt(ing) -> format
    return word


def coverage_order(
    script: Script, segments: list[Segment], seg_contexts: Sequence[SegContext] | None = None
) -> CheckResult:
    """No segment is narrated twice, and the lines run in source order (hard)."""
    issues: list[Issue] = []
    spans = {seg.seg_id: (seg.start, seg.end) for seg in segments}
    used = Counter(seg_id for block in script.blocks for seg_id in set(block.seg_ids))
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


def coverage_complete(
    script: Script, segments: list[Segment], seg_contexts: Sequence[SegContext] | None = None
) -> CheckResult:
    """Every non-idle segment has a line (soft). Without ``seg_contexts`` the pixel flag decides idle
    (packet.is_idle with no context)."""
    contexts = {ctx.seg_id: ctx for ctx in seg_contexts or []}
    used = {seg_id for block in script.blocks for seg_id in block.seg_ids}
    issues = [
        _issue(
            "coverage_complete",
            seg.seg_id,
            (seg.start, seg.end),
            "This part of the video has no narration.",
            fix="Give this part a line in the script.",
            structural=True,
        )
        for seg in segments
        if not is_idle(seg, contexts.get(seg.seg_id)) and seg.seg_id not in used
    ]
    return _script("coverage_complete", issues)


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


def _contains_internal_copy(text: str) -> bool:
    folded = text.casefold()
    return _INTERNAL_ID.search(text) is not None or any(name in folded for name in _CHECK_NAMES)


# Checks that steer the agent only. The user cannot edit the text they judge, so review never shows
# them and approve never blocks on them; the API swaps that text for plain copy instead (plain_copy).
# A user who cuts a must_keep span in review means it; only the agent is held to it.
# dead_air is the same: a user who deletes lines in review means the quiet. reasons_plain no longer
# runs; it stays here so old stored rows stay hidden.
AGENT_ONLY_CHECKS = frozenset({"reasons_plain", "cuts_spare_must_keep", DEAD_AIR, SCRIPT_TIMING})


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
    _, units = _narration(script, plan, seg_contexts, clip_seconds, segments, drops)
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
    # A line's own hold is line_on_time's to report (with a per-line budget), not this check's.
    block_units = [unit for unit in units if unit.line is None]
    for hold in long_holds(block_units, plan.entries, seg_contexts, segments):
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
            rate = _rate(block, clip if measured else None, voice_wps)
            words = math.ceil((excess + TIMING_MARGIN_S) * rate - 1e-9) or 1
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


def dead_air(
    script: Script,
    plan: EditPlan,
    seg_contexts: Sequence[SegContext],
    segments: Sequence[Segment],
    voice: VoiceMode,
    voice_wps: float,
    *,
    drops: Sequence[Drop],
    pauses: bool,
    scenes: Sequence[Scene] | None = None,
    clip_seconds: Mapping[str, float] | None = None,
) -> CheckResult:
    """AI narration never leaves more than DEAD_AIR_S of silence: picture beyond its clip plus
    unnarrated picture, joined across units (the eval gate's longest-silence measure). An idle
    segment kept because pauses must stay is the user's choice and breaks the run instead."""
    issues: list[Issue] = []
    if voice != "ai":
        return _script(DEAD_AIR, issues)
    clips, units = _narration(script, plan, seg_contexts, clip_seconds, segments, drops)
    contexts = {ctx.seg_id: ctx for ctx in seg_contexts}
    kept_idle = [] if pauses else [(s.start, s.end) for s in segments if is_idle(s, contexts.get(s.seg_id))]
    blocks = {block.block_id: block for block in script.blocks}
    flagged: set[str] = set()
    # The silence so far, the block whose line it follows, and the unnarrated segments inside it.
    run, tail, after, quiet = 0.0, 0.0, None, []
    for index, unit in enumerate([*units, None]):
        if unit is None or unit.audio == "clip" or _within(unit, kept_idle):
            next_block = next((u.block_id for u in units[index:] if u.audio == "clip"), None)
            owner = after or next_block
            if run > DEAD_AIR_S + 1e-9 and owner is not None and owner not in flagged:
                flagged.add(owner)
                block = blocks.get(owner)
                words = math.ceil((run - DEAD_AIR_S + TIMING_MARGIN_S) * voice_wps - 1e-9) or 1
                unsaid = [] if scenes is None else scenes_in(scenes, list(dict.fromkeys(quiet)))
                if run - tail > tail and quiet:
                    # Mostly picture no line covers: a longer line elsewhere would only freeze its own
                    # picture, so the fix is a line for that part (or the editor cutting it).
                    name = ", ".join(_scene_name(scene) for scene in unsaid) or "the part after this line"
                    fix = f"Nothing is said over {name}; give it its own line of about {words} words."
                    covered = unsaid
                else:
                    fix = f"Say more about what happens on screen here: about {words} more words."
                    covered = [] if scenes is None or block is None else scenes_in(scenes, block.seg_ids)
                issues.append(
                    _issue(
                        DEAD_AIR,
                        owner,
                        block.source_span if block is not None else (0.0, 0.0),
                        f"The voice goes quiet for {_s(run)} s here.",
                        evidence=_evidence(covered),
                        fix=fix,
                    )
                )
            run, tail, after, quiet = 0.0, 0.0, None, []
            if unit is not None and unit.audio == "clip":
                spoken = unit.audio_offset + clips.get(unit.audio_key or "", 0.0)
                tail = run = max(0.0, unit.seconds - spoken)
                after = unit.block_id
            continue
        run += unit.seconds
        quiet.extend(_segments_under(unit, segments))
    return _script(DEAD_AIR, issues)


def script_timing(
    script: Script,
    segments: Sequence[Segment],
    seg_contexts: Sequence[SegContext],
    voice: VoiceMode,
    voice_wps: float,
    *,
    drops: Sequence[Drop],
    clip_seconds: Mapping[str, float] | None = None,
) -> CheckResult:
    """Agent only, script stage (before any plan): a line that no edit of its scenes could carry.

    Conservative so it never contradicts the plan-stage checks: it fires only when a block's clip
    outlasts the most picture its scenes can give (all of it, slowed to the fitter's limit) by more
    than MAX_HOLD_S, or falls short of the least picture they must keep (the scenes with a must_keep
    moment, after allowed trims, at the fastest allowed speed) by more than DEAD_AIR_S. The fix
    names seconds and words at the block's measured voice rate, aiming TIMING_MARGIN_S inside the
    limit.
    """
    issues: list[Issue] = []
    if voice != "ai" or voice_wps <= 0:
        return _script(SCRIPT_TIMING, issues)
    from app.runs.holds import MAX_HOLD_S  # holds -> timeline -> checks

    bounds = segment_bounds(segments)
    contexts = {ctx.seg_id: ctx for ctx in seg_contexts}
    for block in script.blocks:
        if not block.text.strip():
            continue
        measured = clip_seconds.get(block.block_id) if clip_seconds else None
        clip = measured if measured is not None else len(block.text.split()) / voice_wps
        picture = [
            EDLEntry(seg_id=seg_id, src=bounds[seg_id], action="keep", block_id=block.block_id, reasoning="")
            for seg_id in dict.fromkeys(block.seg_ids)
            if seg_id in bounds
        ]
        if not picture or clip <= 0:
            continue
        most = _picture_range(picture, seg_contexts, bounds=bounds, drops=drops)[1]
        # The editor may leave out any scene with no must_keep moment, so only those count as kept.
        kept = [e for e in picture if (ctx := contexts.get(e.seg_id)) is not None and ctx.must_keep]
        least = _picture_range(kept, seg_contexts, bounds=bounds, drops=drops)[0] if kept else 0.0
        rate = _rate(block, measured, voice_wps)
        said = f"{'Measured' if measured is not None else 'About'} {_s(clip)} s"
        if clip > most + MAX_HOLD_S + 1e-9:
            over = clip - most
            words = math.ceil((over - MAX_HOLD_S + TIMING_MARGIN_S) * rate - 1e-9) or 1
            problem = f"This line is {_s(over)} s longer than any picture its scenes can show."
            fix = (
                f"{said} of narration; its scenes give at most {_s(most)} s of picture even slowed, "
                f"so the picture would freeze about {_s(over)} s. Cut about {words} words."
            )
        elif clip < least - DEAD_AIR_S - 1e-9:
            under = least - clip
            words = math.ceil((under - DEAD_AIR_S + TIMING_MARGIN_S) * rate - 1e-9) or 1
            problem = f"This line is {_s(under)} s shorter than the picture its scenes must keep."
            fix = (
                f"{said} of narration; its scenes keep at least {_s(least)} s of picture, so the "
                f"voice would go quiet about {_s(under)} s. Add about {words} words about what "
                "happens on screen."
            )
        else:
            continue
        issues.append(_issue(SCRIPT_TIMING, block.block_id, block.source_span, problem, fix=fix))
    return _script(SCRIPT_TIMING, issues)


def _rate(block: ScriptBlock | None, measured: float | None, voice_wps: float) -> float:
    """Words per second of this block's own clip when it was measured, else the voice's rate."""
    words = 0 if block is None else len(block.text.split())
    if measured is not None and measured > 0 and words:
        return words / measured
    return voice_wps


def _picture_range(
    entries: Sequence[EDLEntry],
    contexts: Sequence[SegContext],
    *,
    bounds: Mapping[str, Span],
    drops: Sequence[Drop],
) -> tuple[float, float]:
    """LANE-A STUB: replace at merge with ``app.runs.timeline.picture_range`` (Lane R, spec R1),
    which has this signature and meaning.

    Seconds of picture a block's kept ``entries`` can play: (least, most). Least is after every
    allowed trim (a cuttable span down to its ``min_dur`` and its must_keep moments, from either
    end) at the fastest allowed speed; most is each span grown into unclaimed source of its own
    non-idle segment, slowed to MIN_SPEED.
    """
    from app.runs.packet import context_idle
    from app.runs.timeline import MIN_SPEED  # timeline imports this module

    by_seg = {ctx.seg_id: ctx for ctx in contexts}
    claimed = [entry.src for entry in entries] + [drop.span for drop in drops]
    least = most = 0.0
    for entry in entries:
        if entry.action == "cut":
            continue
        start, end = entry.src
        span = end - start
        ctx = by_seg.get(entry.seg_id)
        keep, speed = span, 1.0
        if ctx is not None:
            if ctx.cuttable:
                musts = [(max(a, start), min(b, end)) for a, b in ctx.must_keep if a < end and b > start]
                held = max(b for _, b in musts) - min(a for a, _ in musts) if musts else 0.0
                keep = min(span, max(ctx.min_dur, held))
            speed = max(1.0, min(ctx.max_speed, MAX_SPEED))
        least += keep / speed
        bound = bounds.get(entry.seg_id)
        if ctx is not None and bound is not None and not context_idle(ctx):
            others = [other for other in claimed if other != entry.src]
            end = min([bound[1]] + [a for a, _ in others if a >= end - 1e-9])
            start = max([bound[0]] + [b for _, b in others if b <= start + 1e-9])
        most += max(end - start, span) / MIN_SPEED
    return least, most


def _segments_under(unit: "Unit", segments: Sequence[Segment]) -> list[str]:
    return [
        seg.seg_id
        for piece in unit.pieces
        for seg in segments
        if piece.src[0] < seg.end - 1e-6 and piece.src[1] > seg.start + 1e-6
    ]


def _within(unit: "Unit", spans: Sequence[Span]) -> bool:
    return bool(spans) and all(
        any(start - 1e-6 <= piece.src[0] and piece.src[1] <= end + 1e-6 for start, end in spans)
        for piece in unit.pieces
    )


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
    blocks = {block.block_id: block for block in script.blocks}
    rows: list[dict[str, object]] = []
    for unit in units:
        if unit.audio != "clip" or unit.block_id is None:
            continue
        block = blocks.get(unit.block_id)
        text = "" if block is None else block.text
        if block is not None and unit.line is not None and unit.line < len(block.lines):
            text = block.lines[unit.line].text
        hold = sum(piece.freeze_s for piece in unit.pieces)
        seg_ids = [e.seg_id for e in plan.entries if e.block_id == unit.block_id and e.action != "cut"]
        covered = scenes_in(scenes, seg_ids)
        name = _scene_name(covered[0]).strip("“”") if covered else ""
        rows.append(
            {
                "block_id": unit.block_id,
                "scene": "" if name == "next" else name,
                "line": text,
                "clip_s": round(clips.get(unit.audio_key or "", 0.0), 2),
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
    from app.runs.timeline import narrate  # timeline imports checks

    # No frame grid here: the checks judge the plan's seconds, the renderer snaps them.
    return narrate(
        script, plan.entries, seg_contexts, clip_seconds, 0.0, bounds=segment_bounds(segments), drops=drops
    )


def line_on_time(
    script: Script,
    plan: EditPlan,
    seg_contexts: Sequence[SegContext],
    segments: Sequence[Segment],
    voice: VoiceMode,
    voice_wps: float,
    *,
    drops: Sequence[Drop],
    clip_seconds: Mapping[str, float] | None = None,
) -> CheckResult:
    """Anchored AI narration: every line starts within a second after its moment, and no line's
    stretch holds its frame past MAX_HOLD_S. A failure tells the writer how short the line must be."""
    issues: list[Issue] = []
    if voice != "ai":
        return _script(LINE_ON_TIME, issues)
    from app.runs import anchoring  # anchoring imports timeline, which imports this module
    from app.runs.timeline import clip_estimates, voiced_lines

    voiced = voiced_lines(script, plan.entries)
    clips = clip_estimates(script, voiced, voice_wps) | dict(clip_seconds or {})
    blocks = {block.block_id: block for block in script.blocks}
    for block_id, lines in voiced.items():
        group = [e for e in plan.entries if e.block_id == block_id and e.action != "cut"]
        seconds = [clips.get(anchoring.line_key(block_id, k), 0.0) for k in range(len(lines))]
        try:
            placed = anchoring.place_block(
                lines,
                seconds,
                block_id,
                group,
                seg_contexts,
                0.0,
                all_entries=plan.entries,
                bounds=segment_bounds(segments),
                drops=drops,
            )
        except ValueError:
            continue  # not placeable: the block plays its one clip, judged by hold_bounded
        notes = anchoring.line_on_time(placed, voice_wps, [len(line.text.split()) for line in lines])
        if not notes:
            continue
        block = blocks[block_id]
        issues.append(
            _issue(
                LINE_ON_TIME,
                block_id,
                block.source_span,
                "A line runs past the moment it describes, so the picture freezes.",
                evidence="; ".join(f"Line {_line_quote(lines, note)}" for note in notes),
                fix="; ".join(notes),
            )
        )
    return _script(LINE_ON_TIME, issues)


def _line_quote(lines: Sequence["Line"], note: str) -> str:
    """'2: "Then pick Export."' for a note about line 2."""
    number = note.split(":", 1)[0].removeprefix("line ").strip()
    index = int(number) - 1 if number.isdigit() else -1
    text = lines[index].text if 0 <= index < len(lines) else ""
    return f'{number}: "{text}"'


def content_kept(rewrites: Sequence[tuple[ScriptBlock, ScriptBlock, Sequence[str]]]) -> CheckResult:
    """Soft: rewritten lines still say the earlier text's key terms and on-screen names.

    ``rewrites``: (the block before, the block with its new lines, the terms to look for). A block
    whose lines keep less than ``anchoring.CONTENT_KEPT`` of the terms its earlier text said is flagged.
    """
    from app.runs import anchoring

    issues: list[Issue] = []
    for before, after, terms in rewrites:
        share, missing = anchoring.content_kept(before.text, after.text, terms)
        if share >= anchoring.CONTENT_KEPT - 1e-9:
            continue
        quoted = ", ".join(f'"{term}"' for term in missing)
        issues.append(
            _issue(
                CONTENT_KEPT,
                after.block_id,
                after.source_span,
                f"The new lines leave out {len(missing)} of the names this part used to say.",
                evidence=f"Kept {share:.0%}; left out: {quoted}",
                fix=f"Say {quoted} again where it shows on screen.",
            )
        )
    return _script(CONTENT_KEPT, issues)


def segment_bounds(segments: Sequence[Segment]) -> dict[str, Span]:
    """Each segment's source span by id: how far the fitter may extend a block's picture."""
    return {seg.seg_id: (seg.start, seg.end) for seg in segments}


def matching_clips(
    spoken: Script, candidate: Script, clips: Mapping[str, float] | None
) -> dict[str, float] | None:
    """Keep a measured length only while the line text is still the text that was spoken.

    A line clip (``block_id#k``) is kept while the block's line ``k`` still reads the same.
    """
    if not clips:
        return None
    text = {block.block_id: block.text for block in spoken.blocks}
    kept = {
        block.block_id: clips[block.block_id]
        for block in candidate.blocks
        if block.block_id in clips and text.get(block.block_id) == block.text
    }
    old_lines = {block.block_id: [line.text for line in block.lines] for block in spoken.blocks}
    for block in candidate.blocks:
        before = old_lines.get(block.block_id, [])
        for k, line in enumerate(block.lines):
            key = f"{block.block_id}#{k}"
            if key in clips and k < len(before) and before[k] == line.text:
                kept[key] = clips[key]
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
    options = fix_options or FixOptions()
    results = [
        *_script_results(script, transcript, words, segments, seg_contexts, voice, scenes),
        *_edit_results(
            script,
            plan,
            seg_contexts,
            segments,
            duration_s,
            voice,
            voice_wps,
            drops=transcript.drops,
            pauses=options.pauses,
            scenes=scenes,
            clip_seconds=clip_seconds,
        ),
        _fix_options_check(transcript, plan, segments, options, source, seg_contexts),
    ]
    return [r for r in results if r.name not in AGENT_ONLY_CHECKS] if for_review else results


def script_checks(state: AgentState, scenes: Sequence[Scene]) -> list[CheckResult]:
    """The checks on a script before there is an edit plan (the orchestrator's script stage)."""
    assert state.script is not None and state.transcript_ctx is not None
    return [
        *_script_results(
            state.script,
            state.transcript_ctx,
            state.pre.words,
            state.pre.segments,
            state.seg_contexts,
            state.voice,
            scenes,
        ),
        script_timing(
            state.script,
            state.pre.segments,
            state.seg_contexts,
            state.voice,
            state.voice_wps,
            drops=state.transcript_ctx.drops,
            clip_seconds=state.clip_seconds or None,
        ),
        fix_options_respected(state, state.source),
    ]


def edit_checks(state: AgentState, scenes: Sequence[Scene]) -> list[CheckResult]:
    """Every check on a script and its edit plan: recheck from the agent's state."""
    assert state.script is not None and state.transcript_ctx is not None and state.edit_plan is not None
    return recheck(
        state.script,
        state.edit_plan,
        state.seg_contexts,
        state.transcript_ctx,
        state.pre.words,
        state.pre.segments,
        state.pre.duration,
        state.voice,
        state.voice_wps,
        state.fix_options,
        state.source,
        scenes=scenes,
        clip_seconds=state.clip_seconds or None,
    )


def _script_results(
    script: Script,
    transcript: TranscriptContext,
    words: list[Word],
    segments: list[Segment],
    seg_contexts: list[SegContext],
    voice: VoiceMode,
    scenes: Sequence[Scene],
) -> list[CheckResult]:
    # Anchored narration replaces one scene per block with lines on moments; off, today's checks run.
    scene_check = (
        [] if get_settings().anchored_narration else [one_scene_per_block(script, scenes, voice=voice)]
    )
    return [
        *scene_check,
        no_repetition(script, voice),
        key_terms_kept(script, transcript.key_terms, words, scenes=scenes),
        coverage_order(script, segments),
        coverage_complete(script, segments, seg_contexts),
        nothing_invented(script, words, seg_contexts, scenes=scenes),
        clean_only(script, words, voice),
    ]


def _edit_results(
    script: Script,
    plan: EditPlan,
    seg_contexts: list[SegContext],
    segments: list[Segment],
    duration_s: float | None,
    voice: VoiceMode,
    voice_wps: float,
    *,
    drops: Sequence[Drop],
    pauses: bool,
    scenes: Sequence[Scene],
    clip_seconds: Mapping[str, float] | None,
) -> list[CheckResult]:
    return [
        edl_valid(plan, seg_contexts, duration_s, segments),
        edl_covers_script(
            script, plan, voice, seg_contexts, segments=segments, drops=drops, clip_seconds=clip_seconds
        ),
        cuts_spare_must_keep(plan, seg_contexts),
        *hold_bounded(
            script,
            plan,
            seg_contexts,
            segments,
            voice,
            voice_wps,
            drops=drops,
            scenes=scenes,
            clip_seconds=clip_seconds,
        ),
        dead_air(
            script,
            plan,
            seg_contexts,
            segments,
            voice,
            voice_wps,
            drops=drops,
            pauses=pauses,
            scenes=scenes,
            clip_seconds=clip_seconds,
        ),
        line_on_time(
            script, plan, seg_contexts, segments, voice, voice_wps, drops=drops, clip_seconds=clip_seconds
        ),
    ]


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


def _grams(text: str) -> list[tuple[str, ...]]:
    tokens = [token.casefold() for token in _WORD.findall(text)]
    return [tuple(tokens[i : i + _PHRASE_WORDS]) for i in range(len(tokens) - _PHRASE_WORDS + 1)]


def _repeated(text: str) -> str | None:
    grams = Counter(_grams(text))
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
        return _numbers(term)[0] in _numbers(text)
    if _URL.fullmatch(term):
        return term.casefold() in {url.casefold() for url in _URL.findall(text)}
    return re.search(rf"(?<![\w]){re.escape(term)}(?![\w])", text, re.IGNORECASE) is not None


def _numbers(text: str) -> list[str]:
    return [number.replace(",", "") for number in _NUMBER.findall(text)]


def _claims(text: str) -> list[str]:
    return [*_numbers(text), *_URL.findall(text), *_QUOTE.findall(text)]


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
