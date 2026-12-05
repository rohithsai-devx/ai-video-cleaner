# Stepwise editor: design

Date: 2026-12-04. Status: draft for owner approval. This is the only design document in the repo; code and `backend/migrations/` are the source of truth for everything it does not cover.

## 1. Intent

Stepwise turns a messy screen recording into a clean, narrated walkthrough. Today the product is a stage-driven pipeline: a LangGraph orchestrator routes between fixed nodes, hard code checks force redos, and the user reviews a proposal and clicks "Fix with AI". The owner's judgement: the UI is not friendly, its components are buggy, and the agent is over-controlled by code (too many moving parts, too sensitive, hard to observe and debug).

The new product, modeled on Cardboard's editor (see `docs/research/cardboard-*.md`):

- The user records. The app disassembles the recording into a time-indexed context, and **one agent** writes a first draft.
- The editor opens on that draft: preview, timeline, left panels (Script, Media, Voice, Captions, Style), and a **chat column**. Chat is the main way to change the edit.
- **Save** commits the edit (data only, never video) as a version in a tree. Versions can be opened, restored and branched.
- **Export / Share** render a version from the original recording.
- The agent is an autonomous tool loop (Deep Agents) that decides its next step from context, with code mode (an interpreter that scripts tools). Code enforces only mechanical, global limits.

## 2. Goals, non-goals, anti-goals

Goals
- Draft-first editor with chat, versions, and the five panels, each a complete slice (UI + API + DB + consumer).
- One agent for first draft and chat, observable through a readable per-chat event log.
- Preview and export look the same, because both read one edit document and share one effect model.
- Swapping the LLM or VLM provider stays a factory change.

Non-goals (v1)
- Multi-user concurrent editing of one draft (one draft per video; the schema leaves room).
- Agent `ask_user` question cards (the agent asks in plain chat and ends its turn).
- A Chrome extension or desktop recorder for click capture (the data model accepts them later).
- Voice cloning, music, generated footage, transitions, Cardboard's other panels.
- Migrating existing runs or proposals (all data is local and is deleted).

Anti-goals (a failure even if it "works")
- Anything fake in the shipped UI: a control with no real backend effect, or a preview that differs from the export.
- Rebuilding a stage graph or hard gates in another shape (redo budgets, accept thresholds, rule lists that override the agent).
- Agent internals (scene analysis, check results) stored inside user versions.
- Copying Cardboard's code, CSS or assets. We copy structure and interaction patterns only.

## 3. Constraints (unchanged repo rules)

- Tenancy: every request is one transaction with `set_config('app.user_id', …, true)`; workers set `app.workspace_id`. No session `SET`, no owner/superuser connection, no `BYPASSRLS`.
- Every new table: `workspace_id` with a composite FK to its parent, `ENABLE` + `FORCE` RLS, per-role policies and grants, new cases in `03_rls_tests.sql`. CI guard enforces it.
- Queue enqueues are `outbox` rows written in the same transaction as the state change. Task ids are `sha256(<entity_id>:<stage>:<attempt>)`.
- GCS: write the object first, then commit the row that points to it.
- Backend layout: one package per domain with `router.py` + `schemas.py`, plus `shared/`, `contracts/`, `pipeline/`; `backend/scripts/check_layout.py` enforces it. Frontend layout is enforced by `frontend/scripts/check-layout.mjs`.
- Status changes are compare-and-set updates (`where id = $id and <version/status> = $expected`); 0 rows means another writer won.
- Providers are reached through the factory in `backend/app/providers/` (today: OpenAI for chat, STT and TTS; ElevenLabs for STT/TTS; a Modal-hosted Gemma endpoint for vision). New model needs go through the factory, never a direct client in domain code.

## 4. Decisions made with the owner

| # | Decision |
|---|---|
| D1 | Cardboard-style editor shell: icon rail + left panel, preview over timeline, chat column on the right. Draft-first: the editor opens on the agent's draft. |
| D2 | Versions are a git-like tree. Save = commit of the edit config (no render). Restore and branch exist. Renders happen only on Export/Share, from the original recording. |
| D3 | Panels: Script, Media, Voice, Captions, Style. Style holds effects: auto-zoom, cursor highlight/smoothing, background and padding, intro/outro title cards. Nothing fake. |
| D4 | Effects are data in the edit document, changed through the same ops as everything else; the agent can apply them from chat. |
| D5 | One agent (no separate drafter). The first draft is turn 0 of the same loop. |
| D6 | The disassembler (STT, frames, segments, VLM scene pass) stays as plain code before the agent, run up front, producing a parseable, per-second context index. |
| D7 | The core loop uses LangChain **Deep Agents** (`create_deep_agent`) with the QuickJS interpreter and programmatic tool calling (code mode). The current LangGraph stage graph is deleted. |
| D8 | Vision inside the loop is a **subagent**. |
| D9 | No `ask_user` tool. |
| D10 | Chat API modeled on Cardboard's turn phases and typed, append-only event log; steer; mentions resolved to text. |
| D11 | Pre-record choices become a per-(workspace, user) preferences row. |
| D12 | Model access stays behind the provider factory: OpenAI for the agent LLM, the Modal VLM for vision. Swapping is a factory change. |
| D13 | Click capture follows the recorder's existing tab / full-screen choice. |
| D14 | Build order: (1) remove old code, (2) the full frontend against typed API contracts, (3) build and wire the CRUD APIs, (4) the agent loop. |
| D15 | Existing data is local and is deleted. |

## 5. Architecture

```
record (browser: tab or full screen)
  → upload (GCS) → POST /videos/{id}/uploaded
  → [preprocess job]  disassembler: transcode, STT words, 1 fps frames + diff, segments,
                      VLM scene pass, click detection  → ContextIndex (GCS JSON + frames)
  → [agent job]       turn 0 on the chat: agent drafts → draft rev 1 → saved as version v1 (author: agent)
  → editor            GET draft + PlaybackPlan → browser preview
       chat message → [agent job] turn N → apply_ops on the draft → events over SSE
       panel edit   → PATCH draft ops
       line text / voice change → [voice job] per changed line (content-addressed cache)
       save → version; checkout → open/branch/restore
  → export/share      → [render job] version + preset → ffmpeg from the original recording
```

