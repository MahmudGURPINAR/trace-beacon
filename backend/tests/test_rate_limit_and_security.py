"""Security, authentication, strict schema validation, rate limit, CORS, and SQLi tests."""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from app.auth import EphemeralLabTokenStore
from app.config import Settings
from app.database import (
    API_KEY_PREFIX_LENGTH,
    DEFAULT_PROJECT_NAME,
    hash_api_key,
    init_db,
    utc_now_iso,
)
from app.main import create_app
from app.models import MAX_FREEFORM_JSON_BYTES
from app.rate_limiter import SlidingWindowRateLimiter
from app.routers.lab import _resolve_ingest_base_url
from conftest import _assert_sqlite_files_unlocked_and_removed, make_event_payload
from fastapi.testclient import TestClient
from starlette.requests import Request


def test_missing_blank_or_invalid_api_key_returns_401(client: TestClient) -> None:
    """Ingest rejects missing, blank, or unknown X-API-Key with HTTP 401."""
    payload = make_event_payload()

    no_header = client.post("/api/v1/ingest", json=payload)
    assert no_header.status_code == 401

    blank_header = client.post("/api/v1/ingest", json=payload, headers={"X-API-Key": "   "})
    assert blank_header.status_code == 401

    wrong_header = client.post(
        "/api/v1/ingest",
        json=payload,
        headers={"X-API-Key": "tb_live_00000000000000000000000000000000"},
    )
    assert wrong_header.status_code == 401

    # Auth runs before body validation so unauthenticated invalid bodies still return 401
    unauth_bad_body = client.post("/api/v1/ingest", json={})
    assert unauth_bad_body.status_code == 401


def test_invalid_schema_and_extra_fields_return_422(
    client: TestClient,
    demo_project: dict[str, Any],
) -> None:
    """Strict Pydantic schemas reject missing fields, invalid enums/timestamps, and extra keys."""
    headers = {"X-API-Key": demo_project["api_key"]}

    bad_payloads = [
        {"message": "missing error_type"},
        {"error_type": "   ", "message": "blank error_type"},
        {"error_type": "ValueError"},
        {"error_type": "ValueError", "message": "bad level", "level": "critical"},
        {"error_type": "ValueError", "message": "blank env", "environment": "   "},
        {"error_type": "ValueError", "message": "bad ts", "timestamp": "not-an-iso-date"},
        {"error_type": "ValueError", "message": "extra key", "unknown_field": "forbidden"},
    ]
    for bad in bad_payloads:
        res = client.post("/api/v1/ingest", json=bad, headers=headers)
        assert res.status_code == 422, f"Expected 422 for payload {bad}, got {res.status_code}"

    # Project creation strict validation
    assert client.post("/api/v1/projects", json={"name": "   "}).status_code == 422
    assert (
        client.post("/api/v1/projects", json={"name": "Valid", "injected": True}).status_code
        == 422
    )

    # Issue status update strict validation
    valid = client.post("/api/v1/ingest", json=make_event_payload(), headers=headers)
    assert valid.status_code == 201
    issue_id = valid.json()["issue_id"]

    assert (
        client.patch(f"/api/v1/issues/{issue_id}/status", json={"status": "closed"}).status_code
        == 422
    )
    assert (
        client.patch(
            f"/api/v1/issues/{issue_id}/status",
            json={"status": "resolved", "extra_prop": 1},
        ).status_code
        == 422
    )


