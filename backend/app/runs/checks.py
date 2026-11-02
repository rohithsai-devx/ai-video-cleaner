"""Mechanical checks the review API re-runs on every edit and before approval.

Judgement stays with the agent. Only global limits live here.
"""

import hashlib
import re
from collections import Counter
from collections.abc import Sequence

from app.contracts.agent_loop import Issue, Span
from app.contracts.enums import ProposalSource, VoiceMode
from app.contracts.pipeline import (
    Agent,
    AgentState,
    CheckResult,
    EditPlan,
    EDLEntry,
    FixOptions,
    PreprocessResult,
    Script,
    ScriptBlock,
    SegContext,
    Segment,
    Spot,
    TranscriptContext,
    Word,
)
from app.runs.packet import Scene, build_packet, scenes_in

EDL_VALID = "edl_valid"
# Advisory pseudo check carrying the reviewer's open issues onto the proposal; never blocks approval.
REVIEWER_CHECK = "reviewer"
NO_REPETITION = "no_repetition"
FIX_OPTIONS_RESPECTED = "fix_options_respected"
MAX_SPEED = 2.0
MIN_DUR = 0.3
# Assumed speaking rate (words/s) until a measured rate per voice is stored.
VOICE_WPS = 2.0
_DUR_TOL = 0.5
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_URL = re.compile(r"https?://\S+|www\.\S+")
_QUOTE = re.compile(r'"([^"]+)"')
_WORD = re.compile(r"[\w']+")
_SENTENCE_END = re.compile(r"[.!?]+")
_PHRASE_WORDS = 5
_INTERNAL_ID = re.compile(r"\b(?:seg|block|step|frame)_\w+\b", re.IGNORECASE)
_CHECK_NAMES = (
    "length_fit",
    NO_REPETITION,
    "key_terms_kept",
    "coverage_order",
    "nothing_invented",
    "clean_only",
    EDL_VALID,
    "edl_covers_script",
    "cuts_spare_must_keep",
    FIX_OPTIONS_RESPECTED,
    "reasons_plain",
)


def edl_valid(plan: EditPlan, seg_contexts: list[SegContext], duration_s: float | None) -> CheckResult:
    issues: list[Issue] = []
    known = {s.seg_id for s in seg_contexts}
    prev_end = 0.0
    for e in sorted(plan.entries, key=lambda e: e.src[0]):
        start, end = e.src
        bad: list[str] = []
        if e.seg_id not in known:
            bad.append("unknown segment")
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
                    fix="Keep this part within the video, in order, at a playable speed.",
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
    script: Script, voice_wps: float, *, voice: VoiceMode = "ai", scenes: Sequence[Scene] | None = None
) -> CheckResult:
    """AI narration must fill what its scenes can play: shorter leaves dead air, longer holds frames.

    With ``scenes`` the band comes from code (the covered scenes' narration limits; idle scenes count
    as 0), not from the writer's own target. The original voice is never spoken from the script, so
    it is skipped.
    """
    issues: list[Issue] = []
    if voice == "original":
        return _script("length_fit", issues)
    # Speech is quantized to whole words (steps of 1/voice_wps), so a band finer than half a step
    # cannot be hit by any text; a single-value target (10.777..10.777) is checked with that slack.
    tolerance = 0.5 / voice_wps
    for block in script.blocks:
        low, high = _band(block, scenes)
        duration = len(block.text.split()) / voice_wps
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
                        f"Add about {words} words about what happens on screen here."
                        if short
                        else f"Cut about {words} words; keep what the screen shows."
                    ),
                    structural=impossible,
                )
            )
    return _script("length_fit", issues)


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


def key_terms_kept(script: Script, key_terms: list[str], words: list[Word]) -> CheckResult:
    issues: list[Issue] = []
    for block in script.blocks:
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


