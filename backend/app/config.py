"""Application settings loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB_PATH = BACKEND_ROOT / "data" / "trace_beacon.db"

CORS_ALLOW_ORIGINS: list[str] = [
    "http://localhost:5174",
    "http://127.0.0.1:5174",
]
CORS_ALLOW_ORIGIN_REGEX = r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$"
CORS_ALLOW_METHODS: list[str] = ["GET", "POST", "PATCH", "DELETE", "OPTIONS"]
CORS_ALLOW_HEADERS: list[str] = ["Content-Type", "X-API-Key", "X-Admin-Token"]


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return int(raw.strip())


def _env_str(name: str, default: str) -> str:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip()


def _env_csv(name: str, defaults: list[str]) -> tuple[str, ...]:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return tuple(defaults)
    extra = [item.strip() for item in raw.split(",") if item.strip()]
    return tuple(dict.fromkeys([*defaults, *extra]))


@dataclass(frozen=True)
class Settings:
    """Immutable runtime configuration for a trace-beacon app instance."""

    db_path: Path = DEFAULT_DB_PATH
    host: str = "127.0.0.1"
    port: int = 8010
    rate_limit_window_seconds: int = 60
    rate_limit_project: int = 60
    rate_limit_ip: int = 120
    spike_window_minutes: int = 5
    spike_threshold: int = 10
    spike_cooldown_minutes: int = 5
    sse_heartbeat_seconds: float = 15.0
    lab_ingest_base_url: str | None = None
    admin_token: str | None = None
    cors_allow_origins: tuple[str, ...] = tuple(CORS_ALLOW_ORIGINS)

    @classmethod
    def from_env(cls) -> Settings:
        db_raw = os.getenv("TRACE_BEACON_DB_PATH")
        db_path = Path(db_raw.strip()) if db_raw and db_raw.strip() else DEFAULT_DB_PATH
        lab_url_raw = os.getenv("TRACE_BEACON_LAB_INGEST_BASE_URL")
        lab_ingest_base_url = lab_url_raw.strip() if lab_url_raw and lab_url_raw.strip() else None
        admin_raw = os.getenv("TRACE_BEACON_ADMIN_TOKEN")
        admin_token = admin_raw.strip() if admin_raw and admin_raw.strip() else None
        return cls(
            db_path=db_path,
            host=_env_str("TRACE_BEACON_HOST", "127.0.0.1"),
            port=_env_int("TRACE_BEACON_PORT", 8010),
            rate_limit_window_seconds=_env_int("TRACE_BEACON_RATE_LIMIT_WINDOW_SECONDS", 60),
            rate_limit_project=_env_int("TRACE_BEACON_RATE_LIMIT_PROJECT", 60),
            rate_limit_ip=_env_int("TRACE_BEACON_RATE_LIMIT_IP", 120),
            spike_window_minutes=_env_int("TRACE_BEACON_SPIKE_WINDOW_MINUTES", 5),
            spike_threshold=_env_int("TRACE_BEACON_SPIKE_THRESHOLD", 10),
            spike_cooldown_minutes=_env_int("TRACE_BEACON_SPIKE_COOLDOWN_MINUTES", 5),
            lab_ingest_base_url=lab_ingest_base_url,
            admin_token=admin_token,
            cors_allow_origins=_env_csv("TRACE_BEACON_CORS_ORIGINS", CORS_ALLOW_ORIGINS),
        )


def load_settings() -> Settings:
    """Load settings from current environment variables."""
    return Settings.from_env()
