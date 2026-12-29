"""Tests for /health, projects CRUD/clear/cascade, issues queries, real hourly stats, and SSE."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from app.config import Settings
from app.database import format_utc_iso
from app.main import create_app
from app.sse import EventBroker
from conftest import _assert_sqlite_files_unlocked_and_removed, make_event_payload
from fastapi.testclient import TestClient


def _parse_sse_frame(raw_frame: str) -> tuple[str, dict[str, Any]]:
    event_name = ""
    data_lines: list[str] = []
    for line in raw_frame.strip().splitlines():
        if line.startswith("event:"):
            event_name = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            data_lines.append(line.split(":", 1)[1].strip())
    return event_name, json.loads("\n".join(data_lines))


def test_health_endpoint(client: TestClient) -> None:
    """GET /health returns 200 with {'status': 'ok'}."""
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok"}


def test_projects_crud_conflict_clear_and_cascade_delete(
    app_factory: Callable[..., Any],
) -> None:
    """Projects support create, 409 conflict, list counts, clear events, and cascade delete."""
    with app_factory(spike_threshold=2) as bundle:
        client = bundle.client
        db_path = bundle.db_path

        created_res = client.post("/api/v1/projects", json={"name": "Ödeme Servisi"})
        assert created_res.status_code == 201
        project = created_res.json()
        assert project["name"] == "Ödeme Servisi"
        assert project["api_key"].startswith("tb_live_")
        assert project["api_key_prefix"].endswith("...")
        assert project["open_issues_count"] == 0
        assert project["total_events_count"] == 0

        # Duplicate project name returns 409 Conflict
        dup_res = client.post("/api/v1/projects", json={"name": "Ödeme Servisi"})
        assert dup_res.status_code == 409

        # Ingest 2 events to create an issue, 2 events, and 1 spike alert (threshold=2)
        headers = {"X-API-Key": project["api_key"]}
        ev1 = client.post(
            "/api/v1/ingest", json=make_event_payload(message="err 1"), headers=headers
        )
        ev2 = client.post(
            "/api/v1/ingest", json=make_event_payload(message="err 2"), headers=headers
        )
        assert ev1.status_code == 201
        assert ev2.status_code == 201
        assert ev2.json()["spike_triggered"] is True

        projects = client.get("/api/v1/projects").json()
        assert len(projects) == 2
        listed = next(p for p in projects if p["id"] == project["id"])
        assert "api_key" not in listed
        assert listed["api_key_prefix"] == project["api_key_prefix"]
        assert listed["open_issues_count"] == 1
        assert listed["total_events_count"] == 2

        # Clear project events deletes issues/events/alerts but preserves the project itself
        clear_res = client.delete(f"/api/v1/projects/{project['id']}/events")
        assert clear_res.status_code == 200
        clear_body = clear_res.json()
        assert clear_body == {
            "cleared": True,
            "project_id": project["id"],
            "deleted_issues": 1,
            "deleted_events": 2,
            "deleted_alerts": 1,
        }

        projects_after_clear = client.get("/api/v1/projects").json()
        listed_after_clear = next(p for p in projects_after_clear if p["id"] == project["id"])
        assert listed_after_clear["open_issues_count"] == 0
        assert listed_after_clear["total_events_count"] == 0

        # Non-existent project clear returns 404
        assert client.delete("/api/v1/projects/non-existent/events").status_code == 404

        # API key still works after clear; create fresh data before cascade delete
        fresh1 = client.post(
            "/api/v1/ingest", json=make_event_payload(message="fresh 1"), headers=headers
        )
        fresh2 = client.post(
            "/api/v1/ingest", json=make_event_payload(message="fresh 2"), headers=headers
        )
        assert fresh1.status_code == 201
        assert fresh2.status_code == 201

        del_res = client.delete(f"/api/v1/projects/{project['id']}")
        assert del_res.status_code == 200
        assert del_res.json() == {"deleted": True, "project_id": project["id"]}

        # Deleting again returns 404
        assert client.delete(f"/api/v1/projects/{project['id']}").status_code == 404

        # Verify SQLite ON DELETE CASCADE removed all child rows for the deleted project
        conn = sqlite3.connect(str(db_path))
        try:
            pid = project["id"]
            proj_cnt = conn.execute(
                "SELECT COUNT(*) FROM projects WHERE id = ?", (pid,)
            ).fetchone()[0]
            iss_cnt = conn.execute(
                "SELECT COUNT(*) FROM issues WHERE project_id = ?", (pid,)
            ).fetchone()[0]
            ev_cnt = conn.execute(
                "SELECT COUNT(*) FROM events WHERE project_id = ?", (pid,)
            ).fetchone()[0]
            alert_cnt = conn.execute(
                "SELECT COUNT(*) FROM spike_alerts WHERE project_id = ?", (pid,)
            ).fetchone()[0]
            assert (proj_cnt, iss_cnt, ev_cnt, alert_cnt) == (0, 0, 0, 0)
        finally:
            conn.close()


def test_issues_list_filter_search_pagination_detail_and_status_update(
    client: TestClient,
    demo_project: dict[str, Any],
) -> None:
    """Issues endpoints support project/status/search filters, pagination, detail, status update."""
    second_project = client.post("/api/v1/projects", json={"name": "Mobil API"}).json()

    demo_headers = {"X-API-Key": demo_project["api_key"]}
    second_headers = {"X-API-Key": second_project["api_key"]}

    r1 = client.post(
        "/api/v1/ingest",
        json=make_event_payload(
            error_type="ZeroDivisionError",
            message="cannot divide discount",
            stack_trace='File "pricing.py", line 12, in apply_discount',
            level="error",
        ),
        headers=demo_headers,
    )
    r2 = client.post(
        "/api/v1/ingest",
        json=make_event_payload(
            error_type="KeyError",
            message="missing session_id",
            stack_trace='File "auth.py", line 44, in load_session',
            level="warning",
        ),
        headers=demo_headers,
    )
    r3 = client.post(
        "/api/v1/ingest",
        json=make_event_payload(
            error_type="TimeoutError",
            message="gateway timeout",
            stack_trace='File "gateway.py", line 88, in send_payment',
            level="fatal",
        ),
        headers=second_headers,
    )
    assert r1.status_code == r2.status_code == r3.status_code == 201
    issue1_id = r1.json()["issue_id"]
    issue2_id = r2.json()["issue_id"]
    issue3_id = r3.json()["issue_id"]

    # Update issue2 status to resolved
    upd = client.patch(f"/api/v1/issues/{issue2_id}/status", json={"status": "resolved"})
    assert upd.status_code == 200
    assert upd.json()["status"] == "resolved"

    # Filter by project_id
    by_demo = client.get("/api/v1/issues", params={"project_id": demo_project["id"]}).json()
    assert by_demo["total"] == 2
    assert {item["id"] for item in by_demo["items"]} == {issue1_id, issue2_id}

    # Filter by status
    resolved_only = client.get("/api/v1/issues", params={"status": "resolved"}).json()
    assert resolved_only["total"] == 1
    assert resolved_only["items"][0]["id"] == issue2_id

    # Search by title / error_type / culprit (case-insensitive)
    by_culprit = client.get("/api/v1/issues", params={"q": "APPLY_DISCOUNT"}).json()
    assert by_culprit["total"] == 1
    assert by_culprit["items"][0]["id"] == issue1_id

    by_type = client.get("/api/v1/issues", params={"q": "timeouterror"}).json()
    assert by_type["total"] == 1
    assert by_type["items"][0]["id"] == issue3_id

    # Pagination
    page1 = client.get("/api/v1/issues", params={"limit": 2, "offset": 0}).json()
    page2 = client.get("/api/v1/issues", params={"limit": 2, "offset": 2}).json()
    assert page1["total"] == 3
    assert len(page1["items"]) == 2
    assert len(page2["items"]) == 1
    assert {i["id"] for i in page1["items"] + page2["items"]} == {issue1_id, issue2_id, issue3_id}

    # Detail & 404 checks
    detail = client.get(f"/api/v1/issues/{issue3_id}")
    assert detail.status_code == 200
    detail_json = detail.json()
    assert detail_json["culprit"] == "gateway.py:send_payment"
    assert detail_json["latest_event"]["message"] == "gateway timeout"
    assert len(detail_json["recent_events"]) == 1

    assert client.get("/api/v1/issues/non-existent").status_code == 404
    assert (
        client.patch("/api/v1/issues/non-existent/status", json={"status": "resolved"}).status_code
        == 404
    )


def test_issues_search_escapes_sql_like_wildcards(
    client: TestClient,
    demo_project: dict[str, Any],
) -> None:
    """Search query q matches %, _, and \\ literally rather than as SQL LIKE wildcards."""
    headers = {"X-API-Key": demo_project["api_key"]}

    def _ingest(error_type: str, message: str, culprit_fn: str) -> str:
        res = client.post(
            "/api/v1/ingest",
            json=make_event_payload(
                error_type=error_type,
                message=message,
                stack_trace=f'File "search.py", line 10, in {culprit_fn}',
            ),
            headers=headers,
        )
        assert res.status_code == 201
        return str(res.json()["issue_id"])

    id_percent = _ingest("ValueError", "discount reached 100% cap", "fnPercent")
    _ingest("ValueError", "discount reached 1000 units", "fnThousand")
    id_underscore = _ingest("KeyError", "missing user_id field", "fnUnderscore")
    _ingest("KeyError", "missing userXid field", "fnUserX")
    id_backslash = _ingest("OSError", r"cannot open C:\temp\report.csv", "fnBackslash")
    _ingest("RuntimeError", "plain error without special chars", "fnPlain")

    # Literal '%' must not match all rows
    res_pct = client.get("/api/v1/issues", params={"q": "%"}).json()
    assert res_pct["total"] == 1
    assert [item["id"] for item in res_pct["items"]] == [id_percent]

    # Literal '100%' matches only '100% cap', not '1000 units'
    res_100pct = client.get("/api/v1/issues", params={"q": "100%"}).json()
    assert res_100pct["total"] == 1
    assert [item["id"] for item in res_100pct["items"]] == [id_percent]

    # Literal '_' matches only rows containing an actual underscore
    res_under = client.get("/api/v1/issues", params={"q": "_"}).json()
    assert res_under["total"] == 1
    assert [item["id"] for item in res_under["items"]] == [id_underscore]

    # Literal 'user_id' must not match 'userXid'
    res_uid = client.get("/api/v1/issues", params={"q": "user_id"}).json()
    assert res_uid["total"] == 1
    assert [item["id"] for item in res_uid["items"]] == [id_underscore]

    # Literal backslash matches only the Windows path issue
    res_bs = client.get("/api/v1/issues", params={"q": "\\"}).json()
    assert res_bs["total"] == 1
    assert [item["id"] for item in res_bs["items"]] == [id_backslash]

    res_path = client.get("/api/v1/issues", params={"q": r"C:\temp\report"}).json()
    assert res_path["total"] == 1
    assert [item["id"] for item in res_path["items"]] == [id_backslash]


def test_hourly_stats_empty_zero_filled_and_real_ingest_counts(
    client: TestClient,
    db_path: Path,
    demo_project: dict[str, Any],
) -> None:
    """Hourly stats return 24 zero-filled UTC buckets when empty and real counts after ingestion."""
    empty_stats = client.get("/api/v1/stats/hourly").json()
    assert empty_stats["project_id"] is None
    assert empty_stats["total"] == 0
    assert len(empty_stats["buckets"]) == 24
    assert all(bucket["count"] == 0 for bucket in empty_stats["buckets"])

    # Verify timestamps are consecutive UTC hours ending at current UTC hour
    bucket_hours = [bucket["hour"] for bucket in empty_stats["buckets"]]
    assert bucket_hours == sorted(bucket_hours)
    assert len(set(bucket_hours)) == 24
    expected_current_hour = datetime.now(UTC).strftime("%Y-%m-%dT%H:00:00Z")
    assert bucket_hours[-1] == expected_current_hour

    # Ingest real events across two projects
    second_project = client.post("/api/v1/projects", json={"name": "Analitik"}).json()
    for idx in range(3):
        res = client.post(
            "/api/v1/ingest",
            json=make_event_payload(message=f"demo err {idx}"),
            headers={"X-API-Key": demo_project["api_key"]},
        )
        assert res.status_code == 201
    issue_id = res.json()["issue_id"]

    res_other = client.post(
        "/api/v1/ingest",
        json=make_event_payload(message="other project err"),
        headers={"X-API-Key": second_project["api_key"]},
    )
    assert res_other.status_code == 201

    all_stats = client.get("/api/v1/stats/hourly").json()
    assert all_stats["total"] == 4
    assert all_stats["buckets"][-1]["count"] == 4
    assert sum(b["count"] for b in all_stats["buckets"][:-1]) == 0

    demo_stats = client.get(
        "/api/v1/stats/hourly",
        params={"project_id": demo_project["id"]},
    ).json()
    assert demo_stats["project_id"] == demo_project["id"]
    assert demo_stats["total"] == 3
    assert demo_stats["buckets"][-1]["count"] == 3

    other_stats = client.get(
        "/api/v1/stats/hourly",
        params={"project_id": second_project["id"]},
    ).json()
    assert other_stats["total"] == 1
    assert other_stats["buckets"][-1]["count"] == 1

    # Insert one historical event 3 hours ago and one out-of-window event 26 hours ago
    now_utc = datetime.now(UTC)
    three_hours_ago = format_utc_iso(now_utc - timedelta(hours=3))
    too_old = format_utc_iso(now_utc - timedelta(hours=26))
    conn = sqlite3.connect(str(db_path))
    try:
        for ts in (three_hours_ago, too_old):
            conn.execute(
                """
                INSERT INTO events (
                    id, issue_id, project_id, error_type, message, stack_trace,
                    level, environment, request_context_json, extra_json,
                    sdk_name, sdk_version, timestamp, received_at
                ) VALUES (?, ?, ?, ?, ?, NULL, 'error', 'production', NULL, NULL, NULL, NULL, ?, ?)
                """,
                (str(uuid.uuid4()), issue_id, demo_project["id"], "RuntimeError", "hist", ts, ts),
            )
        conn.commit()
    finally:
        conn.close()

    with_history = client.get(
        "/api/v1/stats/hourly",
        params={"project_id": demo_project["id"]},
    ).json()
    assert with_history["total"] == 4
    assert with_history["buckets"][-1]["count"] == 3
    assert with_history["buckets"][-4]["count"] == 1


def test_event_broker_threadsafe_publish_heartbeat_and_bounded_queue() -> None:
    """EventBroker delivers sync events, emits ': ping', and drops oldest when queue is full."""

    async def _run() -> None:
        broker = EventBroker(max_queue_size=3)

        # 1. Stream connected frame, heartbeat ping, cross-thread publish, and clean close
        stream_gen = broker.stream(request=None, heartbeat_seconds=0.05)
        first_frame = await asyncio.wait_for(anext(stream_gen), timeout=1.0)
        assert _parse_sse_frame(first_frame) == ("connected", {"status": "connected"})

        ping_frame = await asyncio.wait_for(anext(stream_gen), timeout=1.0)
        assert ping_frame == ": ping\n\n"

        thread = threading.Thread(
            target=broker.publish,
            args=("event_ingested", {"event_id": "ev-thread-1"}),
        )
        thread.start()
        thread.join(timeout=2.0)

        live_frame = await asyncio.wait_for(anext(stream_gen), timeout=1.0)
        assert _parse_sse_frame(live_frame) == ("event_ingested", {"event_id": "ev-thread-1"})

        broker.close()
        remaining = [chunk async for chunk in stream_gen]
        assert remaining == []

        # 2. Slow subscriber queue overflow (maxsize=3) drops oldest without blocking publisher
        slow_broker = EventBroker(max_queue_size=3)
        sub = slow_broker.subscribe()
        _, queue = sub
        for idx in range(10):
            slow_broker.publish("event_ingested", {"seq": idx})

        assert queue.qsize() == 3
        seqs = [_parse_sse_frame(queue.get_nowait())[1]["seq"] for _ in range(3)]
        assert seqs == [7, 8, 9]
        slow_broker.unsubscribe(sub)

    asyncio.run(_run())


def test_sse_stream_endpoint_broadcasts_all_platform_event_types(tmp_path: Path) -> None:
    """GET /api/v1/stream emits all platform SSE event types end-to-end."""
    db_path = tmp_path / "sse_e2e.db"
    settings = Settings(
        db_path=db_path,
        spike_threshold=2,
        spike_window_minutes=5,
        spike_cooldown_minutes=5,
        sse_heartbeat_seconds=5.0,
    )
    application = create_app(settings)

    async def _run() -> None:
        async with application.router.lifespan_context(application):
            disconnect_event = asyncio.Event()
            sent_messages: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

            async def receive() -> dict[str, Any]:
                await disconnect_event.wait()
                return {"type": "http.disconnect"}

            async def send(message: dict[str, Any]) -> None:
                await sent_messages.put(message)

            scope = {
                "type": "http",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "method": "GET",
                "scheme": "http",
                "path": "/api/v1/stream",
                "raw_path": b"/api/v1/stream",
                "query_string": b"",
                "headers": [],
                "client": ("127.0.0.1", 55001),
                "server": ("127.0.0.1", 8010),
            }

            stream_task = asyncio.create_task(application(scope, receive, send))

            start_msg = await asyncio.wait_for(sent_messages.get(), timeout=2.0)
            assert start_msg["type"] == "http.response.start"
            assert start_msg["status"] == 200
            headers_map = {
                k.decode("latin-1").lower(): v.decode("latin-1")
                for k, v in start_msg["headers"]
            }
            assert headers_map["content-type"].startswith("text/event-stream")
            assert headers_map["cache-control"] == "no-cache"

            buffer = ""

            async def next_event() -> tuple[str, dict[str, Any]]:
                nonlocal buffer
                while "\n\n" not in buffer:
                    msg = await asyncio.wait_for(sent_messages.get(), timeout=2.0)
                    assert msg["type"] == "http.response.body"
                    buffer += msg.get("body", b"").decode("utf-8")
                raw_frame, buffer = buffer.split("\n\n", 1)
                return _parse_sse_frame(raw_frame)

            # 1. connected
            assert await next_event() == ("connected", {"status": "connected"})

            transport = httpx.ASGITransport(app=application)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1:8010"
            ) as ac:
                proj_res = await ac.post("/api/v1/projects", json={"name": "SSE Live Project"})
                assert proj_res.status_code == 201
                project = proj_res.json()
                api_headers = {"X-API-Key": project["api_key"]}

                # 2. event_ingested
                ev1_res = await ac.post(
                    "/api/v1/ingest",
                    json=make_event_payload(message="sse first error"),
                    headers=api_headers,
                )
                assert ev1_res.status_code == 201
                ev1 = ev1_res.json()

                ev_name, ev_data = await next_event()
                assert ev_name == "event_ingested"
                assert ev_data["event_id"] == ev1["event_id"]
                assert ev_data["issue_id"] == ev1["issue_id"]
                assert ev_data["project_id"] == project["id"]

                # 3. second ingest triggers event_ingested + spike_alert (threshold=2)
                ev2_res = await ac.post(
                    "/api/v1/ingest",
                    json=make_event_payload(message="sse second error"),
                    headers=api_headers,
                )
                assert ev2_res.status_code == 201
                assert ev2_res.json()["spike_triggered"] is True

                pair = [await next_event(), await next_event()]
                assert [name for name, _ in pair] == ["event_ingested", "spike_alert"]
                alert_id = pair[1][1]["id"]
                assert pair[1][1]["project_id"] == project["id"]
                assert pair[1][1]["event_count"] == 2

                # 3b. alert_acknowledged
                ack_res = await ac.patch(f"/api/v1/alerts/{alert_id}/acknowledge")
                assert ack_res.status_code == 200
                ack_name, ack_data = await next_event()
                assert ack_name == "alert_acknowledged"
                assert ack_data == {
                    "id": alert_id,
                    "alert_id": alert_id,
                    "project_id": project["id"],
                    "project_name": project["name"],
                    "acknowledged": True,
                }

                # 4. issue_updated
                patch_res = await ac.patch(
                    f"/api/v1/issues/{ev1['issue_id']}/status",
                    json={"status": "resolved"},
                )
                assert patch_res.status_code == 200
                upd_name, upd_data = await next_event()
                assert upd_name == "issue_updated"
                assert upd_data["issue_id"] == ev1["issue_id"]
                assert upd_data["status"] == "resolved"

                # 5. project_cleared
                clear_res = await ac.delete(f"/api/v1/projects/{project['id']}/events")
                assert clear_res.status_code == 200
                clr_name, clr_data = await next_event()
                assert clr_name == "project_cleared"
                assert clr_data["project_id"] == project["id"]
                assert clr_data["deleted_events"] == 2

                # 6. project_deleted
                del_res = await ac.delete(f"/api/v1/projects/{project['id']}")
                assert del_res.status_code == 200
                del_name, del_data = await next_event()
                assert del_name == "project_deleted"
                assert del_data["project_id"] == project["id"]

            disconnect_event.set()
            application.state.broker.close()
            await asyncio.wait_for(stream_task, timeout=2.0)

    asyncio.run(_run())
    _assert_sqlite_files_unlocked_and_removed(db_path)
