# Real inputs and simplification — decisions (2026-10-29)

Status: **decided; build order below.** This doc records the audit, the decision changes against
[phase3b.md](phase3b.md) and [../design/hld-lld.md](../design/hld-lld.md), and the build order.
Where a line conflicts with a settled decision in `phase3b.md`, it is marked **[decision change]**.
Nothing is started yet. `phase3b.md` and `hld-lld.md` update with the code, since they are the
source of truth.

## The finding that started this

A live run has never been verified on this branch (see the handoff). The two UX complaints —
recommendations not matching the timeline, and player bugs — trace to one root cause plus a
known-issue list:

**The agent's audio context is fabricated.** `media.py:168` feeds `stub_words()` (a literal
`"word"` every second, `pipeline/words.py`) into `PreprocessResult.words`, and
`providers/bundle.py:138` (`transcribe`) raises instead of transcribing. `transcript_context`
then reasons over those fake words, so every chapter, key term, and drop span downstream is
anchored to fiction. The video side is real: keyframes and segments come from actual frame
sampling, and `vlm_context` sees real pixels.

Consequences in code (all verifiable today):

- `checks.clean_only` / `nothing_invented` verify script text against `"word word word..."`.
- The whole checks/spot/review machinery (365 + 416 lines) validates output built on fake input.
- `stages._agent` → `MediaEngines.propose` is the single agent call
  (`stages.py:246` → `media_engines.py:160` → `agent.py:150`); the "3"s are the per-writer
  revision cap (`Ctx.max_attempts`) and LangGraph's retry-on-`ProviderError`, not three runs.

Observability promised but not built: `phase3b.md` says every model call inserts a
`provider_calls` row; the schema table exists (`01_schema.sql:173`), but `worker.py` builds the
bundle with no recorder, so `bundle.py:179`'s default (`lambda _row: None`) discards every call.
No agent traces, no evals.

## Decisions (owner, 2026-10-29)

| # | Decision | Conflicts with | Note |
| --- | --- | --- | --- |
| DC1 | **STT factory: OpenAI Whisper now (key on this machine), ElevenLabs wired behind the same method.** `transcribe(call, audio_uri) -> list[Word]` becomes real; `stub_words` stays only on the fixture path. | phase3b.md: "Not OpenAI Whisper." | See "STT API facts" below. Whisper is the stopgap (deprecated 2027-02-26); `scribe_v2` is the long-term default. |
| DC2 | **The decider is a chat model; Laya is deleted.** `complete(..., Decision)` replaces `yes_no`; delete `providers/laya.py`, `pipeline/mac_agent.py`, and the Mac-only `agent` queue split. | phase3b.md: Laya pinned as v1 decider. | One model, one process, one deployment constraint gone. `accept_threshold = 0.7` stays uncalibrated. |
| DC3 | **Wire the `provider_calls` recorder now** (already designed, never built). RLS already covers it (`02_rls.sql:67,160,169`; `app_worker` has insert). | Nothing — phase3b.md already promises it. | See "DC3 detail" below. |
| DC4 | **Keep `speed`, cut `freeze` to a render-only fallback (option b, owner-approved on recommendation).** `speed` stays as business logic: agent-emitted `action="speed"` entries plus the original-voice fitter. `freeze` loses all feature surface — gone as an agent action, from prompts, from the checks, from the review "hold" UI (`changes.py`, `done-by-ai-panel.tsx`, undo model) and the player. It survives only as the `target - played` fallback in `timeline._fit` for AI-voice narration overflow, because removing it entirely would silently truncate narration (`-t out_seconds`) — the same silent-mismatch bug class that started this audit. | Nothing settled; shrinks prompts, checks, the change/undo surface, and player hold logic. | `speed` = `setpts` fast-forward (media.py:417); `freeze` = `tpad` frame-hold (media.py:420). Overflow becomes a held frame instead of clipped audio. |
| DC5 | **Collapse the `MediaEngines` pass-through.** Agent invocation moves to `agent/run.py` (the seam `phase3b.md` already prescribed); `stages.py` calls `media.preprocess` / `agent.run` / `media.render` directly; the `Engines` Protocol + `FixtureEngines` stay as the test seam. | Nothing; readability. | This is the layer that made the pipeline hard to trace ("is this the agent call via the media file?"). |

