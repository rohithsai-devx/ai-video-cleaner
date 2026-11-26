# Narration sync, part 2: every line starts on its moment

**Status:** approach agreed with the owner, 2026-11-26. Phase A is ready to implement. Phase B starts only after the owner says go on Phase A's results.
**Depends on:**
- `sync-recorder-and-metric.md` (part 1): the sync metric in `evals/sync_eval.py` and `evals/metrics/sync.py`.
- Commits `edd8040`, `c6f7a1a`, `af807a5`.

## Why

AI voice drifts away from the picture inside a block.
- A block is one paragraph and one voice clip. `runs/timeline.py` `narrated_units` → `_fit_group` matches only total lengths: it trims, extends, slows, then holds the last frame.
- Nothing ties a sentence to the second it describes.
- Part 1's metric on five renders: average miss 2.1–3.9 s, and up to 6 lines more than 1 s ahead per video.
- Video 1's article block runs −3.5 s and +4.4 s.

## Owner decisions (2026-11-26)

1. **Code finds when, the model says what.**
   - Code finds candidate moments from picture change.
   - The vision model only names them, and may only answer for the times it is given.
2. **One voice clip per line.** No Whisper alignment of block clips.
3. **Trial set: 4 build videos plus 2 held-out.**
   - Build: video 1, `photoshop-Photoshop_A_Task_1_9_3_25_5_19-840`, `google-sheets-Google_Sheets_B_Task_2_8_13_2025_13_47_36-570`, `figma-Figma_A_Task_1_8_13_2025_19_27_25-1020`.
   - Held-out: `excel-Excel_B_Task_1_8_30_25_3_54-840`, `google-slides-Google_Slides_B_Task_2_8_12_2025_11_41_01-2010`.
   - **Do not open, score or watch the held-out cases until the final Phase A scoring run.**
4. **Win bar.** Every condition must hold on the held-out pair, new against baseline:
   - strict precision +10 points or more (mean of the two);
   - lines more than 1 s ahead (`ahead`) at least halved;
   - `mean_miss` under 1.5 s;
   - no frame hold longer than `MAX_HOLD_S` that the baseline did not have;
   - total length at most +10 %;
   - the owner's watch-through agrees.

## The approach

| # | Step | Who | In | Out |
|---|---|---|---|---|
| 1 | Candidate moments | code | 1 fps frames of the mezz, segments, contexts, the block's kept entries | times in source seconds |
| 2 | Name moments | vision model | before/after frame pair per candidate, with times | `{t, what}` or not narratable |
| 3 | Write lines | text model | named moments with word budgets, the block's current text, key terms, nearby speech | `lines: [{text, event_t}]` |
| 4 | Validate lines | code | lines | valid, or exact repair notes for 3 |
| 5 | Voice | TTS, per line | line text | clip and measured seconds |
| 6 | Place | code (pure) | lines, seconds, the block's entries, contexts, bounds | `Unit`s |
| 7 | Timing check | code | placement | pass, or a "shorten line k to ≤ N s" note for 3 |
| 8 | Measure | part 1 metric | render | scores |

### Step 1: candidate moments (code)

- **Signal.** `Keyframe.diff` is ffmpeg's scene score against the *immediately previous video frame*, so a change between two 1 fps samples barely shows. Compute a **sample-to-sample** change instead:
  - take frames at 1 fps (the frames already extracted, or `fps=1` from the mezz);
  - convert to grayscale at 64 px wide;
  - use the mean absolute difference to the previous sample, 0..1.
- **A candidate** is:
  - the start of each non-idle segment the block keeps;
  - any sample inside the block's kept entries whose change is at least `EVENT_CHANGE`.
- **Merging and capping:**
  - drop samples in idle segments (`packet.context_idle`), in cut entries, and in drops;
  - merge candidates closer than `EVENT_MERGE_S = 1.5` (keep the earlier one);
  - cap at one per `EVENT_MIN_GAP_S = 2.0` of kept picture, keeping the larger changes.
- **Choosing `EVENT_CHANGE`:**
  - set it from the 4 build videos only;
  - report the change distribution, the chosen value, and how many candidates were named narratable vs not.
