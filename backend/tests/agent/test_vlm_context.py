"""The screen analyst's own view: frame diet, rolling story, summary, prompt discipline."""

import json
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, cast

from langgraph.runtime import Runtime

from app.agent.agent import initial_state
from app.agent.nodes.vlm_context import (
    MAX_SUMMARY_CHARS,
    MAX_SUMMARY_WORDS,
    STORY_CHARS,
    clamp_summary,
    select_frames,
    story_line,
    vlm_context,
)
from app.agent.prompts import VIDEO_SUMMARY
from app.agent.state import Ctx
from app.contracts.pipeline import Keyframe, PreprocessResult, SegContext, Segment, Word
from app.providers.errors import ProviderError
from tests.agent.test_graph import REF, Scripted, clip, clip_with_idle, fresh_segment, good_plan, good_script

_WS = "00000000-0000-4000-8000-000000000011"

# 13 frames whose middle peaks are f2, f5, f8 and f11: the four the diet must pick.
_DIFFS = [0.10, 0.20, 0.90, 0.30, 0.10, 0.80, 0.10, 0.10, 0.70, 0.10, 0.20, 0.95, 0.10]


class Sequenced(Scripted):
    """Returns a different SegContext per describe call, as the real model would."""

    def __init__(self, segs: list[SegContext], pre: PreprocessResult) -> None:
        super().__init__(script=good_script(pre), plan=good_plan(pre))
        self.segs = list(segs)

    def describe(
        self, call: Any, frame_uris: list[str], transcript: str, hints: dict[str, Any], *, instructions: str
    ) -> SegContext:
        super().describe(call, frame_uris, transcript, hints, instructions=instructions)
        return self.segs.pop(0).model_copy(update={"seg_id": hints["seg_id"]})


def _frames(count: int, diffs: list[float] | None = None) -> dict[str, Keyframe]:
    scores = (diffs + [0.1] * count)[:count] if diffs else [0.1] * count
    return {
        f"f{i}": Keyframe(frame_id=f"f{i}", t=float(i), uri=f"gs://b/f{i}.jpg", diff=scores[i])
        for i in range(count)
    }


def _pre(
    keyframes: dict[str, Keyframe], segments: list[Segment], words: list[Word] | None = None
) -> PreprocessResult:
    return PreprocessResult(
        mezz_uri="gs://b/m.mp4",
        audio_uri="gs://b/a.wav",
        duration=max(seg.end for seg in segments),
        fps=1.0,
        width=8,
        height=8,
        words=words or [],
        keyframes=list(keyframes.values()),
        segments=segments,
    )


def _run_full(
    pre: PreprocessResult, bundle: Scripted, state: Any | None = None
) -> tuple[dict[str, Any], Scripted]:
    runtime = cast(Runtime[Ctx], SimpleNamespace(context=Ctx(bundle=bundle, workspace_id=_WS)))
    return vlm_context(state if state is not None else initial_state(REF, pre), runtime), bundle


def _run_node(pre: PreprocessResult, bundle: Scripted) -> tuple[list[SegContext], Scripted]:
    update, ran = _run_full(pre, bundle)
    return update["seg_contexts"], ran


# ---------- frame diet ----------


def test_select_frames_caps_at_six_with_first_last_and_highest_diff_in_time_order() -> None:
    frames = _frames(13, _DIFFS)
    assert select_frames(list(frames), frames) == ["f0", "f2", "f5", "f8", "f11", "f12"]


def test_select_frames_returns_short_segments_unchanged_in_time_order() -> None:
    frames = _frames(3, [0.1, 0.9, 0.2])
    shuffled = dict(reversed(list(frames.items())))  # insertion order must not decide the output
    assert select_frames(list(frames), shuffled) == ["f0", "f1", "f2"]


def test_select_frames_drops_frame_ids_the_keyframes_do_not_have() -> None:
    frames = _frames(3, [0.1, 0.9, 0.2])
    assert select_frames(["f1", "missing", "f0"], frames) == ["f0", "f1"]


def test_the_describe_call_gets_at_most_six_frame_uris() -> None:
    frames = _frames(13, _DIFFS)
    pre = _pre(frames, [Segment(seg_id="s1", start=0.0, end=13.0, frame_ids=list(frames), active=True)])
    _contexts, bundle = _run_node(pre, Scripted(script=good_script(pre), plan=good_plan(pre)))
    assert bundle.describes[0]["frames"] == [f"gs://b/f{i}.jpg" for i in (0, 2, 5, 8, 11, 12)]


# ---------- rolling story ----------


