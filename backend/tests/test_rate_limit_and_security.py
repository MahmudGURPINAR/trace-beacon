"""Security, authentication, strict schema validation, rate limit, CORS, and SQLi tests."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest
from app.models import MAX_FREEFORM_JSON_BYTES
from app.rate_limiter import SlidingWindowRateLimiter
from conftest import make_event_payload
from fastapi.testclient import TestClient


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
    """Strict Pydantic v2 schemas reject missing required fields, bad enums/timestamps, and extra keys."""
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
    """Exceeding project rate limit returns 429 + Retry-After >= 1 while other projects stay unaffected."""
    with app_factory(rate_limit_window_seconds=60, rate_limit_project=3, rate_limit_ip=50) as bundle:
        client = bundle.client
        project_1 = client.get("/api/v1/projects").json()[0]
        project_2 = client.post("/api/v1/projects", json={"name": "Second Project"}).json()

        for _ in range(3):
            ok = client.post(
                "/api/v1/ingest",
                json=make_event_payload(),
                headers={"X-API-Key": project_1["api_key"]},
            )
            assert ok.status_code == 201

        blocked = client.post(
            "/api/v1/ingest",
            json=make_event_payload(),
            headers={"X-API-Key": project_1["api_key"]},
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
            headers={"X-API-Key": project_1["api_key"]},
        )
        assert after_reset.status_code == 201


def test_ip_rate_limit_returns_429_with_retry_after_ge_1(
    app_factory: Callable[..., Any],
) -> None:
    """Exceeding IP rate limit returns 429 + Retry-After >= 1 across all projects from the same IP."""
    with app_factory(rate_limit_window_seconds=60, rate_limit_project=50, rate_limit_ip=3) as bundle:
        client = bundle.client
        project_1 = client.get("/api/v1/projects").json()[0]
        project_2 = client.post("/api/v1/projects", json={"name": "Another Project"}).json()

        assert (
            client.post(
                "/api/v1/ingest",
                json=make_event_payload(),
                headers={"X-API-Key": project_1["api_key"]},
            ).status_code
            == 201
        )
        assert (
            client.post(
                "/api/v1/ingest",
                json=make_event_payload(),
                headers={"X-API-Key": project_1["api_key"]},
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
    """max_keys bounds memory during spoofed floods, returns Retry-After >= 1, and recovers on expiry."""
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
    assert len(json.dumps(at_limit_extra, ensure_ascii=False).encode("utf-8")) == MAX_FREEFORM_JSON_BYTES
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
    """CORS permits localhost:5174 and loopback origins, blocks external origins, never allows credentials."""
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
                "Access-Control-Request-Headers": "Content-Type, X-API-Key",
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
    """Parameterized SQL queries neutralize SQLi payloads in issue search, project filters, alerts, stats."""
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
