# Benchmark fixes (from the 2ce4715 diagnosis)

**Status:** approved by the owner 2026-11-27 ("implement all the fixes"); revised after spec review the same day.
Eval-side fixes are done (`8ebe905`).
**Evidence:** `evals/reports/bench-2026-11-26-2ce4715.{json,md}`; per-case traces `evals/renders/<case>/result.json`
(3 of 24 cases have no saved state, so "of 21" below).

**Offline checks.** `evals/diagnostics/` (see its README) replays saved states through this checkout's backend.
`evals/renders` and `evals/data` are gitignored: in a lane worktree, symlink both to
`/Users/rohithsai/.paradev/worktrees/ai-video-cleaner/translucent-science-a8d82136/evals/{renders,data}` first.
Where a criterion says "recompute", call the real function (`narrate`, `long_holds`, `checks.dead_air`,
`key_terms_kept`, the packet renderer, `segment`) on the saved state; `deadair.py` and `trace.py` read the old
render / stored checks and are not after-checks.

Out of scope: narration running ahead of the picture (the line-anchored path exists behind
`anchored_narration`, off). It is re-measured after these land.

## Lanes, ownership and merge order

Three lanes in parallel worktrees, 1–2 commits each. **Merge order: R, then S, then A.**

| File | Owner | Others |
|---|---|---|
| `runs/timeline.py` | R | A1 calls R's picture-range function; S does not edit |
| `runs/checks.py` | A | S does not edit; R1 may shift A's numeric test fixtures (fix at merge) |
| `pipeline/media.py` | R (voice, retry, `ensure_clips`, line 248) | S edits only the `segment(...)` call near :277 |
| `agent/revise.py` | R (`call_with_repair`, merge validation) | A3 feedback goes through orchestrator issues |
| `agent/nodes/orchestrator.py`, `script_writer.py` | A | R guards voicing in media, not here |
| `contracts/pipeline.py` + generated OpenAPI/TS | S (only if S3 needs a field) | R does not touch `ScriptBlock` |
| `agent/prompts.py` | A3: `transcript_context` (~:103-110); S3: analyst (~:168-205) | own region only |
| `runs/packet.py` | S (S2) | A reads |

Note: `media.py`, `segment.py`, `vlm_context.py` are in the eval preprocess-cache fingerprint
(`evals/harness/run.py:37-41`); the next benchmark re-transcribes and re-describes every case.

## Lane R: render and robustness

R1. **The render keeps the editor's speed-up and can trim a span's start.** `_fit` (`timeline.py:314-323`) only
trims a span's end (a must_keep at the end blocks it) and resets `speed: 1.0`, discarding the editor's 1.5x
(capcut-90 block_05, premiere-450 block_06).
- Speed cap: `min(entry.speed, ctx.max_speed, MAX_SPEED)`. State in code and test whether `min_dur` is played or
  source seconds once speed is kept (pick one, document it, test it).
- The start of a span may be trimmed when no must_keep covers it.
- Expose `picture_range(...) -> (min_s, max_s)` for a block (min after allowed trims and speed, max at
  `MIN_SPEED` plus allowed extension) for A1.
- Accept (recompute `dead_air` on saved state): capcut-90 block_05 9.4 s → about 4.4 s; premiere-450 block_06
  5.2 s → about 2.8 s; no new long holds across the 21 saved states (`replay.py`).
- Scope: this changes every reader of `narrate` (checks, the reviewer's "plays", preview, re-renders of
  approved proposals). Update timeline tests accordingly.

R2. **Block voice clips are tail-trimmed, on every path.** `speak_block` (`media.py:398`) and the block targets in
`ensure_clips` (~`:460`, which trims only `if target.line`) share the text-keyed `clip_uri`; stored untrimmed
clips are reused via `exists_sync`.
- One trim helper for both block paths; trimmed block clips get a new URI namespace (as `line_clip_uri` does) so
  old untrimmed clips are never reused. Existing runs' previews re-synthesize once (TTS cost; note it).
- Accept: unit test that both paths produce the same trimmed clip and URI.