Queues (outbox `queue` values): `preprocess`, `agent`, `voice`, `render`. The Step 3 worker uses bounded preprocessing and render slots and reserves a consumer for narration. Multiple worker processes can claim distinct deliveries from the same outbox. Step 4 serializes agent turns per video (see §11).

## 6. Data model

All tables below follow §3 (workspace_id + composite FK + RLS + tests). Existing tables kept: `users`, `workspaces`, `workspace_members`, `user_credentials`, `videos`, `shares`, `provider_calls`, `outbox`. Removed: `runs`, `run_transitions`, `proposals`, `review_edits`, `glossary_terms` and the run-only columns/types/functions (`videos.current_run_id`, run statuses, fix queue additions, run summary/intent columns, spots fix columns).

`videos` changes
- `status`: `uploading → uploaded → processing → drafting → ready | failed`. `ready` means a draft and v1 exist. `output_uri` moves to renders (drop the `ready ⇒ output_uri` check).
- add `intent text null` (what this video is for, from the pre-record screen) and `settings jsonb not null` (snapshot of the preferences used for this recording, §13).
- add `context_uri text null` (the context index, §8) and `capture_surface text null` (`browser|window|monitor`, from `displaySurface`).
- `self_spans` stays (recorder cuts its own tab).

New tables (columns beyond `id`, `workspace_id`, `created_at`):

| Table | Columns | Notes |
|---|---|---|
| `user_preferences` | `user_id`, `prefs jsonb`, `updated_at`; PK `(workspace_id, user_id)`; FK to `workspace_members` | User reads/writes only their own row; workers read by workspace. |
| `edit_versions` | `video_id`, `parent_id null`, `n int`, `name`, `author ('agent'|'user')`, `created_by null`, `doc jsonb`, `doc_sha` | Immutable (no UPDATE grant). `unique (video_id, n)`. `n` is the display number (v1, v2, …), assigned as max+1 per video. |
| `edit_drafts` | `video_id` (unique), `base_version_id`, `rev int`, `doc jsonb`, `dirty bool`, `updated_at` | One per video. Every write is CAS on `rev`. |
| `edit_draft_revs` | `video_id`, `rev`, `doc jsonb`, `by ('agent'|'user')`, `turn_id null` | Undo/redo snapshots (memento). Keep the last 100 per video. |
| `chats` | `video_id`, `title`, `created_by` | v1 UI shows one chat per video; the API allows more. |
| `agent_turns` | `chat_id`, `video_id`, `status ('queued'|'running'|'complete'|'stopped'|'failed')`, `phase`, `kind ('draft'|'chat')`, `base_rev`, `result_rev null`, `stop_requested bool`, `cost_usd`, `started_at`, `finished_at` | Partial unique index: one `queued|running` turn per video. |
| `chat_events` | `chat_id`, `turn_id null`, `seq bigint`, `type`, `data jsonb` | Append-only. `unique (chat_id, seq)`. Only saved event types (§10). |
| `voice_clips` | `key` (sha of text, voice_id, tts model), `status ('pending'|'ready'|'failed')`, `uri`, `dur`, `error` | Content-addressed cache; `unique (workspace_id, key)`. |
| `renders` | `video_id`, `version_id`, `preset`, `status`, `pct`, `uri null`, `error` | `unique (version_id, preset)` = cache. |
| `input_events` | `video_id`, `t`, `kind ('click'|'scroll'|'key')`, `x`, `y`, `button null`, `source ('extension'|'desktop'|'vision')`, `confidence` | x, y normalized 0..1. |

`shares` gains `version_id` (the rendered version it points to); `app.resolve_share` resolves through `renders` for that version's `mp4_1080` preset. Share `kind` `raw` stays (raw recording).

Migrations: see §16 (reset).

## 7. The edit document (EditDoc)

One JSON document per draft/version, validated by a Pydantic model in `backend/app/contracts/` and mirrored as TS types through the generated OpenAPI schema. All times are **source seconds** on the processed recording: the mezzanine produced by preprocess after the recorder's own tab (`self_spans`) is cut out. "Original recording" in this document means that mezzanine; exports render from it, as `media.render` does today. The `raw` share kind still serves the untouched upload. Source-second times keep effects and lines attached to their moment when clips move.

```jsonc
{
  "schema": 1,
  "clips": [                    // ordered: the output timeline is this list played in order
    { "id": "c1", "src": [10.0, 15.0], "speed": 1.0, "freeze_s": 0.0, "label": "New tab" }
  ],
  "lines": [                    // narration; anchored to a clip
    { "id": "l1", "clip_id": "c1", "offset": 0.4, "text": "Here's how to set up your workspace." }
  ],
  "voice":    { "mode": "ai|original|none", "voice_id": "coral|ash|sage" },
  "captions": { "enabled": true, "style": "box|bold|minimal", "position": "bottom|top" },
  "audio":    { "source_gain_db": 0.0, "narration_gain_db": -3.0, "normalize": true },
  "effects": {
    "zooms":       [{ "id": "z1", "src": [41.2, 44.8], "x": 0.83, "y": 0.14, "scale": 2.5, "ease_s": 0.4 }],
    "blurs":       [{ "id": "b1", "src": [12.0, 14.0], "rect": { "x": 0.6, "y": 0.05, "w": 0.3, "h": 0.06 }, "strength": 0.6 }],
    "crop":        { "x": 0.0, "y": 0.08, "w": 1.0, "h": 0.92 },   // or null: the whole frame
    "cursor":      { "highlight": true, "smooth": true },
    "background":  { "enabled": false, "fill": "#1b1e24", "padding": 0.06, "radius": 12 },
    "title_cards": [{ "id": "t1", "at": "start|end", "text": "Workspace setup", "dur": 2.0 }]
  }
}
```

