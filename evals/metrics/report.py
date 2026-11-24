"""Write the eval report. Quality scores are averaged and never flip the pass bit."""

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from app.contracts.pipeline import EditPlan
from app.runs.checks import plays
from metrics.cost import price_calls
from metrics.gates import CODE_GATES, CaseInput, GateResult, evaluate
from metrics.quality import Judge, QualityInput, Scores, missing_scores, score_case

_GUARD_NAMES = ("freeze", "dead_air", "loudness", "repeated_phrase")
_MUST_NAMES = ("must_go", "must_keep", "must_say")
_QUALITY_NAMES = ("picture", "natural", "invented")
# Pass rates also reported over auto-rendered cases only: what users get without a review.
_AUTO_NAMES = ("delivery", *_GUARD_NAMES)
AUTO_RENDERED = "auto_rendered"
SENT_TO_REVIEW = "sent_to_review"


def write_report(
    cases: Sequence[CaseInput],
    dest: Path,
    *,
    judge: Judge | None = None,
) -> dict[str, Any]:
    """Write JSON and a markdown twin. Prints deltas when ``baseline.json`` sits beside ``dest``."""
    return write_repeated_report([cases], dest, judge=judge)


def write_repeated_report(
    runs: Sequence[Sequence[CaseInput]],
    dest: Path,
    *,
    judge: Judge | None = None,
) -> dict[str, Any]:
    """Write one report over N runs of the same set. Gate pass rates become mean/min/max across runs."""
    if dest.name.casefold() == "baseline.json":
        raise ValueError("refusing to overwrite baseline.json")
    body = build_repeated_report(runs, judge=judge)
    baseline_path = dest.parent / "baseline.json"
    deltas = _deltas(body, _read_json(baseline_path)) if baseline_path.is_file() else None
    if deltas is not None:
        _print_deltas(deltas)
    body["deltas"] = deltas
    dest.parent.mkdir(parents=True, exist_ok=True)
    _write_json(dest, body)
    dest.with_suffix(".md").write_text(_markdown(body), encoding="utf-8")
    return body


def build_report(cases: Sequence[CaseInput], *, judge: Judge | None = None) -> dict[str, Any]:
    return build_repeated_report([cases], judge=judge)


def build_repeated_report(
    runs: Sequence[Sequence[CaseInput]], *, judge: Judge | None = None
) -> dict[str, Any]:
    if not runs:
        raise ValueError("at least one run is required")
    per_run = [
        [{**_case_record(case, judge), "repeat": index} for case in run]
        for index, run in enumerate(runs, start=1)
    ]
    records = [record for run in per_run for record in run]
    aggregate = _aggregate(records)
    aggregate.update(_repeat_rates(per_run))
    return {"cases": records, "aggregate": aggregate}


def _repeat_rates(per_run: Sequence[Sequence[Mapping[str, Any]]]) -> dict[str, Any]:
    """Each gate's pass rate per run, then mean/min/max across runs. ``pass_rate`` becomes the mean."""
    rates = [_pass_rates(run, CODE_GATES) for run in per_run]
    spread = {name: _spread([rate[name] for rate in rates]) for name in CODE_GATES}
    # Counts and sums are per run, so a 3-run report compares with a 1-run baseline.
    singles = [_aggregate(run) for run in per_run]
    per_run_mean = {
        name: _mean([float(single[name]) for single in singles])
        for name in ("auto_rendered", "total_rounds", "usd")
    }
    return {
        "repeats": len(per_run),
        "pass_rate": {name: row["mean"] for name, row in spread.items()},
        "pass_rate_repeats": spread,
        **per_run_mean,
        "all_gates_passed": _spread([float(sum(bool(r["passed"]) for r in run)) for run in per_run]),
    }


def _spread(values: Sequence[float | None]) -> dict[str, float | None]:
    present = [value for value in values if value is not None]
    if not present:
        return {"mean": None, "min": None, "max": None}
    return {"mean": _mean(present), "min": min(present), "max": max(present)}


