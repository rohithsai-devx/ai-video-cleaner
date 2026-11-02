# New-session prompt: implement the post-upload quality series (specs 1–3)

Paste everything below the line into a fresh Claude Code session started in this worktree.

---

Use `implement` (coding-powers explicit workflow) to build three settled specs on branch
`greeting-stepwise-check-i-a8d82136` of this repo (product name **Stepwise**).

## Read first, in this order

1. `~/.agents/skills/coding-powers/SKILL.md`, then `execution-protocol.md` (this is C3: it includes
   a DB migration and interacting seams). Follow its rules exactly: `workflow-state.mjs briefing/audit`,
   `orchestration-policy.mjs decide/admit/brief/budget/fingerprint`, evidence receipts, at most two
   disjoint workers at a time, C3 slices stay at root, one pre-delegation and one completion audit.
2. `CLAUDE.md` (rules: tenancy via `set_config(..., true)`, RLS on new tables, run status only via
   `runs/lifecycle.py advance`, outbox enqueues in the same transaction, GCS object before row,
   LangGraph holds only the agent part, backend layout enforced by `scripts/check_layout.py`).
3. `.agents/skills/project-learnings/SKILL.md` (gotchas: stop servers with `pkill`, never
   `lsof … | xargs kill`; never run pytest while a dev API/worker is up; Playwright quirks).
4. The specs — they own every decision; do not re-litigate them:
   - Spec 1 `.coding-powers/specs/script-writer-context.md` — curated scene packet
     (`app/runs/packet.py`: `build_packet`, `render_scenes`), voice-aware script writer, VLM
     `actions`/`headings`, check changes (`length_fit` bands from scenes, new `no_repetition`,
     `edl_covers_script`, `nothing_invented`). AI voice narrates the whole video, no silent stretches.
   - Spec 2 `.coding-powers/specs/revise-loop-and-fix-with-ai.md` — Pydantic `Issue`/`Attempt`,
     shared `run_node` revise runner (stable cached prefix + ONE consolidated retry message, patch
     outputs merged by code, structural issues → full redraft), best attempt at the cap, reviewer
     on `REVIEWER_MODEL` default `gpt-6-sol` (writer stays `gpt-6-luna`), Fix with AI
     (`POST /runs/{id}/fix`, run status `fixing`, new undoable version), plain issue cards in review.
   - Spec 3 `.coding-powers/specs/review-voice-preview.md` — `voice` task makes content-addressed
     TTS clips when a version is saved, render reuses them, `preview` units in the proposal view +
     dry-run `POST /runs/{id}/preview`, one Voice lane with an AI/Original switch, muted video +
     one audio element walking the render plan.
5. Background only if needed: `docs/design/hld-lld.md` (source of truth — update it when the specs
   change a documented decision), `backend/app/pipeline/timeline.py` (the paired A/V units the
   render and preview share), `docs/plan/post-upload/handoff-2026-10-28.md`.

## Open owner decision (use this default unless the owner says otherwise)

Spec 3 header switch naming: rename the existing picture switch to **Cleaned | Full recording**,
label the voice switch **AI voice | My voice**; in Full recording only the user's voice plays.

## Waves (dependencies and file overlap make a pure 3-way parallel unsafe)

- **Wave 0 — root, C3, one commit `RI: W0 …`:** shared contracts and the migration everything
  else builds on. `app/runs/packet.py` models + `build_packet` + `render_scenes` (spec 1 §1);
  `SegContext.actions/headings` (optional, default `[]`); `app/contracts/agent_loop.py`
  `Issue`/`Attempt`; `AgentState.attempts_log` (replaces `feedback`/`attempts`); the `fixing` run
  status (enum, `run_transitions` trigger, lifecycle edges, RLS tests) via a new
  `docs/design/sql/NN_*.sql` migration (never edit applied ones; next free number is in
  `scripts/migrate.py` state); preview schema types (`preview.units`, `clips`); regenerate
  `backend/openapi.json` and `frontend/src/api/generated/schema.d.ts`. Gate green before Wave 1.
