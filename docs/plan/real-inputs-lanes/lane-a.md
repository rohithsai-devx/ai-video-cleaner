# Lane A — providers: traces, STT, decider (DC3 → DC1 → DC2)

Read [README.md](README.md) first: rules, gate, evidence index. Stages run sequentially (shared files `providers/bundle.py`, `pipeline/worker.py`). One worker, one commit per stage.

## A1 — DC3: wire the `provider_calls` recorder

**Objective.** Every model call writes one `provider_calls` row. Today every call already builds a `CallLog` and hands it to `self._recorder(...)`, but `worker.py:31` builds the bundle without a recorder so the default at `bundle.py:179` (`lambda _row: None`) discards it. The table and RLS already exist; this is Python-only.

**Implement.**
- New module (layout: `providers/` owns it) exposing `def recorder() -> Recorder`: one row per `CallLog`, written in its **own** short `app_worker` connection scoped to the call's `workspace_id` (pattern: `app.shared.db.connect_as` with the worker URL, `set_config('app.workspace_id', ...)` per `worker_tx`'s implementation — mirror it, do not import a private helper without checking). Never the caller's transaction; the recorder must never break a run: log and swallow insert failures.
- `worker.py` passes it to `build(...)`. Keep the default no-op for tests that don't pass one.
- `units`/`cost_usd` stay null in this stage.

**Acceptance.** A test with a scripted bundle call asserts one `provider_calls` row lands (stage/provider/model/run_id/ok/latency), and a failing recorder does not fail the call. Gate green.

## A2 — DC1: real STT (Whisper now, ElevenLabs wired)

**Objective.** `PreprocessResult.words` carries real timed words from the recording's audio. `stub_words` survives only on the fixture path (`fixture_engines.py`, `proposal_stub.py`, `FAKE_WORKER`).

**API facts (verified against current docs; do not re-guess).**
- **OpenAI:** `POST {base_url}/audio/transcriptions`, multipart `file` + `model=whisper-1` + `response_format=verbose_json` + `timestamp_granularities[]=word` → `words: [{word, start, end}]`. Deprecated 2027-02-26; it is the only OpenAI word-timestamp path. 25 MB upload cap.
- **ElevenLabs:** `POST https://api.elevenlabs.io/v1/speech-to-text`, multipart `file` + `model_id=scribe_v2`, header `xi-api-key` → `words: [{text, start, end, ...}]`, 5 GB cap. Long-term default; no key on this machine yet, so it ships untested-live with recorded-HTTP tests.
- **The 25 MB problem:** the preprocessed WAV is 16 kHz mono PCM ≈ 32 kB/s; at the 15-minute cap it is ~28.8 MB. In `media.preprocess`, before building `PreprocessResult`, encode one compressed copy with the existing `_ffmpeg` helper (`-b:a 24k` mp3 or opus) and hand the STT adapter that path. `providers/` never shells out to ffmpeg; it receives bytes/path from `media.py`.

**Implement.**
- `providers/openai.py` gains the transcription call (one POST, no retry, `ProviderError` semantics identical to `chat`); a new `providers/elevenlabs.py` for scribe_v2. Both return `list[Word]` (contracts `Word(w, start, end)`).
- `Providers.transcribe(call, audio_uri)` becomes real: pick the adapter from a new setting `TRANSCRIBE_PROVIDER` (`openai|elevenlabs`, default `openai`), and `transcribe` joins the `Bundle` Protocol in `agent/state.py` — but no graph node calls it; the caller is the preprocess stage path.
- `media.py:168` seam: `media.preprocess` accepts an optional transcribe callable (wav path → `list[Word]`); `MediaEngines.preprocess` passes `bundle.transcribe` when a bundle exists, else `stub_words` stays. Empty/unparseable results are a `ProviderError(retryable=True)`, not silent fallback to stub words.
- Tests: recorded-HTTP transports for both adapters (parse `words` → `Word`), a media test that real words reach `PreprocessResult`, and the fixture path still stubs. Duration guard unchanged: STT never shortens the duration check.

**Acceptance.** With a scripted STT response, `PreprocessResult.words` are the response's timed words (assert order and timestamps); fixture path unchanged; both adapters behind one setting. Gate green.

## A3 — DC2: delete Laya; the decider is a chat call

**Objective.** One decision model, one process, no Mac-only split.

**Implement.**
- `Providers.yes_no(call, question, ctx)` becomes `self.complete(call, [{"role": "user", "content": f"{question}\n\n{ctx}"}], Decision)` — the same `Decision(p_yes)` schema (`bundle.py` imports it from `laya.py` today; move the class to `providers/bundle.py` or a neutral module, delete `providers/laya.py`).
- Delete `pipeline/mac_agent.py` and the `AGENT_QUEUES` split in `pipeline/worker.py`; the Docker worker claims `("pre-cpu", "post-io", "agent")`. Update the queue/worker doc comments that explain the Mac constraint.
- `orchestrator` and the `Bundle` Protocol do not change (`yes_no(call, question, ctx) -> Decision` stays the interface).
- Update `phase3b.md` decider row and `hld-lld.md` (the Laya/MLX sections) to the chat decider.

**Acceptance.** `rg laya` returns nothing under `backend/`; graph tests (scripted bundle) still pass — the orchestrator's review path is unchanged through the Protocol; the worker process claims the agent queue. Gate green.

**Stop condition.** If deleting the split reveals that `agent` queue work assumed Mac-specific imports beyond `mac_agent.py`, stop and report instead of inventing a worker-process design.