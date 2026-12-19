"""Server-Sent Events (SSE) live stream endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

router = APIRouter(prefix="/api/v1", tags=["stream"])


@router.get("/stream")
async def get_stream(request: Request) -> StreamingResponse:
    """Stream live platform events using Server-Sent Events."""
    broker = request.app.state.broker
    heartbeat = request.app.state.settings.sse_heartbeat_seconds
    return StreamingResponse(
        broker.stream(request=request, heartbeat_seconds=heartbeat),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
