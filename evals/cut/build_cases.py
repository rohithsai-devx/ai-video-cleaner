"""Build the GUIDE case set from a metadata dir: pick windows, cut clips, write case.yaml.

Usage (from ``backend/``, after ``hf download kixlab/GuideBench --repo-type dataset
--local-dir <dir> --exclude "*.mp4"``)::

    uv run python ../evals/cut/build_cases.py <dir> [--limit 24] [--no-cut] [--draft]

The cut reads each clip straight from the public URL with ffmpeg. ``--draft`` adds one
model call per case that may merge or drop candidates; it never adds a span or a term.
"""

import argparse
import csv
import json
import re
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    # evals/ for cut/metrics/harness; backend/ for app (backend is not an installed package).
    _ROOT = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(_ROOT), str(_ROOT.parent / "backend")]

import yaml

from cut.select import (
    Candidates,
    Label,
    Sentence,
    Window,
    best_window,
    ffmpeg_cut_args,
    pick_set,
    propose_candidates,
    shift_overlap,
    strip_crlf,
    validate_case,
)

_EVALS = Path(__file__).resolve().parents[1]
_LICENSE = "KIXLAB GuideBench, CC BY 4.0, https://huggingface.co/datasets/kixlab/GuideBench"
_FIX_OPTIONS = {"pauses": True, "filler": True, "retakes": True, "slow_parts": True}
_DRAFT_MODEL = "gpt-6-luna"
# A label the window clips below this length is dropped, not proposed as a must-have.
_MIN_SLIVER_S = 1.0
# GUIDE task files are ``<App>_<Group>_Task_<N>.md``; the app may contain "_" (Google_Sheets).
# Video ids extend that stem: ``Google_Sheets_A_Task_1_8_12_2025_10_24_06``.
_TASK_FILE = re.compile(r"^(?P<stem>(?P<app>.+)_[A-Z]_Task_\d+)\.md$")

Cutter = Callable[[list[str]], object]
Drafter = Callable[[dict[str, Any]], Mapping[str, Any]]


class Brief:
    """One task file: its stem, the app it names, its title, and its first paragraph."""

    def __init__(self, app: str, title: str, paragraph: str, text: str, stem: str = "") -> None:
        self.stem = stem
        self.app = app
        self.title = title
        self.paragraph = paragraph
        self.text = text


def read_urls(path: Path) -> dict[str, str]:
    """``video_id -> url`` from ``video_urls.csv``. CR is stripped from every cell.

    The id is the ``video_id``/``id`` column when present, else the URL's file stem.
    """
    raw = path.read_bytes().decode("utf-8-sig")
    rows = [[strip_crlf(cell).strip() for cell in row] for row in csv.reader(raw.splitlines())]
    rows = [row for row in rows if any(row)]
    if not rows:
        return {}
    header = [cell.casefold() for cell in rows[0]]
    has_header = not any(cell.startswith("http") for cell in rows[0])
    id_col = next((header.index(name) for name in ("video_id", "id") if has_header and name in header), None)
    found: dict[str, str] = {}
    for row in rows[1:] if has_header else rows:
        url = next((cell for cell in row if cell.startswith("http")), None)
        if url is None:
            continue
        video_id = row[id_col] if id_col is not None and id_col < len(row) else Path(url).stem
        found[str(video_id)] = url
    return found


def read_labels(path: Path) -> dict[str, list[Label]]:
    """Taxonomy labels grouped by video id, on the full video."""
    grouped: dict[str, list[Label]] = {}
    for row in json.loads(path.read_text(encoding="utf-8")):
        label = Label(float(row["start_time"]), float(row["end_time"]), str(row["label"]))
        grouped.setdefault(str(row["video_id"]), []).append(label)
    return grouped


def read_transcript(path: Path) -> list[Sentence]:
    if not path.is_file():
        return []
    rows = json.loads(path.read_text(encoding="utf-8"))
    return [Sentence(float(row["start"]), float(row["end"]), str(row["sentence"])) for row in rows]


def read_briefs(tasks: Path) -> list[Brief]:
    """Task briefs in sorted file order, so the first app citing a video wins."""
    briefs: list[Brief] = []
    for path in sorted(tasks.glob("*.md")):
        match = _TASK_FILE.match(path.name)
        if match is None:
            continue
        text = path.read_text(encoding="utf-8")
        title, paragraph = _title_and_paragraph(text)
        briefs.append(Brief(match["app"].replace("_", " "), title, paragraph, text, match["stem"]))
    return briefs


def brief_for(video_id: str, briefs: Sequence[Brief]) -> Brief | None:
    """The brief whose file stem prefixes ``video_id`` (``Canva_A_Task_1`` -> ``Canva_A_Task_1_8_1``).

    GUIDE briefs never cite video ids; the id itself names its task file.
    """
    matches = [brief for brief in briefs if video_id.startswith(f"{brief.stem}_")]
    return max(matches, key=lambda brief: len(brief.stem), default=None)


