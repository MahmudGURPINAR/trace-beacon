"""Projects CRUD and event clearing endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status

from ..auth import require_admin_token
from ..models import (
    ProjectClearResponse,
    ProjectCreateRequest,
    ProjectCreateResponse,
    ProjectDeleteResponse,
    ProjectSummary,
)
from ..services import (
    DuplicateProjectError,
    clear_project_events,
    create_project,
    delete_project,
    list_projects,
)

router = APIRouter(prefix="/api/v1/projects", tags=["projects"])


@router.get("", response_model=list[ProjectSummary])
def get_projects(request: Request) -> list[ProjectSummary]:
    """List all projects with open issue and total event counts."""
    return list_projects(request.app.state.settings.db_path)


@router.post(
    "",
    response_model=ProjectCreateResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin_token)],
)
def post_project(body: ProjectCreateRequest, request: Request) -> ProjectCreateResponse:
    """Create a new project and return its full API key once."""
    try:
        return create_project(request.app.state.settings.db_path, body.name)
    except DuplicateProjectError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc


@router.delete(
    "/{project_id}",
    response_model=ProjectDeleteResponse,
    dependencies=[Depends(require_admin_token)],
)
def remove_project(project_id: str, request: Request) -> ProjectDeleteResponse:
    """Delete a project and all cascaded issues, events, and alerts."""
    deleted = delete_project(
        request.app.state.settings.db_path,
        request.app.state.broker,
        project_id,
    )
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found",
        )
    return ProjectDeleteResponse(deleted=True, project_id=project_id)


@router.delete(
    "/{project_id}/events",
    response_model=ProjectClearResponse,
    dependencies=[Depends(require_admin_token)],
)
def clear_events(project_id: str, request: Request) -> ProjectClearResponse:
    """Clear all issues, events, and alerts for a project while keeping the project."""
    result = clear_project_events(
        request.app.state.settings.db_path,
        request.app.state.broker,
        project_id,
    )
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found",
        )
    return result
