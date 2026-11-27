"""Time-aligned speech and screen context, and its prompt rendering."""

from app.contracts.pipeline import Drop, PreprocessResult, SegContext, Segment, Step, TranscriptContext, Word
from app.runs.checks import scene_packet
from app.runs.packet import build_packet, render_scenes


def _pre(words: list[Word], segments: list[Segment]) -> PreprocessResult:
    return PreprocessResult(
        mezz_uri="gs://b/m.mp4",
        audio_uri="gs://b/a.wav",
        duration=26.0,
        fps=30.0,
        width=1280,
        height=720,
        words=words,
        keyframes=[],
        segments=segments,
    )


def _ctx(seg_id: str, **kw: object) -> SegContext:
    base: dict[str, object] = {
        "seg_id": seg_id,
        "label": "",
        "reasoning": "",
        "cuttable": True,
        "min_dur": 1.0,
        "max_dur": 2.0,
        "max_speed": 2.0,
        "by": "vlm",
    }
    base.update(kw)
    return SegContext.model_validate(base)


WORDS = [
    Word(w="so", start=0.2, end=0.4),
    Word(w="this", start=0.5, end=0.7),
    Word(w="is", start=0.8, end=0.9),
    Word(w="Devix", start=1.0, end=1.5),
    # starts exactly on the 0:10 boundary -> belongs to scene 2
    Word(w="we", start=10.0, end=10.2),
    Word(w="have", start=10.3, end=10.5),
    Word(w="solutions", start=10.6, end=11.2),
]
SEGMENTS = [
    Segment(seg_id="seg_01", start=0.0, end=10.0, frame_ids=[], active=True),
    Segment(seg_id="seg_02", start=10.0, end=24.0, frame_ids=[], active=True),
    Segment(seg_id="seg_03", start=24.0, end=26.0, frame_ids=[], active=False),
]
CONTEXTS = [
    _ctx(
        "seg_01",
        label="opens the Devix landing page",
        min_dur=4.0,
        max_dur=10.0,
        actions=["opens devix.com"],
        headings=["Devix"],
        screen_text=["Chrome", "Stop sharing", "Devix", "Build faster"],
    ),
    _ctx(
        "seg_02",
        label="explores the menu",
        min_dur=6.0,
        max_dur=13.9,
        must_keep=[(22.0, 24.0)],
        actions=["hovers SOLUTIONS", "hovers PRODUCTS", "clicks INSIGHTS"],
        headings=["SOLUTIONS", "PRODUCTS"],
        screen_text=["Chrome", "Stop sharing", "Devix", "SOLUTIONS", "Blog"],
    ),
]
TRANSCRIPT = TranscriptContext(
    steps=[Step(step_id="step_1", summary="Landing", span=(0.0, 26.0), title="Landing page")],
    key_terms=["Devix"],
    drops=[Drop(span=(0.1, 0.45), kind="filler", reason="filler")],
)


def test_build_packet_joins_words_drops_steps_and_screen_per_scene() -> None:
    scenes = build_packet(_pre(WORDS, SEGMENTS), CONTEXTS, TRANSCRIPT)

    assert [s.seg_id for s in scenes] == ["seg_01", "seg_02", "seg_03"]
    first, second, idle = scenes
    assert first.speech is not None and first.speech.text == "this is Devix"
    assert first.speech.removed == ["so"]
    assert second.speech is not None and second.speech.text == "we have solutions"
    assert idle.speech is None
    assert first.step == second.step == "Landing page"
    # "Chrome" and "Stop sharing" are in every active scene: chrome, dropped. "Devix" too.
    assert first.screen.new_text == ["Build faster"]
    assert second.screen.new_text == ["SOLUTIONS", "Blog"]
    assert second.limits.plays == (6.0, 13.9) and second.limits.narration == (6.0, 13.9)
    assert idle.limits.idle and idle.limits.narration == (0.0, 0.0)
    # a segment with no SegContext is kept, with empty screen fields
    assert idle.screen.actions == [] and idle.screen.new_text == []


def test_render_scenes_matches_golden_text() -> None:
    scenes = build_packet(_pre(WORDS, SEGMENTS), CONTEXTS, TRANSCRIPT)
    assert render_scenes(scenes) == (
        'SCENE 1 · 0:00–0:10 · seg_id=seg_01 · source=0.000–10.000 s · step "Landing page"\n'
        '  SAID (speaker, highest authority): "this is Devix"\n'
        '    removed as filler: "so"\n'
        "  DID (from the screen): opens devix.com\n"
        "  ON SCREEN: Devix · Build faster\n"
        "  NEW HERE: Build faster\n"
        "  LIMITS: picture 4.0–10.0 s\n"
        "  PACE (soft): about 10.0 s of picture; section budget 23.9 s\n"
        'SCENE 2 · 0:10–0:24 · seg_id=seg_02 · source=10.000–24.000 s · step "Landing page"\n'
        '  SAID (speaker, highest authority): "we have solutions"\n'
        "  DID (from the screen): hovers SOLUTIONS → hovers PRODUCTS → clicks INSIGHTS\n"
        "  ON SCREEN: SOLUTIONS · PRODUCTS · Blog\n"
        "  NEW HERE: SOLUTIONS · Blog\n"
        "  LIMITS: picture 6.0–13.9 s · must keep 0:22–0:24\n"
        "  PACE (soft): about 13.9 s of picture; section budget 23.9 s\n"
        "SCENE 3 · 0:24–0:26 · seg_id=seg_03 · source=24.000–26.000 s · IDLE (will be cut)"
    )


