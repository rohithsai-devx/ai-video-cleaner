# Phase 3b plan: the agent and the model client

Phase 3a is the code around the agent ([phase3a-architecture.md](../design/phase3a-architecture.md)). Phase 3b replaces `stub_proposal` with the LangGraph graph and replaces the two stubs (words, AI voice) with real calls. The graph rules stay the ones in [hld-lld.md](../design/hld-lld.md) ("LLD: agent graph"). This note decides the module shape and the build split. It does not start the code.

Two tracks can be built at the same time. They meet in `agent.run` (reached through `MediaEngines.propose`).

| Track | Builds | Runs without |
| --- | --- | --- |
| G. Graph | Nodes, checks, checkpoint, `propose` | A live model. Tests pass a scripted chat client. |
| P. Models | The chat client, then transcribe, then voice | The graph. Tests play back recorded HTTP. |

## v1 assignment

Each role names its plugin in env. The graph calls the same five methods either way. Swapping OpenAI for Anthropic, or the chat decider for Jev, is a new plugin behind that method plus a config value. Nodes do not change.

| Role | v1 plugin | Why |
| --- | --- | --- |
| LLM (transcript, script, editor, critique) | OpenAI `gpt-6-luna` | The lunar chat model. Text and image in, text out. [Model card](https://developers.openai.com/api/docs/models/gpt-6-luna). |
| VLM | Gemma 4 behind an OpenAI-compatible endpoint | `POST {base_url}/chat/completions`; configure `GEMMA_BASE_URL`, `GEMMA_MODEL`, and either `GEMMA_API_KEY` or the separate Modal proxy-token pair. |
| Decider | OpenAI chat call on `gpt-6-luna` (the same `complete` wire) | One decision model, one process. `yes_no` sends `f"{question}\n\n{ctx}"` as one user message and parses `Decision(p_yes)` through the same structured-output path as `complete`. Jev is the same method once a key exists. |
| TTS | OpenAI `gpt-4o-mini-tts-2025-12-15` until an ElevenLabs key exists | That snapshot is the current speech model (`gpt-4o-mini-tts` is its alias). No word timings; duration comes from ffprobe. [Speech guide](https://developers.openai.com/api/docs/guides/text-to-speech). |
| STT | OpenAI `whisper-1` verbose JSON word timestamps; ElevenLabs `scribe_v2` via `TRANSCRIBE_PROVIDER` | Whisper is the stopgap (deprecated 2027-02-26); `scribe_v2` is the long-term default when a key is available. Only the fixture worker uses stub words. |

The decider is a chat call, not a local model. `yes_no` sends the question and the summarised state as one user message on the OpenAI wire and parses `Decision(p_yes)` through the same structured-output path as `complete`. There is no Mac-only dependency, no Mac process, and no queue split: the Docker worker claims `agent` beside `pre-cpu` and `post-io`. `accept_threshold` stays `0.7` and is not treated as calibrated.

## The model module

One module, `backend/app/providers/`, owns every model call. Nodes and ffmpeg never see a vendor SDK, a base URL, or a request body.

The graph's interface stays five methods. `build(settings)` picks one plugin per method:

```python
def complete(self, messages, schema) -> T: ...          # llm
def describe(self, frames, transcript, hints) -> SegContext: ...
def yes_no(self, question, ctx) -> Decision: ...
def transcribe(self, audio_uri) -> list[Word]: ...
def synthesize(self, text, voice_id) -> Audio: ...
```

Chat plugins share one HTTP implementation. The body is the only branch:

| Plugin | Speaks | Covers |
| --- | --- | --- |
| `openai` | `POST {base_url}/chat/completions` | OpenAI GPT: chat, critique, and the `yes_no` decider. Also Gemma 4, if it is served by vLLM or any other OpenAI-compatible host. |
| `anthropic` | Anthropic Messages | Claude, when you add that key. Not built until then. |
| `jev` | TypeSafe HTTP | Later. Same `yes_no` method. No key, so no code yet. |

`complete` raises `ProviderError(retryable=True)` on 429, 5xx, and timeouts, and `retryable=False` when the body is not the schema. It does not retry and it does not sleep for rate limits. LangGraph `RetryPolicy` retries the node. With one worker, a semaphore inside the client honours `Limits`. The Redis token bucket in the HLD is the multi-worker version, and it stays phase 4.

The worker passes a recorder into `build(settings)`. Every model call inserts one `provider_calls` row in its own short `app_worker` transaction scoped to the call's `workspace_id`, outside the stage transaction: `stage` is the node name, `provider` is the plugin name, `model` is the model id. A failed insert is logged and cannot fail the model call. `units` and `cost_usd` remain null until usage accounting is added.

The critique prompt is built in the orchestrator from `AgentState`. The client never imports the graph. `describe` downloads the JPEGs and attaches them. `yes_no` sends the question and the summarised state as one user message and parses `Decision(p_yes)`.

### Speech is a different job

Transcribe and TTS are not chat completions. They live in the same package, with their own methods, because the bytes differ:

- `transcribe(call, audio_uri) -> list[Word]` returns real word timestamps. Preprocess first compresses the 16 kHz mono WAV to a 24 kbit/s MP3 (the full 15-minute WAV exceeds Whisper's 25 MB limit), then passes the local MP3 path to the configured STT adapter. Empty or malformed words fail the stage retryably; they never fall back to stubs.
- `synthesize(text, voice_id) -> Audio` returns a clip and its measured duration; OpenAI speech has no word timings.

TTS v1 calls OpenAI `audio/speech` with the key already on this machine. That clip has no word timings, so duration comes from ffprobe. STT defaults to OpenAI `whisper-1` (`response_format=verbose_json`, `timestamp_granularities[]=word`); `TRANSCRIBE_PROVIDER=elevenlabs` selects `scribe_v2` with `ELEVENLABS_API_KEY`. The stock voice is still an open product choice; the graph does not wait on it.

Tests use a second adapter at the HTTP socket: a scripted transport that returns canned JSON. The graph tests and the client tests share that socket seam. There is no `FakeOpenAI` class for the nodes to import.

### Factory

```python
def build(settings) -> Providers: ...
```

`Providers` is the bundle the graph holds on its runtime context: the chat client plus `describe`, `yes_no`, `transcribe`, and `synthesize`. `pipeline/` and `agent/` call `build`. Nothing under `providers/` imports `agent` or `pipeline`.

## The graph

Package `backend/app/agent/`, which `check_layout.py` already requires: `agent.py`, `state.py`, `nodes/`, `tools/`, and `backend/langgraph.json`. `AgentState` stays in `contracts/pipeline.py`. Runtime context (`Providers`, `accept_threshold`, `max_attempts`) lives in `agent/state.py` and is not checkpointed.

`MediaEngines.propose` compiles nothing itself. It calls `agent.run(run, pre, bundle)` (DC5: the seam is `agent/run.py`), which invokes the graph with `thread_id = run_id:attempt` and `durability="sync"`; a missing bundle raises a terminal `ProviderError`, the same rule as a missing transcriber in preprocess. A redelivered task invokes with no new input so LangGraph resumes from the last checkpoint. The checkpointer is `PostgresSaver` in schema `lg`, on a pool built with `prepare_threshold=None`. After the graph ends, `agent.run` maps the state to a `Draft` and `MediaEngines` copies it into `AgentOutput` (same fields); the existing agent transaction saves proposal v1. The graph does not write `runs.status`.

`FixtureEngines` lives in the test tree (`tests/fixtures/engines.py`); the Playwright suite and UI demos run it through the tests-only entrypoint `tests.e2e.app:app`, which claims every queue in-process. `app.main` has one mode, real providers. The graph runs in the Docker media worker, which claims `pre-cpu`, `post-io`, and `agent`; there is no Mac-only process. Speech runs in the same container, because every model call is an HTTP call.

### What is a node, and what is a function

The orchestrator is the only router. It returns `Command(goto=...)` and has no static edge out. Every other node has one static edge back to the orchestrator and returns a state update. A node that only forwarded to the next step would be a pass-through, so the checks are functions, not nodes.

| Piece | Kind | File | Does |
| --- | --- | --- | --- |
| `orchestrator` | Router | `nodes/orchestrator.py` | See below. |
| `run_checks` | Pure functions | `runs/checks.py` | Mechanical failures. Shared with the review API. `edl_valid` is already here. |
| `vlm_context` | Model | `nodes/vlm_context.py` | One `describe` per active segment, in parallel. |
| `transcript_context` | Model | `nodes/transcript_context.py` | One structured call over the words. |
| `script_writer` | Model | `nodes/script_writer.py` | One structured call. Writes the blocks. |
| `video_editor` | Model | `nodes/video_editor.py` | One structured call, with the `compare_frames` tool bound. Writes the EDL. |
| `compare_frames` | Tool, pure | `tools/compare_frames.py` | Returns the frame-diff scores already stored on the keyframes. |
| `advance`, `redo_or_end` | Functions | inside `orchestrator.py` | Status of the route. Not nodes. |

`RetryPolicy(max_attempts=3)` sits on the four model nodes and covers `ProviderError(retryable=True)` only. A bad script is the orchestrator's own attempt counter, which is a different knob (`max_attempts`, default 3).

### Orchestrator, in order

1. `stage == "context"`: `Command(goto=["vlm_context", "transcript_context"], update={"stage": "script"})`. Both run, then the orchestrator runs once. This is the parallel split. There is no extra fan-out node.
2. Otherwise the target is `script_writer` or `video_editor`. Call `run_checks`. Any failure goes to `redo_or_end` with those messages. No model call.
3. `yes_no` for that target. `p_yes >= accept_threshold` goes to `advance` (script → `video_editor`, edit → `END`).
4. Otherwise build the critique prompt, call `complete` on role `llm`, and `redo_or_end`.

`redo_or_end` increments `attempts[target]`. At the cap it goes to `END` with a flag. Below the cap it goes to `target` with the feedback. `accept_threshold` stays `0.7` in config and is not treated as calibrated.

### The four model nodes

`vlm_context`. Segments that are inactive get a `SegContext` written in code (`idle`, cuttable, limits taken from the segment length) and skip the model. Active segments call `describe` together, under the semaphore. The reducer `merge_by("seg_id")` replaces a segment on a redo. The node does not choose the next node.

`transcript_context`. One structured call. Writes `transcript_ctx` (steps, key terms, drops). Does not choose the next node.

`script_writer`. Reads `transcript_ctx`, `seg_contexts`, and `feedback["script_writer"]`. Writes `script`. Does not choose the next node.

`video_editor`. Same shape for `edit_plan`. The model may call `compare_frames`; the tool does not call a model and does not edit the plan.

### Checks to add beside `edl_valid`

Written test-first. Each returns `CheckResult` with the target from the HLD table (script checks → `script_writer`, EDL checks → `video_editor`).

| Check | Fails when |
| --- | --- |
| Length fit | Words ÷ `voice_wps` fall outside the block's `min_dur`…`max_dur` |
| Key terms kept | A key term from the source slice is missing in the block |
| Coverage and order | An active segment is unused, a segment is in two blocks, or blocks are out of order |
| Nothing invented | A number, URL, or quoted UI label is in neither the transcript nor `screen_text` |
| Clean only | Original-audio mode, and a word in the block is not in the source transcript |
| EDL covers script | A block's edited duration is outside its estimated speech duration ± tolerance |

`voice_wps` comes from config until `synthesize` has measured the chosen voice.

## Track G sequence

1. The new checks, with the worked cases from the HLD, next to `edl_valid`.
2. `agent/state.py` and the five node functions. Graph tests drive a scripted bundle and assert the route: fan-out, accept, a failed check goes to that check's target, a yes/no rejection returns to the step just reviewed, the cap ends with a flag and is not auto-approved, and `merge_by` replaces a segment on a second vision pass.
3. `PostgresSaver` in schema `lg`. One test kills the invoke after `script_writer` and resumes on the same `thread_id`.
4. `MediaEngines.propose` calls `agent.run` when it was given a `Providers` bundle.

## Track P sequence

1. `complete` for the `openai` wire, against recorded HTTP. Schema parse, image parts, retryable vs terminal errors, one `provider_calls` row written in its own tenant-scoped transaction. The Anthropic body is a later plugin, not this slice.
2. `build(settings)` and the vision and yes/no wrappers. `yes_no` is the same OpenAI chat wire with the `Decision` schema. Gemma's URL may be empty; a live vision call then fails as configuration.
3. `synthesize` for `gpt-4o-mini-tts-2025-12-15`. Duration comes from the audio file. Real `transcribe` now runs in preprocess via Whisper by default; pause-cut tuning and the frontend voice list remain separate work.

The join is one worker test: scripted HTTP, `propose` saves a proposal that `edl_valid` accepts. A live Gemma or vLLM box is a manual smoke, not a CI dependency.

## Wiring the voice through render

`RunRef` has no `voice`, and `stages._postprocess` calls `render` without it, so AI voice never leaves `media.render`'s default. When track P adds `synthesize`:

- the agent stage reads `runs.voice` into `AgentState.voice`
- `_postprocess` reads the same column and passes it to `render`
- `Engines.render` grows that keyword, and `FixtureEngines` accepts it with default `"original"`

Until step 4 of track P, AI voice keeps the silent stub clip, and the stage still has to pass `voice` for that clip to be the one that is rendered. (Now: the silent stub is gone; an AI-voice render without a configured speaker raises a terminal `ProviderError`.)

`video_editor` binds the `compare_frames` tool. On `gpt-6-luna`, Chat Completions accepts function calling only when `reasoning_effort` is `none`. The other three calls (transcript, script, critique) send `reasoning_effort: "low"`. A later move to the Responses API would allow reasoning and tools together.

`GEMMA_BASE_URL` may be blank until the VLM endpoint exists. Vision tests use the scripted plugin. A live run without that URL fails the VLM call with a clear config error rather than calling OpenAI for frames. OpenAI and VLM credentials are separate; `gs://` keyframes are downloaded and embedded as JPEG data URLs before the remote request.

## Left to decide, one at a time

- `GEMMA_BASE_URL`, `GEMMA_MODEL`, and optional endpoint credentials, after the server is hosted.
- The OpenAI speech voice (`coral` is the one in OpenAI's own example). The ElevenLabs voice replaces it once that key exists, and the same key turns on ElevenLabs STT.
- A calibrated `accept_threshold`, on our own review data, before anyone trusts the default `0.7`.
- `pause_ms` and frame-diff `ε`, on real recordings. Pause cuts wait for real words.

`max_attempts` stays 3.
