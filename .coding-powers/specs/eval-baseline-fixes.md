# Fix log: eval baseline e3af536 (4 lanes, parallel)

Status: revised after independent review, 2026-11-20. One owner decision is open (lane P,
decision P-1). Source: the golden eval baseline `evals/reports/e3af536-dirty.json`
(24 GUIDE cases, 0 passing) and a trace replay of `evals/renders/*/result.json` through
backend code (free, deterministic). Design reading: InterviewReady LLD (SRP, magic numbers,
valid-by-construction objects, single source of truth). Every lane is test-first.

## Diagnoses (verified by the reviewer against the code)

| # | Behaviour | Root cause (file:line) | Evidence |
|---|---|---|---|
| D1 | Real work marked idle; the screen analyst never runs | `pipeline/media.py:38` `_SCENE = 0.3` is both the segment-cut threshold (`segment.py:18`) and the "active" threshold (`segment.py:72`). `agent/nodes/vlm_context.py:50` labels inactive segments `idle` in code and skips the analyst. Downstream, `packet._limits` (`packet.py:200`), `coverage_order` (`checks.py:316`) and the pauses guard (`checks.py:525`) also read `seg.active` as "idle" | Analyst calls equal segments active at 0.3 in all 24 cases. 10/24 clips have 0 active segments, so 0 analyst calls. Result: 6 empty renders, 3 keep-everything renders, must_keep 8/24 |
| D2 | Idle picture cannot be trimmed | `vlm_context.py:52–62` builds `SegContext(cuttable=True, min_dur=length, max_dur=length)`; `timeline._fit` clamps at `min_dur` (`timeline.py:133`) | Idle `min_dur=0` shrinks Excel-1890 150 s → 5 s, Slides-1560 150 s → 8.9 s |
| D3 | Freeze > 1 s rendered while checks saw a shorter hold | At the attempt cap `orchestrator._ship` ships an earlier attempt; `clip_seconds` belongs to the last attempt and `matching_clips` keeps only identical texts (`orchestrator.py:377`, `checks.py:774`) | Excel-840 keeps 3/7 measured lengths (check saw 0.55 s, render held 1.23 s); Slides-1800 keeps 1/8 |
| D4 | The eval renders and scores drafts Stepwise would send to review | Not a product bug. `agent.to_output` sets `accepted=False` on `max_attempts` (`agent.py:226`); `stages.py:305` auto-renders only accepted drafts; in review, `approve` re-runs `hold_bounded` and refuses (`review.py:569–588`) | 18/24 baseline runs carry `max_attempts` |
| D5 | Output too quiet and phone-quality | No loudness normalisation anywhere. The mezzanine is encoded with `-an` (`media.py:311`), so render takes original voice from the 16 kHz mono transcription WAV (`media.py:275`, `:321`), and `_graph` forces `aformat=16000 mono` (`media.py:410`, `:456`) | TTS clips −26 to −31 LUFS, renders about −28.5 LUFS; loudness gate 0/24 |

## Rules the review added

- **No validator on persisted models.** `review.py:96` re-validates every stored
  `SegContext`, and `SegContext` is also the analyst's output schema (`openai.py:76`).
  Fix invalid objects where they are built, never by rejecting them on load.
- **New contract fields are optional with a default** that reads old rows the way they
  behave today. Proposals are jsonb; no migration.

## Lanes

Four lanes, disjoint files. `cp-implement` runs at most 2 at once: **P + R first, then
L + V.** Lanes P and R change preprocessing and segment contexts, so lane V's cache-key
change must land before the comparison rerun (see "After all four lanes").

### Lane P: perception (D1, D2)

Owns `backend/app/contracts/pipeline.py` (`SegContext` only),
`backend/app/agent/nodes/vlm_context.py`, `backend/app/agent/prompts.py` (`VLM_CONTEXT`
only), `backend/app/runs/packet.py`, `backend/app/runs/checks.py`, and their tests.
Does **not** touch `segment.py` or `media.py`: `Segment.active` and the cut points keep
their meaning, and the stored `segments` keep working.

**Decision P-1 (owner): how "idle" is decided once code stops deciding it.**
Recommended: an explicit idle verdict from the screen analyst.