R3. **Empty narration cannot crash the run.** premiere-720 died on TTS 400 `empty_string` after a revise patch set
a block's text to `""`.
- Do NOT add a minimum to stored `ScriptBlock` (proposals in DB, API schemas `runs/schemas.py:135,212`, OpenAPI
  drift check; `orchestrator.py:325` treats empty text as legitimate).
- Validate in the agent's output path: `BlockPatch`/`ScriptPatch` or the merge step raises `InvalidResponse`, so
  the repair loop returns it to the model.
- Guard voicing at one place: `speak_block`, `_speak`, `clip_targets` skip empty/whitespace text
  (`narrated_units` already plays a zero-length clip as silence).
- Accept: tests for both.

R4. **Transport retries survive a one-minute outage.** Today `call_with_repair` (`revise.py:347-359`) and `_RETRY`
(`agent.py:84-95`, a LangGraph `RetryPolicy` that never retries `NodeRetriesExhausted`) retry instantly;
transcription (`media.py:248`) and `speak_block` are sync and unretried; `_speak` (`:547-559`) is async.
- One sync retry helper in `providers/`: transport errors only (timeouts, connection errors, 429, 5xx, per the
  existing `providers/http.py:22-29` classification), exponential backoff with jitter, a per-wait cap, a
  cumulative budget of about 60 s, honours `Retry-After`. Never sleeps on `InvalidResponse` repairs.
- Use it in `call_with_repair`'s transport path, transcription and `speak_block`; `_speak` may share the policy.
- Accept: a fake provider that fails for N seconds (N < budget) then succeeds lets the call complete; one that
  fails past the budget raises; tests inject the clock/sleep.

R5. **Provider errors keep their detail, in logs.** `http.py:25` drops the cause type, `:27-29` the response body.
Log the exception type and a truncated (~500 chars) error-response body; never request content or keys. The
user-facing message stays generic (`stages._fail`).

## Lane S: segmentation and the screen analyst

S1. **Segments follow activity, not a 15 s grid.** `segment()` splits only where the diff exceeds `_SCENE`=0.3
(`segment.py:18`, `media.py:277`); screen recordings almost never reach it, so `_split_long`
(`segment.py:44-61`) chops every 15 s (capcut: 10/10 segments exactly 15 s).
- Do NOT change `_SCENE` (shared with frame sampling `media.py:625` and the poster `:616`; `epsilon` also sets
  `Segment.active`). Add a separate boundary threshold, likely on `Keyframe.change` (64 px grayscale difference;
  `Keyframe.diff` is ffmpeg's scene score, ~2e-5 on a still screen), optionally combined with speech pauses from
  the transcript words. `_split_long` stays as the fallback.
- Mechanical cap on segment count (e.g. at most duration/5, and not more than 2× today); report the change.
- Note downstream effect: `one_scene_per_block` (soft, active while anchored is off) pushes toward one block per
  scene, so more segments → more blocks, TTS calls and shorter clips. Report block-count impact if measurable.
- Accept (recompute `segment` on stored keyframes): on ≥3 cases (capcut-930, gimp-2280, excel-840) segment
  lengths vary and the must_go wait span gets its own segment or a boundary within 2 s of its edges.

S2. **Speech never disappears from the writer's view.** (Must land with S1: shorter still segments mean more
code-idle ones.)
- (a) `packet.py:161-162` renders SAID for any idle scene that has speech (code-idle and analyst-idle; the latter
  loses another 4.1% in gimp-2280, slides-2010, ppt-2250).
- (b) `vlm_context.py:180-181` sends a still segment that has speech to the analyst instead of code-labelling it
  idle (the analyst decides, not code).
- Accept (recompute the packet on saved states): words in scenes rendered without SAID = 0 (today 13.8% of
  spoken words in 12 of 21 cases are code-idle, plus 4.1% analyst-idle).

