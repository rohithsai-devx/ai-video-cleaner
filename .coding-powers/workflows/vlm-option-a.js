// Option A for the screen analyst: rolling context between segments, a frame diet, and prompt discipline.
// No provider signature change: extra context rides in the existing `hints` dict.
const task = `
OBJECTIVE
Improve what the screen analyst (vlm_context) can see and know, so its labels describe a step instead of a flipbook, and stop recorder chrome entering labels and actions. Three changes, no new calls, no contract change.

REPO
/Users/rohithsai/.superset/worktrees/ai-video-cleaner/translucent-science-a8d82136, branch greeting-stepwise-check-i-a8d82136.

CONFIRMED BACKGROUND (verified; do not re-investigate)
- Segments are computed in backend/app/pipeline/segment.py:8 from ffmpeg scene scores: cuts where frame diff > 0.3, merged under 2 s, split over 15 s. A segment therefore holds several small actions.
- backend/app/agent/nodes/vlm_context.py describes one segment per call, in a sequential loop, and today passes only that segment's frame URIs, its spoken words, and {seg_id, start, end}. It gives the model no knowledge of what came before.
- The real recording produced these labels/actions, which is the failure to fix: label "starts recording and tours the devx labs careers page"; actions "recording setup shows Waiting for Chrome...", "recording starts, live preview timer 00:00 / 15:00", "warning No tab audio in this recording appears", "cursor idles while timer counts to 00:06", and elsewhere "dropdowns cycle partners then insights内容".
- backend/app/providers/openai.py:55-77 serialises hints as JSON into the user message, so extra context can be passed by adding keys to hints. Do NOT change any provider signature.

PATHS (only these)
- backend/app/agent/nodes/vlm_context.py
- backend/app/agent/prompts.py — only the VLM_CONTEXT string
- backend/tests/agent/test_vlm_context.py (new) or an existing agent test file

WHAT TO IMPLEMENT
1. Rolling story. Keep a compact running summary in code as the loop advances, built from the contexts already produced (and their spoken words, which the owner asked to include):
   - one line per described segment: "seg_02 9.8-23.7s: <label>; did: <first 2 actions>; said: <first 12 words>"
   - keep only the last two lines, and cap the whole story at 400 characters, so long recordings do not inflate the prompt.
   - pass it as hints["story"] on every call after the first; omit the key entirely when the story is empty (the first segment's prompt must stay byte-identical to today's).
2. Frame diet. Select at most 6 frames per call from the segment's frame_ids: always the first and last, then the highest-diff remaining frames, returned in time order. Write it as a pure function so it can be unit tested, and keep the existing fallback behaviour when a segment has fewer than 6.
3. Prompt discipline, inside VLM_CONTEXT only:
   - extend the chrome exclusion from screen_text to label and actions: "Leave out anything about the recording session itself (starting or stopping sharing, recorder controls or overlays, camera or mic indicators, browser or operating-system chrome); those are not actions."
   - add: "Name an action only when the frames show it changing. If nothing changes, say so instead of inventing one."
   - add: "Write in English only."
   - if hints carry a story, tell the model to use it for continuity, not to repeat it: one bullet, for example "The hints may carry a story of earlier scenes; continue from it, do not restate it."
   - keep every other line of the prompt as it is.

INVARIANT
- No new provider call, no signature change to Bundle.describe or the OpenAI implementation; the extra context rides in hints.
- SegContext contract unchanged; idle segments stay labelled in code and never call the model.
- app/agent must not import app.pipeline; the checks and the packet are untouched.
- Format only the files you touch; do not run repo-wide formatters.

CHECK
cd backend && uv run pytest tests/agent -q
cd backend && uv run pytest -q
cd backend && uv run ruff check app tests && uv run ruff format --check app/agent tests/agent && uv run pyright && uv run python scripts/check_layout.py
Report pass counts.

TESTS (minimum evidence)
- frame diet: a segment with 13 frames yields exactly 6, includes the first and last, picks the highest-diff ones in between, and stays in time order; a segment with 3 frames yields all 3.
- story: with two described segments the third call's hints contain a story mentioning the second segment's label; the first call's hints have no story key; a long run of segments keeps the story at or under 400 characters and to the last two segments.
- prompt: the captured instructions contain the recorder-chrome exclusion for actions, the "only when the frames show it changing" rule, and the English-only rule.
- no regression: an idle segment still produces by="code" with no model call.

STOP
Stop after those files pass. Return an evidence receipt: what changed with path:line, the tests and what they would catch, the check results, and anything you deliberately did not do.
`;

const out = await runs.run("vlm-option-a", {
  agent: "worker",
  model: "ollama-cloud/glm-5.3",
  thinking: "high",
  timeoutMs: 1500000,
  task,
});

return { worker: out };
