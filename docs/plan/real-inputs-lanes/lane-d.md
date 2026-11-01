# Lane D — aggressive placeholder eviction (owner-approved 2026-11-02)

Read [README.md](README.md) first: rules, model policy, gate, evidence index. One worker, one commit. Runs after C1 lands (it moves the files this stage relocates).

## D1 — the app package contains zero placeholder code

**Objective.** Every stub/fixture/placeholder moves out of `backend/app/` into the test tree. The production package ends with no fabricated data anywhere; fixtures live only where tests build them. Nothing user-facing changes; every test suite stays green, including the frontend e2e.

**Implement.**
1. **Relocate the test-only stubs.** `pipeline/words.py` (`stub_words`) and `pipeline/proposal_stub.py` (`stub_proposal`) have only test callers after C1 (verify with `rg "stub_words|stub_proposal" app/` → must be empty before you move them). Move them under `backend/tests/` (e.g. `tests/fixtures/stubs.py`), update the importing tests, delete the old files. Watch the stale-bytecode gotcha in project-learnings: remove `__pycache__` of deleted modules.
2. **Evict `FAKE_WORKER` from the app package.** Remove the flag branch from `app/main.py`; move `pipeline/fixture_engines.py` and its `fixtures/proposal.json` into the test tree as the tests' deterministic engines. The e2e and fixture-driven tests import it from there. Find every launcher that starts the API with `FAKE_WORKER=true` (frontend e2e scripts, docs commands, any Makefile/script in either package) and point it at a small test-only entrypoint that builds the app with the fixture engines (e.g. `tests/e2e_app.py` exposing an ASGI app). `app/main.py` ends with exactly one mode: real providers.
3. **Consequences to honor, not hide:** after this, a local dev API without provider env (notably the OpenAI key) fails loudly at preprocess with the configuration error — that is the intended behavior, not a regression. Keep `FixtureEngines` importable ONLY from tests (add it to the banned-imports test roots the A3 worker set up, alongside `mlx`, if that test guards app-code imports).
4. **Docs sweep:** FAKE_WORKER / fixture-worker mentions in `README.md`, `docs/plan/phases.md`, `docs/plan/phase3b.md`, `docs/plan/post-upload/handoff-2026-10-28.md`, and any script comments — update them to the tests-only reality. Dated logs stay untouched (README rule).

**Validation (all must pass before your single commit, prefix `RI:`).**
- `rg "stub_words|stub_proposal|fixture_engines|FAKE_WORKER" backend/app` → no matches.
- Backend: `cd backend && uv run ruff check . && uv run python scripts/check_layout.py && uv run pyright && uv run pytest -q` (expect the 270+ suite green; one e2e teardown ERROR that passes on rerun is the known flake, see project-learnings).
- Frontend e2e is the load-bearing check for this stage: start the API through the new test entrypoint and run `cd frontend && npm run e2e` — all 15 specs must pass. If the e2e cannot run against the relocated fixture wiring, stop and report instead of weakening a spec.

**Stop condition.** If the e2e launcher wiring is deeper than a test entrypoint (e.g. Playwright's webServer config builds the app itself in a way you cannot redirect), stop and report the exact chain; do not delete `FAKE_WORKER` while e2e has no replacement.