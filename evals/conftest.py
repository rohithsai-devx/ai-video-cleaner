"""Import roots for the eval tests: ``evals/`` (harness, metrics, cut) and ``backend/`` (app)."""

import sys
from pathlib import Path

_EVALS = Path(__file__).resolve().parent
for root in (_EVALS.parent / "backend", _EVALS):
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
