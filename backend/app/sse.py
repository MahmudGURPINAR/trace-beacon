"""Lightweight in-process Server-Sent Events (SSE) broker."""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import AsyncIterator
from typing import Any

from fastapi import Request

Subscriber = tuple[asyncio.AbstractEventLoop, asyncio.Queue[str | None]]


def format_sse_event(event_type: str, data: dict[str, Any]) -> str:
    """Format an SSE message frame."""
    payload = json.dumps(data, ensure_ascii=False)
    return f"event: {event_type}\ndata: {payload}\n\n"


def _enqueue_nonblocking(queue: asyncio.Queue[str | None], item: str | None) -> None:
    """Enqueue an item without ever blocking; drop oldest item if full."""
    try:
        queue.put_nowait(item)
    except asyncio.QueueFull:
        try:
            queue.get_nowait()
        except asyncio.QueueEmpty:
            pass
        try:
            queue.put_nowait(item)
        except asyncio.QueueFull:
            pass


class EventBroker:
    """Thread-safe pub/sub broker for SSE subscribers with bounded queues."""

    def __init__(self, max_queue_size: int = 100) -> None:
        self._max_queue_size = max_queue_size
        self._lock = threading.Lock()
        self._subscribers: set[Subscriber] = set()

    def subscribe(self) -> Subscriber:
        """Register the current event loop and return a bounded subscriber queue."""
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[str | None] = asyncio.Queue(maxsize=self._max_queue_size)
        subscriber: Subscriber = (loop, queue)
        with self._lock:
            self._subscribers.add(subscriber)
        return subscriber

    def unsubscribe(self, subscriber: Subscriber) -> None:
        """Remove a subscriber from active notifications."""
        with self._lock:
            self._subscribers.discard(subscriber)

    def publish(self, event_type: str, data: dict[str, Any]) -> None:
        """Publish an SSE event safely from either sync threads or async loops."""
        frame = format_sse_event(event_type, data)
        with self._lock:
            subscribers = list(self._subscribers)

        try:
            running_loop: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None

        for loop, queue in subscribers:
            if loop.is_closed():
                self.unsubscribe((loop, queue))
                continue
            if running_loop is loop:
                _enqueue_nonblocking(queue, frame)
            else:
                try:
                    loop.call_soon_threadsafe(_enqueue_nonblocking, queue, frame)
                except RuntimeError:
                    self.unsubscribe((loop, queue))

    def close(self) -> None:
        """Signal all active stream subscribers to terminate cleanly."""
        with self._lock:
            subscribers = list(self._subscribers)
            self._subscribers.clear()

        try:
            running_loop: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None

        for loop, queue in subscribers:
            if loop.is_closed():
                continue
            if running_loop is loop:
                _enqueue_nonblocking(queue, None)
            else:
                try:
                    loop.call_soon_threadsafe(_enqueue_nonblocking, queue, None)
                except RuntimeError:
                    pass

    async def stream(
        self,
        request: Request | None = None,
        heartbeat_seconds: float = 15.0,
    ) -> AsyncIterator[str]:
        """Yield initial connected frame, live events, and periodic heartbeat pings."""
        subscriber = self.subscribe()
        _, queue = subscriber
        try:
            yield format_sse_event("connected", {"status": "connected"})
            while True:
                if request is not None and await request.is_disconnected():
                    break
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=heartbeat_seconds)
                except TimeoutError:
                    if request is not None and await request.is_disconnected():
                        break
                    yield ": ping\n\n"
                    continue
                if item is None:
                    break
                yield item
        finally:
            self.unsubscribe(subscriber)
