# Spec: scene packet — rich, shared context for every agent call

Status: agreed with the owner 2026-11-02 (problem 1 of the post-upload quality series).
Problem 2 (check feedback, "Fix with AI") and problem 3 (hearing AI voice in preview) are separate specs.

## Why

On run `96708ded` (AI voice, 48 s recording, 27 spoken words) the script was unusable:
`"Introduces the Devix landing page and lists its navigation sections."`,
`"Comments that the code is long, the code is long, the code is long."`

Root cause, verified in the stored proposal:

- The script writer never receives the speaker's words. Its "transcript" input is
  `transcript_ctx` — the transcript agent's step *summaries*, key terms and drops. It copied the
  summaries verbatim.
- Its prompt says "speak only words that appear in the source words", which it was never given,
  and does not change with voice mode.
- Segment input is the raw `SegContext` list; `screen_text` is a dump of everything visible
  (~70 lines for seg_01, much of it the Stepwise recorder UI and browser chrome).
- Length checks (`length_fit` bands) feed back numeric errors ("5.0s outside 7.0..9.0"), which
  taught the writer to pad by repetition.
- The reflection loop exists (code checks → reviewer `yes_no` → critique → retry, max 3), but the
  reviewer also never sees the source words, so it cannot catch any of this.

The upstream nodes are fine: STT returned accurate timed words; the VLM's labels and reasoning are
sensible. What is missing is joining their outputs on the timeline.

## Goal

Every agent call after the context stage sees the same, time-aligned picture of the recording:
for each scene, what was on screen and what was said. The script reads like a narration of that
recording (AI voice) or a clean version of the speaker's own words (original voice).

## Non-goals

- No change to the graph's shape: no new node, `vlm_context` and `transcript_context` stay parallel.
- No change to the contracts the review UI or render consume (`Script`, `EditPlan`, `Proposal`).
- Problem 2 (check messages, Fix with AI) and problem 3 (AI voice in preview) are out of scope.

## Anti-goals (would make this a failure even if it "works")

- A script that summarises the recording ("Introduces…", "Comments that…") instead of narrating it.
- Repetition or filler written to hit a length target.
- With AI voice, silent stretches where the viewer hears nothing.
- An LLM call that builds the packet: the join is mechanical and stays in code (owner's rule:
  agents decide, code enforces mechanical limits).

## Design (decided)

### 1. `build_packet(state) -> list[Scene]` — pure function, `backend/app/agent/packet.py`

No model call, no I/O. Rebuilt by each node that needs it (cheap and deterministic), not stored in
state. One `Scene` per `state.pre.segments` entry, in time order:

| Field | Source |
| --- | --- |
| `seg_id`, `span` | `pre.segments` |
| `idle` | `not segment.active` |
| `on_screen` | `SegContext.label` (VLM) |
| `why` | `SegContext.reasoning` (VLM) |
| `screen_text` | `SegContext.screen_text` (VLM, cleaned at the source — see 4) |
| `said` | the timed words whose start falls in the span, joined, with words inside a drop removed |
| `dropped` | the transcript drops that overlap the span |
| `step` | title of the transcript step whose span contains the scene's start, if any |

A word belongs to the scene its start time falls in. A segment with no `SegContext` (should not
happen after the context stage) is included with empty screen fields rather than raising.

### 2. Every node after the context stage uses it

| Consumer | Uses |
| --- | --- |
| `script_writer` | the full packet replaces today's `transcript` + `segments` input |
| reviewer (`orchestrator` `yes_no` + critique) | the packet alongside the draft, so it judges against the source |
| `video_editor` | `span`, `idle`, `on_screen`, `said`, `dropped` with its existing segment fields |
| `spot_writer` | the packet, so questions point at concrete moments |

Each node selects the fields it needs; the function and the `Scene` shape are shared.
`vlm_context` and `transcript_context` cannot use it (it is built from their outputs).

### 3. Script writer: blocks follow scenes, job depends on voice

