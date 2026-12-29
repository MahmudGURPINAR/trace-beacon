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
        max_keys: int = 10_000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_keys < 1:
            raise ValueError("max_keys must be at least 1")
        self.window_seconds = window_seconds
        self.project_limit = project_limit
        self.ip_limit = ip_limit
        self.max_keys = max_keys
        self._clock = clock
        self._lock = threading.Lock()
        self._ip_hits: dict[str, deque[float]] = {}
        self._project_hits: dict[str, deque[float]] = {}
        self._last_prune: dict[str, float] = {}
        self._next_slot_at: dict[str, float] = {}

    def _prune_buckets(
        self,
        buckets: dict[str, deque[float]],
        cutoff: float,
    ) -> float | None:
        """Remove expired hits and empty keys; return earliest newest-hit timestamp."""
        earliest_last_hit: float | None = None
        empty_keys: list[str] = []
        for bucket_key, hits in buckets.items():
            while hits and hits[0] <= cutoff:
                hits.popleft()
            if not hits:
                empty_keys.append(bucket_key)
            else:
                last_hit = hits[-1]
                if earliest_last_hit is None or last_hit < earliest_last_hit:
                    earliest_last_hit = last_hit
        for bucket_key in empty_keys:
            del buckets[bucket_key]
        return earliest_last_hit

    def _check_and_record(
        self,
        scope: str,
        buckets: dict[str, deque[float]],
        key: str,
        limit: int,
    ) -> tuple[bool, int]:
        with self._lock:
            now = self._clock()
            cutoff = now - self.window_seconds

            last_prune = self._last_prune.get(scope)
            if last_prune is None:
                self._last_prune[scope] = now
            elif now - last_prune >= self.window_seconds:
                self._prune_buckets(buckets, cutoff)
                self._last_prune[scope] = now
                self._next_slot_at.pop(scope, None)

            hits = buckets.get(key)
            if hits is None:
                if len(buckets) >= self.max_keys:
                    next_slot = self._next_slot_at.get(scope)
                    if next_slot is not None and now < next_slot:
                        retry_after = max(1, math.ceil(next_slot - now))
                        return False, retry_after

                    earliest_last_hit = self._prune_buckets(buckets, cutoff)
                    self._last_prune[scope] = now
                    if len(buckets) >= self.max_keys:
                        if earliest_last_hit is not None:
                            next_slot = earliest_last_hit + self.window_seconds
                            self._next_slot_at[scope] = next_slot
                            retry_after = max(1, math.ceil(next_slot - now))
                        else:
                            retry_after = max(1, self.window_seconds)
                        return False, retry_after
                    self._next_slot_at.pop(scope, None)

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
        return self._check_and_record("ip", self._ip_hits, client_ip, self.ip_limit)

    def allow_project(self, project_id: str) -> tuple[bool, int]:
        """Check and record an ingest request for a project."""
        return self._check_and_record("project", self._project_hits, project_id, self.project_limit)

    def reset(self) -> None:
        """Clear all recorded rate-limit windows."""
        with self._lock:
            self._ip_hits.clear()
            self._project_hits.clear()
            self._last_prune.clear()
            self._next_slot_at.clear()
