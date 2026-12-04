"""Pure clip selection and case checks for the golden eval set.

No network, ffmpeg, or model calls. A window is seconds on the full video.
Must-have spans are seconds on the clip, whose zero is that window's start.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace


def overlap_s(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Seconds two spans share."""
    return max(0.0, min(a[1], b[1]) - max(a[0], b[0]))


_WAITING = "Waiting and Monitoring"
_WORK = frozenset({"Performing Actions", "Assessment"})
_LENGTHS_S = (150, 180, 210, 240)
_STEP_S = 30
_MIN_WINDOW_S = 120
_MIN_SIDE_S = 20
_MIN_WORK_S = 2.0  # one labelled work moment; GUIDE labels are a few seconds each
_PAUSE_S = 3.0
_SHORT_SENTENCE_S = 0.4
# A short sentence this close to the clip's end is usually a word cut by the window, not a stumble.
_END_GUARD_S = 0.5
_REPEAT_WORDS = 4
_TERM_LETTERS = 4
_SET_LIMIT = 24

_MAX_TERMS = 6
# Words that are never distinctive: English stopwords and the generic words every brief uses.
_STOPWORDS = frozenset(
    """
    about above after again also always another back been before being below between both
    could does doing done down during each else even every from further have having here
    into just like make more most much must need only other over same should some such than
    that their them then there these they this those through under until upon very want
    what when where which while will with within without would your yours
    task tasks step steps please using used user users following follow complete
    completed sure able first second third next find create going
    look give show take keep start open click change thing things really something okay
    """.split()
)

_WORD = re.compile(r"[A-Za-z0-9']+")
_TERM = re.compile(rf"[A-Za-z]{{{_TERM_LETTERS},}}")


@dataclass(frozen=True)
class Label:
    start: float
    end: float
    label: str


@dataclass(frozen=True)
class Sentence:
    start: float
    end: float
    text: str


@dataclass(frozen=True)
class Window:
    video_id: str
    start_s: float
    end_s: float
    wasted_s: float
    work_s: float
    score: float
    app: str = ""


@dataclass(frozen=True)
class Candidates:
    must_go: tuple[tuple[float, float], ...]
    must_keep: tuple[tuple[float, float], ...]
    must_say: tuple[str, ...]


def strip_crlf(url: str) -> str:
    """Drop CR characters so a CRLF CSV cell is a usable URL."""
    return url.replace("\r", "")


def shift_overlap(
    label_start: float,
    label_end: float,
    window_start: float,
    window_end: float,
) -> tuple[float, float] | None:
    """Intersection of a label with a window, shifted so the window starts at 0.

    Empty intersections, including a shared endpoint, are dropped.
    """
    start = max(label_start, window_start)
    end = min(label_end, window_end)
    if end <= start:
        return None
    return (start - window_start, end - window_start)


def best_window(
    labels: Sequence[Label],
    duration_s: float,
    *,
    video_id: str = "",
    sentences: Sequence[Sentence] = (),
) -> Window | None:
    """The one winning window for a video, or None when nothing is eligible.

    GUIDE labels are sparse samples (about 15 short moments per 30-minute video), so
    wasted time is the waiting labels plus speech pauses of at least 3 s, merged; work is
    the work labels. A window needs 20 s of wasted time and at least one labelled work
    moment. Pauses only pick the window: must_go still lists sure waste only, and long
    silences in the output are the dead-air gate's job.

    Try 150 s, then 180, 210, and 240 only when the shorter length has no eligible
    window. Step 30 s. A candidate is kept only when the clip is at least 120 s.
    """
    wasted_spans = _merge_spans(
        [(item.start, item.end) for item in labels if item.label == _WAITING] + _pauses(sentences)
    )
    working = [(item.start, item.end) for item in labels if item.label in _WORK]
    for length in _LENGTHS_S:
        winner: Window | None = None
        start = 0.0
        while start + _MIN_WINDOW_S <= duration_s:
            end = min(start + length, duration_s)
            if end - start >= _MIN_WINDOW_S:
                wasted = sum(overlap_s(span, (start, end)) for span in wasted_spans)
                work = sum(overlap_s(span, (start, end)) for span in working)
                if wasted >= _MIN_SIDE_S and work >= _MIN_WORK_S:
                    score = wasted * work
                    if winner is None or score > winner.score:
                        winner = Window(video_id, start, end, wasted, work, score)
            start += _STEP_S
        if winner is not None:
            return winner
    return None


def _pauses(sentences: Sequence[Sentence]) -> list[tuple[float, float]]:
    ordered = sorted(sentences, key=lambda item: item.start)
    return [
        (before.end, after.start)
        for before, after in zip(ordered, ordered[1:], strict=False)
        if after.start - before.end >= _PAUSE_S
    ]


