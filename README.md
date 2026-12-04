# Stepwise (ai-video-cleaner)

Record your screen in the browser. An AI agent turns the recording into a draft edit, and you refine it in an editor with a chat column, a version tree and export/share. The recording itself is never re-encoded until you export.

**Stack:** Next.js + TypeScript (frontend) · FastAPI + Pydantic (API) · Deep Agents (agent loop) · Python + ffmpeg jobs · Postgres 16 · Redis · GCS · Cloud Tasks · Cloud Run · SSE.

The design and build order are in [`docs/design/stepwise-editor.md`](docs/design/stepwise-editor.md). It is mid-rebuild: step 1 (remove the run pipeline, reset the schema) is done. Today the app records, uploads, lists and shares the raw recording. The editor, agent, voice and render arrive in steps 2–4.

## Local development

```bash
docker compose up -d                     # Postgres, Redis, fake GCS
cd backend && uv sync
uv run python scripts/migrate.py --dev-passwords
uv run uvicorn app.main:app --reload --port 8000
cd frontend && npm install && npm run dev           # UI on :3000
```

`backend/.env` (git-ignored, see `backend/.env.example`) holds:
- `OPENAI_API_KEY` for chat and speech;
- for the VLM, `GEMMA_BASE_URL` and `GEMMA_MODEL`, plus either the Modal proxy-token pair or `GEMMA_API_KEY`.

Never run `pytest` while a dev API is up: they share the local database.

## Where things live

| Path | What |
| --- | --- |
| `backend/migrations/` | Schema, RLS policies, isolation tests |
| `backend/app/<domain>/` | One package per domain (`router.py` + `schemas.py`), plus `shared/`, `contracts/`, `pipeline/`, `providers/` |
| `backend/app/providers/` | Provider factory (OpenAI LLM/STT/TTS, Modal VLM) |
| `frontend/src/features/` | Feature folders; layout enforced by `frontend/scripts/check-layout.mjs` |
| `evals/` | Golden cases, clip selection, sync score |
