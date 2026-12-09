"""Score an edit document against a golden case. No model and no network.

Clip seconds in the case are on the case window. The document's clip `src` spans use that same clock,
which is what preprocess produces when the window is the recording.

    cd backend && uv run python ../evals/agent_eval.py ../evals/cases/<id>/case.yaml draft.json

`draft.json` is an EditDoc (`{"clips": [{"src": [start, end], ...}], "lines": [{"text": "..."}]}`).
A live turn still goes through the editor worker; this scores the document it saved.
"""

import json
import sys
from pathlib import Path
from typing import Any

sys.path[:0] = [str(Path(__file__).parent)]

from cut.select import overlap_s  # noqa: E402


def _spans(value: object) -> list[tuple[float, float]]:
    if not isinstance(value, list):
        return []
    spans: list[tuple[float, float]] = []
    for item in value:
        if isinstance(item, (list, tuple)) and len(item) == 2:
            spans.append((float(item[0]), float(item[1])))
    return spans


def _covered(span: tuple[float, float], clips: list[tuple[float, float]]) -> float:
    width = span[1] - span[0]
    if width <= 0:
        return 0.0
    return sum(overlap_s(span, clip) for clip in clips) / width


def score_draft(doc: dict[str, Any], case: dict[str, Any]) -> dict[str, Any]:
    """Keep spans stay in the cut, go spans do not, and must_say terms appear in narration."""
    clips = [
        (float(clip["src"][0]), float(clip["src"][1]))
        for clip in doc.get("clips") or []
        if isinstance(clip, dict) and isinstance(clip.get("src"), (list, tuple)) and len(clip["src"]) == 2
    ]
    said = " ".join(
        str(line.get("text") or "") for line in doc.get("lines") or [] if isinstance(line, dict)
    ).casefold()
    keep = _spans(case.get("must_keep"))
    gone = _spans(case.get("must_go"))
    terms = [str(term) for term in case.get("must_say") or []]
    keep_hit = [span for span in keep if _covered(span, clips) >= 0.5]
    go_left = [span for span in gone if _covered(span, clips) >= 0.2]
    missed = [term for term in terms if term.casefold() not in said]
    return {
        "keep": len(keep_hit) == len(keep),
        "cut": not go_left,
        "said": not missed,
        "missed_keep": [list(span) for span in keep if span not in keep_hit],
        "left_in": [list(span) for span in go_left],
        "missed_say": missed,
    }


def main() -> None:
    if len(sys.argv) != 3:
        raise SystemExit("usage: agent_eval.py CASE.yaml DRAFT.json")
    case = json.loads(Path(sys.argv[1]).read_text()) if sys.argv[1].endswith(".json") else None
    if case is None:
        import yaml

        case = yaml.safe_load(Path(sys.argv[1]).read_text())
    doc = json.loads(Path(sys.argv[2]).read_text())
    result = score_draft(doc, case)
    print(json.dumps(result, indent=2))
    if not (result["keep"] and result["cut"] and result["said"]):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
