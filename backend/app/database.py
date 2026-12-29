"""SQLite WAL connection manager, schema initialization, and default project seed."""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

DEFAULT_PROJECT_NAME = "Varsayılan Demo Projesi"
API_KEY_PREFIX_LENGTH = 12

SCHEMA_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS projects (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL UNIQUE,
        api_key_prefix TEXT NOT NULL,
        api_key_hash TEXT NOT NULL UNIQUE,
        created_at TEXT NOT NULL
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_projects_api_key_prefix ON projects(api_key_prefix);",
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
    (
        "CREATE INDEX IF NOT EXISTS idx_issues_project_last_seen "
        "ON issues(project_id, last_seen DESC);"
    ),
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
    (
        "CREATE INDEX IF NOT EXISTS idx_events_project_received "
        "ON events(project_id, received_at DESC);"
    ),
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
    (
        "CREATE INDEX IF NOT EXISTS idx_spike_alerts_project_triggered "
        "ON spike_alerts(project_id, triggered_at DESC);"
    ),
)


def format_utc_iso(dt: datetime) -> str:
    """Format a datetime as deterministic UTC ISO-8601 (YYYY-MM-DDTHH:MM:SS.ffffffZ)."""
    utc_dt = dt.astimezone(UTC) if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    return utc_dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def utc_now_iso() -> str:
    """Return current UTC timestamp in deterministic ISO-8601 format."""
    return format_utc_iso(datetime.now(UTC))


def parse_utc_iso(value: str) -> datetime:
    """Parse an ISO-8601 timestamp string into a timezone-aware UTC datetime."""
    normalized = value.strip()
    if normalized.endswith(("Z", "z")):
        normalized = normalized[:-1] + "+00:00"
    dt = datetime.fromisoformat(normalized)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def generate_api_key() -> str:
    """Generate a cryptographically secure project API key."""
    return f"tb_live_{secrets.token_hex(16)}"


def api_key_prefix(api_key: str) -> str:
    """Return the indexed non-secret prefix of an API key."""
    return api_key[:API_KEY_PREFIX_LENGTH]


def hash_api_key(api_key: str) -> str:
    """Compute the SHA-256 hex digest of an API key."""
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()


def mask_api_key_prefix(prefix: str) -> str:
    """Format an API key prefix for display."""
    return f"{prefix}..."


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


def _migrate_legacy_projects_if_needed(db_path: Path | str) -> None:
    """Migrate legacy plaintext projects.api_key column to prefix+hash without losing child rows."""
    raw_path = str(db_path)
    if raw_path == ":memory:" or not Path(raw_path).exists():
        return

    conn = sqlite3.connect(
        raw_path,
        timeout=5.0,
        isolation_level=None,
        check_same_thread=False,
    )
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.execute("PRAGMA journal_mode=WAL;")
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(projects)").fetchall()}
        if "api_key" not in columns:
            return

        # Disable foreign keys outside a transaction so rebuilding projects never cascades deletes.
        conn.execute("PRAGMA foreign_keys=OFF;")
        conn.execute("BEGIN IMMEDIATE;")
        try:
            legacy_rows = conn.execute(
                "SELECT id, name, api_key, created_at FROM projects"
            ).fetchall()
            conn.execute(
                """
                CREATE TABLE projects_new (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL UNIQUE,
                    api_key_prefix TEXT NOT NULL,
                    api_key_hash TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL
                );
                """
            )
            for row in legacy_rows:
                raw_key = str(row["api_key"])
                conn.execute(
                    """
                    INSERT INTO projects_new (id, name, api_key_prefix, api_key_hash, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        row["id"],
                        row["name"],
                        api_key_prefix(raw_key),
                        hash_api_key(raw_key),
                        row["created_at"],
                    ),
                )
            conn.execute("DROP TABLE projects;")
            conn.execute("ALTER TABLE projects_new RENAME TO projects;")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_projects_api_key_prefix "
                "ON projects(api_key_prefix);"
            )
            fk_issues = conn.execute("PRAGMA foreign_key_check;").fetchall()
            if fk_issues:
                raise sqlite3.IntegrityError(
                    f"Foreign key integrity check failed during migration: {fk_issues}"
                )
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise
        finally:
            conn.execute("PRAGMA foreign_keys=ON;")
    finally:
        conn.close()


def init_db(db_path: Path | str) -> str | None:
    """Migrate legacy schema if present, create tables/indexes, and seed default project when empty.

    Returns the plaintext API key only when the default project is freshly seeded into an empty DB.
    """
    _migrate_legacy_projects_if_needed(db_path)

    seeded_api_key: str | None = None
    with get_connection(db_path, immediate=True) as conn:
        for statement in SCHEMA_STATEMENTS:
            conn.execute(statement)

        row = conn.execute("SELECT COUNT(*) AS cnt FROM projects").fetchone()
        if row is not None and row["cnt"] == 0:
            seeded_api_key = generate_api_key()
            conn.execute(
                """
                INSERT INTO projects (id, name, api_key_prefix, api_key_hash, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    str(uuid.uuid4()),
                    DEFAULT_PROJECT_NAME,
                    api_key_prefix(seeded_api_key),
                    hash_api_key(seeded_api_key),
                    utc_now_iso(),
                ),
            )
    return seeded_api_key
