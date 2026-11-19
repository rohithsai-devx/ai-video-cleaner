# Spec: scene-paced narration (the voice sets the picture, one scene per line)

Status: draft for the owner, 2026-11-19. Problem 4 of the post-upload quality series.
Builds on `script-writer-context.md` (scene packet), `revise-loop-and-fix-with-ai.md` (revise
runner, patches) and `review-voice-preview.md` (content-addressed clips, `plan_render` preview).
Ideas come from a read of HKUDS/VideoAgent (`environment/roles/voice_generator.py`,
`vid_editor.py`, `tts/tts_slicer.py`, `tts/tts_writer.py`, `tts/tts_replace.py`,
`agents/multi.py`); no code is copied.

## Why

On the careers recording (AI voice), the rendered video froze the careers hero for about 8 s and
an article card for about 15 s while the narration kept talking, and lines described the next
scene while the previous one was still on screen.

Causes, in the code as of `23cff32`:

1. **One clip covers many scenes.** A `ScriptBlock` may span several `seg_ids`; it is spoken as one
   clip, and `timeline._fit_group` shares that clip across the block's entries **by span length**.
   Nothing ties a sentence to the scene it describes.
2. **Overflow becomes an unbounded freeze.** `_fit_group` adds the whole shortfall as `freeze_s` on
   the block's last piece. No check limits it.
3. **The script is judged on estimates.** Clips are spoken in `video_editor._spoken`, after the
   script was accepted. In the script stage `orchestrator._results` runs `length_fit` on
   `words / voice_wps`, not on measured seconds.
4. **The reviewer never sees what plays.** `_summary` sends the script and plan as JSON. It never
   sees "this line, N seconds, over this picture, M seconds, holding K seconds".

## What we take from VideoAgent, and what we leave

| VideoAgent | What it does there | What we take |
|---|---|---|
| `VoiceGenerator` | Speaks the narration scene by scene and writes each scene's end time | One clip per scene (D1), measured as soon as it is written (D2) |
| `VideoEditor` / `TTSReplace` | Cuts or stretches each picture to its own audio's length, then concatenates the pairs | The clip sets the picture length per scene; the hold is bounded (D3, D4) |
| `TTSWriter` | Rewrites one slice only, keeping its length | The existing per-block patch, now given measured seconds and a target (D2) |
| `MultiAgent` judge and reflection | Sends a failure back to the step that caused it | An explicit routing table, plus a hold check that picks its target (D4, D6) |

Not taken: the runtime pipeline planner and intent picker (our steps are fixed), the frame picker
(falls back to frame 0 on any error), voice cloning, passing files on disk, and the librosa
silence slicer (per-scene clips make it unnecessary).

## Non-goals

- Turning `video_editor` into a tool-calling loop. That may come later and is its own spec.
- Sentence-level lines inside a block (`ScriptBlock.lines`). This is the fallback if D1 is not
  enough; it changes the contracts and the review UI.
- Transcribing the generated voice to align words.
- Any frontend change beyond the review screen showing more, shorter blocks.

## Anti-goals

- A frozen frame longer than `MAX_HOLD_S` in any rendered AI-voice video that passed the checks.
- A line that plays over a scene it does not describe.
- Speaking the same text twice (clips stay content-addressed, as in `review-voice-preview.md`).
- Hard-coded editorial rules. Code only enforces the mechanical limits named here.

## Design

### D1. One scene per block, joined only when a scene is too short to say anything

- **Writer prompt** (`prompts._WRITER_INPUT`, `SCRIPT_WRITER_AI`): each block narrates one scene.
  It replaces "A block covers one or more consecutive scenes ... Start a new block where the step
  changes". A scene joins a neighbouring block only when it is IDLE or its narration limit is
  below `MIN_LINE_S`. A block's words describe only its own scenes.
- **New constant** `checks.MIN_LINE_S = 2.5`, which is 5 words at `VOICE_WPS = 2.0`: the shortest
  stretch that can carry one spoken line.
- **New check** `one_scene_per_block` (target `script_writer`, AI voice only). A block fails when it
  covers two or more scenes whose narration limit max is at least `MIN_LINE_S`. The issue names
  the scene to split at: "This part talks over two scenes; give the <heading> scene its own
  line."
- **No contract change.** `ScriptBlock.seg_ids` already carries the scenes. A block is now nearly
  always one scene, so `_fit_group`'s split by span only applies to short scenes that were joined.
- Original voice is unchanged. Its blocks are groupings of the speaker's own words, and picture and
  sound are cut together.