def _story_pre(labels: list[str]) -> PreprocessResult:
    frames = _frames(len(labels) + 1)
    ids = list(frames)
    segments = [
        Segment(seg_id=f"seg_{i:02d}", start=float(i), end=float(i + 1), frame_ids=ids, active=True)
        for i in range(len(labels))
    ]
    # 13 words inside the second segment: the story may only carry the first 12.
    words = [Word(w=f"w{i}", start=1.05 + i * 0.01, end=1.06 + i * 0.01) for i in range(13)]
    return _pre(frames, segments, words)


def _labelled(label: str) -> SegContext:
    return fresh_segment().model_copy(
        update={"label": label, "actions": ["clicks Export", "report downloads", "scrolls list"]}
    )


def test_the_first_call_has_no_story_and_the_third_continues_from_the_second() -> None:
    labels = ["opens the dashboard", "exports the report", "reviews the export"]
    pre = _story_pre(labels)
    bundle = Sequenced([_labelled(label) for label in labels], pre)
    contexts, ran = _run_node(pre, bundle)

    assert [ctx.by for ctx in contexts] == ["vlm"] * 3
    first = ran.describes[0]["hints"]
    assert first == {"seg_id": "seg_00", "start": 0.0, "end": 1.0}  # byte-identical to today's
    assert "opens the dashboard" in ran.describes[1]["hints"]["story"]
    third = ran.describes[2]["hints"]["story"]
    assert "seg_00" in third and "seg_01" in third
    assert "exports the report" in third  # the second segment's label, from its own describe
    assert "did: clicks Export; report downloads" in third
    assert "said: w0 w1 w2 w3 w4 w5 w6 w7 w8 w9 w10 w11" in third  # 12 words, never 13
    assert "w12" not in third


def test_a_long_run_keeps_the_story_capped_and_to_the_last_two_segments() -> None:
    labels = [f"label {i} " + "long " * 60 for i in range(6)]  # two lines overflow the cap
    pre = _story_pre(labels)
    bundle = Sequenced([_labelled(label) for label in labels], pre)
    _contexts, ran = _run_node(pre, bundle)

    stories = [call["hints"]["story"] for call in ran.describes[1:]]
    assert stories and all(len(story) <= STORY_CHARS for story in stories)
    fourth = ran.describes[3]["hints"]["story"]
    assert "seg_02" in fourth and "seg_00" not in fourth  # only the two most recent lines
    last = ran.describes[5]["hints"]["story"]
    assert "seg_04" in last and "seg_03" not in last and "seg_05" not in last


def test_story_line_is_one_compact_line_of_label_did_and_said() -> None:
    seg = Segment(seg_id="seg_02", start=9.8, end=23.7, frame_ids=[], active=True)
    described = fresh_segment().model_copy(update={"label": "tours the page", "actions": ["a", "b", "c"]})
    line = story_line(seg, described, "one two three four five six seven eight nine ten eleven twelve")
    assert line == (
        "seg_02 9.8-23.7s: tours the page; did: a; b; said: one two three four five six seven"
        " eight nine ten eleven twelve"
    )


# ---------- prompt discipline ----------


def test_the_describe_instructions_exclude_recorder_chrome_and_demand_real_actions() -> None:
    pre = _story_pre(["opens the dashboard"])
    bundle = Sequenced([_labelled("opens the dashboard")], pre)
    _run_node(pre, bundle)
    instructions = " ".join(bundle.describes[0]["instructions"].split())
    assert (
        "Leave out anything about the recording session itself (starting or stopping sharing, recorder"
        " controls or overlays, camera or mic indicators, browser or operating-system chrome); those"
        " are not actions. This holds for label and actions too, not only screen_text." in instructions
    )
    assert (
        "Name an action only when the frames show it changing. If nothing changes, say so instead"
        " of inventing one." in instructions
    )
    assert "Write in English only." in instructions
    assert (
        "The hints may carry a story of earlier scenes; continue from it, do not restate it." in instructions
    )


# ---------- idle shortcut ----------


def test_an_idle_segment_is_labelled_in_code_without_a_model_call() -> None:
    pre = clip_with_idle()
    bundle = Scripted(script=good_script(pre), plan=good_plan(pre))
    contexts, ran = _run_node(pre, bundle)
    idle = [ctx for ctx in contexts if ctx.seg_id == "s0"]
    assert len(idle) == 1 and idle[0].label == "idle" and idle[0].by == "code"
    assert ran.log.count("describe") == 1  # only the active segment reached the model


# ---------- whole-video summary ----------


def _summary_calls(ran: Scripted) -> list[tuple[Any, Any, str]]:
    """(messages, tools, call stage) of every VideoSummary call the bundle saw."""
    return [
        (messages, tools, stage)
        for messages, tools, stage, name in zip(ran.messages, ran.tools, ran.stages, ran.schemas, strict=True)
        if name == "VideoSummary"
    ]


