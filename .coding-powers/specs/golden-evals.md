# Spec: golden eval set for the Stepwise agent

Status: draft for the owner, 2026-11-20. Measures whether an agent change makes the
rendered video better. Scoring follows Timeline-Bench (arXiv 2609.35143). The real
cases come from GUIDE (`kixlab/GuideBench`, CC BY 4.0). This harness is also how
scene-paced narration's C4 (careers replay) gets a real render: a local file is a case.

## Why

Stepwise cuts pauses, filler and retakes, writes narration, and renders a shorter
video. The bar is a cleaned, professional video that saves the viewer time, with
audio and video in sync. The last bad render held one frame for about 8 s and another
for about 15 s while the narration kept going. Nothing measures that yet, and every
judgment so far is one recording.

## Non-goals

- Changing agent behavior. A seam adapter that only substitutes storage or skips Redis
  is in scope. A change to prompts, checks, or the graph goes back to the owner.
- Failing a single case on a model judge. GEval is an average over the set.
- Putting the harness in CI, or committing video, renders, or provider keys.
- Building the generated (Playwright) set in this spec's lanes. It is designed below
  and waits until the GUIDE set has a baseline.
- Tuning the agent from the baseline. The first full run is a measurement.

## Settled

These are closed. The rest of this doc only fills in how they are built.

1. Four gates, in order: **Delivery**, **Guards**, **Must-haves**, **Quality**.
2. Delivery, guards and must-haves are code. A case passes or fails on those three.
   Quality is three DeepEval GEval scores, averaged across the set and compared
   between agent versions. A GEval score never fails one case.
3. Real set first: 24 GUIDE clips, each 2–4 minutes, spread across the 10 apps.
   24 is the count inside the settled 20–30 band (two or three windows per app).
4. Generated set second, designed here, not built in these lanes.
5. The harness runs preprocess (cached per case), the real graph with real providers,
   `plan_render`, and an ffmpeg render to `out.mp4`.
6. Code lives in `evals/` at the repo root, outside CI. Clips and renders are
   gitignored. Case files, the manifest, and the committed baseline report are not.
7. One report per agent version: pass rate per gate, output ÷ raw length, longest
   freeze, rounds used, and cost, next to the last committed baseline.

GUIDE facts used here are the ones verified on 2026-11-20 in
`docs/plan/evals/agent-prompt.md` (CRLF in `video_urls.csv`, AAC audio, label names,
task briefs).

## Case format

One folder per case: `evals/cases/<case_id>/case.yaml`. The clip is
`evals/data/clips/<case_id>.mp4` (gitignored). `evals/manifest.yaml` lists the case
ids in set order.

```yaml
id: figma-042-480          # <app>-<video_id>-<start_s>
source:
  kind: guide              # guide | file
  video_id: "042"
  url: https://.../042.mp4 # guide only; \r already stripped
  start_s: 480             # on the full video
  end_s: 660
  license: "KIXLAB GuideBench, CC BY 4.0, https://huggingface.co/datasets/kixlab/GuideBench"
  # kind: file uses path: (gitignored) and omits url/video_id/start_s/end_s
intent: "A short walkthrough of the task in the brief."
voice: ai                  # ai | original
fix_options:               # product defaults; every GUIDE case uses these
  pauses: true
  filler: true
  retakes: true
  slow_parts: true
must_go:                   # clip seconds. Waiting and Monitoring, plus filler/restarts
  - [12.0, 28.5]
must_keep:                 # clip seconds. Performing Actions and Assessment
  - [40.0, 71.0]
must_say:                  # phrases that should be spoken
  - "export"
notes: "Cut the spinner; keep the export finishing."
```

Times in `must_go` and `must_keep` are on the **clip**, whose zero is `start_s` of
the full video. Labels that this spec does not score (Frustration, Debugging,
Exploration and Decision-Making, Ideation and Planning, Task Understanding and
Preparation, Seeking External Help) never become a must-go or a must-keep.

A `guide` case is invalid with an empty `must_go` or an empty `must_keep`. A `file`
case may leave all three lists empty: delivery and guards still run, and the
must-have gate passes vacuously. That is the careers replay (C4). C5 (a signed-in
review in the app) stays outside this harness.

Every GUIDE case in the first set uses `voice: ai`. The freeze this harness exists
to catch is an AI-voice hold. `original` stays a legal value for a later case.

## Clip selection

Inputs, after `hf download kixlab/GuideBench --repo-type dataset --exclude "*.mp4"`:

