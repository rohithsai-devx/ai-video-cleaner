"""Run the golden set and write ``evals/reports/<git-sha>.json`` plus its markdown twin.

Usage (from ``backend/``)::

    uv run python ../evals/run_eval.py --dry-run          # list cases and the cost estimate
    uv run python ../evals/run_eval.py --limit 2 --out ../evals/reports/smoke.json
    uv run python ../evals/run_eval.py --cases figma-042-480,notion-007-0
    uv run python ../evals/run_eval.py --fresh            # ignore the preprocess cache
    uv run python ../evals/run_eval.py --repeat 3         # run the set 3 times; rates as mean/min/max

Each case goes through ``harness.run.run_case`` (real providers), then the code gates and
the GEval quality scores. ``--dry-run`` calls nothing.
"""

import argparse
import asyncio
import dataclasses
import shutil
import subprocess
import sys
from collections.abc import Awaitable, Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    # evals/ for harness/metrics/cut; backend/ for app (backend is not an installed package).
    _ROOT = Path(__file__).resolve().parent
    sys.path[:0] = [str(_ROOT), str(_ROOT.parent / "backend")]

import json

import yaml
from metrics.cost import provider_calls
from metrics.gates import CaseInput
from metrics.quality import Judge
from metrics.report import write_repeated_report
from pydantic import ValidationError

from app.agent.agent import is_accepted
from app.contracts.pipeline import AgentState, FixOptions
from app.runs.packet import packet_for
from app.runs.timeline import Piece, Unit

_EVALS = Path(__file__).resolve().parent
# Spec "Cost": about $0.16 for a first 3-minute AI case, $0.40 as the per-case upper bound.
_TYPICAL_USD = 0.16
_UPPER_USD = 0.40

Runner = Callable[..., Awaitable[Mapping[str, Any]]]


