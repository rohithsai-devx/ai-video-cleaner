"""Clip selection: CRLF, windows, clip-relative times, and case checks."""

import importlib

import pytest

select = importlib.import_module("cut.select")


def test_crlf_is_stripped_from_the_url() -> None:
    assert select.strip_crlf("https://cdn.example/videos/042.mp4\r") == "https://cdn.example/videos/042.mp4"
    assert (
        select.strip_crlf("https://cdn.example/videos/042.mp4\r\n") == "https://cdn.example/videos/042.mp4\n"
    )
    assert select.strip_crlf("https://cdn.example/videos/042.mp4") == "https://cdn.example/videos/042.mp4"


def test_window_requires_both_wasted_and_work() -> None:
    # Wasted time alone, or work alone, never makes a window.
    assert select.best_window([select.Label(0, 80, "Waiting and Monitoring")], 200) is None
    assert select.best_window([select.Label(0, 80, "Assessment")], 200) is None

    # Waiting ends at 20 s; the only work moment is at 160-163 s, so only a window that
    # reaches 180 s has both. Frustration is neither side.
    window = select.best_window(
        [
            select.Label(0, 20, "Waiting and Monitoring"),
            select.Label(20, 40, "Frustration"),
            select.Label(160, 163, "Performing Actions"),
        ],
        240,
        video_id="042",
    )
    assert window == select.Window("042", 0.0, 180.0, 20.0, 3.0, 60.0)


def test_speech_pauses_count_as_wasted_time() -> None:
    # No waiting label, but 25 s of silence between two sentences (and a 2 s gap that is
    # too short to count) next to one labelled work moment.
    sentences = [
        select.Sentence(0, 10, "First."),
        select.Sentence(12, 20, "Second."),
        select.Sentence(45, 60, "Third."),
    ]
    labels = [select.Label(60, 63, "Assessment")]
    window = select.best_window(labels, 200, video_id="v", sentences=sentences)
    assert window is not None
    assert (window.start_s, window.wasted_s, window.work_s) == (0.0, 25.0, 3.0)
    assert select.best_window(labels, 200, video_id="v") is None


def test_label_times_shift_to_clip_zero() -> None:
    # Full-video label 470–510 on a window that starts at 480.
    assert select.shift_overlap(470, 510, 480, 660) == (0, 30)
    # A label that runs past the window stops at the clip's end (180 s).
    assert select.shift_overlap(600, 700, 480, 660) == (120, 180)
    assert select.shift_overlap(100, 200, 480, 660) is None
    assert select.shift_overlap(660, 700, 480, 660) is None


def test_guide_case_needs_must_keep_but_not_must_go() -> None:
    guide = {"source": {"kind": "guide"}, "must_go": [[12.0, 28.5]], "must_keep": [[40.0, 71.0]]}
    select.validate_case(guide)
    select.validate_case({**guide, "must_go": []})  # silences are the dead-air gate's job
    with pytest.raises(ValueError):
        select.validate_case({**guide, "must_keep": []})


def test_file_case_allows_empty_lists() -> None:
    select.validate_case(
        {
            "source": {"kind": "file", "path": "careers.mp4"},
            "must_go": [],
            "must_keep": [],
            "must_say": [],
        }
    )


def test_pick_set_prefers_a_second_app_over_a_third_window() -> None:
    def clip(video_id: str, score: float):
        return select.Window(video_id, 0.0, 150.0, 20.0, 20.0, score)

    chosen, counts = select.pick_set(
        {
            "beta": [clip("b1", 10)],
            "mid": [],
            "alpha": [clip("a3", 80), clip("a1", 100), clip("a2", 90)],
        }
    )
    # One best remaining window per app per pass: beta is taken before alpha's third.
    assert [window.video_id for window in chosen] == ["a1", "b1", "a2", "a3"]
    assert counts == {"alpha": 3, "beta": 1, "mid": 0}