S3. **The analyst does not protect waiting or watching playback.** capcut-930 seg_07 ("watches Player
playback…") got must_keep; excel-840 seg_11 ("waits for ChatGPT's reply") got `min_dur=9`, contradicting
`prompts.py:186-187`; the editor cannot override (`checks.py:651`, `timeline.py:315-322`).
- Prompt-only first: `must_keep` and `min_dur` cover only the work, never the waiting or playback inside a
  segment (the editor can already split an entry and cut what no must_keep covers). No schema change in this
  pass; S1 may give waits their own segments anyway. If the prompt alone is judged insufficient, stop and report
  instead of adding a `SegContext` field (that needs OpenAPI + frontend type regeneration).
- Accept: prompt test/snapshot updated; real effect is measured on the next benchmark.

## Lane A: agent loop (orchestrator, checks)

A1. **The writer gets numeric timing feedback at the script stage.** Today `hold_bounded`/`dead_air` run only once
a plan exists (`checks.py:1108`; `script_checks` `:1047` has neither); the writer gets at most 4 of
`max_turns=6` and burned them on vague "too long" notes in 11 of 13 freeze/dead-air cases.
- Add an agent-only script-stage timing check (in `script_checks` only or in `AGENT_ONLY_CHECKS`; it must not
  appear in `recheck` / the review page or block approval).
- Conservative so it cannot contradict plan-stage checks: fire only when a block's voiced clip exceeds the
  block's max picture plus `MAX_HOLD_S`, or falls short of its min picture minus `DEAD_AIR_S`, using R's
  `picture_range` (until R merges, a local stub with the same signature; replace at merge).
- Feedback has numbers: seconds over/under and words to cut/add at the measured voice rate, with one named
  margin constant (not exactly to the limit). Also fix the plan-stage hints (`checks.py:717`, `:768`) to use the
  margin.
- No change to `max_turns` or `EDITOR_TURNS`.
- Consider routing `dead_air` to the editor when it has spare picture to cut or speed up, as `hold_bounded`
  already does; do it if small.
- Accept: on excel-570 and ppt-960 saved drafts, the new check fires at the script stage with numeric feedback.

A2. **`best()` never re-ships a draft known to fail.** `_log_with` (`orchestrator.py:239-256`) scores with the
checks that ran at that stage; `best()` (`:298-303`) compares across stages. excel-570: n=2 and n=4 both 0.999
at the script stage (p_yes 0.72 vs 0.58); the block_03 2.55 s hold clears only in n=4.
- A draft takes its **worst known score**, grouping attempts by equal draft content (in excel-570, n=2, n=3, n=5
  are the same draft → 0.908, so n=4 wins). Apply wherever `best()` is a fallback (`_with_advice`, `_redo`) and
  in `_stuck`.
- Accept: unit test with the exact five excel-570 attempts expects n=4; a premiere-450-shaped test likewise.

A3. **`key_terms_kept` becomes a real signal and reaches the writer.** Today (`checks.py:263-311`, `_vocabulary`
`:1192`, `_has_term` `:1271`) it is per block, counts on-screen text, exact word forms, junk terms; it fails on
19 of 21 saved states, and 79/129 flags are said elsewhere in the script. It is soft and never reaches the
writer.
- Coverage over the whole script, from speech only, with word forms. Keep the user-visible card's per-block item
  shape (`IssueItem` where/span; `issues-panel.test.tsx:140-167`); note that a changed `issue_id` makes earlier
  dismissals reappear.
- Generic-term filtering via the `transcript_context` prompt (`prompts.py:103-110`), not a code list. Its effect
  is not replayable (key_terms are stored); defer to the benchmark.
- Missing terms ride only on redos triggered by something else, capped (e.g. ≤5 terms) so they don't crowd out
  timing feedback. The check stays soft.
- Accept (recompute `key_terms_kept` on the 21 saved states): fires on far fewer than 19.

## Done for all lanes

- Verify the worktree base is `8ebe905` or later (`git log -1`); if not, `git reset --hard` to it before work.
- `cd backend && uv run ruff check . && uv run ruff format --check . && uv run pyright` clean; targeted pytest for
  touched modules green. **Do not run DB-backed tests** (shared Postgres; lanes run in parallel). The
  orchestrator runs the full suite after merging. Frontend checks only if a lane touched frontend (S3 should not).
- Migrations frozen; no new DB columns. If one is truly needed, stop and report.
- Report each acceptance criterion with the recompute output (before → after).
- Commit in the lane's worktree branch with `RI:` messages. Do not push.