def test_project_rate_limit_returns_429_with_retry_after_ge_1(
    app_factory: Callable[..., Any],
) -> None:
    """Exceeding project rate limit returns 429 + Retry-After >= 1 without blocking others."""
    with app_factory(
        rate_limit_window_seconds=60, rate_limit_project=3, rate_limit_ip=50
    ) as bundle:
        client = bundle.client
        project_1 = client.get("/api/v1/projects").json()[0]
        assert "api_key" not in project_1
        assert bundle.demo_api_key is not None
        project_1_key = bundle.demo_api_key
        project_2 = client.post("/api/v1/projects", json={"name": "Second Project"}).json()

        for _ in range(3):
            ok = client.post(
                "/api/v1/ingest",
                json=make_event_payload(),
                headers={"X-API-Key": project_1_key},
            )
            assert ok.status_code == 201

        blocked = client.post(
            "/api/v1/ingest",
            json=make_event_payload(),
            headers={"X-API-Key": project_1_key},
        )
        assert blocked.status_code == 429
        assert "Retry-After" in blocked.headers
        assert int(blocked.headers["Retry-After"]) >= 1

        # Independent project quota still allows ingest
        other_ok = client.post(
            "/api/v1/ingest",
            json=make_event_payload(),
            headers={"X-API-Key": project_2["api_key"]},
        )
        assert other_ok.status_code == 201

        # Reset clears windows
        bundle.app.state.rate_limiter.reset()
        after_reset = client.post(
            "/api/v1/ingest",
            json=make_event_payload(),
            headers={"X-API-Key": project_1_key},
        )
        assert after_reset.status_code == 201


def test_ip_rate_limit_returns_429_with_retry_after_ge_1(
    app_factory: Callable[..., Any],
) -> None:
    """Exceeding IP rate limit returns 429 + Retry-After >= 1 across projects from same IP."""
    with app_factory(
        rate_limit_window_seconds=60, rate_limit_project=50, rate_limit_ip=3
    ) as bundle:
        client = bundle.client
        project_1 = client.get("/api/v1/projects").json()[0]
        assert "api_key" not in project_1
        assert bundle.demo_api_key is not None
        project_1_key = bundle.demo_api_key
        project_2 = client.post("/api/v1/projects", json={"name": "Another Project"}).json()

        assert (
            client.post(
                "/api/v1/ingest",
                json=make_event_payload(),
                headers={"X-API-Key": project_1_key},
            ).status_code
            == 201
        )
        assert (
            client.post(
                "/api/v1/ingest",
                json=make_event_payload(),
                headers={"X-API-Key": project_1_key},
            ).status_code
            == 201
        )
        assert (
            client.post(
                "/api/v1/ingest",
                json=make_event_payload(),
                headers={"X-API-Key": project_2["api_key"]},
            ).status_code
            == 201
        )

        # 4th request from same IP hits IP limit before project limit
        blocked = client.post(
            "/api/v1/ingest",
            json=make_event_payload(),
            headers={"X-API-Key": project_2["api_key"]},
        )
        assert blocked.status_code == 429
        assert "Retry-After" in blocked.headers
        assert int(blocked.headers["Retry-After"]) >= 1
        assert "IP rate limit" in blocked.json()["detail"]


def test_sliding_window_rate_limiter_recovers_after_window_expires() -> None:
    """SlidingWindowRateLimiter allows traffic again once older hits age out of the window."""
    now = 100.0
    limiter = SlidingWindowRateLimiter(
        window_seconds=10,
        project_limit=2,
        ip_limit=2,
        clock=lambda: now,
    )

    assert limiter.allow_project("p1") == (True, 0)
    now = 103.0
    assert limiter.allow_project("p1") == (True, 0)

    allowed, retry_after = limiter.allow_project("p1")
    assert allowed is False
    assert retry_after == 7

    now = 110.1
    assert limiter.allow_project("p1") == (True, 0)


def test_rate_limiter_prunes_expired_ip_and_project_keys() -> None:
    """Expired keys are removed from both _ip_hits and _project_hits on periodic pruning."""
    now = 100.0
    limiter = SlidingWindowRateLimiter(
        window_seconds=10,
        project_limit=5,
        ip_limit=5,
        max_keys=100,
        clock=lambda: now,
    )

    for idx in range(5):
        assert limiter.allow_ip(f"10.0.0.{idx}") == (True, 0)
        assert limiter.allow_project(f"proj-{idx}") == (True, 0)
    assert len(limiter._ip_hits) == 5
    assert len(limiter._project_hits) == 5

    # Advance past window_seconds so periodic prune cleans expired entries in both maps
    now = 111.0
    assert limiter.allow_ip("10.0.0.99") == (True, 0)
    assert limiter.allow_project("proj-99") == (True, 0)
    assert list(limiter._ip_hits.keys()) == ["10.0.0.99"]
    assert list(limiter._project_hits.keys()) == ["proj-99"]