def _case_record(case: CaseInput, judge: Judge | None) -> dict[str, Any]:
    verdict = evaluate(case)
    by_name = {gate.name: gate for gate in verdict.gates}
    quality, quality_error = _quality(case, judge) if case.script is not None else (None, None)
    rounds = {str(node): len(attempts) for node, attempts in case.attempts_log.items()}
    priced = price_calls(list(case.calls))
    output_s = verdict.output_s
    raw_s = verdict.raw_s
    ratio = output_s / raw_s if output_s is not None and raw_s > 0 else None
    record: dict[str, Any] = {
        "id": case.case_id,
        "outcome": AUTO_RENDERED if case.accepted else SENT_TO_REVIEW,
        "passed": verdict.passed,
        "first_failed": verdict.first_failed,
        "would_block": verdict.would_block,
        "failed_checks": list(case.failed_checks),
        "output_s": output_s,
        "raw_s": raw_s,
        "output_over_raw": ratio,
        "longest_freeze_s": verdict.longest_freeze_s,
        "freezedetect_s": verdict.freezedetect_s,
        "rounds": rounds,
        "calls_by_model": priced.calls_by_model,
        "usd": priced.usd,
        "usd_by_model": priced.usd_by_model,
        "quality": quality,
        "delivery": _public(by_name["delivery"]),
        "guards": {name: _public(by_name[name]) for name in _GUARD_NAMES},
        "must_haves": {name: _public(by_name[name]) for name in _MUST_NAMES},
    }
    if quality_error is not None:
        record["quality_error"] = quality_error
    if priced.has_gemma:
        record["gemma_usd"] = None
    return record


def _quality(case: CaseInput, judge: Judge | None) -> tuple[Scores, str | None]:
    """Score one case. Any judge error becomes missing scores, so the report still writes."""
    assert case.script is not None
    try:
        rows = plays(
            case.script,
            case.plan or EditPlan(entries=[]),
            case.seg_contexts,
            case.scenes,
            case.clip_seconds,
            segments=case.segments,
            drops=case.drops,
        )
        item = QualityInput(
            case_id=case.case_id,
            plays=rows,
            notes=case.notes,
            transcript=case.transcript,
            script_text="\n".join(case.texts),
        )
        return score_case(item, judge), None
    except Exception as exc:  # noqa: BLE001 - quality never crashes the report
        return missing_scores(), f"{type(exc).__name__}: {exc}"


