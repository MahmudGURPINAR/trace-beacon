"""Tests for startup seeding, event grouping, payload alias, regression, and spike alerts."""

from __future__ import annotations

import sqlite3
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from app.database import (
    API_KEY_PREFIX_LENGTH,
    DEFAULT_PROJECT_NAME,
    format_utc_iso,
    init_db,
)
from conftest import make_event_payload
from fastapi.testclient import TestClient


def test_first_startup_seeds_only_default_demo_project_with_zero_fake_data(
    client: TestClient,
    db_path: Path,
) -> None:
    """Fresh DB must contain only 'Varsayılan Demo Projesi' and zero fake issues/events/alerts."""
    projects = client.get("/api/v1/projects").json()
    assert len(projects) == 1
    demo = projects[0]
    assert demo["name"] == DEFAULT_PROJECT_NAME == "Varsayılan Demo Projesi"
    assert "api_key" not in demo
    assert "api_key_hash" not in demo
    assert demo["api_key_prefix"].startswith("tb_live_")
    assert demo["api_key_prefix"].endswith("...")
    assert len(demo["api_key_prefix"]) == API_KEY_PREFIX_LENGTH + 3
    assert demo["open_issues_count"] == 0
    assert demo["total_events_count"] == 0

    issues = client.get("/api/v1/issues").json()
    assert issues["items"] == []
    assert issues["total"] == 0

    alerts = client.get("/api/v1/alerts", params={"active_only": "false"}).json()
    assert alerts["items"] == []

    hourly = client.get("/api/v1/stats/hourly").json()
    assert len(hourly["buckets"]) == 24
    assert all(bucket["count"] == 0 for bucket in hourly["buckets"])
    assert hourly["total"] == 0

    # Verify directly in SQLite and ensure init_db is idempotent
    assert init_db(db_path) is None
    conn = sqlite3.connect(str(db_path))
    try:
        assert conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM issues").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM spike_alerts").fetchone()[0] == 0
    finally:
        conn.close()


def test_repeated_events_group_into_same_issue_and_update_counts_and_timestamps(
    client: TestClient,
    demo_project: dict[str, Any],
) -> None:
    """Events with the same fingerprint increment occurrence_count and preserve first_seen."""
    headers = {"X-API-Key": demo_project["api_key"]}

    first_payload = make_event_payload(
        message="division by zero on invoice 1",
        stack_trace=(
            'Traceback (most recent call last):\n  File "D:\\app\\math_ops.py", line 10, in div\n'
        ),
    )
    res1 = client.post("/api/v1/ingest", json=first_payload, headers=headers)
    assert res1.status_code == 201
    body1 = res1.json()
    assert body1["occurrence_count"] == 1
    assert body1["status"] == "open"
    assert body1["reopened"] is False

    detail1 = client.get(f"/api/v1/issues/{body1['issue_id']}").json()
    first_seen_initial = detail1["first_seen"]

    time.sleep(0.015)

    second_payload = make_event_payload(
        message="division by zero on invoice 99",
        stack_trace=(
            'Traceback (most recent call last):\n  File "/srv/app/math_ops.py", line 88, in div\n'
        ),
    )
    res2 = client.post("/api/v1/ingest", json=second_payload, headers=headers)
    assert res2.status_code == 201
    body2 = res2.json()
    assert body2["issue_id"] == body1["issue_id"]
    assert body2["fingerprint"] == body1["fingerprint"]
    assert body2["occurrence_count"] == 2
    assert body2["status"] == "open"
    assert body2["reopened"] is False

    detail2 = client.get(f"/api/v1/issues/{body1['issue_id']}").json()
    assert detail2["first_seen"] == first_seen_initial
    assert detail2["last_seen"] > first_seen_initial
    assert detail2["occurrence_count"] == 2
    assert len(detail2["recent_events"]) == 2
    assert detail2["latest_event"]["id"] == body2["event_id"]

    # Send 10 more events (12 total) and ensure recent_events caps at 10 newest
    for idx in range(10):
        extra_res = client.post(
            "/api/v1/ingest",
            json=make_event_payload(
                message=f"division by zero #{idx}",
                stack_trace=(
                    "Traceback (most recent call last):\n"
                    '  File "/srv/app/math_ops.py", line 90, in div\n'
                ),
            ),
            headers=headers,
        )
        assert extra_res.status_code == 201

    detail_many = client.get(f"/api/v1/issues/{body1['issue_id']}").json()
    assert detail_many["occurrence_count"] == 12
    assert len(detail_many["recent_events"]) == 10


