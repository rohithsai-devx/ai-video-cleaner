"""Wait out a provider's transport errors: exponential backoff with jitter inside a time budget.

Only ``TransportError`` (timeouts, connection errors, 429, 5xx; see ``http.post``) is retried. An
``InvalidResponse`` is the repair loop's to handle and never sleeps; any other error is raised at
once. The budget runs from the first call: an outage shorter than it is survived (the last wait is
clamped so one more call lands at the budget's end). ``MIN_CALLS`` calls are made whatever the
budget, so a single slow timeout still gets one retry. A Retry-After above ``MAX_WAIT_S`` is cut
to it (and logged): the budget, not the provider, bounds how long a stage waits.
"""

import logging
import random
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from app.providers.errors import TransportError

log = logging.getLogger(__name__)

BUDGET_S = 60.0  # how long an outage may last and the call still succeed
BASE_WAIT_S = 1.0  # the first wait; each next one doubles
MAX_WAIT_S = 15.0  # the longest single wait, Retry-After included
MIN_CALLS = 2  # one retry even after a single call slower than the budget (a long timeout)


@dataclass(frozen=True)
class Backoff:
    budget_s: float = BUDGET_S
    base_s: float = BASE_WAIT_S
    max_wait_s: float = MAX_WAIT_S
    min_calls: int = MIN_CALLS
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    jitter: Callable[[], float] = field(default=random.random)  # 0..1

    def wait(self, calls: int, error: TransportError) -> float:
        """The wait after the ``calls``-th failed call: half to all of the doubled base, at least
        the provider's Retry-After, never past ``max_wait_s``."""
        backoff = min(self.max_wait_s, self.base_s * 2 ** (calls - 1)) * (0.5 + 0.5 * self.jitter())
        if (error.retry_after or 0.0) > self.max_wait_s:
            log.warning("Retry-After %.0fs cut to %.0fs", error.retry_after, self.max_wait_s)
        return min(self.max_wait_s, max(backoff, error.retry_after or 0.0))

    def run[T](self, operation: Callable[[], T], *, what: str = "provider call") -> T:
        start = self.clock()
        calls = 0
        while True:
            calls += 1
            try:
                return operation()
            except TransportError as exc:
                wait = self.wait(calls, exc)
                remaining = self.budget_s - (self.clock() - start)
                if calls >= self.min_calls:
                    if remaining <= 0:
                        log.warning("%s gave up after %d calls: %s", what, calls, exc)
                        raise
                    wait = min(wait, remaining)
                log.warning("%s failed (%s), call %d; retrying in %.1fs", what, exc, calls, wait)
                self.sleep(wait)


DEFAULT = Backoff()


def retry_transport[T](operation: Callable[[], T], *, what: str = "provider call") -> T:
    """``operation()``, its transport errors retried under the default policy (read at call time,
    so tests can swap ``DEFAULT``)."""
    return DEFAULT.run(operation, what=what)