- **Code:** a pure function in `backend/app/runs/anchoring.py`: `candidate_moments(changes, segments, contexts, entries, drops) -> list[float]`. The image differencing lives in the trial script in Phase A and moves to preprocess in Phase B.

### Step 2: naming moments (vision model)

- **One call per segment** that has candidates.
- **Input:**
  - per candidate, the sample just before and the one at or just after, each labelled with its time;
  - the analyst's existing `label` and `screen_text` for the segment.
- **Output:** `{events: [{t, what, narratable}]}`.
  - `what` is a few words a narrator can say ("opens the Export dialog", "scrolls to Open roles").
  - `narratable` is false for cursor moves, loading flicker, animation or video playing on the page.
- **Code keeps only** `t` values that were offered (exact match), and only narratable ones.
- **Prompt rules:**
  - describe only what changed between the two frames;
  - use on-screen names exactly as shown;
  - recorder chrome and the Stepwise recorder page are never an event.

### Step 3: writing lines (text model)

This is a rewrite of each AI-voice block into lines. No new facts.
- **Input per block:**
  - `moments: [{t, what, budget_words}]`, where `budget_words = floor((next_t − t − LEAD_S) × voice_wps)`; the last moment uses the end of the block's picture;
  - the block's current `text`, as the source of facts and wording;
  - `key_terms`;
  - the original speaker's words within ±2 s of each moment, when there are any.
- **Output:** `lines: [{text, event_t}]`, with `event_t` either an offered `t` or `null`.
- **Prompt rules:**
  - one line per moment it narrates, and it may skip minor moments;
  - in time order, and each line is about what is on screen at its moment;
  - each line within its budget;
  - at most one `null` line, which comes first: an intro at the block start;
  - keep the current text's facts and key terms, and add none.
- **Validation (step 4, code)**, with exact repair notes such as "line 2: 14.0 s is not an offered time; offered: 12.0, 16.0" or "line 3: 9 words, budget 5":
  - `event_t` values are offered and strictly increasing;
  - at most one `null`, and only first;
  - every line non-empty and within budget plus 1 word.
- **Retries:** use `app.agent.revise.call_with_repair` / `complete_with_repair` with the existing attempt budget. A block that still fails keeps today's single-clip behaviour, and the report counts these.

### Steps 5–7: voice, placement, timing (code)

- **Voice:** one clip per line through the existing speaker, measured as today. Clip keys stay content-addressed by text, so an unchanged line reuses its clip.
- **Placement**, `place_block(...) -> list[Unit]` in `anchoring.py`, pure and unit-tested:
  - Split the block's kept picture at the source times of its used moments. Stretch *k* runs from moment *k* to moment *k*+1; the last runs to the end of the block's picture. A `null` intro line owns the stretch from the block start to the first used moment.
  - Line *k* plays from `LEAD_S = 0.3` into stretch *k*. Its audio is `LEAD_S` of silence plus the clip.
  - **Stretch shorter than `LEAD_S` + clip:**
    - slow the stretch's pieces evenly down to `MIN_SPEED` (0.85);
    - then hold the stretch's last frame (the frame just before the next moment);
    - the next moment moves later, so lag never carries over.
  - **Stretch longer than `LEAD_S` + clip + `MAX_SILENCE_S` (2.0):**
    - shorten the excess only in cuttable, non-idle pieces, never through `must_keep`, and never below the piece's `min_dur`;
    - speed up to `MAX_SPEED` first, then trim the tail of the stretch's last cuttable piece;
    - what can't be shortened plays in silence.
  - One `Unit` per stretch, `audio="clip"`, keyed by a line clip id. Blocks without lines and silent groups behave exactly as `narrated_units` does today.
- **Timing check** (`line_on_time`):
  - after placement every line starts within `[event_out, event_out + 1.0]`, where `event_out` is the moment's output time;
  - by construction a line never starts early, so a failure means the hold for its stretch exceeded `MAX_HOLD_S`;
  - the note to the writer: "line k: shorten to ≤ N s (about W words)".

## Phase A: offline trial

