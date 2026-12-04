# Cardboard MCP tools: per-tool deep read (CLI 1.8.1)

Builds on `docs/research/cardboard-mcp-tools.md` (the catalogue). This file adds, per tool that matters to Stepwise: the full input contract, the output contract, behaviour, the CLI docs that teach it, and a verdict mapped to our design (`docs/design/stepwise-editor.md` §7–§14). Then the cross-cutting pieces: the effects-as-data model against our EditDoc, the job protocol, edit merging, agent guidance, and ranked recommendations.

**Structure reference only.** Cardboard's descriptions, docs and code are paraphrased. Parameter names, types, enums and limits are schema facts. Raw dumps stay in the session scratchpad.

## Method and evidence

Each fact below carries a tag for where it came from. Where two sources agree, both tags are given, strongest first.

| Tag | Source | What it was |
|---|---|---|
| **[OBS]** | Observed on a throwaway project | Phase B (see §0). The stdio MCP server, signed in, driving one project created for this probe. Only local, credit-free tools were called. |
| **[RT]** | Runtime probe, no project | `initialize`, `tools/list`, and `tools/call docs` for every topic, plus an unknown topic to see the error shape. |
| **[REA]** | REA evidence | `rea-agents@7.0.0` CLI. Phase A ran `analyze-javascript-application` scoped to `cardboard.mjs` + `chunks/`, then `trace-javascript-semantics` (§0.1). |
| **[DOC]** | Cardboard docs | The 27 `docs` topics, plus the generated `timeline.d.ts` and `AGENTS.md` from a bundle on this machine. |
| **[S]** | Targeted static reading | Tight-window regex reads of the minified bundle at the handler sites that REA points to or could not resolve. |

## 0. Evidence runs

### 0.1 Phase A: focused static REA

**Runs.** REA ran as the CLI fallback from the scratchpad, with absolute paths.

| | Run 1 | Run 2 |
|---|---|---|
| Sources | `cardboard.mjs` and all five `chunks/*.mjs`, through `--source-paths-json` | `chunks/chunk-URCQDJPV.mjs` alone |
| Precision budgets (`--semantic-precision`) | `alias_selections` and `getter_expansions` at 4096 (default 512) | same |
| Caps | 150k semantic nodes per file, 600k in total | 300k nodes |
| Unknowns | 50k per file | 50k |
| Heap | 6 GiB analyzer, 600 s per source | same as run 1 |
| Took | 96 s | about 60 s |
| Evidence bundle | 249 MB | 266 MB |
| Result | `cardboard.mjs`: 144,512 semantic nodes (expression, call-site, property-slot, binding and similar). `chunk-URCQDJPV.mjs` again exceeded the parent result budget, so only its static and module facts were kept. | Semantics examined `complete`. |

**Tracing setup.**
- The traces used `trace-javascript-semantics` with literal and property seeds against the retained Evidence.
- Authenticating a 249 MB bundle needed about 4.2 GB of heap. It first failed with `resource_constraint`, and the trace was re-run with Node's heap raised.
- The earlier `trace-application-feature` no-match was a coverage gap, not absence. Once the semantic graph for `cardboard.mjs` was retained, the same seeds matched.

| Question | REA result | Effect on the earlier static-read claim |
|---|---|---|
| Tool registration table | The literal `"apply_timeline"` reaches the 5-parameter registration helper (name, description, shape, read-only flag, handler) through argument-to-parameter. The helper wraps the shape in a zod object (strict for one hidden web tool), adds non-read-only tools to the hold-check set, and calls `registerTool` with the two annotations. Its async wrapper awaits a per-tool pause gate, opens the library unless the tool is in the no-library set, then awaits `s.run({tool, project}, …)`. Inside it awaits the project resolver, the work phase with the error mapper on rejection, and a post-edit cut-out check whose failure is only logged. | **Confirmed** at the data-flow level. [S] upgraded to [REA][S]. |
| Job thresholds | The literal 40000 (`Pa`) flows into three places: the server instructions text, the per-call `waitMs` (`perTool.get(name) ?? 40000`), and `job_status`'s wait (`0` when `wait:false` or when the private inspect flag is set). | **Confirmed.** |
| Cancel wait | The literal 15000 is captured by the `cancel_job` handler as the wait passed to the runner's `cancel`. | **Confirmed.** |
| Retention | 60000 influences the 30-minute "no job" message, and the runner is built with the same constant. | **Confirmed** (message); the eviction loop is read by [S]. |
| Refusal `_meta` | The `cardboard/refusal` key binding is captured by the refusal builder. It is also captured by a hidden web-save path whose text says the save waits because Cardboard's agent is working on the project, which is a **turn lock against human saves**. | **Confirmed, plus a new fact.** |
| `cardboard/outcome`, `structuredContent` | Both are used as object keys, not literals, and REA reports property reads of `structuredContent` as `ambiguous-target` with unknown coverage. | **Not resolved by REA.** These stay [S], upgraded to [OBS] by Phase B. |
| Merge `prefer` | In `chunk-URCQDJPV.mjs` the literal `"editor"` influences `prefer === "editor" ? filter(ops, conflicts) : ops`, inside the three-way merge function. | **Confirmed.** |
| `applyEdits` → print-at-rev → apply | The property seed `applyEdits` resolves to one node, with `reads-property` as `ambiguous-target`. `revisionAtOrBefore` callers: 2 matches, no relations kept. Literal `"overlap"` (an edit-failure reason): no match. | **Not resolved by REA.** Stays [S], upgraded to [OBS] by Phase B. |
| Who else calls `job_status` | A server-side harness (bundle lines 147–151) drives `cb` tools and polls `job_status` with `wait:false` plus the inspect flag, every 5 s. | **New:** Cardboard's own hosted agent uses this same job protocol. |

**REA's stated limitations for Phase A**
- The semantic graph for `cardboard.mjs` is `partial`, and the alias, getter and primitive-byte budgets were all reached, even at 4096.
- 50,000 unknowns were retained per file, and those caps were reached as well.
- Relations through dynamic calls are `unknown` (`dynamic-call`, `unknown-value`), and most traces end `ambiguous`.
- `chunk-URCQDJPV.mjs` needed its own run.
- Static reachability does not prove execution.
- Raw output is in the scratchpad: `rea/summary3.json`, `rea/summary-urcq.json`, `rea/sem/*.json`, and the evidence bundles `rea/cb-evidence3.json` and `rea/cb-evidence-urcq.json`.

### 0.2 Phase B: runtime observation on a throwaway project

**Setup**
- `auth_status` reported signed in, so Phase B ran. No `sign_in` call was made.
- `create_project` made `stepwise-rea-probe-2026-12-04`, with bundle `~/Movies/Cardboard/accounts/<account>/stepwise-rea-probe-2026-12-04.cardboard`.
- `add_media` added three local clips, made with ffmpeg in the scratchpad: `probe-clip.mp4` (6 s, picture change at 3 s, tone with a 2 s gap), `probe-long.mp4` (20 min) and `probe-xlong.mp4` (100 min). The two long clips were there only to force a job hand-off.
- All other calls came from the allowed list. Nothing paid, cloud or app-control was called.
- The project is left in place, on a deliberately broken timeline.

**Blocked**
- `look` and `preview` need the **desktop app running** when called from the app-installed `cb`. Both returned `isError` saying Cardboard is not running and headless rendering needs a source checkout. The error has no `cardboard/outcome` code.
- Opening the app was out of scope, so composited-frame rendering and the preview's own hand-off were **not observed**.

Raw records are in the scratchpad at `probe/b1` … `probe/b10`.

**Observations**

