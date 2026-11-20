# Evals

`evals/` is the golden set for the Stepwise agent: case files and the clip-selection code that chooses 2–4 minute GUIDE windows, with the harness and scores added in later lanes. Clips and renders are gitignored. GUIDE cases are from KIXLAB GuideBench, CC BY 4.0, https://huggingface.co/datasets/kixlab/GuideBench.

## Running

Commands run from `backend/` so they use its environment. `deepeval` (the quality judge in `metrics/quality.py`) is not a backend dependency, so `backend/uv.lock` stays unchanged; add it for the run only by prefixing the eval command:

```sh
cd backend
uv run --with 'deepeval>=4.3.4' <eval command>
```

The unit tests need no extra packages and make no network or provider calls:

```sh
cd backend
uv run pytest ../evals/tests -q
```

`evals/conftest.py` puts `evals/` and `backend/` on the import path for the tests.