def test_payload_alias_is_accepted_and_scrubbed_as_extra(
    client: TestClient,
    demo_project: dict[str, Any],
) -> None:
    """Ingest accepts 'payload' as an alias for 'extra' and scrubs it before storage."""
    headers = {"X-API-Key": demo_project["api_key"]}
    body = {
        "error_type": "KeyError",
        "message": "missing key 'price'",
        "payload": {
            "order_id": "ORD-77",
            "password": "alias_secret_password",
            "contact": "buyer@example.com",
        },
    }

    res = client.post("/api/v1/ingest", json=body, headers=headers)
    assert res.status_code == 201
    issue_id = res.json()["issue_id"]

    detail = client.get(f"/api/v1/issues/{issue_id}").json()
    assert detail["latest_event"]["extra"] == {
        "order_id": "ORD-77",
        "password": "[MASKED]",
        "contact": "[MASKED]",
    }


def test_regression_reopens_resolved_issue_and_moves_it_to_top_of_list(
    client: TestClient,
    demo_project: dict[str, Any],
) -> None:
    """Re-ingesting a resolved issue changes status to reopened and bubbles it to index 0."""
    headers = {"X-API-Key": demo_project["api_key"]}

    payload_a = make_event_payload(
        error_type="ZeroDivisionError",
        message="issue A",
        stack_trace='File "a.py", line 10, in func_a',
    )
    payload_b = make_event_payload(
        error_type="KeyError",
        message="issue B",
        stack_trace='File "b.py", line 20, in func_b',
    )

    res_a = client.post("/api/v1/ingest", json=payload_a, headers=headers)
    assert res_a.status_code == 201
    issue_a_id = res_a.json()["issue_id"]

    time.sleep(0.015)

    res_b = client.post("/api/v1/ingest", json=payload_b, headers=headers)
    assert res_b.status_code == 201
    issue_b_id = res_b.json()["issue_id"]

    before_order = [item["id"] for item in client.get("/api/v1/issues").json()["items"]]
    assert before_order == [issue_b_id, issue_a_id]

    resolve_res = client.patch(
        f"/api/v1/issues/{issue_a_id}/status",
        json={"status": "resolved"},
    )
    assert resolve_res.status_code == 200
    assert resolve_res.json()["status"] == "resolved"

    time.sleep(0.015)

    reopen_res = client.post("/api/v1/ingest", json=payload_a, headers=headers)
    assert reopen_res.status_code == 201
    reopen_body = reopen_res.json()
    assert reopen_body["issue_id"] == issue_a_id
    assert reopen_body["status"] == "reopened"
    assert reopen_body["reopened"] is True
    assert reopen_body["occurrence_count"] == 2

    issues_after = client.get("/api/v1/issues").json()["items"]
    assert [item["id"] for item in issues_after] == [issue_a_id, issue_b_id]
    assert issues_after[0]["status"] == "reopened"

    # Subsequent event on an already-reopened issue keeps status='reopened' with reopened=False
    repeat_res = client.post("/api/v1/ingest", json=payload_a, headers=headers)
    assert repeat_res.status_code == 201
    assert repeat_res.json()["status"] == "reopened"
    assert repeat_res.json()["reopened"] is False
    assert repeat_res.json()["occurrence_count"] == 3


def test_ignored_issue_status_is_preserved_on_new_events(
    client: TestClient,
    demo_project: dict[str, Any],
) -> None:
    """New occurrences of an ignored issue must not reopen it."""
    headers = {"X-API-Key": demo_project["api_key"]}
    payload = make_event_payload(
        error_type="DeprecationWarning",
        message="legacy endpoint used",
        stack_trace='File "legacy.py", line 5, in old_route',
    )

    first = client.post("/api/v1/ingest", json=payload, headers=headers)
    assert first.status_code == 201
    issue_id = first.json()["issue_id"]

    ignore_res = client.patch(
        f"/api/v1/issues/{issue_id}/status",
        json={"status": "ignored"},
    )
    assert ignore_res.status_code == 200
    assert ignore_res.json()["status"] == "ignored"

    second = client.post("/api/v1/ingest", json=payload, headers=headers)
    assert second.status_code == 201
    assert second.json()["status"] == "ignored"
    assert second.json()["reopened"] is False
    assert second.json()["occurrence_count"] == 2


