# Simple agent loop: fewer rules, audio-led picture

**Status:** revised after an independent review, 2026-11-24. Owner decisions are recorded below.

**Source:** traces of the eval run at 5474ea6 (`evals/renders/*/result.json`, 24 GUIDE cases, 3/24 pass, 0 auto-rendered). The design came from a council of four: loop architect, checks minimalist, timeline designer, skeptic.

## Why: what the traces show

1. **The checks contradict each other.**
   - `length_fit` said "cut words" while `key_terms_kept` said "keep these terms", on the same block, 44 times across 17 of 24 cases. `_vocabulary` counts on-screen text as words the narration must say (`checks.py:891`).
   - The per-scene band is stricter than what the render can absorb. A 2.0 s scene carries about 2.0/0.85 + 1.0 ≈ 3.35 s of speech.
   - 19 of 85 length issues failed on every attempt.
2. **The routing starves the editor.** A capped writer's failures still win the routing (`orchestrator.py:74-86`, which falls back to `failed[0]`). The run then ships without the editor's loop. This happened in 11/24 cases, and those hold 5 of the 7 freeze failures.
3. **The timeline can only shorten the picture.** `_fit` trims, slows down to 0.85, then freezes. It never puts back source that the editor trimmed.
   - Sheets B T2 `block_4` has a 15.9 s line over 10 s of picture. Its segment still has 5 s of active picture after the kept span.
4. **The reviewer blocks clean drafts.** In 5 cases every code check passed, but `p_yes` never reached 0.7.
5. **Numbers are mis-estimated.**
   - Sheets B T2: 20 words were estimated at 10 s and measured 15.9 s ("8,910", "11,450").
   - `_NUMBER` splits "2,200" into "2" and "200", which gives false alarms.

**The framework is not the cause.** The graph already is a while loop: every node returns to the orchestrator, which routes with `Command`. What needs to change is the routing and which checks are enforced.

## Shape after the change

```
context (vlm, transcript)
  → writer → editor → evaluate (hard checks + soft findings) → reviewer
      → redo ONE target with guided context   (turn budget; stop when no progress)
      → ship (auto-render when hard checks pass and the reviewer accepts or is stuck)
```

- **Hard checks:** only what a viewer notices or what breaks rendering. Each one always has a fix: say less, keep more picture, or cut less.
- **Soft findings:** evidence for the reviewer and advice in review. They never block anything.
- **Guided context** (taken from VideoAgent): a redo carries the previous output plus a history of each focus block's last 3 tries, `{text, measured_s, picture_s, hold_s, issues}`. User issues (`source="user"`) are always kept.

## Owner decisions (2026-11-24)

1. **Accept when stuck.** When all hard checks pass and `p_yes` has not improved, accept and auto-render. The reviewer's points travel with the draft as advice. The exact rule is in lane L.
2. **Borrowing across scenes is phase 2 only.** It is built only if freezes remain after phase 1.
3. **`nothing_invented` stays hard,** with the number parsing fixed.

## Hard vs soft

Softness is decided by check name, through one set in `checks.py`:
`SOFT_CHECKS = {"key_terms_kept", "one_scene_per_block", "coverage_complete"}`.

Old stored proposals therefore behave correctly with no migration. Their failed `key_terms_kept` results become non-blocking. Their stored `length_fit` results are ignored, because the check no longer exists (approve re-runs `recheck`).

| Check | After | Eval gate |
|---|---|---|
| `hold_bounded` | hard. To the editor when its own cuts block the picture, else to the writer. | freeze |
| `dead_air` (new) | hard, details below | dead_air |
| `no_repetition` | hard, within and across blocks | repeated_phrase |
| `cuts_spare_must_keep` | hard. The only must-keep check. | must_keep |
| `edl_valid`, `script_references`, `edl_covers_script` (no-picture part) | hard | delivery |
| `clean_only`, `fix_options_respected` | hard (user settings) | none |
| `nothing_invented` | hard, numbers normalised | none |
| `coverage_order` | hard (order only) | none |
| `coverage_complete` (split out of `coverage_order`) | soft | none |
| `key_terms_kept` | soft | must_say |
| `one_scene_per_block` | soft. Keeps `MIN_LINE_S` internally. | none |
| `length_fit` | **deleted** | none |
| `reasons_plain` | **deleted** (`plain_copy` already rewrites) | none |

**Constants.**
- `MIN_LINE_S` stays: it is used by `one_scene_per_block` and imported by `prompts.py:7`.
- `VOICE_WPS` becomes a first guess only.
- `MAX_HOLD_S`, `MIN_SPEED`, `MAX_SPEED`, `MIN_DUR` and `_PHRASE_WORDS` are unchanged.
- **Section** means one transcript `Step`.

## Lanes

Lanes R+E and T+P run as parallel pairs. **C then L run in sequence:** L depends on C's contract fields and on `checks.script_checks`.

### Lane R: render loudness

**Owns:** `pipeline/media.py`, `tests/test_render_audio.py`.

