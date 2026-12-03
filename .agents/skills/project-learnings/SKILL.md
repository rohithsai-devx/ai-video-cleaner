---
name: project-learnings
description: "Repo-specific gotchas log for ai-video-cleaner — read before any code change here; append when you hit a non-obvious failure. The coding-powers loop counts edits here as captures."
---

# ai-video-cleaner — project learnings

The coding-powers self-improving loop's **local** memory. This is where *this* repo's gotchas live — the things you'd only know by breaking this codebase once. Global patterns belong elsewhere; ai-video-cleaner's surprises belong here.

## When to read
Before any code change in this repo — scan the entries below for the area you're touching. The coding-powers SessionStart hook reminds you this file exists; it does not read it for you.

## When to append
When you hit a non-obvious failure (bad data shape, 404-with-auth, migration collision, port conflict, a library that only works one way) and resolve it. One entry per gotcha. **Append only** — never rewrite history; corrections go in a new dated entry.

## Entry format
```
### <short title — the symptom>
- **Symptom:** what you observed
- **Root cause:** why it happened (the non-obvious bit)
- **Fix:** what resolved it
- **Takeaway:** the one-line rule to never repeat it
```

## Entries

<!-- append new gotchas below this line. First one is yours. -->
### A cancel during a pipeline stage waits; it never races the stage (2026-10-18)
- **Symptom:** a test that cancels a run from inside a stage's engine hangs.
- **Root cause:** `lifecycle.load` takes `FOR UPDATE`, so the cancel blocks on the row lock that the stage holds until it commits. The stage's own compare-and-set therefore cannot lose; `Lost` in `stages.handle` is defensive only.
- **Fix:** test cancellation before the stage runs (the stage then sees a non-matching status), not during it.
- **Takeaway:** don't try to provoke `Lost` from inside a locked stage; it deadlocks.

### `approved → failed` is not a legal transition (2026-10-18)
- **Symptom:** a render failure cannot mark the run failed straight away.
- **Root cause:** `run_transitions` allows `failed` from queued, preprocessing, agent_running and postprocessing, but not from approved, and the stage's rollback returns the run to `approved`.
- **Fix:** `stages._fail` goes `approved → postprocessing → failed`.
- **Takeaway:** a failure path must follow `run_transitions`, not just jump to `failed`.

### CI runs `ruff format --check` (2026-10-18)
- **Symptom:** `ruff check` passes locally but CI fails.
- **Root cause:** the CI workflow also checks formatting.
- **Fix:** run `uv run ruff format .` before you finish.
- **Takeaway:** local "done" means ruff check, ruff format --check, pyright, pytest and check_db.

### Playwright's default headless shell cannot run getDisplayMedia (2026-10-18)
- **Symptom:** the recorder e2e hangs on "Waiting for Chrome…"; `getDisplayMedia` never resolves, even with `--use-fake-ui-for-media-stream`.
- **Root cause:** Playwright's default headless Chromium is `chromium-headless-shell`, which has no screen-capture picker.
- **Fix:** in the spec, `test.use({ channel: "chromium", launchOptions: { args: ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream", "--auto-select-desktop-capture-source=Entire screen"] } })` (full Chromium, new headless mode). See `frontend/e2e/record.spec.ts`.
- **Takeaway:** any capture test needs `channel: "chromium"`, not the default headless shell.

### The proxy refuses page.request writes without an Origin header (2026-10-18)
- **Symptom:** e2e setup calls such as `page.request.post("/api/videos")` get 403.
- **Root cause:** the same-origin proxy rejects state-changing requests whose `Origin` is missing or foreign (CSRF guard). Browsers add `Origin`; Playwright's `page.request` does not.
- **Fix:** send `headers: { origin: "http://localhost:3000" }` (see `frontend/e2e/helpers.ts`).
- **Takeaway:** API calls from tests that skip the browser must set `Origin` explicitly.

### Backend tests flake while the dev API runs (2026-10-18)
- **Symptom:** 1-2 tests fail intermittently at `tests/factories.py` (`rowcount == 1` in `_run_awaiting_review`), and pass when rerun.
- **Root cause:** pytest and a local `uvicorn` with `FAKE_WORKER=true` share the `avc` database. The dev server's in-process worker picks up runs the tests enqueue and advances them, racing the factory's compare-and-set.
- **Fix:** stop the dev API before `uv run pytest` (90/90 stable with it stopped). CI is unaffected because it runs no dev server.
- **Takeaway:** never run the backend suite next to a live `FAKE_WORKER` API on the same database.

