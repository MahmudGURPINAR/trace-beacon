"""Issues listing, detail, status updates, and real 24-hour stats endpoints."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from ..auth import require_admin_token
from ..models import (
    HourlyStatsResponse,
    IssueDetailResponse,
    IssueListResponse,
    IssueStatus,
    IssueStatusUpdateRequest,
    IssueSummary,
)
from ..services import (
    get_hourly_stats,
    get_issue_detail,
    list_issues,
    update_issue_status,
)

router = APIRouter(prefix="/api/v1", tags=["issues"])


@router.get("/issues", response_model=IssueListResponse)
def get_issues(
    request: Request,
    project_id: str | None = Query(default=None),
    issue_status: Annotated[IssueStatus | None, Query(alias="status")] = None,
    q: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> IssueListResponse:
    """List grouped issues ordered by last_seen DESC."""
    return list_issues(
        db_path=request.app.state.settings.db_path,
        project_id=project_id,
        status=issue_status,
        q=q,
        limit=limit,
        offset=offset,
    )


@router.get("/issues/{issue_id}", response_model=IssueDetailResponse)
def get_issue(issue_id: str, request: Request) -> IssueDetailResponse:
    """Return issue details along with the latest masked event and last 10 events."""
    detail = get_issue_detail(request.app.state.settings.db_path, issue_id)
    if detail is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Issue not found",
        )
    return detail


@router.patch(
    "/issues/{issue_id}/status",
    response_model=IssueSummary,
    dependencies=[Depends(require_admin_token)],
)
def patch_issue_status(
    issue_id: str,
    body: IssueStatusUpdateRequest,
    request: Request,
) -> IssueSummary:
    """Update issue lifecycle status and broadcast an issue_updated SSE event."""
    updated = update_issue_status(
        db_path=request.app.state.settings.db_path,
        broker=request.app.state.broker,
        issue_id=issue_id,
        status=body.status,
    )
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Issue not found",
        )
    return updated


@router.get("/stats/hourly", response_model=HourlyStatsResponse)
def get_stats_hourly(
    request: Request,
    project_id: str | None = Query(default=None),
) -> HourlyStatsResponse:
    """Return real zero-filled UTC hourly event counts for the last 24 hours."""
    return get_hourly_stats(
        db_path=request.app.state.settings.db_path,
        project_id=project_id,
    )