- Add a true-peak limiter after `loudnorm` (for example `alimiter=limit=0.79`, resampled to 48 kHz afterwards).
- Update the filter-string assertion in `test_render_audio.py:25`.
- **R1 (ffmpeg):** a 0.1-amplitude 440 Hz sine with full-scale 10 ms clicks every second renders at I = −16 ± 1.5 LUFS and true peak ≤ −1.0 dBTP. Today's code fails this test.

### Lane E: eval honesty (phase 1 parts only)

**Owns:** `evals/metrics/*`, `evals/run_eval.py`, their tests.

- Freeze, must_go and repeated report `n/a` when must_keep fails. `n/a` is counted neither as a pass nor as a fail.
- Each case records the names of the checks that failed in its final `state.checks`.
- `--repeat N`: the report gives the mean and min/max for each gate.
- Remove the orphaned comment in `run_eval.py`.
- Turns and waivers are added after lane L, because `rounds` changes meaning then.
- **Tests:**
  - **E1:** must_keep fails and freeze would fail, so freeze reports `n/a`.
  - **E2:** two repeats with pass rates 0.5 and 0.7 give a mean of 0.6, min 0.5, max 0.7.

### Lane T: timeline extension

**Owns:** `runs/timeline.py`, `runs/holds.py`, every caller of `plan_render`/`narrated_units`, and `tests/test_hold_bounded.py` plus the timeline tests.

The callers are:
- `media.py:283`. The render-call line only; it is handed to T after R lands.
- `review.preview_units` (`review.py:167`)
- `router.preview_draft` (`router.py:269`)
- `script_lines.py:17`
- `checks._narration` and `checks._fitted_cover`. Signature only, before lane C.

Changes:
- `plan_render` and `narrated_units` take **required** `segments` and `drops` arguments. A missed caller then fails the type check, so preview, render and checks cannot diverge. Callers load segments from `runs.pre`.
- `_fit_group` gains an **extend** step between trim and slow:
  - It puts back source inside the block's own segments, tail first, then head.
  - It never extends into an explicit `cut` entry (a user cut means it), another block's kept entry, a transcript drop, or an idle segment (`packet.is_idle`).
  - `max_dur` becomes a preference.
- `holds.spare_s` now means "seconds the plan's own cut entries hold back in the block's segments". Extend never crosses an explicit cut, so only the editor can release that picture: those holds still route to the editor, and every other hold goes to the writer. (Changed during implementation: deleting the editor branch would have sent holds the writer cannot fix to the writer.)
- Before merging, re-run the replay script (`scratchpad/replay.py`) under the "no explicit cut" rule and report how many freezes remain.
- **Tests:**
  - **T1:** (0,2) kept of a 10 s active segment, with a 5 s clip. Result: src (0,5), speed 1, freeze 0.
  - **T2:** the same, plus an explicit cut entry at (2,10). Result: speed 0.85 and a 2.65 s hold.
  - **T3:** an idle segment next to the block is never used to extend.
  - **T4:** a review preview and the render of the same proposal give identical units.

### Lane P: analyst prompt

**Owns:** `prompts.py`, the `VLM_CONTEXT` prompt only.

- Waiting for a window, load, render or reply counts as `idle=true` with `min_dur` 0. Watching playback that has finished is also idle.
- **P1:** a recorded analyst reply fixture is not needed. Check that the prompt text contains the rule, then re-measure must_go in the eval after T+P.

### Lane C: checks, contracts, review UI

**Owns:** `runs/checks.py`, `runs/review.py`, `runs/packet.py`, `contracts/pipeline.py`, `agent/nodes/spot_writer.py` (`_open_pairs`), `frontend/src/features/review/{issue-model.ts,review-model.ts}`, `schema.d.ts` (regenerated), and the writer/reviewer prompts in `prompts.py` (taken over from P after P lands).

- Add the `SOFT_CHECKS` set. `Issue.blocking: bool | None = None`, filled from `SOFT_CHECKS` in `issues_of` and `_failed_items`. The frontend blocks only issues where `blocking !== false`. Approve, Fix with AI's success test and `spot_writer._open_pairs` ignore soft failures.
- Add `checks.script_checks(state, scenes)` and `checks.edit_checks(state, scenes)`. These are the only lists of checks the orchestrator calls. `length_fit` and `reasons_plain` are deleted behind them.
- `Attempt.p_yes: float | None = None`, for lane L.
- **`dead_air` (hard):**
  - Runs at the edit stage only, from the `_narration` units.
  - It measures the longest continuous run of silence: picture beyond its clip plus silence units, joined across unit boundaries. This is the gate's definition (`gates.py:304`).
  - The limit is 5 s. It applies to AI voice only.
  - Idle segments kept with `pauses=False` are exempt.
  - Failures route to the writer: "say more" when the silence trails a line, or "give <part> its own line" when the silence is picture no line covers.
  - It is agent-only in review, like `cuts_spare_must_keep`, so a user who deletes lines can still approve.
