// Video summary: one text-model call at the end of the screen analyst stage, stored on the run,
// rendered in the packet under the intent. Same rail as the intent; no new provider.
const task = `
OBJECTIVE
Add a short whole-video summary produced by the text model at the end of the vlm_context stage, store it on the run, and render it in the scene packet under the intent so the writer knows what the video is as a whole.

REPO
/Users/rohithsai/.superset/worktrees/ai-video-cleaner/translucent-science-a8d82136, branch greeting-stepwise-check-i-a8d82136.

BACKGROUND (already shipped; do not redo)
- runs.intent exists (docs/design/sql/14_runs_intent.sql), AgentState.intent exists, and build_packet/render_scenes render an "INTENT (in the maker's words): ..." line above the scenes. With no intent the rendering is byte-identical to before.
- vlm_context.py now walks segments sequentially, selects at most 6 frames, keeps a rolling story of the previous two segments (story_line: "seg_02 9.8-23.7s: <label>; did: <2 actions>; said: <12 words>") and passes it as hints["story"].
- backend/app/providers/bundle.py:71 complete(call, messages, schema) uses the configured chat model (settings.openai_chat_model, currently gpt-6-luna) and writes a provider_calls row. Use that for the summary: it is a text job, not a vision job.
- backend/app/agent/nodes/spot_writer.py shows the house pattern for a structured chat call with repair (call_with_repair) and for degrading with a flag instead of failing the run.

PATHS (only these)
- docs/design/sql/15_runs_summary.sql (new; next free number is 15)
- backend/app/contracts/pipeline.py (AgentState, and a small VideoSummary schema if you keep it there)
- backend/app/runs/packet.py
- backend/app/runs/checks.py (only the scene_packet wrapper)
- backend/app/runs/schemas.py (Run)
- backend/app/runs/lifecycle.py (RunRef and the row mapping)
- backend/app/agent/agent.py and backend/app/agent/run.py (state seeding only)
- backend/app/agent/nodes/vlm_context.py
- backend/app/agent/prompts.py (a new VIDEO_SUMMARY prompt and one writer bullet)
- tests: backend/tests/runs/test_packet.py, backend/tests/agent/test_vlm_context.py, backend/tests/agent/test_scene_context.py, plus the run-create test if it asserts the run fields

WHAT TO IMPLEMENT
1. Migration 15_runs_summary.sql: alter table runs add column summary text; nullable, no default, no RLS change (the column inherits the row's policies).
2. AgentState.summary: str = "". Run row mapping gains summary, and RunRef carries it (same shape as intent), so the agent stage and the fix stage both read it.
3. In vlm_context.py, after the segment loop and only when at least one segment was described, make ONE call:
   - call = make_call(..., "vlm_context_summary") so the provider_calls stage is distinguishable
   - messages: [{role: system, content: VIDEO_SUMMARY}, {role: user, content: json of {"intent": state.intent, "segments": [one story_line per described segment]}}]
   - schema: a small pydantic model with one field, summary: str
   - wrap in call_with_repair like the other structured calls
   - then clamp in CODE, not just in the prompt: keep at most 40 words and 300 characters, normalise whitespace. A model cannot be trusted to respect a length; the clamp is mechanical.
   - return {"seg_contexts": contexts, "summary": clamped}
   - if the call still fails after repairs: do not raise. Return summary "" and add the flag "summary_failed" (the run continues; the writer already works without a summary).
4. A run that already has a stored summary must not pay for it again: seed state.summary from the run row, and in vlm_context skip the call when state.summary is non-empty (a Fix with AI reuses the stored summary; it describes the recording, not a script version).
5. Persist: the agent stage writes the summary to runs.summary in the same transaction that already saves the proposal (stages.py is not in your path list, so instead: if the proposal save path already stores run fields, extend it; otherwise have the lifecycle advance carry it). Keep the write inside the existing worker transaction, never a second one.
6. packet.py: ScenePacket carries summary; build_packet(pre, seg_contexts, transcript_ctx, intent=None, summary=None); render_scenes emits, under the INTENT line and above the scenes:
   SUMMARY (what this video shows): <summary>
   With an empty summary the output stays byte-identical to the intent-only rendering, and with both empty it stays identical to the original. Thread the field through checks.scene_packet (no check reads it) and every build_packet/scene_packet caller.
7. prompts.py:
   - VIDEO_SUMMARY: a short system prompt: you are given the maker's intent and a line per scene; write ONE or TWO sentences saying what this video shows and what it is for, in the maker's terms. No scene-by-scene recap, no camera or recorder talk, no invented content, English only.
   - one writer bullet: "A SUMMARY line may appear above the scenes. It says what the video shows as a whole: use it to decide what matters in each block, never to write a recap of it."

INVARIANT
- No new provider, no new model name in code (use bundle.complete's configured chat model), exactly one extra call per run, no images in that call.
- Mechanical checks never read the summary; it is judgement, like the intent.
- Do not change segmentation, the frame selection, the rolling story, or the writer's existing bullets.
- app/agent must not import app.pipeline. Format only the files you touch. Regenerate openapi.json and the frontend schema if the Run model changes, and pass their check gates.

CHECK
cd backend && uv run python scripts/migrate.py
cd backend && uv run pytest tests/agent tests/runs -q
cd backend && uv run pytest -q
cd backend && uv run ruff check app tests && uv run ruff format --check app tests && uv run pyright && uv run python scripts/check_layout.py && uv run python scripts/export_openapi.py --check
Report pass counts.

TESTS (minimum evidence)
- render_scenes is byte-identical with no intent and no summary; contains INTENT then SUMMARY then the first SCENE when both exist.
- vlm_context makes exactly one summary call for a run with no stored summary, its user message carries the intent and one line per described segment, and the result is clamped (feed a 200-word output, assert <= 40 words / 300 chars).
- a run whose row already has a summary makes no summary call, and the state still carries it.
- a failing summary call yields summary "" and the "summary_failed" flag, with the segments still returned.
- the run row round-trips its summary, and the fix seed keeps it.

STOP
Stop after those files pass. Return an evidence receipt: what changed with path:line, the tests and what they would catch, the check results, and anything you deliberately did not do.
`;

const out = await runs.run("summary", {
  agent: "worker",
  model: "ollama-cloud/glm-5.3",
  thinking: "high",
  timeoutMs: 1800000,
  task,
});

return { worker: out };
