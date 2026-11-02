"""Time-aligned speech and screen context, and its prompt rendering."""

from app.contracts.pipeline import Drop, PreprocessResult, SegContext, Segment, Step, TranscriptContext, Word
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
        'SCENE 1 · 0:00–0:10 · step "Landing page"\n'
        '  SAID (speaker, highest authority): "this is Devix"\n'
        '    removed as filler: "so"\n'
        "  DID (from the screen): opens devix.com\n"
        "  ON SCREEN: Devix · Build faster\n"
        "  NEW HERE: Build faster\n"
        "  LIMITS: picture 4.0–10.0 s · narration 4.0–10.0 s\n"
        'SCENE 2 · 0:10–0:24 · step "Landing page"\n'
        '  SAID (speaker, highest authority): "we have solutions"\n'
        "  DID (from the screen): hovers SOLUTIONS → hovers PRODUCTS → clicks INSIGHTS\n"
        "  ON SCREEN: SOLUTIONS · PRODUCTS · Blog\n"
        "  NEW HERE: SOLUTIONS · Blog\n"
        "  LIMITS: picture 6.0–13.9 s · narration 6.0–13.9 s · must keep 0:22–0:24\n"
        "SCENE 3 · 0:24–0:26 · IDLE (will be cut)"
    )


def test_render_scenes_selects_fields() -> None:
    scenes = build_packet(_pre(WORDS, SEGMENTS), CONTEXTS, TRANSCRIPT)
    text = render_scenes(scenes[:1], fields=("said", "limits"))
    assert "DID" not in text and "ON SCREEN" not in text and "SAID" in text and "LIMITS" in text