| # | Observation | Tag |
|---|---|---|
| 1 | `check_timeline` and `apply_timeline` return `{applied, ops, conflicts, diagnostics, ingested, wouldIngest, matched, importedLuts, wouldImportLuts, rev, summary:{errors,warnings,ops}}`. `ops` carry **whole new items** (verbose). A check takes about 10 ms and an apply about 0.4 s. | [OBS] |
| 2 | **Check ids are throwaway.** The same batch through `check_timeline` and then `apply_timeline` produced different track and item ids, so an id seen in a dry run cannot be referenced later. | [OBS] |
| 3 | **Revs are ms timestamps.** The header rev printed before any edit (…460479) was not a timeline revision in history: add_media changed project state without a timeline snapshot. Every apply that changes something gets a new rev, and a no-op apply keeps it. | [OBS] |
| 4 | **Merge, other item.** Clip A was changed (volume 80→90) and then clip B (speed) was applied from the stale rev: merged, `conflicts: []`, both changes kept. | [OBS] |
| 5 | **Merge, same item, other field.** Clip A's `name` was applied from the stale rev: applied, `conflicts:[{kind:"item", id}]`, the other side's `volume` 90 **kept**, `name` changed. Field-level patching, reported as a conflict. | [OBS] |
| 6 | **Merge, same field, `prefer:"editor"`.** Every file op on the conflicting item was dropped: "No changes; file regenerated", rev unchanged, the conflict still listed. **Item-level drop.** | [OBS] |
| 7 | **Merge, same field, `prefer:"file"`.** The file value overwrote the other side's newer value (90→60) and the conflict was listed. **The agent silently wins on the same field.** | [OBS] |
| 8 | Edit failures are `isError` with outcome `invalid_request` and one diagnostic `{severity:"error", code, message}`. `code` is `edit-not-found`, `edit-ambiguous`, `edit-overlap` or `edit-no-change`, each with the "read again and copy exactly" hint. Passing both edits and source, or a rev without edits, is a plain error. | [OBS] |
| 9 | **Parse errors** come back as diagnostics with a `position {line, column}` and no `code`: a non-numeric `start` is refused, and so is an expression such as `60 * 2` (literals only). | [OBS] |
| 10 | **Validation is loose.** All of these applied **with no diagnostic**: unknown transition `type` (`bogus-transition`), unknown effect `type` with arbitrary options, unknown `textAnimation.preset`, audio fade easing `bounce`, `opacity: 5`, an unknown item attribute (`fooBar`), and a `colorGrade` on an adjustment. Only a few things warn, under `code: "unknown-prop"`: unknown keyframe properties (listing the 7 allowed), unknown keyframe easing (`linear` or `ease-in-out` only), and unknown keys inside `transform`. Even those still apply. | [OBS] |
| 11 | Other apply warnings: `empty-range` for end ≤ start, and `clip-overrun` (asks for N s past the source end, will hold the last frame, set `out=…`). Warnings carry `position` and `item {element, start, end}`. **Each check or apply reports warnings for the whole document**, not only for the edited items. | [OBS] |
| 12 | Round-trip: every effects attribute came back verbatim in canonical print order (`transform`, `crop`, `gaussianBlur`, `keyframeTracks` with easing, `transitionIn/Out`, `effects`, `volume`, `audioFadeIn/Out` with easing, `playbackSpeed`, an `<adjustment>` with `colorGrade`). A clip without a transform got `autoReframe` added. A `<text>` item got a hidden `mediaItemId`, a virtual media row. | [OBS] |
| 13 | The **header `diagnostics:` line stayed `none`** while `verify_timeline` reported 5 errors and apply reported warnings. The header holds diagnostics only from bundle-file applies (pending diagnostics written on write-back [S]); it does not show lint. | [OBS][S] |
| 14 | **`verify_timeline` on a broken timeline** returned 5 errors and 2 warnings, as `{ruleId, severity, description, itemIds, trackId?, suggestion}`. Rules seen: `no-zero-duration-items`, `no-overlapping-clips` (also between two text items on a video track), `no-gaps-on-video-tracks`, `clip-exceeds-source-duration`, `audio-visual-duration-mismatch`, `text-legibility-floor` (6 px vs a 16 px floor on a 1080-tall canvas). | [OBS] |
| 15 | **`verify` suggestions use another tool surface's syntax**: `edit({operations:[{action:"delete", itemIds}]})`, `arrange({slots, ripple:true})`, `style({query:{…, fontSize}})`, which is the in-app agent's vocabulary, not the MCP tools'. | [OBS] |
| 16 | **Not flagged:** a text at `transform.x = 3000` (fully off-screen) and unknown effect or transition types. | [OBS] |
| 17 | **Undo toggles.** `undo_timeline` with no `rev` restored the snapshot before the current one as a **new rev**. A second undo restored the state that had just been undone, so repeated undo flips between two states instead of walking back. An undo with an unknown rev is `isError` with no outcome code. History lists every snapshot, newest first. | [OBS] |
| 18 | **Job hand-off** on `add_media` (100-min file) and `detect_scenes` on it came back at 40.0–40.5 s. The text says the tool is still running, with elapsed seconds and the job id. `structuredContent.job = {id, tool, project, status:"running", startedAt, finishedAt:null, percent:null, message:null, firstEnd:false}`. **No `_meta` at all**, and no progress notifications even with a `progressToken`. | [OBS] |
| 19 | `job_status` with `wait:false` answers at once with the same hand-off. With `wait`, it returns the tool's own result, plus `structuredContent.job` (`status:"done"`, `percent:100`, `finishedAt`, `firstEnd:true`) and the tool's `_meta.phases`. A **second read returns the same result with `firstEnd:false`**: reads are idempotent while the job is retained. | [OBS] |
| 20 | `cancel_job` on `detect_scenes` is `isError` saying the tool cannot be stopped once started, plus the job record. After the job ends it answers "already finished" with the full result. An unknown id gives a "no job" error with **no `_meta`**. | [OBS] |
| 21 | **Jobs are not durable.** Ending the MCP server process while `add_media` was handed off abandoned the import: no media row, and the job id was unknown in a new session. The import had to be redone. | [OBS] |
| 22 | **Perception result shapes**, all `de()`-style text plus `structuredContent`: `probe_media` `{probeVersion, kind, duration, width, height, frameRate, codec, codecName, pixelFormat, container, hasAudio, audioCodecName, audioCodecTag, bitrate, keyframeGap, rotation}`; `waveform_levels` `{duration, step, peaks[], rms[]}`; `detect_silence` `{thresholdDb, minDuration, duration, ranges:[{start,end}]}` (found the 2 s gap); `detect_scenes` `{threshold, duration, cuts:[s]}` (found the cut at 3 s; 6000 s of 1080p took 80 s); `measure_loudness` `{integratedLufs, rangeLu, truePeakDbtp, meanDb, maxDb}`. `grab_frame` and `filmstrip` return text plus one image, with **no `structuredContent`**. The filmstrip text lists each tile's time. All take milliseconds on short media. | [OBS] |
| 23 | `create_project` returns `{id, name, mediaCount, updatedAt, bundlePath}`. `add_media` returns `{added:[{id, fileName, type}], failures:[]}`. `list_media` returns `{media:[{id, type, fileName, duration, size, path, present, proxy, transcript}]}`. `auth_status` returns `{state, status:{signedIn, user, apiBase}}`. | [OBS] |

---

## 1. Cross-cutting contracts

### 1.1 Envelope

- **Schemas [RT][S]:** zod objects are exported as JSON Schema draft-07. Integers carry the JS safe-integer bounds, `.positive()` becomes `exclusiveMinimum: 0`, and defaults appear in the schema.
- **Tool fields [RT]:** every tool has `execution.taskSupport: "forbidden"`, so MCP's native task mode is not used and Cardboard runs its own job protocol (§2). Every tool sets both `readOnlyHint` and `openWorldHint`.
- **No `outputSchema` [RT]:** no tool declares one. Most handlers still return **`structuredContent`** alongside the text **[OBS][S]**. One helper makes `{content:[text], structuredContent: obj}`, where the text is either a human summary or the pretty-printed object. In effect there is a typed result that is not advertised.
  - The exceptions observed: `grab_frame` and `filmstrip` return text plus an image with no `structuredContent`, and plain errors return none **[OBS]**.
- **Image results [S]:**
  - Image tools (`look`, `grab_frame`, `filmstrip`, `waveform_image`) return at most **12 images** per response, plus one text item. Extra frames are reported as "N more on disk".
  - The images share a budget of about 120 k characters, less the text. Each image is fitted to its share and re-encoded as JPEG or downscaled when needed, and the text notes the delivered sizes.
  - The full-size files stay on disk under a per-process temp folder.
- **Per-call timing [OBS][S]:** results from the tool wrapper get `_meta["cardboard/phases"] = { name, phases: { tool_work: ms, hold_check?: ms, … } }`.
  - A **job hand-off** carries no `_meta`, and neither do `job_status`/`cancel_job` "no job" errors **[OBS]**.
  - `job_status` re-attaches the finished tool's phases **[OBS]**.

### 1.2 Errors (three shapes) [OBS][S][RT]

1. **Thrown error.** The result is `isError: true` with one text item and `_meta["cardboard/outcome"]: <code>`. The codes are closed strings and the bundle shows this vocabulary:
   - `invalid_request`, `not_found`, `unavailable`
   - `signed_out`, `not_signed_in`
   - `plan_limit`, `forbidden`, `offline`, `timeout`, `cancelled`
   - `busy`, `rate_limited`, `refused`
   - `doc_unavailable`, seen live: `docs({topic:"nonexistent"})` returns `isError` with that code, and its text lists the valid topics.
2. **Project-hold refusal.** The result is `isError: true` with `_meta["cardboard/refusal"]: { code }`, where `code` is `held`, `taken_over` or `stale_version`.
   - The text names who holds the project.
   - When the edit was kept, the text adds that it was saved as a **set-aside version**: stored in the cloud, or on this machine to be sent on the next call. For `stale_version` it also tells the agent to re-read the project and ask the person before redoing the edit.