- `videos/video_urls.csv` — strip `\r` from each URL before requesting it.
- `annotations/1_taxonomy_annotations.json` — `{video_id, start_time, end_time, label}`.
- `transcriptions/transcripts_<video_id>.json` — `{start, end, sentence}`.
- `tasks/<App>_<Group>_Task_<N>.md` — the brief. The app name is the prefix of the task file that cites the video; if a video is in more than one task file, use the first app in sorted order and record it on the case.

Window search, per video:

1. Candidate windows are 150 s long, stepped every 30 s, clipped to the video. Keep a
   window only when it is at least 120 s. If the best 150 s window still lacks either
   side of the mix below, try 180 s, 210 s, then 240 s, same step.
2. **Wasted** = overlap with *Waiting and Monitoring*. **Work** = overlap with
   *Performing Actions* plus *Assessment*. Keep windows where both are at least 20 s.
3. Score = wasted seconds × work seconds. One winner per video.

Set building: walk the 10 apps in sorted order and take each app's best remaining
video-window until every app has 2, then continue until the set has 24 or the videos
run out. A video with no eligible window is skipped. If an app cannot fill 2, the
set still stops at 24 and the report names the short apps. The owner sees that list
before the full run.

Cut with ffmpeg from the URL (seek, then decode), scale to 1080p
(`scale=-2:1080`), H.264 + AAC, into `evals/data/clips/<case_id>.mp4`. Do not
download the full 4K file first.

### Drafting must-haves

Code proposes candidates; one `gpt-6-luna` call per case turns them into the lists
the yaml stores. The owner spot-checks 3 or 4 cases before the full run.

Candidates, already shifted onto the clip:

- **must_go:** each *Waiting and Monitoring* overlap, plus a transcript sentence that
  repeats the previous sentence's first four words, plus a sentence shorter than 0.4 s.
- **must_keep:** each *Performing Actions* or *Assessment* overlap.
- **must_say:** distinctive terms from the task brief's title and first paragraph
  that also occur in the clip's transcript. The model may drop a term that is only
  a filename or a URL.

The model may merge overlapping spans and drop a candidate that is clearly the wrong
label. It may not invent a span outside the candidates. The saved yaml is what the
gates read. The candidate dump is written beside the case as `candidates.json` so a
spot-check can see what the model changed. `candidates.json` is committed with the case.

Drafting 24 cases is about a cent at Luna's published text rates (see Cost). It is
part of writing the cases, not part of the agent run.

## How a must-have is checked

`plan_render` returns `Unit`s. Each `Piece.src` is a span on the **clip** (the
mezzanine is the clip). Piece order is the output order. Freeze time sits at the end
of its piece and does not reveal a new source time.

```text
out = 0
for unit in units:
    for piece in unit.pieces:
        record (piece.src, out_start=out, out_end=out + piece.seconds)
        out += piece.seconds
```

A source span **plays** when some recorded `piece.src` overlaps it by more than one
frame (`1 / fps`). Overlap is on source time, so a sped-up keep still counts.

- **must_go** fails when any listed span plays.
- **must_keep** fails when a listed span's overlap is under `min(0.5 s, half the span)`.
- **must_say**, `voice: ai`: every term is a case-insensitive substring of the
  concatenated script block texts. `voice: original`: every term is a substring of
  the source words whose midpoint lies inside a playing span.

The same `plan_render` arguments the renderer uses are the ones the map uses:
`voice`, the mezzanine `fps`, and `clip_seconds` taken from the clip sidecars
`media.render` already reads. The map is recomputed in the metrics lane by calling
`plan_render` again. It is pure.

## Gates

A later gate still runs when an earlier one fails, so the report shows every number.
The case's pass bit is the first failing code gate. Quality never sets that bit.

### Delivery

On `out.mp4`, via ffprobe:

- a video stream and an audio stream exist;
- duration is finite and at least 5 s;
- duration is at most the clip duration plus 5 s.

Missing file, probe error, or `to_output` raising (no script, or no renderable plan)
is a delivery failure. The harness still records the exception.

### Guards

