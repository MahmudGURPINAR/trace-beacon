"""Shared pytest fixtures for isolated trace-beacon backend tests."""

from __future__ import annotations

import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import Settings
from app.database import init_db
from app.main import create_app


@dataclass
class AppContext:
    """Isolated FastAPI app, TestClient, settings, and temporary SQLite DB path."""

    app: FastAPI
    client: TestClient
    settings: Settings
    db_path: Path
    demo_api_key: str | None = None


def _assert_sqlite_files_unlocked_and_removed(db_path: Path) -> None:
    """Verify temp SQLite DB/WAL/SHM files can be deleted without Windows file locks."""
    candidates = [
        db_path,
        Path(f"{db_path}-wal"),
        Path(f"{db_path}-shm"),
    ]
    for path in candidates:
        if path.exists():
            path.unlink()
            assert not path.exists(), f"Failed to remove temporary SQLite file: {path}"


@pytest.fixture
def app_factory(tmp_path: Path) -> Callable[..., Any]:
    """Create isolated trace-beacon apps on tmp_path DBs and verify cleanup."""
    counter = 0

    @contextmanager
    def _build(
        *,
        rate_limit_window_seconds: int = 60,
        rate_limit_project: int = 60,
        rate_limit_ip: int = 120,
        spike_window_minutes: int = 5,
        spike_threshold: int = 10,
        spike_cooldown_minutes: int = 5,
        sse_heartbeat_seconds: float = 15.0,
        admin_token: str | None = None,
    ) -> Iterator[AppContext]:
        nonlocal counter
        counter += 1
        db_path = tmp_path / f"trace_beacon_test_{counter}.db"
        seeded_demo_api_key = init_db(db_path)
        settings = Settings(
            db_path=db_path,
            rate_limit_window_seconds=rate_limit_window_seconds,
            rate_limit_project=rate_limit_project,
            rate_limit_ip=rate_limit_ip,
            spike_window_minutes=spike_window_minutes,
            spike_threshold=spike_threshold,
            spike_cooldown_minutes=spike_cooldown_minutes,
            sse_heartbeat_seconds=sse_heartbeat_seconds,
            admin_token=admin_token,
        )
        application = create_app(settings)
        with TestClient(application) as test_client:
            yield AppContext(
                app=application,
                client=test_client,
                settings=settings,
                db_path=db_path,
                demo_api_key=seeded_demo_api_key,
            )
        _assert_sqlite_files_unlocked_and_removed(db_path)

    return _build


@pytest.fixture
def ctx(app_factory: Callable[..., Any]) -> Iterator[AppContext]:
    """Default isolated app context with standard configuration."""
    with app_factory() as bundle:
        yield bundle


@pytest.fixture
def client(ctx: AppContext) -> TestClient:
    """TestClient bound to the isolated app."""
    return ctx.client


@pytest.fixture
def db_path(ctx: AppContext) -> Path:
    """Path to the isolated temporary SQLite database."""
    return ctx.db_path


@pytest.fixture
def demo_project(ctx: AppContext, client: TestClient) -> dict[str, Any]:
    """Return the default seeded project enriched with its one-time seeded api_key for tests."""
    response = client.get("/api/v1/projects")
    assert response.status_code == 200
    projects = response.json()
    assert len(projects) == 1
    project = projects[0]
    assert "api_key" not in project
    assert project["api_key_prefix"].endswith("...")
    assert ctx.demo_api_key is not None
    return {**project, "api_key": ctx.demo_api_key}


def make_event_payload(**overrides: Any) -> dict[str, Any]:
    """Build a valid ingest payload with optional field overrides."""
    base: dict[str, Any] = {
        "error_type": "ZeroDivisionError",
        "message": "division by zero",
        "stack_trace": (
            "Traceback (most recent call last):\n"
            '  File "D:\\work\\shop\\main.py", line 14, in run\n'
            "    calc()\n"
            '  File "D:\\work\\shop\\billing.py", line 42, in divide\n'
            "    return total / count\n"
            "ZeroDivisionError: division by zero"
        ),
        "level": "error",
        "environment": "production",
        "sdk_name": "trace-beacon-python",
        "sdk_version": "0.1.0",
    }
    base.update(overrides)
    return base
