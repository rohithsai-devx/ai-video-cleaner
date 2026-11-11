// Issue #5: run estimate shows nonsense ("about 786 minutes left"). One bounded backend fix.
const task = `
OBJECTIVE
Fix one bug in the run-time estimate so it can never show an absurd label, without adding a migration, a schema change or a frontend change.

REPO
/Users/rohithsai/.superset/worktrees/ai-video-cleaner/translucent-science-a8d82136, branch greeting-stepwise-check-i-a8d82136.

PATHS (only these)
- backend/app/videos/router.py — only _estimate_run_seconds and its call site.
- backend/tests/videos/test_api.py — append tests.

THE BUG (already diagnosed; do not re-investigate)
_estimate_run_seconds takes the median of (finished_at - started_at) / source duration over the workspace's last 20 runs with status done, then returns ceil(duration_s * median). Wall-clock life-cycle time includes time the run was idle, so the sample is poisoned:

- run 9743076d: started 2026-11-03 15:41, finished 2026-11-04 14:33 (sat paused overnight, finished later) on a 47.82 s recording -> rate 1720.7
- 18 e2e/fixture runs: under a second on 60 s recordings -> rate ~0.0005
- one real run: 7 m 20 s on 47.82 s -> rate 9.2

With 786 minutes = 47,160 s on a 47.82 s recording, the median rate was ~986. Today the same window's median is ~0, so the same page would say "almost done" while the worker is still running. Both extremes are wrong. The frontend renders "about N minutes left" from this value and shows nothing when it is null (frontend/src/features/runs/run-progress.ts:116-138), so null is a legal, safe answer.

WHAT TO IMPLEMENT
Keep the median-of-rates approach but make the sample honest:
1. Drop implausible rates before taking the median. Reject a run whose rate is above 120 (more than two minutes of wall clock per second of video; the real pipeline sits under 10) and below 0.2 (a run that finished in a fraction of its own length did no real work: fixtures and e2e runs). Document both bounds in a comment with the reasoning above.
2. After computing the estimate, refuse to return an implausible value: if it exceeds 60 * duration_s + 300 seconds, return None.
3. No sample left after filtering, or duration_s is None: return None (already the case for the latter).
Do not add a migration, do not read new tables, and note in a comment that per-stage timings are not stored (run_transitions holds only the transition matrix, no timestamps), which is why the rate sample is filtered rather than measured from work time.

TESTS TO ADD (append to backend/tests/videos/test_api.py; the existing estimate test at ~line 223 must keep passing unchanged: rates 0.5 and 2.0 with a 62 s target -> 78)
- An overnight run (rate ~1720) plus sub-second fixture runs (rate ~0.0005) leaves no usable sample: estimated_run_seconds is None, and the response stays 200.
- A window with one implausible run and one real run (rate 9.2) uses only the real one: the estimate equals ceil(duration * 9.2), not something derived from the poisoned run.
- A window of only real runs keeps the current behaviour (the existing test covers it; do not change its numbers).
- A duration-less video still returns None.

INVARIANT
- The response field stays estimated_run_seconds: int | None; null means "show no label".
- No new query that changes tenancy or RLS behaviour: keep the existing single statement over the caller's workspace and the status = 'done' filter.
- Do not change the frontend, the API schema, or the OpenAPI export.
- Do not run repo-wide formatters; format only the files you touch.

CHECK
cd backend && uv run pytest tests/videos -q
cd backend && uv run pytest -q
cd backend && uv run ruff check app tests && uv run ruff format --check app/videos tests/videos && uv run pyright && uv run python scripts/check_layout.py
Report pass counts and the new estimate for the real workspace window if you can compute it without touching data.

STOP
Stop after those files pass. Return an evidence receipt: what changed with path:line, the tests you added and what they would catch, the check results, and anything you deliberately did not do.
`;

const out = await runs.run("issue-5", {
  agent: "worker",
  model: "ollama-cloud/glm-5.3",
  thinking: "high",
  timeoutMs: 900000,
  task,
});

return { worker: out };
