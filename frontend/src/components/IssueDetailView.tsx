import { useEffect, useState } from "react";
import { ArrowLeft, Check, Copy } from "lucide-react";
import type {
  IssueDetailResponse,
  IssueStatus,
  ProjectSummary,
} from "../types/api";
import { ApiError, fetchIssueDetail, updateIssueStatus } from "../lib/api";
import {
  copyToClipboard,
  formatDateTime,
  formatRelativeTime,
  formatTime,
  LEVEL_LABELS,
  STATUS_DOT_COLOR,
  STATUS_LABELS,
} from "../lib/format";
import { MaskedJsonView } from "./MaskedJsonView";

interface IssueDetailViewProps {
  issueId: string;
  projects: ProjectSummary[];
  refreshTick: number;
  onBack: () => void;
  onIssueUpdated: () => void;
}

export function IssueDetailView({
  issueId,
  projects,
  refreshTick,
  onBack,
  onIssueUpdated,
}: IssueDetailViewProps) {
  const [detail, setDetail] = useState<IssueDetailResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selectedEventId, setSelectedEventId] = useState<string | null>(null);
  const [updatingStatus, setUpdatingStatus] = useState<IssueStatus | null>(null);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  useEffect(() => {
    setDetail(null);
    setSelectedEventId(null);
    setError(null);
    setLoading(true);
  }, [issueId]);

  useEffect(() => {
    let cancelled = false;
    setError(null);

    fetchIssueDetail(issueId)
      .then((res) => {
        if (cancelled) return;
        setDetail(res);
        setSelectedEventId((prev) => {
          if (prev && res.recent_events.some((ev) => ev.id === prev)) {
            return prev;
          }
          return res.latest_event?.id ?? res.recent_events[0]?.id ?? null;
        });
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        if (err instanceof ApiError && err.status === 404) {
          setDetail(null);
          setError("Bu hata kaydı silinmiş veya temizlenmiş.");
          return;
        }
        setError(
          err instanceof Error ? err.message : "Hata detayı yüklenemedi."
        );
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [issueId, refreshTick]);

  async function handleCopy(key: string, text: string) {
    const ok = await copyToClipboard(text);
    if (!ok) return;
    setCopiedKey(key);
    window.setTimeout(() => {
      setCopiedKey((current) => (current === key ? null : current));
    }, 1500);
  }

  async function handleStatusChange(nextStatus: IssueStatus) {
    if (!detail || detail.status === nextStatus) return;
    setUpdatingStatus(nextStatus);
    setError(null);
    try {
      const updated = await updateIssueStatus(detail.id, nextStatus);
      setDetail((prev) =>
        prev ? { ...prev, status: updated.status } : prev
      );
      onIssueUpdated();
    } catch (err: unknown) {
      setError(
        err instanceof Error ? err.message : "Durum güncellenemedi."
      );
    } finally {
      setUpdatingStatus(null);
    }
  }

  if (loading && !detail) {
    return (
      <div className="space-y-4">
        <button type="button" onClick={onBack} className="tb-btn">
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          Hata Akışına Dön
        </button>
        <div className="tb-panel p-6 space-y-3">
          <div className="tb-skeleton h-6 w-64" />
          <div className="tb-skeleton h-4 w-96 max-w-full" />
          <div className="tb-skeleton h-32 w-full" />
        </div>
      </div>
    );
  }

  if (!detail) {
    return (
      <div className="space-y-4">
        <button type="button" onClick={onBack} className="tb-btn">
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          Hata Akışına Dön
        </button>
        <div
          className="tb-panel p-6 text-[13px]"
          style={{ color: "var(--sem-error-text)" }}
          role="alert"
        >
          {error || "Hata kaydı bulunamadı."}
        </div>
      </div>
    );
  }

  const projectName =
    projects.find((p) => p.id === detail.project_id)?.name ?? "Proje";

  const activeEvent =
    detail.recent_events.find((ev) => ev.id === selectedEventId) ??
    detail.latest_event ??
    detail.recent_events[0] ??
    null;

  const sdkLabel = activeEvent?.sdk_name
    ? `${activeEvent.sdk_name}${activeEvent.sdk_version ? ` @ ${activeEvent.sdk_version}` : ""}`
    : "—";

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <button type="button" onClick={onBack} className="tb-btn">
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          Hata Akışına Dön
        </button>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => void handleStatusChange("resolved")}
            disabled={detail.status === "resolved" || updatingStatus !== null}
            className={`tb-btn ${detail.status !== "resolved" ? "tb-btn-primary" : ""}`}
          >
            {updatingStatus === "resolved" ? "Kaydediliyor..." : "Çözüldü"}
          </button>
          <button
            type="button"
            onClick={() => void handleStatusChange("ignored")}
            disabled={detail.status === "ignored" || updatingStatus !== null}
            className="tb-btn"
          >
            {updatingStatus === "ignored" ? "Kaydediliyor..." : "Yoksay"}
          </button>
          <button
            type="button"
            onClick={() => void handleStatusChange("reopened")}
            disabled={
              detail.status === "open" ||
              detail.status === "reopened" ||
              updatingStatus !== null
            }
            className="tb-btn"
          >
            {updatingStatus === "reopened" ? "Kaydediliyor..." : "Yeniden Aç"}
          </button>
        </div>
      </div>

      {error && (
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
          {error}
        </div>
      )}

      <section
        className="tb-panel overflow-hidden"
        style={{ borderLeft: `3px solid ${STATUS_DOT_COLOR[detail.status]}` }}
      >
        <div className="p-5 space-y-2">
          <div className="flex flex-wrap items-center gap-2.5">
            <span className="inline-flex items-center gap-1.5 text-[13px] font-medium">
              <span
                className="inline-block h-1.5 w-1.5 rounded-full"
                style={{ backgroundColor: STATUS_DOT_COLOR[detail.status] }}
              />
              <span>{STATUS_LABELS[detail.status]}</span>
            </span>
            <span className="caption-mono">·</span>
            <span className="caption-mono">{projectName}</span>
          </div>

          <h1 className="tb-page-title break-words">
            {detail.error_type}
          </h1>

          <p
            className="text-[14px] leading-[22px] max-w-[75ch] break-words"
            style={{ color: "var(--text-body)" }}
          >
            {activeEvent?.message || detail.title}
          </p>

          <div className="pt-1 flex flex-wrap items-center gap-x-4 gap-y-2">
            <span className="caption-mono" style={{ color: "var(--text-body)" }}>
              Konum: <span style={{ color: "var(--text-ink)" }}>{detail.culprit}</span>
            </span>
            <button
              type="button"
              onClick={() => void handleCopy("fingerprint", detail.fingerprint)}
              className="inline-flex items-center gap-1.5 caption-mono cursor-pointer hover:underline"
              title="Tam SHA-256 parmak izini kopyala"
            >
              <span>Parmak izi: {detail.fingerprint.slice(0, 12)}</span>
              {copiedKey === "fingerprint" ? (
                <Check className="h-3 w-3" style={{ color: "var(--sem-live)" }} aria-hidden="true" />
              ) : (
                <Copy className="h-3 w-3" aria-hidden="true" />
              )}
            </button>
          </div>
        </div>

        <div
          className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-[minmax(0,1fr)_minmax(0,0.75fr)_minmax(0,1.75fr)_minmax(0,1fr)_minmax(0,1fr)_minmax(0,0.85fr)] gap-px border-t"
          style={{
            borderColor: "var(--border-hairline)",
            backgroundColor: "var(--border-hairline)",
          }}
        >
          <div
            className="p-3.5"
            style={{ backgroundColor: "var(--bg-surface-2)" }}
          >
            <div className="caption-mono">Ortam</div>
            <div className="mt-1 font-mono text-[13px] truncate">
              {activeEvent?.environment ?? "—"}
            </div>
          </div>

          <div
            className="p-3.5"
            style={{ backgroundColor: "var(--bg-surface-2)" }}
          >
            <div className="caption-mono">Seviye</div>
            <div className="mt-1 font-mono text-[13px]">
              {activeEvent ? LEVEL_LABELS[activeEvent.level] : LEVEL_LABELS[detail.level]}
            </div>
          </div>

          <div
            className="p-3.5 min-w-0"
            style={{ backgroundColor: "var(--bg-surface-2)" }}
          >
            <div className="caption-mono">SDK</div>
            <div className="mt-1 font-mono text-[13px] break-words" title={sdkLabel}>
              {sdkLabel}
            </div>
          </div>

          <div
            className="p-3.5"
            style={{ backgroundColor: "var(--bg-surface-2)" }}
          >
            <div className="caption-mono">İlk görülme</div>
            <div
              className="mt-1 font-mono text-[12px] tabular-nums"
              title={formatDateTime(detail.first_seen)}
            >
              {formatRelativeTime(detail.first_seen)}
            </div>
          </div>

          <div
            className="p-3.5"
            style={{ backgroundColor: "var(--bg-surface-2)" }}
          >
            <div className="caption-mono">Son görülme</div>
            <div
              className="mt-1 font-mono text-[12px] tabular-nums"
              title={formatDateTime(detail.last_seen)}
            >
              {formatRelativeTime(detail.last_seen)}
            </div>
          </div>

          <div
            className="p-3.5"
            style={{ backgroundColor: "var(--bg-surface-2)" }}
          >
            <div className="caption-mono">Toplam tekrar</div>
            <div className="mt-1 font-mono text-[13px] font-medium tabular-nums">
              {detail.occurrence_count}
            </div>
          </div>
        </div>
      </section>

      {detail.recent_events.length > 1 && (
        <section className="flex flex-wrap items-center justify-between gap-2">
          <span className="caption-mono">
            Son olay kayıtları ({detail.recent_events.length})
          </span>
          <div className="flex flex-wrap items-center gap-1.5">
            {detail.recent_events.map((ev, idx) => {
              const selected = activeEvent?.id === ev.id;
              return (
                <button
                  key={ev.id}
                  type="button"
                  onClick={() => setSelectedEventId(ev.id)}
                  className="rounded-[6px] border px-2.5 py-1 caption-mono tabular-nums cursor-pointer transition-colors duration-150"
                  style={{
                    borderColor: selected
                      ? "var(--border-strong)"
                      : "var(--border-hairline)",
                    backgroundColor: selected
                      ? "var(--bg-surface-2)"
                      : "var(--bg-surface)",
                    color: selected ? "var(--text-ink)" : "var(--text-body)",
                  }}
                >
                  #{idx + 1} · {formatTime(ev.received_at)}
                </button>
              );
            })}
          </div>
        </section>
      )}

      <section className="tb-panel overflow-hidden">
        <div
          className="flex items-center justify-between gap-3 border-b px-4 py-2.5"
          style={{
            borderColor: "var(--border-hairline)",
            backgroundColor: "var(--bg-surface-2)",
          }}
        >
          <h2 className="tb-section-title">Stack Trace</h2>
          {activeEvent?.stack_trace && (
            <button
              type="button"
              onClick={() => void handleCopy("stack", activeEvent.stack_trace ?? "")}
              className="tb-btn h-7 px-2.5 text-[12px]"
            >
              {copiedKey === "stack" ? (
                <>
                  <Check className="h-3.5 w-3.5" aria-hidden="true" />
                  Kopyalandı
                </>
              ) : (
                <>
                  <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                  Kopyala
                </>
              )}
            </button>
          )}
        </div>
        <div className="p-4">
          {activeEvent?.stack_trace ? (
            <pre
              className="m-0 overflow-x-auto font-mono text-[13px] leading-[20px] whitespace-pre"
              style={{ color: "var(--text-ink)" }}
            >
              <code>{activeEvent.stack_trace}</code>
            </pre>
          ) : (
            <p className="caption-mono py-2">
              Bu olay için Stack Trace kaydedilmedi.
            </p>
          )}
        </div>
      </section>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <section className="tb-panel overflow-hidden">
          <div
            className="flex items-center justify-between gap-3 border-b px-4 py-2.5"
            style={{
              borderColor: "var(--border-hairline)",
              backgroundColor: "var(--bg-surface-2)",
            }}
          >
            <h2 className="tb-section-title">İstek Bağlamı</h2>
            {activeEvent?.request_context && (
              <button
                type="button"
                onClick={() =>
                  void handleCopy(
                    "req",
                    JSON.stringify(activeEvent.request_context, null, 2)
                  )
                }
                className="tb-btn h-7 px-2.5 text-[12px]"
              >
                {copiedKey === "req" ? (
                  <>
                    <Check className="h-3.5 w-3.5" aria-hidden="true" />
                    Kopyalandı
                  </>
                ) : (
                  <>
                    <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                    Kopyala
                  </>
                )}
              </button>
            )}
          </div>
          <div className="p-4">
            <MaskedJsonView
              data={activeEvent?.request_context ?? null}
              emptyLabel="İstek bağlamı (request_context) gönderilmedi."
            />
          </div>
        </section>

        <section className="tb-panel overflow-hidden">
          <div
            className="flex items-center justify-between gap-3 border-b px-4 py-2.5"
            style={{
              borderColor: "var(--border-hairline)",
              backgroundColor: "var(--bg-surface-2)",
            }}
          >
            <h2 className="tb-section-title">Maskelenmiş Payload</h2>
            {activeEvent?.extra && (
              <button
                type="button"
                onClick={() =>
                  void handleCopy(
                    "extra",
                    JSON.stringify(activeEvent.extra, null, 2)
                  )
                }
                className="tb-btn h-7 px-2.5 text-[12px]"
              >
                {copiedKey === "extra" ? (
                  <>
                    <Check className="h-3.5 w-3.5" aria-hidden="true" />
                    Kopyalandı
                  </>
                ) : (
                  <>
                    <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                    Kopyala
                  </>
                )}
              </button>
            )}
          </div>
          <div className="p-4">
            <MaskedJsonView
              data={activeEvent?.extra ?? null}
              emptyLabel="Ek Payload (extra) gönderilmedi."
            />
          </div>
        </section>
      </div>
    </div>
  );
}
