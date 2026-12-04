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

Queues (outbox `queue` values): `preprocess`, `agent`, `voice`, `render`. One worker process runs them; `agent` turns are serialized per video (see §11).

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
  "voice":    { "mode": "ai|original|none", "voice_id": "leo" },
  "captions": { "enabled": true, "style": "box|bold|minimal", "position": "bottom" },
  "effects": {
    "zooms":       [{ "id": "z1", "src": [41.2, 44.8], "x": 0.83, "y": 0.14, "scale": 2.5 }],
    "cursor":      { "highlight": true, "smooth": true },
    "background":  { "enabled": false, "fill": "#1b1e24", "padding": 0.06, "radius": 12 },
    "title_cards": [{ "id": "t1", "at": "start|end", "text": "Workspace setup", "dur": 2.0 }]
  }
}
```

Rules
- `voice.mode = original` keeps source audio for kept clips and ignores line audio; `none` = silent narration track (source audio muted); `ai` = line audio over the picture, source audio muted.
- Narration longer than its clip (owner decision): the output holds the clip's last frame until the line finishes. This is the one timing rule in code; the hold is shown on the timeline ("held 1.2s") and reported by `check_draft`, so the agent or the user can reword or trim instead. Hold length uses real audio duration when ready, the words ÷ voice words-per-second estimate while pending, so the PlaybackPlan can shift when audio lands (preview refetches on `audio.ready`). Explicit `freeze_s` on a clip is separate and set by `clip.speed` (`{ "op": "clip.speed", "clip_id", "speed", "freeze_s" }`).
- Line audio is derived, never stored in the doc: the API joins `voice_clips` by key and returns `audio: { status, dur, url }` per line in read responses.
- Captions (builder check, my call): `ai` → line texts, timed by line audio (estimated as words ÷ voice words-per-second while audio is pending); `original` → the source words spoken under kept clips (what was actually said), grouped at utterance boundaries; `none` → line texts timed by offset and estimated reading time (words ÷ 2.5 per second), ending no later than the next line or the clip end. Burned into exports; `.srt` available as a preset.
- `cursor.highlight` draws a ring at each `input_events` click inside kept clips. `cursor.smooth` needs cursor positions we do not capture; it is shown disabled with "needs click capture" until a capture source provides positions. (Builder: see §17.)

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

`PATCH /videos/{id}/draft` and the agent's `apply_ops` tool both call one service: validate every op, apply all or none, write a new `rev`, snapshot to `edit_draft_revs`, enqueue voice jobs for changed lines.

```jsonc
{ "op": "clip.trim",    "clip_id": "c1", "start": 18.0, "end": null }
{ "op": "clip.split",   "clip_id": "c3", "at": 60.5 }            // new clip id returned
{ "op": "clip.delete",  "clip_id": "c5" }                         // its lines are deleted too
{ "op": "clip.move",    "clip_id": "c4", "index": 1 }
{ "op": "clip.add",     "src": [70.0, 80.0], "index": 3 }         // re-include source the draft had cut
{ "op": "clip.speed",   "clip_id": "c2", "speed": 1.5, "freeze_s": 0.0 }
{ "op": "line.set",     "line_id": "l3", "text": "…" }
{ "op": "line.add",     "clip_id": "c2", "offset": 1.0, "text": "…" }
{ "op": "line.move",    "line_id": "l3", "clip_id": "c2", "offset": 0.0 }
{ "op": "line.delete",  "line_id": "l4" }
{ "op": "voice.set",    "mode": "ai", "voice_id": "leo" }
{ "op": "captions.set", "enabled": true, "style": "bold" }
{ "op": "zoom.upsert",  "id": "z1", "src": [41.2, 44.8], "x": 0.83, "y": 0.14, "scale": 2.5 }
{ "op": "zoom.delete",  "id": "z1" }
{ "op": "style.set",    "cursor": { "highlight": true }, "background": { "enabled": true, "padding": 0.05 } }
{ "op": "title.upsert", "id": "t1", "at": "start", "text": "…", "dur": 2.0 }
{ "op": "title.delete", "id": "t1" }
```

Mechanical validation only: spans inside `[0, duration]` and `start < end`; clips do not overlap in source; `speed ∈ [0.5, 4]`; `freeze_s ∈ [0, 5]`; zoom `scale ∈ [1, 4]`, `x, y ∈ [0, 1]`, zooms do not overlap; title `dur ∈ [0.5, 6]`; text ≤ 500 chars; ids exist. Ids for new items are server-assigned and returned. A rejected patch returns `422 { code: "invalid_op", index, message }`.

## 10. HTTP API

Conventions: JSON; errors `{ code, message }`; `202` for queued work; FastAPI schemas live in each domain's `schemas.py` and the frontend uses generated types (`npm run gen:api`). Workspace comes from the authenticated user's membership as today.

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
GET /voices → { default_voice_id, voices: [{ id, label, hint, sample_url }] }   (kept)
```