def clip_candidates(
    window: Window, labels: Sequence[Label], sentences: Sequence[Sentence], brief: Brief
) -> Candidates:
    """Labels and sentences shifted onto the clip, then the code's candidate lists."""
    shifted_labels: list[Label] = []
    for item in labels:
        span = shift_overlap(item.start, item.end, window.start_s, window.end_s)
        if span is None:
            continue
        # A label the window cut down to a sliver says little about the clip: drop it.
        clipped = span[1] - span[0] < item.end - item.start
        if clipped and span[1] - span[0] < _MIN_SLIVER_S:
            continue
        shifted_labels.append(Label(span[0], span[1], item.label))
    shifted_sentences: list[Sentence] = []
    for sentence in sentences:
        # Only sentences wholly inside the window: one clipped at a boundary would look shorter
        # than it is and be proposed as a too-short must_go span.
        if sentence.start < window.start_s or sentence.end > window.end_s:
            continue
        span = shift_overlap(sentence.start, sentence.end, window.start_s, window.end_s)
        if span is not None:
            shifted_sentences.append(Sentence(span[0], span[1], sentence.text))
    return propose_candidates(
        shifted_labels,
        shifted_sentences,
        brief.title,
        brief.paragraph,
        clip_end_s=window.end_s - window.start_s,
    )


def apply_draft(candidates: Candidates, reply: Mapping[str, Any]) -> Candidates:
    """Keep only what the model returned inside the candidates: no new span or term survives."""
    return Candidates(
        _inside(reply.get("must_go"), candidates.must_go),
        _inside(reply.get("must_keep"), candidates.must_keep),
        tuple(term for term in _strings(reply.get("must_say")) if term in candidates.must_say),
    )


def case_id(window: Window) -> str:
    app = re.sub(r"[^a-z0-9]+", "-", window.app.casefold()).strip("-")
    return f"{app}-{window.video_id}-{int(window.start_s)}"


def case_doc(window: Window, url: str, brief: Brief, found: Candidates) -> dict[str, Any]:
    return {
        "id": case_id(window),
        "source": {
            "kind": "guide",
            "video_id": window.video_id,
            "app": brief.app,
            "url": url,
            "start_s": _num(window.start_s),
            "end_s": _num(window.end_s),
            "license": _LICENSE,
        },
        "intent": f"A short walkthrough of the task: {brief.title}"
        if brief.title
        else "A short walkthrough.",
        "voice": "ai",
        "fix_options": dict(_FIX_OPTIONS),
        "must_go": [[_num(a), _num(b)] for a, b in found.must_go],
        "must_keep": [[_num(a), _num(b)] for a, b in found.must_keep],
        "must_say": list(found.must_say),
        "notes": "Cut the waiting and the restarts; keep the work and the checks.",
    }


def build(
    guide: Path,
    *,
    evals_root: Path = _EVALS,
    limit: int = 24,
    cut: Cutter | None = None,
    drafter: Drafter | None = None,
) -> list[str]:
    """Write every selected case and the manifest. Returns the case ids written, in set order.

    ``cut`` receives each ffmpeg argv (None skips cutting). ``drafter`` is the optional
    model step; tests inject a fake. A case that fails ``validate_case`` is skipped.
    """
    urls = read_urls(guide / "videos" / "video_urls.csv")
    labels = read_labels(guide / "annotations" / "1_taxonomy_annotations.json")
    briefs = read_briefs(guide / "tasks")

    per_app: dict[str, list[Window]] = {}
    found_briefs: dict[str, Brief] = {}
    transcripts: dict[str, list[Sentence]] = {}
    for video_id in sorted(set(urls) & set(labels)):
        brief = brief_for(video_id, briefs)
        if brief is None:
            continue
        sentences = read_transcript(guide / "transcriptions" / f"transcripts_{video_id}.json")
        duration = max([item.end for item in labels[video_id]] + [item.end for item in sentences])
        window = best_window(labels[video_id], duration, video_id=video_id, sentences=sentences)
        per_app.setdefault(brief.app, [])
        if window is None:
            continue
        per_app[brief.app].append(window)
        found_briefs[video_id] = brief
        transcripts[video_id] = sentences

    chosen, counts = pick_set(per_app, limit=limit)
    short = [app for app, count in counts.items() if count < 2]
    if short:
        print(f"apps with fewer than 2 cases: {', '.join(short)}", file=sys.stderr)

    written: list[str] = []
    for window in chosen:
        brief = found_briefs[window.video_id]
        code = clip_candidates(window, labels[window.video_id], transcripts[window.video_id], brief)
        found = code
        try:
            if drafter is not None:
                found = apply_draft(code, drafter(_draft_payload(window, brief, code)))
            doc = case_doc(window, urls[window.video_id], brief, found)
            validate_case(doc)
            if cut is not None:
                dest = evals_root / "data" / "clips" / f"{doc['id']}.mp4"
                dest.parent.mkdir(parents=True, exist_ok=True)
                cut(ffmpeg_cut_args(urls[window.video_id], window.start_s, window.end_s, str(dest)))
        except Exception as exc:  # noqa: BLE001 - one bad case (cut, draft, validation) skips only itself
            print(f"skip {case_id(window)}: {type(exc).__name__}: {exc}", file=sys.stderr)
            continue
        case_dir = evals_root / "cases" / doc["id"]
        case_dir.mkdir(parents=True, exist_ok=True)
        (case_dir / "case.yaml").write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
        (case_dir / "candidates.json").write_text(json.dumps(_candidates_json(code), indent=2) + "\n")
        written.append(doc["id"])

    _write_manifest(evals_root / "manifest.yaml", written)
    return written