def test_rate_limiter_max_keys_caps_spoofed_ip_flood_and_recovers() -> None:
    """max_keys bounds memory under spoofed floods, returns Retry-After >= 1, and recovers."""
    with pytest.raises(ValueError, match="max_keys"):
        SlidingWindowRateLimiter(max_keys=0)

    now = 200.0
    limiter = SlidingWindowRateLimiter(
        window_seconds=10,
        project_limit=5,
        ip_limit=5,
        max_keys=3,
        clock=lambda: now,
    )

    assert limiter.allow_ip("192.0.2.1") == (True, 0)
    now = 202.0
    assert limiter.allow_ip("192.0.2.2") == (True, 0)
    now = 204.0
    assert limiter.allow_ip("192.0.2.3") == (True, 0)

    # Existing key still allowed while table is full; pushes 192.0.2.1 full expiry to 215.0
    now = 205.0
    assert limiter.allow_ip("192.0.2.1") == (True, 0)

    # Spoofed unknown IP flood must be rejected without growing _ip_hits beyond max_keys
    now = 206.0
    for idx in range(50):
        allowed, retry_after = limiter.allow_ip(f"198.51.100.{idx}")
        assert allowed is False
        # Earliest fully expiring bucket is 192.0.2.2 (202.0 + 10.0 = 212.0 -> 6s remaining)
        assert retry_after == 6
    assert len(limiter._ip_hits) == 3

    # Just before earliest bucket expires, flood still rejected with retry_after >= 1
    now = 211.5
    allowed, retry_after = limiter.allow_ip("198.51.100.200")
    assert allowed is False
    assert retry_after >= 1
    assert len(limiter._ip_hits) == 3

    # Once 192.0.2.2 expires at 212.0, slot opens and new IP is accepted
    now = 212.0
    assert limiter.allow_ip("198.51.100.201") == (True, 0)
    assert "192.0.2.2" not in limiter._ip_hits
    assert len(limiter._ip_hits) == 3

    # reset() clears all buckets and internal tracking
    limiter.reset()
    assert limiter._ip_hits == {}
    assert limiter._project_hits == {}
    assert limiter.allow_ip("203.0.113.1") == (True, 0)