Draft
```
GET   /videos/{id}/draft            → DraftView { rev, base_version_id, dirty, doc: EditDocView, playback: PlaybackPlan, media: MediaView }
PATCH /videos/{id}/draft            { base_rev, ops: Op[] } → { rev, doc: EditDocView, changed: [id] } | 409 { code: "stale_rev", rev }
POST  /videos/{id}/draft/undo       { base_rev } → DraftView
POST  /videos/{id}/draft/redo       { base_rev } → DraftView
POST  /videos/{id}/draft/checkout   { version_id, discard: bool } → DraftView | 409 { code: "unsaved_changes" }

EditDocView  = EditDoc with lines[].audio = { status, dur, url? }
PlaybackPlan = { mezz_url, duration, units: [{ clip_id, src, speed, freeze_s, out_start, out_end }],
                 lines: [{ line_id, out_start, audio_url?, dur? }], captions: [{ out_start, out_end, text }],
                 effects: { zooms: [{ id, out_start, out_end, x, y, scale }], cursor, background, title_cards,
                            clicks: [{ out_t, x, y }] } }
MediaView    = { source: { duration, w, h, poster_url }, voice: { lines_ready, lines_pending, lines_failed } }
```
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
POST /chats/{cid}/messages   { text, mentions: Mention[], steer: false } → 202 { turn_id, seq }
                             409 { code: "turn_running", turn_id } when a turn runs and steer is false
GET  /chats/{cid}/events?after=<seq>        → [ChatEvent]   (saved events)
GET  /chats/{cid}/stream                    SSE of ChatEvent (saved + live); Last-Event-ID = seq resumes
POST /turns/{tid}/stop                      → 202
Mention   = { kind: "clip"|"line"|"zoom", id } | { kind: "range", src: [a, b] }
ChatEvent = { seq, chat_id, turn_id?, at, type, data }
```
Event types (saved = written to `chat_events`; live = SSE only):

| type | saved | data |
|---|---|---|
| `user` | yes | `{ text, mentions, steer }` |
| `phase` | live | `{ phase: queued|preparing|thinking|running-tool|complete|stopped|error }` |
| `thinking` | yes | `{ summary }` |
| `text_delta` | live | `{ delta }` |
| `assistant` | yes | `{ text }` |
| `tool_use` | yes | `{ call_id, tool, label, input }` |
| `tool_result` | yes | `{ call_id, ok, summary, frames?: [url] }` |
| `draft_change` | yes | `{ rev_before, rev_after, ops, changed }` |
| `subagent` | yes | `{ name, status, question, answer? }` |
| `result` | yes | `{ status, duration_ms, cost_usd, tokens }` |
| `error` | yes | `{ code, message, retryable }` |

Video-level stream (non-chat updates)
```
GET /videos/{id}/events   SSE: video.status { status, stage? } | draft.changed { rev, by } |
                          audio.ready { line_id, dur, url } | render.progress { render_id, pct } |
                          render.done { render_id, url } | render.failed { render_id, error }
