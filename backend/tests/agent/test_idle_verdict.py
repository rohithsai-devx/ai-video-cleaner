"""Lane P: the screen analyst decides idle; code skips only frames that did not change at all."""

from app.agent.nodes.vlm_context import NOISE_FLOOR, unchanged_context
from app.contracts.pipeline import Keyframe, PreprocessResult, Script, ScriptBlock, SegContext, Segment, Word
from app.runs.checks import coverage_complete
from app.runs.packet import build_packet, is_idle
from tests.agent.test_graph import clip
from tests.agent.test_vlm_context import Sequenced, _pre, _run_node


def _ctx(seg_id: str, **update: object) -> SegContext:
    base = SegContext(
        seg_id=seg_id,
        label="waits for the export",
        reasoning="Nothing happens.",
        cuttable=True,
        min_dur=1.0,
        max_dur=3.0,
        max_speed=2.0,
        by="vlm",
    )
    return base.model_copy(update=update)


def _two_segment_pre() -> PreprocessResult:
    frames = {
        "a0": Keyframe(frame_id="a0", t=0.0, uri="gs://b/a0.jpg", diff=2.3e-5),
        "a1": Keyframe(frame_id="a1", t=1.0, uri="gs://b/a1.jpg", diff=1.9e-5),
        "b0": Keyframe(frame_id="b0", t=4.0, uri="gs://b/b0.jpg", diff=0.003),
        "b1": Keyframe(frame_id="b1", t=5.0, uri="gs://b/b1.jpg", diff=0.0004),
    }
    segments = [
        Segment(seg_id="s0", start=0.0, end=4.0, frame_ids=["a0", "a1"], active=False),
        Segment(seg_id="s1", start=4.0, end=8.0, frame_ids=["b0", "b1"], active=False),
    ]
    return _pre(frames, segments)


# ---------- P1: the noise floor decides only what the analyst never sees ----------


def test_p1_only_a_truly_still_segment_skips_the_analyst() -> None:
    assert NOISE_FLOOR == 1e-4
    pre = _two_segment_pre()
    bundle = Sequenced([_ctx("x", idle=False)], clip())
    contexts, ran = _run_node(pre, bundle)

    assert ran.log.count("describe") == 1
    assert ran.describes[0]["hints"]["seg_id"] == "s1"  # 0.003 < 0.3, but it changed: analyst decides
    still = next(c for c in contexts if c.seg_id == "s0")
    assert still.idle is True and still.min_dur == 0 and still.max_dur == 4.0 and still.by == "code"
    assert still.cuttable is True
    described = next(c for c in contexts if c.seg_id == "s1")
    assert described.by == "vlm" and described.idle is False


def test_p1_unchanged_context_is_valid_where_it_is_built() -> None:
    seg = Segment(seg_id="s9", start=2.0, end=5.5, frame_ids=[], active=False)
    ctx = unchanged_context(seg)
    assert (ctx.seg_id, ctx.idle, ctx.cuttable, ctx.min_dur, ctx.max_dur, ctx.by) == (
        "s9",
        True,
        True,
        0.0,
        3.5,
        "code",
    )


# ---------- P2: one helper decides idle everywhere ----------


def test_p2_an_analyst_not_idle_verdict_beats_the_pixel_flag() -> None:
    seg = Segment(seg_id="s0", start=0.0, end=4.0, frame_ids=[], active=False)
    ctx = _ctx("s0", idle=False)
    assert is_idle(seg, ctx) is False

    pre = _pre({}, [seg])
    scene = build_packet(pre, [ctx], None, pauses=True)[0]
    assert scene.limits.idle is False and scene.limits.narration == (1.0, 3.0)  # the band is its plays

    empty = Script(blocks=[])
    result = coverage_complete(empty, [seg], seg_contexts=[ctx])
    assert not result.passed  # a not-idle scene needs narration even though active=False


