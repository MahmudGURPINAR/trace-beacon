"""Zero-dependency, fail-safe Python SDK for trace-beacon."""

from __future__ import annotations

import atexit
import json
import queue
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from collections.abc import Callable
from datetime import datetime, timezone
from types import TracebackType
from typing import Any

SDK_NAME = "trace-beacon-python"
SDK_VERSION = "0.1.0"
VALID_LEVELS = frozenset({"debug", "info", "warning", "error", "fatal"})
VALID_SCHEMES = frozenset({"http", "https"})

ExcepthookFn = Callable[[type[BaseException], BaseException, TracebackType | None], Any]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")  # noqa: UP017


def _normalize_ingest_url(endpoint: str) -> str | None:
    if not isinstance(endpoint, str):
        return None
    raw = endpoint.strip()
    if not raw:
        return None
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme.lower() not in VALID_SCHEMES or not parsed.netloc:
        return None
    base = raw.rstrip("/")
    if base.endswith("/api/v1/ingest"):
        target = base
    else:
        target = f"{base}/api/v1/ingest"
    final_parsed = urllib.parse.urlparse(target)
    if final_parsed.scheme.lower() not in VALID_SCHEMES or not final_parsed.netloc:
        return None
    return target


def _normalize_level(level: str, default: str) -> str:
    if isinstance(level, str):
        lowered = level.strip().lower()
        if lowered in VALID_LEVELS:
            return lowered
    return default


