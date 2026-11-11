// User intent: one small end-to-end change. The intent string is entered by the maker, stored on the
// run, carried in AgentState, and rendered once at the top of the scene packet so every node that
// already reads the packet gets it for free.
const task = `
OBJECTIVE
Add an optional "what this video is for" intent to a run, carry it into the agent state, and render it at the top of the scene packet. One field, one column, one prompt block. Do not build a review or eval for it.

REPO
/Users/rohithsai/.superset/worktrees/ai-video-cleaner/translucent-science-a8d82136, branch greeting-stepwise-check-i-a8d82136.

WHY IT GOES IN THE PACKET (the owner's decision; do not restructure it)
The packet is the one place every consumer already reads: script_writer, the reviewer (via the same rendered scenes), video_editor and spot_writer. Putting the intent there means one change reaches all of them and the writer stops describing the recording and starts serving a purpose. Do NOT add the intent to the orchestrator's routing prompt and do NOT repeat it in every node's system prompt.

PATHS (only these)
- docs/design/sql/14_runs_intent.sql (new; the next free number is 14)
- backend/app/contracts/pipeline.py (AgentState, and the packet types if needed)
- backend/app/runs/schemas.py (RunCreate, Run)
- backend/app/runs/router.py (run create; the row it returns)
- backend/app/runs/packet.py (build_packet, render_scenes)
- backend/app/runs/checks.py — only the scene_packet() wrapper, to thread the intent through
- backend/app/runs/review.py — only where build_packet/scene_packet is called and where AgentState is seeded for a fix
- backend/app/agent/agent.py (initial_state) and backend/app/agent/run.py (fix_state)
- backend/app/agent/prompts.py — one bullet where the writer is told what to write, referencing the INTENT block
- frontend/src/features/videos/video-screen.tsx — one optional textarea next to the existing "Clean this video" settings
- tests: backend/tests/runs/test_packet.py, backend/tests/agent/* (packet assertions), and whatever run-create test exists

WHAT TO IMPLEMENT
1. Migration 14_runs_intent.sql: ALTER TABLE runs ADD COLUMN intent text; nullable, no default, no RLS change (the column inherits the row's policies). Follow the existing files' style and keep the migration idempotent-safe in the same way they are.
2. Contract: AgentState.intent: str = "" and a matching optional field on the run row mapping. RunCreate gains intent: str | None = None with a sane max length (e.g. 1000 chars). Run exposes it so the UI can show it back.
3. Persist on run create in the same transaction as today. Empty or whitespace-only input stores NULL.
4. build_packet(pre, seg_contexts, transcript_ctx, intent: str | None = None). render_scenes emits, when intent is non-empty, a block above the first scene:
   INTENT (in the maker's words): <text>
   and the scenes follow unchanged. When the intent is empty, render_scenes output must be byte-identical to today's output (this matters: existing golden tests and prompt-cache hits depend on it).
5. Thread intent everywhere build_packet/scene_packet is called: the agent stage seed, the fix seed (fix_state), recheck's scene_packet wrapper, and anything else that takes (pre, seg_contexts, transcript_ctx).
6. prompts.py: add exactly one bullet to the writer's shared input, next to the existing "Never summarise or describe the recording" bullet:
   - Serve the INTENT line at the top of the scenes: it says what this video is for and how it should come across. Write what serves that purpose, not a description of the screen. If the recording cannot serve the intent, say so in one short line instead of inventing.
   Do not touch any other prompt text.
7. Frontend: one labelled, optional textarea ("What is this video for? Optional. One or two sentences; the AI reads it before it writes."), sent in the POST that creates the run, and pre-filled when the run already has an intent. Keep it inside the existing settings panel and match its styling; add no new component. Respect the copy rules: no ids, no check names, no em-dashes.

INVARIANT
- Empty intent is always legal: no validation that blocks a run, and no behaviour change when it is absent.
- Mechanical checks never read the intent. Intent is judgement; it lives in the packet and the prompts only.
- No change to the run status machine, the outbox shape, or the task ids.
- Regenerate backend/openapi.json with the repo script and frontend/src/api/generated/schema.d.ts with npm run gen:api; both must pass their --check gates.
- backend/app/runs must not import app.pipeline. Format only the files you touch.

CHECK
cd backend && uv run python scripts/migrate.py
cd backend && uv run pytest tests/runs/test_packet.py tests/agent tests/pipeline -q
cd backend && uv run pytest -q
cd backend && uv run ruff check app tests && uv run ruff format --check app tests && uv run pyright && uv run python scripts/check_layout.py && uv run python scripts/export_openapi.py --check
cd frontend && npm run check
Report pass counts. Minimum evidence: a test proving render_scenes is byte-identical without an intent and contains the INTENT block with one; a test proving the agent state carries the intent from the run row into the packet; a frontend test proving the textarea value is posted in the run-create body.

STOP
Stop after those files pass. Return an evidence receipt: what changed with path:line, the tests and what they would catch, check results, and anything you deliberately did not do.
`;

const out = await runs.run("intent", {
  agent: "worker",
  model: "ollama-cloud/glm-5.3",
  thinking: "high",
  timeoutMs: 1500000,
  task,
});

return { worker: out };
