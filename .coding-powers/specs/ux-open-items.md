# UX open items from the 24 Nov UI QA

**Status:** owner approved every recommendation, 2026-11-26.
**Runs in parallel** with `line-anchored-narration.md` Phase A. The two lanes share no files.
**Source:** `docs/plan/ux/qa-report-2026-11-24.html` ("Open: your call" plus the rating notes), and a code check on 2026-11-26 that U1 and U2 are still present.

Each item says what was seen and what should happen. File hints are where to start; follow the code if it is elsewhere.

## Lane U-F: frontend only (commit 2)

**U1. "Needs review" library cards open the run page, not the editor.**
- Seen: `features/videos/video-status.ts` `videoHref` sends `awaiting_review` to `/runs/{id}`, so the user needs an extra click to reach the review.
- Fix: `awaiting_review` with a run goes to `/runs/{id}/review`. `processing`, `rendering` and `failed` keep `/runs/{id}`.
- Test: `videoHref` for each status.

**U2. "Agent writing the script" shows during preprocessing.**
- Seen: `statusHint` uses one label for all of `processing`, before any agent has started.
- Fix: follow the current run's stage:
  - `preprocess` gives "Preparing your video";
  - `agent` gives "Agent writing the script";
  - a fix gives "Applying your fix";
  - an unknown stage gives "Processing".
- If the library's video payload does not carry the run stage, add it to the API's `current_run` summary (backend, commit 1) rather than guessing.
- Test: the hint for each stage.

**U7. The Done screen says "0:00 shorter" when the cleaned video is longer.**
- Seen: AI voice made video 1 0:49 against an original 0:48. `lib/clock.ts` `formatShorter` clamps to 0, and `features/shares/done-screen.tsx` shows "0:00 shorter".
- Fix: allow the longer video, and say so honestly:
  - within ±5 % of the original: "About the same length";
  - shorter beyond that: "x:xx shorter", as now;
  - longer beyond that: "x:xx longer".
- The stat tile label follows the same rule.
- Test: the three cases.

**U5 (frontend part). Fix progress.**
- Seen: a fix took 85 s to 5 min with only a generic banner.
- Fix: the banner shows "Waiting for the worker…" until the fix task is picked up, then "Rewriting…". This uses the phase from U5's backend part.
- Test: the banner text for each phase.

**U6 (frontend part).** Show the single grouped key-term card from U6's backend part: one card, listing each block it applies to. Test it.

## Lane U-B: backend (commit 1)

**U3. A card's Fix with AI rewords blocks it was not asked about.**
- Seen: Fix with AI on the 0:00–0:10 card also reworded 0:26 and 0:37.
- Cause, to confirm: `agent/run.py` `fix_state` seeds the writer with the whole script, and the writer may rewrite any block.
- Fix:
  - a fix that names issues limits the writer to the blocks those issues are on (their `where`), through the existing patch path (`agent/revise.py` `ScriptPatch` / `merge_script`);
  - another block may change only if a hard check fails on it after the fix;
  - the fix outcome then lists those widened blocks, so the Undo bar can name them;
  - a free-text "Send to AI" instruction with no card keeps today's whole-script scope.
- Test: a card fix on block 1 leaves blocks 2+ text identical; a forced hard failure on block 2 widens to it and reports it.

**U4. Question choices don't answer the question, and there is no "keep as is".**
- Seen: "Should the Jev article walkthrough stay?" offered "Speed up the article tour" and "Skip the cover-story intro".
- Fix, in `agent/nodes/spot_writer.py` plus its prompt:
  - every spot has a **"Keep as is"** choice that changes nothing;
  - the other choices must answer the question as asked (a yes/no question gets keep/remove-style answers);
  - code adds "Keep as is" when the model leaves it out, and it is never the agent's default unless the agent chose it.
- Test: a spot without a keep choice gets one; choosing it saves a version identical to the base.

**U5. Fixes wait behind full runs on the one worker.**
- Seen: a fix queued about 5 min behind a full run.
- Fix:
  - fixes go to their own queue, `fix`: enqueue in `runs/review.py` (currently `queue="agent"`, stage `fix:...`), and route in `pipeline/stages.py`;
  - the worker (`pipeline/worker.py`) drains `fix` in its own loop, concurrently with the other queues, so a fix starts even while another run's agent stage is busy;
  - the run API exposes the fix phase: `waiting` (outbox row not yet claimed) or `running`. Choose the smallest field that fits the existing run schema, and regenerate `openapi.json`.
- Tests:
  - a fix enqueues on `fix`;
  - with a long agent task held in the other loop, a fix task is claimed and started (use the relay's own test helpers);
  - the phase changes from waiting to running.
- Keep the existing rules: outbox rows in the same transaction, compare-and-set status through `lifecycle.advance`, and unique task ids.

**U6. The same key-term suggestions repeat on many cards.**
- Seen: the soft `key_terms_kept` finding repeated nav-bar terms ("Solutions, Products…") on 4 cards.
- Fix:
  - drop terms that appear only in site navigation or chrome (build on `runs/packet.py` `_chrome` and `runs/checks.py` `_vocabulary`);
  - group what remains into **one** soft issue per run, listing per block which terms it drops;
  - it stays soft and never blocks.
- Test: nav-only terms are dropped; three blocks dropping terms yield one issue with three entries.

## Checks
- **Backend:** `cd backend && uv run pyright app && uv run ruff check app && uv run pytest -q tests ../evals/tests`.
- **Frontend:** `cd frontend && npm run check`.
- **Shared database:** stop the local dev worker and API before backend tests, and don't run the backend suite while the other lane's suite is running (`pgrep -f pytest`). The two lanes share the local Postgres.
