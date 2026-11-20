# New-session prompt: golden eval set for the Stepwise agent

Paste everything below the line into a fresh Claude Code session started in this worktree.

---

Build a golden eval set and harness that measures whether a change to the Stepwise agent makes
rendered videos better. Write the design doc first, have it reviewed, then build it in lanes.

## Why

Stepwise cleans a screen recording: it cuts pauses, filler and retakes, writes AI narration, and
renders a shorter video. The owner's bar is "a cleaned, professional video that saves the viewer
time, with audio and video in sync". The last bad render froze the picture for 8 s and 15 s while
the narration kept talking. Commits `ad2fe75` and `e3af536` (scene-paced narration, spec
`.coding-powers/specs/scene-paced-narration.md`) target that, but nothing measures it yet. Every
agent judgment so far comes from one recording.

## Read first

- `CLAUDE.md` (repo rules) and `.agents/skills/project-learnings/SKILL.md` (gotchas).
- `.coding-powers/specs/scene-paced-narration.md`: what the latest change does, and lane C's open
  items C4 (careers replay) and C5 (real render). This harness is how C4 gets done.
- `docs/design/hld-lld.md`: agent graph, checks and routing table.
- `.agents/skills/deepeval/SKILL.md`: DeepEval usage. It is untracked in the repo but present.

## Settled decisions (do not reopen)

1. **Scoring follows Timeline-Bench** (arXiv 2609.35143, timelinebench.tensortest.com) with four
   gates in order:
   - **Delivery:** the file plays, has an audio track, and its duration is sane.
   - **Guards (code):** longest frozen frame ≤ 1.0 s (`runs/holds.MAX_HOLD_S`), no dead air over
     5 s, loudness in range (EBU R128), no repeated phrase.
   - **Must-haves (code):** must-go source spans are absent from the output, must-keep moments are
     present, and must-say terms are spoken.
   - **Quality (DeepEval GEval):** each line describes the picture it plays over, it sounds
     natural, and nothing is invented.
2. **Per-case pass/fail is code only.** Timeline-Bench found judge agreement with humans strong in
   aggregate but weak per edit (κ 0.15). GEval scores are averaged over the set and compared across
   agent versions; they never fail a single case.
3. **Real set from GUIDE:** `kixlab/GuideBench` on Hugging Face, CC BY 4.0, gated. The owner has
   accepted the terms, and `hf` is logged in. Build 20–30 clips of 2–4 minutes each.
4. **Generated set second:** Playwright drives public websites, and a TTS voice reads planned
   narration with planted flaws. Design it in the doc; build it only after the real set works.
5. **The harness runs the real pipeline:** preprocess (cached per case), the real agent graph with
   real providers, `plan_render`, and an ffmpeg render to `out.mp4`.
6. **Location:** `evals/` at the repo root, outside CI. Videos and renders are gitignored; the repo
   holds case files and a manifest.
7. **Report per agent version:** pass rate per gate, time saved (output ÷ raw length), longest
   freeze, rounds used, and cost, compared with the last committed baseline report.

## Verified facts about GUIDE (2026-11-20)

- Download metadata with `hf download kixlab/GuideBench --repo-type dataset --local-dir <dir>
  --exclude "*.mp4"` (5 MB). It contains `annotations/`, `tasks/`, `transcriptions/` and `videos/`.
- `videos/video_urls.csv` lists 50 full videos as public S3 `.mp4` URLs. All 50 answered HTTP 206.
  The CSV has **CRLF line endings**, so strip `\r` from each URL or the request returns 404.
  `segment_urls.csv` lists 2,214 pre-cut segments.
- A sample video is 3840×2160 h264 with **AAC mono 48 kHz audio (the narrator's voice)**, 1,614 s
  long and 163 MB. ffmpeg can seek and cut directly from a URL; downscale clips to 1080p.
- `transcriptions/transcripts_<video_id>.json` is a list of `{start, end, sentence}` (WhisperX), with
  spontaneous think-aloud speech.
- `annotations/1_taxonomy_annotations.json` has 1,800 entries of `{video_id, start_time, end_time,
  label}`, 200 per label. The labels are Task Understanding and Preparation, Ideation and Planning,
  Exploration and Decision-Making, Performing Actions, Frustration, Debugging, Seeking External
  Help, Waiting and Monitoring, and Assessment.
- `tasks/<App>_<Group>_Task_<N>.md` holds the task brief for each of the 10 apps.

## Case format (proposed; refine in the doc)

One folder per case: `evals/cases/<case_id>/case.yaml`. The clip itself lives in the gitignored
data directory. Fields:

- source: video id, URL, start and end, license line.
- Run settings: intent, voice (`ai` or `original`), and fix options.
- `must_go`: spans in **clip** seconds, from *Waiting and Monitoring* labels and transcript filler
  or restarts.
- `must_keep`: spans from *Performing Actions* and *Assessment* labels.
- `must_say`: terms from the task brief and the transcript.
- `notes`: one line on what a good cut looks like, for the judges.

*Frustration*, *Debugging*, *Exploration* and the other ambiguous labels are left unscored. The
must-haves are drafted by a model from labels and transcripts, and the owner spot-checks 3–4 cases.

## Steps

1. **Design doc.** Write `.coding-powers/specs/golden-evals.md` from the decisions above:
   - the case format;
   - clip selection: windows that mix wasted time with real work, spread across the 10 apps;
   - how must-go and must-keep are checked against the output, which needs a source-to-output
     time map from `plan_render` units;
   - the metrics and report format;
   - cost per full run, estimated from the provider calls per case;
   - the generated-set design;
   - lanes with disjoint files, as in `scene-paced-narration.md`.

   Have a fresh reviewer agent read it and list open questions. Bring only the questions that
   change what gets built back to the owner.
   Done when the owner approves the doc.
2. **Find the seams before building.** Work out how to run `pipeline/media.preprocess`, the graph
   (`agent/run.py`, `agent/agent.py` `initial_state`/`invoke`/`to_output`) and `pipeline/media.render`
   from a script, without the API, the DB or the queue. Use real providers from `providers/bundle.build`
   and local files instead of GCS. If a seam needs a production code change, put it in the doc as
   its own lane.
   Done when the doc names each entry point and every adapter.
3. **Build the lanes** with `cp-implement` (at most 2 parallel slices per run, disjoint paths). A
   likely split:
   - a. clip cutter and case writer;
   - b. harness and render;
   - c. metrics, DeepEval wiring and report.
   Done when `ruff`, `pyright` and the harness's own unit tests pass, and a 2-case smoke run
   produces `out.mp4` and a report.
4. **First real run.** Run the full real set on HEAD and commit the report as the baseline. Include
   the longest freeze per case and the worst 3 cases with what went wrong.
   Done when the baseline report exists. Report its numbers; do not tune the agent in this task.

## Constraints

- Never commit video files, renders, or provider keys.
- Credit GUIDE in `evals/README.md` (CC BY 4.0 requires attribution).
- The harness must not touch the app database or GCS buckets used by the dev stack.
- Do not change agent behavior. Seam adapters are fine; a behavior change goes back to the owner.
- Ask the owner before any step that costs real money beyond a 2-case smoke run. Give the
  estimated cost of the full run first.

## Report back

The doc path, the approved decisions, the commits, the smoke and baseline report paths, the
baseline numbers, and anything that was not run, with the reason.