### Fixture worker proposal exceeds its reported duration (2026-10-27)
- **Symptom:** the full API e2e flow reached review but approval returned 422 for proposal spans after 12 seconds.
- **Root cause:** `FixtureEngines.preprocess` reported a 12-second video while its canned proposal uses the 60-second demo timeline.
- **Fix:** keep the fixture preprocess duration at 60 seconds and align the pipeline test expectation.
- **Takeaway:** fixture media duration must cover the proposal's source timeline.

### Deleted backend packages can leave layout-breaking bytecode (2026-10-27)
- **Symptom:** `check_layout.py` reports a removed domain as an unallowed package after its source files are deleted.
- **Root cause:** Python leaves an `__pycache__` directory under the deleted package, and the layout check still sees the directory.
- **Fix:** remove stale package bytecode directories when deleting the package.
- **Takeaway:** rerun the layout check after package deletion and clean generated cache directories before diagnosing a source layout issue.

### Psycopg returns numeric durations as Decimal (2026-10-27)
- **Symptom:** multiplying a video duration by a floating-point median raises a Decimal/float `TypeError`.
- **Root cause:** psycopg decodes PostgreSQL `numeric` columns as `Decimal`, while elapsed-time ratios are floats.
- **Fix:** convert database durations to `float` before combining them with floating-point rates.
- **Takeaway:** normalize numeric database values before mixing them with computed floats.

### Imported API fixtures need their dependencies imported too (2026-10-27)
- **Symptom:** a test importing the `api` fixture from `tests.factories` errors with `fixture 'published' not found`.
- **Root cause:** pytest discovers an imported fixture when the test module imports it, but does not automatically register its fixture dependencies from the fixture's defining module.
- **Fix:** import `published` from `tests.factories` in the test module that imports `api`.
- **Takeaway:** when reusing a fixture across test modules, import its fixture dependencies as well.

### Existing outbox rows may predate attempt payloads (2026-10-27)
- **Symptom:** relay claim raises `KeyError: 'attempt'` on an unsent task after the D1 payload change.
- **Root cause:** a local database can retain pre-D1 outbox rows whose payload contains only `run_id`.
- **Fix:** treat a missing payload attempt as attempt 1; new enqueues still always include the attempt.
- **Takeaway:** when adding required fields to durable queued payloads, preserve a safe default for already stored rows.

### Share creation still requires explicit link visibility (2026-10-27)
- **Symptom:** TypeScript rejects a cleaned share request that only sends `kind` after the UI options are removed.
- **Root cause:** the generated `ShareCreate` request keeps `visibility` required even though the backend defaults it.
- **Fix:** send `visibility: "link"` and `expires_at: null` as fixed values when creating a cleaned link.
- **Takeaway:** keep the settled visibility and expiry values explicit when removing their controls from the share UI.

### Playwright e2e JSON fixtures use Node import attributes (2026-10-27)
- **Symptom:** Playwright reports that importing a JSON fixture needs a `type: json` attribute, then discovers no tests.
- **Root cause:** Playwright loads e2e specs through Node's ESM loader, which does not use the frontend bundler's JSON import behavior.
- **Fix:** read the fixture with `readFileSync(new URL(..., import.meta.url), "utf8")` and parse it.
- **Takeaway:** use Node file APIs for JSON fixture imports in e2e specs.