1. `SegContext.idle: bool | None = None`. The analyst fills it ("nothing the viewer needs
   happens here": waiting, loading, idle cursor). `None` (old rows) reads as
   `by == "code"`, exactly today's behaviour.
2. One helper, `packet.is_idle(seg, ctx)`: `ctx.idle` when set, else `ctx.by == "code"`,
   else `not seg.active` when there is no context. `_limits`, `_chrome`, `coverage_order`
   and the pauses guard call it instead of reading `seg.active`.
3. `vlm_context` decides which segments it skips with its own noise-floor test over the
   segment's keyframes: skip only when every owned frame's diff ≤ `NOISE_FLOOR = 1e-4`
   (still frames measure about 2e-5; frames are sampled about once a second, so a
   change between samples can be missed; this is documented next to the constant).
   Every other segment goes to the analyst, including segments `active=False` at 0.3.
4. Skipped segments get their context from one factory, `unchanged_context(seg)`:
   `idle=True, cuttable=True, min_dur=0.0, max_dur=length, by="code"`. That makes the
   object valid where it is built (D2), with no validator.
5. `VLM_CONTEXT` gains one line describing `idle`. The schema change is additive.

Alternative (smaller, not recommended): keep code deciding, but at the noise floor. It
leaves `seg.active`, which is still a pixel flag, deciding coverage and narration bands,
against the owner's "agent decides" rule.

Tests (literal values, red today):
- P1. Two segments, one with diffs ≤ 2.3e-5 and one whose diffs reach 0.003 but stay
  below 0.3: the describer is called once, for the second. The first context has
  `idle=True, min_dur=0`.
- P2. `is_idle`: a context with `idle=False` on an `active=False` segment is not idle
  (narration band = its plays, coverage requires narration). An old row (`idle=None`,
  `by="code"`) is idle, and a stored proposal loads unchanged.
- P3. An analyst reply that marks a segment idle gives it a (0, 0) narration band when
  pauses may be cut.

Cost: analyst calls on the Modal endpoint rise to about one per segment (10–18 per
150 s clip, from 0–14).

### Lane R: render audio (D5)

Owns `backend/app/pipeline/media.py` and its tests.

1. `transcode` keeps the audio in the mezzanine (AAC, 48 kHz). The 16 kHz WAV is still
   made for transcription.
2. Render takes original voice from the mezzanine's audio. A mezzanine with no audio
   stream (runs preprocessed before this change, or silent recordings) falls back to
   the WAV.
3. Named output constants `OUT_SAMPLE_RATE = 48000` and mono replace the `16000`
   literals in `_graph`, `anullsrc` and `_silence`.
4. One loudness pass on the joined audio:
   `loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000` (loudnorm outputs 192 kHz).
   Known limit: single-pass dynamic mode can raise background noise in long pauses;
   two-pass linear is a later improvement.

Tests:
- R1. `_graph` for one source unit and one clip unit contains no `16000`, contains
  `48000`, and the joined audio passes through `loudnorm` then `aresample=48000`.
- R2. (ffmpeg) A 10 s tone at −30 LUFS renders at −16 ± 1.5 LUFS.
- R3. A mezzanine without audio renders original voice from the WAV.

Out of scope: the review preview plays clips without normalisation (`router.py:147`),
so the preview will sound quieter than the render. Separate fix.

### Lane L: agent loop (D3)

Owns `backend/app/agent/nodes/orchestrator.py` and its tests.

1. `_redo` passes `runtime` into `_ship`.
2. When the cap ships an earlier script attempt, the voice is AI, and `Ctx.speak` is set,
   re-measure every shipped line through `speak`. `speak_block` returns the stored
   length for text already spoken (`media.py:186`; clips are content-addressed), so no
   TTS call happens. When `speak` is None (original voice, or the module-level graph
   LangGraph Studio uses, `agent.py:233`), fall back to `matching_clips` as today.
3. `_shipped_checks` runs with those lengths.

Design point: the clip store is the single source of truth for a line's length;
`clip_seconds` is a cache of it for the current draft.

Tests:
- L1. A capped run ships attempt 1; the fake speaker knows both attempts' texts: shipped
  `clip_seconds` covers every shipped block with attempt 1's lengths, and the fake
  speaker reports no new synthesis.
- L2. `hold_bounded` on the shipped draft reports a hold that is visible only with the
  measured length.
- L3. With `speak=None` the shipped lengths equal today's `matching_clips` result.

### Lane V: eval honesty (D4, cache, loudness band)

Owns `evals/run_eval.py`, `evals/harness/run.py`, `evals/metrics/gates.py`,
`evals/metrics/report.py`, and their tests.

1. `accepted` is computed from `state` with the same rule as `agent.py:226` (stage
   `done`, no `max_attempts` or `spot_generation_failed` flag), so old `result.json` files
   score the same way. It goes into `CaseInput` through `case_input`.
2. The report gives each case an outcome: **auto-rendered** (accepted) or **sent to
   review** (not accepted). New aggregate `review_rate`. Delivery and guard pass rates
   are reported twice: over auto-rendered cases, which is what users get unseen, and over
   all cases as rendered, which is the agent's quality. 18/24 baseline runs are capped,
   so the auto-rendered group is small; both numbers are needed.
3. The preprocess cache key includes a code fingerprint: the sha256 of
   `backend/app/pipeline/{media,segment}.py` and `backend/app/agent/nodes/vlm_context.py`.
   Lanes P and R then invalidate it automatically. `--fresh` clears it.
4. Loudness band becomes −18 to −14 LUFS integrated, true peak ≤ −1 dBTP.

Tests:
- V1. A baseline-shaped `result.json` with `max_attempts` and no `accepted` key is scored
  as sent to review.
- V2. −16 LUFS passes, −20 fails (today −20 passes).
- V3. Changing a fingerprinted file changes the cache key.

## After all four lanes

1. Run the eval on the same 24 cases, with the fingerprint-invalidated cache (about
   $0.50 OpenAI plus more Modal time, since the analyst now sees most segments).
2. Compare with `e3af536-dirty.json`. Expected direction: no "nothing to render",
   must_keep above 8/24, longest freeze ≤ 1 s on auto-rendered cases, loudness passing
   on rendered cases. Report the before/after numbers, not just the direction.
3. Commit the new report beside the baseline.

## Out of scope

- Prompt changes beyond the one `idle` line, and the writer joining scenes. Re-measure
  after lane P.
- Re-keying `clip_seconds` by text across review, router and preview (about 15 call
  sites). Lane L fixes the shipped draft without it.
- Normalising the review preview's clips.
