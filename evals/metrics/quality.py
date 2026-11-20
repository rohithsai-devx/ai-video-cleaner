"""Three GEval scores. deepeval is imported only when a judge was not injected."""

import json
import os
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

JUDGE_MODEL = "gpt-6-luna"

CRITERIA: dict[str, str] = {
    "picture": "Each line describes the picture in its own row. A line about another row scores down.",
    "natural": "The narration sounds like a person explaining the task, not a stack of labels.",
    "invented": (
        "Numbers, names, UI labels and outcomes appear in the transcript or the scene text. "
        "A claim in neither scores down."
    ),
}


@dataclass(frozen=True)
class QualityInput:
    """What the judge sees: plays rows, notes, and the transcript, plus the script as the output."""

    case_id: str
    plays: Sequence[dict[str, Any]]
    notes: str
    transcript: str
    script_text: str


Judge = Callable[[QualityInput], tuple[float, float, float]]


Scores = dict[str, float | None]


def score_case(item: QualityInput, judge: Judge | None = None) -> Scores:
    """Picture, natural, and invented. An injected judge is used as-is and deepeval stays unimported.

    A GEval metric that errors or returns nothing is recorded as a missing score (None).
    """
    if judge is not None:
        picture, natural, invented = judge(item)
        return {"picture": float(picture), "natural": float(natural), "invented": float(invented)}
    return _score_with_geval(item)


def missing_scores() -> Scores:
    return dict.fromkeys(CRITERIA)


def _score_with_geval(item: QualityInput) -> Scores:
    os.environ["DEEPEVAL_TELEMETRY_OPT_OUT"] = "1"
    if not os.environ.get("OPENAI_API_KEY"):
        key = _settings_openai_key()
        if key:
            os.environ["OPENAI_API_KEY"] = key
    # deepeval is added per run (uv run --with), not a backend dependency.
    from deepeval.metrics import GEval  # pyright: ignore[reportMissingImports]
    from deepeval.test_case import (  # pyright: ignore[reportMissingImports]
        LLMTestCase,
        SingleTurnParams,
    )

    test_case = LLMTestCase(input=_render_input(item), actual_output=item.script_text)
    scores = missing_scores()
    for name, criteria in CRITERIA.items():
        try:
            metric = GEval(
                name=name,
                criteria=criteria,
                evaluation_params=[SingleTurnParams.INPUT, SingleTurnParams.ACTUAL_OUTPUT],
                model=JUDGE_MODEL,
                async_mode=False,
            )
            metric.measure(test_case, _show_indicator=False)
        except Exception as exc:  # noqa: BLE001 - a judge failure is a missing score, never a crash
            # Say why: a bad key or model name would otherwise blank every score silently.
            print(f"judge {name} failed: {type(exc).__name__}: {exc}", file=sys.stderr)
            continue
        if metric.score is not None:
            scores[name] = float(metric.score)
    return scores


def _settings_openai_key() -> str:
    """The judge's key from backend settings (env, then backend/.env); empty when unavailable."""
    try:
        from app.shared.config import get_settings

        return get_settings().openai_api_key.get_secret_value()
    except Exception:  # noqa: BLE001 - settings need DB urls the eval run may not set
        return ""


def _render_input(item: QualityInput) -> str:
    payload = {"plays": list(item.plays), "notes": item.notes, "transcript": item.transcript}
    return json.dumps(payload, indent=2, ensure_ascii=False)