- `no_repetition` adds a pass across blocks. The issue is placed on the later block.
- **Numbers:** `_claims` and the source side both remove thousands separators and currency signs before comparing.
- `packet._limits`/`render_scenes` replace the `LIMITS: narration a–b` band with a soft hint: "about N s of picture; section budget M s".
- **Writer prompt:** follow the section budget; numbers take longer to say. **Reviewer prompt** (`prompts.py:205`): describe the hard checks as facts and the soft findings as evidence.
- **Tests:**
  - **C1:** `_claims("costs 2,200")` gives `["2200"]`. It passes against screen text "2,200" and fails against "2,300".
  - **C2:** b1 and b2 both say "open the export dialog now". `no_repetition` fails with where="b2".
  - **C3:** a non-cuttable (0,10) with a 3 s clip fails `dead_air` (7 s). With a 6 s clip it passes.
  - **C4:** a missing key term gives `passed=False`, `blocking=False`, and approve succeeds.
  - **C5:** an old stored proposal with a failed `length_fit` loads and approves.
  - **C6:** spot fixes are not rejected for a soft failure.

### Lane L: loop

**Owns:** `agent/nodes/orchestrator.py`, `agent/revise.py`, `agent/state.py`, `agent/agent.py` (`REVIEW_FLAGS`).

- **Budget:**
  - Keep `Ctx.max_attempts`; it also limits provider repair retries.
  - Add `max_turns` (default 6) for the writer and editor together, with at least 2 turns reserved for the editor.
  - When the budget runs out, ship the best pair with the `max_attempts` flag (the flag is unchanged, so `REVIEW_FLAGS` is unchanged).
- **Routing:**
  - Failed hard checks route to their target.
  - After any script change, the editor always runs.
  - Delete the capped-target search.
- **Accept when stuck:**
  - Count consecutive reviewed turns (all hard checks passed) within one stage.
  - Ship when `p_yes ≥ 0.7`. Also ship when two consecutive reviewed turns each fail to raise the best `p_yes` by more than 0.1 and the best `p_yes ≥ 0.3`.
  - Ship the turn with the highest `p_yes`. Its reviewer points travel as advice. There is no `max_attempts` flag, so it auto-renders.
  - A stuck script stage moves on to the editor and never ends the run.
  - Fix with AI's seeded `n=0, score=-1.0` attempt does not count as a turn.
- **`best`** ranks attempts by hard checks passed, then fewest soft findings, then `p_yes`.
- **Guided context:** the per-block history replaces the rendering of `open_issues`. `_merge_response` still scopes patches with `open_issues` and keeps `source="user"` issues.
- **Tests:**
  - **L1:** `p_yes` of 0.62, 0.65 and 0.66 on three reviewed edit turns. The run accepts the 0.66 draft with no `max_attempts` flag.
  - **L2:** the writer still fails a hard check at turn 4. The editor still gets 2 turns.
  - **L3:** `p_yes` of 0.2, 0.2, 0.2 means not accepted (the floor applies); the budget runs out and the draft goes to review.
  - **L4:** a user issue survives 3 turns in Fix with AI.

### Lane E, part 2 (after L)

- The report adds turns per case, accept-when-stuck count, and soft findings shipped.

## Order and measurement

1. **R + E.** Rerun the eval (1 run) to get the honest baseline.
2. **T + P.** Rerun.
3. **C.** Rerun.
4. **L.** Rerun 3 times. Then E part 2.

Each step is scored on its own, so no change hides behind another. Commits go one per pair; C and L are separate commits.

## Phase 2 (only if freezes remain)

- Borrow a neighbour's trimmed head or tail, up to `DRIFT_S` ≈ 1.5 s, never touching its must-keep.
- This needs two-track render: the picture is concatenated and each clip is placed by its start time (`adelay`).
- `Unit` and `Piece` are internal, not persisted.
- Add `drift_s` to `plays`.

## Success criteria (24 GUIDE cases, mean of 3 runs after L)

- **Auto-render:** at least 8 cases auto-render (today 0), and at least 90% of those pass every gate.
- **Overall:** at least 12/24 pass every gate (today 3).
- **Floors:** freeze 17, must_keep 22, must_go 17, and 0 auto-rendered cases with an invented number. Any drop below these counts as a regression.
- **Cost:** about $0.70 or less per run, and at most 121 total writer and editor rounds.
- **Judges** only report. Judge changes below 0.1 are ignored.

## Risks

- **Undoing the editor's choices.** Extending puts back trimmed picture and undoes the editor's "dull past here". It is limited to non-idle, uncut source inside the block's own segments, and `plays` shows it.
- **More auto-renders.** Soft checks and accept-when-stuck let more drafts auto-render. Hard checks cover every viewer-visible failure, there is a `p_yes` floor of 0.3, and the eval counts stuck-accepts.
- **Signature churn.** The extend step changes the signature of every `plan_render` caller. The required arguments make a missed caller fail the type check, not drift silently.
- **Run-to-run noise.** Use 3 runs and report the spread.