```

Renders and shares
```
POST /videos/{id}/renders   { version_id, preset: "mp4_1080"|"mp4_720"|"gif"|"srt" } → 202 { render_id }   (returns the cached one if it exists)
GET  /renders/{rid}         → { id, status, pct, url?, error? }
POST /videos/{id}/shares    { version_id, kind: "cleaned"|"raw" } → 201 { slug, url }   (cleaned enqueues mp4_1080 if missing)
GET  /videos/{id}/shares    → [Share]                  GET /s/{slug} → public share   (kept)
```
Export with unsaved changes: the client saves a version first (named "Before export"), then renders it.

Input events
```
POST /videos/{id}/input-events  { source, events: [{ t, kind, x, y, button? }] } → 204   (for a future extension/desktop source; v1 writes vision events server-side)
```

## 11. Concurrency

- Draft writes are CAS on `rev` (user PATCH and agent `apply_ops` alike). On 409 the UI refetches and re-applies its pending ops; the agent tool re-reads and reports the conflict to the model.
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

Interpreter: `CodeInterpreterMiddleware(ptc=[...])` with programmatic tool calling for `apply_ops`, `get_draft`, `speak_test`, `check_draft`, `render_still`, and the `fs` bridge to `/context/`. The agent loads the index into a variable and filters it in code; only results return to the model.

Tools
| Tool | Contract |
|---|---|
| `get_draft()` | `{ rev, doc }` with line audio status/durations |
| `apply_ops(base_rev, ops)` | the §9 service; `{ rev, changed }` or `{ error: "stale_rev", rev }` / `{ error: "invalid_op", index, message }` |
| `list_voices()` | voices |
| `speak_test(text, voice_id)` | `{ dur }` (cached by clip key; lets the agent fit a line before committing) |
| `check_draft()` | advisory facts: line audio longer than its clip, gaps, very short clips, lines with failed audio. Never blocks. |
| `render_still(out_t)` | one output frame with effects applied (image), to verify framing |
| `task("vision", question)` | the vision subagent (below) |

Vision subagent: name `vision`, model `chat_model("vision")`, tools: read frames from `/context/frames/`, `sample_frames(src, fps ≤ 4)` for denser frames in a range, `read notes`. Returns a short answer and writes it to `notes.json` under its range. Dispatchable in parallel from the interpreter.

Skills (`skills=`, progressive disclosure): `first-draft` (how to plan cuts, lines and pacing from the index), `voice-fit` (fitting lines to clips with `speak_test`), `captions`, `zoom-and-cursor`. Plain markdown in `backend/app/agent/skills/`.

System prompt: role (Stepwise's editor), the doc model and ops, "decide from the context; checks are advice", style of chat replies (short, say what changed). Turn 0's user message is generated: "Make the first draft of this recording" + intent + cleanup flags.

History: no LangGraph checkpointer in v1. Each turn rebuilds the message list from `chat_events` (user, assistant, tool_use/tool_result summaries, draft_change) and relies on Deep Agents summarization for long chats. Within a turn an in-memory saver is used. Interpreter state is per turn (the index is re-read each turn). This avoids un-RLS'd checkpoint tables.

Event mapping: `agent.astream_events(version="v3")` → `chat_events` / SSE (§10). Tool `label`s are human-readable and produced by each tool.

Mechanical limits (code): max 60 tool calls per turn, max cost per turn from settings, wall-clock 10 min per turn, op validation (§9). Hitting a limit ends the turn with `result { status: "complete" }` plus an `assistant` note saying it stopped early.

Turn 0 completion: after the loop, the job saves the draft as version v1 (author `agent`, name "AI draft") and sets the video `ready`.

Observability: `chat_events` is the readable trace; LangSmith tracing is on when its env var is set.

## 15. Rendering and preview

- Preview (browser): plays the mezzanine MP4 by seeking through `PlaybackPlan.units`, plays line audio at `out_start`, draws captions, zoom (CSS transform on the video layer), click rings, background/padding and title cards from `PlaybackPlan.effects`.
- Export (ffmpeg, `render` job): builds the same units (existing `media.render` graph), then applies zoom as animated crop+scale, background as pad/overlay, title cards as generated color segments with text, captions as burned ASS subtitles, `srt` as a text file.
- One effect model: zoom easing (0.4 s in/out, ease-in-out), caption styles and title-card layout are defined once as data (`backend/app/contracts/effects.py` → generated TS) and checked by golden test vectors run in both Python and TS (given a zoom and an output time, both produce the same crop rect).

## 16. Removal and reset (build step 1)

Delete (backend): `app/agent/` (graph, nodes, revise, run, prompts, state, tools), `app/runs/` except code moved to new domains (`timeline.py` unit building → `edits/`, `voice_clips.py` → `voice/`, `script_lines.py` if still used), `app/runs/review.py`, `checks.py`, `holds.py`, `needs_you.py`, `packet.py`, `anchoring.py`, `changes.py`, `chapters.py`, `lifecycle.py`; fix-queue paths in `pipeline/stages.py` and `worker.py`; LangGraph Studio export config if only used by the old graph; their tests.
Delete (frontend): `features/review/`, `features/runs/` and run-specific pieces of `features/videos/` (e.g. `run-request.ts`), their tests and routes.
Delete (evals): the benchmark harness parts that drive runs (`evals/run_eval.py`, `evals/diagnostics/`); keep `evals/sync_eval.py` and `evals/metrics/` only if they can read a render + EditDoc (builder decides; otherwise delete).
Keep: auth, videos, shares, providers, `pipeline/media.py`, `media_engines.py`, `segment.py`, `relay.py`, outbox/worker infrastructure, recorder.

Database reset: there is no deployed database and all data is local. Replace the migration set with a new baseline (`01_schema.sql`, `02_rls.sql`, `03_rls_tests.sql`) that contains only the kept and new tables, drop and recreate local databases, and clear local GCS/emulator data. From then on the frozen-migration rule applies again. Update `CLAUDE.md` (run-status rule → draft/turn CAS rule; agent rule) in the same step.

## 17. Build order

1. Remove old code and reset schema (§16). Repo builds, kept tests pass, CI layout checks updated.
2. API contracts + full frontend (owner decision: horizontal, so the owner can review the whole UI before backend work): write all `schemas.py` models and route signatures (§10), generate TS types, then build the editor UI (shell, panels, timeline, preview, versions menu, chat column with event rendering, export/share dialogs, pre-record preferences, library) against those types. Backend handlers return `501`. The UI runs on a typed mock layer in the browser (MSW or equivalent) built only from the generated types, with seeded fixtures (a real sample recording, its context, a draft, versions, a chat transcript, SSE event playback). The mock layer is dev-only, never shipped, and is deleted at the end of step 3. Owner reviews the UI at the end of this step.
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
