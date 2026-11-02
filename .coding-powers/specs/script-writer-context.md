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
- No change to `Script`, `EditPlan` or `Proposal` beyond the two optional `SegContext` fields in section 4.
- Problem 2 (check messages, Fix with AI) and problem 3 (AI voice in preview) are out of scope.

## Anti-goals (would make this a failure even if it "works")

- A script that summarises the recording ("Introduces…", "Comments that…") instead of narrating it.
- Repetition or filler written to hit a length target.
- With AI voice, silent stretches where the viewer hears nothing.
- An LLM call that builds the packet: the join is mechanical and stays in code (owner's rule:
  agents decide, code enforces mechanical limits).

## Design (decided)

### 1. `build_packet(state) -> list[Scene]` — pure function, `backend/app/runs/packet.py`

No model call, no I/O. Rebuilt by each node that needs it (cheap and deterministic), not stored in
state. One `Scene` per `state.pre.segments` entry, in time order. Every field says where it came
from, and each source is curated before the model sees it (owner, 2026-11-02):

```python
class SceneSpeech(BaseModel):           # from STT (Whisper); the speaker's intent
    text: str                           # the scene's words in order, drops removed
    removed: list[str] = []             # the dropped words, shown so the model does not restore them

class SceneScreen(BaseModel):           # from the VLM; a reading of the pixels
    actions: list[str]                  # what the user did, in order ("hovers PRODUCTS", "clicks Blog")
    headings: list[str]                 # titles, menu names, product names: the narratable nouns
    new_text: list[str]                 # on-screen text first seen in this scene (code: minus earlier scenes)

class SceneLimits(BaseModel):           # from code; exact
    plays: Span                         # min_dur..max_dur the picture can run
    narration: Span                     # the length_fit band (AI voice), see section 6
    must_keep: list[Span] = []
    idle: bool

class Scene(BaseModel):
    seg_id: str
    at: Span
    step: str | None                    # title of the transcript step containing the scene's start
    speech: SceneSpeech | None          # None when nothing was said in the scene
    screen: SceneScreen
    limits: SceneLimits
```

Rules:

- A word belongs to the scene its start time falls in. Words inside a drop go to `removed`.
- `new_text`: the VLM's text for this scene minus text already shown in an earlier scene. Text
  present in every active scene is treated as chrome and dropped.
- A segment with no `SegContext` is included with empty screen fields rather than raising.
- **Rendering for prompts:** `render_scenes(scenes, fields)` turns scenes into labelled text (not raw
  JSON), one section per scene, e.g.

  ```
  SCENE 2 · 0:10–0:24 · step "Landing page"
    SAID (speaker, highest authority): "this is the landing page, we have solutions, …"
      removed as filler: "so"
    DID (from the screen): hovers SOLUTIONS → hovers PRODUCTS → clicks INSIGHTS → Blog loads
    ON SCREEN: SOLUTIONS · PRODUCTS · … · cartx — "AI-powered cart and checkout for D2C" · …
    NEW HERE: Products mega-menu, blog index
    LIMITS: picture 6.0–13.9 s · narration 6–13.9 s · must keep 0:22–0:24
  SCENE 3 · 0:24–0:26 · IDLE (will be cut)
  ```

- **Trust order**, stated once in every consuming node's system prompt: SAID is what the speaker
  meant; DID and ON SCREEN are a reading of the screen (usually right, may miss); LIMITS are exact.

### 2. Every node after the context stage uses it

| Consumer | Uses |
| --- | --- |
| `script_writer` | the full packet replaces today's `transcript` + `segments` input |
| reviewer (`orchestrator` `yes_no` + critique) | the packet alongside the draft, so it judges against the source |
| `video_editor` | `at`, `speech`, `screen.actions`, `limits` (render_scenes with those fields) |
| `spot_writer` | the packet, so questions point at concrete moments |

Each node selects the fields it needs; the function and the `Scene` shape are shared.
`vlm_context` and `transcript_context` cannot use it (it is built from their outputs).

### 3. Script writer: blocks follow scenes, job depends on voice

- **Block boundaries** (Claude's call as default, owner did not object): a block covers one or more
  consecutive scenes; steps become chapter titles. A sentence spanning a scene change belongs to the
  block where it starts. `source_span` and `seg_ids` follow the scenes the block covers.
- **Original voice prompt** (Claude's call; owner did not decide): the script is exactly what the
  viewer hears: the scenes' speech text (drops already removed), only grouped into blocks and punctuated.
  The writer adds, removes or rewords nothing; `clean_only` stays.
- **AI voice prompt:** write natural spoken narration of what happens in those scenes, grounded in
  the scenes' speech, actions and headings. Speak to the viewer; never describe the recording or the
  speaker ("Introduces…", "Comments that…"). Name only things in the packet (`nothing_invented` stays).
- **AI voice narrates the whole video** (owner, 2026-11-02): the viewer hears AI narration from start
  to finish, with no silent stretches. The picture shrinks to the narration (idle scenes cut,
  cuttable scenes trimmed toward `min_dur`), and the narration covers what remains. The writer fills
  each block's band with real content from the packet (what is on screen, what was done, what was
  said) and never repeats itself to fill time. Render's silence padding stays only as a last resort.
  See section 6 for the checks.
- The zero-words case keeps its existing `SCRIPT_WRITER_NO_SPEECH` behaviour (AI voice from screen).

### 4. VLM output is curated at the source

`SegContext` gains `actions: list[str]` (what the person does, in order) and `headings: list[str]`
(titles, menus, product and section names). `screen_text` stays (it feeds `nothing_invented` and
`new_text`) but the `VLM_CONTEXT` prompt limits it to meaningful terms: no browser chrome, OS UI or
the screen recorder's own interface. The label describes what the person does.
This adds two optional fields to `SegContext` (defaults `[]`), so stored proposals still load; the
OpenAPI schema and generated frontend types are regenerated.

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
- **`nothing_invented`:** the allowed vocabulary is the packet for the block's scenes: speech text
  (removed words excluded), screen actions, headings and screen_text, and the scene label.
- No new check severity: `CheckResult` and `Proposal` stay unchanged.

## Constraints

- The revise loop, consolidated retries and Fix with AI are specified in `revise-loop-and-fix-with-ai.md`; this spec's nodes use that runner.
- LangGraph holds only the agent part; `build_packet` is a plain helper in `app/runs/packet.py` (shared with the review API).
- The agent package must not import `app.pipeline` or the lifecycle (existing guard test).
- Prompts stay in `app/agent/prompts.py`.
- No new `AgentState` fields from this spec (the revise-loop spec adds `attempts_log`).

## Acceptance

1. Unit: `build_packet` on a fixture with words, drops, steps and segments returns the exact
   speech text / removed words / step / new_text per scene (boundary word goes to the scene its
   start falls in; text repeated in every active scene is dropped as chrome); `render_scenes`
   output matches a golden string.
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