## STT API facts (verified against current docs, 2026-10-29)

- **OpenAI:** `whisper-1` is deprecated, shutting down **2027-02-26**; the recommended
  `gpt-transcribe` returns text + detected languages only — no word timestamps. Word timestamps
  exist only via `whisper-1` + `response_format=verbose_json` + `timestamp_granularities=["word"]`.
  Upload cap **25 MB**: the preprocessed 16 kHz mono WAV at the 15-minute recording limit is
  ~28.8 MB, so the adapter sends a compressed copy (one ffmpeg pass, wav → mp3/opus) or chunks.
- **ElevenLabs:** `POST /v1/speech-to-text`, multipart, `model_id=scribe_v2`: native word-level
  timestamps (`words: [{text, start, end, speaker_id, characters[{text,start,end}]}]`), 5 GB
  limit, no deprecation. Maps 1:1 onto `Word(w, start, end)`.
- Factory shape: `build(settings)` picks the adapter from `TRANSCRIBE_PROVIDER=openai|elevenlabs`;
  one method, two thin modules in `providers/`, no class hierarchy.

## DC3 detail — the recorder (traces)

- A recorder function passed to `build()` by `worker.py` (today `bundle.py:179`'s default is a
  no-op that discards every `CallLog`).
- One row per model call, in its **own** short `app_worker` transaction scoped to the call's
  `workspace_id` — never the caller's transaction, because model calls run outside the stage
  transactions (the three-beat pattern).
- A failed insert is logged and swallowed: traces must never break a run.
- `units`/`cost_usd` fill later (audio seconds for STT, characters for TTS).

## Open question

- **Q3 — Do the UX bugs in handoff issues #2/#3 (timeline curation, player) get folded into this
  work, or stay separate?** They interact: #3's length math (`script_lines.py` vs `timeline.py`)
  is only meaningful once words are real. Default if unanswered: stay separate; the live-run
  verification in step 3 re-tests both against real words first.

## Build order

1. **DC3 traces** — small, independent; do first so every later step is observable.
2. **DC1 STT (Whisper)** — `providers/openai.py` gains the transcription call; `media.preprocess`
   line 168 swaps `stub_words` for the real words; fixture/`FAKE_WORKER` paths keep the stub.
   `PreprocessResult.words` is the seam; nothing downstream changes.
3. **Live-run verification** — the thing this branch has never had: one real recording through
   pre → agent → post, with `provider_calls` rows to inspect. Re-test the two UX complaints
   against real data before deciding they're ffmpeg/player bugs (handoff issue #3's length gaps
   may partly evaporate with real words).
4. **DC2 decider swap** — one adapter, delete Laya + mac_agent, unpin the agent queue.
5. **DC4 freeze-surface cut** — keep `speed`; remove freeze from agent actions, prompts, checks, review/hold UI; keep the `_fit` fallback. Regression: render tests.
6. **DC5 indirection collapse** — `agent/run.py`, direct `stages.py` calls; no behavior change.

Each step ends with CI green (ruff, layout, pyright, RLS tests, openapi export, frontend checks),
and updates `hld-lld.md` where a decision changed (CLAUDE.md makes it the source of truth).

## Evidence index

| Claim | Where |
| --- | --- |
| Stub words feed the agent | `backend/app/pipeline/media.py:168`, `backend/app/pipeline/words.py:9` |
| STT raises, unimplemented | `backend/app/providers/bundle.py:138-141` |
| Checks verify against fake words | `backend/app/runs/checks.py:130,149`; called from `agent/nodes/orchestrator.py:90-96` |
| Agent invoked once | `pipeline/stages.py:246` → `pipeline/media_engines.py:160` → `agent/agent.py:150` |
| Recorder is a no-op; table unused | `backend/app/providers/bundle.py:179`, `pipeline/worker.py:31`, `docs/design/sql/01_schema.sql:173` |
| Laya: one call site, MLX, Mac | `backend/app/providers/laya.py`, `bundle.py:143`, `pipeline/mac_agent.py` |
| Speed/freeze machinery | `backend/app/pipeline/timeline.py`, `runs/checks.py:27`, `agent/prompts.py` (VIDEO_EDITOR) |
| UX bugs already tracked | `docs/plan/post-upload/handoff-2026-10-28.md` issues #2, #3, #4 |