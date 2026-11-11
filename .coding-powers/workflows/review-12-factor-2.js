// 12-factor review, re-scoped after a 30-minute timeout. Two narrow read-only children, disjoint
// questions, bounded reading lists. Facts the coordinator already verified are handed over so the
// children do not spend budget re-deriving them.
const FACTS = [
  "VERIFIED FACTS (do not re-derive; cite the paths if you use them):",
  "- Graph: START -> orchestrator -> (vlm_context, transcript_context in parallel) -> script_writer -> video_editor -> spot_writer -> END (backend/app/agent/agent.py:101-107).",
  "- The orchestrator is the only router and owns every retry (backend/app/agent/nodes/orchestrator.py:50-95, 221-335).",
  "- Retries: revise.run_node sends [system, task] byte-identical plus ONE consolidated user message {current_draft, open_issues} and asks for a patch that code merges (backend/app/agent/revise.py:26-33, 47-72, 75-107). max_attempts = 3, counted as attempt.n > 0; at the cap the best-scoring attempt ships with flags ['max_attempts'] (orchestrator.py:301-307).",
  "- Mechanical checks: 12 deterministic checks in backend/app/runs/checks.py recheck() (:546-558), plus one advisory reviewer check (REVIEWER_CHECK = 'reviewer', :34). AGENT_ONLY_CHECKS = {'reasons_plain','cuts_spare_must_keep'} (:418). VOICE_WPS = 2.0 (:40), _DUR_TOL = 0.5 (:41), MAX_SPEED = 2.0 (:37).",
  "- estimate_script (:65) recomputes est_dur = words / VOICE_WPS before every check, so durations are code-derived, not model-authored.",
  "- Same recheck() runs at four seams: graph review loop, save_edit (user save), approve (render), draft_issues (dry-run preview for the review screen).",
  "- Prompt location: all prompts in backend/app/agent/prompts.py; the scene packet is built by pure code in backend/app/runs/packet.py (build_packet, render_scenes).",
  "- Review lives outside the graph: proposals are rows in Postgres, versions are rows, approval enqueues a post-io task. Fix with AI is a fresh graph invocation seeded with attempts_log[node] = [Attempt(n=0, draft=current, issues=chosen)] (backend/app/agent/run.py:140-205).",
  "- Run status changes only through lifecycle.advance compare-and-set (backend/app/runs/lifecycle.py); the graph also has a LangGraph checkpointer keyed by thread_id = run id.",
  "- Outbox rows are written in the same transaction as the state change; task ids are sha256(run_id:stage:attempt) (CLAUDE.md).",
  "- Provider calls are traced in provider_calls (stage, provider, model, latency_ms, ok, error).",
].join("\n");

const RULES = [
  "Repo: /Users/rohithsai/.superset/worktrees/ai-video-cleaner/translucent-science-a8d82136, branch greeting-stepwise-check-i-a8d82136.",
  "Read-only: do not edit files, do not run git write commands, do not start servers.",
  "HARD BUDGET: at most 12 tool calls and answer within ~12 minutes. Read only the files your brief names; do not explore the repository. If you need a file outside the list, list it as an open question instead of reading it.",
  "Write the answer as your final message in the format your brief asks for. Do not narrate your reading.",
  "Mark anything unverified as a hypothesis and say what would confirm it. Cite path:line for claims about current behaviour.",
].join("\n");