def run_ffmpeg(argv: list[str]) -> None:
    subprocess.run(argv, check=True)


def openai_drafter() -> Drafter:
    """The live drafting call: one ``gpt-6-luna`` JSON reply per case. Built only behind ``--draft``."""
    import httpx

    from app.shared.config import get_settings

    settings = get_settings()
    key = settings.openai_api_key.get_secret_value()
    base = settings.openai_base_url.rstrip("/")

    def draft(payload: dict[str, Any]) -> Mapping[str, Any]:
        response = httpx.post(
            f"{base}/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            json={
                "model": _DRAFT_MODEL,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": _DRAFT_PROMPT},
                    {"role": "user", "content": json.dumps(payload)},
                ],
            },
            timeout=60,
        )
        response.raise_for_status()
        return json.loads(response.json()["choices"][0]["message"]["content"])

    return draft


_DRAFT_PROMPT = (
    "You turn candidate must-haves for a screen-recording eval case into final lists. "
    "Reply with JSON {must_go, must_keep, must_say}. Spans are [start, end] clip seconds. "
    "You may merge overlapping spans and drop a candidate that is clearly the wrong label, "
    "and drop a term that is only a filename or URL. Never add a span outside the candidates "
    "or a term that is not a candidate. Keep at least one must_go and one must_keep."
)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("guide", type=Path, help="GUIDE metadata dir (no .mp4 files needed)")
    parser.add_argument("--limit", type=int, default=24)
    parser.add_argument("--no-cut", action="store_true", help="write case files only; skip ffmpeg")
    parser.add_argument("--draft", action="store_true", help=f"one {_DRAFT_MODEL} call per case")
    args = parser.parse_args(argv)
    if not (args.guide / "videos" / "video_urls.csv").is_file():
        parser.error(f"{args.guide} is not a GUIDE metadata dir")
    written = build(
        args.guide,
        limit=args.limit,
        cut=None if args.no_cut else run_ffmpeg,
        drafter=openai_drafter() if args.draft else None,
    )
    print(f"wrote {len(written)} cases")
    return 0


def _title_and_paragraph(text: str) -> tuple[str, str]:
    """The bodies of the first two sections: GUIDE briefs are ``### Task Goal`` then
    ``### Goal Description``, so headings are labels and the bodies carry the words."""
    bodies: list[str] = []
    current: list[str] | None = None
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            current = []
            bodies.append("")
            continue
        if current is None:  # text before any heading is its own section
            current = []
            bodies.append("")
        current.append(line.strip())
        bodies[-1] = " ".join(part for part in current if part)
    sections = [body for body in bodies if body]
    return (sections[0] if sections else ""), (sections[1] if len(sections) > 1 else "")


def _inside(value: Any, allowed: Sequence[tuple[float, float]]) -> tuple[tuple[float, float], ...]:
    union = _merge(allowed)
    kept: list[tuple[float, float]] = []
    for item in value if isinstance(value, list) else []:
        if not (isinstance(item, (list, tuple)) and len(item) == 2):
            continue
        try:
            start, end = float(item[0]), float(item[1])
        except (TypeError, ValueError):
            continue
        if end > start and any(a <= start and end <= b for a, b in union):
            kept.append((start, end))
    return tuple(kept)


def _merge(spans: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
    merged: list[tuple[float, float]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _strings(value: Any) -> list[str]:
    return [str(item).casefold() for item in value] if isinstance(value, list) else []


def _draft_payload(window: Window, brief: Brief, found: Candidates) -> dict[str, Any]:
    return {"case_id": case_id(window), "brief": {"title": brief.title, "paragraph": brief.paragraph}} | (
        _candidates_json(found)
    )


def _candidates_json(found: Candidates) -> dict[str, Any]:
    return {
        "must_go": [list(span) for span in found.must_go],
        "must_keep": [list(span) for span in found.must_keep],
        "must_say": list(found.must_say),
    }


def _write_manifest(path: Path, ids: list[str]) -> None:
    body: dict[str, Any] = {}
    if path.is_file():
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            body = loaded
    body.setdefault("set", "guide-v1")
    body["cases"] = ids
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(body, sort_keys=False), encoding="utf-8")


def _num(value: float) -> float | int:
    rounded = round(float(value), 3)
    return int(rounded) if rounded.is_integer() else rounded


if __name__ == "__main__":
    raise SystemExit(main())