**Goal:** go/no-go evidence. **Product behaviour does not change.**

**Owns:**
- `backend/app/runs/anchoring.py` (new, pure, not imported by any product path);
- `backend/tests/runs/test_anchoring.py`;
- `evals/anchor_trial.py`;
- `evals/tests/test_anchor_trial.py` (pure parts only).

All prompts for steps 2 and 3 live in `evals/anchor_trial.py` for Phase A.

**A1. Pure module and tests** (`anchoring.py`), with these cases:
- candidates:
  - merge at 1.5 s;
  - idle, cut and drop exclusion;
  - the cap per 2 s;
  - a segment start always present;
- line validation: an offered time; increasing order; a `null` only first; the budget;
- placement:
  - an exact fit;
  - a long line (slow, then hold before the next moment, and the next line still on time);
  - a short line with excess silence (a cuttable stretch is shortened; a `must_keep` one is not);
  - an intro line;
  - a block where the writer used no moments, which gives exactly today's units;
- `line_on_time` passes and fails;
- every output unit's `seconds` equals its audio length (`LEAD_S` + clip) or longer.

**A2. Trial script** (`evals/anchor_trial.py`).
- **Inputs:**
  - Eval cases: `evals/renders/<case>/result.json` (`state` holds `pre`, `seg_contexts`, `script`, `edit_plan`, `transcript_ctx`, `clip_seconds`). Get frames from the case's mezz through the eval harness store (see `evals/harness/`).
  - Video 1: run `1500927f…` proposal v2 from the local DB. Use the pattern in `/private/tmp/claude-501/-Users-rohithsai--paradev-worktrees-ai-video-cleaner-translucent-science-a8d82136/9cfffd09-75af-495f-9643-7cfb9398222d/scratchpad/sync/offline_render.py`: `worker_tx`, `review.latest`, `stages._pre_result`, then `MediaEngines.render`.
- **For each video:**
  1. **Baseline:** render the same proposal with today's code, AI voice, same voice id.
  2. **Anchored:**
     - steps 1–5;
     - place every block with `place_block`;
     - render the resulting units with the existing stitcher (`media._graph` / the render path), passing the line clips. If the render entry point only takes a `Proposal`, add the smallest trial-only adapter in the script, not in `app/`.
  3. Score both with `evals/sync_eval.py` (part 1 judge) into `evals/renders/_anchor/2026-11-26/{baseline,anchored}/`.
- **Caching:** cache every model call (moments, names, lines, clips) per video, so a rerun is free.
- **Per video, record:**
  - candidates found / named / used;
  - writer repair count;
  - blocks that fell back;
  - total length;
  - the longest hold;
  - every `line_on_time` failure.

**A3. Order of work.**
1. Build and debug on the 4 build videos only. Report their numbers.
2. Then one final run on the 2 held-out cases with no code or prompt change after it starts.
3. Write `evals/renders/_anchor/2026-11-26/report.md` with:
   - the win-bar table: held-out baseline vs anchored, each bar condition and pass/fail;
   - the build-video table;
   - the `EVENT_CHANGE` choice;
   - paths to the side-by-side videos.

**Out of scope for Phase A:** any change to the agent graph, contracts, prompts in `app/agent/prompts.py`, render, review API or frontend; the 24-case eval.

**Acceptance for Phase A:**
- A1 tests pass. `anchoring.py` is imported only by tests and the trial script; check with `grep`.
- The report exists, the held-out cases were run once, and the win-bar table is filled from `score.json` files.
- The backend suite and evals tests pass, and pyright and ruff are clean.

## Phase B: build it into the product (only after the owner's go)

This is specced here so the shape is agreed. **Do not start it in the Phase A session.**

**B1. Contracts.** Proposals are stored as JSON, so there is no migration. Old proposals have no `events`/`lines` and render exactly as today.
- `SegContext.events: list[Event] = []`, where `Event{t: float, what: str}`.
- `ScriptBlock.lines: list[Line] = []`, where `Line{text: str, event_t: float | None}`.
  - When `lines` is non-empty, `text` is the lines joined with a space. Validation enforces this.