### D2. Speak at the script stage, so the writer is judged on real seconds

- `script_writer` (the node) speaks each block right after `run_node` when `voice == "ai"` and
  `Ctx.speak` is set. It returns `{"script": ..., "clip_seconds": ...}`. This is the same call
  `video_editor._spoken` makes today, moved earlier. The clip store reuses a WAV whose text did not
  change, so a patched script re-speaks only its changed blocks (the TTSWriter idea).
- `orchestrator._results` (script stage) passes `clip_seconds` to `length_fit`, keeping only
  measured lengths whose text still matches (`checks.matching_clips`).
- The `length_fit` issue `fix` states measured seconds and the target in seconds as well as words:
  "Measured 9.4 s for 4.0–6.5 s of picture; cut about 6 words."
- `video_editor` stops speaking. It reads `state.clip_seconds` and still receives `narration_s`.
  `_spoken_line_changed` and the edit-stage flow keep working, because `clip_seconds` is already
  in state when the editor starts.

### D3. The clip sets the picture length, and the picture never waits long

In `timeline._fit_group`, for each block, in this order:

1. **Picture longer than the clip:** trim cuttable entries toward the clip (the existing `_fit`).
   Never go below `min_dur` or cut into `must_keep`.
2. **Picture shorter than the clip:** slow the block's pieces evenly, down to `MIN_SPEED`
   (new, `0.85`). This is VideoAgent's stretch, kept mild because a screen recording looks wrong
   in slow motion.
3. **Remainder:** hold the last frame, as today.

`MIN_SPEED` is a mechanical global limit, defined in `timeline.py` beside `_fit_group`. Owner
decision: keep step 2 (default) or drop it and rely on D4 alone.

### D4. New check `hold_bounded`

- **The calculation** is pure and lives in a new module `backend/app/runs/holds.py`:

  ```python
  MAX_HOLD_S = 1.0

  @dataclass(frozen=True)
  class Hold:
      block_id: str
      seg_ids: list[str]
      hold_s: float       # frozen seconds in this unit
      spare_s: float      # picture of this block's segments the plan cut, within max_dur

  def long_holds(
      units: Sequence[Unit], entries: Sequence[EDLEntry],
      contexts: Sequence[SegContext], segments: Sequence[Segment],
  ) -> list[Hold]:
      """Units holding more than MAX_HOLD_S, each with the picture that could cover the gap."""
  ```
- **The check** `hold_bounded` runs inside `checks.recheck`, AI voice only. It calls `plan_render`
  with the measured `clip_seconds`, then `long_holds`, and fails on every `Hold` it returns.
- Each issue goes to whichever step can actually fix it:
  - **`video_editor`** when `spare_s >= hold_s - MAX_HOLD_S`, meaning the plan cut enough of the
    block's own picture to cover the gap. Fix text: "Keep about N s more of <heading>."
  - **`script_writer`** otherwise. Fix text: "Measured N s for M s of picture; cut about K words."
- If a `CheckResult` cannot carry mixed targets, emit one result per target with the same name and
  update `_CHECK_NAMES` to match.
- In review (`for_review=True`), `hold_bounded` blocks rendering the same way `length_fit` does.
  Fix with AI and spot choices go through the same check, so a choice that creates a long hold is
  caught, which also covers handoff 2026-11-03 priority 1.

### D5. The reviewer judges what will actually play

- `orchestrator._summary` adds `plays` in the edit stage: one row per `plan_render` unit with the
  block id, the scene heading, the line, the clip seconds, the picture seconds and the hold seconds.
- `REVIEWER` gets one line under "Edit plan": "Each line must describe the picture it plays over
  (see `plays`). A line about another scene is a problem; name the block."

### D6. Routing, written down

`CheckResult.target` already routes, and only `fix_options_respected` is special-cased
(`_route_target`). Record the table in `docs/design/hld-lld.md` (agent graph section) and test it:

| Failure | Goes to |
|---|---|
| `length_fit`, `one_scene_per_block`, `no_repetition`, `key_terms_kept`, `coverage_order`, `nothing_invented`, `clean_only` | `script_writer` |
| `edl_valid`, `edl_covers_script`, `cuts_spare_must_keep` | `video_editor` |
| `hold_bounded` | per issue (D4) |
| `fix_options_respected` (script side) | `transcript_context` |
| Reviewer issue | The node under review |

## Lanes