3. **Domain "not applied".** `apply_timeline`, `check_timeline`, `caption_from_transcript(apply)` and `export_video` return the full structured result with `isError: !applied` (or not completed). Timeline tools also set outcome `invalid_request`, so the model sees diagnostics rather than a bare error **[OBS]**.

**Inconsistencies observed [OBS]**
- Several errors carry **no outcome code**: `look`/`preview` when the app is closed, `undo_timeline` with an unknown rev, the "no job" errors, and "No media …" from perception tools.
- Argument-combination errors (edits plus source, rev without edits) do carry `invalid_request`, but with an empty `structuredContent`.
- The code vocabulary is therefore not something a client can rely on for every failure.

### 1.3 Gates every call passes [REA][S]

- **Per-tool kill switch.** A tool can be paused until the app is updated; the error names the tool and says to update. Projects still open and export.
- **Hold check.** Every tool that is not read-only, apart from `export_video` and `preview`, first checks who holds the project and refuses (shape 2) when someone else does.
- **Activity labels.** Long-running write tools have a human label shown in the app, such as "Editing the timeline", "Transcribing", "Making captions" or "Generating".
- **Progress.** When the client sends `_meta.progressToken`, progress goes out as `notifications/progress`: monotonic `progress`, `total: 100` when a percentage is known, and an optional `message` **[S]**.
  - `add_media` and `detect_scenes` emitted **none** even past 40 s, so only tools that report progress produce notifications **[OBS]**.
- **Plan entitlements** are a table in the bundle, for example `agentTimeMs` (45 min on the lowest plan), `exportLimit` and `maxExportShortSide`.

**For Stepwise**
- Take shapes 1 and 3: a closed `code` vocabulary, and "not applied" results that carry diagnostics instead of a bare error.
- Unlike Cardboard, put a code on **every** error, including tool-unavailable and unknown-id cases. Phase B found code-less failures.
- Take the activity labels. Our `tool_use.label` already covers them.
- Skip the kill switch and the hold check. Our turn lock (§11) covers the hold.

---

## 2. Long-running job protocol [OBS][REA][S][DOC]

**How a call runs**
- Every tool call runs inside one in-process job runner. The call waits up to a per-tool time, then answers in one of two ways:
  - with the tool's own result, if it finished in time;
  - with a **job hand-off**: text naming the tool, its progress and elapsed seconds, and saying `job_status` will return the result, plus `structuredContent.job`.
- The job record is `{ id, tool, project, status: "running"|"done"|"failed"|"cancelled", startedAt, finishedAt, percent, message, firstEnd }`.

| Wait before hand-off | Tools |
|---|---|
| 40 s (default; the one rule in the server instructions). **Observed:** `add_media` and `detect_scenes` handed off at 40.0–40.5 s. | all others |
| 5 s | `export_video` |
| 200 s | `preview` (its own render also single-flights per project; the docs say a call waits up to 170 s, then a repeat call waits for the rest) |
| 0 | the hidden cloud `run_project_background` |

**`job_status(job_id: string ≥1, wait?: boolean = true)`**
- Waits up to 40 s more.
- Returns **the original tool's result**, with `structuredContent.job` merged in. `firstEnd` is true the first time the end is reported **[OBS]**.
- A second read returns the same result again, with `firstEnd:false` **[OBS]**.
- Otherwise it returns the hand-off again with fresh progress.
- `wait:false` answers at once. A private `_meta` flag lets an inspector peek without consuming the end.

**`cancel_job(job_id)`**
- An already-finished job answers "already finished/failed".
- Work that cannot stop returns `isError` plus the job record, and the job then ends on its own. Observed on `detect_scenes` **[OBS]**.
- Otherwise it aborts and waits up to 15 s for the end.
- An export stops and leaves no file. Generations are cancelled through `generation_status(cancel)` instead.

**Retention and state**
- Jobs are kept **30 minutes after they finish**. After that, or for an id from another session, the result is `isError` saying no such job.
- Job ids carry a per-instance prefix. The state is in memory only, so jobs do not survive a server restart.
  - **Observed:** ending the server while `add_media` was handed off **abandoned the import**. No media row was written, and the id was unknown to a new session **[OBS]**.
- Cardboard's own hosted agent harness polls the same `job_status` (with `wait:false`, every 5 s) **[REA]**.
- Generations (`generation_status`) are cloud records with their own `wait` (about 30 s) and `cancel` (which also removes the pending clip).

**For Stepwise**
- Our agent tools run in-process inside the worker turn, which has a 10-minute wall clock (§14). A blocking `await` is simpler than handing job ids to the model.
- What is worth taking is **one Job shape for everything slow** across the HTTP API and events:
  - `Job = { id, kind: "render"|"voice"|"preprocess", status: "queued"|"running"|"done"|"failed"|"cancelled", pct, message?, started_at, finished_at?, error?: {code, message} }`
  - `GET /renders/{rid}` and the `render.*` SSE events would carry it.
- Add `POST /renders/{rid}/cancel` only if we want cancellable exports. *(changes §10 payloads)*
- Phase B adds three rules:
  - **(a)** Jobs must be durable. Ours already are (outbox plus rows); Cardboard's are not.
  - **(b)** Re-reading a finished job must return the same result, as theirs does. That is idempotent `GET`.
  - **(c)** A job that cannot be cancelled must say so in a typed way, for example `409 { code: "not_cancellable" }`.

---

## 3. Timeline edit loop

### `print_timeline` — RO
- **Input [RT]:**
  - `project*`: string, an id, exact name or bundle path
  - `from`: int > 0, default 1
  - `lines`: int > 0, default as many as fit
  - `version`: string, a set-aside version id
- **Output [OBS][S]:** the text of the page, plus a continuation note naming the next `from`. `structuredContent = { id, path, source, from, to, lines }`. A page holds about 60 k characters.
- **Behaviour [DOC]:**
  - The file is a literal TSX projection, regenerated on every save. Its header carries aspect, duration, track and item counts, the media table (`src` takes the file name, or the id when names repeat), the LUT list, `diagnostics`, and `cardboard:rev <ms>`.
  - The rev is a millisecond timestamp **[OBS]**. It tracks project state, so `add_media` moves it without a timeline snapshot.
  - **Correction [OBS]:** the header `diagnostics:` line stayed `none` while `verify` reported 5 errors. It carries only parse diagnostics from bundle-file applies, not lint.
  - `version` prints a set-aside version read-only.
- **Verdict: ADAPT → `get_draft`.** Two ideas carry over:
  - Paging exists for long timelines.
  - The header pattern of putting state facts next to the document, which we should extend to real lint. Cardboard's header does **not** carry lint (see the correction above), so returning `check_draft` issues with the doc is our improvement, not a copy.
- **Proposed contract:** `get_draft(include?: ["doc","playback","diagnostics"]) → { rev, doc: EditDocView, out_duration, diagnostics: Issue[] }`.
  - Our docs are small JSON, so paging is unnecessary. The agent filters in code mode.
  - `diagnostics` is the `check_draft` result computed on read.

### `check_timeline` / `apply_timeline` — RO / RW
- **Input (shared) [RT]:**
  - `project*`
  - `edits`: array of `{ oldText*: string ≥1, newText*: string }`, 1–64 items, non-overlapping, one batch. Each `oldText` must occur exactly once. An empty `newText` deletes, and an insert replaces an anchor with the anchor plus new JSX.
  - `rev`: int, only together with `edits`
  - `source`: string, the whole file. Passing both `edits` and `source` is refused; omitting both re-applies the bundle's saved file.
  - `prefer`: `"file"|"editor"`, default `file`
- **Output [OBS][S][DOC]:**
  - `structuredContent = { applied, ops, conflicts, diagnostics, ingested, wouldIngest, matched, importedLuts, wouldImportLuts, rev, summary }`, plus text such as "Applied 1 addTrack, 3 addItem (rev …)".
  - `isError = !applied`, with outcome `invalid_request`.
  - `check_timeline` is the same call in dry-run mode: nothing is written or ingested, `wouldIngest` and `wouldImportLuts` are filled, and `applied` is true when it *would* apply.
- **Edit-matching failures [OBS][S]:** the result is a single diagnostic, `{severity:"error", code:"edit-not-found"|"edit-ambiguous"|"edit-overlap"|"edit-no-change", message}`. The message names the edit number and says to re-read and copy exactly.
- **`ops` vocabulary [S]** (the diff between documents):
  - tracks: `addTrack{track}`, `updateTrack{id,changes}`, `unsetTrackFields{id,fields}`, `removeTrack{id}`, `reorderTracks{order}`
  - items: `addItem{item}`, `updateItem{id,changes}`, `unsetItemFields{id,fields}`, `removeItems{ids}`
  - timeline: `setAspectRatio{value}`
  - An item whose track or type changes becomes a remove plus an add.
