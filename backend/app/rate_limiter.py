"""Thread-safe sliding-window rate limiter for IP and project ingestion."""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Callable


class SlidingWindowRateLimiter:
    """In-memory thread-safe sliding-window rate limiter."""

    def __init__(
        self,
        window_seconds: int = 60,
        project_limit: int = 60,
        ip_limit: int = 120,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.window_seconds = window_seconds
        self.project_limit = project_limit
        self.ip_limit = ip_limit
        self._clock = clock
        self._lock = threading.Lock()
        self._ip_hits: dict[str, deque[float]] = {}
        self._project_hits: dict[str, deque[float]] = {}

    def _check_and_record(
        self,
        buckets: dict[str, deque[float]],
        key: str,
        limit: int,
    ) -> tuple[bool, int]:
        with self._lock:
            now = self._clock()
            cutoff = now - self.window_seconds
            hits = buckets.get(key)
            if hits is None:
                hits = deque()
                buckets[key] = hits

            while hits and hits[0] <= cutoff:
                hits.popleft()

            if len(hits) >= limit:
                oldest = hits[0]
                retry_after = max(1, math.ceil((oldest + self.window_seconds) - now))
                return False, retry_after

            hits.append(now)
            return True, 0

    def allow_ip(self, client_ip: str) -> tuple[bool, int]:
        """Check and record an ingest request for a client IP."""
        return self._check_and_record(self._ip_hits, client_ip, self.ip_limit)

    def allow_project(self, project_id: str) -> tuple[bool, int]:
        """Check and record an ingest request for a project."""
        return self._check_and_record(self._project_hits, project_id, self.project_limit)

    def reset(self) -> None:
        """Clear all recorded rate-limit windows."""
        with self._lock:
            self._ip_hits.clear()
            self._project_hits.clear()