Rules
- The schema is closed (revision pass, from the Cardboard research's [OBS] finding that loose apply silently keeps typos and out-of-range values): every model is `extra="forbid"`, every choice is a closed enum, every number has bounds. Bounds: `speed` 0.5–4, `freeze_s` 0–5, zoom `scale` 1–4, `ease_s` 0.1–1.0, `x, y` 0–1, rects inside the frame (`x + w ≤ 1`, `y + h ≤ 1`, `w, h ≥ 0.01`; crop `w, h ≥ 0.2`), blur `strength` 0.2–1, gains −20…+10 dB, title `dur` 0.5–6 and text 1–120 chars, clip `label` ≤ 80, line text ≤ 500, `voice_id` ∈ the voice catalog, at most 500 clips, 1000 lines, 200 zooms, 100 blurs, 2 title cards. Anything else is a `422`.
- `effects.blurs[]` are redaction boxes on the **source** frame for a source range, so they stay on the content through cuts, zoom and crop. A blur that spans a cut shows once per unit it overlaps.
- `effects.crop` is the visible part of the source frame for the whole video (e.g. hide a browser tab bar). The output takes the crop's aspect; zooms stay in source coordinates and are composed inside the crop (`effects.py` `view_rect`).
- `audio.source_gain_db` / `narration_gain_db` set levels; `normalize` brings the source and each AI narration line toward the effect model's loudness target (−14 LUFS), with correction bounded by `max_gain_db`. Voice synthesis measures each new clip once with the existing async FFmpeg probe and stores its nullable LUFS; unmeasured legacy clips use a neutral correction. The PlaybackPlan carries source/user linear gains plus each line's correction, so preview and export apply exactly the same gains without export-only `loudnorm`.
- `zooms[].ease_s` lets the agent choose a snappy or slow zoom; the curve itself (smoothstep) stays code.
- `voice.mode = original` keeps source audio for kept clips and ignores line audio; `none` = silent narration track (source audio muted); `ai` = line audio over the picture, source audio muted.
- Narration longer than its clip (owner decision): the output holds the clip's last frame until the line finishes. This is the one timing rule in code; the hold is shown on the timeline ("held 1.2s") and reported by `check_draft`, so the agent or the user can reword or trim instead. Hold length uses real audio duration when ready, the words ÷ the voice's measured words-per-second (`GET /voices` `wps`, measured once from each voice's sample by `scripts/make_voice_samples.py` and stored in `shared/voices.json`) while pending, so the PlaybackPlan can shift when audio lands (preview refetches on `audio.ready`). Explicit `freeze_s` on a clip is separate and set by `clip.speed` (`{ "op": "clip.speed", "clip_id", "speed", "freeze_s" }`).
- Line audio is derived, never stored in the doc: the API joins `voice_clips` by key and returns `audio: { status, dur, url }` per line in read responses. Its stored LUFS is internal to plan construction; draft reads never synthesize audio or run FFmpeg.
- Captions (builder check, my call): `ai` → line texts, timed by line audio (estimated as words ÷ voice words-per-second while audio is pending); `original` → the source words spoken under kept clips (what was actually said), grouped at utterance boundaries; `none` → line texts timed by offset and estimated reading time (words ÷ 2.5 per second), ending no later than the next line or the clip end. Burned into exports; `.srt` available as a preset.
- `cursor.highlight` draws a ring at each `input_events` click inside kept clips. `cursor.smooth` needs cursor positions we do not capture; it is shown disabled with "needs click capture" until a capture source provides positions. (Builder: see §17.)

Planned, not in v1 (field names reserved; do not add them without the full slice: schema, ops, plan, preview, panel, mock, tests):
- `clips[].transition_in: { type: "cut"|"fade"|"dip", dur: 0.1–1.0 }`
- `effects.callouts[]: { id, src, text, x, y, style }` (short labels at a moment)
- `captions.max_words: 1–12`
- `transcript_fixes[]: { src, text }` with op `transcript.fix` (fix a misheard word in `original` captions)
- `lines[].speed` (narration rate per line)
- `zooms[].path` (pan inside a zoom)

## 8. Context index (the disassembler's output)

Built once per video by the `preprocess` job; stored as `gs://…/context/{video_id}/index.json` plus frame JPEGs; never stored in a version. The array index of `timeline` is the second.

```jsonc
{
  "video": { "duration": 130.4, "fps": 30, "w": 1920, "h": 1080, "surface": "browser" },
  "timeline": [ { "t": 41, "ts": "00:41", "frame": "f0041", "change": 0.37, "scene": "s4",
                  "speaking": true, "speech": "open members and", "utt": "u9", "clicks": [0] } ],
  "frames":     { "f0041": { "t": 41.0, "path": "/context/frames/f0041.jpg" } },
  "utterances": [ { "id": "u9", "start": 40.2, "end": 44.8, "text": "Next, open Members and invite teammates by email." } ],
  "words":      [ { "w": "Members", "start": 41.3, "end": 41.8 } ],
  "scenes":     { "s4": { "start": 38, "end": 52, "label": "Members settings page",
                          "actions": ["clicks Members", "clicks Invite"], "headings": ["Members"],
                          "screen_text": ["Invite"] } },
  "clicks":     [ { "t": 41.6, "x": 0.83, "y": 0.14, "kind": "click", "source": "vision", "confidence": 0.7 } ],
  "notes":      { "40-45": "The invite dialog opens at 43.1." }
}
```

How each part is made (reuse existing code):
- `words`: existing STT through the provider factory (`Word` with start/end).
- `utterances`: words grouped at sentence punctuation or pauses ≥ 0.6 s.
- `timeline[t].speech`: words overlapping second `t`; `speaking` = any word overlaps; `utt` = utterance overlapping the most of that second.
- `frames` + `change`: existing ffmpeg sampling and gray-frame diff (`pipeline/media.py`), at 1 fps.
- `scenes`: existing `segment.py` boundaries plus today's VLM scene description (`vlm_context` logic, moved out of the graph into the preprocess job), one VLM call per active segment.
- `clicks`: `input_events` for the video (v1 source is `vision`, §12).
- `notes`: written later by the vision subagent (cached answers keyed by source range). Stored separately in GCS as `notes.json` and merged on read, so the index file itself stays immutable.

## 9. Ops (the only way to change a draft)

`PATCH /videos/{id}/draft` and the agent's `apply_ops` tool both call one service: validate every op, apply all or none, write a new `rev`, snapshot to `edit_draft_revs`, enqueue voice jobs for changed lines. They differ only in how a stale `base_rev` is handled (§11).

```jsonc
{ "op": "clip.trim",    "clip_id": "c1", "start": 18.0, "end": null }
{ "op": "clip.split",   "clip_id": "c3", "at": 60.5 }            // new clip id returned
{ "op": "clip.delete",  "clip_id": "c5" }                         // its lines are deleted too
{ "op": "clip.move",    "clip_id": "c4", "index": 1 }
{ "op": "clip.add",     "src": [70.0, 80.0], "index": 3 }         // re-include source the draft had cut
{ "op": "clip.speed",   "clip_id": "c2", "speed": 1.5, "freeze_s": 0.0 }
{ "op": "clip.rename",  "clip_id": "c2", "label": "Open settings" }   // "" clears it
{ "op": "line.set",     "line_id": "l3", "text": "…" }
{ "op": "line.add",     "clip_id": "c2", "offset": 1.0, "text": "…" }
{ "op": "line.move",    "line_id": "l3", "clip_id": "c2", "offset": 0.0 }
{ "op": "line.delete",  "line_id": "l4" }
{ "op": "voice.set",    "mode": "ai", "voice_id": "coral" }
{ "op": "captions.set", "enabled": true, "style": "bold" }
{ "op": "audio.set",    "narration_gain_db": -3, "normalize": true }  // omitted fields keep their value
{ "op": "zoom.upsert",  "id": "z1", "src": [41.2, 44.8], "x": 0.83, "y": 0.14, "scale": 2.5, "ease_s": 0.4 }
{ "op": "zoom.delete",  "id": "z1" }
{ "op": "blur.upsert",  "temp_id": "tmp_b", "src": [12.0, 14.0], "rect": { "x": 0.6, "y": 0.05, "w": 0.3, "h": 0.06 }, "strength": 0.6 }
{ "op": "blur.delete",  "id": "b1" }
{ "op": "crop.set",     "rect": { "x": 0, "y": 0.08, "w": 1, "h": 0.92 } }   // rect: null removes the crop
{ "op": "style.set",    "cursor": { "highlight": true }, "background": { "enabled": true, "padding": 0.05 } }
{ "op": "title.upsert", "id": "t1", "at": "start", "text": "…", "dur": 2.0 }
{ "op": "title.delete", "id": "t1" }
```

Mechanical validation only: the per-field bounds of §7 (Pydantic, unknown keys refused), plus whole-doc checks in the service: spans inside `[0, duration]`; clips do not overlap in source; zooms do not overlap; ids exist. A rejected batch returns `422 { code: "invalid_op", index, message }` naming the op and field; nothing is applied.

New items: ids are server-assigned. An add-op (`clip.add`, `clip.split` for its new right half, `line.add`, and `zoom|blur|title.upsert` without `id`) may name its item with `temp_id` (`tmp_…`); later ops in the same batch may use that name wherever an id goes. The result maps every new item: `created: [{ temp_id, id }]` (`temp_id` is `"op:<index>"` when the op gave none).

Write result (PATCH and `apply_ops`): `{ rev, dry_run, doc, playback, changed: [id], created, issues: { introduced: Issue[], existing: Issue[] } }`. `introduced` are issues this batch caused (compared by rule and ids), so a writer reacts only to what it just broke; `existing` were already there.

Dry run (`dry_run: true` on PATCH and on `apply_ops`): validate and apply in memory, return the would-be result, write nothing, leave `rev` unchanged. New items get placeholder ids (`"new:0"`, `"new:1"`, …) that are never persisted, so nobody mistakes them for the ids a real apply will assign (Cardboard [OBS]: its dry-run ids differed from the real ones).

Issues: one shape everywhere (`DraftView.issues`, write results, `check_draft`), computed by code from the whole doc and its plan, advisory only (never a gate):
```jsonc
{ "rule": "line_overrun", "severity": "error|warning|info", "message": "Line 3 runs 1.2 s past clip 2: shorten it, or extend the clip",
  "ids": ["l3", "c2"], "src": [50.0, 52.4], "out": [31.0, 33.4], "fix": [{ "op": "clip.trim", "clip_id": "c2", "end": 52.4 }] }
```
Rules (mechanical facts only): `line_overrun` (narration past its clip end, so the clip holds), `line_past_clip` (line starts after its clip ends), `audio_pending`, `audio_failed`, `zoom_unused` / `blur_unused` (source range in no clip), `clip_short` (< 0.3 s output). `message` names the fix in words; `fix`, when code knows a safe one, is ops in this API's own vocabulary that resolve it as one PATCH (the UI offers it as one click; the agent may use it or do something better).

## 10. HTTP API

Conventions: JSON; every non-2xx body from every route is `{ code, message, … }` with a typed `code` (`contracts/errors.py` `ErrorCode`: `invalid_request` (with `fields: [{loc, message}]`), `unauthorized`, `forbidden`, `not_found`, `method_not_allowed`, `not_implemented`, `internal`, `unavailable`, `email_taken`, `invalid_credentials`, `no_workspace`, `upload_missing`, `wrong_status`, `too_long`, `invalid_cursor`, `cleaned_not_available`, `raw_not_available`, `stale_rev`, `invalid_op`, `unsaved_changes`, `turn_running`, `not_cancellable`), including FastAPI's own validation and routing errors and the web app's proxy; the OpenAPI spec gives every operation a `default` `ApiError` response so clients type failures; `202` for queued work; FastAPI schemas live in each domain's `schemas.py` and the frontend uses generated types (`npm run gen:api`). Workspace comes from the authenticated user's membership as today.

Auth, videos (kept, adjusted)
```
POST /auth/signup | /auth/signin, GET /me                         (unchanged)
POST /videos                      { title?, intent?, settings: Preferences, capture_surface? } → 201 { video_id, upload_url }
POST /videos/{id}/uploaded        { self_spans? }      → 202  (enqueues preprocess)
GET  /videos                      → [VideoListItem { id, title, status, duration_s, poster_url, updated_at, head_version_n }]
GET  /videos/{id}                 → Video { …, status, intent, settings, error? }
PATCH /videos/{id}                { title }            → Video
DELETE /videos/{id}               → 204
```

Preferences
```
GET /workspaces/{wid}/preferences → Preferences (defaults when no row)
PUT /workspaces/{wid}/preferences   Preferences → Preferences
Preferences = { voice: { mode, voice_id }, cleanup: { pauses, filler, retakes, slow_parts },
                captions: { enabled, style }, style: { zoom, cursor_highlight, background } }
GET /voices → { default_voice_id, voices: [{ id, label, hint, sample_url, wps }] }   (kept; wps measured, §7)
```

Draft
```
GET   /videos/{id}/draft            → DraftView { rev, base_version_id, dirty, can_undo, can_redo, doc: EditDocView,
                                                  playback: PlaybackPlan, media: MediaView, issues: Issue[] }
PATCH /videos/{id}/draft            { base_rev, ops: Op[1..200], dry_run?: false } → WriteResult (§9)
                                    | 409 StaleRev | 422 { code: "invalid_op", index, message }
POST  /videos/{id}/draft/undo       { base_rev } → DraftView | 409 StaleRev
POST  /videos/{id}/draft/redo       { base_rev } → DraftView | 409 StaleRev
POST  /videos/{id}/draft/checkout   { version_id, discard: bool } → DraftView | 409 { code: "unsaved_changes" }

StaleRev     = { code: "stale_rev", message, rev, conflicts: [{ id, fields? }], draft: DraftView }
EditDocView  = EditDoc with lines[].audio = { status, dur, url? }
PlaybackPlan = { mezz_url, duration, units: [{ clip_id, src, speed, freeze_s, hold_s, out_start, out_end }],
                 lines: [{ line_id, out_start, audio_url?, dur? }], captions: [{ out_start, out_end, text }],
                 audio: { source_gain, narration_gain },
                 effects: { zooms: [{ id, out_start, out_end, x, y, scale, ease_s }],
                            blurs: [{ id, out_start, out_end, rect, strength }], crop, cursor, background,
                            title_cards, clicks: [{ out_t, x, y, source }], model: EffectModel } }
MediaView    = { source: { duration, w, h, poster_url, loudness_lufs }, voice: { lines_ready, lines_pending, lines_failed } }
```
`StaleRev` carries the current draft, so the client never needs a second round trip, and `conflicts`: the items this write touches that a newer write changed since `base_rev` (an item id, or a doc-level resource: `clip_order`, `voice`, `captions`, `audio`, `crop`, `cursor`, `background`). Empty `conflicts` means the write can be re-sent unchanged on `rev`. Undo, redo and save answer the same shape with `conflicts: []`.
`PlaybackPlan` is computed server-side from the doc (extend `runs/timeline.py`'s unit builder, moved to a new domain), so preview and render share one timing function.

Versions
```
GET  /videos/{id}/versions   → [{ id, n, parent_id, name, author, created_at, summary }]
GET  /versions/{vid}         → { id, n, parent_id, name, author, created_at, doc: EditDocView, playback: PlaybackPlan }
POST /videos/{id}/versions   { base_rev, name } → 201 { id, n }
```
- Save: commits the draft (parent = draft's `base_version_id`), sets `base_version_id` to the new version, `dirty = false`.
- Open (read-only view): `GET /versions/{vid}`; nothing changes.
- Restore: `checkout` that version, then save; parent is the restored version (the tree records where it came from).
- Branch: `checkout` an old version and edit; the next save's parent is that version.
- `summary` is computed by diffing the version's doc against its parent's (clips removed, length change, lines edited, voice/captions/effects changed).

Chat and turns
```
POST /videos/{id}/chats                     → { chat_id }
GET  /videos/{id}/chats                     → [{ chat_id, title, created_at }]
POST /chats/{cid}/messages   { text, mentions: Mention[], view?: ChatView, steer: false } → 202 { turn_id, seq }
                             409 { code: "turn_running", turn_id } when a turn runs and steer is false
GET  /chats/{cid}/events?after=<seq>        → [ChatEvent]   (saved events)
GET  /chats/{cid}/stream                    SSE of ChatEvent (saved + live); Last-Event-ID = seq resumes
POST /turns/{tid}/stop                      → 202
Mention   = { kind: "clip"|"line"|"zoom"|"title"|"blur", id } | { kind: "range", src: [a, b] }
ChatView  = { playhead_out_t, selection?: { kind, ids } | { range: [a, b] /* output s */ }, panel? }
ChatEvent = { seq, chat_id, turn_id?, at, type, data }
```
`view` is what the user was looking at when they sent the message (research §9: the agent never has to ask "which one?"). The server adds it to the user turn as text, with the playhead mapped to a source time and clip. Chat always edits the draft: while the user views a saved version the client sends no `view` (its playhead is on the version's timeline), and when an agent edit lands the editor switches to the draft and says briefly what changed.
Event types (saved = written to `chat_events`; live = SSE only):

| type | saved | data |
|---|---|---|
| `user` | yes | `{ text, mentions, view?, steer }` |
| `phase` | live | `{ phase: queued|preparing|thinking|running-tool|complete|stopped|error }` |
| `thinking` | yes | `{ summary }` |
| `text_delta` | live | `{ delta }` |
| `assistant` | yes | `{ text }` |
| `tool_use` | yes | `{ call_id, tool, label, input }` |
| `tool_result` | yes | `{ call_id, ok, summary, frames?: [url] }` |
| `draft_change` | yes | `{ rev_before, rev_after, ops, changed }` |
| `ui_focus` | yes | `{ out_t, selection?: { kind, ids }, label }`: the agent points the user at what it changed; the client moves the playhead and selects unless the user is playing, and the log offers "Show me" either way |
| `subagent` | yes | `{ name, status, question, answer? }` |
| `result` | yes | `{ status, duration_ms, cost_usd, tokens }` |
| `error` | yes | `{ code, message, retryable }` |

Video-level stream (non-chat updates)
```
GET /videos/{id}/events   SSE: video.status { status, stage? } | draft.changed { rev, by } |
                          audio.ready { line_id, dur, url } | job.updated Job
```

Renders and shares
```
POST /videos/{id}/renders   { version_id, preset: "mp4_1080"|"mp4_720"|"gif"|"srt" } → 202 { render_id, job: Job }
                            (single-flight per version and preset: a repeat returns the existing render)
GET  /renders/{rid}         → { id, version_id, preset, url?, job: Job }
POST /videos/{id}/shares    { version_id, kind: "cleaned"|"raw" } → 201 { slug, url }   (cleaned enqueues mp4_1080 if missing)
GET  /videos/{id}/shares    → [Share]                  GET /s/{slug} → SharePublic; 409 { code: cleaned_not_available, status: pending|failed } when the cleaned mp4_1080 is not playable; missing or expired → 404 (`app.resolve_share` counts a view on success; `app.cleaned_share_status` does not)
```
Export with unsaved changes: the client saves a version first (named "Before export"), then renders it.

Jobs (renders, voice synthesis and preprocessing share one shape)
```
GET  /jobs/{jid}            → Job
POST /jobs/{jid}/cancel     → 202 Job | 409 { code: "not_cancellable", message, status }
Job = { id, kind: "render"|"voice"|"preprocess", subject_id, status: "queued"|"running"|"done"|"failed"|"cancelled",
        pct, error?: { code: "source_missing"|"encoder_failed"|"provider_failed"|"timed_out"|"cancelled"|"internal", message },
        cancellable }
```
Jobs are durable rows updated by the worker, so reading one is idempotent and survives restarts; cancel is idempotent and refuses with a typed code once the work cannot stop (Cardboard [OBS]: jobs died with the process and cancel answered "not stoppable" without a code).

Input events
```
POST /videos/{id}/input-events  { source, events: [{ t, kind, x, y, button? }] } → 204   (for a future extension/desktop source; v1 writes vision events server-side)
```

Contract notes (settled in build step 2; the Pydantic models in `contracts/` and each domain's `schemas.py` are the source of truth):
- Error bodies are top-level `{ code, message, … }` on every route (`contracts/errors.py`; `StaleRev` lives in `edits/schemas.py` because it embeds `DraftView`), raised as `ApiProblem` (an `HTTPException` subclass); `shared/errors.py` maps FastAPI's validation and routing errors onto the envelope, and a draft write's op validation error onto `invalid_op` with its index. Routes not built yet answer `501 { code: "not_implemented" }`.
- `DraftView` adds `can_undo` and `can_redo` (the undo/redo buttons need them) and `issues`. `DraftPatched` (the write result) also returns `playback`, so the client does not refetch after its own write, and `dry_run`.
- Ops and doc models are closed (`extra="forbid"`); because response schemas mark defaults required, OpenAPI has `-Input`/`-Output` pairs for the ops too.
- `PlaybackPlan.units[]` adds `hold_s` (§7's narration hold, shown on the timeline); `effects.clicks[]` adds `source` (so "detected" can be shown, §12); `effects.model` carries the effect model (§15) to the preview.
- `VersionListItem.summary` is structured (`VersionSummary`: clips added/removed, length delta, lines edited, voice/captions/effects changed); the client words it.
- `GET /videos` keeps the existing cursor page (`Page[Video]`) instead of a bare list; `Video` gains `intent`, `settings`, `capture_surface`, `error` and `head_version_n` rather than a separate `VideoListItem`.
- `ChatEvent.seq` is null for live-only types (`phase`, `text_delta`). SSE frames are `event: <type>`, `id: <seq>` (saved events only), `data: <json>`; the client reads streams over fetch so it can send `Last-Event-ID`.
- `Preferences` is shared (`contracts/preferences.py`) by the preferences domain and the `videos.settings` snapshot. `GET /voices` is served for real from the static catalog.
- API models derive from `contracts/model.py` `ApiModel`: response schemas mark defaulted fields required, so generated TS response types have no needless `?` (request schemas keep them optional; OpenAPI shows `-Input`/`-Output` pairs where they differ).

## 11. Concurrency

- **User writes are strict CAS on `rev`.** `PATCH` with a stale `base_rev` is refused with `409 StaleRev` (current draft + `conflicts`, §10); the server never rebases a person's edit. The client then decides: with empty `conflicts` it re-sends the same ops on the new `rev` (nothing it touched changed); otherwise it shows what changed ("Clip 3 changed while you were editing; your change was not applied") with **Apply mine on top** (re-send on the new rev) or **Keep theirs**.
- **Agent writes rebase, but never resolve.** `apply_ops(base_rev, ops)` applies onto the latest draft when none of the resources its ops touch changed since `base_rev` (item ids; clip order counts as one shared resource, `clip_order`, touched by `clip.add|split|delete|move`; doc-level settings `voice`, `captions`, `audio`, `crop`, `cursor`, `background` are one resource each). If any touched resource changed, it is refused with the same `stale_rev` + `conflicts`, and the agent re-reads and decides; same-item conflicts are never auto-resolved (Cardboard [OBS]: both of its `prefer` modes hid conflicts, one overwriting the person's newer value, the other dropping the agent's whole edit with "No changes").
- **Undo/redo walk a cursor** over the draft's history; each step writes a new `rev` (so it is CAS like any write and shows up on other clients), a fresh edit truncates everything after the cursor, and `can_undo`/`can_redo` come from the cursor. It never toggles between two states (Cardboard [OBS]: its undo appended the restored snapshot, so a second undo undid the undo).
- **Chat edits the draft only.** A saved version is read-only; if the user is viewing one when an agent edit lands, the editor switches to the draft and shows a short notice of what changed.
- One `queued|running` turn per video (partial unique index). A message with `steer: true` during a running turn is stored as a `user` event and injected before the agent's next model call.
- Stop sets `stop_requested`; the loop checks it before every model call and tool call, ends with `result { status: "stopped" }`, and keeps any ops already applied (each is one undo step).
- Versions, renders, voice clips and the context index are immutable once written: readers never block.
- Voice jobs are keyed by clip key; duplicate requests collapse onto one `voice_clips` row.

## 12. Click capture

The recorder keeps today's choice (tab or full screen via `getDisplayMedia`) and stores `displaySurface` as `capture_surface`. v1 has no extension or desktop app, so clicks come from **vision**: the preprocess job detects cursor position and click moments from frames (frame diff around cursor-shaped regions, confirmed by the VLM on candidate moments) and writes `input_events` with `source: "vision"` and a confidence. Zooms and click rings built on vision clicks are labeled "detected" in the Style panel and chat. The `source` column and `POST /input-events` exist so an extension (tab) or desktop recorder (full screen) can supply exact clicks later without schema changes.

## 13. Preferences flow

1. Pre-record screen loads `GET /preferences` and pre-fills voice, cleanup, captions and style. Every recording gets an agent draft (the old auto/review run mode is gone). A "Remember for next time" checkbox (default on) saves changes with `PUT`.
2. `POST /videos` stores the `settings` snapshot and `intent` on the video.
3. Turn 0 seeds the draft from the snapshot (`voice`, `captions`, style defaults written as initial ops) and passes `cleanup` flags and `intent` to the agent as runtime context. A disabled cleanup flag means the agent leaves that category alone.
4. Chat can override anything for this video; that changes the draft, never the preferences.

## 14. The agent

Built with `create_deep_agent` (Deep Agents SDK). One agent definition serves turn 0 and chat turns.

Model access (D12): extend the provider factory with `chat_model(role) -> BaseChatModel` (`role ∈ {"agent", "vision", "summarizer"}`), configured from settings (today: OpenAI model for `agent`/`summarizer`, the Modal Gemma endpoint for `vision`). A LangChain callback handler writes each call to `provider_calls`. Domain code never names a provider.

Runtime context (`context_schema`): `workspace_id, video_id, chat_id, turn_id, intent, cleanup, base_rev`.

Filesystem (custom read-only backend, permissions deny writes): `/context/index.json`, `/context/frames/f0041.jpg` (images via `read_file`), `/context/notes.json`, `/edit/doc.json` (current draft, read-only; edits go through `apply_ops`). No `/memories/` in v1 (builder check, my call): preferences (§13) cover user settings, and a store would need its own RLS'd table.

Interpreter: `CodeInterpreterMiddleware(ptc=[...])` with programmatic tool calling for `apply_ops`, `get_draft`, `speak_test`, `check_draft`, `look`, `map_time`, `find_speech`, and the `fs` bridge to `/context/`. The agent loads the index into a variable and filters it in code; only results return to the model.

Tools (contracts; revision pass after the Cardboard MCP research, §12 there). Each tool description is short and states that tool's one main pitfall (the "Pitfall" column is that line, verbatim in spirit). Results put `out` spans next to `src` spans wherever a time is returned.

| Tool | Contract | Pitfall line in its description |
|---|---|---|
| `get_draft()` | `{ rev, doc, issues }` with line audio status and durations | "Ids and rev go stale after any write: read again rather than reusing ids from an earlier turn." |
| `apply_ops(base_rev, ops, dry_run=false)` | the §9 service with the agent's rebase rule (§11). Returns the write result `{ rev, dry_run, changed, created: [{temp_id, id}], issues: { introduced, existing } }`, or `{ error: "stale_rev", rev, conflicts }` / `{ error: "invalid_op", index, message }`. | "Name new items with temp_id and use `created` for their real ids; in a dry run ids are placeholders (`new:N`) and must not be reused." |
| `check_draft()` | `Issue[]` (§9) for the whole draft, each with a machine-applicable `fix` when code knows one. Advisory, never blocks. | "React to `introduced` issues from your last write; `existing` ones may be intentional." |
| `look(out_t[] \| range, every?, sheet?)` | renders up to 12 output frames server-side from the PlaybackPlan with the shared effect math (zoom, crop, blur, captions, title cards), or one labelled contact sheet when `sheet`; replaces `render_still`. Needs no client. | "Frames are the output after cuts; pass output seconds, not source seconds (use `map_time`)." |
| `list_voices()` | voices with `wps` | "Use `speak_test` for a real length; `wps` is only an estimate." |
| `speak_test(text, voice_id)` | `{ dur }` (cached by clip key; lets the agent fit a line before committing) | "Each new text is a paid synthesis: test the final wording, not every draft." |
| `map_time(src_t \| out_t)` | `{ src_t, out_t, clip_id }`, or `{ out_t: null }` for source time that was cut | "Source time that was cut has no output time." |
| `find_speech(text)` | `[{ src, out, utt_id, text }]` matches in the transcript | "Matches are on the recording's words, not on narration lines." |
| `focus(out_t \| id, label)` | emits a `ui_focus` chat event (§10) | "Point at the result of your last edit, once per edit; the user may be watching, so the client may not move." |
| `job_status(job_id)` / `cancel_job(job_id)` | the §10 Job; `cancel_job` may answer `not_cancellable` | "A job id stays valid across turns: poll it, do not start the work again." |
| `task("vision", question)` | the vision subagent (below) | "Ask one concrete question about one source range; answers are cached in notes." |

Job protocol for slow tools (`look` with many frames, `speak_test` on long text): a tool that has not finished within 20 s returns `{ job_id, status: "running" }` instead of its result, and the agent continues with `job_status(job_id)` (which waits up to 20 s for a change) or `cancel_job`. Jobs are the durable rows of §10, so a hand-off survives a restart and re-reading is idempotent.

Lower priority, same contracts when built: `map_time` / `find_speech` may start as interpreter helpers over `/context/index.json`; the filmstrip tool below belongs to the vision subagent.

Vision subagent: name `vision`, model `chat_model("vision")`, tools: read frames from `/context/frames/`, `sample_frames(src, fps ≤ 4)` for denser frames in a range, `filmstrip(src, count | every)` (one tiled image with each tile's source time printed on it; pitfall: "at most 16 tiles; ask for a narrower range rather than a denser strip"), `read notes`. Returns a short answer and writes it to `notes.json` under its range. Dispatchable in parallel from the interpreter.

Skills (`skills=`, progressive disclosure): `first-draft` (how to plan cuts, lines and pacing from the index), `voice-fit` (fitting lines to clips with `speak_test`), `captions`, `zoom-and-cursor`. Plain markdown in `backend/app/agent/skills/`.

System prompt: role (Stepwise's editor), the doc model and ops, "decide from the context; checks are advice", style of chat replies (short, say what changed). The user turn includes the message's `view` (playhead mapped to source time and clip, selection, panel), so "this" and "here" resolve without asking. After an edit the agent emits a `ui_focus` (tool `focus(out_t | id)`) to show the user the result. The `first-draft` skill ends with a verification step: after placing zooms, blurs and titles, call `look(range, sheet=true)` once. Turn 0's user message is generated: "Make the first draft of this recording" + intent + cleanup flags.

History: no LangGraph checkpointer in v1. Each turn rebuilds the message list from `chat_events` (user, assistant, tool_use/tool_result summaries, draft_change) and relies on Deep Agents summarization for long chats. Within a turn an in-memory saver is used. Interpreter state is per turn (the index is re-read each turn). This avoids un-RLS'd checkpoint tables.

Event mapping: `agent.astream_events(version="v3")` → `chat_events` / SSE (§10). Tool `label`s are human-readable and produced by each tool.

Mechanical limits (code): max 60 tool calls per turn, max cost per turn from settings, wall-clock 10 min per turn, op validation (§9). Hitting a limit ends the turn with `result { status: "complete" }` plus an `assistant` note saying it stopped early.

Turn 0 completion: after the loop, the job saves the draft as version v1 (author `agent`, name "AI draft") and sets the video `ready`.

Observability: `chat_events` is the readable trace; LangSmith tracing is on when its env var is set.

## 15. Rendering and preview

- Preview (browser): plays the mezzanine MP4 by seeking through `PlaybackPlan.units`, plays line audio at `out_start`, draws captions, crop and zoom (CSS transform on the video layer, from `view_rect`), blur boxes (backdrop blur over the box, glued to the source frame), click rings, background/padding and title cards from `PlaybackPlan.effects`, and applies `PlaybackPlan.audio` user/source gains plus `PlaybackPlan.lines[].gain` through Web Audio.
- Export (ffmpeg, `render` job): builds the same units (existing `media.render` graph), then applies zoom as animated crop+scale, background as pad/overlay, title cards as generated color segments with text, captions as burned ASS subtitles, `srt` as a text file.
- One effect model: zoom easing (per-zoom `ease_s`, smoothstep), crop composition (`view_rect`), blur radius, loudness target, caption styles and title-card layout are defined once as data (`backend/app/contracts/effects.py` → generated TS) and checked by golden test vectors run in both Python and TS (given a crop, a zoom and an output time, both produce the same view rect: `tests/fixtures/zoom_vectors.json` `cases` and `view_cases`).

## 16. Removal and reset (build step 1)

Delete (backend): `app/agent/` (graph, nodes, revise, run, prompts, state, tools), `app/runs/` except code moved to new domains (`timeline.py` unit building → `edits/`, `voice_clips.py` → `voice/`, `script_lines.py` if still used), `app/runs/review.py`, `checks.py`, `holds.py`, `needs_you.py`, `packet.py`, `anchoring.py`, `changes.py`, `chapters.py`, `lifecycle.py`; fix-queue paths in `pipeline/stages.py` and `worker.py`; LangGraph Studio export config if only used by the old graph; their tests.
Delete (frontend): `features/review/`, `features/runs/` and run-specific pieces of `features/videos/` (e.g. `run-request.ts`), their tests and routes.
Delete (evals): the benchmark harness parts that drive runs (`evals/run_eval.py`, `evals/diagnostics/`); keep `evals/sync_eval.py` and `evals/metrics/` only if they can read a render + EditDoc (builder decides; otherwise delete).
Keep: auth, videos, shares, providers, `pipeline/media.py`, `media_engines.py`, `segment.py`, `relay.py`, outbox/worker infrastructure, recorder.

Database reset: there is no deployed database and all data is local. Replace the migration set with a new baseline (`01_schema.sql`, `02_rls.sql`, `03_rls_tests.sql`) that contains only the kept and new tables, drop and recreate local databases, and clear local GCS/emulator data. Step 3 extends the baseline in place for a fresh database. Keep databases that already applied an older baseline separate. Once the new baseline is applied, the frozen-migration rule applies again. Update `CLAUDE.md` (run-status rule → draft/turn CAS rule; agent rule) in the same step.

## 17. Build order

1. Remove old code and reset schema (§16). Repo builds, kept tests pass, CI layout checks updated.
2. API contracts + full frontend (owner decision: horizontal, so the owner can review the whole UI before backend work): write all `schemas.py` models and route signatures (§10), generate TS types, then build the editor UI (shell, panels, timeline, preview, versions menu, chat column with event rendering, export/share dialogs, pre-record preferences, library) against those types. Backend handlers return `501`. The UI runs on a typed mock layer in the browser (MSW or equivalent) built only from the generated types, with seeded fixtures (a real sample recording, its context, a draft, versions, a chat transcript, SSE event playback). The mock layer is dev-only, never shipped, and is deleted at the end of step 3. Owner reviews the UI at the end of this step. Sign-in, the library, recording setup, processing, the editor, and export/share use a shared palette with dark as the default and a light/dark toggle that persists in the browser. As built: the mock layer lives in `frontend/mocks/` (outside `src/`), uses typed `openapi-msw` handlers (one file per API area) run in-process through the single network seam `src/api/transport.ts` (no service worker), and is loaded only by `src/app/mock-gate.tsx` when `NEXT_PUBLIC_STEPWISE_MOCKS=1` in development (`npm run dev:mock`); `npm run check:no-mocks` verifies a production build contains none of it. Revision pass (owner-approved, after the Cardboard MCP research): the contracts and mocks gained the §9 write result, dry runs, issues with fixes, the §11 rebase/CAS split and undo cursor, chat `view` and `ui_focus`, the blur/crop/audio/ease slices, the error envelope on every route, and the Job shape; the mock agent writes through the agent rebase path.
3. Build and wire the backend, replacing mocks route by route: migrations + RLS tests, preferences, videos, preprocess → context index (incl. vision clicks), draft + ops service, versions, voice jobs, renders + effects, shares, SSE. Turn 0 is a stub job that writes an initial draft directly from the index (one clip per active segment, original voice) until step 4 lands, so the editor is usable end to end with real data.
4. Agent loop: Deep Agents agent, tools, vision subagent, skills, chat API + events, steer/stop, turn 0 via the agent. Replace the stub.

Each step ends with the repo green (pytest, frontend tests, ruff, pyright, layout checks, `gen:api:check`).

Fallbacks (builder check, my call), decided by a spike at the start of step 4: if the Modal VLM cannot drive tool calls reliably, `vision` becomes a plain tool (`describe_range(src, question)`: sample frames, one VLM call, cache to notes) instead of a subagent; if the QuickJS interpreter is unreliable, ship without code mode (plain tool calling) and keep the same tools. Neither fallback changes the API or the UI.

## 18. Left to the builder

- Package versions (`deepagents`, `langchain-quickjs`, `langchain-openai`) and whether the Modal Gemma endpoint is OpenAI-compatible enough for `ChatOpenAI(base_url=…)`; if not, a small `BaseChatModel` adapter in the factory.
- Exact vision click-detection method and thresholds.
- Frontend component library choices within the existing stack (Tailwind, Radix, Phosphor-style icons), layout-check rule updates, keyboard shortcuts.
- Preview implementation details (single `<video>` with seeks vs. two alternating elements).
- Skill and system prompt wording.
- Whether `evals/` sync metrics survive (§16).
- Exact ffmpeg filter graphs for effects, as long as golden vectors match the preview.
