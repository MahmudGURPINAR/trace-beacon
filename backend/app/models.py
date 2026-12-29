"""Strict Pydantic v2 request and response schemas."""

from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from .database import format_utc_iso, parse_utc_iso

MAX_FREEFORM_JSON_BYTES = 65_536

IssueStatus = Literal["open", "reopened", "resolved", "ignored"]
EventLevel = Literal["debug", "info", "warning", "error", "fatal"]
LabScenario = Literal[
    "zero_division",
    "key_error",
    "sensitive_payload",
    "regression",
    "spike_storm",
]


class HealthResponse(BaseModel):
    status: str


class IngestEventRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    error_type: str = Field(..., min_length=1, max_length=200)
    message: str = Field(..., max_length=20_000)
    stack_trace: str | None = Field(default=None, max_length=100_000)
    level: EventLevel = Field(default="error")
    environment: str = Field(default="production", min_length=1, max_length=100)
    request_context: dict[str, Any] | None = None
    extra: dict[str, Any] | None = Field(
        default=None,
        validation_alias=AliasChoices("extra", "payload"),
    )
    sdk_name: str | None = Field(default=None, max_length=100)
    sdk_version: str | None = Field(default=None, max_length=50)
    timestamp: str | None = Field(default=None, max_length=64)

    @field_validator("error_type", "environment")
    @classmethod
    def _strip_non_empty(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Field must not be blank")
        return stripped

    @field_validator("timestamp")
    @classmethod
    def _validate_timestamp(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            dt = parse_utc_iso(value)
        except ValueError as exc:
            raise ValueError("timestamp must be a valid ISO-8601 datetime") from exc
        return format_utc_iso(dt)

    @model_validator(mode="after")
    def _validate_freeform_json_size(self) -> IngestEventRequest:
        total_bytes = 0
        for field_val in (self.request_context, self.extra):
            if field_val is not None:
                try:
                    encoded = json.dumps(field_val, ensure_ascii=False).encode("utf-8")
                except (TypeError, ValueError) as exc:
                    raise ValueError("request_context and extra must be JSON-serializable") from exc
                total_bytes += len(encoded)
        if total_bytes > MAX_FREEFORM_JSON_BYTES:
            raise ValueError(
                "Combined request_context and extra JSON size exceeds "
                f"{MAX_FREEFORM_JSON_BYTES} bytes"
            )
        return self


class IngestEventResponse(BaseModel):
    event_id: str
    issue_id: str
    fingerprint: str
    status: IssueStatus
    occurrence_count: int
    reopened: bool
    spike_triggered: bool


class ProjectCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=120)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Project name must not be blank")
        return stripped


class ProjectSummary(BaseModel):
    id: str
    name: str
    api_key_prefix: str
    created_at: str
    open_issues_count: int
    total_events_count: int


class ProjectCreateResponse(ProjectSummary):
    api_key: str


class ProjectDeleteResponse(BaseModel):
    deleted: bool
    project_id: str


class ProjectClearResponse(BaseModel):
    cleared: bool
    project_id: str
    deleted_issues: int
    deleted_events: int
    deleted_alerts: int


class EventDetail(BaseModel):
    id: str
    issue_id: str
    project_id: str
    error_type: str
    message: str
    stack_trace: str | None
    level: EventLevel
    environment: str
    request_context: dict[str, Any] | None
    extra: dict[str, Any] | None
    sdk_name: str | None
    sdk_version: str | None
    timestamp: str
    received_at: str


class IssueSummary(BaseModel):
    id: str
    project_id: str
    fingerprint: str
    error_type: str
    title: str
    culprit: str
    level: EventLevel
    status: IssueStatus
    occurrence_count: int
    first_seen: str
    last_seen: str


class IssueListResponse(BaseModel):
    items: list[IssueSummary]
    total: int
    limit: int
    offset: int


class IssueDetailResponse(IssueSummary):
    latest_event: EventDetail | None
    recent_events: list[EventDetail]


class IssueStatusUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: IssueStatus


class HourlyStatBucket(BaseModel):
    hour: str
    count: int


class HourlyStatsResponse(BaseModel):
    project_id: str | None
    buckets: list[HourlyStatBucket]
    total: int


class SpikeAlertItem(BaseModel):
    id: str
    project_id: str
    project_name: str | None = None
    event_count: int
    window_minutes: int
    threshold: int
    triggered_at: str
    acknowledged: bool


class AlertListResponse(BaseModel):
    items: list[SpikeAlertItem]


class LabTriggerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: str = Field(..., min_length=1, max_length=100)
    scenario: LabScenario

    @field_validator("project_id")
    @classmethod
    def _strip_project_id(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("project_id must not be blank")
        return stripped


class LabTriggerResponse(BaseModel):
    scenario: LabScenario
    project_id: str
    sent_count: int
    delivered_count: int
    issue_id: str | None = None
    status: IssueStatus | None = None
    reopened: bool = False
    spike_triggered: bool = False
    detail: str


class LabDemoSessionResponse(BaseModel):
    project_id: str
    project_name: str
    ingest_key: str
    expires_in_seconds: int