def test_render_scenes_selects_fields() -> None:
    scenes = build_packet(_pre(WORDS, SEGMENTS), CONTEXTS, TRANSCRIPT)
    text = render_scenes(scenes[:1], fields=("said", "limits"))
    assert "DID" not in text and "ON SCREEN" not in text and "SAID" in text and "LIMITS" in text


def test_render_scenes_is_byte_identical_without_an_intent_or_a_summary() -> None:
    """No intent or summary changes no bytes: golden tests and prompt-cache hits depend on that."""
    pre = _pre(WORDS, SEGMENTS)
    golden = render_scenes(build_packet(pre, CONTEXTS, TRANSCRIPT))
    assert render_scenes(build_packet(pre, CONTEXTS, TRANSCRIPT, None, None)) == golden
    assert render_scenes(build_packet(pre, CONTEXTS, TRANSCRIPT, "", "  ")) == golden


def test_render_scenes_puts_the_intent_above_the_first_scene() -> None:
    pre = _pre(WORDS, SEGMENTS)
    without = render_scenes(build_packet(pre, CONTEXTS, TRANSCRIPT))
    with_intent = render_scenes(build_packet(pre, CONTEXTS, TRANSCRIPT, "Onboard new teammates"))
    assert with_intent == "INTENT (in the maker's words): Onboard new teammates\n" + without


def test_render_scenes_puts_the_summary_under_the_intent_and_above_the_scenes() -> None:
    pre = _pre(WORDS, SEGMENTS)
    without = render_scenes(build_packet(pre, CONTEXTS, TRANSCRIPT))
    summary = "A tour of the Devix landing page and its menu."
    both = render_scenes(build_packet(pre, CONTEXTS, TRANSCRIPT, "Onboard new teammates", summary))
    assert both == (
        "INTENT (in the maker's words): Onboard new teammates\n"
        f"SUMMARY (what this video shows): {summary}\n{without}"
    )
    only = render_scenes(build_packet(pre, CONTEXTS, TRANSCRIPT, None, summary))
    assert only == f"SUMMARY (what this video shows): {summary}\n{without}"


def test_scene_packet_threads_the_intent_and_summary_through() -> None:
    """The recheck wrapper builds the same packet shape the graph does; no check reads either."""
    pre = _pre(WORDS, SEGMENTS)
    packet = scene_packet(
        pre.words, pre.segments, CONTEXTS, TRANSCRIPT, "A quick tour for sales", "Devix, shown"
    )
    assert packet.intent == "A quick tour for sales"
    assert packet.summary == "Devix, shown"
    assert render_scenes(packet).startswith(
        "INTENT (in the maker's words): A quick tour for sales\n"
        "SUMMARY (what this video shows): Devix, shown\n"
    )
    bare = scene_packet(pre.words, pre.segments, CONTEXTS, TRANSCRIPT)
    assert bare.intent == "" and bare.summary == ""


def test_prompt_preserves_exact_source_times_and_segment_ids() -> None:
    segment = SEGMENTS[0].model_copy(update={"start": 0.123, "end": 9.846})
    rendered = render_scenes(build_packet(_pre([], [segment]), CONTEXTS, None))
    assert "seg_id=seg_01" in rendered
    assert "source=0.123–9.846 s" in rendered


def test_an_idle_scene_with_speech_still_shows_what_was_said() -> None:
    """S2: speech never disappears from the writer's view, whoever judged the scene idle."""
    words = [*WORDS, Word(w="um", start=24.2, end=24.4), Word(w="waiting", start=24.5, end=25.0)]
    transcript = TRANSCRIPT.model_copy(
        update={"drops": [*TRANSCRIPT.drops, Drop(span=(24.2, 24.4), kind="filler", reason="filler")]}
    )
    contexts = [*CONTEXTS, _ctx("seg_03", idle=True)]  # the analyst's idle verdict
    text = render_scenes(build_packet(_pre(words, SEGMENTS), contexts, transcript))
    assert text.endswith(
        "SCENE 3 · 0:24–0:26 · seg_id=seg_03 · source=24.000–26.000 s · IDLE (will be cut)\n"
        '  SAID (speaker, highest authority): "waiting"\n'
        '    removed as filler: "um"'
    )
    # a code-idle scene (no context) with speech shows it too; the SAID field can still be left out
    coded = build_packet(_pre(words, SEGMENTS), CONTEXTS, transcript)
    assert coded[2].limits.idle and 'SAID (speaker, highest authority): "waiting"' in render_scenes(coded)
    assert "SAID" not in render_scenes(coded[2:], fields=("limits",))
