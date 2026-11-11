// Review-freeze repair, wave 1. Two disjoint writers: backend spot-fix validation + issue dedupe,
// frontend refusal/dead-end copy. Coordinator commits; children never touch git.
const COMMON = [
  "Repo: /Users/rohithsai/.superset/worktrees/ai-video-cleaner/translucent-science-a8d82136, branch greeting-stepwise-check-i-a8d82136. Work from the repo root.",
  "The worktree is DIRTY with unrelated verified work from yesterday. Never run git commit, git add, git checkout, git restore, git stash or git reset. Edit only the files your brief names; leave every other path untouched.",
  "Do not run repo-wide formatters or linters with --fix (no 'ruff format .', no 'eslint --fix .', no prettier --write). Format only the files you changed.",
  "Do not start servers: no uvicorn, no next dev, no worker. Postgres is already up on localhost:54329 (compose service 'postgres'); Redis/GCS are not needed for these checks.",
  "Confirmed diagnosis (do not re-derive it): the agent's spot option 'Keep the warning' produces 10.5 s of narration for a 7-9.8 s scene, so saving the chosen option yields failing length_fit and edl_covers_script. Replaying that save through backend/app/runs/review.py + app/runs/checks.py recheck() reproduces it.",
  "Stop and report in your receipt if a rule here conflicts with what you find in the code. Do not improvise past a conflict.",
  "Return one evidence receipt: conclusion, claim-to path:line evidence, files changed, check command and result (pass counts), remaining uncertainty. Separate facts from hypotheses."
].join("\n");

const backend = `
OBJECTIVE
Stop the agent offering a spot fix that would make a mechanical check fail, and stop duplicate review-card ids.

PATHS (only these)
- backend/app/agent/nodes/spot_writer.py
- backend/app/runs/review.py  (only the issues_of() function)
- backend/tests/agent/test_spot_validation.py (new file)
- backend/tests/runs/test_review.py (append tests only)

WHAT TO IMPLEMENT
1. In spot_writer.py, every candidate fix must be validated before it is kept. For each _valid_entry/_valid_block pass, apply the candidate FixPatch to COPIES of state.script and state.edit_plan (block patch replaces that block's text; entry patch sets that entry's action and speed), then derive durations with app.runs.checks.estimate_script(...) exactly as review.py does, and call app.runs.checks.recheck(script, plan, state.seg_contexts, state.transcript_ctx, state.pre.words, state.pre.segments, state.pre.duration, state.voice, state.voice_wps, state.fix_options, for_review=True).
   Keep the fix only when it introduces no NEW failing issue. Define new as a (check.name, issue.where) pair that is absent from the same recheck of the unpatched draft (compute that base once per spot_writer call, not once per fix). If the base draft is clean, this means the fix must be clean. Do not weaken or drop the existing id/speed/internal-copy filters.
   If a spot has no surviving fix after validation, drop the whole spot. Keep the existing uuid generation, ordering (best first) and all wire contracts (Fix, FixPatch, Spot) unchanged.
2. In review.py issues_of(), return one issue per issue_id. Keep the first occurrence; if any duplicate for that id has structural=True, the kept one must have structural=True. Keep the order otherwise and keep the AGENT_ONLY_CHECKS / failed-or-reviewer filter as is.

INVARIANT
- app/agent must not import app.pipeline (scripts/check_layout.py enforces it).
- No model call is added: validation is pure code, the agent still decides the content.
- No change to stored JSON, OpenAPI schema or the frontend contract.
- Validation must be deterministic and cheap (no I/O, no DB).

CHECK
cd backend && uv run pytest tests/agent/test_spot_validation.py tests/runs/test_review.py tests/agent -q
Then: uv run ruff check app/agent/nodes/spot_writer.py app/runs/review.py tests/agent/test_spot_validation.py && uv run ruff format --check app/agent/nodes/spot_writer.py app/runs/review.py tests/agent/test_spot_validation.py
Report the pass counts. The minimum evidence for the objective: a test whose fixture reproduces an over-long fix (narration 10.5 s against a 7-9.8 s band, or any equivalent band overflow) and asserts that fix (and the spot, if it was the only fix) is dropped, plus a test asserting a good fix survives.

STOP
Stop after those files pass. Report the receipt.
`;

const frontend = `
OBJECTIVE
A refused save, or a draft with blocking issues, must never leave the review screen with no enabled action and no explanation.

PATHS (only these)
- frontend/src/features/review/review-screen.tsx
- frontend/src/features/review/issue-model.ts
- frontend/src/features/review/review-screen.test.tsx (add tests)

WHAT TO IMPLEMENT
1. Refused save shows the real reason. In onSave(), the mutation already returns { status, data, error }. On 422, read error.detail:
   - object with code === "open_issues": show detail.message (the backend sends "N issues still need a fix before this video can be made. See the cards in review.") plus a pointer to the cards.
   - string detail (the trust rule sends the offending field paths): show a plain sentence that the edit changes something review cannot change, with no internal ids or check names, and keep the draft.
   - anything else: keep the current generic sentence.
   The draft must stay intact in every 422 case.
2. Render button explains itself. Today it is disabled={!proposal || dirty || busy || blocking > 0} with no visible reason. Keep the same disabled conditions but render one visible line (not only a title attribute) naming the single blocking reason in this order: busy, fixing, dirty ("Save your edits to render this version."), blocking issues (reuse blockingMessage(blocking)). Reuse the existing notice area pattern.
3. Fix with AI is never silently unavailable. Passed to IssuesPanel as canFix={editable && !dirty && !save.isPending && !approve.isPending && !fixing}; when editable but dirty, render "Save your edits first to use Fix with AI." next to the problems panel heading so the greyed buttons have an explanation and one action.

INVARIANT
- Plain language only: no ids like block_1 or seg_02, no check names, no raw floats with long decimals, no em-dashes (the repo's copy rules).
- Do not change the player, timeline, tracks, undo model, or the media contract.
- Keep every existing data-testid and accessible name that review-screen.test.tsx already asserts; do not delete existing tests. If existing copy must change, update the assertion in the same commit-sized change and say so in the receipt.
- No new dependency.

CHECK
cd frontend && npx vitest run src/features/review --reporter=basic && npx tsc --noEmit
Then: npx prettier --check src/features/review/review-screen.tsx src/features/review/issue-model.ts src/features/review/review-screen.test.tsx && npx eslint src/features/review
Report pass counts. Minimum evidence: one test per behaviour (refused save shows the backend message and keeps the draft; Render shows its reason; dirty draft explains the Fix with AI gate).

STOP
Stop after those files pass. Report the receipt.
`;

const [be, fe] = await runs.all([
  {
    key: "backend-spot-validation",
    agent: "worker",
    model: "ollama-cloud/glm-5.3",
    thinking: "high",
    task: `${COMMON}\n\n${backend}`,
  },
  {
    key: "frontend-no-dead-end",
    agent: "worker",
    model: "ollama-cloud/glm-5.3",
    thinking: "high",
    task: `${COMMON}\n\n${frontend}`,
  },
]);

return { backend: be, frontend: fe };
