"""Live Test Lab endpoint triggering real Python exceptions through trace_beacon SDK."""

from __future__ import annotations

import importlib.util
import ipaddress
import urllib.parse
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status

from ..auth import DEFAULT_LAB_TOKEN_TTL_SECONDS, require_admin_token
from ..config import Settings
from ..database import DEFAULT_PROJECT_NAME
from ..fingerprint import compute_fingerprint
from ..models import LabDemoSessionResponse, LabTriggerRequest, LabTriggerResponse
from ..services import (
    get_issue_by_fingerprint,
    get_project_by_id,
    get_project_by_name,
    update_issue_status,
)

router = APIRouter(prefix="/api/v1/lab", tags=["lab"])

_SDK_CLIENT_CLS: type[Any] | None = None
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _load_sdk_client_class() -> type[Any]:
    """Load TraceBeaconClient from installed package or sdks/python/trace_beacon.py."""
    global _SDK_CLIENT_CLS
    if _SDK_CLIENT_CLS is not None:
        return _SDK_CLIENT_CLS

    try:
        from trace_beacon import TraceBeaconClient  # type: ignore[import-not-found]

        _SDK_CLIENT_CLS = TraceBeaconClient
        return _SDK_CLIENT_CLS
    except ImportError:
        pass

    sdk_file = Path(__file__).resolve().parents[3] / "sdks" / "python" / "trace_beacon.py"
    if not sdk_file.is_file():
        raise RuntimeError("Python SDK module trace_beacon.py not found")

    spec = importlib.util.spec_from_file_location("trace_beacon", sdk_file)
    if spec is None or spec.loader is None:
        raise RuntimeError("Failed to create module spec for trace_beacon.py")

    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    _SDK_CLIENT_CLS = module.TraceBeaconClient
    return _SDK_CLIENT_CLS


def _resolve_ingest_base_url(request: Request, settings: Settings) -> str:
    """Resolve the loopback base URL for live HTTP ingestion."""
    if settings.lab_ingest_base_url:
        return settings.lab_ingest_base_url.rstrip("/")

    parsed = urllib.parse.urlparse(str(request.base_url))
    hostname = (parsed.hostname or "").lower()
    if parsed.scheme in ("http", "https") and hostname in _LOOPBACK_HOSTS and parsed.port:
        target_host = "127.0.0.1" if hostname == "localhost" else hostname
        return f"{parsed.scheme}://{target_host}:{parsed.port}"

    target_host = settings.host
    try:
        if ipaddress.ip_address(target_host).is_unspecified:
            target_host = "127.0.0.1"
    except ValueError:
        pass

    return f"http://{target_host}:{settings.port}"


def _raise_zero_division() -> None:
    numerator = 42
    denominator = 0
    _ = numerator / denominator


def _raise_key_error() -> None:
    session: dict[str, str] = {"role": "guest"}
    _ = session["missing_session_user"]


def _raise_sensitive_payload_error() -> None:
    raise ValueError(
        "Ödeme doğrulaması başarısız: ornek.kullanici@example.com için işlem reddedildi"
    )


def _raise_regression_error() -> None:
    raise RuntimeError("Ödeme ağ geçidi beklenmeyen durum döndürdü")


def _raise_spike_connection_error(attempt: int) -> None:
    raise ConnectionError(f"Upstream servis bağlantı hatası (deneme #{attempt})")


def _synthetic_value(*parts: str, sep: str = "-") -> str:
    return sep.join(parts)


@router.post(
    "/demo-session",
    response_model=LabDemoSessionResponse,
    dependencies=[Depends(require_admin_token)],
)
def post_lab_demo_session(request: Request) -> LabDemoSessionResponse:
    """Issue a short-lived RAM-only ingest token strictly for the default demo project."""
    settings: Settings = request.app.state.settings
    project = get_project_by_name(settings.db_path, DEFAULT_PROJECT_NAME)
    if project is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Default demo project not found",
        )
    ingest_key = request.app.state.lab_tokens.issue(
        project["id"],
        ttl_seconds=float(DEFAULT_LAB_TOKEN_TTL_SECONDS),
    )
    return LabDemoSessionResponse(
        project_id=project["id"],
        project_name=project["name"],
        ingest_key=ingest_key,
        expires_in_seconds=DEFAULT_LAB_TOKEN_TTL_SECONDS,
    )


