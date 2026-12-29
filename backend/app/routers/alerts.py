"""Spike alert listing and acknowledgement endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from ..auth import require_admin_token
from ..models import AlertListResponse, SpikeAlertItem
from ..services import acknowledge_alert, list_alerts

router = APIRouter(prefix="/api/v1/alerts", tags=["alerts"])


@router.get("", response_model=AlertListResponse)
def get_alerts(
    request: Request,
    project_id: str | None = Query(default=None),
    active_only: bool = Query(default=True),
) -> AlertListResponse:
    """List spike alerts filtered by optional project_id and active_only flag."""
    return list_alerts(
        db_path=request.app.state.settings.db_path,
        project_id=project_id,
        active_only=active_only,
    )


@router.patch(
    "/{alert_id}/acknowledge",
    response_model=SpikeAlertItem,
    dependencies=[Depends(require_admin_token)],
)
def patch_acknowledge_alert(alert_id: str, request: Request) -> SpikeAlertItem:
    """Acknowledge a spike alert and publish an alert_acknowledged SSE event."""
    alert = acknowledge_alert(
        request.app.state.settings.db_path,
        request.app.state.broker,
        alert_id,
    )
    if alert is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Spike alert not found",
        )
    return alert