def load_cases(
    evals_root: Path = _EVALS,
    *,
    only: Sequence[str] | None = None,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """Case docs in manifest order, filtered to ``only`` and cut to ``limit``."""
    manifest = yaml.safe_load((evals_root / "manifest.yaml").read_text(encoding="utf-8")) or {}
    ids = [str(item) for item in manifest.get("cases") or []]
    if only:
        unknown = sorted(set(only) - set(ids))
        if unknown:
            raise SystemExit(f"not in manifest: {', '.join(unknown)}")
        ids = [case_id for case_id in ids if case_id in set(only)]
    if limit is not None:
        ids = ids[:limit]
    cases: list[dict[str, Any]] = []
    for case_id in ids:
        doc = yaml.safe_load((evals_root / "cases" / case_id / "case.yaml").read_text(encoding="utf-8"))
        if not isinstance(doc, dict) or doc.get("id") != case_id:
            raise SystemExit(f"case.yaml for {case_id} is missing or has another id")
        cases.append(doc)
    return cases


def clip_path(case: Mapping[str, Any], evals_root: Path = _EVALS) -> Path:
    source = case.get("source") or {}
    if source.get("kind") == "file":
        path = Path(str(source.get("path", "")))
        return path if path.is_absolute() else evals_root / "data" / path
    return evals_root / "data" / "clips" / f"{case['id']}.mp4"


def case_input(case: Mapping[str, Any], result: Mapping[str, Any], output: Path) -> CaseInput:
    """Metrics input from a case doc and the harness ``result.json``."""
    state = _state(result.get("state"))
    source = case.get("source") or {}
    clip_s = float(source.get("end_s", 0) or 0) - float(source.get("start_s", 0) or 0)
    if state is not None:
        clip_s = state.pre.duration
    scenes: list[Any] = []
    if state is not None:
        try:
            scenes = list(packet_for(state))
        except Exception:  # noqa: BLE001 - scenes only feed the judge rows
            scenes = []
    return CaseInput(
        case_id=str(case["id"]),
        clip_s=clip_s,
        units=_units(result.get("units")),
        output=output if output.is_file() else None,
        voice=case.get("voice", "ai"),
        fps=state.pre.fps if state is not None else 30.0,
        must_go=case.get("must_go") or [],
        must_keep=case.get("must_keep") or [],
        must_say=case.get("must_say") or [],
        script=state.script if state is not None else None,
        plan=state.edit_plan if state is not None else None,
        seg_contexts=state.seg_contexts if state is not None else [],
        scenes=scenes,
        clip_seconds=state.clip_seconds if state is not None else None,
        segments=state.pre.segments if state is not None else [],
        drops=state.transcript_ctx.drops if state is not None and state.transcript_ctx is not None else [],
        words=state.pre.words if state is not None else [],
        checks=state.checks if state is not None else [],
        failed_checks=(
            [check.name for check in state.checks if not check.passed] if state is not None else []
        ),
        notes=str(case.get("notes") or ""),
        transcript=" ".join(word.w for word in state.pre.words) if state is not None else "",
        attempts_log=state.attempts_log if state is not None else {},
        calls=provider_calls(list(result.get("usage") or [])),
        accepted=_accepted(state),
    )


def _accepted(state: AgentState | None) -> bool:
    """The rule ``Draft.accepted`` uses (``app.agent.agent.is_accepted``), so old result.json files score."""
    return state is not None and is_accepted(state)


async def run_cases(
    cases: Sequence[Mapping[str, Any]],
    runner: Runner,
    *,
    evals_root: Path,
    renders_root: Path,
    fresh: bool = False,
) -> list[CaseInput]:
    """One case at a time. A failed run still yields a CaseInput, from the result.json it left."""
    inputs: list[CaseInput] = []
    for case in cases:
        case_id = str(case["id"])
        options = case.get("fix_options")
        print(f"run {case_id}", file=sys.stderr)
        extra: dict[str, Any] = {"fresh": True} if fresh else {}
        try:
            await runner(
                case_id,
                clip_path(case, evals_root),
                intent=str(case.get("intent") or ""),
                voice=case.get("voice", "ai"),
                fix_options=FixOptions(**options) if isinstance(options, dict) else None,
                **extra,
            )
        except Exception as exc:  # noqa: BLE001 - one broken case is a failed case, not a stopped run
            print(f"  {case_id} failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        result_path = renders_root / case_id / "result.json"
        result = json.loads(result_path.read_text(encoding="utf-8")) if result_path.is_file() else {}
        inputs.append(case_input(case, result, renders_root / case_id / "out.mp4"))
    return inputs


def git_sha() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=_EVALS, capture_output=True, text=True, check=True
        )
        sha = out.stdout.strip() or "unknown"
        dirty = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=no"],
            cwd=_EVALS,
            capture_output=True,
            text=True,
            check=True,
        )
        # A report from an uncommitted tree must not pass for a measurement of HEAD.
        return f"{sha}-dirty" if dirty.stdout.strip() else sha
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def main(
    argv: Sequence[str] | None = None,
    *,
    evals_root: Path = _EVALS,
    renders_root: Path | None = None,
    runner: Runner | None = None,
    judge: Judge | None = None,
) -> int:
    parser = argparse.ArgumentParser(description="Run the golden eval set.")
    parser.add_argument("--cases", help="comma-separated case ids (manifest order is kept)")
    parser.add_argument("--limit", type=int, help="run only the first N cases")
    parser.add_argument("--dry-run", action="store_true", help="list cases and estimated cost; call nothing")
    parser.add_argument("--fresh", action="store_true", help="clear each case's preprocess cache first")
    parser.add_argument("--repeat", type=int, default=1, help="run the set N times; rates as mean/min/max")
    parser.add_argument("--out", type=Path, help="report path (default evals/reports/<git-sha>.json)")
    args = parser.parse_args(argv)
    if args.repeat < 1:
        parser.error("--repeat must be at least 1")

    only = [item.strip() for item in args.cases.split(",") if item.strip()] if args.cases else None
    cases = load_cases(evals_root, only=only, limit=args.limit)
    if args.dry_run:
        for case in cases:
            clip = clip_path(case, evals_root)
            print(
                f"{case['id']}\tvoice={case.get('voice', 'ai')}\tclip={'ok' if clip.is_file() else 'missing'}"
            )
        count = len(cases)
        print(
            f"{count} cases; OpenAI estimate ${count * _TYPICAL_USD:.2f} typical, "
            f"${count * _UPPER_USD:.2f} upper bound (Gemma excluded)"
        )
        return 0

    if runner is None:
        from harness.run import run_case

        runner = run_case
    renders = renders_root if renders_root is not None else evals_root / "renders"
    runs: list[list[CaseInput]] = []
    for repeat in range(1, args.repeat + 1):
        inputs = asyncio.run(
            run_cases(cases, runner, evals_root=evals_root, renders_root=renders, fresh=args.fresh)
        )
        # The next repeat overwrites renders/<case>/out.mp4, and gates measure the file later.
        runs.append(_keep_outputs(inputs, renders / "_repeats" / f"r{repeat}") if args.repeat > 1 else inputs)
    dest = args.out if args.out is not None else evals_root / "reports" / f"{git_sha()}.json"
    body = write_repeated_report(runs, dest, judge=judge)
    print(f"wrote {dest} ({len(body.get('cases', []))} cases)")
    return 0


def _keep_outputs(inputs: Sequence[CaseInput], dest: Path) -> list[CaseInput]:
    """Copy each rendered output aside so a later repeat cannot replace what this one is scored on."""
    kept: list[CaseInput] = []
    for item in inputs:
        if item.output is None or not item.output.is_file():
            kept.append(item)
            continue
        target = dest / f"{item.case_id}.mp4"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(item.output, target)
        kept.append(dataclasses.replace(item, output=target))
    return kept


def _state(raw: Any) -> AgentState | None:
    if not isinstance(raw, dict):
        return None
    try:
        return AgentState.model_validate(raw)
    except ValidationError:
        return None


def _units(raw: Any) -> list[Unit]:
    units: list[Unit] = []
    for item in raw if isinstance(raw, list) else []:
        pieces = [
            Piece(
                src=(float(piece["src"][0]), float(piece["src"][1])),
                speed=float(piece.get("speed", 1.0)),
                freeze_s=float(piece.get("freeze_s", 0.0)),
            )
            for piece in item.get("pieces") or []
        ]
        units.append(Unit(pieces=pieces, audio=item["audio"], block_id=item.get("block_id")))
    return units


if __name__ == "__main__":
    raise SystemExit(main())