- **Merge algorithm [OBS][REA][S]** (Phase B observations #4–#7; REA confirmed the `prefer` branch):
  1. Print the timeline **as it was at `rev`**, taken from the saved revision at or before it.
  2. Apply the text edits to that print to get a whole file.
  3. Parse the file into a document `F`, then read the current document `C`, whose base is `B`.
  4. Work out file ops `B→F` and editor ops `B→C`. A **conflict** is any item id, track id or aspect touched by both, reported as `{kind:"item"|"track"|"aspect", id}`.
  5. Apply the file ops onto `C`:
     - With `prefer:"file"`, all file ops apply. They are field-level `updateItem.changes`, so the editor's changes to *other fields* of a conflicting item survive, and the item is still reported as a conflict **[OBS]**.
     - On the **same field**, `prefer:"file"` overwrites the other side's newer value **[OBS]**. The conflict is listed, but nothing is refused.
     - With `prefer:"editor"`, **every** file op on a conflicting item is dropped, including fields the other side never touched. The result says "No changes" and keeps the rev **[OBS]**.
  6. Tracks are re-ordered densely after the merge.
- **Other behaviour [DOC]:**
  - Attribute values must be literals, never evaluated (`--eval` exists for scripted generation on the CLI only).
  - `src` paths are ingested on apply.
  - Clips are auto-framed on drop.
  - The editor follows as one undo step.
  - Errors leave the timeline untouched, while warnings apply and are listed. A clip past its source end holds its last frame (`clip-overrun`) **[OBS]**.
  - **Loose validation [OBS]:**
    - Unknown transition and effect types, unknown animation presets, out-of-range values such as `opacity: 5`, bad fade easing and unknown attributes all apply silently.
    - Only unknown keyframe properties and easing, and unknown `transform` keys, raise an `unknown-prop` warning, and they still apply.
  - **Whole-document diagnostics [OBS]:** every check and apply re-reports existing warnings anywhere in the timeline, not just those the batch caused.
  - **Dry-run ids are throwaway [OBS]:** `check_timeline` assigns different ids than the following `apply_timeline`.
  - `pending` placeholders render nothing, block export, and are filled by keeping the id and dropping `pending`.
  - Concurrency on the agent path is the rev merge above. On the hold path, refusals come back with set-aside versions (§1.2).
- **Cost [DOC]:** `source` costs tokens in proportion to the project, which is why exact-span edits are preferred.
- **Related docs:** `source` (element model, merge, placeholders, framing, output), `verify`, `history`, and the bundle's `AGENTS.md`, which advises big edits as placeholders first, then one fill per save.
- **Verdict: ADAPT → `apply_ops` (+ dry run, + rebase).**
  - The text-edit surface is a workaround for an LLM editing a TSX file, and we already have typed ops (§9), which is better. Skip text edits.
  - Take three things:
    - **(a)** `dry_run`, so the agent can preview a change before writing it. Return placeholder ids (`"new:0"`) rather than real ones, since Cardboard's dry-run ids are not stable;
    - **(b)** a rich result: normalized ops, conflicts and diagnostics, not just `rev`;
    - **(c)** **id-level rebase** instead of failing on any stale rev.
  - **Proposed contract:** `apply_ops(base_rev: int, ops: Op[1..64], dry_run?: bool=false) → { applied: bool, rev, changed: [id], created: {op_index: id}, conflicts: [{ kind: "clip"|"line"|"zoom"|"title"|"order"|"settings", id }], diagnostics: Issue[], out_duration: {before, after} }`.
  - **Rebase rule:**
    - Our ops are id-addressed and validated against the head, so they can be replayed.
    - If `base_rev < head`, collect the ids changed in `edit_draft_revs` between `base_rev` and `head`.
    - If none intersect the batch's ids, replay on the head (validated as usual) and return `applied` with `rebased_from: base_rev`.
    - Otherwise return `stale_rev` with the conflicts and the current doc.
    - Do **not** copy either `prefer` mode. `file` silently overwrites a user's newer value on the same field, and `editor` silently drops the agent's whole item edit. Both hide the conflict from the person.
    - Agent conflicts must re-read and retry. User conflicts stay strict 409.
    - Clip order is one resource (`kind:"order"`): any `clip.move`, `clip.add` or `clip.delete` touches it, because index-based ops do not commute.

### `verify_timeline` — RO
- **Input [RT]:** `project*`.
- **Output [OBS][S]:** `structuredContent = { id, errors, warnings, issues: [{ ruleId, severity: "error"|"warning", description, itemIds?, trackId?, suggestion }] }`, plus text with a numbered fix per issue.
  - Observed rules: `no-zero-duration-items`, `no-overlapping-clips`, `no-gaps-on-video-tracks`, `clip-exceeds-source-duration`, `audio-visual-duration-mismatch`, `text-legibility-floor`.
  - Its `suggestion` strings are written as the **in-app agent's tool calls** (`edit`, `arrange`, `style`), not the MCP tools' vocabulary.
  - A fully off-screen text (`x: 3000`) was **not** flagged.
- **Rule ids [S]** (13 registered rules plus 2 extra checks):
  - `no-zero-duration-items`, `no-overlapping-clips`, `no-gaps-on-video-tracks`, `clip-exceeds-source-duration`
  - `pending-items`, `orphaned-track-references`
  - `text-legibility-floor`, `text-screen-collision`, `caption-out-of-bounds`, `caption-visibility`
  - `broll-visibility`, `audio-visual-duration-mismatch`, `grade-adjustment-integrity`
  - extras: `keyframe-data` (error) and `unreferenced-virtual-media` (warning, fixed automatically on the next apply)
- **Behaviour [DOC]:**
  - It is the same lint the in-app agent uses.
  - It reads the saved document (apply first when the app is closed).
  - On the CLI it exits 1 when there is an error. It never changes anything.
- **Verdict: ABSORB → `check_draft`** with the same shape. Proposed `Issue = { rule, severity: "warn"|"info", message, ids: [id], src?: [a,b], out?: [a,b], suggestion, fix?: Op[] }`.
  - `fix` is a ready-to-apply op batch **in our own §9 vocabulary**, so the agent can pass it straight to `apply_ops`. This avoids Cardboard's mismatch, where suggestions name tools the MCP caller does not have.
  - Rules in our terms:
    - `line-overruns-clip` (the hold, with `held_s`)
    - `line-audio-failed`
    - `very-short-clip`
    - `zoom-outside-kept-clips`
    - `title-too-long-to-read`
    - `caption-overlaps-zoom-region`
    - `pending-audio` (export waits)
    - `cut-mid-word` (a cut boundary falls inside a word; uses `words`)
  - Severity stays advisory, per our design rule.
  - Return the issues in `get_draft` and `apply_ops`, and also in `DraftView` so the UI can show the same facts. *(changes §10: `DraftView.diagnostics`)*

### `timeline_history` / `undo_timeline` — RO / RW
- **Input [RT]:** `project*`, plus `undo_timeline.rev` (int, optional).
- **Output [OBS][S]:**
  - History: `{ revisions: [{ rev, at, tracks, items, duration }], setAside: [...] | null }`.
  - Undo: `{ restored: rev | null }` ("Nothing to undo"). An unknown rev is `isError` with no outcome code.
- **Behaviour [DOC]:**
  - The last **20** snapshots are kept, one per change from any client. A save that changes nothing adds none.
  - Restoring is itself a save, so it is a new revision and can be undone in turn.
  - **Observed consequence [OBS]:** undo without `rev` *toggles*. The second undo restored the state the first had undone, so there is no multi-step undo without passing explicit revs.
  - Only the timeline is restored; media is left as it is.
  - Set-aside versions are listed with who made them, where and when, for a person to bring across.
- **Verdict:**
  - **ADAPT the semantics; SKIP the agent tool in v1.** Our undo and redo endpoints exist (§10).
  - Take "**undo writes a new rev**" (a memento restore), so CAS, `draft.changed` and the agent's `base_rev` stay linear.
  - But **keep an undo cursor** (position in `edit_draft_revs`) so repeated undo walks back and redo walks forward, avoiding Cardboard's toggle.
  - *(changes §10: undo/redo return the new `rev` plus `can_undo`/`can_redo` in `DraftView`)*
  - If the agent needs to back out its own change, use `revert(to_rev)` as a single op type restricted to revs from the current turn (later).

---

## 4. Perception

The context index (§8) already precomputes most of this. Verdicts focus on what the agent cannot get from the index.

Output shapes marked **[OBS]** were seen on the probe project (§0.2 #22). `look` could not run because the desktop app was closed.

| Tool | Input [RT] | Output [OBS] unless noted | Behaviour | Verdict |
|---|---|---|---|---|
| `probe_media` RO | `project*`, `media*`: id, name, or a path outside the project | `{probeVersion, kind, duration, width, height, frameRate, codec, codecName, pixelFormat, container, hasAudio, audioCodecName, audioCodecTag, bitrate, keyframeGap, rotation}` plus text | offline | **SKIP.** `index.video` has it. |
| `grab_frame` RO | `project*`, `media*`, `at`: number ≥0 = 0, `width`: int >0 | text "name at Ns" plus 1 image; no `structuredContent` | source time; past the end gives the last frame | **SKIP** for the agent. `/context/frames` is 1 fps; the vision subagent's `sample_frames` covers denser frames. |
| `filmstrip` RO | `project*`, `media*`, `count`: int >0 **or** `every`: s >0, `columns`, `tileWidth` | text ("6 tiles, 3x2, one every 1.00s: 0.5s …") plus 1 image; no `structuredContent` | evenly spaced, left to right then down; CLI also has `--at` lists | **ABSORB** into the vision subagent: `filmstrip(src: [a,b], count?: 2..24, every?: s, columns?: int, tile_w?: px) → image + [t]`. Many frames for one VLM call. Not exposed to the main agent. |
| `waveform_image` RO | `project*`, `media*`, `width`, `height` | 1 image | default 1600 px wide | **SKIP.** |
| `waveform_levels` RO | `project*`, `media*`, `points`: int 1–2000 (CLI default 200) | `{duration, step, peaks[], rms[]}` (0–1); the silent gap reads as 0 | offline | **ADAPT (index)**: add per-second `rms` (and `peak`) to `index.timeline[t]`, so the agent can tell non-speech sound from silence. Plain code. No tool. |
| `detect_silence` RO | `project*`, `media*`, `thresholdDb` ≤0 (default −30), `minDuration` >0 (default 0.5) | `{thresholdDb, minDuration, duration, ranges:[{start,end}]}`; it found the probe's 2 s gap at 2.0–4.0 s | offline; also takes paths | **ADAPT (index)**: `index.silences: [{start,end,db}]` at fixed mechanical thresholds. The agent decides what to cut. |
| `detect_scenes` RO | `project*`, `media*`, `threshold` 0–1 (default 0.4) | `{threshold, duration, cuts:[s]}`; it found the cut at 3 s | offline; cached per media and threshold [DOC]; 100 min of 1080p took 80 s and was handed off as a job | **SKIP.** `scenes` and `change` already exist. |
| `measure_loudness` RO | `project*`, `media*` | `{integratedLufs, rangeLu, truePeakDbtp, meanDb, maxDb}` | offline | **SKIP** for the agent. It is a render-time normalization step in plain code (target about −14 LUFS for platforms; Cardboard's docs give the same target). |
| `transcribe_media` RW (cache) | `project*`, `media*`, `format`: `text`\|`words`\|`json`\|`srt`\|`vtt` (default `text`), `language` (BCP-47), `force`, `timeline`, `from` ≥0, `to` >0 | paged text (about 60 k), with `structuredContent = { mediaId, language, words: count, next }`, or with `timeline:true` `{ words, next }` | the only transcription path; cached in the bundle for the editor; online and billed unless cached; `timeline:true` maps words through the clips, dropping words outside any clip | **SKIP** (preprocess owns STT). **But take `timeline:true`** (below). |
| `search_transcript` RO | `project*`, `phrase*`: string ≥1 | `{ phrase, transcribed, source: [{mediaId,fileName,start,end,text}], timeline: [{start,end,text,itemId,mediaId}] }` | ignores case and punctuation; never transcribes | **ADAPT → `find_speech`** (below). |
| `look` RO | `project*`; `at`: number ≥0 **or** 1–24 numbers; `range`: [from,to] with `every` (default 1); `format`: `png`\|`jpeg` (default png); `width`: int ≥16; `sheet`: bool (default false); `stats`: bool; `reference`: media or path; `compare`: bool | [S][DOC]: up to 12 images, or 1 contact sheet; text rows per frame; color stats when asked. **[OBS]: with the app closed it was `isError`, "not running", no outcome code.** | **composited output frames** at export size (1920×1080 for 16:9); the running app renders them without changing the user's view, or a headless render from the bundle; at most 240 frames per call; a failing graphic is named and those frames render without it | **ADAPT → `render_still` becomes `look`** (below). |

**`look` (replaces `render_still`)**
- **Proposed contract:** `look(out_t?: number | number[1..12], range?: [a,b], every?: s, sheet?: bool=false, width?: 320..1280) → { frames: [{ out_t, src_t, clip_id, image }] } | { sheet: image, cells: [{ out_t, src_t }] }`.
- It is rendered from the PlaybackPlan with the same effect math the export uses (§15 golden vectors), so zoom, background, captions and title cards are what the export will show.
- Cardboard's `look` and `preview` from the installed `cb` depend on the **desktop app running** [OBS]. Ours must render server-side in the worker (ffmpeg plus the shared effect math) with no client present. That is an advantage to keep.
- Keep at most 12 images, with downscaling noted. The agent needs a "does this whole section look right" check after placing zooms and titles.
- `stats`, `reference` and `compare` exist for colour grading. **SKIP** them.

**`find_speech` (adapted from `search_transcript`)**
- **Proposed contract:** `find_speech(phrase: string) → [{ src: [a,b], text, utt_id, kept: bool, out: [a,b] | null, clip_id | null }]`.
- The agent can filter `words` in code mode, so the value is the **source→output mapping**, computed in code by the same PlaybackPlan function.
- Also expose `map_time(src_t | out_t) → { src_t, out_t | null, clip_id | null }`. This is what resolves "the line at 0:42 of the video".

---

## 5. Audio and voice

### `generate_voice` — RW, paid
- **Input [RT]:**
  - `project*`
  - `text*`: string ≥1. Audio tags such as `[whispers]` are allowed. The hosted service caps text at **25,000** characters [S].
  - `voice`: an ElevenLabs id or the exact name of an account voice; default the most recent one
  - `speed`: number **0.5–2** (natural at about 0.9–1.1 [DOC])
  - `stability`: 0–1, which **snaps to 0, 0.5 or 1** (creative, natural, robust)
  - `style`: 0–1
  - `language`: BCP-47
  - `targetDuration`: s >0, with a service cap of 1800 [S]
  - `start`: timeline s ≥0, default after the track's last item
  - `track`: default the first audio track or a new "Voiceover" one
  - `name`
- **Output [DOC][S]:** `{ id, status, mediaId, itemId, path, voice, durationSeconds, credits, transcriptStored }`.
- **Behaviour [S][DOC]:**
  - It **places a pending `<audio>` first**. The placeholder's length is `targetDuration`, or an estimate: words at about 150 wpm (language-dependent), plus an allowance for tags, divided by speed.
  - It then calls the hosted voiceover, fills the same item, and **stores the word timings as the media's transcript**. Captions and search then work without transcription.
  - On failure the pending item is marked failed with the reason.
  - `targetDuration` is sent to the service, which nudges the pace toward the slot. The fit is not exact.
  - The service request also accepts **`previousText` / `nextText`** (≤ 5,000 characters each) for continuity across adjacent lines [S]. The MCP tool does not expose them.
- **Related docs:** `voice` (writing for speech, voice choice, failure messages), `audio-reuse`.
- **Verdict: ADAPT → `speak_test` and line audio.**
  - **Proposed contract:** `speak_test(text, voice_id, speed?: 0.7..1.3) → { dur, words_per_s, key, cached: bool }`. The cache key includes speed.
  - **EditDoc:** add optional `Line.speed` (default 1.0, range 0.7–1.3), so the agent and the user can tighten a line without rewording. *(changes §7/§9 and §10 payloads: `line.set` / `line.add` accept `speed`; `LineView.audio` unchanged)*
  - Our OpenAI TTS supports speed natively.
  - Pass the neighbouring line texts as context to the TTS call where the provider supports it (as instructions), as Cardboard's service does with previous and next text. This is plain code and not payload-changing.
  - Keep the pending-then-ready model we already have (`voice_clips.status`), and use the same words÷rate estimate for holds while audio is pending (§7 rules already say this).

### `list_voices` — RO
- **Input:** `ownedOnly?: bool`.
- **Output:** `{ voices: [{ id, name, source: "owned"|…, … }] }` plus a text table.
- **Verdict: ABSORB** as is. It maps to `list_voices()` / `GET /voices`, so keep `{ id, label, hint, sample_url }`.
- `search_voices` and `clone_voice` are **SKIP** for v1.

### `process_audio` — RW, paid
- **Input [RT]:**
  - `project*`, `media*`
  - `workflow*`: `voice-cleanup` | `remove-music` | `split-vocals`
  - `deecho`: bool, default false
  - `from` ≥0, `to` >0 (source s)
- **Output [DOC]:** two new audio assets labelled by workflow: `voice`/`no_voice`, `music`/`no_music`, or `vocals`/`no_vocals`. The run returns its id, duration, credits and track identities. **Nothing is placed.**
- **Behaviour [DOC]:**
  - Only the extracted soundtrack is uploaded, as 44.1 kHz stereo WAV. Video without audio is refused before any upload.
  - A range is at most **10 min**; without one, the whole source is processed if it fits.
  - The cost is about 1 usage credit per source minute, in 0.01 steps, with both outputs in one charge.
  - **Every rerun is billed again.**
  - An excerpt's output starts at source time 0. The agent must mute the original to avoid doubled audio.
- **Verdict: SKIP for v1, record as a gap.** For `voice.mode = original` with a noisy room, a cleanup pass is a real feature. In our terms it is a preprocess option or render option such as `audio: { denoise: bool }` in EditDoc, done in plain code (a provider call, or ffmpeg `afftdn`/RNNoise). It is not an agent tool.

### `generate_music` / `generate_sfx` / `search_music` / `search_sfx` — SKIP
These cover generated or stock music and sound effects. Worth noting for later: `generate_music` has `auto` sections, quiet under speech (from cached transcripts) and energy elsewhere.

---

## 6. Captions

### `caption_from_transcript` — RW (preview vs apply)
- **Input [RT]:**
  - `project*`
  - `wordsPerCaption`: int **1–12** (default 5 [DOC])
  - `preset`: a caption preset id; an unknown id is refused [S]
  - `language`
  - `trackName` (default "Captions")
  - `apply`: bool
- **Output [S]:**
  - Without `apply`: `{ captions: n, track: "<JSX>" }`, or "No speech found on the timeline". The timeline is not changed.
  - With `apply`: `{ captions, applied, rev, conflicts, diagnostics, summary }` and `isError: !applied`.
- **Behaviour [DOC][S]:**
  - Words are mapped **through the timeline clips** (start, in, out, speed), then grouped into captions.
  - Each `<caption>` item carries `captionText` and `captionWordTimings`, so the editor can restyle and retime it. A transcript of any clip not yet cached is made, which is billed.
  - The track must come **first** to draw on top. `apply` places it there.
  - The docs advise reviewing names and homophones after applying, then running `verify` and `look`.
- **Related docs:** `synced-captions` (preset gallery image, flow), `audio` (Captions).
- **Verdict: ADAPT; keep captions derived** (§7).
  - Our derived model is better for a cut-heavy editor: captions re-time automatically when clips move.
  - Gaps against Cardboard:
    - **(a)** No words-per-caption control. Add `captions.max_words: 1..12` (default 5).
    - **(b)** There is no way to fix a misheard word in `original` mode. Add `transcript_fixes: [{ src: [a,b], text }]`, an override keyed by source span that applies to captions and `find_speech`. A new op `transcript.fix`.
    - **(c)** Preview vs apply is already covered by `apply_ops(dry_run)`.
  - *(changes §7/§9 payloads: `captions.max_words`, `transcript_fixes`, the `transcript.fix` op)*

---

## 7. Effects-as-data model vs our EditDoc

### 7.1 Cardboard's element model [DOC: `source`, `timeline.d.ts`]

| Element | Track kind | Content | Specific attributes |
|---|---|---|---|
| `<timeline>` | — | — | `aspect`: `16:9 4:3 3:4 9:16 1:1 4:5` |
| `<track>` | — | — | `kind`: `video` (default) `audio` `caption` `adjustment` `layout`; `name, locked, visible, muted`. The first track is the top layer; `zIndex` overrides that. |
| `<clip>` | video | `src, start, end` | sound props (below) plus grade props |
| `<image>` | video | `src, start, end` | grade props |
| `<audio>` | audio | `src, start, end` | sound props |
| `<text>` | video | `start, end, textContent` | `fontFamily, fontSize, fontWeight, fontStyle (normal/italic), color, textAlign (left/center/right/justify), lineHeight, letterSpacing, strokeColor/Width, shadowColor/Blur/OffsetX/Y, backgroundColor/Opacity/Padding, textAnimation {preset, …}` |
| `<caption>` | caption | `start, end` | `captionText, captionWordTimings[{word,start,end}], captionSegments[{id,text,startTime,endTime,wordTimings}], captionPresetId, captionPosition (top/center/bottom), captionFontSize/FontFamily/TextColor/HighlightColor` |
| `<code>` | video | `codeComposition {source,width,height,assets?}` or `{template, props, …}` | a TSX motion graphic, pure in `time`; linted on apply |
| `<adjustment>` | adjustment | `start, end` | `adjustmentKind, lutPresetId, lutIntensity` plus grade props; grades the clips on the tracks beneath it |
| `<shader>` | video | `shaderComposition {source|template, params, controls, amount 0–1, fadeIn, fadeOut, region all/subject/background}` | GLSL that redraws everything beneath it |

**Common item attributes (`ItemProps`)**
- `id`: stable, server-assigned when omitted
- `name`
- `start, end`: timeline s
- `in, out`: source s; the default `out` is `in + (end − start)`
- `pending`
- `transform {x, y: px from centre; scale: one factor; rotation; flipX?}`
- `crop {top,right,bottom,left: % 0–100}`
- `opacity`, `hidden`, `zIndex`, `blendMode: string`
- **`keyframeTracks: [{ property: x|y|scale|rotation|opacity|gaussianBlur|borderRadius, keyframes: [{time: s from item start, value}], easing?: linear|ease-in-out }]`**. Easing is per track.
- **`transitionIn/Out: { type: string, duration: s, …options }`**. The type is open; the bundle has no closed enum, and transitions are dropped when the neighbour on the same track is removed [S].
- **`effects: [{ id, type, …options }]`**. The renderer has a catalogue of about 40 stylized effects, such as `duotone`, `glitch`, `vhs`, `pixelate`, `zoom-blur`, `tilt-shift` and `lens-distortion` [S].
- `borderRadius`, `gaussianBlur`
- `captionComposition {mode: front|behind-subject, fallback: front|hide}`
- **Unknown attributes round-trip untouched**, while unknown keys *inside* known objects warn and do nothing.

**Apply-time validation, observed [OBS]**
- Applied silently:
  - transition `type: "bogus-transition"`
  - effect `type: "not-a-real-effect"`, with an arbitrary option
  - `textAnimation.preset: "zzz-unknown-preset"`
  - audio fade easing `"bounce"`
  - `opacity: 5`
  - an unknown attribute `fooBar`
- Warned (`unknown-prop`) but still applied:
  - keyframe property `skew` (the warning lists the 7 animatable properties)
  - keyframe easing `spring` (`linear` or `ease-in-out` only)
  - `transform.wobble`
- Effect on the open vocabularies (§13): **no diagnostic revealed** the transition-type, effect-option or preset lists. The renderer presumably ignores unknown values, but this could not be seen because `look` needs the app.
- For us: closed enums and bounded numbers in Pydantic, rejected with `422 invalid_op` and an index, as §9 already plans. That is stricter, and better.

**Sound props (clip and audio)**
- `volume` 0–200 (100 = unity)
- `muted`
- `audioFadeIn/Out {duration, easing?: linear|ease-in|ease-out|ease-in-out}`
- `playbackSpeed` (1 = realtime)
- `playbackDirection` forward|reverse

**Grade props**
- `colorGrading` sliders: exposure ±2, brightness, contrast, highlights, shadows, temperature, tint, saturation and vibrance at ±100, gamma 0.1–3.
- `colorGrade`:
  - wheels `lift/gamma/gain/offset {r,g,b,y ∈ −1..1}`
  - curves `master/red/green/blue/hueVsSat/hueVsHue/hueVsLum/lumVsSat` as `[x,y]` points
  - `saturation` 0–2
  - `lut {preset | file, intensity, stage input|look}`, with 9 LUT presets
  - `match` (resolved on apply into wheels and curves toward a reference)

**Apply-time resolution**
- `src` paths are ingested.
- `.cube` files are imported.
- `match` is fitted.
- Clips are auto-reframed when dropped into another aspect: centre crop, which does not follow the subject.

### 7.2 Our EditDoc (§7) against it

| Concept | Cardboard | Stepwise EditDoc | Gap / proposal |
|---|---|---|---|
| Time base | timeline s for placement, source s for in and out | **source s on the mezzanine everywhere**; output order = `clips[]` order | Ours is better for a single-source recording. Keep it. |
| Clip | `<clip src start end in out playbackSpeed>` on tracks | `clips[{id, src:[a,b], speed, freeze_s, label}]` | none |
| Ids | server-assigned when omitted | server-assigned, returned | Return `created: {op_index: id}` from `apply_ops` (§3). |
| Placeholders | `pending` items render nothing and block export | line audio `pending`; export waits | Same idea. Surface `pending-audio` in `check_draft`. |
| Zoom | `transform.scale/x/y` + `keyframeTracks` with per-track easing | `zooms[{src, x, y, scale}]`; easing fixed in code (0.4 s ease-in-out) | **Optional `ease_s` (0.1–1.0)** per zoom so the agent can choose snappy or slow. Easing stays code-defined. *(payload)* |
| Pan inside a zoom | keyframes on x/y | none | Later: `zooms[].path: [{t, x, y}]`. Not v1. |
| Transitions | `transitionIn/Out {type, duration}` | none (hard cuts) | **Add `clips[].transition_in: {type: "cut"|"fade"|"dip", dur: 0.1..1.0}`**; the first clip has none. Small, high-polish win. *(payload)* |
| Crop | `crop` % per edge | none | **Add `effects.crop: {x,y,w,h}` 0..1** for the whole video (hide browser chrome or a tab bar in a tab recording). *(payload)* |
| Blur / redaction | `gaussianBlur` + keyframes, `effects[]` | none | **Add `effects.blurs: [{id, src:[a,b], rect:{x,y,w,h}, strength}]`**: privacy redaction of emails, keys and names. Very relevant to screen recordings; the vision subagent can propose regions. *(payload; new ops `blur.upsert/delete`)* |
| Text overlays | `<text>` anywhere, rich styling + animation preset | `title_cards` at start or end only | **Add `effects.callouts: [{id, src:[a,b], text, x, y, style}]`**: a short label at a moment ("Click Invite"). Styles as an enum defined once in `contracts/effects.py`. *(payload)* |
| Captions | items with word timings, preset, position, colors | derived; `enabled, style, position` | `max_words`, `transcript_fixes` (§6). *(payload)* |
| Audio level | `volume` 0–200, `muted` | implied by `voice.mode` | **Add `audio: {source_gain_db: −20..+10, narration_gain_db, normalize: bool=true}`**. Normalize to about −14 LUFS in render (code). *(payload)* |
| Audio fades | `audioFadeIn/Out` + easing | none | **Mechanical, in code:** a 10–30 ms micro-fade at every cut, with no field. Optional `clips[].audio_fade_s` later. |
| Speed | `playbackSpeed` (+ reverse) | `speed` 0.5–4, `freeze_s` | none (reverse is irrelevant) |
| Color | sliders, wheels, curves, LUTs, match | none | **Skip.** Screen recordings need no grading. |
| Background and padding | via layout and transform | `background {enabled, fill, padding, radius}` | none (ours is purpose-built) |
| Cursor | none (no cursor data) | `cursor {highlight, smooth}` + `input_events` | Ours goes further. |
| Motion graphics / shaders | `<code>` TSX, `<shader>` GLSL | none | **Skip** (an anti-goal for v1: "nothing fake"). |
| Unknown fields | round-trip untouched | Pydantic strict | Keep strict: the API, not a file, is the contract. |

---

## 8. Output

### `preview` — RW
- **Input [RT]:**
  - `project*`
  - `out`: .mp4 path, default `cache/preview/latest.mp4`
  - `fast`: bool. `false` draws every frame on the canvas.
  - `phone`: bool, 480p
- **Output [DOC][S]:** `{ path, inProject, bytes, duration, segments, rendered, renderedSeconds, audioReused, fastPathSegments, timings{planMs,renderMs,audioMs,muxMs,totalMs} }`. A long first render answers "still rendering, call again".
- **Behaviour [DOC]:**
  - It renders 720p at 30 fps from proxies on the local machine, without the app.
  - The timeline is cut into **segments of ≤1.5 s at cuts**, cached, and only changed segments re-render. A ripple edit re-renders only around the edit when it shifts the rest by whole frames.
  - Segments from the last two previews are kept, so an undo is cheap.
  - The file is replaced atomically.
  - Plain cuts and overlays take an ffmpeg fast path.
  - Pending items render as nothing.
  - It is only available in the standalone `cb`.
- **Observed [OBS]:** with the desktop app closed, the installed `cb`'s `preview` failed at once (`isError`, "Cardboard is not running…", no outcome code), so the 200 s hand-off and segment reuse were **not observed**.
- **Verdict: SKIP as an agent tool.** Our preview is the browser playing the mezzanine through `PlaybackPlan` (§15), so no render is needed.
  - **Take the segment cache for exports later:** cache rendered units by `(unit spec hash, effects hash)`, so re-exporting v3 after v2 reuses unchanged units. This lives inside the render job, so no payload change.

### `export_video` — RW
- **Input [RT]:**
  - `project*`, `out*`: .mp4/.webm/.mov/.mkv
  - `resolution`: `720p|1080p|4k`
  - `frameRate` >0
  - `format`: `mp4|webm|mov|mkv`
  - `quality`: `very low|low|medium|high|very high`
- **Output [S][DOC]:**
  - A job after 5 s.
  - The result is the export record with `isError` unless it completed: `{ jobId, state, progress, status, out, error?, logPath?, startedAt, finishedAt? }`, or `{exportId, status, downloadUrl, …}` for cloud exports.
- **Behaviour [DOC]:**
  - **One export per project at a time**; a second one fails with "already running".
  - Plan rules refuse before rendering (4k needs a higher plan; the lowest plan has 3 exports), and the docs say not to retry at the same size.
  - Each export keeps a diary log, and a failure message ends with the log path.
  - The description steers the agent *away* from exporting to check an edit (use `look` and `verify`).
- **Verdict: SKIP as an agent tool** (export is a user action; D2). Take two things for §10:
  - `render.failed.error` should be `{ code, message }` with codes such as `plan_limit | source_missing | encoder_failed | cancelled`. *(payload)*
  - Renders are **single-flight per (version, preset)**, which our unique index already gives us.

---

## 9. App context

| Tool | Input [RT] | Output | Verdict |
|---|---|---|---|
| `app_context` RO | `project?` (default: the active tab) | `{ running: false }`, or `{ running: true, …tabs, project, route, playhead, playing, duration, aspect, selection, zoom, track/item counts, exporting }` [S][DOC] | **ADAPT → chat message metadata** (below). |
| `screenshot` RO | `project?` | the app window as an image | **SKIP.** |
| `open_in_app`, `seek`, `play`, `pause` | `project`, `focus` / `seconds` ≥0 | `{…}` from the app's RPC; when the app is closed, CLI exit 3 or a tool error | **ADAPT `seek` → `focus` event** (below). The others are **SKIP**. |

**Chat message metadata (from `app_context`)**
- The agent never asks what the user is looking at; the client sends it with the message.
- `POST /chats/{cid}/messages` gains `view: { playhead_out_t: number, selection: Mention[], panel?: "script"|"media"|"voice"|"captions"|"style" }`.
- The server resolves `playhead_out_t` to `{src_t, clip_id}` and adds it to the user turn as text.
- *(changes §10 payload)*

**`focus` event (from `seek`)**
- The agent can bring the user's playhead to what it changed.
- Proposed tool `focus(out_t | id)` emits a live chat event `ui_focus { out_t, id? }`. The client may follow it, unless the user is scrubbing.
- *(new §10 event type)*

---

## 10. Agent guidance strategy [RT][DOC][S]

Cardboard spreads guidance over five layers:

1. **Server `instructions`.** One rule only: the job hand-off.
2. **Tool descriptions.** They are short, but each one carries the single pitfall for that tool. For example:
   - transcription and captions say they are "the only way to do this";
   - captions say the first track draws on top;
   - `process_audio` says each rerun is billed again;
   - `export_video` says to use `look` and `verify` to check an edit instead.
3. **The `docs(topic)` tool.** It works offline and has no project or sign-in gate. It serves 27 topics, as 18 commands plus 9 techniques. Topics run 0.8–33 k characters, and an unknown topic returns the list.
4. **The bundle's `AGENTS.md`.** Written into every project, it covers what the files are, the placeholder-first workflow for big edits, how to check work, and the sandbox and consent rules: stay in the bundle, never modify user media, ask and wait when an answer is needed.
5. **An installable client skill** (`cb skills install`), which is the same docs as a Claude Code, Codex or Cursor skill.

**Error text as guidance.** Errors name the fix, for example "Read the timeline again and copy each oldText exactly", and `verify` issues carry a `suggestion`. **Technique docs** encode taste rules, such as `motion-graphics` (anti-"AI look" rules) and `color-grading` (measure, don't guess), and verification loops (`look` sheets after each change).

**For Stepwise**
- We already have the equivalents of layers 2 and 3: Deep Agents skills (`first-draft`, `voice-fit`, `captions`, `zoom-and-cursor`) are progressive disclosure, so a `docs` tool would duplicate them.
- Take from Cardboard:
  - **(a)** one-pitfall descriptions per tool;
  - **(b)** `suggestion` on every `check_draft` issue and every `invalid_op` error, for example "line l3 runs 1.2 s past clip c2: shorten the text, raise `speed`, or extend the clip end to ≥ 52.4";
  - **(c)** a **verification-loop** paragraph in the `first-draft` skill: after placing zooms and titles, call `look(range, sheet)` once.
- Keep the system prompt to role, doc model and "checks are advice".

---

## 11. One line each: skipped tools

| Tool(s) | What it is | Why we skip it |
|---|---|---|
| `sign_in`, `auth_status` | Browser sign-in shared with the app; status with a 30 s wait | Our auth is the HTTP session. |
| `list_projects`, `create_project` | Project library | Videos are ours. |
| `add_media`, `download_media`, `list_media` | Ingest with arrival state (uploading, preparing, local) | `list_media`'s arrival state maps to our `videos.status`. |
| `capture_web_page`, `search_footage` | Web capture and stock search | Out of scope. |
| `generate_video`, `generate_image`, `generation_status` | Generation with pending clips; `generation_status` waits up to 30 s and cancels by removing the pending clip | Out of scope. |
| `matte_media` | GPU matte, cached per stretch; ≤5 min per run | Out of scope. |
| `search_voices`, `clone_voice` | Voice library search; cloning from 30 s–3 min of clean speech, billed once | Later. |
| `generate_music`, `generate_sfx` | Generated audio | Out of scope. |
| Hidden cloud-mode tools [S] | `save_web_document`, `open_web_document`, `run_project_background`, `prepare_subject_mattes`, `read_recipe` / `write_recipe`, `show_preview`; not in the local `tools/list` | Not exercised. `save_web_document` is notable: the **human** web save is strict CAS on `base` revision, answering `saved`, `duplicate` (idempotent re-send) or **`stale` with the current document**, while the **agent** path merges item by item. |

---

## 12. Ranked recommendations

Items marked **[payload]** change §7, §9 or §10 contracts that the parallel agent is writing. Ranked by value against cost. "Phase B" notes say what the runtime observation changed.

1. **Agent `apply_ops` rebases when the edits are disjoint and refuses on same-item conflicts. It never auto-resolves.** The user's `PATCH` keeps strict CAS, which is also Cardboard's human web-save rule.
   - The agent path replays on the head when no id it touches changed since `base_rev`. Clip order counts as one resource.
   - Otherwise it returns `stale_rev` with `conflicts: [{kind, id}]`.
   - **Phase B:** Cardboard's merge is real and fast. But both of its resolution modes hide conflicts:
     - `file` overwrote the person's newer value on the same field;
     - `editor` dropped the agent's whole item edit and replied "No changes".

     So take the rebase, not the `prefer` knob.
   - **[payload]**
     - `409 { code: "stale_rev", rev, conflicts: [{kind,id}], doc: DraftView }`
     - `PATCH` and `apply_ops` success: `{ rev, doc, changed, created: {op_index: id}, conflicts: [], diagnostics }`.
2. **One `Issue` shape, `{ rule, severity, message, ids, src?, out?, suggestion, fix?: Op[] }`.** It is carried in `DraftView.diagnostics` and in the `apply_ops` and PATCH results.
   - **Phase B:**
     - Cardboard's header does **not** carry lint (it said `none` while `verify` found 5 errors).
     - Its `suggestion` strings use another tool surface's syntax.
     - Its apply re-reports warnings for the whole document.
   - So:
     - **(a)** issues come with the doc on every read;
     - **(b)** `fix` is machine-applicable ops in **our** vocabulary;
     - **(c)** write results split `diagnostics` into `introduced` (caused by this batch) and `existing_count`, so the agent reacts only to what it just broke.
   - **[payload]**
3. **`apply_ops(dry_run)` / `PATCH ?dry_run=true`.** It returns the would-be `doc`, `changed`, `diagnostics` and `out_duration`, and writes nothing.
   - **Phase B:** Cardboard's dry-run ids differ from the real apply. Return placeholder ids (`"new:0"`) in dry runs and never persist them.
   - **[payload]** (query flag plus response)
4. **Chat messages carry `view: { playhead_out_t, selection: Mention[], panel? }`.** This resolves "cut this" and "here" without asking (we have no `ask_user`). **[payload]**
5. **EditDoc additions for screen recordings:**
   - `effects.blurs[]` for redaction, and `effects.crop`
   - `clips[].transition_in {type: "cut"|"fade"|"dip", dur}`
   - `effects.callouts[]`
   - `audio {source_gain_db, narration_gain_db, normalize}`
   - `captions.max_words`
   - `Line.speed`
   - `zooms[].ease_s`

   Each comes with its op and mechanical bounds.
   - **Phase B:** Cardboard accepts open strings and out-of-range numbers silently. Keep ours **closed enums with bounds**, rejected as `422 invalid_op`.
   - **[payload]** Reserve the field names now, even if v1 ships only some.
6. **Undo and redo walk a cursor; each step writes a new rev.**
   - **Phase B:** Cardboard's undo without a rev **toggles** between two states, because restoring appends a snapshot.
   - **[payload]** Undo and redo return the new `rev`, and `DraftView` gains `can_undo` and `can_redo`. Undo moves the cursor; a fresh edit truncates redo.
7. **One durable, idempotent `Job` shape** (`{id, kind, status, pct, message, started_at, finished_at, error:{code,message}}`) for renders, voice and preprocess.
   - It appears in `GET` responses and SSE, with typed `render.failed.error.code`, and a typed `not_cancellable` when cancel cannot stop the work.
   - **Phase B:** Cardboard's protocol works as read (40 s hand-off, idempotent re-reads, `firstEnd`), but jobs die with the process and some job errors have no `_meta`.
   - **[payload]**
8. **Every error carries a `code`.** Phase B found Cardboard failures with no outcome code: app not running, unknown rev, unknown job, missing media. **[payload: error envelope rule in §10 conventions]**
9. **`look(out_t | out_t[] | range+every, sheet, width)` replaces `render_still`.**
   - It renders up to 12 output frames, or one contact sheet, server-side from the PlaybackPlan with the shared effect math.
   - **Phase B:** Cardboard's `look` needs the desktop app, while ours needs no client.
   - **[agent tool; no HTTP payload]**
10. **Source↔output time mapping in code:** `map_time` / `find_speech`, and `out` spans next to `src` in tool results. **[agent tool]**
11. **The vision subagent gets `filmstrip(src, count|every)`**: one tiled image with labelled times. **[agent tool]**
12. **Index enrichment in plain code:** per-second `rms`/`peak` and `silences[]`.
    - **Phase B:** the shapes `{duration, step, peaks, rms}` and `{ranges:[{start,end}]}` are a good model, and they are cheap: milliseconds on short media, about 80 s for scene detection on 100 min of 1080p.
    - **[no payload; §8 index schema only]**
13. **Guidance:**
    - one-pitfall tool descriptions;
    - a `suggestion` plus `fix` on issues and errors;
    - a verification-loop step in the `first-draft` skill;
    - tool activity labels.

    **[no payload]**
14. **Later, inside the render job:** a unit render cache for fast re-exports, and `audio.denoise` for original-voice mode. **[no payload now]**

## 13. Could not determine

- **Composited rendering.** `look` and `preview` need the desktop app running; it was not opened, by scope. So these were **not observed**:
  - the effect of the effects attributes on pixels;
  - whether unknown transition or effect types render as nothing;
  - the preview's segment reuse and its 200 s hand-off.
- **Open vocabularies.**
  - The transition `type` list, the `effects[]` option schemas and the `textAnimation` preset list were not revealed: apply accepts any value without a diagnostic.
  - Caption preset ids are validated only by `caption_from_transcript`, which is paid and was not called.
- **REA gaps:**
  - REA did not resolve the `structuredContent` / `cardboard/outcome` key flows, the `applyEdits` method dispatch, or the edit-failure reason literals (`ambiguous-target`, budget-limited).
  - Those facts rest on [S] plus [OBS].
  - `chunk-URCQDJPV.mjs` needed a separate run because of the parent result budget.
- **`verify` thresholds** beyond the observed 16 px legibility floor on a 1080 px canvas, and the logic of the rules that did not fire (`text-screen-collision`, `caption-*`, `broll-visibility`, `grade-adjustment-integrity`, `pending-items`).
- **Progress notifications.** None were seen. Which tools report progress (export, presumably) was not observed.
- **The exact `app_context` field schema** (app-control tools were out of scope).
- **The hold-check refusal path** (`held`, `taken_over`, `stale_version`, set-aside versions) needs a second editor holding the project, so it was not exercised. History showed "No set-aside versions".
- **The hidden cloud-mode tools**: only their registration and save outcomes were read.
