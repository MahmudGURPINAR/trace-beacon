"""Core application services: ingestion pipeline, regression, spikes, and queries."""

from __future__ import annotations

import json
import secrets
import sqlite3
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .config import Settings
from .database import (
    api_key_prefix,
    format_utc_iso,
    generate_api_key,
    get_connection,
    hash_api_key,
    mask_api_key_prefix,
    parse_utc_iso,
    utc_now_iso,
)
from .fingerprint import compute_fingerprint
from .models import (
    AlertListResponse,
    EventDetail,
    HourlyStatBucket,
    HourlyStatsResponse,
    IngestEventRequest,
    IngestEventResponse,
    IssueDetailResponse,
    IssueListResponse,
    IssueStatus,
    IssueSummary,
    ProjectClearResponse,
    ProjectCreateResponse,
    ProjectSummary,
    SpikeAlertItem,
)
from .scrubber import scrub_text, scrub_value
from .sse import EventBroker


class DuplicateProjectError(Exception):
    """Raised when attempting to create a project with an existing name."""


def _row_to_issue_summary(row: sqlite3.Row) -> IssueSummary:
    return IssueSummary(
        id=row["id"],
        project_id=row["project_id"],
        fingerprint=row["fingerprint"],
        error_type=row["error_type"],
        title=row["title"],
        culprit=row["culprit"],
        level=row["level"],
        status=row["status"],
        occurrence_count=row["occurrence_count"],
        first_seen=row["first_seen"],
        last_seen=row["last_seen"],
    )


def _row_to_event_detail(row: sqlite3.Row) -> EventDetail:
    req_ctx = json.loads(row["request_context_json"]) if row["request_context_json"] else None
    extra = json.loads(row["extra_json"]) if row["extra_json"] else None
    return EventDetail(
        id=row["id"],
        issue_id=row["issue_id"],
        project_id=row["project_id"],
        error_type=row["error_type"],
        message=row["message"],
        stack_trace=row["stack_trace"],
        level=row["level"],
        environment=row["environment"],
        request_context=req_ctx,
        extra=extra,
        sdk_name=row["sdk_name"],
        sdk_version=row["sdk_version"],
        timestamp=row["timestamp"],
        received_at=row["received_at"],
    )


def _row_to_alert_item(row: sqlite3.Row) -> SpikeAlertItem:
    keys = row.keys()
    return SpikeAlertItem(
        id=row["id"],
        project_id=row["project_id"],
        project_name=row["project_name"] if "project_name" in keys else None,
        event_count=row["event_count"],
        window_minutes=row["window_minutes"],
        threshold=row["threshold"],
        triggered_at=row["triggered_at"],
        acknowledged=bool(row["acknowledged"]),
    )


