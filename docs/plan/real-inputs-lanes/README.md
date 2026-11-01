# Real-inputs lanes: dispatch brief

Status: dispatching 2026-10-29. Implements [../real-inputs-and-simplification.md](../real-inputs-and-simplification.md) (decisions DC1–DC5, read it first). One doc per lane; each stage is one bounded worker with one commit.

## Stage order and waves

| Wave | Stages (parallel within a wave) | Gate after |
| --- | --- | --- |
| 1 | **A1** DC3 recorder → **A2** DC1 STT (sequential, shared files) | live-run verification (owner + coordinator, after A2) |
| 2 | **A3** DC2 Laya removal ∥ **B1** DC4 freeze-surface cut (disjoint files) | full backend pytest + frontend check |
| 3 | **C1** DC5 indirection collapse | full suite + docs update |

Wave 2 runs only after the live-run gate clears. C1 runs last because A2/A3/B1 all touch files C1 moves.

## Rules every worker obeys (from CLAUDE.md and the decisions doc)

- Run status moves only through `app.runs.lifecycle.advance`. Never raw `update runs set status`.
- Every DB write runs inside `worker_tx(workspace_id)` / `tenant_tx`. Never session-level `SET`, never the table owner or a superuser, never `BYPASSRLS`.
- Queue work is `outbox` rows in the same transaction as the state change. No direct queue calls.
- GCS: write the object first, then commit the row that points to it.
- New tables would need RLS — this work adds none (`provider_calls` RLS already exists, `02_rls.sql:67,160,169`).
- The model calls run OUTSIDE stage transactions (three-beat). Recorder writes use their own transaction (DC3 detail).
- `backend/scripts/check_layout.py` enforces the package layout; do not fight it.
- `hld-lld.md` and `phase3b.md` are the source of truth: update the sections your stage changes.
- Agent decisions over hard-coded rule lists; code enforces only mechanical, global limits.
- One commit per stage, message prefix `RI:`, e.g. `RI: DC3 wire provider_calls recorder`. Commit only your stage's files. Exception (coordinator-authorized): an unrelated mechanical baseline fix (e.g. a tool-version compatibility flag) lands as its own prep commit, still `RI:`-prefixed, separate from the stage's diff — keep the stage itself reviewable.

## Validation commands (the gate)

**Model policy (owner, 2026-10-29):** every child — implement, review, verify — runs on `ollama-cloud/glm-5.3`; light steps (scouting, mechanical sweeps) may use `ollama-cloud/glm-5.3-flash`. No other models.

In-lane gate per stage (must pass before the worker returns):
```
cd backend && uv run ruff check . && uv run python scripts/check_layout.py && uv run pyright
```
Coordinator runs the full pytest suite at wave end (needs the compose Postgres: `docker compose up -d` from the repo root, then `cd backend && uv run pytest`). Frontend stages also run `cd frontend && npm run check`. ffmpeg is at `/opt/homebrew/bin/ffmpeg` (the handoff's "no ffmpeg" note is stale).

## Evidence index (all verified 2026-10-29)

| Fact | Where |
| --- | --- |
| Stub words feed the agent | `backend/app/pipeline/media.py:168`, `backend/app/pipeline/words.py:9` |
| STT raises, unimplemented | `backend/app/providers/bundle.py:138-141` |
| `transcribe` not on the `Bundle` Protocol | `backend/app/agent/state.py` (Protocol has complete/describe/yes_no only) |
| Recorder is a no-op; table unused | `backend/app/providers/bundle.py:179`, `pipeline/worker.py:31`, `docs/design/sql/01_schema.sql:173` |
| Laya: one call site, MLX, Mac | `backend/app/providers/laya.py`, `bundle.py:143`, `pipeline/mac_agent.py`, `pipeline/worker.py` (AGENT_QUEUES) |
| Agent invoked once | `pipeline/stages.py:246` → `pipeline/media_engines.py:160` → `agent/agent.py:150` |
| Speed/freeze mechanics | `backend/app/pipeline/timeline.py:33-43`, `media.py:417,420` |
| Hold ("freeze") review surface | `backend/app/runs/changes.py`, `frontend/src/features/review/done-by-ai-panel.tsx`, `review-model`, `undo-model` |
| Checks called by orchestrator | `backend/app/agent/nodes/orchestrator.py:77,90-96`; definitions `backend/app/runs/checks.py` |
| Fixture/stub paths that must survive | `pipeline/fixture_engines.py`, `pipeline/proposal_stub.py`, `FAKE_WORKER` |

## Worker contract

Objective → Paths → Invariant → Check → Stop. A worker returns one evidence receipt: conclusion,
claim-to-`path:line` evidence, files changed, gate result, commit hash, remaining uncertainty.
Workers do not spawn subagents, do not touch waves outside their lane, and stop (do not improvise)
if a rule above conflicts with what they find.