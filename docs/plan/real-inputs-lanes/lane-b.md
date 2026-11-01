# Lane B — DC4: cut the freeze feature surface (full-stack)

Read [README.md](README.md) first. One worker, one commit. Runs in wave 2, parallel with A3 (disjoint files; do not touch `providers/`).

## B1 — keep `speed`, cut `freeze` everywhere except the AI-voice fallback

**Objective.** `speed` stays as business logic (agent-emitted `action="speed"` entries plus the original-voice fitter). `freeze` loses every feature surface: gone as an agent action, from prompts, checks, the backend change list, and the review/hold UI. It survives ONLY as the `target - played` fallback inside `timeline._fit` (AI-voice narration overflow → held frame instead of silently truncated audio).

**Implement, backend.**
- `contracts/pipeline.py`: `EDLEntry.action` literal keeps `freeze`? No — decision: the agent-facing literal drops `"freeze"` (actions: `keep | cut | speed`), but `EDLEntry.freeze_s` stays as a field because `_fit` still computes it at render time. Keep model-compatible defaults so stored proposals do not fail validation: if dropping the literal breaks parsing old `proposals` rows, keep `"freeze"` in the Literal and instead forbid it at the agent seam (prompt + checks). Choose the safe variant and note it in the receipt.
- `agent/prompts.py` `VIDEO_EDITOR`: remove the freeze/hold rules; keep `speed` rules (`max_speed` stays).
- `agent/nodes/video_editor.py` + `EDLEntryPatch` (`contracts`): agent patches cannot create freeze.
- `runs/checks.py`: no check requires freeze; remove any freeze-specific validation beyond `freeze_s >= 0`; `MAX_SPEED` checks stay.
- `pipeline/timeline.py`: `_fit` keeps computing `freeze = target - played` for the AI-voice fallback (`narration=True`), unchanged behavior there. Speed fitting for original voice unchanged.
- `runs/changes.py`: the "held last frame" change kind is removed; the change list never surfaces holds. Update `script_lines.py` if it uses `n_s`/freeze in cleaned-length math — the render-length math in `media.py`/`timeline.py` already accounts for `freeze_s`, keep it consistent.
- `runs/review.py` and the proposal-view builders: no hold entries.

**Implement, frontend.**
- `features/review/done-by-ai-panel.tsx`: remove the "Held last frame" line/kind.
- `review-model.ts`, `undo-model.ts`, their tests: remove hold (`kind: "n"`, `n_s`) handling and types that the backend no longer sends. Keep the types compiling against the regenerated API if `openapi.json` changes (run the export + `npm run gen:api` if the contract changed, else skip).
- Player "holds" logic (handoff issue #2's "holds don't pause") disappears with the feature — do not fix it, delete it.
- `frontend/scripts/check-layout.mjs` must stay green.

**Invariants.**
- The AI-voice overflow path still pads: a render test with narration longer than picture produces `freeze_s > 0` in the fitted plan (existing render tests cover the graph; keep one explicit assertion).
- Agent-emitted `speed` entries still render (`setpts` path) and pass `edl_valid`.
- Original-voice mode: no behavior change at all.

**Acceptance.** `rg -n "freeze|n_s" frontend/src` is empty; backend has freeze only in `timeline.py`, `media.py` render math, `contracts` (field), and their tests; `rg "held" backend/app` only in comments/tests about the fallback. Gate green + `cd frontend && npm run check` green.

**Stop condition.** If the change list or undo models depend on holds more deeply than the files above show, stop and report the dependency chain instead of a half-deletion.