| Guard | Fails when |
|---|---|
| Frozen frame | The longest `Piece.freeze_s` from those units is over `MAX_HOLD_S` (1.0 s, `runs/holds.py`). This is the same number `hold_bounded` uses. A still screen the camera actually recorded is not a freeze. |
| Dead air | ffmpeg `silencedetect` on the output audio finds a silence longer than 5 s (noise floor −40 dB). |
| Loudness | Integrated loudness (ffmpeg `ebur128`) is outside −26 to −14 LUFS, or true peak is above −1 dBTP. The band is wide on purpose: TTS is not mastered to broadcast −23 LUFS, and a tight band would fail every case. |
| Repeated phrase | For `voice: ai`, any 5-word phrase or sentence repeats inside a block (`checks.no_repetition`) or the same 5-word phrase occurs in two blocks. Original voice skips this guard. |

The report also prints the longest run of identical frames from ffmpeg `freezedetect`.
That number is not a gate. A static page would fail it, and the product's hold check
would not.

The harness renders whenever `to_output` returns a plan, including when code checks
failed. The product would block approval on those checks. The report has a separate
`would_block` boolean (any failed check on the draft). It does not replace the file
gates: the question is what the picture does, and a blocked plan can still be rendered
here so the freeze is a number.

### Must-haves

The three checks in the previous section. Empty lists on a `file` case pass.

### Quality

Three `GEval` metrics, judge model `gpt-6-luna` (not the agent's `gpt-6-sol`
reviewer). Each case that produced a script is scored. Delivery failures are left
out of the mean. Guard failures stay in, so a frozen video can still show whether
the words were good.

The judge's input is the `plays` rows (block id, scene heading, line, clip seconds,
picture seconds, hold seconds), the case `notes`, and the clip transcript. The
actual output is the script text. There is no expected script.

| Metric | Criterion |
|---|---|
| `picture` | Each line describes the picture in its own row. A line about another row scores down. |
| `natural` | The narration sounds like a person explaining the task, not a stack of labels. |
| `invented` | Numbers, names, UI labels and outcomes appear in the transcript or the scene text. A claim in neither scores down. |

The set score for a metric is the unweighted mean of its case scores. Comparison
across versions uses those three means only.

DeepEval is a library call from the report script. It is not a pytest gate, and
results are not sent to Confident AI. `deepeval` is an optional uv group `eval` on
the backend project so `uv sync --frozen` (CI) does not install it. Lane C owns that
group and the lockfile change. The metrics module lives under `evals/`, which
backend pyright and pytest do not include.

## Report

`evals/reports/<git-sha>.json` plus a short markdown twin with the same numbers.
`evals/reports/baseline.json` is the committed HEAD report (step 4 of the prompt
writes it). A run prints deltas against `baseline.json` when that file exists.
Replacing baseline is a commit, not something the script does.

Per case: case id, pass bit, first failed gate, delivery / guards / must-haves
detail, `would_block`, output seconds, raw seconds, output ÷ raw, longest
`freeze_s`, freezedetect seconds (diagnostic), rounds per node, provider calls by
model, estimated USD.

Aggregate: pass rate per code gate, mean output ÷ raw, the worst freeze, total
rounds, total USD, and the three quality means. The markdown names the three worst
cases (lowest gate, then longest freeze) and one line on what failed.

`evals/reports/smoke.json` is gitignored.

### Gitignore

```
/evals/data/
/evals/renders/
/evals/reports/smoke.json
/evals/.venv/
```

## Cost