def test_freeform_dict_size_limit_64kb_and_utf8_byte_counting(
    client: TestClient,
    demo_project: dict[str, Any],
) -> None:
    """Ingest enforces combined 64 KB UTF-8 JSON limit across extra and request_context."""
    headers = {"X-API-Key": demo_project["api_key"]}
    overhead = len(json.dumps({"d": ""}, ensure_ascii=False).encode("utf-8"))

    # Exact at-limit (65,536 bytes) succeeds with 201
    at_limit_extra = {"d": "a" * (MAX_FREEFORM_JSON_BYTES - overhead)}
    at_limit_size = len(json.dumps(at_limit_extra, ensure_ascii=False).encode("utf-8"))
    assert at_limit_size == MAX_FREEFORM_JSON_BYTES
    res_ok = client.post(
        "/api/v1/ingest",
        json=make_event_payload(extra=at_limit_extra),
        headers=headers,
    )
    assert res_ok.status_code == 201

    # extra > 64 KB returns 422 (both directly and via 'payload' alias)
    over_extra = {"d": "a" * (MAX_FREEFORM_JSON_BYTES - overhead + 1)}
    assert (
        client.post(
            "/api/v1/ingest",
            json=make_event_payload(extra=over_extra),
            headers=headers,
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/ingest",
            json=make_event_payload(payload=over_extra),
            headers=headers,
        ).status_code
        == 422
    )

    # request_context > 64 KB returns 422
    assert (
        client.post(
            "/api/v1/ingest",
            json=make_event_payload(request_context=over_extra),
            headers=headers,
        ).status_code
        == 422
    )

    # Combined extra + request_context > 64 KB (each ~40 KB individually) returns 422
    half_chunk = {"d": "b" * 40_000}
    assert (
        client.post(
            "/api/v1/ingest",
            json=make_event_payload(extra=half_chunk, request_context=half_chunk),
            headers=headers,
        ).status_code
        == 422
    )

    # Multi-byte UTF-8 counting: 4-byte emoji * 16,384 = 65,536 bytes + JSON overhead > 64 KB -> 422
    utf8_over = {"d": "🔥" * 16_384}
    assert len(utf8_over["d"]) < MAX_FREEFORM_JSON_BYTES
    assert len(json.dumps(utf8_over, ensure_ascii=False).encode("utf-8")) > MAX_FREEFORM_JSON_BYTES
    assert (
        client.post(
            "/api/v1/ingest",
            json=make_event_payload(extra=utf8_over),
            headers=headers,
        ).status_code
        == 422
    )

    # Multi-byte UTF-8 under 64 KB succeeds with 201
    utf8_ok = {"d": "🔥" * 16_000}
    assert len(json.dumps(utf8_ok, ensure_ascii=False).encode("utf-8")) <= MAX_FREEFORM_JSON_BYTES
    assert (
        client.post(
            "/api/v1/ingest",
            json=make_event_payload(extra=utf8_ok),
            headers=headers,
        ).status_code
        == 201
    )


def test_cors_allows_loopback_rejects_external_origins_and_disables_credentials(
    client: TestClient,
) -> None:
    """CORS permits loopback origins, blocks external origins, and never allows credentials."""
    for allowed_origin in (
        "http://localhost:5174",
        "http://127.0.0.1:5174",
        "http://localhost:3000",
    ):
        preflight = client.options(
            "/api/v1/ingest",
            headers={
                "Origin": allowed_origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Content-Type, X-API-Key, X-Admin-Token",
            },
        )
        assert preflight.status_code == 200
        assert preflight.headers.get("access-control-allow-origin") == allowed_origin
        assert preflight.headers.get("access-control-allow-credentials") is None

        simple = client.get("/health", headers={"Origin": allowed_origin})
        assert simple.status_code == 200
        assert simple.headers.get("access-control-allow-origin") == allowed_origin
        assert simple.headers.get("access-control-allow-credentials") is None

    for blocked_origin in (
        "https://evil.example.com",
        "http://localhost.evil.com",
        "http://127.0.0.1.evil.com:5174",
        "https://attacker.io:5174",
    ):
        preflight = client.options(
            "/api/v1/ingest",
            headers={
                "Origin": blocked_origin,
                "Access-Control-Request-Method": "POST",
            },
        )
        assert preflight.headers.get("access-control-allow-origin") is None
        assert preflight.headers.get("access-control-allow-credentials") is None

        simple = client.get("/health", headers={"Origin": blocked_origin})
        assert simple.status_code == 200
        assert simple.headers.get("access-control-allow-origin") is None
        assert simple.headers.get("access-control-allow-credentials") is None