- **Wave 1 — two disjoint workers in parallel (admit both via the policy):**
  - **Lane A = spec 1** (owns `app/agent/nodes/*`, `app/agent/prompts.py`, `app/runs/checks.py`,
    VLM prompt): packet consumers, voice-aware writer prompts, check changes.
  - **Lane B = spec 3** (owns `app/pipeline/media.py` render clip reuse, `stages.py` `voice`
    dispatch on a payload `stage` field, preview API + dry-run, `frontend/src/ui/media-player.tsx`,
    `frontend/src/features/review/*` voice lane): everything except the `fixing` hook.
- **Wave 2 — spec 2** (after Lane A merges; it rewrites the same nodes into `run_node`): revise
  runner, Issue-producing checks, orchestrator best-attempt + reviewer model, Fix with AI API +
  worker + review cards; then the small spec 3 hook "during `fixing` the preview keeps the base
  version".
- **Final:** run the `code-review` skill on the whole diff (Standards + Spec axes against the
  three specs), then `independent-behavior-verification`, then the completion audit.

Each lane: `tdd` where a seam allows a failing test first; `diagnosing-bugs` for anything broken;
`codebase-design` if a seam is unclear. One commit per lane, prefix `RI:`; plan/state commits `P:`.
Update `.coding-powers/acceptance.json` with the specs' acceptance items (3–6 per spec, each with
one primary verifier and real vs simulated mode) before delegating; record evidence as lanes land.

## Gates (every lane, before its commit)

```bash
docker compose up -d                                   # Postgres :54329, Redis :63799, fake GCS :4443
cd backend && uv run python scripts/migrate.py --dev-passwords
uv run ruff check . && uv run ruff format --check . && uv run pyright \
  && uv run python scripts/check_layout.py && uv run python scripts/export_openapi.py --check \
  && uv run python scripts/check_db.py && uv run pytest -q
cd ../frontend && npm run check
# e2e needs the tests-only API (fixture engines), started from backend/:
#   uv run uvicorn tests.e2e.app:app --port 8000   then   cd frontend && npm run e2e
#   stop it with: pkill -f "uvicorn tests.e2e.app"; pkill -f "next dev"
```

Real-ffmpeg render tests run without Docker via `uv run pytest -q --noconftest tests/pipeline/test_media.py`.
A single e2e teardown "Event loop is closed" ERROR that passes on rerun is a known flake.

## Environment facts

- `backend/.env` has `OPENAI_API_KEY` (Whisper, TTS, chat) and the VLM: `GEMMA_BASE_URL` +
  Modal proxy token pair, `GEMMA_MODEL=Qwen/Qwen3.8-Max-VL-Thinking` (verified live 2026-11-02).
- Live stack for owner testing: `uv run uvicorn app.main:app --port 8000`,
  `uv run python -m app.pipeline.worker` (native ffmpeg 9 at `/opt/homebrew/bin`), `npm run dev`.
  `app.main` has one mode (real providers); fixtures exist only under `backend/tests/`.
- A previous session may have left that stack running: check `pgrep -fl 'uvicorn|app.pipeline|next dev'`
  and stop it before running pytest.
- Reference run for the live check: `96708ded-526e-4abe-ad8e-ceda16a3cdd4` (AI voice, 48 s, Devix
  site walkthrough) — its stored proposal shows the pre-fix failures (summary-speak, repetition,
  raw check text, original voice in preview).

## Done means

All gates green; every acceptance item in the three specs PASS with its verifier (live items marked
for the owner); `code-review` findings resolved or explicitly accepted; HLD updated; a short
report to the owner listing what changed per spec, the calls you made, and the exact steps for the
owner's live check (record an AI-voice walkthrough → script narrates the screen without
"Introduces…"/repetition → issues show as time-anchored cards with Fix with AI → review plays the
AI voice with an AI/My voice switch).
