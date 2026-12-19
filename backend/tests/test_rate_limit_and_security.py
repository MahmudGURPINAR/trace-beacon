"""Security, authentication, strict schema validation, rate limit, CORS, and SQLi tests."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi.testclient import TestClient

from app.rate_limiter import SlidingWindowRateLimiter
from conftest import make_event_payload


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
