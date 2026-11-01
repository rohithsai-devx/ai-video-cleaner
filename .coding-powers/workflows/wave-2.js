// Wave 2 of the real-inputs lanes (docs/plan/real-inputs-lanes/README.md).
// A3 (delete Laya, chat decider) in parallel with B1 (freeze-surface cut) — disjoint files.
// Both children on ollama-cloud/glm-5.3 per the owner's model policy.
const GATE_BE = "cd backend && uv run ruff check . && uv run python scripts/check_layout.py && uv run pyright && uv run pytest -q";
const GATE_FE = "cd frontend && npm run check";
const COMMON = [
  "Repo: /Users/rohithsai/.superset/worktrees/ai-video-cleaner/translucent-science-a8d82136 (branch greeting-stepwise-check-i-a8d82136).",
  "Read docs/plan/real-inputs-lanes/README.md FIRST (rules every worker obeys, model policy, evidence index), then your stage's section in your lane doc.",
  "Wave 1 has landed on HEAD (recorder wired; real STT; no stub-words fallback outside fixtures). Build on HEAD, do not re-implement it.",
  "A sibling worker edits DISJOINT files in parallel. Touch only the files your lane doc names. If a git commit fails on index.lock, wait 10 seconds and retry once.",
  "Follow only your own stage. One commit, message prefix 'RI:', commit only your stage's files (a mechanical baseline fix may be its own prep commit per the README exception).",
  "Tests use recorded-HTTP transports or scripted callables; never call live OpenAI/ElevenLabs/Gemma from tests.",
  "The compose Postgres and Redis are up and healthy; run the full pytest suite as part of your stage.",
  "Stop and report in your receipt if a README rule conflicts with what you find; do not improvise past it.",
  "Return one evidence receipt: conclusion, claim-to-path:line evidence, files changed, gate/pytest result, commit hash, remaining uncertainty."
].join("\n");

const [a3, b1] = await runs.all([
  {
    key: "a3-decider",
    agent: "worker",
    model: "ollama-cloud/glm-5.3",
    thinking: "medium",
    timeoutMs: 1200000,
    label: "A3 delete Laya, chat decider",
    task: COMMON + "\n\nYOUR STAGE: A3 — DC2, delete Laya and route the decider through a chat call (docs/plan/real-inputs-lanes/lane-a.md, section A3). Objective: one decision model, one process, no Mac-only split. Note: laya_mlx is NOT installed on this machine, so any surviving Laya path is dead code — delete it. Update phase3b.md and hld-lld.md Laya sections to the chat decider as the lane doc requires.",
    gate: { command: GATE_BE }
  },
  {
    key: "b1-freeze-cut",
    agent: "worker",
    model: "ollama-cloud/glm-5.3",
    thinking: "medium",
    timeoutMs: 1800000,
    label: "B1 cut freeze feature surface",
    task: COMMON + "\n\nYOUR STAGE: B1 — DC4, cut the freeze feature surface, keep speed, keep the AI-voice _fit fallback (docs/plan/real-inputs-lanes/lane-b.md). Full-stack: backend surface (prompts, checks, changes, review) plus frontend hold UI. If contracts change, re-export openapi.json (uv run python scripts/export_openapi.py) and regenerate the frontend client so npm run gen:api:check passes. Do not touch providers/, mac_agent.py, or docs/plan/phase3b.md — a sibling owns those.",
    gate: { command: GATE_BE + " && " + GATE_FE }
  }
]);
return {
  a3: { ok: a3.ok, runId: a3.runId },
  b1: { ok: b1.ok, runId: b1.runId },
  next: "verify wave 2, live Whisper smoke, then wave 3 (C1 indirection collapse)"
};