@router.post(
    "/trigger",
    response_model=LabTriggerResponse,
    dependencies=[Depends(require_admin_token)],
)
def post_lab_trigger(body: LabTriggerRequest, request: Request) -> LabTriggerResponse:
    """Trigger real Python exceptions and deliver them live via trace_beacon Python SDK."""
    settings: Settings = request.app.state.settings
    broker = request.app.state.broker

    project = get_project_by_id(settings.db_path, body.project_id)
    if project is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found",
        )

    client_cls = _load_sdk_client_class()
    base_url = _resolve_ingest_base_url(request, settings)
    queue_capacity = max(200, settings.spike_threshold + 20)
    lab_token = request.app.state.lab_tokens.issue(
        project["id"],
        ttl_seconds=float(DEFAULT_LAB_TOKEN_TTL_SECONDS),
    )

    sent_count = 0
    detail = ""
    client: Any = None

    try:
        client = client_cls(
            endpoint=base_url,
            api_key=lab_token,
            environment="test-lab",
            timeout=3.0,
            max_queue_size=queue_capacity,
            install_excepthook=False,
        )
        if body.scenario == "zero_division":
            try:
                _raise_zero_division()
            except ZeroDivisionError as exc:
                if client.capture_exception(
                    exc,
                    extra={"scenario": "zero_division", "numerator": 42, "denominator": 0},
                ):
                    sent_count += 1
            client.flush(timeout=5.0)
            detail = "ZeroDivisionError Python SDK üzerinden canlı gönderildi."

        elif body.scenario == "key_error":
            try:
                _raise_key_error()
            except KeyError as exc:
                if client.capture_exception(
                    exc,
                    extra={"scenario": "key_error", "missing_key": "missing_session_user"},
                ):
                    sent_count += 1
            client.flush(timeout=5.0)
            detail = "KeyError Python SDK üzerinden canlı gönderildi."

        elif body.scenario == "sensitive_payload":
            synthetic_card = _synthetic_value("4532", "1111", "2222", "3333")
            synthetic_bearer = "Bearer " + _synthetic_value(
                "demoHeader", "demoPayload", "demoSignature", sep="."
            )
            request_context = {
                "method": "POST",
                "url": "/api/checkout",
                "headers": {
                    "Authorization": synthetic_bearer,
                    "X-Request-Source": "trace-beacon-lab",
                },
                "body": {
                    "password": _synthetic_value("demo", "user", "pass"),
                    "credit_card": synthetic_card,
                    "cvv": _synthetic_value("7", "3", "1", sep=""),
                },
            }
            extra = {
                "scenario": "sensitive_payload",
                "access_token": _synthetic_value("demo", "access", "value"),
                "secret": _synthetic_value("demo", "app", "value"),
                "card_number": synthetic_card,
            }
            try:
                _raise_sensitive_payload_error()
            except ValueError as exc:
                if client.capture_exception(
                    exc,
                    extra=extra,
                    request_context=request_context,
                ):
                    sent_count += 1
            client.flush(timeout=5.0)
            detail = "Hassas veri içeren ValueError Python SDK üzerinden canlı gönderildi."

        elif body.scenario == "regression":
            expected_fp, _ = compute_fingerprint(
                "RuntimeError",
                'File "lab.py", line 1, in _raise_regression_error',
            )
            existing = get_issue_by_fingerprint(settings.db_path, project["id"], expected_fp)

            if existing is None:
                try:
                    _raise_regression_error()
                except RuntimeError as exc:
                    if client.capture_exception(
                        exc,
                        extra={"scenario": "regression", "phase": "seed"},
                    ):
                        sent_count += 1
                client.flush(timeout=5.0)
                first_resp = client.last_response
                if first_resp and first_resp.get("issue_id"):
                    update_issue_status(
                        settings.db_path,
                        broker,
                        str(first_resp["issue_id"]),
                        "resolved",
                    )
            elif existing.status != "resolved":
                update_issue_status(
                    settings.db_path,
                    broker,
                    existing.id,
                    "resolved",
                )

            try:
                _raise_regression_error()
            except RuntimeError as exc:
                if client.capture_exception(
                    exc,
                    extra={"scenario": "regression", "phase": "reopen"},
                ):
                    sent_count += 1
            client.flush(timeout=5.0)
            detail = "Regression senaryosu Python SDK üzerinden canlı tetiklendi."

        elif body.scenario == "spike_storm":
            for attempt in range(1, settings.spike_threshold + 1):
                try:
                    _raise_spike_connection_error(attempt)
                except ConnectionError as exc:
                    if client.capture_exception(
                        exc,
                        extra={"scenario": "spike_storm", "attempt": attempt},
                    ):
                        sent_count += 1
            client.flush(timeout=10.0)
            detail = (
                f"{settings.spike_threshold} adet ConnectionError "
                "Python SDK üzerinden canlı gönderildi."
            )

        stats = client.get_stats()
        last_resp = client.last_response
        all_resps = client.recent_responses

        last_issue_id = (
            str(last_resp["issue_id"]) if last_resp and last_resp.get("issue_id") else None
        )
        return LabTriggerResponse(
            scenario=body.scenario,
            project_id=project["id"],
            sent_count=sent_count,
            delivered_count=int(stats["delivered"]),
            issue_id=last_issue_id,
            status=last_resp["status"] if last_resp and last_resp.get("status") else None,
            reopened=any(bool(item.get("reopened")) for item in all_resps),
            spike_triggered=any(bool(item.get("spike_triggered")) for item in all_resps),
            detail=detail,
        )
    finally:
        try:
            if client is not None:
                client.close(timeout=2.0)
        finally:
            request.app.state.lab_tokens.revoke(lab_token)
