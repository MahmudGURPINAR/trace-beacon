"""FastAPI application factory, lifespan management, CORS, and router wiring."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .auth import EphemeralLabTokenStore
from .config import (
    CORS_ALLOW_HEADERS,
    CORS_ALLOW_METHODS,
    CORS_ALLOW_ORIGIN_REGEX,
    Settings,
    load_settings,
)
from .database import init_db
from .models import HealthResponse
from .rate_limiter import SlidingWindowRateLimiter
from .routers import alerts, ingest, issues, lab, projects, stream
from .sse import EventBroker


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create an isolated FastAPI application instance with its own state."""
    cfg = settings or load_settings()

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        init_db(application.state.settings.db_path)
        try:
            yield
        finally:
            application.state.lab_tokens.clear()
            application.state.broker.close()

    application = FastAPI(
        title="trace-beacon",
        version="0.1.0",
        lifespan=lifespan,
    )

    application.state.settings = cfg
    application.state.rate_limiter = SlidingWindowRateLimiter(
        window_seconds=cfg.rate_limit_window_seconds,
        project_limit=cfg.rate_limit_project,
        ip_limit=cfg.rate_limit_ip,
    )
    application.state.lab_tokens = EphemeralLabTokenStore()
    application.state.broker = EventBroker()

    application.add_middleware(
        CORSMiddleware,
        allow_origins=list(cfg.cors_allow_origins),
        allow_origin_regex=CORS_ALLOW_ORIGIN_REGEX,
        allow_credentials=False,
        allow_methods=CORS_ALLOW_METHODS,
        allow_headers=CORS_ALLOW_HEADERS,
    )

    @application.get("/health", response_model=HealthResponse, tags=["health"])
    def health() -> HealthResponse:
        return HealthResponse(status="ok")

    application.include_router(ingest.router)
    application.include_router(projects.router)
    application.include_router(issues.router)
    application.include_router(alerts.router)
    application.include_router(stream.router)
    application.include_router(lab.router)

    return application


app = create_app()


if __name__ == "__main__":
    import uvicorn

    runtime_settings = load_settings()
    uvicorn.run(
        "backend.app.main:app",
        host=runtime_settings.host,
        port=runtime_settings.port,
    )
