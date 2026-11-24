"""Repeated runs: each gate's pass rate is reported as mean, min and max across the runs."""

import pytest
from metrics.gates import CaseInput
from metrics.report import build_repeated_report

from app.runs.timeline import Piece, Unit


def _case(case_id: str, *, long_hold: bool) -> CaseInput:
    freeze_s = 1.5 if long_hold else 0.0
    units = [Unit(pieces=[Piece(src=(0.0, 2.0), freeze_s=freeze_s)], audio="silence")]
    return CaseInput(case_id=case_id, clip_s=10.0, units=units)


def test_repeats_report_each_gate_rate_as_mean_min_and_max() -> None:
    first = [_case("a", long_hold=True), _case("b", long_hold=False)]
    second = [_case(f"c{index}", long_hold=index < 3) for index in range(10)]
    body = build_repeated_report([first, second])
    assert body["aggregate"]["repeats"] == 2
    assert body["aggregate"]["pass_rate_repeats"]["freeze"] == pytest.approx(
        {"mean": 0.6, "min": 0.5, "max": 0.7}
    )
    assert body["aggregate"]["pass_rate"]["freeze"] == pytest.approx(0.6)


def test_repeat_counts_are_per_run_means_not_sums() -> None:
    """Two identical runs report the same counts as one run (comparable with a 1-run baseline)."""
    run = [_case("a", long_hold=True), _case("b", long_hold=False)]
    single = build_repeated_report([run])["aggregate"]
    double = build_repeated_report([run, run])["aggregate"]
    for name in ("auto_rendered", "total_rounds", "usd"):
        assert double[name] == pytest.approx(single[name])
    assert double["all_gates_passed"]["mean"] == pytest.approx(
        sum(record["passed"] for record in build_repeated_report([run])["cases"])
    )
