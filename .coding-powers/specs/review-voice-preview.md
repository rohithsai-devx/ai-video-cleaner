# Spec: hear the chosen voice in review (one voice lane, AI / Original switch)

Status: agreed with the owner 2026-11-02 (problem 3 of the post-upload quality series).
Builds on `script-writer-context.md` (problem 1: AI voice narrates the whole video) and
`revise-loop-and-fix-with-ai.md` (problem 2: Fix with AI makes new versions; `fixing` status).
The player-icon bug found alongside this was fixed separately (commit 8e1afaf).

## Why

On run `96708ded` (AI voice) the review player played the speaker's own voice. Verified on the
live page: one `<video>` element plays `raw.webm` unmuted, there is no audio element, the "AI
voice" lane shows only text chips, and "Your voice · replaced by the AI voice" draws the original
waveform. The player badge says "Cleaned · AI voice", which is false.

Cause: no AI audio exists at review time. TTS runs only after approval, inside render
(`media.render` → `_speak` per block, stored at `runs/{run}/post/v{n}/voice/{block_id}.wav`).

## Goal (owner's words, condensed)

In review, the user sees the video with **one voice channel** and a **flag to flip between AI and
Original**; pressing play plays the picture with the selected voice. For an AI-voice run, what they
hear is what the rendered video will sound like.

## Non-goals

- A server-rendered preview video (exact but a full ffmpeg render per edit is too slow).
- Mixing both voices at once, or per-block voice choice.
- Changing the voice (Coral etc.) from the review screen.

## Anti-goals

- A badge or lane that claims "AI voice" while the original plays.
- Preview narration that differs from what render will produce (different clips, timing or plan).
- Paying for the same clip twice (once for preview, once for render).

## Design (decided)

### 1. Clips are generated when the proposal is saved, not at render

- After the agent stage saves a proposal (and after every new version: manual save, Fix with AI,
  spot choice), a new pipeline task **`voice`** generates the AI clip for every script block whose
  clip does not exist yet. It is enqueued through the outbox in the same transaction that saves
  the version (CLAUDE.md rule), on the existing `post-io` queue; task id
  `sha256(run_id:voice:v{version}:attempt)`.
- Only for AI-voice runs (`runs.voice = 'ai'`); original-voice runs have no clips.
- **Content-addressed clips:** key = `runs/{run_id}/voice/{sha256(voice_id + "\n" + text)}.wav`,
  plus a small sidecar JSON with the measured duration. A block whose text did not change between
  versions reuses its clip; an edited block gets a new one. Object first, then any row that points
  to it (GCS rule).
- **Render reuses them:** `media.render` looks up each block's clip by the same key and only calls
  TTS for a missing one. The old per-version `voice/{block_id}.wav` path goes away.
- The run stays `awaiting_review` while clips generate; no new run status. Per-block clip state is
  derived (exists or not) and exposed in the proposal view.

### 2. The preview follows the render plan

- `GET /runs/{id}/proposal` adds `preview`:
  - `voice: "ai" | "original"` (the run's voice),
  - `units`: the output of `plan_render` for the latest version (`narrated_units` for AI voice,
    `original_units` for original) — each with its picture pieces (source span, speed, hold) and
    its sound (`clip` + `block_id`, `source` span, or `silence`),
  - `clips: {block_id: {url, duration_s} | null}` (signed URLs; `null` = still generating).
- For AI voice, units use the **measured** clip durations when present and `est_dur` otherwise, so
  the preview timeline is the render timeline once clips exist.
- `plan_render` needs the mezzanine fps; it is stored in `runs.pre` already (`PreprocessResult.fps`).

### 3. One voice lane with an AI / Original switch

- The timeline's "AI voice" and "Your voice" lanes merge into one **Voice** lane with a switch
  **AI | Original** (shown only on AI-voice runs; original-voice runs show the lane with the
  original waveform and no switch).
  - **AI:** the lane draws each block's clip as a segment labelled with its text (waveform peaks
    of the clip when available, a flat bar while it is generating).
  - **Original:** the lane draws the original waveform (today's peaks), cut the same way as the
    picture.
- **Default:** AI on AI-voice runs (that is what will be rendered).
- The player badge says what is actually playing: "Cleaned · AI voice" or "Cleaned · Original voice".

### 4. Playback

- The `<video>` is **muted**; voice comes from one `<audio>` element controlled by the player.
- **AI:** the player walks `preview.units`: it plays each unit's picture pieces (seek + rate, and a
  held last frame for `freeze_s` by pausing the video for that time) while the unit's clip plays
  from 0 on the audio element; a `silence` unit plays no audio. Seeking maps output time → unit →
  offsets in both. Drift is corrected at each unit boundary (the render pins both to the unit
  length too).
