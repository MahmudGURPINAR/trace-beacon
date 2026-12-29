import type {
  AlertListResponse,
  HourlyStatsResponse,
  IssueDetailResponse,
  IssueListResponse,
  IssueStatus,
  IssueSummary,
  LabDemoSessionResponse,
  LabScenario,
  LabTriggerResponse,
  ProjectClearResponse,
  ProjectCreateResponse,
  ProjectDeleteResponse,
  ProjectSummary,
  SpikeAlertItem,
} from "../types/api";

const envBase =
  typeof import.meta.env.VITE_API_BASE_URL === "string"
    ? import.meta.env.VITE_API_BASE_URL.trim()
    : "";

const adminToken =
  typeof import.meta.env.VITE_ADMIN_TOKEN === "string"
    ? import.meta.env.VITE_ADMIN_TOKEN.trim()
    : "";

const rawBase =
  envBase === "/"
    ? typeof window !== "undefined"
      ? window.location.origin
      : "http://127.0.0.1:8010"
    : envBase || "http://127.0.0.1:8010";

export const API_BASE_URL = rawBase.replace(/\/+$/, "");

export class ApiError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(adminToken ? { "X-Admin-Token": adminToken } : {}),
      ...(init?.headers ?? {}),
    },
  });

  if (!response.ok) {
    let detail = `İstek başarısız oldu (HTTP ${response.status})`;
    try {
      const data = (await response.json()) as { detail?: unknown };
      if (typeof data?.detail === "string" && data.detail.trim()) {
        detail = data.detail;
      }
    } catch {
      // Fall back to default message.
    }
    throw new ApiError(response.status, detail);
  }

  return (await response.json()) as T;
}

export function getStreamUrl(): string {
  return `${API_BASE_URL}/api/v1/stream`;
}

export function fetchProjects(): Promise<ProjectSummary[]> {
  return requestJson<ProjectSummary[]>("/api/v1/projects");
}

export function createProject(name: string): Promise<ProjectCreateResponse> {
  return requestJson<ProjectCreateResponse>("/api/v1/projects", {
    method: "POST",
    body: JSON.stringify({ name }),
  });
}

export function deleteProject(projectId: string): Promise<ProjectDeleteResponse> {
  return requestJson<ProjectDeleteResponse>(
    `/api/v1/projects/${encodeURIComponent(projectId)}`,
    { method: "DELETE" }
  );
}

export function clearProjectEvents(
  projectId: string
): Promise<ProjectClearResponse> {
  return requestJson<ProjectClearResponse>(
    `/api/v1/projects/${encodeURIComponent(projectId)}/events`,
    { method: "DELETE" }
  );
}

export interface FetchIssuesParams {
  projectId?: string;
  status?: IssueStatus | "all";
  q?: string;
  limit?: number;
  offset?: number;
}

export function fetchIssues(
  params: FetchIssuesParams = {}
): Promise<IssueListResponse> {
  const query = new URLSearchParams();
  if (params.projectId) query.set("project_id", params.projectId);
  if (params.status && params.status !== "all") {
    query.set("status", params.status);
  }
  if (params.q && params.q.trim()) query.set("q", params.q.trim());
  if (params.limit !== undefined) query.set("limit", String(params.limit));
  if (params.offset !== undefined) query.set("offset", String(params.offset));
  const suffix = query.toString() ? `?${query.toString()}` : "";
  return requestJson<IssueListResponse>(`/api/v1/issues${suffix}`);
}

export function fetchIssueDetail(issueId: string): Promise<IssueDetailResponse> {
  return requestJson<IssueDetailResponse>(
    `/api/v1/issues/${encodeURIComponent(issueId)}`
  );
}

export function updateIssueStatus(
  issueId: string,
  status: IssueStatus
): Promise<IssueSummary> {
  return requestJson<IssueSummary>(
    `/api/v1/issues/${encodeURIComponent(issueId)}/status`,
    {
      method: "PATCH",
      body: JSON.stringify({ status }),
    }
  );
}

export function fetchHourlyStats(
  projectId?: string
): Promise<HourlyStatsResponse> {
  const suffix = projectId
    ? `?project_id=${encodeURIComponent(projectId)}`
    : "";
  return requestJson<HourlyStatsResponse>(`/api/v1/stats/hourly${suffix}`);
}

export function fetchAlerts(
  projectId?: string,
  activeOnly = true
): Promise<AlertListResponse> {
  const query = new URLSearchParams();
  if (projectId) query.set("project_id", projectId);
  query.set("active_only", String(activeOnly));
  return requestJson<AlertListResponse>(`/api/v1/alerts?${query.toString()}`);
}

export function acknowledgeAlert(alertId: string): Promise<SpikeAlertItem> {
  return requestJson<SpikeAlertItem>(
    `/api/v1/alerts/${encodeURIComponent(alertId)}/acknowledge`,
    { method: "PATCH" }
  );
}

export function triggerLabScenario(
  projectId: string,
  scenario: LabScenario
): Promise<LabTriggerResponse> {
  return requestJson<LabTriggerResponse>("/api/v1/lab/trigger", {
    method: "POST",
    body: JSON.stringify({ project_id: projectId, scenario }),
  });
}

export function createLabDemoSession(): Promise<LabDemoSessionResponse> {
  return requestJson<LabDemoSessionResponse>("/api/v1/lab/demo-session", {
    method: "POST",
  });
}
