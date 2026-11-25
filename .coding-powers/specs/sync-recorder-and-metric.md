# Narration sync, part 1: a trusted sync metric, and no Stepwise screen in recordings

**Status:** settled with the owner, 2026-11-25. Implemented by a separate session and reviewed by the coordinator.
**Scope:** lanes M and R below. Event-anchored narration (part 2, "step 3") is **not** in this spec. It waits for lane M's metric.

## Why

In AI-voice renders the narration does not match the picture.

**Cause 1: our own screen is in the recording.**
- On video 1 the first ~6.4 s show `localhost:3000/record` (the timer and Stop button), while the voice already says "The careers page pairs…".
- Video 2 shows the recorder at 0–5 s and again at 11–13 s, when the user went back to Stepwise mid-recording.
- Nothing removes those seconds:
  - scene detection did not split there (seg_01 is 0–9.8 s);
  - the analyst prompt (`agent/prompts.py:191-194`) says to leave recorder chrome out, so it describes that scene as the careers page;
  - the writer then narrates the careers page from 0 s.
- The same happens at the end, when the user comes back to Stepwise to press **Stop**.

**Cause 2: the voice drifts inside a block.** This is part 2's problem. It needs a metric we can trust first.

**The current sync metric is not trustworthy.**
- `evals/sync_eval.py` decides where a named thing is visible from a **text** timeline: the screen name plus up to 12 readable words per frame.
- That works for web text, but fails for visual things. In Photoshop the judge said "the selection" first appears at 20 s, while it is plainly visible at 1 s.
- Screen recall is also meaningless for desktop apps, where every frame is "Photoshop".

## Lane M: the sync metric (evals only; commit 1)

**Owns:** `evals/sync_eval.py`, `evals/metrics/sync.py`, `evals/tests/test_sync.py`. These three files are new and uncommitted; they are part of this commit.

**M1. Visibility comes from the frames, per mention.**
- `_mentions` keeps the judge that finds *what* each sentence names (`sentence`, `phrase`), but no longer asks for `visible_s`. Rename the cache to `mentions.v2.json`.
- A new step `_visibility` makes one vision call per mention:
  - frames at 1 fps from `said_at − 8 s` to `said_at + 8 s`, clamped to the video, 768 px wide, each labelled with its second;
  - the question: is `<phrase>` (as meant in "<sentence>") visible in each frame? Schema `{frames: [{t: int, visible: bool}]}`;
  - the seconds answered yes become `Mention.visible_s`.
- Cache to `visibility.json`, keyed by `"<sentence index>|<phrase>"`.
- Extract the frames once per video into `OUT_DIR/<name>/frames/` (kept, so a person can look at them) and reuse them for labels, visibility and the check sheet.
- `WINDOW_S = 8` lives in `metrics/sync.py`.

**M2. Scores.**
- `offset`, `said_at` and `TOL_S` are unchanged.
- A mention with no yes inside its window counts as `unseen`.
- Report both:
  - `precision`: hits over seen mentions;
  - `strict_precision`: hits over all mentions.
- **Replace screen recall with change recall.**
  - The frame labeller also returns `change: str`, meaning what visibly changed since the previous frame that a narrator could name ("Export dialog opened", "switched to the Brush tool"), or `""`. Rename its cache to `frames.v2.json`.
  - Consecutive non-empty changes less than 2 s apart merge into one change, at the first second.
  - A change is narrated if some mention is said within `[t − TOL_S, t + NARRATE_S]`, with `NARRATE_S = 4`.
  - `recall` = narrated changes over changes.
  - Delete `screen_runs`, `ScreenRun`, `screens` and `screens_named`.
- The summary table columns: video, precision, strict precision, change recall (n/N), median offset, ahead >1 s, behind >1 s, unseen, mentions.

**M3. A check sheet for a person.**
- For each video write `OUT_DIR/<name>/check.md` with 10 mentions spread evenly by `said_at`. For each give:
  - the sentence, the phrase, `said_at`, `offset` and `visible_s`;
  - the relative paths of the frame at `said_at` and of the nearest frame judged visible.
- That is what the ≥9/10 hand agreement check is done on.