const diagnosis = `
OBJECTIVE
Diagnose one reported quality failure and return the smallest fix. This is a diagnosis, not a code review of the whole repo.

THE FAILURE
The step's script writer produces video DESCRIPTION rather than a script somebody would say. The owner's quote: lines like "Started screen sharing" and "Stopped screen sharing" appear instead of narration. Their framing: "it is a VLM-like addition, not a legit script".

FILES TO READ (nothing else)
- backend/app/agent/prompts.py — the SCRIPT_WRITER prompt, and how it differs by voice mode.
- backend/app/runs/packet.py — build_packet and render_scenes: which fields reach the writer (SAID, DID, ON SCREEN, NEW HERE, LIMITS) and what feeds each.
- backend/app/agent/nodes/vlm_context.py — the VLM prompt's rules on what counts as an action or heading, and whether recorder/browser chrome can enter.
- backend/app/agent/nodes/script_writer.py — the task message the writer receives.
- backend/app/runs/checks.py — only these functions: coverage_order (:240), nothing_invented (:289), clean_only (:330), length_fit (:159), no_repetition (:200).
- .coding-powers/specs/script-writer-context.md — what was intended for writer behaviour and packet curation.

ANSWER EXACTLY THIS
1. Causal chain from packet field to offending line. For each link, say proven (cite path:line) or hypothesis.
2. Which link you are most confident about, and the evidence that would falsify it.
3. Ranked cause list: prompt wording, packet content (chrome leaking in), check pressure (coverage_order demanding narration for every active segment; nothing_invented limiting vocabulary to a descriptive packet; length_fit demanding a time band), or transcript gaps. State which cause merely permits description and which actively rewards it.
4. The smallest fix, expressed as concrete text: the exact prompt sentence(s) to add or replace in prompts.py, and any packet field to stop sending. If a mechanical check change is needed, justify it as mechanical and global, or say it should not be changed.
5. Say explicitly whether a keyword or regex filter in code would be acceptable here, given the repo rule that the agent decides content and code enforces only mechanical limits. Answer no if it would violate that rule.
6. One paragraph: how to test this without a live provider (which fixture and which assertion).
Cap the whole answer at 800 words.
`;

const factors = `
OBJECTIVE
Give a 12-row verdict table judging an existing agent loop against the 12-factor-agents principles, plus a ranked action list. Do not diagnose the writer's output quality; another reviewer owns that.

FILES TO READ (nothing else)
- CLAUDE.md (the repo invariants that constrain any recommendation).
- backend/app/agent/agent.py, run.py, revise.py, prompts.py
- backend/app/agent/nodes/orchestrator.py
- backend/app/pipeline/stages.py (only the agent and fix stages, roughly lines 240-380)
- backend/app/runs/lifecycle.py and backend/app/runs/review.py (only approve, save_edit, request_fix, save_fix)
- .coding-powers/specs/revise-loop-and-fix-with-ai.md

THE 12 FACTORS (use these names verbatim)
1 Natural language to tool calls; 2 Own your prompts; 3 Own your context window; 4 Tools are just structured outputs; 5 Unify execution state and business state; 6 Launch, pause and resume with simple APIs; 7 Contact humans with tool calls; 8 Own your control flow; 9 Compact errors into the context window; 10 Small, focused agents; 11 Trigger from anywhere, meet users where they are; 12 Make your agent a stateless reducer.

ANSWER EXACTLY THIS
1. A table with all 12 rows: factor | verdict (followed / partial / gap / not applicable) | evidence path:line | cost to this product | smallest fix. One or two lines per row, no prose padding.
2. Two tensions, argued explicitly:
   a. Factor 5: run status lives in Postgres and changes only through lifecycle.advance, while LangGraph keeps its own checkpoint state. Two truths? Cite the case where a graph-only replay passed and the real save rejected the same output (2026-11-03), and say whether that is evidence for or against the boundary.
   b. Factor 10: one graph, six nodes, one router. Say which node is doing more than one job, what splitting would buy, and whether it is worth it now.
3. Where this repo is ahead of the 12 factors, in at most four bullets.
4. Ranked actions: each commit-sized, naming the factor it serves, the user-visible gain, and the risk.
5. Three things you would refuse to change, with reasons.
6. One line: the single highest-value change and what to measure after it.
Cap the whole answer at 900 words.
`;

const [dx, fac] = await runs.all([
  {
    key: "description-speak",
    agent: "reviewer",
    model: "ollama-cloud/glm-5.3",
    thinking: "high",
    timeoutMs: 900000,
    task: `${RULES}\n\n${FACTS}\n\n${diagnosis}`,
  },
  {
    key: "factor-table",
    agent: "reviewer",
    model: "ollama-cloud/glm-5.3",
    thinking: "high",
    timeoutMs: 900000,
    task: `${RULES}\n\n${FACTS}\n\n${factors}`,
  },
]);

return { diagnosis: dx, factors: fac };