def test_one_summary_call_after_the_scenes_with_intent_and_one_line_per_segment() -> None:
    labels = ["opens the dashboard", "exports the report"]
    pre = _story_pre(labels)
    bundle = Sequenced([_labelled(label) for label in labels], pre)
    bundle.summary = "A tour of the dashboard that ends with the report export."
    state = initial_state(REF, pre).model_copy(update={"intent": "A sales demo"})
    update, ran = _run_full(pre, bundle, state)

    assert ran.log.count("describe") == 2
    assert ran.log.count("VideoSummary") == 1  # exactly one extra call, text only
    (messages, tools, stage), *_ = _summary_calls(ran)
    assert tools is None and stage == "vlm_context_summary"
    assert messages[0] == {"role": "system", "content": VIDEO_SUMMARY}
    body = json.loads(messages[1]["content"])
    assert body["intent"] == "A sales demo"
    assert len(body["segments"]) == 2  # one story_line per described segment, not the rolling tail
    assert "exports the report" in body["segments"][1]
    assert update["summary"] == "A tour of the dashboard that ends with the report export."
    assert "flags" not in update


def test_the_summary_is_clamped_in_code_not_just_in_the_prompt() -> None:
    long = "\n  ".join(f"word{i}" for i in range(200))  # 200 words and stray whitespace
    pre = _story_pre(["opens the dashboard"])
    bundle = Scripted(script=good_script(pre), plan=good_plan(pre), summary=long)
    update, _ran = _run_full(pre, bundle)

    expected = " ".join(long.split()[:MAX_SUMMARY_WORDS])[:MAX_SUMMARY_CHARS]
    assert update["summary"] == expected
    assert len(update["summary"].split()) == MAX_SUMMARY_WORDS  # <= 40 words
    assert len(update["summary"]) <= MAX_SUMMARY_CHARS  # <= 300 characters
    assert "\n" not in update["summary"]  # whitespace normalised


def test_clamp_summary_keeps_one_or_two_sentences_when_they_fit() -> None:
    short = "A tour of the dashboard and  the report export."
    assert clamp_summary(short) == " ".join(short.split())


def test_a_run_with_a_stored_summary_makes_no_summary_call() -> None:
    pre = _story_pre(["opens the dashboard"])
    state = initial_state(replace(REF, summary="A tour of the dashboard."), pre)
    assert state.summary == "A tour of the dashboard."  # seeded from the run row
    bundle = Sequenced([_labelled("opens the dashboard")], pre)
    update, ran = _run_full(pre, bundle, state)

    assert ran.log.count("describe") == 1
    assert _summary_calls(ran) == []  # the stored summary is reused, never paid for twice
    assert set(update) == {"seg_contexts"}  # no summary key, no flags


class NoSummary(Scripted):
    """Every summary call fails, like a provider outage."""

    def __init__(self, pre: PreprocessResult, *, retryable: bool = True) -> None:
        super().__init__(script=good_script(pre), plan=good_plan(pre))
        self.retryable = retryable
        self.attempts = 0

    def complete(self, call: Any, messages: list[Any], schema: type[Any], tools: Any = None) -> Any:
        if schema.__name__ == "VideoSummary":
            self.attempts += 1
            raise ProviderError("provider timed out", retryable=self.retryable)
        return super().complete(call, messages, schema, tools)


def test_a_failed_summary_call_degrades_to_a_flag_without_failing_the_run() -> None:
    pre = _story_pre(["opens the dashboard"])
    bundle = NoSummary(pre)
    update, ran = _run_full(pre, bundle)

    assert bundle.attempts == 3  # the repair loop ran its attempts
    assert update["summary"] == ""
    assert update["flags"] == ["summary_failed"]
    assert [ctx.seg_id for ctx in update["seg_contexts"]] == ["seg_00"]  # the scenes survive


def test_a_terminal_summary_error_also_degrades_to_a_flag() -> None:
    pre = _story_pre(["opens the dashboard"])
    bundle = NoSummary(pre, retryable=False)
    update, _ran = _run_full(pre, bundle)

    assert bundle.attempts == 1  # not retryable: no repair loop
    assert update["summary"] == "" and update["flags"] == ["summary_failed"]


def test_an_all_idle_recording_gets_no_summary_call() -> None:
    frames = _frames(1)
    pre = _pre(frames, [Segment(seg_id="s0", start=0.0, end=2.0, frame_ids=[], active=False)])
    bundle = Scripted(script=good_script(clip()), plan=good_plan(clip()), summary="never used")
    update, ran = _run_full(pre, bundle)

    assert _summary_calls(ran) == []  # nothing was described, so there is nothing to summarise
    assert "summary" not in update and "flags" not in update
    assert [ctx.label for ctx in update["seg_contexts"]] == ["idle"]
