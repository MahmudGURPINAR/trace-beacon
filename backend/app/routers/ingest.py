"""Error event ingestion endpoint with IP/project rate limiting and API key auth."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status

from ..models import IngestEventRequest, IngestEventResponse
from ..services import get_project_by_api_key, get_project_by_id, ingest_event

router = APIRouter(prefix="/api/v1", tags=["ingest"])


def _authenticate_and_rate_limit(
    request: Request,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> dict[str, Any]:
    """Enforce IP limit -> X-API-Key authentication -> project limit in strict order."""
    limiter = request.app.state.rate_limiter
    settings = request.app.state.settings

    client_ip = request.client.host if request.client and request.client.host else "unknown"
    ip_allowed, ip_retry_after = limiter.allow_ip(client_ip)
    if not ip_allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="IP rate limit exceeded",
            headers={"Retry-After": str(ip_retry_after)},
        )

    raw_key = x_api_key.strip() if x_api_key else ""
    if not raw_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid X-API-Key",
        )

    project = get_project_by_api_key(settings.db_path, raw_key)
    if project is None:
        lab_project_id = request.app.state.lab_tokens.resolve(raw_key)
        if lab_project_id is not None:
            project = get_project_by_id(settings.db_path, lab_project_id)

    if project is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid X-API-Key",
        )

    project_allowed, project_retry_after = limiter.allow_project(project["id"])
    if not project_allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Project rate limit exceeded",
            headers={"Retry-After": str(project_retry_after)},
        )

    return project


@router.post(
    "/ingest",
    response_model=IngestEventResponse,
    status_code=status.HTTP_201_CREATED,
)
def post_ingest(
    payload: IngestEventRequest,
    request: Request,
    project: Annotated[dict[str, Any], Depends(_authenticate_and_rate_limit)],
) -> IngestEventResponse:
    """Ingest a runtime error event for the authenticated project."""
    return ingest_event(
        settings=request.app.state.settings,
        broker=request.app.state.broker,
        project=project,
        payload=payload,
    )
