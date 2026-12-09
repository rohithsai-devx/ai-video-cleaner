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

### A new enum label needs its own migration file (2026-11-02)
- **Symptom:** a migration that adds `run_status` value `fixing` and inserts `run_transitions` rows using it fails ("unsafe use of new value").
- **Root cause:** `scripts/migrate.py` runs each file in one transaction, and Postgres cannot use an enum label in the transaction that added it.
- **Fix:** `12_run_status_fixing.sql` adds the label; `13_run_fixing_transitions.sql` uses it. Put the label last in the Python `Literal` too: `tests/contracts/test_models.py` appends `add value` labels at the end, ignoring `after`.
- **Takeaway:** enum add-value and its first use go in separate numbered files; no `after` clause.

### Parallel workers in one worktree can discard each other's edits (2026-11-02)
- **Symptom:** lane B ran repo-wide `ruff --fix`/`ruff format`, saw diffs in files it did not own, and `git checkout --` them, wiping lane A's uncommitted work.
- **Root cause:** both workflow workers share one working tree; to a worker another lane's uncommitted edits look like stray churn.
- **Fix:** checkpoint with a WIP commit before each wave (squash at the end); briefs forbid git checkout/restore/stash/reset and formatting outside owned files.
- **Takeaway:** never let a worker discard changes it did not make; format only your own files.

### Correction: shared async clients need one test event loop (2026-11-03)
- **Supersedes:** treating the Redis teardown error in `test_record_review_approve_done` as a transient flake.
- **Root cause:** session-scoped pools and the cached Redis client crossed function-scoped test loops.
- **Fix:** set both fixture and test loop defaults to `session`, and close Redis before the session ends.
- **Takeaway:** keep async client lifetimes within the event loop that owns them.

### The backend suite blocks silently when Redis is down (2026-11-04)
- **Symptom:** `uv run pytest -q` hangs for minutes with no output; the process shows 0% CPU, an idle Postgres connection, and no query in flight, so it looks like a code deadlock.
- **Root cause:** `tests/conftest.py` uses `app.shared.events` (`REDIS_URL=redis://localhost:63799/0` in `backend/.env`), and with no Redis server the client waits instead of raising.
- **Fix:** `docker compose up -d postgres redis gcs` before pytest. After Redis started, the full suite ran 366 passed / 1 skipped in 13 s.
- **Takeaway:** start all three compose services before the backend suite; a CPU-idle pytest means a missing service, not a test loop. Never conclude "the suite is broken" from a silent hang.

### Parallel lane agents and the shared database (2026-11-27)
- **Symptom:** parallel implementer lanes would collide on the one local Postgres if each ran the full backend suite.
- **Fix:** lanes run unit tests with `uv run pytest --noconftest` and a dummy DB URL; DB-backed tests and `scripts/check_db.py` run once, by the coordinator, after merging. Agent worktrees can start from a stale base: check `git log -1` and reset to the intended commit first. Symlink the gitignored `evals/renders` and `evals/data` into a lane worktree to use `evals/diagnostics/` replays.
- **Takeaway:** parallel lanes verify offline; the full suite is a post-merge gate.

### A benchmark during a network outage reports false product failures (2026-11-27)
- **Symptom:** cases fail with `ProviderError: provider request failed`, `NodeRetriesExhausted`, or `nodename nor servname provided`, and quality judges hit `APIConnectionError`.
- **Root cause:** a DNS/connection outage; the agent used to retry instantly (fixed by `providers/retry.py`, 60 s budget).
- **Fix:** rerun those cases; `run_eval.py` has no resume, so wrap `run_eval.main` with a runner that returns `None` for finished case ids.
- **Takeaway:** check the failure's latency (1–20 ms means no connection) before treating a crash as a product bug.

