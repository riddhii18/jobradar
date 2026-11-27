"""Login rate limit: block an IP address after too many failed logins.

Kept in memory: the API runs as one uvicorn process, so one dict sees every login. A restart
clears it, which is fine for a single-user app (an attacker gets at most 5 more guesses per
restart). With several API processes this would move to Redis (INCR + EXPIRE per IP).
"""

import threading
import time
from collections import defaultdict, deque


class LoginLimiter:
    def __init__(self, max_failures: int, window_seconds: int) -> None:
        self.max_failures = max_failures
        self.window_seconds = window_seconds
        self._failures: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()  # FastAPI runs sync routes in a thread pool

    def _prune(self, key: str, now: float) -> deque[float]:
        failures = self._failures[key]
        while failures and failures[0] <= now - self.window_seconds:
            failures.popleft()
        return failures

    def retry_after(self, key: str, now: float | None = None) -> int:
        """Seconds until `key` may try again; 0 if it isn't blocked."""
        now = time.monotonic() if now is None else now
        with self._lock:
            failures = self._prune(key, now)
            if not failures:
                del self._failures[key]  # don't keep an entry for every IP ever seen
                return 0
            if len(failures) < self.max_failures:
                return 0
            return max(1, int(failures[0] + self.window_seconds - now))

    def record_failure(self, key: str, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        with self._lock:
            self._prune(key, now).append(now)

    def reset(self, key: str) -> None:
        """A successful login clears that address's failures."""
        with self._lock:
            self._failures.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._failures.clear()