def test_sql_injection_payloads_in_search_and_filters_are_neutralized(
    client: TestClient,
    demo_project: dict[str, Any],
) -> None:
    """Parameterized SQL neutralizes SQLi payloads in issue search, filters, alerts, and stats."""
    headers = {"X-API-Key": demo_project["api_key"]}
    assert (
        client.post(
            "/api/v1/ingest",
            json=make_event_payload(
                error_type="ZeroDivisionError",
                message="division by zero",
                stack_trace='File "calc.py", line 10, in divide',
            ),
            headers=headers,
        ).status_code
        == 201
    )
    assert (
        client.post(
            "/api/v1/ingest",
            json=make_event_payload(
                error_type="KeyError",
                message="missing key",
                stack_trace='File "store.py", line 22, in fetch',
            ),
            headers=headers,
        ).status_code
        == 201
    )

    sqli_inputs = [
        "' OR '1'='1",
        "'; DROP TABLE issues; --",
        '" UNION SELECT id, name, api_key, created_at FROM projects --',
        "%' OR 1=1 --",
    ]

    for sqli in sqli_inputs:
        res_q = client.get("/api/v1/issues", params={"q": sqli})
        assert res_q.status_code == 200
        assert res_q.json()["items"] == []
        assert res_q.json()["total"] == 0

        res_proj = client.get("/api/v1/issues", params={"project_id": sqli})
        assert res_proj.status_code == 200
        assert res_proj.json()["items"] == []

        res_alerts = client.get(
            "/api/v1/alerts",
            params={"project_id": sqli, "active_only": "false"},
        )
        assert res_alerts.status_code == 200
        assert res_alerts.json()["items"] == []

        res_stats = client.get("/api/v1/stats/hourly", params={"project_id": sqli})
        assert res_stats.status_code == 200
        assert res_stats.json()["total"] == 0

    # Ensure tables and records were never altered or dropped
    intact = client.get("/api/v1/issues").json()
    assert intact["total"] == 2
    assert len(client.get("/api/v1/projects").json()) == 1


def test_api_keys_are_hashed_in_sqlite_masked_on_list_and_returned_once_on_create(
    client: TestClient,
    db_path: Path,
    demo_project: dict[str, Any],
) -> None:
    """projects stores only prefix+SHA-256 hash; GET masks keys; POST returns full key once."""
    created_res = client.post("/api/v1/projects", json={"name": "Hashed Key Service"})
    assert created_res.status_code == 201
    created = created_res.json()
    full_key = created["api_key"]
    assert full_key.startswith("tb_live_")
    assert created["api_key_prefix"] == f"{full_key[:API_KEY_PREFIX_LENGTH]}..."

    # GET /api/v1/projects never exposes plaintext api_key or api_key_hash
    listed = client.get("/api/v1/projects").json()
    assert len(listed) == 2
    for item in listed:
        assert "api_key" not in item
        assert "api_key_hash" not in item
        assert item["api_key_prefix"].endswith("...")
        assert len(item["api_key_prefix"]) == API_KEY_PREFIX_LENGTH + 3

    # Direct SQLite check: zero plaintext keys and no legacy api_key column
    conn = sqlite3.connect(str(db_path))
    try:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(projects)").fetchall()}
        assert "api_key" not in cols
        assert {"id", "name", "api_key_prefix", "api_key_hash", "created_at"} <= cols
        rows = conn.execute("SELECT * FROM projects").fetchall()
    finally:
        conn.close()

    raw_dump = " ".join(str(col) for row in rows for col in row)
    assert demo_project["api_key"] not in raw_dump
    assert full_key not in raw_dump
    assert hash_api_key(demo_project["api_key"]) in raw_dump
    assert hash_api_key(full_key) in raw_dump

    # Full key authenticates ingest; masked prefix is rejected with 401
    assert (
        client.post(
            "/api/v1/ingest",
            json=make_event_payload(),
            headers={"X-API-Key": full_key},
        ).status_code
        == 201
    )
    assert (
        client.post(
            "/api/v1/ingest",
            json=make_event_payload(),
            headers={"X-API-Key": created["api_key_prefix"]},
        ).status_code
        == 401
    )


