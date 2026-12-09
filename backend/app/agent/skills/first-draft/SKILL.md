---
name: first-draft
description: Plan the first cut of a recording from /context/index.json. Use when the user asks for the first draft, or to cut pauses, filler, retakes, or slow parts.
---

# First draft

Read `/context/index.json` and `/edit/doc.json` before any edit. The seed already has one clip per active scene, original voice, and the recording's caption and style snapshot. Times on clips, zooms, and blurs are source seconds. `look` and `focus` take output seconds; use `map_time` to convert.

The user message lists cleanup flags: `pauses`, `filler`, `retakes`, `slow_parts`. A flag that is absent stays untouched.

Index fields that matter:

- `scenes`: `start`, `end`, `label`, `actions`, `headings`, `screen_text`
- `timeline`: one row per second, with `speaking`, `change`, `speech`, `utt`
- `utterances`: `id`, `start`, `end`, `text` of the recording's own words
- `clicks`: `t`, `x`, `y`, `source`, `confidence`

How to cut, only for flags that are on:

- Pauses are timeline seconds with `speaking` false and little `change`. `clip.trim` the quiet edges, or `clip.delete` a clip that is only a pause.
- Filler and retakes are in `utterances`. Find the span with `find_speech`, then `clip.trim` it out. `find_speech` matches the recording, not narration.
- Slow parts use `clip.speed` from 0.5 to 4. Leave speed at 1 unless that flag is on.

Call `get_draft` and send one `apply_ops` batch with that `rev`. New items use `temp_id` like `tmp_clip1`; the result's `created` list is the real id. A dry run's ids (`new:N`) are not reusable. On `stale_rev`, read the draft again and apply once more. On `invalid_op`, fix the op at `index`.

`check_draft` is advice. React to issues your write introduced. `clip_short` means the clip's output is under 0.3 s: extend it or delete it.

Add narration only when the intent asks for a voice. Read `/skills/voice-fit/SKILL.md` before `line.add`, and set `voice.set` to mode `ai` with a `voice_id` in the same batch.

Zooms, blurs, and titles follow `/skills/zoom-and-cursor/SKILL.md`. After they are in the draft, call `look` once on that output range with `sheet` true, then `focus` once on the result.