Lanes A and B run in parallel, each in its own worktree branched from
`greeting-stepwise-check-i-a8d82136`. **They share no file.** Lane C starts after both have merged
into that branch. Each lane is one `implement` run: one implementer, then review. Any lane that
needs a file it does not own stops and reports; it does not edit that file.

Gates for every lane, from `backend/`: `uv run ruff check .`, `uv run ruff format --check .`,
`uv run python scripts/check_layout.py`, `uv run pyright`, and `uv run pytest` on the lane's tests
plus `tests/agent tests/runs`. Before running pytest, stop any local stack
(`pkill -f 'uvicorn|app.pipeline'`); pytest and a live worker share the database.

### Lane A: writer side (D2, then D1)

**Owns:** `backend/app/agent/prompts.py` (writer prompts only), `agent/nodes/script_writer.py`,
`agent/nodes/video_editor.py`, `agent/nodes/orchestrator.py`, `runs/checks.py`, and new tests
`tests/agent/test_scene_paced_writer.py`.
**Must not touch:** `runs/timeline.py`, `runs/holds.py`, the `REVIEWER` prompt.

Steps:
1. D2: speak in `script_writer`; drop `_spoken` from `video_editor`; measured `length_fit` in the
   script stage of `orchestrator._results`; new `length_fit` fix text.
2. D1: writer prompt rules; `MIN_LINE_S`; `one_scene_per_block` in `checks.py`, registered in
   `_CHECK_NAMES`, run in the script stage and in `recheck`.

Done when these pass as tests:
- A1. A block covering two non-idle scenes, each with a narration max of at least 2.5 s, fails
  `one_scene_per_block`; the issue names the second scene; the graph routes to `script_writer`.
  An idle scene, or one under 2.5 s, joined to a neighbour passes.
- A2. On an AI-voice run, `clip_seconds` is set when the script stage is reviewed, and `length_fit`
  there uses measured seconds (a fake speaker returns lengths that differ from the word estimate).
- A3. After a patch changes one block, the fake speaker is called for that block only.
- A4. `video_editor` makes no speaker calls and still sends `narration_s`.
- A5. Original-voice runs: no speaker calls, and `one_scene_per_block` passes trivially.

### Lane B: render side (D3, then the D4 calculation)

**Owns:** `backend/app/runs/timeline.py`, new `backend/app/runs/holds.py`, and new tests
`tests/runs/test_holds.py` and `tests/runs/test_timeline_fit.py`.
**Must not touch:** `runs/checks.py`, anything under `agent/`.

Steps:
1. D3: `MIN_SPEED = 0.85` in `timeline.py`. `_fit_group` trims, then slows evenly down to
   `MIN_SPEED`, then holds the rest. Keep the current `narrated_units` and `plan_render`
   signatures.
2. D4 calculation: `holds.py` with `MAX_HOLD_S`, `Hold` and `long_holds`, exactly as in D4.

Done when these pass as tests:
- B1. A clip 2 s longer than its picture: speed is at least 0.85 on every piece, and the hold is
  what slowing cannot cover.
- B2. A picture longer than its clip is trimmed as today (no change to existing timeline tests).
- B3. `long_holds` returns nothing when every hold is at most 1.0 s, and one `Hold` per unit above it.
- B4. `spare_s` counts the picture the plan cut from the block's own segments, capped by `max_dur`
  and never counting another block's segments.
- B5. Original-voice units are unchanged.

### Lane C: join (D4 check, D5, D6, replay)

Starts after A and B are merged. **Owns** everything else in this spec.

Steps:
1. D4 check: `hold_bounded` in `checks.recheck`, built on `plan_render` and `long_holds`; per-issue
   target (one result per target if needed); review blocks on it like `length_fit`.
2. D5: `plays` rows in `orchestrator._summary`; the reviewer line in `REVIEWER`.
3. D6: routing table in `docs/design/hld-lld.md`, plus one test asserting each check's target.
4. Replay and real run.

Done when:
- C1. A hold over 1.0 s with enough `spare_s` routes to `video_editor`; without it, to
  `script_writer`.
- C2. A review choice (Fix with AI or a spot pick) that creates a hold over 1.0 s fails
  `hold_bounded` with `for_review=True`.
- C3. The reviewer request in the edit stage contains `plays` with line, clip, picture and hold
  seconds.
- C4. Replaying the careers recording through the graph: no unit holds over 1.0 s, and no block
  covers two scenes that each have a narration max of at least 2.5 s.
- C5. One real signed-in review and render of that recording. Record the run id and the longest
  hold. A graph-only replay does not count.