def get_project_by_api_key(db_path: Path | str, api_key: str) -> dict[str, Any] | None:
    """Look up a project by X-API-Key using prefix lookup and constant-time SHA-256 verification."""
    if not api_key:
        return None
    prefix = api_key_prefix(api_key)
    incoming_hash = hash_api_key(api_key)
    with get_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT id, name, api_key_prefix, api_key_hash, created_at
            FROM projects
            WHERE api_key_prefix = ?
            """,
            (prefix,),
        ).fetchall()

    matched: dict[str, Any] | None = None
    for row in rows:
        if secrets.compare_digest(row["api_key_hash"], incoming_hash):
            matched = {
                "id": row["id"],
                "name": row["name"],
                "api_key_prefix": row["api_key_prefix"],
                "created_at": row["created_at"],
            }
    return matched


def get_project_by_id(db_path: Path | str, project_id: str) -> dict[str, Any] | None:
    """Look up a project by its ID."""
    if not project_id:
        return None
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT id, name, api_key_prefix, created_at FROM projects WHERE id = ?",
            (project_id,),
        ).fetchone()
    return dict(row) if row is not None else None


def get_project_by_name(db_path: Path | str, name: str) -> dict[str, Any] | None:
    """Look up a project by its exact name."""
    if not name:
        return None
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT id, name, api_key_prefix, created_at FROM projects WHERE name = ?",
            (name,),
        ).fetchone()
    return dict(row) if row is not None else None


def get_issue_by_fingerprint(
    db_path: Path | str,
    project_id: str,
    fingerprint: str,
) -> IssueSummary | None:
    """Look up an issue by project ID and fingerprint."""
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM issues WHERE project_id = ? AND fingerprint = ?",
            (project_id, fingerprint),
        ).fetchone()
    return _row_to_issue_summary(row) if row is not None else None


def ingest_event(
    settings: Settings,
    broker: EventBroker,
    project: dict[str, Any],
    payload: IngestEventRequest,
) -> IngestEventResponse:
    """Scrub, fingerprint, upsert issue with regression, store event, check spikes, publish SSE."""
    scrubbed_message = scrub_text(payload.message)
    scrubbed_stack = scrub_text(payload.stack_trace) if payload.stack_trace is not None else None
    scrubbed_req_ctx = (
        scrub_value(payload.request_context) if payload.request_context is not None else None
    )
    scrubbed_extra = scrub_value(payload.extra) if payload.extra is not None else None

    fingerprint, culprit = compute_fingerprint(
        payload.error_type,
        scrubbed_stack,
        scrubbed_message,
    )

    first_line = scrubbed_message.splitlines()[0].strip() if scrubbed_message else ""
    raw_title = f"{payload.error_type}: {first_line}" if first_line else payload.error_type
    title = raw_title[:240]

    received_at = utc_now_iso()
    event_timestamp = payload.timestamp or received_at
    event_id = str(uuid.uuid4())
    project_id = project["id"]

    req_ctx_json = (
        json.dumps(scrubbed_req_ctx, ensure_ascii=False) if scrubbed_req_ctx is not None else None
    )
    extra_json = (
        json.dumps(scrubbed_extra, ensure_ascii=False) if scrubbed_extra is not None else None
    )

    reopened = False
    spike_triggered = False
    spike_payload: dict[str, Any] | None = None

    with get_connection(settings.db_path, immediate=True) as conn:
        existing = conn.execute(
            """
            SELECT id, status, occurrence_count
            FROM issues
            WHERE project_id = ? AND fingerprint = ?
            """,
            (project_id, fingerprint),
        ).fetchone()

        if existing is not None:
            issue_id = existing["id"]
            current_status = existing["status"]
            occurrence_count = int(existing["occurrence_count"]) + 1
            if current_status == "resolved":
                status: IssueStatus = "reopened"
                reopened = True
            else:
                status = current_status
            conn.execute(
                """
                UPDATE issues
                SET status = ?, occurrence_count = ?, last_seen = ?, level = ?, title = ?
                WHERE id = ?
                """,
                (status, occurrence_count, received_at, payload.level, title, issue_id),
            )
        else:
            issue_id = str(uuid.uuid4())
            status = "open"
            occurrence_count = 1
            conn.execute(
                """
                INSERT INTO issues (
                    id, project_id, fingerprint, error_type, title, culprit,
                    level, status, occurrence_count, first_seen, last_seen
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    issue_id,
                    project_id,
                    fingerprint,
                    payload.error_type,
                    title,
                    culprit,
                    payload.level,
                    status,
                    occurrence_count,
                    received_at,
                    received_at,
                ),
            )

        conn.execute(
            """
            INSERT INTO events (
                id, issue_id, project_id, error_type, message, stack_trace,
                level, environment, request_context_json, extra_json,
                sdk_name, sdk_version, timestamp, received_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event_id,
                issue_id,
                project_id,
                payload.error_type,
                scrubbed_message,
                scrubbed_stack,
                payload.level,
                payload.environment,
                req_ctx_json,
                extra_json,
                payload.sdk_name,
                payload.sdk_version,
                event_timestamp,
                received_at,
            ),
        )

        now_dt = parse_utc_iso(received_at)
        window_start = format_utc_iso(now_dt - timedelta(minutes=settings.spike_window_minutes))
        count_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM events WHERE project_id = ? AND received_at >= ?",
            (project_id, window_start),
        ).fetchone()
        recent_count = int(count_row["cnt"]) if count_row is not None else 0

        if recent_count >= settings.spike_threshold:
            cooldown_start = format_utc_iso(
                now_dt - timedelta(minutes=settings.spike_cooldown_minutes)
            )
            existing_alert = conn.execute(
                """
                SELECT id FROM spike_alerts
                WHERE project_id = ? AND triggered_at >= ?
                LIMIT 1
                """,
                (project_id, cooldown_start),
            ).fetchone()
            if existing_alert is None:
                alert_id = str(uuid.uuid4())
                conn.execute(
                    """
                    INSERT INTO spike_alerts (
                        id, project_id, event_count, window_minutes, threshold,
                        triggered_at, acknowledged
                    ) VALUES (?, ?, ?, ?, ?, ?, 0)
                    """,
                    (
                        alert_id,
                        project_id,
                        recent_count,
                        settings.spike_window_minutes,
                        settings.spike_threshold,
                        received_at,
                    ),
                )
                spike_triggered = True
                spike_payload = {
                    "id": alert_id,
                    "project_id": project_id,
                    "project_name": project["name"],
                    "event_count": recent_count,
                    "window_minutes": settings.spike_window_minutes,
                    "threshold": settings.spike_threshold,
                    "triggered_at": received_at,
                    "acknowledged": False,
                }

    broker.publish(
        "event_ingested",
        {
            "event_id": event_id,
            "issue_id": issue_id,
            "project_id": project_id,
            "fingerprint": fingerprint,
            "error_type": payload.error_type,
            "title": title,
            "culprit": culprit,
            "level": payload.level,
            "status": status,
            "occurrence_count": occurrence_count,
            "reopened": reopened,
            "received_at": received_at,
        },
    )
    if spike_triggered and spike_payload is not None:
        broker.publish("spike_alert", spike_payload)

    return IngestEventResponse(
        event_id=event_id,
        issue_id=issue_id,
        fingerprint=fingerprint,
        status=status,
        occurrence_count=occurrence_count,
        reopened=reopened,
        spike_triggered=spike_triggered,
    )


def list_projects(db_path: Path | str) -> list[ProjectSummary]:
    """Return all projects with open/reopened issue counts and total event counts."""
    with get_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT
                p.id,
                p.name,
                p.api_key_prefix,
                p.created_at,
                (
                    SELECT COUNT(*)
                    FROM issues i
                    WHERE i.project_id = p.id AND i.status IN ('open', 'reopened')
                ) AS open_issues_count,
                (
                    SELECT COUNT(*)
                    FROM events e
                    WHERE e.project_id = p.id
                ) AS total_events_count
            FROM projects p
            ORDER BY p.created_at ASC
            """
        ).fetchall()

    return [
        ProjectSummary(
            id=row["id"],
            name=row["name"],
            api_key_prefix=mask_api_key_prefix(row["api_key_prefix"]),
            created_at=row["created_at"],
            open_issues_count=int(row["open_issues_count"]),
            total_events_count=int(row["total_events_count"]),
        )
        for row in rows
    ]