def test_legacy_sqlite_db_migrates_without_losing_child_rows(tmp_path: Path) -> None:
    """Legacy projects.api_key schema migrates to prefix+hash while preserving all child rows."""
    legacy_db = tmp_path / "legacy_trace_beacon.db"
    legacy_key = "tb_live_11223344556677889900aabbccddeeff"
    project_id = str(uuid.uuid4())
    issue_id = str(uuid.uuid4())
    event_id = str(uuid.uuid4())
    alert_id = str(uuid.uuid4())
    ts = utc_now_iso()

    conn = sqlite3.connect(str(legacy_db))
    try:
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.executescript(
            """
            CREATE TABLE projects (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL UNIQUE,
                api_key TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL
            );
            CREATE TABLE issues (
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
            CREATE TABLE events (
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
            CREATE TABLE spike_alerts (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                event_count INTEGER NOT NULL,
                window_minutes INTEGER NOT NULL,
                threshold INTEGER NOT NULL,
                triggered_at TEXT NOT NULL,
                acknowledged INTEGER NOT NULL DEFAULT 0
            );
            """
        )
        conn.execute(
            "INSERT INTO projects (id, name, api_key, created_at) VALUES (?, ?, ?, ?)",
            (project_id, "Legacy Prod", legacy_key, ts),
        )
        conn.execute(
            """
            INSERT INTO issues (
                id, project_id, fingerprint, error_type, title, culprit,
                level, status, occurrence_count, first_seen, last_seen
            ) VALUES (?, ?, ?, ?, ?, ?, 'error', 'open', 1, ?, ?)
            """,
            (
                issue_id,
                project_id,
                "f" * 64,
                "RuntimeError",
                "RuntimeError: old",
                "old.py:run",
                ts,
                ts,
            ),
        )
        conn.execute(
            """
            INSERT INTO events (
                id, issue_id, project_id, error_type, message, stack_trace,
                level, environment, request_context_json, extra_json,
                sdk_name, sdk_version, timestamp, received_at
            ) VALUES (
                ?, ?, ?, 'RuntimeError', 'old', NULL, 'error', 'production',
                NULL, NULL, NULL, NULL, ?, ?
            )
            """,
            (event_id, issue_id, project_id, ts, ts),
        )
        conn.execute(
            """
            INSERT INTO spike_alerts (
                id, project_id, event_count, window_minutes, threshold, triggered_at, acknowledged
            ) VALUES (?, ?, 10, 5, 10, ?, 0)
            """,
            (alert_id, project_id, ts),
        )
        conn.commit()
    finally:
        conn.close()

    try:
        # Migration runs via init_db and preserves existing projects (returns None)
        assert init_db(legacy_db) is None

        conn = sqlite3.connect(str(legacy_db))
        try:
            cols = {row[1] for row in conn.execute("PRAGMA table_info(projects)").fetchall()}
            assert "api_key" not in cols
            assert {"api_key_prefix", "api_key_hash"} <= cols
            proj_row = conn.execute(
                "SELECT id, name, api_key_prefix, api_key_hash FROM projects WHERE id = ?",
                (project_id,),
            ).fetchone()
            assert proj_row == (
                project_id,
                "Legacy Prod",
                legacy_key[:API_KEY_PREFIX_LENGTH],
                hash_api_key(legacy_key),
            )
            assert legacy_key not in " ".join(str(x) for x in proj_row)
            assert conn.execute("SELECT id FROM issues").fetchall() == [(issue_id,)]
            assert conn.execute("SELECT id FROM events").fetchall() == [(event_id,)]
            assert conn.execute("SELECT id FROM spike_alerts").fetchall() == [(alert_id,)]
        finally:
            conn.close()

        # App startup works cleanly and original legacy key still authenticates ingest
        app = create_app(Settings(db_path=legacy_db))
        with TestClient(app) as tc:
            projects = tc.get("/api/v1/projects").json()
            assert len(projects) == 1
            assert projects[0]["id"] == project_id
            assert "api_key" not in projects[0]
            assert projects[0]["api_key_prefix"] == f"{legacy_key[:API_KEY_PREFIX_LENGTH]}..."

            ingest_res = tc.post(
                "/api/v1/ingest",
                json=make_event_payload(message="post-migration event"),
                headers={"X-API-Key": legacy_key},
            )
            assert ingest_res.status_code == 201
    finally:
        _assert_sqlite_files_unlocked_and_removed(legacy_db)


