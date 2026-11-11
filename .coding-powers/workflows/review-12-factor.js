// Review the Stepwise agent loop against the 12-factor-agents principles, with a focused
// diagnosis of the reported symptom: the script reads like a VLM description of the recording
// ("started screen sharing", "stopped screen sharing") instead of a script someone would say.
// Read-only.
const task = `
OBJECTIVE
Review an existing production agent loop against the 12-factor-agents principles and return (1) a per-factor verdict with evidence, (2) a ranked action list, and (3) a focused diagnosis of one reported quality failure. Read-only: do not edit files, do not run git write commands, do not start servers.

REPO
/Users/rohithsai/.superset/worktrees/ai-video-cleaner/translucent-science-a8d82136 (branch greeting-stepwise-check-i-a8d82136).
Product: Stepwise. The user records a screen in the browser; an agent proposes a cleaned script and cut plan; the user reviews and can ask the agent to fix chosen problems; then ffmpeg renders a cleaned video with optional AI narration.

READ FIRST
1. CLAUDE.md — the repo's invariants. Two matter most here: "the user prefers agent-made decisions over hard-coded rule lists; code enforces only mechanical, global limits", and "LangGraph holds only the agent part; review lives outside the graph".
2. .coding-powers/specs/script-writer-context.md (scene packet and writer intent), .coding-powers/specs/revise-loop-and-fix-with-ai.md (retry loop and Fix with AI), .coding-powers/specs/review-voice-preview.md (review surface).
3. Code: backend/app/agent/{agent.py, run.py, prompts.py, revise.py, nodes/orchestrator.py, nodes/script_writer.py, nodes/video_editor.py, nodes/vlm_context.py, nodes/transcript_context.py, nodes/spot_writer.py}, backend/app/runs/{packet.py, checks.py, review.py}, backend/app/pipeline/stages.py.

THE 12 FACTORS (humanlayer/12-factor-agents, use these names verbatim)
1. Natural language to tool calls: turn fuzzy input into deterministic, typed calls.
2. Own your prompts: prompts live in your repo, explicit and versioned, not hidden in a framework.
3. Own your context window: you decide what goes in and how it is formatted; do not rely on framework message abstractions.
4. Tools are just structured outputs: a "tool call" is JSON you validate and execute deterministically.
5. Unify execution state and business state: one source of truth for what happened and what the product believes; no hidden thread state that the app cannot see.
6. Launch, pause and resume with simple APIs: the run is a resource you can start, pause for a human, and resume.
7. Contact humans with tool calls: when the model needs a decision, it emits a structured request; code does not guess.
8. Own your control flow: your code writes the loop and the branches, not the framework.
9. Compact errors into the context window: feed failures back compactly, with a retry budget.
10. Small, focused agents: several narrow agents beat one agent that does everything.
11. Trigger from anywhere, meet users where they are: the same agent runs from web, CLI, webhook, queue.
12. Make your agent a stateless reducer: (state, event) -> state, with durable state stored outside the model process.

THE REPORTED FAILURE TO DIAGNOSE (highest priority, do this first)
The owner reports that the Script writer produces video DESCRIPTION, not a script: lines that read like a vision model caption, for example "Started screen sharing" and "Stopped screen sharing", instead of words a person would say in the finished video. The owner's framing: "it is a VLM-like addition, not a legit script".

Trace it causally and prove or disprove each link with path:line:
- What the writer is actually given: render_scenes output fields (SAID / DID / ON SCREEN / NEW HERE / LIMITS) from runs/packet.py; whether recorder or browser chrome can enter actions, headings or screen_text; whether a scene with no speech still forces narration.
- What the writer is told: the SCRIPT_WRITER prompt in agent/prompts.py, by voice mode. Does it forbid describing the recording or the user's actions? Does it ask for speech addressed to a viewer?
- What the checks reward: coverage_order (every active segment needs narration), nothing_invented (vocabulary limited to the packet, which is descriptive), length_fit (fill a time band), no_repetition (no padding allowed). Decide which of these make description the cheapest way to pass, and which merely permit it.
- What the retry loop adds: the consolidated retry message with open issues, and whether a failing check pushes the writer further toward description (for example, "this part has no narration" on a segment whose only content is "started screen sharing").
- Whether transcript_context drops or vlm_context labels feed the wording directly (for example labels like "the user shares their screen").

Then give the smallest change that removes description-speak while keeping the repo's rule that the agent decides content and code enforces only mechanical limits. Rank the candidates: prompt and packet changes first, check changes second, code-side filters last (and say explicitly if a keyword filter would violate the repo rule).

PER-FACTOR REVIEW
For each of the 12 factors give: verdict (already followed / partially / gap / not applicable), the evidence with path:line, the cost of the gap to this product, and the smallest fix. Be strict about what counts as evidence: cite code, not intentions. Two known tensions you must address rather than gloss over:
- Factor 5 versus this repo: run status and lifecycle live in Postgres and change only through lifecycle.advance; the graph has its own checkpoint state. Is the boundary honest, or are there two truths that can disagree? The 2026-11-03 incident (a graph-only replay that passed while the real save rejected) is evidence one way.
- Factor 10 versus this repo: there is one graph with six nodes and a router. Is that one focused agent or several? Say which nodes are doing too much and what splitting would buy, and whether splitting is worth it now.
Also state where this repo is already ahead of the 12 factors, if it is.

OUTPUT
1. The description-speak diagnosis: causal chain, the one link you are most confident about, and the smallest fix, with the evidence that would falsify your diagnosis.
2. Factor table, all 12 rows.
3. Ranked actions: each one commit-sized, with the factor it serves, what it fixes for the user, and the risk.
4. Three things you would refuse to change, and why.
5. End with: the single highest-value change, and what to measure after it.

RULES
- Cite path:line for every claim about current behaviour. Mark anything unverified as a hypothesis and say what would confirm it.
- Do not propose a new framework, a rewrite, or a new dependency. This is a review of an existing, working system.
- Respect the repo's rule that the agent decides content and code enforces only mechanical limits; if you recommend a code-side rule, justify it as mechanical and global or drop it.
- Be concrete about numbers where the code has them (max_attempts, VOICE_WPS, thresholds, tolerances).
`;

const out = await runs.run("twelve-factor-review", {
  agent: "reviewer",
  model: "ollama-cloud/glm-5.3",
  thinking: "high",
  task,
});

return { review: out };
