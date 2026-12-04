# Cardboard MCP tool surface (CLI 1.8.1)

**Source:** the public MCP interface of Cardboard's bundled CLI (`cb mcp`, stdio).
**Method:** one `initialize` and one `tools/list`, with no tool calls. Nothing touched projects, the cloud or credits.
**What is recorded here:** tool names, parameters and annotations, which are the interface. The purposes are paraphrased; Cardboard's description text is not copied.
**Use:** a structure reference for our agent's tool design (`docs/design/stepwise-editor.md` §14), not something to copy.

- **Server:** `cardboard` 0.1.0, with 51 tools.
- **Server instructions:** one rule only. A tool still running after about 40 s returns a job id in place of its result, and `job_status` waits on that job. All other guidance lives in the tool descriptions and a `docs` tool.
- **Annotations:** every tool sets `readOnlyHint`. Tools that reach the network or other sites also set `openWorldHint`.
- **Legend:** in the tables, `*` marks a required parameter, RO means read-only and RW means read-write.

## Catalogue

### Account and projects

| Tool | Params | RO/RW | Does |
|---|---|---|---|
| `sign_in` | none | RW | Opens browser sign-in and returns the link at once. |
| `auth_status` | `wait` | RO | Reports whether the session is signed in and as whom; `wait` holds the call up to 30 s. |
| `list_projects` | `search, limit` | RO | Lists projects, most recently edited first, with their bundle paths. |
| `create_project` | `*name, workspace` | RW | Creates an empty project bundle. |

### Timeline: read, dry-run, write, lint, history

| Tool | Params | RO/RW | Does |
|---|---|---|---|
| `print_timeline` | `*project, from, lines, version` | RO | Returns the canonical `timeline.tsx` (header with aspect, duration, media table, diagnostics and `rev`, then the tree), paged by line. `version` reads a set-aside version without changing anything. |
| `check_timeline` | `*project, edits, rev, source, prefer` | RO | Dry run of `apply_timeline`: reports what would change and writes nothing. |
| `apply_timeline` | `*project, edits, rev, source, prefer` | RW | Applies exact `{oldText, newText}` replacements copied from `print_timeline`, against its `rev`. Edits made in the app since that `rev` are merged item by item, and an edit that does not match exactly is refused. |
| `verify_timeline` | `*project` | RO | Lint: overlaps, gaps, off-screen text, clips running past their source, missing media. |
| `timeline_history` | `*project` | RO | Lists saved revisions plus set-aside versions (a save refused because another app held the project, or offline work that came back after the project changed), with who made each and where. |
| `undo_timeline` | `*project, rev` | RW | Restores the previous revision or a given one. |

### Media in

| Tool | Params | RO/RW | Does |
|---|---|---|---|
| `list_media` | `*project, all` | RO | Lists media with its arrival state (uploading, preparing, ready), so the agent can decide whether to wait. |
| `add_media` | `*project, *paths` | RW, net | Imports files or links. Each is probed, given thumbnails, a waveform and a proxy, and copied into the bundle. |
| `download_media` | `*project, *url, audioOnly, maxHeight` | RW, net | Downloads a link (video sites or direct files) into the project. |
| `capture_web_page` | `*url, project, fullPage, selector, width, height, scale, theme, wait, fullMotion` | RW, net | Screenshots a page or one element in headless Chrome. |
| `search_footage` / `search_music` / `search_sfx` | `query` + filters | mixed | Stock search, ranked by fit. Music results include sections and quiet stretches. |

### Perception: how the model sees and hears

| Tool | Params | RO/RW | Does |
|---|---|---|---|
| `probe_media` | `*project, *media` | RO | Reports kind, duration, frame rate, codec and audio. |
| `grab_frame` | `*project, *media, at, width` | RO | Returns one source frame as an image. |
| `filmstrip` | `*project, *media, count, every, columns, tileWidth` | RO | Tiles evenly spaced frames into one image, each with its source time. |
| `waveform_image` | `*project, *media, width, height` | RO | Draws the audio as an image. |
| `waveform_levels` | `*project, *media, points` | RO | Returns peak and RMS levels (0–1), for finding silence, beats or the loudest moment. |
| `detect_silence` | `*project, *media, thresholdDb, minDuration` | RO | Finds silent stretches, in source seconds, offline. |
| `detect_scenes` | `*project, *media, threshold` | RO | Finds shot changes, in source seconds, offline. |
| `measure_loudness` | `*project, *media` | RO | Reports LUFS, loudness range and true peak. |
| `transcribe_media` | `*project, *media, format, language, force, timeline, from, to` | RW | Transcribes with word timings, cached in the bundle. It is the only transcription path. |
| `search_transcript` | `*project, *phrase` | RO | Finds a phrase across transcripts and returns **source times and timeline times** through the clips that play them. |
| `look` | `*project, at, range, every, format, width, sheet, stats, reference, compare` | RO | Returns **composited output frames** as the editor shows them, at a time or across a range, optionally as a sheet with stats, or compared with a reference image. |