def test_p2_an_old_row_reads_as_today() -> None:
    stored = {
        "seg_id": "s0",
        "label": "idle",
        "reasoning": "Static.",
        "cuttable": True,
        "min_dur": 4.0,
        "max_dur": 4.0,
        "max_speed": 2.0,
        "by": "code",
    }
    ctx = SegContext.model_validate(stored)
    assert ctx.idle is None
    assert ctx.model_dump(exclude={"idle"}) == {
        **stored,
        "must_keep": [],
        "screen_text": [],
        "actions": [],
        "headings": [],
        "events": [],
    }
    seg = Segment(seg_id="s0", start=0.0, end=4.0, frame_ids=[], active=False)
    assert is_idle(seg, ctx) is True
    assert is_idle(seg, _ctx("s0")) is False  # an old vlm row (idle=None) is not idle
    assert is_idle(seg, None) is True  # no context: the pixel flag, as today
    assert is_idle(seg.model_copy(update={"active": True}), None) is False
    assert coverage_complete(Script(blocks=[]), [seg], seg_contexts=[ctx]).passed


# ---------- P3: an analyst idle verdict gives a zero narration band ----------


def test_p3_an_analyst_idle_verdict_gives_a_zero_band_when_pauses_may_be_cut() -> None:
    pre = _two_segment_pre()
    bundle = Sequenced([_ctx("x", idle=True)], clip())
    contexts, _ = _run_node(pre, bundle)
    described = next(c for c in contexts if c.seg_id == "s1")
    assert described.by == "vlm" and described.idle is True

    scenes = {s.seg_id: s for s in build_packet(pre, contexts, None, pauses=True)}
    assert scenes["s1"].limits.idle is True and scenes["s1"].limits.narration == (0.0, 0.0)
    kept = {s.seg_id: s for s in build_packet(pre, contexts, None, pauses=False)}
    assert kept["s1"].limits.narration == (4.0, 4.0)


def test_p3_an_idle_active_segment_needs_no_narration() -> None:
    seg = Segment(seg_id="s0", start=0.0, end=4.0, frame_ids=[], active=True)
    block = ScriptBlock(
        block_id="b1", text="x", seg_ids=["s1"], source_span=(0.0, 0.0), target_min=0, target_max=0, est_dur=0
    )
    other = Segment(seg_id="s1", start=4.0, end=8.0, frame_ids=[], active=True)
    result = coverage_complete(Script(blocks=[block]), [seg, other], seg_contexts=[_ctx("s0", idle=True)])
    assert result.passed


def test_vlm_prompt_treats_waiting_as_idle() -> None:
    """P1: waiting for something to appear is idle with min_dur 0, even when the label names the step."""
    from app.agent.prompts import VLM_CONTEXT

    assert "Waiting for a window" in VLM_CONTEXT
    assert "idle true and min_dur 0" in VLM_CONTEXT


def test_s3_vlm_prompt_keeps_only_the_work_inside_a_mixed_segment() -> None:
    """S3: must_keep and min_dur cover the work, never the waiting or playback beside it."""
    from app.agent.prompts import VLM_CONTEXT

    text = " ".join(VLM_CONTEXT.split())
    assert (
        "min_dur counts only the work (actions and their results), never time spent waiting for"
        " something to appear or watching playback or an animation run" in text
    )
    assert (
        "Cover only the work: never a span of waiting, loading or watching playback, even inside a"
        " segment that also has work." in text
    )
    # the instructions still format: no stray braces were added
    assert "{max_speed}" in VLM_CONTEXT and VLM_CONTEXT.format(max_speed=2.0)


def test_s2_a_still_segment_with_speech_goes_to_the_analyst() -> None:
    """Code labels a segment idle only when its frames did not change and nothing was said in it."""
    pre = _two_segment_pre().model_copy(update={"words": [Word(w="waiting", start=1.5, end=2.0)]})
    bundle = Sequenced([_ctx("x", idle=True), _ctx("y", idle=False)], clip())
    contexts, ran = _run_node(pre, bundle)

    assert ran.log.count("describe") == 2
    assert ran.describes[0]["hints"]["seg_id"] == "s0"
    spoken = next(c for c in contexts if c.seg_id == "s0")
    assert spoken.by == "vlm" and spoken.idle is True  # the analyst's verdict, not code's