def coverage_order(script: Script, segments: list[Segment]) -> CheckResult:
    issues: list[Issue] = []
    spans = {seg.seg_id: (seg.start, seg.end) for seg in segments}
    used: dict[str, int] = {}
    for block in script.blocks:
        for seg_id in set(block.seg_ids):
            used[seg_id] = used.get(seg_id, 0) + 1
    for seg in segments:
        if seg.active and used.get(seg.seg_id, 0) == 0:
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
        invented = [token for token in _claims(block.text) if token not in transcript and token not in screen]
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
            for entry in plan.entries:
                segment = by_id.get(entry.seg_id)
                if (
                    entry.action == "cut"
                    and segment is not None
                    and not segment.active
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


def edl_covers_script(script: Script, plan: EditPlan, voice: VoiceMode = "ai") -> CheckResult:
    """Every block keeps some picture; with AI voice its picture is also near the narration's length.

    With the original voice the picture and the sound are cut together, so there is no separate
    narration length to match.
    """
    issues: list[Issue] = []
    entries: dict[str, list[EDLEntry]] = {}
    for entry in plan.entries:
        entries.setdefault(entry.seg_id, []).append(entry)
    for block in script.blocks:
        edited = _edited(block, entries)
        if edited is None or edited <= 0 or (voice == "ai" and abs(edited - block.est_dur) > _DUR_TOL):
            if edited is None or edited <= 0:
                problem = "This line has no picture left under it."
            else:
                problem = f"{_s(edited)} s of picture for {_s(block.est_dur)} s of narration."
            issues.append(
                _issue(
                    "edl_covers_script",
                    block.block_id,
                    block.source_span,
                    problem,
                    fix="Keep, cut or speed up this part so the picture matches the narration.",
                    structural=edited is None,
                )
            )
    return _result("edl_covers_script", "video_editor", issues)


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
) -> list[CheckResult]:
    """Recompute every check from the current proposal. Stale script checks are not kept.

    ``for_review`` leaves out AGENT_ONLY_CHECKS: in review they would block a run the user cannot fix.
    ``scenes`` is the scene packet; it is rebuilt from the other inputs when not given.
    """
    if scenes is None:
        scenes = scene_packet(words, segments, seg_contexts, transcript)
    results = [
        length_fit(script, voice_wps, voice=voice, scenes=scenes),
        no_repetition(script, voice),
        key_terms_kept(script, transcript.key_terms, words),
        coverage_order(script, segments),
        nothing_invented(script, words, seg_contexts, scenes=scenes),
        clean_only(script, words, voice),
        edl_valid(plan, seg_contexts, duration_s),
        edl_covers_script(script, plan, voice),
        cuts_spare_must_keep(plan, seg_contexts),
        _fix_options_check(transcript, plan, segments, fix_options or FixOptions(), source),
        _plain_reasons(transcript, plan),
    ]
    return [r for r in results if r.name not in AGENT_ONLY_CHECKS] if for_review else results


def scene_packet(
    words: list[Word],
    segments: list[Segment],
    seg_contexts: list[SegContext],
    transcript: TranscriptContext | None,
) -> list[Scene]:
    """The packet from the parts a stored proposal keeps (build_packet reads only words and segments)."""
    pre = PreprocessResult.model_construct(words=words, segments=segments)
    return build_packet(pre, seg_contexts, transcript)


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
    return re.compile(rf"\b{re.escape(term)}\b", re.IGNORECASE).search(text) is not None


def _claims(text: str) -> list[str]:
    return [*_NUMBER.findall(text), *_URL.findall(text), *_QUOTE.findall(text)]


def _edited(block: ScriptBlock, entries: dict[str, list[EDLEntry]]) -> float | None:
    total = 0.0
    for seg_id in dict.fromkeys(block.seg_ids):
        for entry in entries.get(seg_id, []):
            if entry.action == "cut":
                continue
            if entry.speed <= 0:
                return None
            start, end = entry.src
            total += (end - start) / entry.speed + entry.freeze_s
    return total