class TraceBeaconClient:
    """Thread-safe, background-queued, fail-safe client for trace-beacon."""

    def __init__(
        self,
        endpoint: str,
        api_key: str,
        environment: str = "production",
        timeout: float = 2.0,
        max_queue_size: int = 200,
        install_excepthook: bool = False,
    ) -> None:
        self._ingest_url = _normalize_ingest_url(endpoint)
        self._api_key = api_key.strip() if isinstance(api_key, str) else ""
        self.environment = (
            environment.strip()
            if isinstance(environment, str) and environment.strip()
            else "production"
        )
        self.timeout = max(0.1, float(timeout)) if timeout else 2.0
        self._enabled = bool(self._ingest_url and self._api_key)
        self._closed = False

        self._opener = urllib.request.build_opener(
            urllib.request.HTTPHandler(),
            urllib.request.HTTPSHandler(),
        )
        self._queue: queue.Queue[dict[str, Any] | None] = queue.Queue(
            maxsize=max(1, int(max_queue_size))
        )
        self._cond = threading.Condition()
        self._pending = 0
        self._enqueued = 0
        self._delivered = 0
        self._failed = 0
        self._dropped = 0
        self._last_response: dict[str, Any] | None = None
        self._recent_responses: deque[dict[str, Any]] = deque(maxlen=50)

        self._prev_excepthook: ExcepthookFn | None = None
        self._installed_excepthook: ExcepthookFn | None = None
        self._worker: threading.Thread | None = None

        if self._enabled:
            self._worker = threading.Thread(
                target=self._run_worker,
                name="trace-beacon-worker",
                daemon=True,
            )
            self._worker.start()

        if install_excepthook:
            self._install_excepthook()

    @property
    def enabled(self) -> bool:
        return self._enabled and not self._closed

    @property
    def stats(self) -> dict[str, int]:
        return self.get_stats()

    def get_stats(self) -> dict[str, int]:
        with self._cond:
            return {
                "enqueued": self._enqueued,
                "delivered": self._delivered,
                "failed": self._failed,
                "dropped": self._dropped,
                "pending": self._pending,
            }

    @property
    def last_response(self) -> dict[str, Any] | None:
        with self._cond:
            return dict(self._last_response) if self._last_response is not None else None

    @property
    def recent_responses(self) -> list[dict[str, Any]]:
        with self._cond:
            return [dict(item) for item in self._recent_responses]

    def _install_excepthook(self) -> None:
        prev = sys.excepthook

        def _hook(
            exc_type: type[BaseException],
            exc_value: BaseException,
            exc_tb: TracebackType | None,
        ) -> None:
            try:
                if not issubclass(exc_type, KeyboardInterrupt):
                    self.capture_exception(exc_value)
                    self.flush(timeout=min(self.timeout, 1.0))
            except Exception:  # noqa: BLE001
                self._record_failure()
            prev(exc_type, exc_value, exc_tb)

        self._prev_excepthook = prev
        self._installed_excepthook = _hook
        sys.excepthook = _hook

    def _restore_excepthook(self) -> None:
        if (
            self._installed_excepthook is not None
            and self._prev_excepthook is not None
            and sys.excepthook is self._installed_excepthook
        ):
            sys.excepthook = self._prev_excepthook
        self._installed_excepthook = None
        self._prev_excepthook = None

    def _record_failure(self) -> None:
        with self._cond:
            self._failed += 1

    def _enqueue(self, payload: dict[str, Any]) -> bool:
        if not self._enabled or self._closed:
            return False
        with self._cond:
            if self._closed:
                return False
            try:
                self._queue.put_nowait(payload)
            except queue.Full:
                self._dropped += 1
                return False
            self._enqueued += 1
            self._pending += 1
            return True

    def capture_exception(
        self,
        exc: BaseException | None = None,
        *,
        level: str = "error",
        extra: dict[str, Any] | None = None,
        request_context: dict[str, Any] | None = None,
    ) -> bool:
        """Capture an exception (or active sys.exc_info) and enqueue for delivery."""
        try:
            target_exc = exc if exc is not None else sys.exc_info()[1]
            if target_exc is None:
                return False
            error_type = type(target_exc).__name__
            message = str(target_exc) or error_type
            stack_trace = "".join(
                traceback.format_exception(
                    type(target_exc),
                    target_exc,
                    target_exc.__traceback__,
                )
            )
            payload: dict[str, Any] = {
                "error_type": error_type,
                "message": message,
                "stack_trace": stack_trace,
                "level": _normalize_level(level, "error"),
                "environment": self.environment,
                "request_context": request_context if isinstance(request_context, dict) else None,
                "extra": extra if isinstance(extra, dict) else None,
                "sdk_name": SDK_NAME,
                "sdk_version": SDK_VERSION,
                "timestamp": _utc_now_iso(),
            }
            return self._enqueue(payload)
        except Exception:  # noqa: BLE001
            return False

    def capture_message(
        self,
        message: str,
        *,
        level: str = "info",
        extra: dict[str, Any] | None = None,
        request_context: dict[str, Any] | None = None,
    ) -> bool:
        """Capture a standalone message event and enqueue for delivery."""
        try:
            text = str(message)
            payload: dict[str, Any] = {
                "error_type": "Message",
                "message": text,
                "stack_trace": None,
                "level": _normalize_level(level, "info"),
                "environment": self.environment,
                "request_context": request_context if isinstance(request_context, dict) else None,
                "extra": extra if isinstance(extra, dict) else None,
                "sdk_name": SDK_NAME,
                "sdk_version": SDK_VERSION,
                "timestamp": _utc_now_iso(),
            }
            return self._enqueue(payload)
        except Exception:  # noqa: BLE001
            return False

    def _deliver(self, payload: dict[str, Any]) -> tuple[bool, dict[str, Any] | None]:
        if not self._ingest_url:
            return False, None
        try:
            body = json.dumps(payload, default=str, ensure_ascii=False).encode("utf-8")
            req = urllib.request.Request(
                self._ingest_url,
                data=body,
                headers={
                    "Content-Type": "application/json",
                    "X-API-Key": self._api_key,
                },
                method="POST",
            )
            with self._opener.open(req, timeout=self.timeout) as resp:
                status_code = getattr(resp, "status", resp.getcode())
                raw = resp.read()
                if 200 <= status_code < 300:
                    parsed: dict[str, Any] | None = None
                    if raw:
                        try:
                            decoded = json.loads(raw.decode("utf-8"))
                            if isinstance(decoded, dict):
                                parsed = decoded
                        except Exception:  # noqa: BLE001
                            parsed = None
                    return True, parsed
                return False, None
        except (urllib.error.URLError, urllib.error.HTTPError, OSError, ValueError):
            return False, None
        except Exception:  # noqa: BLE001
            return False, None

    def _run_worker(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                return
            ok = False
            parsed: dict[str, Any] | None = None
            try:
                ok, parsed = self._deliver(item)
            except Exception:  # noqa: BLE001
                ok = False
            finally:
                with self._cond:
                    if ok:
                        self._delivered += 1
                        if parsed is not None:
                            self._last_response = parsed
                            self._recent_responses.append(parsed)
                    else:
                        self._failed += 1
                    self._pending = max(0, self._pending - 1)
                    if self._pending == 0:
                        self._cond.notify_all()

    def flush(self, timeout: float = 2.0) -> bool:
        """Wait up to timeout seconds until all queued events finish processing."""
        if not self._enabled:
            return True
        deadline = time.monotonic() + max(0.0, float(timeout))
        with self._cond:
            while self._pending > 0:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._cond.wait(timeout=remaining)
            return True

    def close(self, timeout: float = 2.0) -> None:
        """Flush pending events, stop the worker thread, and restore sys.excepthook."""
        try:
            self._restore_excepthook()
            if self._closed:
                return
            self.flush(timeout=timeout)
            with self._cond:
                self._closed = True
            if self._worker is not None and self._worker.is_alive():
                try:
                    self._queue.put_nowait(None)
                except queue.Full:
                    try:
                        self._queue.get_nowait()
                    except queue.Empty:
                        pass
                    try:
                        self._queue.put_nowait(None)
                    except queue.Full:
                        pass
                self._worker.join(timeout=min(1.0, max(0.05, float(timeout))))
        except Exception:  # noqa: BLE001
            return


_default_lock = threading.Lock()
_default_client: TraceBeaconClient | None = None
_atexit_registered = False


def _atexit_flush() -> None:
    with _default_lock:
        client = _default_client
    if client is not None:
        try:
            client.flush(timeout=1.0)
        except Exception:  # noqa: BLE001
            return


def init(
    endpoint: str,
    api_key: str,
    *,
    environment: str = "production",
    timeout: float = 2.0,
    max_queue_size: int = 200,
    install_excepthook: bool = True,
) -> TraceBeaconClient:
    """Initialize the module-level TraceBeaconClient singleton."""
    global _default_client, _atexit_registered
    with _default_lock:
        previous = _default_client
        _default_client = None
    if previous is not None:
        previous.close(timeout=0.5)

    client = TraceBeaconClient(
        endpoint=endpoint,
        api_key=api_key,
        environment=environment,
        timeout=timeout,
        max_queue_size=max_queue_size,
        install_excepthook=install_excepthook,
    )
    with _default_lock:
        _default_client = client
        if not _atexit_registered:
            atexit.register(_atexit_flush)
            _atexit_registered = True
    return client


def get_client() -> TraceBeaconClient | None:
    """Return the active module-level client, or None if not initialized."""
    with _default_lock:
        return _default_client


def capture_exception(
    exc: BaseException | None = None,
    *,
    level: str = "error",
    extra: dict[str, Any] | None = None,
    request_context: dict[str, Any] | None = None,
) -> bool:
    """Capture an exception via the module-level client (no-op if uninitialized)."""
    client = get_client()
    if client is None:
        return False
    return client.capture_exception(
        exc,
        level=level,
        extra=extra,
        request_context=request_context,
    )


def capture_message(
    message: str,
    *,
    level: str = "info",
    extra: dict[str, Any] | None = None,
    request_context: dict[str, Any] | None = None,
) -> bool:
    """Capture a message via the module-level client (no-op if uninitialized)."""
    client = get_client()
    if client is None:
        return False
    return client.capture_message(
        message,
        level=level,
        extra=extra,
        request_context=request_context,
    )


def flush(timeout: float = 2.0) -> bool:
    """Flush pending events on the module-level client."""
    client = get_client()
    if client is None:
        return True
    return client.flush(timeout=timeout)


def close(timeout: float = 2.0) -> None:
    """Close and clear the module-level client."""
    global _default_client
    with _default_lock:
        client = _default_client
        _default_client = None
    if client is not None:
        client.close(timeout=timeout)