def test_admin_token_protects_all_seven_management_endpoints_when_configured(
    app_factory: Callable[..., Any],
) -> None:
    """Configured admin token protects all 7 mutating routes while GET and ingest stay open."""
    token = "tb-admin-test-token-42"
    admin_headers = {"X-Admin-Token": token}
    wrong_headers = {"X-Admin-Token": "wrong-token"}

    with app_factory(admin_token=token, spike_threshold=1) as bundle:
        client = bundle.client
        assert bundle.demo_api_key is not None
        ingest_headers = {"X-API-Key": bundle.demo_api_key}

        # GET endpoints and POST /api/v1/ingest work WITHOUT X-Admin-Token
        assert client.get("/health").status_code == 200
        demo = client.get("/api/v1/projects").json()[0]
        assert client.get("/api/v1/issues").status_code == 200
        assert client.get("/api/v1/alerts").status_code == 200
        assert client.get("/api/v1/stats/hourly").status_code == 200

        ev = client.post("/api/v1/ingest", json=make_event_payload(), headers=ingest_headers)
        assert ev.status_code == 201
        issue_id = ev.json()["issue_id"]
        alert_id = client.get("/api/v1/alerts").json()["items"][0]["id"]

        # 1. POST /api/v1/projects
        assert client.post("/api/v1/projects", json={"name": "Admin Protected"}).status_code == 401
        assert (
            client.post(
                "/api/v1/projects",
                json={"name": "Admin Protected"},
                headers=wrong_headers,
            ).status_code
            == 401
        )
        created = client.post(
            "/api/v1/projects",
            json={"name": "Admin Protected"},
            headers=admin_headers,
        )
        assert created.status_code == 201
        created_id = created.json()["id"]

        # 2. PATCH /api/v1/issues/{id}/status
        assert (
            client.patch(
                f"/api/v1/issues/{issue_id}/status", json={"status": "resolved"}
            ).status_code
            == 401
        )
        assert (
            client.patch(
                f"/api/v1/issues/{issue_id}/status",
                json={"status": "resolved"},
                headers=wrong_headers,
            ).status_code
            == 401
        )
        assert (
            client.patch(
                f"/api/v1/issues/{issue_id}/status",
                json={"status": "resolved"},
                headers=admin_headers,
            ).status_code
            == 200
        )

        # 3. PATCH /api/v1/alerts/{id}/acknowledge
        assert client.patch(f"/api/v1/alerts/{alert_id}/acknowledge").status_code == 401
        assert (
            client.patch(
                f"/api/v1/alerts/{alert_id}/acknowledge", headers=wrong_headers
            ).status_code
            == 401
        )
        assert (
            client.patch(
                f"/api/v1/alerts/{alert_id}/acknowledge", headers=admin_headers
            ).status_code
            == 200
        )

        # 4. POST /api/v1/lab/demo-session
        assert client.post("/api/v1/lab/demo-session").status_code == 401
        assert client.post("/api/v1/lab/demo-session", headers=wrong_headers).status_code == 401
        assert client.post("/api/v1/lab/demo-session", headers=admin_headers).status_code == 200

        # 5. POST /api/v1/lab/trigger (auth runs before 404 project lookup)
        assert (
            client.post(
                "/api/v1/lab/trigger",
                json={"project_id": "missing-id", "scenario": "zero_division"},
            ).status_code
            == 401
        )
        assert (
            client.post(
                "/api/v1/lab/trigger",
                json={"project_id": "missing-id", "scenario": "zero_division"},
                headers=wrong_headers,
            ).status_code
            == 401
        )
        assert (
            client.post(
                "/api/v1/lab/trigger",
                json={"project_id": "missing-id", "scenario": "zero_division"},
                headers=admin_headers,
            ).status_code
            == 404
        )

        # 6. DELETE /api/v1/projects/{id}/events
        assert client.delete(f"/api/v1/projects/{demo['id']}/events").status_code == 401
        assert (
            client.delete(
                f"/api/v1/projects/{demo['id']}/events",
                headers=wrong_headers,
            ).status_code
            == 401
        )
        assert (
            client.delete(
                f"/api/v1/projects/{demo['id']}/events",
                headers=admin_headers,
            ).status_code
            == 200
        )

        # 7. DELETE /api/v1/projects/{id}
        assert client.delete(f"/api/v1/projects/{created_id}").status_code == 401
        assert (
            client.delete(f"/api/v1/projects/{created_id}", headers=wrong_headers).status_code
            == 401
        )
        assert (
            client.delete(f"/api/v1/projects/{created_id}", headers=admin_headers).status_code
            == 200
        )