def _merge_spans(spans: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
    merged: list[tuple[float, float]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def pick_set(
    apps: Mapping[str, Sequence[Window]],
    *,
    limit: int = _SET_LIMIT,
) -> tuple[list[Window], dict[str, int]]:
    """Spread windows across apps, then stop at `limit`.

    Apps are walked in sorted order. Each pass takes one app's best remaining
    window, so every app that has a window gets a second before any app gets a
    third. Videos with no eligible window are simply absent. Counts include
    every app, so an app that cannot fill stays visible at zero.
    """
    queues: dict[str, list[Window]] = {}
    for app in sorted(apps):
        ranked = sorted(apps[app], key=lambda window: (-window.score, window.start_s, window.video_id))
        queues[app] = [replace(window, app=app) for window in ranked]

    chosen: list[Window] = []
    while len(chosen) < limit and any(queues.values()):
        for app in sorted(queues):
            if len(chosen) >= limit:
                break
            if queues[app]:
                chosen.append(queues[app].pop(0))

    counts = {app: 0 for app in sorted(apps)}
    for window in chosen:
        counts[window.app] += 1
    return chosen, counts


def propose_candidates(
    labels: Sequence[Label],
    sentences: Sequence[Sentence],
    brief_title: str,
    brief_paragraph: str,
    clip_end_s: float | None = None,
) -> Candidates:
    """Draft must-haves from clip-relative labels, the transcript, and the brief.

    `labels` and `sentences` are already on the clip. Terms are case-insensitive
    words of at least four letters that appear in the title or first paragraph
    and again in the transcript text. Stopwords and generic task words are dropped;
    title terms come first, and at most six are kept.
    """
    must_go: list[tuple[float, float]] = []
    must_keep: list[tuple[float, float]] = []
    for item in labels:
        if item.end <= item.start:
            continue
        span = (item.start, item.end)
        if item.label == _WAITING:
            must_go.append(span)
        elif item.label in _WORK:
            must_keep.append(span)

    previous: tuple[str, ...] | None = None
    for sentence in sentences:
        words = _first_words(sentence.text)
        repeat = words is not None and words == previous
        short = sentence.end - sentence.start < _SHORT_SENTENCE_S
        if short and clip_end_s is not None and clip_end_s - sentence.end < _END_GUARD_S:
            short = False
        if (repeat or short) and sentence.end > sentence.start:
            span = (sentence.start, sentence.end)
            if span not in must_go:
                must_go.append(span)
        previous = words

    # A term heard only inside a span that must go (an ad, a wait) is not narration to keep.
    transcript = " ".join(
        sentence.text
        for sentence in sentences
        if not any(start <= sentence.start and sentence.end <= end for start, end in must_go)
    )
    must_say = _terms(brief_title, brief_paragraph, transcript)
    return Candidates(tuple(must_go), tuple(must_keep), must_say)


def validate_case(doc: dict[str, object]) -> None:
    """Reject a guide case with no must-keep moment.

    must_go may be empty: GUIDE marks waste sparsely, and silences in the output are the
    dead-air gate's job, so a window with no sure waste is still a fair case.

    A file case may leave those lists empty. Any other kind is an error.
    """
    source = doc.get("source")
    if not isinstance(source, dict):
        raise ValueError("case source is missing")
    kind = source.get("kind")
    if kind == "file":
        return
    if kind != "guide":
        raise ValueError(f"unknown case kind {kind!r}")
    if not doc.get("must_keep"):
        raise ValueError("a guide case needs a non-empty must_keep")


def ffmpeg_cut_args(url: str, start_s: float, end_s: float, dest: str) -> list[str]:
    """Argv for an input seek followed by a decode. Does not run ffmpeg.

    `-ss` and `-t` are input options, so the read starts at `start_s` and stops
    one window later. `-accurate_seek` decodes forward to that timestamp, then
    the clip is scaled to 1080p and encoded as H.264 and AAC.
    """
    if end_s <= start_s:
        raise ValueError("end_s must be after start_s")
    return [
        "ffmpeg",
        "-y",
        "-accurate_seek",
        "-ss",
        _seconds(start_s),
        "-t",
        _seconds(end_s - start_s),
        "-i",
        url,
        "-vf",
        "scale=-2:1080",
        "-c:v",
        "libx264",
        "-c:a",
        "aac",
        dest,
    ]


def _first_words(text: str) -> tuple[str, ...] | None:
    words = [word.strip("'").casefold() for word in _WORD.findall(text)]
    words = [word for word in words if word]
    if len(words) < _REPEAT_WORDS:
        return None
    return tuple(words[:_REPEAT_WORDS])


def _terms(title: str, paragraph: str, transcript: str) -> tuple[str, ...]:
    haystack = transcript.casefold()
    seen: set[str] = set()
    found: list[str] = []
    for word in _TERM.findall(f"{title}\n{paragraph}"):
        term = word.casefold()
        if term in seen or term in _STOPWORDS or term not in haystack:
            continue
        seen.add(term)
        found.append(term)
    return tuple(found[:_MAX_TERMS])


def _seconds(value: float) -> str:
    rendered = f"{value:.3f}".rstrip("0").rstrip(".")
    return rendered or "0"
