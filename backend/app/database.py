"""SQLite WAL connection manager, schema initialization, and default project seed."""

from __future__ import annotations

import secrets
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_PROJECT_NAME = "Varsayılan Demo Projesi"

SCHEMA_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS projects (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL UNIQUE,
        api_key TEXT NOT NULL UNIQUE,
        created_at TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS issues (
        id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        fingerprint TEXT NOT NULL,
        error_type TEXT NOT NULL,
        title TEXT NOT NULL,
        culprit TEXT NOT NULL,
        level TEXT NOT NULL DEFAULT 'error',
        status TEXT NOT NULL DEFAULT 'open',
        occurrence_count INTEGER NOT NULL DEFAULT 1,
        first_seen TEXT NOT NULL,
        last_seen TEXT NOT NULL,
        UNIQUE(project_id, fingerprint)
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_issues_project_last_seen ON issues(project_id, last_seen DESC);",
    "CREATE INDEX IF NOT EXISTS idx_issues_status ON issues(status);",
    """
    CREATE TABLE IF NOT EXISTS events (
        id TEXT PRIMARY KEY,
        issue_id TEXT NOT NULL REFERENCES issues(id) ON DELETE CASCADE,
        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        error_type TEXT NOT NULL,
        message TEXT NOT NULL,
        stack_trace TEXT,
        level TEXT NOT NULL DEFAULT 'error',
        environment TEXT NOT NULL DEFAULT 'production',
        request_context_json TEXT,
        extra_json TEXT,
        sdk_name TEXT,
        sdk_version TEXT,
        timestamp TEXT NOT NULL,
        received_at TEXT NOT NULL
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_events_issue_received ON events(issue_id, received_at DESC);",
    "CREATE INDEX IF NOT EXISTS idx_events_project_received ON events(project_id, received_at DESC);",
    """
    CREATE TABLE IF NOT EXISTS spike_alerts (
        id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        event_count INTEGER NOT NULL,
        window_minutes INTEGER NOT NULL,
        threshold INTEGER NOT NULL,
        triggered_at TEXT NOT NULL,
        acknowledged INTEGER NOT NULL DEFAULT 0
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_spike_alerts_project_triggered ON spike_alerts(project_id, triggered_at DESC);",
)


def format_utc_iso(dt: datetime) -> str:
    """Format a datetime as deterministic UTC ISO-8601 (YYYY-MM-DDTHH:MM:SS.ffffffZ)."""
    utc_dt = dt.astimezone(timezone.utc) if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    return utc_dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def utc_now_iso() -> str:
    """Return current UTC timestamp in deterministic ISO-8601 format."""
    return format_utc_iso(datetime.now(timezone.utc))


def parse_utc_iso(value: str) -> datetime:
    """Parse an ISO-8601 timestamp string into a timezone-aware UTC datetime."""
    normalized = value.strip()
    if normalized.endswith(("Z", "z")):
        normalized = normalized[:-1] + "+00:00"
    dt = datetime.fromisoformat(normalized)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def generate_api_key() -> str:
    """Generate a cryptographically secure project API key."""
    return f"tb_live_{secrets.token_hex(16)}"


@contextmanager
def get_connection(
    db_path: Path | str,
    *,
    immediate: bool = False,
) -> Iterator[sqlite3.Connection]:
    """Open a SQLite WAL connection and guarantee conn.close() in finally."""
    raw_path = str(db_path)
    if raw_path != ":memory:":
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    isolation_level = None if immediate else ""
    conn = sqlite3.connect(
        raw_path,
        timeout=5.0,
        isolation_level=isolation_level,
        check_same_thread=False,
    )
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        if immediate:
            conn.execute("BEGIN IMMEDIATE;")
        yield conn
        if immediate:
            if conn.in_transaction:
                conn.execute("COMMIT;")
        else:
            conn.commit()
    except Exception:
        if immediate:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
        else:
            conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Path | str) -> None:
    """Create schema tables/indexes and seed a single default project when empty."""
    with get_connection(db_path, immediate=True) as conn:
        for statement in SCHEMA_STATEMENTS:
            conn.execute(statement)

        row = conn.execute("SELECT COUNT(*) AS cnt FROM projects").fetchone()
        if row is not None and row["cnt"] == 0:
            conn.execute(
                "INSERT INTO projects (id, name, api_key, created_at) VALUES (?, ?, ?, ?)",
                (
                    str(uuid.uuid4()),
                    DEFAULT_PROJECT_NAME,
                    generate_api_key(),
                    utc_now_iso(),
                ),
            )
