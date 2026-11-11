// Review-freeze repair, wave 2. One implementer: approve-default entry identity + draft-aware review cards.
// Both halves are the same seam (review plan identity vs what the screen shows), so they stay with one writer.
const COMMON = [
  "Repo: /Users/rohithsai/.superset/worktrees/ai-video-cleaner/translucent-science-a8d82136, branch greeting-stepwise-check-i-a8d82136. Work from the repo root.",
  "The worktree is DIRTY with verified uncommitted work, including wave 1 of this same task. Never run git commit, git add, git checkout, git restore, git stash or git reset. Edit only the files your brief names.",
  "Do not run repo-wide formatters (no 'ruff format .', no 'eslint --fix .', no 'prettier --write .'). Format only files you changed.",
  "Do not start servers: no uvicorn, no next dev, no worker. Postgres is up on localhost:54329. Do not run Playwright (it needs the tests-only API).",
  "Wave 1 already landed in this tree: spot_writer validates candidate fixes with recheck and drops any that open a new failing (check, where) pair, and review.issues_of() dedupes by issue_id. Build on that; do not revert it.",
  "Stop and report in your receipt if a rule here conflicts with what you find. Do not improvise past a conflict.",
  "Return one evidence receipt: conclusion, claim-to path:line evidence, files changed, check commands and pass counts, facts vs hypotheses, remaining uncertainty."
].join("\n");

const task = `
OBJECTIVE
Two defects in one seam. (A) Approving a run that still has open spots corrupts the edit plan when a scene has several cut entries. (B) The review screen's cards describe the saved version, so an unsaved draft that fails checks shows no card while Render stays blocked.

PATHS (only these)
- backend/app/agent/nodes/spot_writer.py (only if (A) needs it; prefer leaving it alone)
- backend/app/runs/review.py
- backend/app/runs/router.py
- backend/app/runs/schemas.py
- backend/tests/runs/test_review.py
- backend/tests/runs/test_preview.py (create if it does not exist; otherwise append)
- backend/openapi.json (regenerated, not hand-edited)
- frontend/src/api/generated/schema.d.ts (regenerated, not hand-edited)
- frontend/src/features/review/review-screen.tsx
- frontend/src/features/review/review-screen.test.tsx
- docs/design/hld-lld.md

(A) APPROVE-DEFAULT ENTRY IDENTITY
review.py:_apply_default_fixes builds a dict keyed by entry.seg_id and returns its values as the new entry list. A scene split into several cut entries therefore collapses to one entry, and the plan order changes. Repair it so applying an entry patch changes exactly the entries the fix targets, in place: keep every entry, keep their order, and keep their count.
Decide and document the semantics you implement: a spot's entry patch names a seg_id, and the frontend's review-model.ts effectiveEntries applies that patch to every entry with that seg_id. Match that, so approve-with-default and what the reviewer saw agree. Add a test with two entries sharing a seg_id and a third with another seg_id, asserting count, order, seg_ids and the patched action/speed survive.

(B) DRAFT-AWARE CARDS
Today POST /runs/{id}/preview returns a bare list[PreviewUnit] for an unsaved draft. Change it to return an object with the units AND the draft's review issues, mirroring what saving that draft would store:
- new response model in schemas.py, e.g. PreviewDraft { units: list[PreviewUnit], issues: list[Issue] }
- compute checks with the same inputs save_edit uses (voice, fix_options, words, segments, duration from the run) via review.recheck(..., for_review=True), then carry the saved version's reviewer checks forward exactly as save_edit does (_untouched_reviewer), then review.issues_of(...) so wave 1 dedupe applies
- keep it a dry run: no writes, no TTS, no new proposal version
- regenerate backend/openapi.json with the repo's export script (backend/scripts/export_openapi.py --check exists today; run the export), then 'cd frontend && npm run gen:api'
In review-screen.tsx, when the draft is dirty use the draft's issues for the cards and the blocking count; when it is clean keep using proposal.issues. Never send a draft issue id to POST /runs/{id}/fix: while dirty, Fix with AI stays unavailable (wave 1 already explains that with "Save your edits first to use Fix with AI."), so keep that gate.
Keep every existing test id and accessible name. Update docs/design/hld-lld.md: the preview route row and the new response shape, plus one sentence that the cards follow the draft.

INVARIANT
- app/runs may not import app.pipeline (scripts/check_layout.py enforces it).
- No change to plan_render, timeline, render, or the agent graph.
- No new dependency. Issue ids on the draft come from the same issue_id() derivation, so a draft card's id matches the saved one after a save.
- Plain language in any new UI copy: no ids, no check names, no raw floats, no em-dashes.
- The preview response change is a contract change: openapi.json and schema.d.ts must be regenerated by their scripts, and 'npm run gen:api:check' must pass.

CHECK
cd backend && uv run pytest tests/runs -q
cd backend && uv run ruff check app tests && uv run ruff format --check app/runs tests/runs && uv run pyright && uv run python scripts/check_layout.py && uv run python scripts/export_openapi.py --check
cd frontend && npm run check
Report pass counts for each. Minimum evidence: a test proving approve-with-default keeps a split scene's entries (count, order, ids), a backend test proving the preview route returns issues for a failing draft and none for a clean one without writing a proposal row, and a frontend test proving the cards follow the draft when dirty.

STOP
Stop after those files pass. Report the receipt.
`;

const out = await runs.run("wave2", {
  agent: "worker",
  model: "ollama-cloud/glm-5.3",
  thinking: "high",
  task: `${COMMON}\n\n${task}`,
});

return { wave2: out };
