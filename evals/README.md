# Evals

`evals/` is the golden set for the Stepwise agent: case files and the clip-selection code that chooses 2–4 minute GUIDE windows, plus the transcript-to-picture sync score (`metrics/sync.py`, `sync_eval.py`). The run harness for the new agent loop arrives with build step 4 (`docs/design/stepwise-editor.md` §17). Clips and renders are gitignored. GUIDE cases are from KIXLAB GuideBench, CC BY 4.0, https://huggingface.co/datasets/kixlab/GuideBench.

## Running

Commands run from `backend/` so they use its environment.

The unit tests need no extra packages and make no network or provider calls:

```sh
cd backend
uv run pytest ../evals/tests -q
```

`evals/conftest.py` puts `evals/` and `backend/` on the import path for the tests.