def test_lab_demo_session_issues_ephemeral_demo_only_token_and_enforces_ttl(
    app_factory: Callable[..., Any],
) -> None:
    """POST /api/v1/lab/demo-session issues a TTL-bound tb_lab_ token strictly for demo project."""
    now = 500.0
    with app_factory() as bundle:
        client = bundle.client
        bundle.app.state.lab_tokens = EphemeralLabTokenStore(clock=lambda: now)

        demo = client.get("/api/v1/projects").json()[0]
        custom = client.post("/api/v1/projects", json={"name": "Custom Private Project"}).json()

        sess_res = client.post("/api/v1/lab/demo-session")
        assert sess_res.status_code == 200
        sess = sess_res.json()
        assert sess["project_id"] == demo["id"]
        assert sess["project_name"] == DEFAULT_PROJECT_NAME
        assert sess["ingest_key"].startswith("tb_lab_")
        assert sess["ingest_key"] != bundle.demo_api_key
        assert sess["ingest_key"] != custom["api_key"]
        assert sess["expires_in_seconds"] == 60

        # Ephemeral token authenticates ingest for the demo project only
        ok = client.post(
            "/api/v1/ingest",
            json=make_event_payload(message="demo session event"),
            headers={"X-API-Key": sess["ingest_key"]},
        )
        assert ok.status_code == 201
        demo_issues = client.get("/api/v1/issues", params={"project_id": demo["id"]}).json()
        custom_issues = client.get("/api/v1/issues", params={"project_id": custom["id"]}).json()
        assert demo_issues["total"] == 1
        assert custom_issues["total"] == 0

        # After 60s TTL expires, ephemeral token is rejected with 401
        now = 561.0
        expired = client.post(
            "/api/v1/ingest",
            json=make_event_payload(message="expired demo session event"),
            headers={"X-API-Key": sess["ingest_key"]},
        )
        assert expired.status_code == 401

        # Deleting default demo project returns 404 (never falls back to custom project)
        assert client.delete(f"/api/v1/projects/{demo['id']}").status_code == 200
        assert client.post("/api/v1/lab/demo-session").status_code == 404


def test_lab_resolve_ingest_base_url_maps_unspecified_host_to_loopback() -> None:
    """Unspecified bind hosts (0.0.0.0 / ::) fall back to 127.0.0.1 for Windows compatibility."""
    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/v1/lab/trigger",
        "query_string": b"",
        "headers": [],
        "server": ("trace-beacon.internal", 8010),
    }
    req = Request(scope)
    unspecified_v4 = ".".join(["0"] * 4)

    assert (
        _resolve_ingest_base_url(req, Settings(host=unspecified_v4, port=8010))
        == "http://127.0.0.1:8010"
    )
    assert (
        _resolve_ingest_base_url(req, Settings(host="::", port=8025))
        == "http://127.0.0.1:8025"
    )
    assert (
        _resolve_ingest_base_url(req, Settings(host="127.0.0.1", port=8010))
        == "http://127.0.0.1:8010"
    )