### Audio and voice

| Tool | Params | RO/RW | Does |
|---|---|---|---|
| `process_audio` | `*project, *media, *workflow, deecho, from, to` | RW | Cleans the voice or splits music from speech. Creates two new assets and places neither. |
| `generate_voice` | `*project, *text, voice, speed, stability, style, language, targetDuration, start, track, name` | RW | Narrates TTS (ElevenLabs) with **`targetDuration`**. Places a pending item that is filled later, and stores the word timings as the media's transcript. |
| `list_voices` / `search_voices` / `clone_voice` | | RO/RW | Lists account voices, searches the library, clones a voice. |
| `generate_music` / `generate_sfx` | prompt, duration, sections | RW | Generated music or sound effects, placed as pending items. |

### Captions and generation

| Tool | Params | RO/RW | Does |
|---|---|---|---|
| `caption_from_transcript` | `*project, wordsPerCaption, preset, language, trackName, apply` | RW | Builds a caption track from transcripts as editable items with word timings. `apply` places it; without it, it only previews. |
| `generate_video` / `generate_image` / `generation_status` | | RW | Hosted generation. A pending clip is placed first, then filled, and `generation_status` polls, waits or cancels. |
| `matte_media` | | RW | Cuts the subject out of the background (GPU, costs credits). |

### App control: what the user sees

| Tool | Params | RO/RW | Does |
|---|---|---|---|
| `app_context` | `project` | RO | Reports what the app shows: project, **playhead, selection**, zoom, export state, tabs. |
| `screenshot` | `project` | RO | Captures the app window as an image. |
| `open_in_app`, `seek`, `play`, `pause` | | RW | Drive the running app. |

### Output and jobs

| Tool | Params | RO/RW | Does |
|---|---|---|---|
| `preview` | `*project, out, fast, phone` | RW | Renders a fast 720p (or 480p) MP4 of the current timeline locally. **Reuses segments no edit has touched** since the last preview. Meant for sharing in chat. |
| `export_video` | `*project, *out, resolution, frameRate, format, quality` | RW | Full export. Returns a job at once. |
| `job_status` / `cancel_job` | `*job_id` | RO/RW | Waits on or stops any long-running tool. |
| `docs` | `topic` | RO | Documentation on demand per command or technique (progressive disclosure). |

## Patterns worth taking

1. **Read, dry-run, write, lint on one canonical document with a rev.** The cycle is `print_timeline` → `check_timeline` → `apply_timeline(rev)` → `verify_timeline`. We already plan `get_draft`, `apply_ops(base_rev)` and `check_draft`. What we lack is a **dry run**, so I suggest adding `apply_ops(..., dry_run=true)` that returns the diff without writing.
2. **Concurrent edits merge item by item instead of failing on a stale rev.** `apply_timeline` merges app edits made since the given `rev`, per item. Our §9 returns `409 stale_rev` on any change. Since the user and the agent edit the same draft during a turn, a per-item rebase would avoid needless agent retries: reject only when the same item changed. This needs a design decision.
3. **One job protocol for anything slow.** Past a time limit, any tool returns a `job_id`, and `job_status` / `cancel_job` handle the rest. That covers `speak_test`, `render_still`, a preview render and vision calls without separate polling designs.
4. **Pending placeholders.** Generated audio is placed first and filled when ready, so the timeline stays editable while work runs. This matches our line audio status (`pending` → `ready`) and voice jobs.
5. **`targetDuration` on TTS.** The voice is fitted to a slot at synthesis time. Our `speak_test` measures and the agent rewrites; a target duration (or speed) parameter would remove a round trip.
6. **Perception as cheap, offline, composable tools.**
   - `filmstrip` puts many timestamped frames in one image, which costs one VLM call instead of N.
   - `look` returns rendered output frames, compared against a reference.
   - `waveform_levels`, `detect_silence` and `detect_scenes` run offline.

   Our context index precomputes most of these. The gaps:
   - a **filmstrip** for the vision subagent;
   - a **range** version of `render_still` (it should look like `look`, with `range`, `every` and `sheet`).
7. **`search_transcript` maps source time to timeline time** through the clips. Our agent needs the same mapping whenever it talks about the output, for example "the line at 0:42 of the video". This belongs in code, not prompts.
8. **The user's context as a tool.** `app_context` returns the playhead and selection. For us that is chat metadata: send `{playhead, selection}` with each user message so "cut this" resolves without asking.
9. **Annotations on every tool** (`readOnlyHint`, `openWorldHint`). These are useful for our mechanical limits (read-only tools can run in parallel from the interpreter) and for the chat labels.
10. **Guidance in descriptions plus a `docs` tool**, not a large system prompt. This matches our Deep Agents skills (progressive disclosure).
11. **Captions are built from the transcript as editable items with word timings**, with preview vs apply. That matches our `captions` skill, plus a dry run.

## Not relevant to Stepwise v1

Stock search, music and sound-effect generation, video and image generation, mattes, web capture, voice cloning, account tools, and driving app playback.