- **Original:** the audio element plays the original audio (`audio.wav`, signed) seeked to the same
  source time as the video, following the existing cleaned-preview skip logic, so it behaves
  exactly as today but with the video muted.
- Flipping the switch while playing keeps the output position.
- **Clip not ready:** that unit plays silently and the lane shows "Preparing voice…" on it; the
  screen polls the proposal (or listens on the run's event channel for a `voice.ready` event) and
  picks clips up as they land.

### 5. Edits and Fix with AI

- Saving a version with changed block text enqueues `voice` for the changed blocks only; their
  lane segments show "Preparing voice…" until ready (a few seconds per block).
- During `fixing` (spec 2), the preview keeps playing the base version.

### 6. Decisions from the builder check (Claude's calls)

- **Time base:** the review timeline and issue cards stay in source time (it is an editor of the
  recording). The player walks `preview.units` in output time and maps the playhead back to source
  time per piece (a held frame maps to its piece's end). This replaces the cut-map skip logic for
  the cleaned preview, so the preview always plays render's plan.
- **Original on an AI-voice run** plays the *same* AI-plan picture with the original audio cut to
  the same source spans, so flipping keeps one output position and one length. On original-voice
  runs the player walks `original_units` (drops applied, as render does).
- **Unsaved draft edits:** `POST /runs/{id}/preview` takes the current draft and returns its units
  (dry-run `plan_render`, no save, no TTS). Blocks whose text changed play their old clip marked
  "Save to hear the new line" until saved; cuts and speed changes are heard immediately.
- **`voice` task failures** never fail the run: up to 3 tries with backoff, then the block shows
  "Voice failed · Retry" (re-enqueues that block). Render synthesizes any clip still missing. The
  task carries `stage="voice"` in its payload and `stages.handle` dispatches on it, so `post-io`
  no longer implies render.
- **Approve while clips generate:** render synthesizes only missing clips; a rare duplicate during
  the race is accepted. Auto-approved runs skip the `voice` task (render makes the clips).
- **Clip key** hashes the *resolved* provider voice (the run's `voice_id` or the configured
  default) with the text, so changing the default never reuses a clip in the old voice.
- **Original audio quality:** the preview uses the existing 16 kHz mono `audio.wav` (fine for
  speech review). Render's original-voice audio quality is out of scope here.
- **Build order:** spec 1, then spec 2, then this one; the `fixing` and Fix with AI hooks are
  built against spec 2's real code.

## Constraints

- Outbox, tenancy and GCS-before-row rules from CLAUDE.md; the `voice` task runs as `app_worker`.
- Speech calls go through the provider bundle (`synthesize`), so they are traced in `provider_calls`.
- `plan_render` stays the single source of the stitching plan for both preview and render.

## Acceptance

1. Worker: saving an AI-voice proposal enqueues `voice`; the task writes one clip per block keyed
   by content hash; a second version with one changed block creates exactly one new clip.
2. Render reuses existing clips (no TTS call when all exist; asserted on the fake speaker).
3. API: the proposal view returns `preview.units` equal to `plan_render` for that version and
   `clips` with `null` for missing ones.
4. Frontend unit: the Voice lane shows the switch only on AI-voice runs, defaults to AI, and the
   badge matches the switch.
5. e2e (mocked API): with AI selected, pressing play leaves the video muted and starts the audio
   element on the first unit's clip URL; flipping to Original switches the audio source to the
   original audio at the same position.
6. Live (owner): on an AI-voice run, review plays the AI narration over the cleaned picture; Original
   plays their own voice; no clip is synthesized again at render.
7. All existing suites, frontend check and e2e stay green.

## Left to the builder

- Waveform peaks for clips (compute in the `voice` task or draw a flat bar).
- Polling vs event for "clip ready".
- Exact lane and switch styling within the review screen's existing design system.