**M4. Tests** (pure, no network), in `evals/tests/test_sync.py`:
- unseen in the window, and its effect on `precision` vs `strict_precision`;
- change merging (two changes 1 s apart become one);
- change recall inside and outside `NARRATE_S`;
- the existing `said_at`, `offset` and `sentences` tests still pass;
- delete the `screen_runs` test.

**M5. Run it** on exactly these five videos. This is not an eval run: evals stay on hold.

| Video | Kind | Path |
|---|---|---|
| video1 | web | `/private/tmp/claude-501/-Users-rohithsai--paradev-worktrees-ai-video-cleaner-translucent-science-a8d82136/9cfffd09-75af-495f-9643-7cfb9398222d/scratchpad/sync/video1.mp4` |
| video2 | web | same folder, `video2.mp4` |
| photoshop-Photoshop_A_Task_1_9_3_25_5_19-840 | desktop | `evals/renders/<name>/out.mp4` |
| google-sheets-Google_Sheets_B_Task_2_8_13_2025_13_47_36-570 | spreadsheet | `evals/renders/<name>/out.mp4` |
| figma-Figma_A_Task_1_8_13_2025_19_27_25-1020 | design | `evals/renders/<name>/out.mp4` |

- Write to `evals/renders/_sync/2026-11-25/`. It is git-ignored through `/evals/renders/`, and it has no `out.mp4`, so `--renders` does not pick it up.
- Then look at the `check.md` frames yourself for at least 2 videos (one of them Photoshop) and report your agreement count. Do not claim validation; the owner and coordinator do the final hand check.

**Acceptance for lane M:**
- On Photoshop, "selection" (or the closest selection mention) is judged visible within ±1 s of when it is said, if the frames show it.
- Every score in `score.json` can be recomputed from the cached JSON with no network.
- Pyright and ruff are clean on the three files.

## Lane R: remove the Stepwise screen from recordings (commit 2)

**Owns:**
- `frontend/src/features/recorder/{machine.ts,media.ts,record-screen.tsx}` and their tests;
- `frontend/src/api/upload.ts` and the generated API types;
- `backend/app/videos/{schemas.py,router.py}`;
- `backend/app/pipeline/{media.py,media_engines.py,engines.py,stages.py}`;
- `backend/app/agent/prompts.py`, the analyst part only;
- a new `backend/migrations/17_videos_self_spans.sql`;
- `backend/migrations/03_rls_tests.sql`, as a new case only;
- backend tests.

**R1. The recorder notes when the Stepwise tab shows itself.**
- **Times are media time:** the same clock as `elapsedMs` and `durationS`. Paused time is not in the media and must not shift the marks.
- **A span opens** at recording start (the tab is visible when Start is pressed), and whenever `document.visibilityState` becomes `visible` while recording or paused.
- **A span closes** when the tab becomes `hidden`, or at stop if it is still open. That last span is the "came back to press Stop" span. It applies to the in-page Stop and to the time limit. Chrome's "Stop sharing" bar while on another tab leaves no open span.
- **Send `self_spans` only** when the captured surface is `monitor` or `window` (`videoTrack.getSettings().displaySurface`), and only if the tab was hidden at least once. A `browser` (single tab) capture, or a recording where the tab never hid, sends none, because Stepwise was either never in the picture or we cannot tell.
- Keep the logic in a pure helper with unit tests, the way `machine.ts` is: start; hide/show in the middle; came back for Stop; share ended while hidden; pause while hidden; tab capture; never hidden.

**R2. The upload contract.**
- `POST /videos/{id}/uploaded` accepts optional `self_spans: list[[start, end]]`.
- Validation:
  - sorted, non-overlapping;
  - `0 ≤ start < end`, and end ≤ `duration_s` + 0.5 when the duration is given;
  - at most 50 spans;
  - a bad value is a 422.
- **Migration 17:**
  - `alter table videos add column self_spans jsonb` (nullable), with a check that it is a JSON array;
  - **`grant update (self_spans) on videos to app_api`**, because video grants are column level (`02_rls.sql:81`);
  - a new case in `03_rls_tests.sql`: another workspace's api user cannot set `self_spans`, and the owner can;
  - never edit an applied migration.
- The router stores it with the same `coalesce` pattern as `duration_s`.
- Regenerate `backend/openapi.json` and the frontend types (`npm run gen:api`). `npm run gen:api:check` must pass.

