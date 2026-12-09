---
name: captions
description: Turn captions on or off and set their style. Use when the user asks for captions, subtitles, or a caption style. Caption words come from the recording or from narration lines, not from a caption op.
---

# Captions

There is no caption item to write. `captions.set` changes `enabled`, `style` (`box`, `bold`, `minimal`), and `position` (`bottom`, `top`). Omit a field to leave it. Keep the style already on the draft unless the user asks for another.

Where the words come from:

- Voice mode `original`: captions are the recording's words that survive inside clips. Change them by cutting or restoring source with `clip.trim`, `clip.delete`, or `clip.add`. Do not invent wording.
- Voice mode `ai`: each narration line becomes one caption for its spoken duration. Change the words with `line.set` after `speak_test` (read `/skills/voice-fit/SKILL.md`).
- Voice mode `none`: captions show the line text without spoken audio. Same line ops.

`check_draft` does not score caption taste. If a caption is wrong, the cut or the line is wrong. After a caption change, `focus` once on the output time the user will read.
