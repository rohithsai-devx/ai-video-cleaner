from metrics.sync import FrameLabel, Mention, Sentence, changes_of, offset, said_at, score, sentences

from app.contracts.pipeline import Word


def _words(text: str, start: float, step: float = 0.5) -> list[Word]:
    return [Word(w=w, start=start + i * step, end=start + (i + 1) * step) for i, w in enumerate(text.split())]


def test_sentences_split_at_end_punctuation() -> None:
    out = sentences(_words("Open the menu. Pick Blog!", 0.0))
    assert [s.text for s in out] == ["Open the menu.", "Pick Blog!"]
    assert out[1].start == 1.5


def test_said_at_finds_the_phrase_inside_the_sentence() -> None:
    sent = Sentence("The About page loads.", _words("The About page loads.", 10.0))
    assert said_at(sent, "About page") == 10.5
    assert said_at(sent, "Pricing") == 10.0  # not found: the sentence start


def test_offset_is_zero_inside_and_signed_outside() -> None:
    assert offset(5.2, [5, 6]) == 0.0
    assert offset(2.0, [5, 6]) == -3.0  # voice ahead of the picture
    assert offset(9.0, [5, 6]) == 2.0  # picture already gone
    assert offset(1.0, []) is None


def test_score_counts_a_voice_ahead_of_its_page() -> None:
    frames = [FrameLabel(t, "Recorder" if t < 6 else "Careers") for t in range(12)]
    sents = [
        Sentence("The careers page.", _words("The careers page.", 0.0)),
        Sentence("Hi.", _words("Hi.", 7.0)),
    ]
    mentions = [Mention(0, "careers page", list(range(6, 12))), Mention(1, "nothing", [])]
    result = score(sents, frames, mentions)
    assert result.precision == 0.0
    assert result.strict_precision == 0.0
    assert result.ahead == 1 and result.unseen == 1
    assert result.median_offset == -5.5


def test_score_in_sync() -> None:
    frames = [FrameLabel(t, "Blog", change="Blog opens" if t == 1 else "") for t in range(4)]
    sents = [Sentence("Blog opens.", _words("Blog opens.", 1.0))]
    result = score(sents, frames, [Mention(0, "Blog", [0, 1, 2, 3])])
    assert (result.precision, result.strict_precision, result.recall, result.median_offset) == (
        1.0,
        1.0,
        1.0,
        0.0,
    )


def test_unseen_in_the_window_lowers_strict_precision_only() -> None:
    frames = [FrameLabel(t, "Blog") for t in range(4)]
    sents = [Sentence("Blog opens.", _words("Blog opens.", 1.0))]
    mentions = [Mention(0, "Blog", [1]), Mention(0, "pricing", [])]
    result = score(sents, frames, mentions)
    assert result.precision == 1.0
    assert result.strict_precision == 0.5
    assert result.unseen == 1


def test_changes_one_second_apart_merge_at_the_first() -> None:
    frames = [
        FrameLabel(0, "Canvas", change="switched to the Brush tool"),
        FrameLabel(1, "Canvas", change="switched to the Eraser"),
        FrameLabel(4, "Export", change="Export dialog opened"),
    ]
    assert [(change.t, change.what) for change in changes_of(frames)] == [
        (0, "switched to the Brush tool"),
        (4, "Export dialog opened"),
    ]


def test_change_recall_inside_and_outside_the_narrate_window() -> None:
    frames = [FrameLabel(10, "Export", change="Export dialog opened")]
    inside = score(
        [Sentence("Export dialog.", _words("Export dialog.", 14.0))],
        frames,
        [Mention(0, "Export", [14])],
    )
    outside = score(
        [Sentence("Export dialog.", _words("Export dialog.", 15.0))],
        frames,
        [Mention(0, "Export", [15])],
    )
    assert inside.recall == 1.0
    assert outside.recall == 0.0


def test_mean_miss_averages_only_the_misses() -> None:
    frames = [FrameLabel(t, "App") for t in range(20)]
    sents = [
        Sentence("Alpha.", _words("Alpha.", 1.0)),
        Sentence("Beta.", _words("Beta.", 2.0)),
        Sentence("Gamma.", _words("Gamma.", 10.0)),
    ]
    mentions = [
        Mention(0, "Alpha", [1]),  # in sync
        Mention(1, "Beta", [5]),  # voice 3 s ahead
        Mention(2, "Gamma", [4]),  # picture gone 5 s ago
    ]
    result = score(sents, frames, mentions)
    assert result.median_offset == 0.0  # hides two misses of 3 s and 5 s
    assert result.mean_miss == 4.0
    assert score(sents, frames, [mentions[0]]).mean_miss is None


def test_said_at_matches_non_latin_words() -> None:
    text = "रीड मी स्क्रॉल करें, फिर विफल आक्शन्स रन देखें।"
    sent = Sentence(text, _words(text, 8.0))
    assert said_at(sent, "विफल आक्शन्स रन") == 10.5
