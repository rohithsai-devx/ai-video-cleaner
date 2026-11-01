// Wave 1 of the real-inputs lanes (docs/plan/real-inputs-lanes/README.md).
// Lane A, sequential stages A1 -> A2 (shared files), each gated on ruff + check_layout + pyright.
// After A2 the coordinator runs the live-run gate with the owner; wave 2 (A3 || B1) and wave 3 (C1) follow.
const GATE = "cd backend && uv run ruff check . && uv run python scripts/check_layout.py && uv run pyright";
const COMMON = [
  "Repo: /Users/rohithsai/.superset/worktrees/ai-video-cleaner/translucent-science-a8d82136 (branch greeting-stepwise-check-i-a8d82136).",
  "Read docs/plan/real-inputs-lanes/README.md FIRST (rules every worker obeys, validation commands, evidence index), then your stage's section in docs/plan/real-inputs-lanes/lane-a.md.",
  "Follow only your own stage. One commit, message prefix 'RI:', commit only your stage's files.",
  "Tests use recorded-HTTP transports; never call live OpenAI/ElevenLabs from tests.",
  "pytest needs the compose Postgres: it is already up and healthy; run 'cd backend && uv run pytest -q' as part of your stage, in addition to the gate.",
  "Stop and report in your receipt if a README rule conflicts with what you find; do not improvise past it.",
  "Return one evidence receipt: conclusion, claim-to-path:line evidence, files changed, gate/pytest result, commit hash, remaining uncertainty."
].join("\n");

const a1 = await runs.run("a1-traces", {
  agent: "worker",
  model: "openai/gpt-6-sol",
  thinking: "medium",
  timeoutMs: 1200000,
  label: "A1 wire provider_calls recorder",
  task: COMMON + "\n\nYOUR STAGE: A1 — DC3, wire the provider_calls recorder (lane-a.md, section A1). Objective: every model call writes one provider_calls row in its own worker transaction; a failed insert never breaks the call.",
  gate: { command: GATE }
});
if (!a1.ok) {
  return { failed: "a1-traces", runId: a1.runId, output: a1.output };
}

const a2 = await runs.run("a2-stt", {
  agent: "worker",
  model: "openai/gpt-6-sol",
  thinking: "medium",
  timeoutMs: 1200000,
  label: "A2 real STT factory (Whisper + ElevenLabs)",
  task: COMMON + "\n\nYOUR STAGE: A2 — DC1, real STT factory (lane-a.md, section A2). Stage A1 has landed on HEAD: the provider_calls recorder is wired. Build on HEAD, do not re-implement A1. Objective: PreprocessResult.words come from real STT (OpenAI Whisper verbose_json word timestamps now, ElevenLabs scribe_v2 behind the same method); stub_words survives only on the fixture path.",
  gate: { command: GATE }
});
return {
  a1: { ok: a1.ok, runId: a1.runId },
  a2: { ok: a2.ok, runId: a2.runId },
  next: "live-run gate with owner, then wave 2 (A3 parallel B1), then wave 3 (C1)"
};