def create_project(db_path: Path | str, name: str) -> ProjectCreateResponse:
    """Create a new project, store only key prefix+hash, and return full api_key once."""
    project_id = str(uuid.uuid4())
    api_key = generate_api_key()
    prefix = api_key_prefix(api_key)
    key_hash = hash_api_key(api_key)
    created_at = utc_now_iso()
    try:
        with get_connection(db_path, immediate=True) as conn:
            conn.execute(
                """
                INSERT INTO projects (id, name, api_key_prefix, api_key_hash, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (project_id, name, prefix, key_hash, created_at),
            )
    except sqlite3.IntegrityError as exc:
        raise DuplicateProjectError(f"Project '{name}' already exists") from exc

    return ProjectCreateResponse(
        id=project_id,
        name=name,
        api_key_prefix=mask_api_key_prefix(prefix),
        api_key=api_key,
        created_at=created_at,
        open_issues_count=0,
        total_events_count=0,
    )


def delete_project(db_path: Path | str, broker: EventBroker, project_id: str) -> bool:
    """Delete a project and cascade all related issues, events, and alerts."""
    with get_connection(db_path, immediate=True) as conn:
        cursor = conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        deleted = cursor.rowcount > 0

    if deleted:
        broker.publish("project_deleted", {"project_id": project_id})
    return deleted


def clear_project_events(
    db_path: Path | str,
    broker: EventBroker,
    project_id: str,
) -> ProjectClearResponse | None:
    """Delete all events, issues, and spike alerts for a project while keeping the project."""
    with get_connection(db_path, immediate=True) as conn:
        exists = conn.execute(
            "SELECT id FROM projects WHERE id = ?",
            (project_id,),
        ).fetchone()
        if exists is None:
            return None

        events_cur = conn.execute("DELETE FROM events WHERE project_id = ?", (project_id,))
        issues_cur = conn.execute("DELETE FROM issues WHERE project_id = ?", (project_id,))
        alerts_cur = conn.execute("DELETE FROM spike_alerts WHERE project_id = ?", (project_id,))

        deleted_events = events_cur.rowcount
        deleted_issues = issues_cur.rowcount
        deleted_alerts = alerts_cur.rowcount

    broker.publish(
        "project_cleared",
        {
            "project_id": project_id,
            "deleted_issues": deleted_issues,
            "deleted_events": deleted_events,
            "deleted_alerts": deleted_alerts,
        },
    )

    return ProjectClearResponse(
        cleared=True,
        project_id=project_id,
        deleted_issues=deleted_issues,
        deleted_events=deleted_events,
        deleted_alerts=deleted_alerts,
    )


def _escape_like(value: str) -> str:
    """Escape SQL LIKE wildcards (\\, %, _) using backslash as the escape character."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def list_issues(
    db_path: Path | str,
    project_id: str | None = None,
    status: IssueStatus | None = None,
    q: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> IssueListResponse:
    """List issues filtered by project, status, and search query, ordered by last_seen DESC."""
    clean_project = project_id or None
    clean_status = status or None
    clean_pattern = f"%{_escape_like(q.strip().lower())}%" if q and q.strip() else None

    filter_params = (
        clean_project,
        clean_project,
        clean_status,
        clean_status,
        clean_pattern,
        clean_pattern,
        clean_pattern,
        clean_pattern,
    )

    with get_connection(db_path) as conn:
        total_row = conn.execute(
            r"""
            SELECT COUNT(*) AS cnt
            FROM issues
            WHERE (? IS NULL OR project_id = ?)
              AND (? IS NULL OR status = ?)
              AND (
                  ? IS NULL
                  OR LOWER(title) LIKE ? ESCAPE '\'
                  OR LOWER(error_type) LIKE ? ESCAPE '\'
                  OR LOWER(culprit) LIKE ? ESCAPE '\'
              )
            """,
            filter_params,
        ).fetchone()
        total = int(total_row["cnt"]) if total_row is not None else 0

        rows = conn.execute(
            r"""
            SELECT *
            FROM issues
            WHERE (? IS NULL OR project_id = ?)
              AND (? IS NULL OR status = ?)
              AND (
                  ? IS NULL
                  OR LOWER(title) LIKE ? ESCAPE '\'
                  OR LOWER(error_type) LIKE ? ESCAPE '\'
                  OR LOWER(culprit) LIKE ? ESCAPE '\'
              )
            ORDER BY last_seen DESC
            LIMIT ? OFFSET ?
            """,
            (*filter_params, limit, offset),
        ).fetchall()

    return IssueListResponse(
        items=[_row_to_issue_summary(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


def get_issue_detail(db_path: Path | str, issue_id: str) -> IssueDetailResponse | None:
    """Return issue metadata along with its latest event and up to 10 recent events."""
    with get_connection(db_path) as conn:
        issue_row = conn.execute(
            "SELECT * FROM issues WHERE id = ?",
            (issue_id,),
        ).fetchone()
        if issue_row is None:
            return None

        event_rows = conn.execute(
            """
            SELECT * FROM events
            WHERE issue_id = ?
            ORDER BY received_at DESC
            LIMIT 10
            """,
            (issue_id,),
        ).fetchall()

    recent_events = [_row_to_event_detail(row) for row in event_rows]
    latest_event = recent_events[0] if recent_events else None
    summary = _row_to_issue_summary(issue_row)

    return IssueDetailResponse(
        **summary.model_dump(),
        latest_event=latest_event,
        recent_events=recent_events,
    )


def update_issue_status(
    db_path: Path | str,
    broker: EventBroker,
    issue_id: str,
    status: IssueStatus,
) -> IssueSummary | None:
    """Update an issue's status and publish an issue_updated SSE event."""
    with get_connection(db_path, immediate=True) as conn:
        cursor = conn.execute(
            "UPDATE issues SET status = ? WHERE id = ?",
            (status, issue_id),
        )
        if cursor.rowcount == 0:
            return None
        row = conn.execute("SELECT * FROM issues WHERE id = ?", (issue_id,)).fetchone()

    if row is None:
        return None
    issue = _row_to_issue_summary(row)

    broker.publish(
        "issue_updated",
        {
            "issue_id": issue.id,
            "project_id": issue.project_id,
            "status": issue.status,
            "occurrence_count": issue.occurrence_count,
            "last_seen": issue.last_seen,
        },
    )
    return issue


def get_hourly_stats(
    db_path: Path | str,
    project_id: str | None = None,
) -> HourlyStatsResponse:
    """Return real zero-filled UTC hourly event counts over the last 24 hours."""
    now_utc = datetime.now(UTC)
    current_hour = now_utc.replace(minute=0, second=0, microsecond=0)
    start_hour = current_hour - timedelta(hours=23)
    start_iso = format_utc_iso(start_hour)

    bucket_keys = [
        (start_hour + timedelta(hours=offset)).strftime("%Y-%m-%dT%H:00:00Z")
        for offset in range(24)
    ]

    with get_connection(db_path) as conn:
        if project_id:
            rows = conn.execute(
                """
                SELECT substr(received_at, 1, 13) || ':00:00Z' AS hour_bucket, COUNT(*) AS cnt
                FROM events
                WHERE received_at >= ? AND project_id = ?
                GROUP BY hour_bucket
                """,
                (start_iso, project_id),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT substr(received_at, 1, 13) || ':00:00Z' AS hour_bucket, COUNT(*) AS cnt
                FROM events
                WHERE received_at >= ?
                GROUP BY hour_bucket
                """,
                (start_iso,),
            ).fetchall()

    counts_by_hour = {row["hour_bucket"]: int(row["cnt"]) for row in rows}
    buckets = [
        HourlyStatBucket(hour=hour_key, count=counts_by_hour.get(hour_key, 0))
        for hour_key in bucket_keys
    ]
    return HourlyStatsResponse(
        project_id=project_id,
        buckets=buckets,
        total=sum(bucket.count for bucket in buckets),
    )


def list_alerts(
    db_path: Path | str,
    project_id: str | None = None,
    active_only: bool = True,
) -> AlertListResponse:
    """Return spike alerts filtered by optional project_id and acknowledged flag."""
    clean_project = project_id or None
    active_flag = 1 if active_only else 0

    with get_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT sa.*, p.name AS project_name
            FROM spike_alerts sa
            JOIN projects p ON p.id = sa.project_id
            WHERE (? IS NULL OR sa.project_id = ?)
              AND (? = 0 OR sa.acknowledged = 0)
            ORDER BY sa.triggered_at DESC
            """,
            (clean_project, clean_project, active_flag),
        ).fetchall()

    return AlertListResponse(items=[_row_to_alert_item(row) for row in rows])


def acknowledge_alert(
    db_path: Path | str,
    broker: EventBroker,
    alert_id: str,
) -> SpikeAlertItem | None:
    """Mark a spike alert as acknowledged and broadcast an alert_acknowledged SSE event."""
    with get_connection(db_path, immediate=True) as conn:
        cursor = conn.execute(
            "UPDATE spike_alerts SET acknowledged = 1 WHERE id = ?",
            (alert_id,),
        )
        if cursor.rowcount == 0:
            return None
        row = conn.execute(
            """
            SELECT sa.*, p.name AS project_name
            FROM spike_alerts sa
            JOIN projects p ON p.id = sa.project_id
            WHERE sa.id = ?
            """,
            (alert_id,),
        ).fetchone()

    if row is None:
        return None
    alert = _row_to_alert_item(row)
    broker.publish(
        "alert_acknowledged",
        {
            "id": alert.id,
            "alert_id": alert.id,
            "project_id": alert.project_id,
            "project_name": alert.project_name,
            "acknowledged": alert.acknowledged,
        },
    )
    return alert
