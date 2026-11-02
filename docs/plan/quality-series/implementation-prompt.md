# New-session prompt: implement the post-upload quality series (specs 1–3)

Paste everything below the line into a fresh Claude Code session started in this worktree.

---

Use `implement` (coding-powers) to build three settled specs for Stepwise. This is **C3**: one slice
is a database migration and the specs share seams.

## Sources of truth

- **Process:** `~/.agents/skills/coding-powers/SKILL.md` and `execution-protocol.md`. Its policy scripts
  decide workers, models and budgets; every worker returns an evidence **receipt**.
- **Repo rules:** `CLAUDE.md`. Gotchas: `.agents/skills/project-learnings/SKILL.md`.
- **Decisions:** the three specs. Treat every decision in them, including the calls marked as
  Claude's, as settled; build what they say.
  1. `.coding-powers/specs/script-writer-context.md` — scene packet, voice-aware writer, check changes.
  2. `.coding-powers/specs/revise-loop-and-fix-with-ai.md` — revise runner, issues, Fix with AI, `fixing`.
  3. `.coding-powers/specs/review-voice-preview.md` — clips at save time, preview plan, voice switch.
- **Architecture:** `docs/design/hld-lld.md`. Update it wherever a spec changes a documented decision.
- **Open owner decision, default until told otherwise:** the header picture switch becomes
  **Cleaned | Full recording**; the voice switch is **AI voice | My voice**; Full recording plays the
  user's voice only.

## Steps

1. **Orient.** Run `workflow-state.mjs briefing` and `audit`. Check `pgrep -fl 'uvicorn|app.pipeline|next dev'`
   and stop any running stack with `pkill -f` before tests (pytest and a live worker share the DB).
   Done when: the briefing is read, no dev processes run, and `git status` is clean.
2. **Acceptance.** Write 3–6 behaviors per spec into `.coding-powers/acceptance.json`, taken from each
   spec's Acceptance section, each with its seam, one primary verifier, and `real` or `simulated` mode.
   Done when: every spec acceptance item maps to exactly one entry.
3. **Wave 0 — root.** Build the shared contracts every lane imports, then commit `RI: W0 …`:
   the packet module and `Scene` models (spec 1 §1), `SegContext.actions/headings`, `Issue`/`Attempt`
   and `AgentState.attempts_log` (spec 2 §1), the `fixing` status as a new numbered SQL migration with
   trigger, lifecycle edges and RLS cases (spec 2 §6), the `preview` schema types (spec 3 §2), and
   regenerated OpenAPI + frontend types.
   Done when: the full **gate** is green on the W0 commit.
4. **Wave 1 — two disjoint lanes, admitted through the policy.**
   - **Lane A = spec 1:** owns `backend/app/agent/nodes/`, `agent/prompts.py`, `runs/checks.py`, the VLM prompt.
   - **Lane B = spec 3 without the `fixing` hook:** owns `pipeline/media.py` clip reuse, the `voice`
     task in `pipeline/stages.py`, the preview API, `frontend/src/ui/media-player.tsx` and the review
     voice lane.
   Each lane is test-first (`tdd`) where a seam allows a red test, uses `diagnosing-bugs` for any
   breakage, lands one `RI:` commit, and returns a receipt.
   Done when: both receipts show their acceptance items PASS and the gate is green after both merge.
5. **Wave 2 — spec 2**, after Lane A (it rewrites the same nodes into the revise runner). Then add
   spec 3's hook: during `fixing` the preview keeps playing the base version.
   Done when: spec 2's acceptance items PASS and the gate is green.
6. **Review and verify.** Run `code-review` on the series diff (Standards + Spec against all three
   specs), resolve or explicitly accept each finding, then `independent-behavior-verification`.
   Done when: no unresolved P1/P2 findings remain and every non-live acceptance item is PASS with evidence.
7. **Close.** Run the completion `audit`, record new gotchas in project-learnings, and report to the
   owner: what changed per spec, the calls you made, and the live check to run.
   Done when: the report lists every acceptance item as PASS, or as LIVE with the exact owner steps.

## Gate

The repo's own commands are the gate: backend `ruff check`, `ruff format --check`, `pyright`,
`scripts/check_layout.py`, `scripts/export_openapi.py --check`, `scripts/check_db.py`, `pytest -q`
(with `docker compose up -d` and `scripts/migrate.py --dev-passwords` first); frontend `npm run check`;
then `npm run e2e` against the tests-only API `uv run uvicorn tests.e2e.app:app --port 8000` started
from `backend/`. Real-ffmpeg render tests also run without Docker:
`uv run pytest -q --noconftest tests/pipeline/test_media.py`.

## Live check (owner)

The live stack is `uvicorn app.main:app`, `python -m app.pipeline.worker` (native ffmpeg) and
`npm run dev`; `backend/.env` carries the OpenAI key and the Qwen VL endpoint. The owner records an
AI-voice walkthrough and expects:
- a script that narrates the screen, with no summary-speak and no repetition;
- issues shown as time-anchored cards with Fix with AI;
- review playing the AI voice, with an AI voice / My voice switch.

Run `96708ded-526e-4abe-ad8e-ceda16a3cdd4` holds the pre-fix behaviour for comparison.