- **Block boundaries** (Claude's call as default, owner did not object): a block covers one or more
  consecutive scenes; steps become chapter titles. A sentence spanning a scene change belongs to the
  block where it starts. `source_span` and `seg_ids` follow the scenes the block covers.
- **Original voice prompt** (Claude's call; owner did not decide): the script is exactly what the
  viewer hears: the scenes' `said` (drops already removed), only grouped into blocks and punctuated.
  The writer adds, removes or rewords nothing; `clean_only` stays.
- **AI voice prompt:** write natural spoken narration of what happens in those scenes, grounded in
  `on_screen`, `screen_text` and `said`. Speak to the viewer; never describe the recording or the
  speaker ("Introduces…", "Comments that…"). Name only things in the packet (`nothing_invented` stays).
- **AI voice narrates the whole video** (owner, 2026-11-02): the viewer hears AI narration from start
  to finish, with no silent stretches. The picture shrinks to the narration (idle scenes cut,
  cuttable scenes trimmed toward `min_dur`), and the narration covers what remains. The writer fills
  each block's band with real content from the packet (what is on screen, what was done, what was
  said) and never repeats itself to fill time. Render's silence padding stays only as a last resort.
  See section 6 for the checks.
- The zero-words case keeps its existing `SCRIPT_WRITER_NO_SPEECH` behaviour (AI voice from screen).

### 4. VLM `screen_text` is curated at the source

`VLM_CONTEXT` changes: list only the meaningful on-screen terms a viewer would need (headings,
buttons, product names, values), not browser chrome, OS UI, or the screen recorder's own interface.
The label describes what the person does, not just what is visible.

### 5. Reviewer rubric

The reviewer gets the packet and the draft and judges each block on: faithful to the scene,
specific (names what is on screen), natural to hear, no repetition, no summary-speak. Its critique
names the block it is about.

### 6. Checks that would undo this (Claude's calls, from the builder check)

Prompt changes alone would not stop padding: today every failed check sends the draft back and
spends an attempt. So, in `backend/app/runs/checks.py`:

- **`length_fit` (AI voice):** code sets each block's band from its scenes, not the writer:
  `target_min` = sum of the covered scenes' `min_dur`, `target_max` = sum of their `max_dur` (idle
  scenes the editor will cut count as 0). Narration below the band leaves dead air and fails;
  above it forces held frames and fails. The writer copies the bands. Original voice skips
  `length_fit` (that script is never spoken).
- **`no_repetition` (new, mechanical, AI voice):** fails a block that repeats any 5-word phrase or
  repeats a sentence, so padding cannot pass even when it lands in the band. Target: `script_writer`.
- **`edl_covers_script`:** "every block keeps some picture" for both voices. For AI voice it keeps
  today's comparison (kept picture within 0.5 s of the block's narration): now that `length_fit`
  bands the narration to what the scenes can play, the editor can always meet it by trimming.
- **`nothing_invented`:** the allowed vocabulary is the packet for the block's scenes: `said`
  (dropped words excluded), `screen_text` and `on_screen`.
- No new check severity: `CheckResult` and `Proposal` stay unchanged.

## Constraints

- LangGraph holds only the agent part; `build_packet` is a plain helper inside `app/agent/`.
- The agent package must not import `app.pipeline` or the lifecycle (existing guard test).
- Prompts stay in `app/agent/prompts.py`.
- Checkpoint compatibility: no new fields in `AgentState`.

## Acceptance

1. Unit: `build_packet` on a fixture with words, drops, steps and segments returns the exact
   `said` / `dropped` / `step` per scene (words in a drop removed; boundary word goes to the scene
   its start falls in).
2. Unit: `script_writer`, `video_editor`, the reviewer calls and `spot_writer` send packet scenes
   in their user message (asserted on the fake bundle's captured messages).
3. Unit: the writer's system prompt differs by voice mode and forbids summary-speak and padding.
4. Live, run by the owner: record a similar walkthrough (AI voice) on the running app. The script contains no "Introduces"/"Comments
   that" phrasing and no repeated phrase, and block 1 narrates the landing page and its sections.
5. All existing backend suites, the frontend check and e2e stay green.

## Left to the builder

- Exact `Scene` field names and whether it is a dataclass or a Pydantic model (it must
  JSON-serialise for prompts).
- Prompt wording within the rules above.
- How the reviewer's critique is structured (free text naming blocks is enough).