def _aggregate(records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    count = len(records)
    auto = [record for record in records if record.get("outcome") == AUTO_RENDERED]
    pass_rate = _pass_rates(records, CODE_GATES)
    ratios = [float(record["output_over_raw"]) for record in records if record["output_over_raw"] is not None]
    freezes = [float(record["longest_freeze_s"]) for record in records]
    rounds = sum(sum(record["rounds"].values()) for record in records)
    usd = sum(float(record["usd"]) for record in records)
    has_gemma = any("gemma_usd" in record for record in records)
    quality = {name: _quality_mean(records, name) for name in _QUALITY_NAMES}
    body: dict[str, Any] = {
        "pass_rate": pass_rate,
        "auto_rendered": len(auto),
        "review_rate": (count - len(auto)) / count if count else None,
        "pass_rate_auto_rendered": _pass_rates(auto, _AUTO_NAMES),
        "mean_output_over_raw": _mean(ratios),
        "worst_freeze_s": max(freezes) if freezes else None,
        "total_rounds": rounds,
        "usd": usd,
        "quality": quality,
        "worst_cases": [_worst_row(record) for record in _worst(records)],
    }
    if has_gemma:
        body["gemma_usd"] = None
    return body


def _pass_rates(records: Sequence[Mapping[str, Any]], names: Sequence[str]) -> dict[str, float | None]:
    """Pass rate per gate over the records where it applies. An n/a gate is left out of the denominator."""
    rates: dict[str, float | None] = {}
    for name in names:
        applied = [record for record in records if _gate_status(record, name) != "n/a"]
        passed = sum(1 for record in applied if _gate_status(record, name) == "pass")
        rates[name] = passed / len(applied) if applied else None
    return rates


def _quality_mean(records: Sequence[Mapping[str, Any]], name: str) -> float | None:
    """Delivery failures stay out. Guard failures with a script stay in."""
    scores = [
        float(record["quality"][name])
        for record in records
        if record["quality"] is not None
        and record["quality"].get(name) is not None
        and _gate_passed(record, "delivery")
    ]
    return _mean(scores)


def _worst(records: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    def key(record: Mapping[str, Any]) -> tuple[int, float, str]:
        failed = record["first_failed"]
        index = (
            CODE_GATES.index(failed) if isinstance(failed, str) and failed in CODE_GATES else len(CODE_GATES)
        )
        return (index, -float(record["longest_freeze_s"]), str(record["id"]))

    return sorted(records, key=key)[:3]


def _worst_row(record: Mapping[str, Any]) -> dict[str, Any]:
    failed = record["first_failed"]
    line = f"{record['id']}: passed" if failed is None else f"{record['id']}: {failed}"
    return {
        "id": record["id"],
        "first_failed": failed,
        "longest_freeze_s": record["longest_freeze_s"],
        "line": line,
    }


def _gate_status(record: Mapping[str, Any], name: str) -> str:
    if name == "delivery":
        return str(record["delivery"]["status"])
    group = "guards" if name in _GUARD_NAMES else "must_haves"
    return str(record[group][name]["status"])


def _gate_passed(record: Mapping[str, Any], name: str) -> bool:
    return _gate_status(record, name) == "pass"


def _public(gate: GateResult) -> dict[str, Any]:
    return {"passed": gate.passed, "status": gate.status, "detail": gate.detail}


def _mean(values: Sequence[float]) -> float | None:
    if not values:
        return None
    return sum(values) / len(values)


def _deltas(current: Mapping[str, Any], baseline: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    current_agg = _object(current.get("aggregate"))
    baseline_agg = _object(baseline.get("aggregate"))
    rows: dict[str, dict[str, Any]] = {}
    for name in CODE_GATES:
        rows[f"pass_rate.{name}"] = _delta(
            _nested(current_agg, "pass_rate", name), _nested(baseline_agg, "pass_rate", name)
        )
    for name in ("mean_output_over_raw", "worst_freeze_s", "total_rounds", "usd"):
        rows[name] = _delta(current_agg.get(name), baseline_agg.get(name))
    for name in _QUALITY_NAMES:
        rows[f"quality.{name}"] = _delta(
            _nested(current_agg, "quality", name), _nested(baseline_agg, "quality", name)
        )
    return rows


def _object(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    return {str(key): item for key, item in value.items()}


def _nested(body: Mapping[str, Any], group: str, name: str) -> Any:
    section = body.get(group)
    if not isinstance(section, dict):
        return None
    return section.get(name)


def _delta(current: Any, baseline: Any) -> dict[str, Any]:
    if _is_number(current) and _is_number(baseline):
        return {"baseline": baseline, "current": current, "delta": current - baseline}
    return {"baseline": baseline, "current": current, "delta": None}


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _print_deltas(deltas: Mapping[str, Mapping[str, Any]]) -> None:
    print("baseline deltas")
    for name, row in deltas.items():
        print(f"{name}: {row['baseline']} -> {row['current']} ({row['delta']})")


def _markdown(body: Mapping[str, Any]) -> str:
    aggregate = body["aggregate"]
    lines = ["# Eval report", ""]
    deltas = body.get("deltas")
    if isinstance(deltas, dict):
        lines.extend(["## Baseline deltas", ""])
        for name, row in deltas.items():
            lines.append(f"- {name}: {row['baseline']} -> {row['current']} ({row['delta']})")
        lines.append("")
    review_rate = aggregate.get("review_rate")
    auto_rates = aggregate.get("pass_rate_auto_rendered") or {}
    if review_rate is not None:
        lines.extend(
            [
                f"Auto-rendered: {aggregate.get('auto_rendered')}; review rate: {_fmt(review_rate)}",
                "",
            ]
        )
    lines.extend(["| Gate | Pass rate (all) | Pass rate (auto-rendered) |", "| --- | --- | --- |"])
    repeats = int(aggregate.get("repeats", 1))
    spread = aggregate.get("pass_rate_repeats") or {}
    for name, rate in aggregate["pass_rate"].items():
        auto = _fmt(auto_rates[name]) if name in auto_rates else "-"
        row = spread.get(name) or {}
        cell = _fmt(rate)
        if repeats > 1 and row.get("mean") is not None:
            cell = f"{_fmt(row['mean'])} (min {_fmt(row['min'])}, max {_fmt(row['max'])}; {repeats} runs)"
        lines.append(f"| {name} | {cell} | {auto} |")
    lines.extend(
        [
            "",
            f"Mean output/raw: {_fmt(aggregate['mean_output_over_raw'])}",
            f"Worst freeze_s: {_fmt(aggregate['worst_freeze_s'])}",
            f"Total rounds: {aggregate['total_rounds']}",
            f"USD: {_fmt(aggregate['usd'], 4)}",
        ]
    )
    if "gemma_usd" in aggregate:
        lines.append("Gemma USD: blank")
    quality = aggregate["quality"]
    rendered = ", ".join(f"{name} {_fmt(quality[name])}" for name in _QUALITY_NAMES)
    lines.extend(["", f"Quality means: {rendered}", "", "## Worst cases", ""])
    for row in aggregate["worst_cases"]:
        lines.append(f"- {row['line']}")
    for record in body["cases"]:
        lines.extend(["", f"## {record['id']}", ""])
        lines.append(f"- outcome: {str(record.get('outcome', 'unknown')).replace('_', ' ')}")
        lines.append(f"- passed: {str(record['passed']).lower()}")
        lines.append(f"- first failed gate: {record['first_failed'] or 'none'}")
        lines.append(f"- would_block: {str(record['would_block']).lower()}")
        lines.append(f"- failed checks: {', '.join(record['failed_checks']) or 'none'}")
        output = _fmt(record["output_s"])
        raw = _fmt(record["raw_s"])
        lines.append(f"- output/raw: {output}/{raw} = {_fmt(record['output_over_raw'])}")
        lines.append(f"- longest freeze_s: {_fmt(record['longest_freeze_s'])}")
        lines.append(f"- freezedetect_s: {_fmt(record['freezedetect_s'])}")
        lines.append(f"- rounds: {_compact(record['rounds'])}")
        lines.append(f"- calls: {_compact(record['calls_by_model'])}")
        lines.append(f"- usd: {_fmt(record['usd'], 4)}")
        if "gemma_usd" in record:
            lines.append("- gemma usd: blank")
        case_quality = record["quality"]
        if case_quality is None:
            lines.append("- quality: none")
        else:
            scored = ", ".join(f"{name} {_fmt(case_quality[name])}" for name in _QUALITY_NAMES)
            lines.append(f"- quality: {scored}")
        gate_bits = ", ".join(f"{name} {_gate_status(record, name)}" for name in CODE_GATES)
        lines.append(f"- gates: {gate_bits}")
    lines.append("")
    return "\n".join(lines)


def _fmt(value: Any, digits: int = 3) -> str:
    if value is None:
        return "blank"
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return str(value)
    return f"{float(value):.{digits}f}"


def _compact(value: Mapping[str, Any]) -> str:
    if not value:
        return "none"
    return ", ".join(f"{key} {item}" for key, item in value.items())


def _read_json(path: Path) -> dict[str, Any]:
    loaded = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise ValueError(f"{path} is not a JSON object")
    return loaded


def _write_json(path: Path, body: Mapping[str, Any]) -> None:
    path.write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")
