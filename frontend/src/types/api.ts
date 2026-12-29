export type IssueStatus = "open" | "reopened" | "resolved" | "ignored";
export type EventLevel = "debug" | "info" | "warning" | "error" | "fatal";
export type LabScenario =
  | "zero_division"
  | "key_error"
  | "sensitive_payload"
  | "regression"
  | "spike_storm";

export interface ProjectSummary {
  id: string;
  name: string;
  api_key_prefix: string;
  created_at: string;
  open_issues_count: number;
  total_events_count: number;
}

export interface ProjectCreateResponse extends ProjectSummary {
  api_key: string;
}

export interface LabDemoSessionResponse {
  project_id: string;
  project_name: string;
  ingest_key: string;
  expires_in_seconds: number;
}

export interface ProjectDeleteResponse {
  deleted: boolean;
  project_id: string;
}

export interface ProjectClearResponse {
  cleared: boolean;
  project_id: string;
  deleted_issues: number;
  deleted_events: number;
  deleted_alerts: number;
}

export interface EventDetail {
  id: string;
  issue_id: string;
  project_id: string;
  error_type: string;
  message: string;
  stack_trace: string | null;
  level: EventLevel;
  environment: string;
  request_context: Record<string, unknown> | null;
  extra: Record<string, unknown> | null;
  sdk_name: string | null;
  sdk_version: string | null;
  timestamp: string;
  received_at: string;
}

export interface IssueSummary {
  id: string;
  project_id: string;
  fingerprint: string;
  error_type: string;
  title: string;
  culprit: string;
  level: EventLevel;
  status: IssueStatus;
  occurrence_count: number;
  first_seen: string;
  last_seen: string;
}

export interface IssueListResponse {
  items: IssueSummary[];
  total: number;
  limit: number;
  offset: number;
}

export interface IssueDetailResponse extends IssueSummary {
  latest_event: EventDetail | null;
  recent_events: EventDetail[];
}

export interface HourlyStatBucket {
  hour: string;
  count: number;
}

export interface HourlyStatsResponse {
  project_id: string | null;
  buckets: HourlyStatBucket[];
  total: number;
}

export interface SpikeAlertItem {
  id: string;
  project_id: string;
  project_name: string | null;
  event_count: number;
  window_minutes: number;
  threshold: number;
  triggered_at: string;
  acknowledged: boolean;
}

export interface AlertListResponse {
  items: SpikeAlertItem[];
}

export interface LabTriggerResponse {
  scenario: LabScenario;
  project_id: string;
  sent_count: number;
  delivered_count: number;
  issue_id: string | null;
  status: IssueStatus | null;
  reopened: boolean;
  spike_triggered: boolean;
  detail: string;
}
