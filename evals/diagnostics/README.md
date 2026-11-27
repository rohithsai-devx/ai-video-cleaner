# Diagnostics (benchmark 2ce4715)

Read-only replays of saved eval states, written during the 2026-11-27 failure diagnosis.
They read `evals/renders/<case>/result.json` (gitignored; in a worktree, symlink `evals/renders`
and `evals/data` to the main checkout's) and import this checkout's `backend/`, so a code change
shows up when re-run. Run from `backend/`: `uv run python ../evals/diagnostics/<script>.py [case]`.

- `replay.py`: holds the checker computes vs the render, per case
- `attempts.py <case>`: the attempt history and issues
- `drafts.py`, `drafts2.py`: holds and dead air for each writer draft against the shipped plan
- `hold_detail.py`: why each long hold could not be extended
- `deadair.py`: longest silences in `out.mp4` mapped onto units (old render; not for after-checks)
- `review_r1.py`: recomputes `dead_air` from saved state
- `loop.py`: must_go / must_keep recomputed against segments and edit entries
- `trace.py`: must_say and key terms through the saved state (prints stored checks only)
