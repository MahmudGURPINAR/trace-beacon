import { useEffect, useMemo, useState } from "react";
import { AlertTriangle, FlaskConical, Search, X } from "lucide-react";
import type {
  HourlyStatsResponse,
  IssueStatus,
  IssueSummary,
  ProjectSummary,
  SpikeAlertItem,
} from "../types/api";
import { fetchHourlyStats, fetchIssues } from "../lib/api";
import {
  formatDateTime,
  formatRelativeTime,
  STATUS_DOT_COLOR,
  STATUS_LABELS,
} from "../lib/format";
import { HourlyChart } from "./HourlyChart";

interface IssueFeedViewProps {
  projects: ProjectSummary[];
  alerts: SpikeAlertItem[];
  refreshTick: number;
  selectedProjectId: string;
  onSelectProjectId: (projectId: string) => void;
  onOpenIssue: (issueId: string) => void;
  onAcknowledgeAlert: (alertId: string) => Promise<void>;
  onNavigateLab: () => void;
}

const STATUS_OPTIONS: ReadonlyArray<{ id: IssueStatus | "all"; label: string }> = [
  { id: "all", label: "Tümü" },
  { id: "open", label: "Açık" },
  { id: "reopened", label: "Yeniden Açıldı" },
  { id: "resolved", label: "Çözüldü" },
  { id: "ignored", label: "Yoksayıldı" },
];

function extractMessagePreview(errorType: string, title: string): string {
  const trimmed = title.trim();
  if (!trimmed || trimmed === errorType) return "";
  const prefix = `${errorType}:`;
  if (trimmed.startsWith(prefix)) {
    return trimmed.slice(prefix.length).trim();
  }
  return trimmed;
}

