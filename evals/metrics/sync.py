"""Does the narration name what is on screen when it is said? Pure scoring, no I/O.

Inputs come from the rendered video only, never from the plan that made it:

- ``words``: the render's own speech, transcribed with word times.
- ``frames``: one label per second of picture (frame ``k`` stands for ``[k, k+1)``). ``change`` is
  what visibly changed since the previous frame that a narrator could name, or empty.
- ``mentions``: each on-screen thing a sentence names, the words that name it, and the seconds
  where a vision model saw it. Code does all the timing.

Scores:

- **precision**: of the named things that are visible somewhere, the share visible within
  ``TOL_S`` of being said.
- **strict_precision**: the same hits over every mention, so a thing never seen counts as a miss.
- **recall**: of the visible changes, the share a mention is said within
  ``[t - TOL_S, t + NARRATE_S]``.
- **mean_miss**: the average size of the misses (``|offset| > TOL_S``). The median offset is
  usually 0, because most mentions land inside a visible run, so it hides how far off the misses are.
- **offset**: said time minus the nearest visible run (0 inside it; negative = the voice is ahead of
  the picture, positive = the picture has already gone). ``ahead`` and ``behind`` count mentions off
  by more than ``TOL_S``. A mention with no yes inside its window is ``unseen``.
"""

import re
import statistics
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field

from app.contracts.pipeline import Word

TOL_S = 1.0  # a viewer forgives about a second between hearing a thing and seeing it
NARRATE_S = 4.0  # a change counts as narrated when a mention is said by this long after it
WINDOW_S = 8  # visibility looks this far either side of the moment a thing is said
_CHANGE_GAP_S = 2  # consecutive changes closer than this are one change, at the first second
_END = re.compile(r"[.!?]$")


@dataclass(frozen=True)
class Sentence:
    text: str
    words: list[Word]

    @property
    def start(self) -> float:
        return self.words[0].start


@dataclass(frozen=True)
class FrameLabel:
    t: int
    screen: str
    visible: list[str] = field(default_factory=lambda: [])
    change: str = ""


@dataclass(frozen=True)
class Mention:
    sentence: int
    phrase: str
    visible_s: list[int]


@dataclass(frozen=True)
class Placed:
    mention: Mention
    said_at: float
    offset: float | None  # None: never visible in the window


@dataclass(frozen=True)
class Change:
    t: int
    what: str


@dataclass(frozen=True)
class SyncScore:
    precision: float | None
    strict_precision: float | None
    recall: float | None
    median_offset: float | None
    mean_miss: float | None
    mentions: int
    unseen: int
    ahead: int
    behind: int
    changes: int
    changes_named: int
    placed: list[Placed]


def sentences(words: Sequence[Word]) -> list[Sentence]:
    """Split the transcript at sentence-ending punctuation."""
    out: list[Sentence] = []
    current: list[Word] = []
    for word in words:
        current.append(word)
        if _END.search(word.w.strip()):
            out.append(Sentence(" ".join(w.w.strip() for w in current), current))
            current = []
    if current:
        out.append(Sentence(" ".join(w.w.strip() for w in current), current))
    return out


def _tokens(text: str) -> list[str]:
    """Lower-cased words with punctuation and symbols dropped. Any script: the voice may be Hindi."""
    out: list[str] = []
    for piece in text.lower().split():
        word = "".join(c for c in piece if not unicodedata.category(c).startswith(("P", "S")))
        if word:
            out.append(word)
    return out


def said_at(sentence: Sentence, phrase: str) -> float:
    """Start time of the phrase's first words inside the sentence; the sentence start if not found."""
    want = _tokens(phrase)
    tokens = [(_tokens(w.w), w) for w in sentence.words]
    flat = [(tok, w) for toks, w in tokens for tok in toks]
    if not want or not flat:
        return sentence.start
    for size in range(min(len(want), 3), 0, -1):
        head = want[:size]
        for i in range(len(flat) - size + 1):
            if [tok for tok, _ in flat[i : i + size]] == head:
                return flat[i][1].start
    return sentence.start


def _runs_of(seconds: Sequence[int]) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    for s in sorted(set(seconds)):
        if runs and s == runs[-1][1]:
            runs[-1] = (runs[-1][0], s + 1)
        else:
            runs.append((s, s + 1))
    return runs


def offset(at: float, visible_s: Sequence[int]) -> float | None:
    """0 inside a visible run, else the signed distance to the nearest one."""
    best: float | None = None
    for start, end in _runs_of(visible_s):
        d = 0.0 if start <= at < end else (at - start if at < start else at - end)
        if best is None or abs(d) < abs(best):
            best = d
    return best


def changes_of(frames: Sequence[FrameLabel]) -> list[Change]:
    """Non-empty changes, merged when consecutive ones are less than ``_CHANGE_GAP_S`` apart."""
    merged: list[Change] = []
    last_raw: int | None = None
    for frame in sorted(frames, key=lambda item: item.t):
        what = frame.change.strip()
        if not what:
            continue
        if last_raw is not None and frame.t - last_raw < _CHANGE_GAP_S:
            last_raw = frame.t
            continue
        merged.append(Change(frame.t, what))
        last_raw = frame.t
    return merged


def score(sents: Sequence[Sentence], frames: Sequence[FrameLabel], mentions: Sequence[Mention]) -> SyncScore:
    placed: list[Placed] = []
    for mention in mentions:
        if not 0 <= mention.sentence < len(sents):
            continue
        at = said_at(sents[mention.sentence], mention.phrase)
        placed.append(Placed(mention, at, offset(at, mention.visible_s)))
    seen = [item for item in placed if item.offset is not None]
    offsets = [item.offset for item in seen if item.offset is not None]
    hits = sum(1 for item in offsets if abs(item) <= TOL_S)
    misses = [abs(item) for item in offsets if abs(item) > TOL_S]
    changes = changes_of(frames)
    named = sum(
        1
        for change in changes
        if any(change.t - TOL_S <= item.said_at <= change.t + NARRATE_S for item in placed)
    )
    return SyncScore(
        precision=hits / len(offsets) if offsets else None,
        strict_precision=hits / len(placed) if placed else None,
        recall=named / len(changes) if changes else None,
        median_offset=statistics.median(offsets) if offsets else None,
        mean_miss=statistics.fmean(misses) if misses else None,
        mentions=len(placed),
        unseen=len(placed) - len(seen),
        ahead=sum(1 for item in offsets if item < -TOL_S),
        behind=sum(1 for item in offsets if item > TOL_S),
        changes=len(changes),
        changes_named=named,
        placed=placed,
    )
