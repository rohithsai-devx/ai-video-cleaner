# Lane C — DC5: collapse the `MediaEngines` pass-through

Read [README.md](README.md) first. One worker, one commit. Runs LAST (wave 3) because A2, A3 and B1 all touch files this stage moves.

## C1 — `stages.py` calls the real modules; agent invocation moves to `agent/`

**Objective.** Delete the shallow middle layer so the pipeline reads as what it is: `stages.py → media / agent / media`. The `Engines` Protocol and `FixtureEngines` stay (test/`FAKE_WORKER` seam).

**Implement.**
- New `backend/app/agent/run.py`: move `_propose` and the progress-event plumbing from `pipeline/media_engines.py`. Interface ≈ `run(run: RunRef, pre: PreprocessResult, bundle, *, voice, fix_options, on_update) -> AgentOutput` — `phase3b.md` already prescribed this seam ("`MediaEngines.propose` calls `agent.run`"). The `Decision` import, `checkpointer()`, `initial_state`, `invoke`, `to_output` calls move with it; `agent.py` stays the graph builder.
- `pipeline/media_engines.py`: after the move it holds only the preprocess/render delegation plus the bundle/speaker wiring — if that reduces to a thin struct, replace `MediaEngines` with a small production adapter implementing the `Engines` Protocol (storage + bundle + the two direct calls), or delete the class and have `stages.py` call `media.preprocess` / `agent.run` / `media.render` directly while `worker.py` wires a fixture-or-real `Engines` the same way it does today. Pick the shape that keeps `handle(task, engines, storage)` and `FAKE_WORKER` working with the smallest diff; state the choice in the receipt.
- `pipeline/worker.py` and `pipeline/relay.py` signatures do not change beyond imports.
- `stages.py` docstrings: the pipeline narrative stays accurate (pre-cpu/agent/post-io routing, three-beat).

**Invariants.**
- No behavior change: same status moves, same events, same retry semantics. The full backend pytest suite (compose Postgres up) is the primary verifier — this stage may not land without it.
- `check_layout.py` green: `agent/run.py` is a new module in an existing package; nothing new at `pipeline/` top level.
- Graph tests and fixture tests unchanged (they consume the Protocol).

**Acceptance.** `pipeline/media_engines.py` is gone or ≤ ~40 lines of pure wiring; `rg "media_engines" backend/app` returns only the seam it was replaced by; the agent package owns its invocation. Gate green + full pytest green.

**Stop condition.** If `FixtureEngines` or the SSE progress publishing can't survive the move without behavior change, stop and report the coupling instead of forcing it.