**R3. Preprocess cuts the spans before everything else.**
- `stages._preprocess` reads `self_spans` with `raw_uri` and passes it through `Engines.preprocess` to `media.preprocess`.
- In `media.preprocess`, after `probe` and before `transcode`:
  1. **Pad** each span by `SELF_PAD_S = 0.2` on the side that touches kept footage, because a tab switch takes a frame or two to paint. Clamp the spans to `[0, duration]` and merge any that overlap.
  2. **Guard, pure and tested:** if the spans cover more than 50 % of the duration, or less than 3 s would remain, ignore them all and log one INFO line. The recording is then processed unchanged.
  3. **Cut** picture and sound together into a new raw (trim plus concat, or select/aselect). Everything after it (mezz, transcript, keyframes, segments, poster, `duration`) is then in the cut timeline, so nothing downstream changes.
- **The original stays untouched.** `videos.raw_uri` and the "original" player keep the full recording. Only this run's mezz is cut.
- Log the removed seconds (one INFO line, no PII).
- **Tests:**
  - pure tests for pad, merge, clamp and guard;
  - an ffmpeg test on a small generated clip (the repo has fixtures for this pattern): a 6 s clip with spans `[[0,2]]` gives a ~4 s mezz, and the transcript and keyframe times are in the cut timeline.

**R4. The analyst fallback** (old uploads, unmarked recordings).
- Change the analyst prompt near `prompts.py:191-194`. When the frames show the **Stepwise recorder page itself** (the recording timer, the Stop button, the Stepwise record screen):
  - if that is the whole segment, set `idle: true` and say so in `label`;
  - if it is only part of the segment, say in `label` and `reasoning` which part, and do not describe that part as the page that follows.
- Browser and OS chrome rules are otherwise unchanged.
- Check how `idle` segments are treated downstream (`packet.is_idle`, the editor, the timeline). In the final report, say whether an all-recorder segment ends up cut.
- **Known limit, state it in the report and don't try to solve it here:** a segment that mixes the recorder and real content (video 1's seg_01) is not split by this fallback.

**Acceptance for lane R:**
- Unit tests prove each R1 case, the R2 validation, the R3 guard and the cut.
- RLS tests pass with the new case.
- A manual check on the local stack:
  - record ~20 s sharing the **whole screen**: start on Stepwise, switch to another tab at about 5 s, come back at about 17 s and press Stop;
  - the uploaded video row has two spans;
  - the run's mezz is about 12 s and starts on the other tab;
  - the original player still plays the full ~20 s.
  - If the agent cannot drive screen sharing (the browser picker needs a person), say so plainly and leave these exact steps for the owner. Do not fake it.

## Checks (both lanes)
- **Backend:** `cd backend && uv run pyright app && uv run ruff check app ../evals && uv run pytest -q tests ../evals/tests`.
- **Frontend:** `cd frontend && npm run typecheck && npm run lint && npx vitest run && npm run layout`.
- **Migrations:** apply 17 with the repo's `migrate.py` on the local DB, then run `03_rls_tests.sql`.
- Stop the local dev worker and API before running backend tests. They share the database with the tests.

## Review follow-up (2026-11-25, coordinator)

- **R1 timing:** show/hide marks now read a media clock at the event (`machine.ts` `mediaClock`). The UI
  clock only moves once per recorder chunk while the tab is hidden, so the "came back" mark could be up
  to ~1 s early and cut real content.
- **T25** checks after `reset role`. As user a, workspace 2's row is invisible, so the old count could
  not fail. A mutation (cross-workspace write as admin) now fails it.
- **Metric judge:**
  - every yes must quote or describe what shows the thing; text vs visual rules;
  - frames 1280 px wide (toolbar labels were unreadable at 768);
  - names may be in another language than the screen.
- **`said_at`** tokenises any script. Video 2's narration is Hindi, and Latin-only tokens put every
  phrase at its sentence start.
- **`mean_miss`** replaces the median offset in the table. The median was 0 everywhere.
- **Open:** the evidence judge misses the pink Photoshop selection overlay (the first judge saw it but
  had false yeses). The owner's hand check of `check.md` decides; no further prompt tuning on these
  five videos, to avoid fitting them.