export function IssueFeedView({
  projects,
  alerts,
  refreshTick,
  selectedProjectId,
  onSelectProjectId,
  onOpenIssue,
  onAcknowledgeAlert,
  onNavigateLab,
}: IssueFeedViewProps) {
  const [statusFilter, setStatusFilter] = useState<IssueStatus | "all">("all");
  const [searchInput, setSearchInput] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");

  const [issues, setIssues] = useState<IssueSummary[]>([]);
  const [totalIssues, setTotalIssues] = useState(0);
  const [issuesLoading, setIssuesLoading] = useState(true);
  const [issuesError, setIssuesError] = useState<string | null>(null);

  const [hourlyStats, setHourlyStats] = useState<HourlyStatsResponse | null>(null);
  const [statsLoading, setStatsLoading] = useState(true);
  const [ackingAlertId, setAckingAlertId] = useState<string | null>(null);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedQuery(searchInput.trim());
    }, 200);
    return () => window.clearTimeout(timer);
  }, [searchInput]);

  useEffect(() => {
    let cancelled = false;
    setIssuesError(null);

    fetchIssues({
      projectId: selectedProjectId || undefined,
      status: statusFilter,
      q: debouncedQuery || undefined,
      limit: 100,
    })
      .then((res) => {
        if (cancelled) return;
        setIssues(res.items);
        setTotalIssues(res.total);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setIssuesError(
          err instanceof Error ? err.message : "Hata listesi alınamadı."
        );
      })
      .finally(() => {
        if (!cancelled) setIssuesLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [selectedProjectId, statusFilter, debouncedQuery, refreshTick]);

  useEffect(() => {
    let cancelled = false;

    fetchHourlyStats(selectedProjectId || undefined)
      .then((res) => {
        if (cancelled) return;
        setHourlyStats(res);
      })
      .catch(() => {
        // Keep last valid chart state on transient error.
      })
      .finally(() => {
        if (!cancelled) setStatsLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [selectedProjectId, refreshTick]);

  const projectMap = useMemo(() => {
    const map = new Map<string, ProjectSummary>();
    for (const project of projects) {
      map.set(project.id, project);
    }
    return map;
  }, [projects]);

  const visibleAlerts = useMemo(() => {
    if (!selectedProjectId) return alerts;
    return alerts.filter((a) => a.project_id === selectedProjectId);
  }, [alerts, selectedProjectId]);

  const selectedProjectName = selectedProjectId
    ? projectMap.get(selectedProjectId)?.name ?? "Seçili proje"
    : "Tüm projeler";

  const hasActiveFilters =
    Boolean(selectedProjectId) ||
    statusFilter !== "all" ||
    Boolean(debouncedQuery);

  async function handleAcknowledge(alertId: string) {
    setAckingAlertId(alertId);
    setIssuesError(null);
    try {
      await onAcknowledgeAlert(alertId);
    } catch (err: unknown) {
      setIssuesError(
        err instanceof Error ? err.message : "Sıçrama uyarısı kapatılamadı."
      );
    } finally {
      setAckingAlertId(null);
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="tb-page-title">Hata akışı</h1>
          <p className="mt-1 text-[13px]" style={{ color: "var(--text-body)" }}>
            Gruplanmış çalışma zamanı hataları SSE üzerinden gerçek zamanlı akar.
          </p>
        </div>

        <div className="caption-mono tabular-nums">
          {totalIssues} kayıt listeleniyor
        </div>
      </div>

      {visibleAlerts.length > 0 && (
        <div className="space-y-2" role="region" aria-label="Sıçrama uyarıları">
          {visibleAlerts.map((alert) => {
            const name =
              alert.project_name ||
              projectMap.get(alert.project_id)?.name ||
              "Proje";
            return (
              <div
                key={alert.id}
                className="flex flex-wrap items-center justify-between gap-3 rounded-[8px] border px-4 py-3"
                style={{
                  backgroundColor: "var(--sem-error-soft)",
                  borderColor: "var(--sem-error-border)",
                  borderLeft: "3px solid var(--sem-error)",
                }}
              >
                <div className="flex items-start gap-2.5 min-w-0 flex-1">
                  <AlertTriangle
                    className="mt-0.5 h-4 w-4 shrink-0"
                    style={{ color: "var(--sem-error-text)" }}
                    aria-hidden="true"
                  />
                  <div className="min-w-0 break-words text-[13px] leading-[18px]">
                    <span
                      className="font-semibold"
                      style={{ color: "var(--sem-error-text)" }}
                    >
                      Sıçrama Uyarısı
                    </span>{" "}
                    <span style={{ color: "var(--text-ink)" }}>
                      — {name}: son {alert.window_minutes} dakikada{" "}
                      <span className="font-mono tabular-nums font-medium">
                        {alert.event_count}
                      </span>{" "}
                      olay (eşik: {alert.threshold})
                    </span>
                    <span
                      className="ml-2 caption-mono"
                      style={{ color: "var(--text-body)" }}
                    >
                      {formatRelativeTime(alert.triggered_at)}
                    </span>
                  </div>
                </div>

                <button
                  type="button"
                  onClick={() => void handleAcknowledge(alert.id)}
                  disabled={ackingAlertId === alert.id}
                  className="tb-btn shrink-0"
                >
                  {ackingAlertId === alert.id ? "Kapatılıyor..." : "Kapat"}
                </button>
              </div>
            );
          })}
        </div>
      )}

      <HourlyChart
        buckets={hourlyStats?.buckets ?? []}
        total={hourlyStats?.total ?? 0}
        loading={statsLoading}
        projectLabel={selectedProjectName}
      />

      <section aria-label="Hata filtreleri ve listesi" className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <label className="sr-only" htmlFor="feed-project-filter">
              Proje filtresi
            </label>
            <select
              id="feed-project-filter"
              value={selectedProjectId}
              onChange={(e) => onSelectProjectId(e.target.value)}
              className="tb-input min-w-[180px]"
            >
              <option value="">Tüm projeler</option>
              {projects.map((project) => (
                <option key={project.id} value={project.id}>
                  {project.name}
                </option>
              ))}
            </select>

            <div
              className="inline-flex flex-wrap items-center rounded-[6px] border p-0.5"
              style={{
                borderColor: "var(--border-hairline)",
                backgroundColor: "var(--bg-surface)",
              }}
              role="group"
              aria-label="Durum filtresi"
            >
              {STATUS_OPTIONS.map((opt) => {
                const active = statusFilter === opt.id;
                return (
                  <button
                    key={opt.id}
                    type="button"
                    onClick={() => setStatusFilter(opt.id)}
                    aria-pressed={active}
                    className="rounded-[4px] px-2.5 py-1 text-[12px] font-medium cursor-pointer transition-colors duration-150"
                    style={{
                      backgroundColor: active
                        ? "var(--bg-surface-2)"
                        : "transparent",
                      color: active ? "var(--text-ink)" : "var(--text-body)",
                    }}
                  >
                    {opt.label}
                  </button>
                );
              })}
            </div>
          </div>

          <div className="relative w-full sm:w-[320px]">
            <Search
              className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2"
              style={{ color: "var(--text-mute)" }}
              aria-hidden="true"
            />
            <label className="sr-only" htmlFor="feed-search-input">
              Hatalarda ara
            </label>
            <input
              id="feed-search-input"
              type="text"
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              placeholder="Hata türü, mesaj veya dosya ara..."
              className="tb-input w-full pl-9 pr-8"
            />
            {searchInput && (
              <button
                type="button"
                onClick={() => setSearchInput("")}
                aria-label="Aramayı temizle"
                className="absolute right-2 top-1/2 -translate-y-1/2 cursor-pointer p-0.5"
                style={{ color: "var(--text-mute)" }}
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            )}
          </div>
        </div>

        {issuesError && (
          <div
            className="rounded-[8px] border px-4 py-3 text-[13px]"
            style={{
              backgroundColor: "var(--sem-error-soft)",
              borderColor: "var(--sem-error-border)",
              borderLeft: "3px solid var(--sem-error)",
              color: "var(--sem-error-text)",
            }}
            role="alert"
          >
            {issuesError}
          </div>
        )}

        <div className="tb-panel overflow-hidden">
          {issuesLoading && issues.length === 0 ? (
            <div className="divide-y" style={{ borderColor: "var(--border-hairline)" }}>
              {Array.from({ length: 4 }).map((_, idx) => (
                <div
                  key={idx}
                  className="flex items-center justify-between gap-4 px-4 py-3.5"
                  style={{ borderColor: "var(--border-hairline)" }}
                >
                  <div className="space-y-2 flex-1">
                    <div className="tb-skeleton h-4 w-56" />
                    <div className="tb-skeleton h-3 w-80 max-w-full" />
                  </div>
                  <div className="tb-skeleton h-4 w-16" />
                </div>
              ))}
            </div>
          ) : issues.length === 0 ? (
            <div className="flex flex-col items-center justify-center px-6 py-14 text-center">
              <p
                className="text-[14px] font-medium"
                style={{ color: "var(--text-ink)" }}
              >
                {hasActiveFilters
                  ? "Seçili filtrelere uyan hata kaydı bulunamadı."
                  : "Henüz kayıtlı hata yok."}
              </p>
              <p
                className="mt-1 max-w-md text-[13px]"
                style={{ color: "var(--text-body)" }}
              >
                {hasActiveFilters
                  ? "Filtreleri temizleyerek tüm hataları görebilirsiniz."
                  : "Test Laboratuvarı'ndan gerçek bir Python veya JavaScript hatası tetikleyerek akışı canlı izleyin."}
              </p>
              <div className="mt-4 flex items-center gap-2">
                {hasActiveFilters ? (
                  <button
                    type="button"
                    onClick={() => {
                      onSelectProjectId("");
                      setStatusFilter("all");
                      setSearchInput("");
                      setDebouncedQuery("");
                    }}
                    className="tb-btn"
                  >
                    Filtreleri temizle
                  </button>
                ) : (
                  <button
                    type="button"
                    onClick={onNavigateLab}
                    className="tb-btn tb-btn-primary"
                  >
                    <FlaskConical className="h-3.5 w-3.5" aria-hidden="true" />
                    Test Laboratuvarı'na Git
                  </button>
                )}
              </div>
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left">
                <thead>
                  <tr
                    className="border-b"
                    style={{
                      borderColor: "var(--border-hairline)",
                      backgroundColor: "var(--bg-surface-2)",
                    }}
                  >
                    <th className="caption-mono px-4 py-2.5 w-[132px]">
                      Durum
                    </th>
                    <th className="caption-mono px-4 py-2.5">Hata & Konum</th>
                    <th className="caption-mono px-4 py-2.5 w-[170px] hidden md:table-cell">
                      Proje
                    </th>
                    <th className="caption-mono px-4 py-2.5 w-[88px] text-right">
                      Tekrar
                    </th>
                    <th className="caption-mono px-4 py-2.5 w-[132px] text-right">
                      Son görülme
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {issues.map((issue) => {
                    const projectName =
                      projectMap.get(issue.project_id)?.name ?? "—";
                    const messagePreview = extractMessagePreview(
                      issue.error_type,
                      issue.title
                    );
                    return (
                      <tr
                        key={issue.id}
                        onClick={() => onOpenIssue(issue.id)}
                        className="border-b last:border-b-0 cursor-pointer transition-colors duration-150 hover:bg-[var(--bg-surface-2)]"
                        style={{ borderColor: "var(--border-hairline)" }}
                      >
                        <td className="px-4 py-3 align-top">
                          <span className="inline-flex items-center gap-2 text-[13px] whitespace-nowrap">
                            <span
                              className="inline-block h-1.5 w-1.5 rounded-full shrink-0"
                              style={{
                                backgroundColor: STATUS_DOT_COLOR[issue.status],
                              }}
                            />
                            <span
                              style={{
                                color:
                                  issue.status === "ignored"
                                    ? "var(--text-caption)"
                                    : "var(--text-ink)",
                              }}
                            >
                              {STATUS_LABELS[issue.status]}
                            </span>
                          </span>
                        </td>

                        <td className="px-4 py-3 align-top max-w-[520px]">
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              onOpenIssue(issue.id);
                            }}
                            className="block w-full text-left cursor-pointer rounded-[4px] bg-transparent p-0"
                          >
                            <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                              <span
                                className="font-medium text-[14px]"
                                style={{ color: "var(--text-ink)" }}
                              >
                                {issue.error_type}
                              </span>
                              {messagePreview && (
                                <span
                                  className="truncate text-[13px] max-w-[380px]"
                                  style={{ color: "var(--text-body)" }}
                                  title={messagePreview}
                                >
                                  {messagePreview}
                                </span>
                              )}
                            </div>
                            <div className="mt-0.5 caption-mono truncate">
                              {issue.culprit}
                            </div>
                          </button>
                        </td>

                        <td
                          className="px-4 py-3 align-top text-[13px] hidden md:table-cell truncate max-w-[170px]"
                          style={{ color: "var(--text-body)" }}
                          title={projectName}
                        >
                          {projectName}
                        </td>

                        <td
                          className="px-4 py-3 align-top text-right font-mono text-[13px] tabular-nums"
                          style={{ color: "var(--text-ink)" }}
                        >
                          {issue.occurrence_count}
                        </td>

                        <td
                          className="px-4 py-3 align-top text-right caption-mono tabular-nums whitespace-nowrap"
                          title={formatDateTime(issue.last_seen)}
                        >
                          {formatRelativeTime(issue.last_seen)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </section>
    </div>
  );
}