Published OpenAI rates used here (2026-11-20, standard short context,
<https://developers.openai.com/api/docs/pricing>):

| Model | Rate |
|---|---|
| `gpt-6-luna` | $0.10 / 1M input, $0.50 / 1M output |
| `gpt-6-sol` | $2 / 1M input, $10 / 1M output |
| Whisper (`whisper-1`) | $0.006 / minute |
| `gpt-4o-mini-tts` | $0.60 / 1M text input, $12 / 1M audio output |

Gemma is whatever `GEMMA_BASE_URL` bills. This doc does not invent a dollar rate.
The report counts Gemma calls and their latency and leaves Gemma USD blank.

`CallLog` has no token counts (`units` and `cost_usd` are still null in the app).
The harness wraps the HTTP transport and sums `usage` on JSON responses. USD is
`usage × the table above`. A response with no usage (Gemma, or a transport that
hid it) counts as a call and adds no dollars. TTS audio tokens fall out of the
same usage field; until a response is seen, budget $0.05 per case for speech.

Happy-path OpenAI estimate for one 3-minute AI case, checks passing on the first
try. Token sizes are assumptions, replaced by measured usage on the smoke run:

- Whisper, 3 min, once: $0.02. Cached with preprocess after that.
- Luna, four calls (transcript, script, editor, spots), ~6k in + 1k out each: about $0.01.
- Sol reviewer, two calls (script and edit), ~12k in + 1k out each: about $0.08.
- TTS: about $0.05 until usage says otherwise.
- One case, first time: **about $0.16**. Later runs skip Whisper.

A retry of both reviewed stages is another Sol pair, so a hard case is about $0.25.
The graph caps a stage at 3 attempts. An upper bound used for the ask is $0.40 per
case of OpenAI, Gemma excluded.

| Run | Cases | OpenAI, rough |
|---|---|---|
| Case drafting | 24 Luna calls | under $0.05 |
| Smoke | 2, full pipeline | under $1 |
| Full set, happy path | 24 | about $4 |
| Full set, upper bound | 24 × $0.40 | about $10 |

Quality judging adds 3 Luna calls per scored case, well under $1 for the set.

The owner is asked before the 2-case smoke, with this table, and again before the
24-case run, with the smoke's measured USD in place of the guess. Case drafting
(about a cent) proceeds with lane A.

## Generated set (design only)

Same `case.yaml`. `source.kind: file`. Playwright drives a public site and records
the tab. The project learning applies: use full Chromium
(`channel: "chromium"`), not the headless shell, or `getDisplayMedia` never fires.

A TTS voice reads a planned narration that already contains the flaws the gates
should catch: a pause over 5 s, a sentence said twice, a line that describes the
next page, and a term that is not on the page. Those become `must_go`, a repeated
phrase, a picture-miss, and a must-say that the cleaned video is still required to
speak (a term that *is* on the page). The point of this set is that the labels are
known exactly, which GUIDE labels are not.

Build it only after the GUIDE baseline exists. No lane below owns it.

## Seams

The harness does not import `app.main`, `app.pipeline.worker`, or call
`agent.run.run`. That function publishes progress on Redis; a down Redis waits
instead of failing, and the eval has no queue.

Checked against the code on 2026-11-20. No production edit is required. If step 2
finds a call that really needs one, that edit is its own lane and stops for the
owner before it lands. Nothing in this table is a behavior change.

| Step | Entry point | Adapter |
|---|---|---|
| Ids | `RunRef` constructed in memory | Stable `uuid5` of the case id. `status="agent_running"`, `attempt=1`, `mode="review"`. Importing `lifecycle` does not open a pool; the pool is lazy. Never call `advance`. |
| Store | Methods `preprocess` and `render` already call on `GcsStorage` | `evals/harness/store.py`, a directory under `evals/data/store/`. Bucket name `eval-local`, so a URI cannot match the dev bucket `avc-local`. The harness casts it at the `media.preprocess` / `media.render` call. Duck typing: those functions never `isinstance`-check. |
| Preprocess | `media.preprocess(store, run, raw_uri, transcribe=...)` | Transcribe closure calls `bundle.transcribe`, as `MediaEngines.preprocess` does. Cache key is the sha256 of the clip file. A hit restores the store directory and `PreprocessResult` and skips ffmpeg and Whisper. |
| Providers | `providers.bundle.build(settings, frame_reader=store.download_bytes, recorder=..., transport=usage_transport)` | `settings` from `backend/.env` via `get_settings`. The harness never calls `get_pool`. `frame_reader` turns `gs://eval-local/...` JPEGs into bytes for Gemma. `recorder` appends `CallLog`s to the case result. `transport` records `usage`. Reviewer bundle: a second `build` with `openai_chat_model` set to `reviewer_model`, same as the worker. |
| Graph | `initial_state`, `build_graph(checkpointer())`, `invoke`, keep the raw state, then `to_output` | `checkpointer()` is a `MemorySaver`. No Postgres. `speak`, when `voice` is `ai`, is `media.speak_block` on the same store, so render's `ensure_clips` reuses the wavs. `thread_id` is `{run_id}:1`. `on_update` records node names and does not touch Redis. |
| Render | `media.render(...)` then copy the object to `evals/renders/<case_id>/out.mp4` | `clip_seconds` for the map come from the sidecars this call writes. |
| Map | `plan_render(proposal, voice=..., fps=..., clip_seconds=...)` | Called in the metrics lane. Not a second render. |

Store methods the adapter has to implement, because `media.py` and `voice_clips.py`
call them: `mezz_uri`, `audio_uri`, `peaks_uri`, `frame_uri`, `poster_uri`,
`output_poster_uri`, `download_to`, `upload_file`, `put`, `put_bytes`,
`download_bytes`, `exists`, `exists_sync`.

Rounds are the `Attempt` lists on the raw state's `attempts_log`. `to_output`
drops that field, which is why the harness keeps the raw state.

`Proposal` has no version field default the renderer needs beyond what `to_output`
can fill. The harness builds the `Proposal` from the draft with `version=1` and
`issues` taken from the failed checks. Spot choices are not applied. The render is
the agent's own plan.

## Lanes

At most two lanes at once. They share no files. A lane that needs a file it does
not own stops. Format only owned files.

Wave 1 is A and B together. Wave 2 is C, after both have landed. Gates for each
lane, with the backend venv (`cd backend`):

- `uv run ruff check ../evals/<lane paths>`
- `uv run ruff format --check ../evals/<lane paths>`
- `uv run pyright --project ../evals` once `evals/pyrightconfig.json` exists (lane B
  writes it; A and C pass it)
- `uv run pytest ../evals/tests/<lane tests>`

Backend `pyproject.toml` `include` and `testpaths` stay as they are, so CI does not
collect these tests. Do not start the API or the worker. Pytest here does not use
the app database. Lane C's pyright run needs `uv sync --group eval` first.

### Lane A — clips and cases

**Owns:** `evals/cases/`, `evals/manifest.yaml`, `evals/README.md`, `evals/cut/`,
`evals/tests/test_cut.py`, and the gitignore lines for `evals/data/`.

**Steps:** strip CRLF; score windows; write the cut command; draft must-haves; write
`case.yaml` and `candidates.json`; credit GUIDE in the README (CC BY 4.0: name
KIXLAB, the dataset, the license, and the dataset URL).

**Done when:** unit tests pass for CRLF stripping, window scoring on a fixture
annotation file, clip-relative time shift, and rejection of a guide case with an
empty must-list. No network in the tests. The real download and the ffmpeg cuts are
a command the owner runs after approving this doc, not part of the unit gate.

### Lane B — harness and render

**Owns:** `evals/harness/`, `evals/pyrightconfig.json`, `evals/tests/test_store.py`,
`evals/tests/test_map.py`, and the gitignore lines for `evals/renders/`.

**Steps:** the local store; the usage transport; one case runner that calls the
entry points in the seam table and writes `evals/renders/<case_id>/result.json`
(raw state, units, call logs, usage) and `out.mp4`.

**Done when:** the store round-trips a small file under `eval-local`; a fixture
`Unit` list maps source spans to rising output times, with freeze included in the
output length and not in the source span; the runner module does not import
`app.shared.events` or `app.pipeline.worker`. A 2-case smoke is not this lane's
gate. It is the owner's go-ahead after the doc is approved.

### Lane C — gates, GEval, report

**Owns:** `evals/metrics/`, `evals/tests/test_gates.py`, the `eval` dependency
group and the lockfile entries that group adds, and the `smoke.json` gitignore line.

**Must not touch:** `app/` other than `pyproject.toml`'s dependency group and
`uv.lock`.

**Steps:** the four gates; three GEval metrics; the report and the baseline delta.

**Done when:** gate tests pass on synthetic units and on a tiny ffmpeg-generated
mp4 (silent audio fails dead-air and loudness; a one-second tone passes dead-air).
GEval is not called in unit tests. A fake judge returns fixed scores and the report
averages them and refuses to turn a low score into a case failure.

### Smoke and baseline

After the owner approves the spend: two cases, then the report at
`evals/reports/smoke.json`. After the owner approves the full-run figure from that
smoke: all 24, then commit `evals/reports/baseline.json` and its markdown twin.
The baseline write-up names the longest freeze per case and the worst three cases.
No agent change in that commit.

## Builder calls

These are decisions a wrong guess would not reopen the settled list. They are
marked so the owner can reject one without a redesign.

- 24 cases, all `voice: ai`, product-default fix options, `mode: review` on the
  `RunRef` (the human gate is outside the graph; the harness renders the draft).
- Loudness band −26 to −14 LUFS, true peak ≤ −1 dBTP. Dead-air floor −40 dB,
  longer than 5 s. Delivery duration from 5 s up to clip length + 5 s.
- Freeze gate is `Piece.freeze_s`, not pixel `freezedetect`.
- Render even when checks fail; record `would_block` beside that.
- Quality judge is `gpt-6-luna`.
- Gemma dollars stay blank.
- Case-drafting model spend (about a cent) does not wait for a separate ask.
- No production code change on the seam table.
