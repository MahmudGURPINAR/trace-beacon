"""Admin token dependency and ephemeral in-memory Test Lab token store."""

from __future__ import annotations

import secrets
import threading
import time
from collections.abc import Callable

from fastapi import Header, HTTPException, Request, status

DEFAULT_LAB_TOKEN_TTL_SECONDS = 60


class EphemeralLabTokenStore:
    """Thread-safe RAM-only store for short-lived Test Lab ingest tokens."""

    def __init__(
        self,
        max_tokens: int = 64,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_tokens < 1:
            raise ValueError("max_tokens must be at least 1")
        self.max_tokens = max_tokens
        self._clock = clock
        self._lock = threading.Lock()
        self._tokens: dict[str, tuple[str, float]] = {}

    def _prune_locked(self, now: float) -> None:
        expired = [tok for tok, (_, expires_at) in self._tokens.items() if expires_at <= now]
        for tok in expired:
            del self._tokens[tok]

    def issue(self, project_id: str, ttl_seconds: float = DEFAULT_LAB_TOKEN_TTL_SECONDS) -> str:
        """Issue a short-lived tb_lab_ token bound strictly to project_id."""
        token = f"tb_lab_{secrets.token_hex(16)}"
        with self._lock:
            now = self._clock()
            self._prune_locked(now)
            if len(self._tokens) >= self.max_tokens:
                oldest = min(self._tokens, key=lambda tok: self._tokens[tok][1])
                del self._tokens[oldest]
            self._tokens[token] = (project_id, now + ttl_seconds)
        return token

    def resolve(self, candidate: str) -> str | None:
        """Return the bound project_id if candidate matches an unexpired token."""
        if not candidate:
            return None
        with self._lock:
            now = self._clock()
            self._prune_locked(now)
            matched_project_id: str | None = None
            for token, (project_id, _) in self._tokens.items():
                if secrets.compare_digest(token, candidate):
                    matched_project_id = project_id
            return matched_project_id

    def revoke(self, token: str) -> None:
        """Revoke an ephemeral token immediately."""
        with self._lock:
            self._tokens.pop(token, None)

    def clear(self) -> None:
        """Clear all ephemeral tokens."""
        with self._lock:
            self._tokens.clear()


def require_admin_token(
    request: Request,
    x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
) -> None:
    """Validate X-Admin-Token when TRACE_BEACON_ADMIN_TOKEN is configured."""
    expected = request.app.state.settings.admin_token
    if not expected:
        return
    if not x_admin_token or not secrets.compare_digest(x_admin_token.strip(), expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid X-Admin-Token",
        )
