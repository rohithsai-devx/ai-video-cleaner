# AI Video Cleaner

A Trupeer-style product: a user records their screen in the browser, an AI agent proposes a cleaned script and cut plan, the user reviews it (or auto-approves), and the app renders a cleaned video with an optional AI voiceover and a Loom-style share link.

## Context

Code is the source of truth. The one design doc is `docs/design/stepwise-editor.md` (editor, edit document, versions, chat, context index, Deep Agents loop, build order); update it when a decision changes. Also read `backend/migrations/` (schema, RLS, RLS tests) and the Cardboard reverse-engineering notes in `docs/research/` (structure reference only).

## Current direction

The stage-driven LangGraph pipeline is gone (build step 1, recoverable from git `897febf`). Next: a Deep Agents loop that picks its next step from context, with checks as advisory tools rather than hard gates. The UI moves from review + "Fix with AI" to draft-first with a chat column. The user-facing product name is **Stepwise**; frontend layout rules are enforced by `frontend/scripts/check-layout.mjs`.

## Stack

Next.js + TypeScript (frontend), FastAPI + Pydantic (API), Deep Agents (agent loop only), Python + ffmpeg workers, Postgres 16 (Cloud SQL), Redis, GCS, Cloud Tasks, Cloud Run, SSE.

## Rules that are easy to break

- **Tenancy:** every request runs inside one transaction that calls `set_config('app.user_id', ..., true)` (workers set `app.workspace_id`). Never use session-level `SET`, never connect as the table owner or a superuser, and never add `BYPASSRLS` to an app role.
- **New tables:** they need `workspace_id` with a composite FK to their parent, `ENABLE` + `FORCE` row-level security, per-role policies and grants, and new cases in the RLS tests. The CI guard fails if RLS or FORCE is missing.
- **Applied migrations are frozen:** `migrate.py` records each applied file's sha256, so a correction is a new numbered file in `backend/migrations/`, never an edit to an applied one.
- **Concurrent writes:** status and draft changes are compare-and-set updates (`... where id = $id and <status|rev> = $expected`); 0 rows means another writer won. Draft writes go through the one ops service (design doc §9).
- **Backend layout:** one package per domain with `router.py` and `schemas.py`, plus `shared/`, `contracts/` and `pipeline/`. `backend/scripts/check_layout.py` enforces it in CI.
- **Queue enqueues:** these are `outbox` rows written in the same transaction as the state change, never direct calls to the queue from request code. Task ids are `sha256(entity_id:stage:attempt)` (`app/shared/db/outbox.py`).
- **GCS:** write the object first, then commit the row that points to it.
- **Agent boundary:** the agent loop holds only the agent part. Pre- and postprocessing are plain code.
- **Design preferences:** the user prefers agent-made decisions over hard-coded rule lists. Code enforces only mechanical, global limits.
