---
name: zoom-and-cursor
description: Place zooms, click highlights, and blur boxes from index clicks and the vision subagent. Use when emphasizing a click, a control, or a region, or when hiding something on screen.
---

# Zoom and cursor

Clicks live in `/context/index.json` under `clicks`: `t`, `x`, `y` (0 to 1 on the source frame), `source` (`extension`, `desktop`, or `vision`), and `confidence`. A `vision` click is detected, not exact. Say that when you use one.

Before zooming a place the index does not already describe, ask the vision subagent one question about that one source range. Read `/context/notes.json` first; a saved note for the range is the answer.

`zoom.upsert` adds a zoom when `id` is omitted. Fields: `temp_id`, `src` as `[start, end]` in source seconds inside a clip, `x` and `y` at the click (not the frame center), `scale` from 1 to 4, `ease_s` from 0.1 to 1 (0.4 is the default). `zoom.delete` takes the zoom id. `zoom_unused` means that source range is in no clip, so the zoom never shows.

Click rings are `style.set` with `cursor.highlight` true or false. `cursor.smooth` is separate. Do not invent a click-ring op.

`blur.upsert` covers a secret (email, key, name) for a source range. `rect` is `{x, y, w, h}` on the source frame, each side inside 0 to 1, and `x + w` and `y + h` must stay at most 1. `strength` is 0.2 to 1. `blur_unused` means the range is in no clip.

`title.upsert` takes `at` (`start` or `end`), `text` (1 to 120 characters), and `dur` (0.5 to 6, default 2). One card per `at`.

After the zooms, blurs, or titles are in the draft, call `look` once with `sheet` true on their output times, then `focus` once on the result.
