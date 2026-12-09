---
name: voice-fit
description: Fit a narration line to its clip with speak_test before line.add or line.set. Use when writing, rewriting, or moving a spoken line.
---

# Voice fit

`list_voices` chooses a voice. Its `wps` is an estimate. `speak_test(text, voice_id)` returns the real `{dur}`. Voices are `coral`, `ash`, and `sage`. Each new wording is a paid synthesis, so test the final text only.

A line is `line.add` with `clip_id`, `offset`, `text`, and `temp_id`. `offset` is output seconds from the start of that clip, not a source time. `line.set` replaces the text of a line you already have. `line.move` changes clip and offset. `line.delete` removes one.

The line has to finish inside the clip. Clip output length is `(src end - src start) / speed`. Keep `offset + dur` short of that length so there is a breath before the next cut. If it does not fit, cut words or lower `clip.speed` (minimum 0.5). Do not leave a line hanging past the clip.

Commit with `apply_ops` only after `speak_test` fits. If the draft voice is still `original` or `none`, include `voice.set` with mode `ai` and the same `voice_id` in that batch.

Issues to treat as yours: `line_overrun` (the line runs past the clip and holds the last frame), `line_past_clip` (the line starts after the clip), `audio_pending` (export waits; do not rewrite the line), `audio_failed` (saving the line again retries the audio).
