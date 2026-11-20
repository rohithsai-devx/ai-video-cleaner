"""run_eval CLI: manifest loading, dry run, and the report from a faked run_case. No providers."""

import json
from pathlib import Path
from typing import Any

import pytest
import run_eval
import yaml


def _evals(root: Path, ids: list[str]) -> Path:
    root.mkdir(parents=True)
    (root / "manifest.yaml").write_text(yaml.safe_dump({"set": "guide-v1", "cases": ids}))
    for case_id in ids:
        folder = root / "cases" / case_id
        folder.mkdir(parents=True)
        doc = {
            "id": case_id,
            "source": {
                "kind": "guide",
                "video_id": "042",
                "url": "https://x/042.mp4",
                "start_s": 0,
                "end_s": 150,
            },
            "intent": "Export a frame.",
            "voice": "ai",
            "fix_options": {"pauses": True, "filler": True, "retakes": True, "slow_parts": False},
            "must_go": [[0.0, 30.0]],
            "must_keep": [[30.0, 90.0]],
            "must_say": ["export"],
            "notes": "keep the export",
        }
        (folder / "case.yaml").write_text(yaml.safe_dump(doc))
    return root


def test_load_cases_respects_order_filter_and_limit(tmp_path: Path) -> None:
    evals = _evals(tmp_path / "evals", ["b-1-0", "a-2-0", "c-3-0"])
    assert [c["id"] for c in run_eval.load_cases(evals)] == ["b-1-0", "a-2-0", "c-3-0"]
    assert [c["id"] for c in run_eval.load_cases(evals, limit=2)] == ["b-1-0", "a-2-0"]
    assert [c["id"] for c in run_eval.load_cases(evals, only=["c-3-0", "b-1-0"])] == ["b-1-0", "c-3-0"]
    with pytest.raises(SystemExit):
        run_eval.load_cases(evals, only=["nope"])


def test_dry_run_lists_cases_and_cost_without_running(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    evals = _evals(tmp_path / "evals", ["b-1-0", "a-2-0"])

    async def boom(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        raise AssertionError("dry run must not call run_case")

    assert run_eval.main(["--dry-run"], evals_root=evals, runner=boom) == 0
    out = capsys.readouterr().out
    assert "b-1-0" in out and "a-2-0" in out
    assert "$0.32" in out and "$0.80" in out


def test_run_builds_case_input_and_writes_report(tmp_path: Path) -> None:
    evals = _evals(tmp_path / "evals", ["b-1-0"])
    renders = tmp_path / "renders"
    calls: list[tuple[str, Path, dict[str, Any]]] = []

    async def fake(case_id: str, clip: Path, **kwargs: Any) -> dict[str, Any]:
        calls.append((case_id, clip, kwargs))
        payload = {
            "state": None,
            "units": [{"pieces": [{"src": [30.0, 90.0], "speed": 1.0, "freeze_s": 0.0}], "audio": "source"}],
            "call_logs": [],
            "usage": [{"model": "gpt-6-luna", "usage": {"prompt_tokens": 1000, "completion_tokens": 100}}],
            "nodes": ["script"],
        }
        (renders / case_id).mkdir(parents=True)
        (renders / case_id / "result.json").write_text(json.dumps(payload))
        return payload

    def judge(_item: Any) -> tuple[float, float, float]:
        raise AssertionError("no script, so no judge")

    code = run_eval.main(
        ["--out", str(tmp_path / "reports" / "abc123.json")],
        evals_root=evals,
        renders_root=renders,
        runner=fake,
        judge=judge,
    )
    assert code == 0
    case_id, clip, kwargs = calls[0]
    assert case_id == "b-1-0"
    assert clip == evals / "data" / "clips" / "b-1-0.mp4"
    assert kwargs["voice"] == "ai"
    assert kwargs["intent"] == "Export a frame."
    assert kwargs["fix_options"].slow_parts is False

    body = json.loads((tmp_path / "reports" / "abc123.json").read_text())
    record = body["cases"][0]
    assert record["id"] == "b-1-0"
    assert record["passed"] is False
    assert record["first_failed"] == "delivery"
    assert record["calls_by_model"] == {"gpt-6-luna": 1}
    assert (tmp_path / "reports" / "abc123.md").is_file()


def test_case_input_reads_units_and_must_lists(tmp_path: Path) -> None:
    case = {
        "id": "b-1-0",
        "source": {"kind": "guide", "start_s": 10, "end_s": 160},
        "voice": "ai",
        "must_go": [[0, 30]],
        "must_keep": [[30, 90]],
        "must_say": ["export"],
        "notes": "n",
    }
    result = {
        "state": None,
        "units": [
            {
                "pieces": [{"src": [30.0, 90.0], "speed": 2.0, "freeze_s": 1.5}],
                "audio": "clip",
                "block_id": "b1",
            }
        ],
        "usage": [],
    }
    item = run_eval.case_input(case, result, tmp_path / "missing.mp4")
    assert item.clip_s == 150
    assert item.output is None
    assert item.units[0].pieces[0].src == (30.0, 90.0)
    assert item.units[0].pieces[0].freeze_s == 1.5
    assert item.units[0].block_id == "b1"
    assert list(item.must_go) == [[0, 30]]
    assert list(item.must_say) == ["export"]