- `Keyframe.change: float | None = None`, the sample-to-sample change from preprocess.
- `Unit` gains `audio_offset: float = 0.0`, and `audio` clips are addressed per line.

**B2. Preprocess.** Compute `Keyframe.change` in `media.preprocess` from the sampled frames (64 px grayscale mean absolute difference). Add a pure function and a test.

**B3. Agent.**
- `vlm_context` names candidate moments (step 2) in the same per-segment call when the segment has candidates, or in one extra call. Choose the cheaper option that keeps the prompt focused, and report which.
- `script_writer` writes lines (step 3) for AI voice. The original-voice path is unchanged.
- Prompts move to `app/agent/prompts.py`.
- `checks.py`:
  - add hard `line_on_time` (routed to the writer with the budget note);
  - delete soft `one_scene_per_block`, keeping `MIN_LINE_S` where it is still imported.

**B4. Voice and render.**
- `ensure_clips`, `voice_clips` and `script_writer._spoken` work per line.
- `timeline.narrated_units` calls `anchoring.place_block` for blocks with lines.
- `media._graph` honours `audio_offset` (leading silence) instead of baking it into the clip.
- The review preview (`runs/review.py`, `runs/script_lines.py`) uses the same units.

**B5. Review editing.**
- **A hand edit of a block's text** re-splits it into sentences (the same splitter as the metric's `sentences`, any script):
  - lines keep `event_t` by position while they last;
  - an added line has `event_t = null` and follows the line before it (its stretch merges with the previous line's);
  - a removed line frees its moment.
- **Fix with AI** goes through the writer, so it produces lines.
- **Frontend:** the script panel keeps editing block text. Optionally show each line's moment time as a small chip; if added, it needs a test, and if not, say so.

**B6. Checks and evals.**
- Unit tests for every new pure function.
- An integration test: a proposal with lines renders units whose clip starts are within 1 s after their moments.
- Then the 24-case eval, **only when the owner says go.**

## Checks (both phases)
- **Backend:** `cd backend && uv run pyright app && uv run ruff check app ../evals && uv run pytest -q tests ../evals/tests`. Stop the local dev worker and API first; they share the DB with the tests.
- **Evals typing:** `cd evals && uv run --project ../backend pyright anchor_trial.py`.
- **Frontend** (Phase B only): `cd frontend && npm run check`.

## Phase B go (owner, 2026-11-26) and amendments from Phase A

The owner chose to go ahead with Phase B even though Phase A missed one bar condition: Excel `mean_miss` was 2.66 s against the 1.5 s bar. See `evals/renders/_anchor/2026-11-26/report.md`.

Amendments to Phase B:

- **B0. A switch.**
  - Add the setting `anchored_narration: bool = True` in `app/shared/config.py`.
  - When it is false, AI voice runs exactly today's path. That means no events, no lines, one clip per block, and `narrated_units` unchanged.
  - Test both values.
- **B4 voice.** Trim each line clip's trailing silence to 0.15 s before its length is measured, as the trial did. Phase A found that the TTS adds 0.5–1.3 s of silence to every clip.
- **B3 writer.**
  - Word budgets run to the next moment the writer *uses*, not the next one offered (Phase A deviation 2).
  - **Keep content:** the lines must keep the facts and key terms of the block's current text. They must not shrink to captions ("Correct!").
  - Add a soft finding, `content_kept`: the share of the previous text's key terms and named on-screen things that the lines still say, flagged below 0.9.
- **B3 naming.** For a segment-start candidate, the "before" frame is the last *kept* frame of the previous kept entry, not the previous source sample. Phase A found that segment starts were almost always named "no change".
- **Carry over Phase A's deviations 3–7:**
  - `line_on_time` also fails a stretch that holds more than 1 s;
  - an intro with no picture before its moment is rejected;
  - picture before the first used moment, with no intro, plays silent;
  - a speed-up is capped by the segment's own `max_speed`;
  - a block with no narratable moment keeps today's unit and clip.
- **B6.**
  - Rerun the Phase A trial videos through the real pipeline path, not the trial script, and report the sync metric next to Phase A's anchored numbers.
  - The 24-case eval stays on hold.