### Intermittent teardown error in test_record_review_approve_done (2026-11-02)
- **Symptom:** full-suite pytest ends with "ERROR at teardown ... RuntimeError: Event loop is closed" on the e2e record-review-approve test; reruns pass.
- **Root cause:** transient async teardown of the in-test uvicorn event loop; appears under concurrent/parallel suite runs, never in isolation. First seen during the wave-2 gate (two workers' gates/pytest overlapping).
- **Fix:** rerun the suite; treat a single teardown ERROR with a passing rerun as a flake, not a regression — but never ignore two in a row.
- **Takeaway:** gate commands that run pytest concurrently against the shared compose DB can surface this; sequence heavyweight verifications when possible.

### Correction: the dev API no longer has a fake worker (2026-11-02)
- **Supersedes:** "Backend tests flake while the dev API runs (2026-10-18)" — `FAKE_WORKER` was removed in D1.
- **Now:** `uvicorn app.main:app` runs real providers only (it fails at preprocess without `OPENAI_API_KEY`). The fixture worker runs only through the tests-only API `uv run uvicorn tests.e2e.app:app --port 8000` (from `backend/`), which is what the Playwright suite needs.
- **Same rule still applies:** that tests-only API runs an in-process worker on the shared `avc` database, so stop it before `uv run pytest`.
- **Takeaway:** stop servers with `pkill -f "uvicorn tests.e2e.app"`, not `lsof -ti :8000 | xargs kill` (that also kills `next dev`).

### A new enum label needs its own migration file (2026-11-02)
- **Symptom:** a migration that adds `run_status` value `fixing` and inserts `run_transitions` rows using it fails ("unsafe use of new value").
- **Root cause:** `scripts/migrate.py` runs each file in one transaction, and Postgres cannot use an enum label in the transaction that added it.
- **Fix:** `12_run_status_fixing.sql` adds the label; `13_run_fixing_transitions.sql` uses it. Put the label last in the Python `Literal` too: `tests/contracts/test_models.py` appends `add value` labels at the end, ignoring `after`.
- **Takeaway:** enum add-value and its first use go in separate numbered files; no `after` clause.

### app/runs may not import app.pipeline (2026-11-02)
- **Symptom:** `check_layout.py` fails: "app/runs/review.py imports app.pipeline.media; the pipeline is started by app.main only".
- **Root cause:** the API side cannot depend on the worker package; the reverse (pipeline -> runs) is allowed.
- **Fix:** shared pure code lives under `app/runs/` (`timeline.py` with `plan_render`, `voice_clips.py` with the clip key); `pipeline/media.py` imports it.
- **Takeaway:** anything both the review API and the worker need goes in `app/runs/`, not `app/pipeline/`.

### Parallel workers in one worktree can discard each other's edits (2026-11-02)
- **Symptom:** lane B ran repo-wide `ruff --fix`/`ruff format`, saw diffs in files it did not own, and `git checkout --` them, wiping lane A's uncommitted work.
- **Root cause:** both workflow workers share one working tree; to a worker another lane's uncommitted edits look like stray churn.
- **Fix:** checkpoint with a WIP commit before each wave (squash at the end); briefs forbid git checkout/restore/stash/reset and formatting outside owned files.
- **Takeaway:** never let a worker discard changes it did not make; format only your own files.

### Plan retries need the script's segment mapping (2026-11-02)
- **Symptom:** a retry cannot restore picture for a block whose entries were all cut.
- **Root cause:** cut entries may omit `block_id`; filtering a block-scoped patch by existing entry block ids drops valid repairs.
- **Fix:** include the affected script blocks' `seg_ids` in the plan patch allowlist.
- **Takeaway:** use both the script's segment mapping and entry block ids when locating a block's picture.

### Scene labels do not identify segments (2026-11-03)
- **Symptom:** live narration refers to scenes as `1`, `2`, etc., exhausting coverage retries.
- **Root cause:** the prompt rendered scene numbers without the actual `seg_id` or precise source times.
- **Fix:** include both in each scene header; validate references before source-dependent grading.
- **Takeaway:** model outputs need the same stable identifiers that the mechanical checks consume.

### Correction: shared async clients need one test event loop (2026-11-03)
- **Supersedes:** treating the Redis teardown error in `test_record_review_approve_done` as a transient flake.
- **Root cause:** session-scoped pools and the cached Redis client crossed function-scoped test loops.
- **Fix:** set both fixture and test loop defaults to `session`, and close Redis before the session ends.
- **Takeaway:** keep async client lifetimes within the event loop that owns them.

### Split scenes need entry identity; retained cuts need block compatibility (2026-11-03)
- **Symptom:** Fix with AI shortens narration but changes the wrong cut or leaves narration silent after regrouping.
- **Root cause:** several plan entries share a scene ID, while the renderer selects narration by block ID. Scene-only patch lookup and coverage checks hide both mismatches.
- **Fix:** index entries in revision prompts, validate identity before enforcing block scope, preserve only compatible plans, and check AI picture coverage by its assigned narration block.
- **Takeaway:** use the renderer’s actual block/entry relationships when validating or repairing a stored plan; scene IDs alone are not unique cut identities.

### Rounded video metadata rejected a valid Fix with AI result (2026-11-03)
- **Symptom:** model output passes graph checks, but saving the fix rejects its last cut as outside the recording by one millisecond.
- **Root cause:** graph checks use preprocess.duration (47.821), while RunRef preferred videos.duration_s rounded to hundredths (47.82). Earlier replay checks bypassed the real save seam and missed the mismatch.
- **Fix:** RunRef prefers measured preprocess duration once available; metadata remains the fallback before preprocessing. Verify captured output through save_fix itself and log its rejection checks.
- **Takeaway:** graph, save, and render validation must share the same precise duration; a graph-only replay does not verify proposal persistence.

### Saving a split-scene proposal failed even without cut edits (2026-11-03)
- **Symptom:** save returns422 for unchanged proposal; UI points to Needs you with no blocking cards and leaves unsaved edits disabling render.
- **Root cause:** manual-save trust validation treated seg_id as a unique entry ID even though a scene can have several cuts. Error handling treated every422 as a failed rendering check. Generated spot choices can also violate timing while cards still describe only the saved proposal.
- **Fix:** compare immutable cut fields at each existing entry position, match edit history by position, and distinguish refused edits from rendering failures. Generated-choice validation remains a separate unresolved behavior.
- **Takeaway:** split scenes require entry identity across all agent and human edit paths; never infer a422 reason from status alone.

### The backend suite blocks silently when Redis is down (2026-11-04)
- **Symptom:** `uv run pytest -q` hangs for minutes with no output; the process shows 0% CPU, an idle Postgres connection, and no query in flight, so it looks like a code deadlock.
- **Root cause:** `tests/conftest.py` uses `app.shared.events` (`REDIS_URL=redis://localhost:63799/0` in `backend/.env`), and with no Redis server the client waits instead of raising.
- **Fix:** `docker compose up -d postgres redis gcs` before pytest. After Redis started, the full suite ran 366 passed / 1 skipped in 13 s.
- **Takeaway:** start all three compose services before the backend suite; a CPU-idle pytest means a missing service, not a test loop. Never conclude "the suite is broken" from a silent hang.

### A chosen fix must be rechecked with source="user", not the agent default (2026-11-04)
- **Symptom:** a spot option that the viewer could save cleanly is never offered, or an option is validated against a rule the viewer's save does not apply.
- **Root cause:** `recheck(..., source=...)` only runs `fix_options_respected` for `source="agent"`; `review.save_edit` and `save_fix` pass `"user"`. Spot validation in `agent/nodes/spot_writer.py` rechecked with the default, so a speed-up option was judged as an agent proposal on a run with `slow_parts` off.
- **Fix:** `_open_pairs` passes `source="user"` and the review API's `VOICE_WPS`, so generation and save judge the same draft by the same numbers. Guarded by `test_a_speed_fix_is_judged_as_the_viewers_choice_not_the_agents`.
- **Takeaway:** any pre-save validation must use the same `source` and word rate as the save it predicts; the default is the wrong side of that seam.

### Parallel lane agents and the shared database (2026-11-27)
- **Symptom:** parallel implementer lanes would collide on the one local Postgres if each ran the full backend suite.
- **Fix:** lanes run unit tests with `uv run pytest --noconftest` and a dummy DB URL; DB-backed tests and `scripts/check_db.py` run once, by the coordinator, after merging. Agent worktrees can start from a stale base: check `git log -1` and reset to the intended commit first. Symlink the gitignored `evals/renders` and `evals/data` into a lane worktree to use `evals/diagnostics/` replays.
- **Takeaway:** parallel lanes verify offline; the full suite is a post-merge gate.

### A benchmark during a network outage reports false product failures (2026-11-27)
- **Symptom:** cases fail with `ProviderError: provider request failed`, `NodeRetriesExhausted`, or `nodename nor servname provided`, and quality judges hit `APIConnectionError`.
- **Root cause:** a DNS/connection outage; the agent used to retry instantly (fixed by `providers/retry.py`, 60 s budget).
- **Fix:** rerun those cases; `run_eval.py` has no resume, so wrap `run_eval.main` with a runner that returns `None` for finished case ids.
- **Takeaway:** check the failure's latency (1–20 ms means no connection) before treating a crash as a product bug.
