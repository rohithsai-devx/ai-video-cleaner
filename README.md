# Stepwise (ai-video-cleaner)

Record your screen in the browser. An AI agent turns the recording into a draft edit, and you refine it in an editor with a chat column, a version tree and export/share. The recording itself is never re-encoded until you export.

**Stack:** Next.js + TypeScript (frontend) · FastAPI + Pydantic (API) · Deep Agents (agent loop) · Python + ffmpeg jobs · Postgres 16 · Redis · GCS · Cloud Tasks · Cloud Run · SSE.

The design and build order are in [the editor design](docs/design/stepwise-editor.md). Step 3 takes an uploaded recording through preprocessing, a rule-based first draft, editing, and export. The conversational editor arrives in Step 4.

## Local development

Start Postgres, Redis, and the filesystem-backed GCS emulator from the repository root.

```bash
docker compose up -d
```

Copy `backend/.env.example` to `backend/.env` for a fresh environment. If a local database already has the Step 1 or Step 2 baseline applied, create a fresh database and point the four `DATABASE_URL_*` values at it before migrating. Set `OPENAI_API_KEY` for transcription and speech. Set `GEMMA_BASE_URL`, `GEMMA_MODEL`, and the Modal proxy-token pair or `GEMMA_API_KEY` to enable vision analysis.

Start the API and worker from `backend/` in separate terminals.

```bash
uv sync
uv run python scripts/migrate.py --dev-passwords
uv run uvicorn app.main:app --reload --port 8000
```

```bash
uv run python -m app.pipeline.worker --slots 2
```

Start the UI from `frontend/` with `npm install` and `npm run dev`. The default UI is on port 3000. Install FFmpeg with libass support and ffprobe for the worker. Each worker process handles up to `--slots` preprocessing and render jobs at once, with a separate slot for narration. Multiple processes can share the same outbox.

Run database-backed tests against a separate test database when the development worker is active. `uv run python scripts/check_db.py` checks the fresh SQL baseline and its tenant policies. To opt into the emulator and FFmpeg tests, run the backend suite with `STEPWISE_UPLOAD_SMOKE=1 STEPWISE_PUBLISH_SMOKE=1`.

The browser regression generates a short silent recording, so the API, worker, and GCS emulator can exercise the upload-to-share flow without speech-provider credentials. Run it from `frontend/` against a running UI.

```bash
STEPWISE_E2E=1 STEPWISE_E2E_BASE_URL=http://localhost:3000 npx playwright test e2e/stepwise.spec.ts
```

## Where things live

| Path | What |
| --- | --- |
| `backend/migrations/` | Schema, RLS policies, isolation tests |
| `backend/app/<domain>/` | One package per domain (`router.py` + `schemas.py`), plus `shared/`, `contracts/`, `pipeline/`, `providers/` |
| `backend/app/providers/` | Provider factory (OpenAI LLM/STT/TTS, Modal VLM) |
| `frontend/src/features/` | Feature folders; layout enforced by `frontend/scripts/check-layout.mjs` |
| `evals/` | Golden cases, clip selection, sync score |