def test_spike_alert_5min_10_events_cooldown_and_acknowledge(
    client: TestClient,
    db_path: Path,
    demo_project: dict[str, Any],
) -> None:
    """Default 5m/10-event threshold triggers one alert, respects cooldown, and supports ack."""
    headers = {"X-API-Key": demo_project["api_key"]}

    # First 9 events stay below threshold (10)
    for idx in range(9):
        res = client.post(
            "/api/v1/ingest",
            json=make_event_payload(message=f"storm error #{idx}"),
            headers=headers,
        )
        assert res.status_code == 201
        assert res.json()["spike_triggered"] is False

    assert client.get("/api/v1/alerts").json()["items"] == []

    # 10th event reaches threshold and triggers spike alert
    tenth = client.post(
        "/api/v1/ingest",
        json=make_event_payload(message="storm error #9"),
        headers=headers,
    )
    assert tenth.status_code == 201
    assert tenth.json()["spike_triggered"] is True

    active_alerts = client.get("/api/v1/alerts").json()["items"]
    assert len(active_alerts) == 1
    alert = active_alerts[0]
    assert alert["project_id"] == demo_project["id"]
    assert alert["project_name"] == DEFAULT_PROJECT_NAME
    assert alert["event_count"] == 10
    assert alert["window_minutes"] == 5
    assert alert["threshold"] == 10
    assert alert["acknowledged"] is False

    # 11th, 12th, 13th events inside 5-minute cooldown must NOT spam new alerts
    for idx in range(3):
        extra = client.post(
            "/api/v1/ingest",
            json=make_event_payload(message=f"cooldown error #{idx}"),
            headers=headers,
        )
        assert extra.status_code == 201
        assert extra.json()["spike_triggered"] is False

    assert len(client.get("/api/v1/alerts", params={"active_only": "false"}).json()["items"]) == 1

    # Acknowledge the alert
    ack = client.patch(f"/api/v1/alerts/{alert['id']}/acknowledge")
    assert ack.status_code == 200
    assert ack.json()["acknowledged"] is True

    assert client.get("/api/v1/alerts", params={"active_only": "true"}).json()["items"] == []
    all_alerts = client.get("/api/v1/alerts", params={"active_only": "false"}).json()["items"]
    assert len(all_alerts) == 1
    assert all_alerts[0]["acknowledged"] is True

    # Even after acknowledging, still within cooldown -> must not spam another alert
    still_cooling = client.post(
        "/api/v1/ingest",
        json=make_event_payload(message="still in cooldown"),
        headers=headers,
    )
    assert still_cooling.status_code == 201
    assert still_cooling.json()["spike_triggered"] is False

    # Backdate previous alert beyond 5-minute cooldown -> next event triggers a new spike alert
    expired_ts = format_utc_iso(datetime.now(UTC) - timedelta(minutes=6))
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "UPDATE spike_alerts SET triggered_at = ? WHERE id = ?",
            (expired_ts, alert["id"]),
        )
        conn.commit()
    finally:
        conn.close()

    after_cooldown = client.post(
        "/api/v1/ingest",
        json=make_event_payload(message="after cooldown expired"),
        headers=headers,
    )
    assert after_cooldown.status_code == 201
    assert after_cooldown.json()["spike_triggered"] is True
    assert len(client.get("/api/v1/alerts", params={"active_only": "true"}).json()["items"]) == 1
    assert len(client.get("/api/v1/alerts", params={"active_only": "false"}).json()["items"]) == 2

    # Non-existent alert acknowledge returns 404
    missing_ack = client.patch("/api/v1/alerts/non-existent-id/acknowledge")
    assert missing_ack.status_code == 404