### FFmpeg builds differ on ASS support (2026-12-05)
- **Symptom:** A worker can preprocess and encode MP4 locally but cannot burn in captions or click rings.
- **Root cause:** Those overlays use the `ass` filter. The installed Homebrew FFmpeg build on this machine omitted libass.
- **Fix:** Check `ffmpeg -hide_banner -filters` and run the worker with a libass-enabled FFmpeg earlier on PATH. The existing Docker worker image includes the filter.
- **Takeaway:** Verify the actual FFmpeg filters before treating a caption-render failure as an editor or playback-plan bug.

### Duplicate narration lines can share a mutable audio view (2026-12-05)
- **Symptom:** A draft read raises a signed-URL lookup error after identical narration lines become ready.
- **Root cause:** Both lines are attached to one cached LineAudio instance. A deep copy preserves that alias, so mutating the first line changes the second line's lookup key.
- **Fix:** Assign each signed line its own LineAudio copy with the replacement URL.
- **Takeaway:** Treat content-addressed audio views as shared values when converting storage URIs to read URLs.

### Backend fixtures can leave synthetic outbox rows (2026-12-05)
- **Symptom:** The real worker exits with `KeyError: 'job_id'` when started after the backend test suite.
- **Root cause:** Some database tests insert relay fixtures that do not contain a worker payload.
- **Fix:** Run browser tests against a separate freshly migrated database.
- **Takeaway:** Keep the real worker off the pytest database.

### A new jobs kind check does not match `kind in` (2026-12-07)
- **Symptom:** `08_agent_jobs.sql` fails with `constraint "jobs_kind_check" for relation "jobs" already exists`.
- **Root cause:** Postgres stores a `check (kind in (...))` as `kind = ANY (ARRAY[...])`, so a lookup for `kind in` never finds the constraint from `01_schema.sql` and the named add collides.
- **Fix:** Drop the jobs check whose definition mentions both `kind` and `render`, then add the constraint that includes `agent`.
- **Takeaway:** Match `pg_get_constraintdef` output, which rewrites `IN` to `ANY`, when a later migration replaces a check.

### Sync stream_events v2 is not implemented (2026-12-07)
- **Symptom:** The first editor turn fails with `NotImplementedError: stream_events(version='v2') is not supported` and the UI says the editor failed unexpectedly.
- **Root cause:** langchain-core's synchronous `stream_events` only exists for v3 on a subclass that implements it. LangGraph tells you to use `astream_events` for v2.
- **Fix:** Run `agent.astream_events(..., version="v2")` with `asyncio.run` on the producer thread. Tools still `wait()` onto the worker loop, which stays free while it blocks on the event queue.
- **Takeaway:** Do not call synchronous `stream_events` v2. Keep the agent stream off the worker loop so tool coroutines can run there.

### gpt-6-luna rejects tools unless reasoning effort is none (2026-12-08)
- **Symptom:** The editor turn reaches OpenAI and fails with 400: `Function tools with reasoning_effort are not supported for gpt-6-luna in /v1/chat/completions`.
- **Root cause:** The direct chat helper sets `reasoning_effort` to `none` when tools are present. The LangChain `ChatOpenAI` used by the agent did not, so the API default plus the bound tools was rejected.
- **Fix:** Construct the agent and summarizer models with `reasoning_effort="none"`.
- **Takeaway:** Any gpt-6-luna call that binds tools on `/v1/chat/completions` must send `reasoning_effort=none`.

### Vision on OpenAI uses gpt-5.4, not Astra (2026-12-08)
- **Symptom:** The Modal vision endpoint 429s after the first scene, and pointing vision at gpt-6.2-astra would still fail the subagent.
- **Root cause:** gpt-6.2-astra accepts images on chat completions, but its tool calls require the Responses API. The vision client uses chat completions and binds tools.
- **Fix:** Set `GEMMA_BASE_URL` to `https://api.openai.com/v1`, copy `OPENAI_API_KEY` into `GEMMA_API_KEY`, and set `GEMMA_MODEL=gpt-5.4`. The vision client sends `reasoning_effort=none`.
- **Takeaway:** For this client, the vision model must accept images and function tools on `/v1/chat/completions`. That is `gpt-5.4`.
