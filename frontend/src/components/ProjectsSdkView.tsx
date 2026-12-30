import { useEffect, useState } from "react";
import { Check, Copy, Eraser, Plus, Trash2, X } from "lucide-react";
import type { ProjectCreateResponse, ProjectSummary } from "../types/api";
import {
  API_BASE_URL,
  ApiError,
  clearProjectEvents,
  createProject,
  deleteProject,
} from "../lib/api";
import { copyToClipboard, formatDateTime } from "../lib/format";

interface ProjectsSdkViewProps {
  projects: ProjectSummary[];
  sessionApiKeys: Record<string, string>;
  onProjectCreated: (project: ProjectCreateResponse) => void;
  onProjectDeleted: (projectId: string) => void;
  onProjectsChanged: () => Promise<void>;
}

interface CreatedKeyInfo {
  id: string;
  name: string;
  api_key: string;
}

type ConfirmAction =
  | { type: "clear"; projectId: string }
  | { type: "delete"; projectId: string }
  | null;

export function ProjectsSdkView({
  projects,
  sessionApiKeys,
  onProjectCreated,
  onProjectDeleted,
  onProjectsChanged,
}: ProjectsSdkViewProps) {
  const [newProjectName, setNewProjectName] = useState("");
  const [creating, setCreating] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [createdKeyInfo, setCreatedKeyInfo] = useState<CreatedKeyInfo | null>(
    null
  );

  const [selectedProjectId, setSelectedProjectId] = useState<string>("");
  const [confirmAction, setConfirmAction] = useState<ConfirmAction>(null);
  const [busyProjectId, setBusyProjectId] = useState<string | null>(null);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  useEffect(() => {
    if (projects.length === 0) {
      setSelectedProjectId("");
      return;
    }
    if (!projects.some((p) => p.id === selectedProjectId)) {
      setSelectedProjectId(projects[0].id);
    }
  }, [projects, selectedProjectId]);

  const selectedProject =
    projects.find((p) => p.id === selectedProjectId) ?? projects[0] ?? null;

  async function handleCreateProject(event: React.FormEvent) {
    event.preventDefault();
    const trimmed = newProjectName.trim();
    if (!trimmed) {
      setFormError("Lütfen bir proje adı girin.");
      return;
    }

    setCreating(true);
    setFormError(null);
    setFeedback(null);
    try {
      const created = await createProject(trimmed);
      setNewProjectName("");
      setCreatedKeyInfo({
        id: created.id,
        name: created.name,
        api_key: created.api_key,
      });
      onProjectCreated(created);
      setFeedback(`"${created.name}" projesi oluşturuldu.`);
      await onProjectsChanged();
      setSelectedProjectId(created.id);
    } catch (err: unknown) {
      if (err instanceof ApiError && err.status === 409) {
        setFormError("Bu isimde bir proje zaten mevcut.");
      } else {
        setFormError(
          err instanceof Error ? err.message : "Proje oluşturulamadı."
        );
      }
    } finally {
      setCreating(false);
    }
  }

  async function handleConfirmClear(project: ProjectSummary) {
    setBusyProjectId(project.id);
    setFormError(null);
    setFeedback(null);
    try {
      const res = await clearProjectEvents(project.id);
      setFeedback(
        `"${project.name}" temizlendi (${res.deleted_issues} hata, ${res.deleted_events} olay silindi).`
      );
      setConfirmAction(null);
      await onProjectsChanged();
    } catch (err: unknown) {
      setFormError(
        err instanceof Error ? err.message : "Kayıtlar temizlenemedi."
      );
    } finally {
      setBusyProjectId(null);
    }
  }

  async function handleConfirmDelete(project: ProjectSummary) {
    setBusyProjectId(project.id);
    setFormError(null);
    setFeedback(null);
    try {
      await deleteProject(project.id);
      setCreatedKeyInfo((current) =>
        current?.id === project.id ? null : current
      );
      onProjectDeleted(project.id);
      setFeedback(`"${project.name}" projesi kalıcı olarak silindi.`);
      setConfirmAction(null);
      await onProjectsChanged();
    } catch (err: unknown) {
      setFormError(
        err instanceof Error ? err.message : "Proje silinemedi."
      );
    } finally {
      setBusyProjectId(null);
    }
  }

  async function handleCopy(key: string, text: string) {
    const ok = await copyToClipboard(text);
    if (!ok) return;
    setCopiedKey(key);
    window.setTimeout(() => {
      setCopiedKey((current) => (current === key ? null : current));
    }, 1500);
  }

  const selectedSessionKey = selectedProject
    ? sessionApiKeys[selectedProject.id] ?? null
    : null;
  const snippetApiKey = selectedSessionKey ?? "<PROJE_API_KEY>";

  const pythonSnippet = selectedProject
    ? `import trace_beacon\ntrace_beacon.init(\n    "${API_BASE_URL}",\n    "${snippetApiKey}",\n)`
    : "";

  const jsSnippet = selectedProject
    ? `import traceBeacon from "./sdks/js/trace-beacon.js";\ntraceBeacon.init(\n  "${API_BASE_URL}",\n  "${snippetApiKey}",\n);`
    : "";

  return (
    <div className="space-y-6">
      <div>
        <h1 className="tb-page-title">Projeler & SDK kurulumu</h1>
        <p className="mt-1 text-[13px]" style={{ color: "var(--text-body)" }}>
          Proje API Key yönetimi ve sıfır bağımlılıklı 3 satırlık SDK entegrasyonu.
        </p>
      </div>

      {formError && (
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
          {formError}
        </div>
      )}

      {createdKeyInfo && (
        <div
          className="rounded-[8px] border p-4 space-y-2.5"
          style={{
            backgroundColor: "var(--sem-warning-soft)",
            borderColor: "var(--sem-warning-border)",
            borderLeft: "3px solid var(--sem-warning)",
            color: "var(--text-ink)",
          }}
          role="status"
        >
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <div
                className="text-[13px] font-medium"
                style={{ color: "var(--sem-warning-text)" }}
              >
                Tek seferlik API Key — {createdKeyInfo.name}
              </div>
              <p className="mt-0.5 text-[12px]" style={{ color: "var(--text-body)" }}>
                Tam API Key güvenlik nedeniyle yalnızca bir kez gösterilir. Şimdi kopyalayıp güvenli bir yere kaydedin.
              </p>
            </div>
            <button
              type="button"
              onClick={() => setCreatedKeyInfo(null)}
              className="tb-btn h-7 px-2 text-[12px]"
              aria-label="Tek seferlik API Key uyarısını kapat"
            >
              <X className="h-3.5 w-3.5" aria-hidden="true" />
              Kapat
            </button>
          </div>

          <div
            className="flex flex-wrap items-center justify-between gap-2 rounded-[6px] border px-3 py-2"
            style={{
              borderColor: "var(--border-hairline)",
              backgroundColor: "var(--bg-canvas)",
            }}
          >
            <code className="font-mono text-[12px] break-all">
              {createdKeyInfo.api_key}
            </code>
            <button
              type="button"
              onClick={() =>
                void handleCopy("created-api-key", createdKeyInfo.api_key)
              }
              className="tb-btn h-7 px-2.5 text-[12px] shrink-0"
            >
              {copiedKey === "created-api-key" ? (
                <>
                  <Check className="h-3.5 w-3.5" aria-hidden="true" />
                  Kopyalandı
                </>
              ) : (
                <>
                  <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                  API Key Kopyala
                </>
              )}
            </button>
          </div>
        </div>
      )}

      {feedback && (
        <div
          className="rounded-[8px] border px-4 py-3 text-[13px]"
          style={{
            backgroundColor: "var(--sem-live-soft)",
            borderColor: "var(--sem-live-border)",
            borderLeft: "3px solid var(--sem-live)",
            color: "var(--text-ink)",
          }}
          role="status"
        >
          {feedback}
        </div>
      )}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        <div className="space-y-4 lg:col-span-7">
          <form
            onSubmit={(e) => void handleCreateProject(e)}
            className="tb-panel p-4"
          >
            <label
              htmlFor="new-project-name"
              className="block tb-section-title mb-2"
            >
              Yeni proje oluştur
            </label>
            <div className="flex flex-wrap items-center gap-2">
              <input
                id="new-project-name"
                type="text"
                value={newProjectName}
                onChange={(e) => setNewProjectName(e.target.value)}
                placeholder="Örn: Ödeme Servisi"
                maxLength={120}
                className="tb-input flex-1 min-w-[200px]"
              />
              <button
                type="submit"
                disabled={creating}
                className="tb-btn tb-btn-primary"
              >
                <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                {creating ? "Oluşturuluyor..." : "Proje Oluştur"}
              </button>
            </div>
          </form>

          <section className="tb-panel overflow-hidden" aria-label="Proje listesi">
            <div
              className="flex items-center justify-between border-b px-4 py-2.5"
              style={{
                borderColor: "var(--border-hairline)",
                backgroundColor: "var(--bg-surface-2)",
              }}
            >
              <h2 className="tb-section-title">Projeler</h2>
              <span className="caption-mono tabular-nums">
                {projects.length} proje
              </span>
            </div>

            {projects.length === 0 ? (
              <div className="px-4 py-10 text-center text-[13px]" style={{ color: "var(--text-body)" }}>
                Henüz proje yok. Yukarıdaki formdan ilk projenizi oluşturun.
              </div>
            ) : (
              <div className="p-3 space-y-2.5">
                {projects.map((project) => {
                  const isSelected = selectedProject?.id === project.id;
                  const isConfirmClear =
                    confirmAction?.type === "clear" &&
                    confirmAction.projectId === project.id;
                  const isConfirmDelete =
                    confirmAction?.type === "delete" &&
                    confirmAction.projectId === project.id;
                  const isBusy = busyProjectId === project.id;

                  return (
                    <div
                      key={project.id}
                      className="rounded-[6px] border p-4 transition-colors duration-150"
                      style={{
                        borderColor: isSelected
                          ? "var(--selected-project-border)"
                          : "var(--border-hairline)",
                        borderLeftWidth: isSelected ? "3px" : "1px",
                        backgroundColor: isSelected
                          ? "var(--bg-surface-2)"
                          : "var(--bg-surface)",
                      }}
                    >
                      <div className="flex flex-wrap items-start justify-between gap-3">
                        <button
                          type="button"
                          onClick={() => setSelectedProjectId(project.id)}
                          className="text-left cursor-pointer min-w-0 flex-1"
                        >
                          <div className="flex items-center gap-2">
                            <span
                              className="font-medium text-[14px] truncate"
                              style={{ color: "var(--text-ink)" }}
                            >
                              {project.name}
                            </span>
                            {isSelected && (
                              <span
                                className="rounded-[4px] border px-1.5 py-0.5 caption-mono"
                                style={{
                                  borderColor: "var(--border-strong)",
                                  color: "var(--text-ink)",
                                }}
                              >
                                SDK seçili
                              </span>
                            )}
                          </div>
                          <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 caption-mono tabular-nums">
                            <span>{project.open_issues_count} açık hata</span>
                            <span>·</span>
                            <span>{project.total_events_count} toplam olay</span>
                            <span>·</span>
                            <span>{formatDateTime(project.created_at)}</span>
                          </div>
                        </button>
                      </div>

                      <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
                        <div
                          className="flex items-center gap-2 rounded-[6px] border px-2.5 py-1 min-w-0 max-w-full"
                          style={{
                            borderColor: "var(--border-hairline)",
                            backgroundColor: "var(--bg-canvas)",
                          }}
                        >
                          <span className="caption-mono shrink-0">API Key</span>
                          <code className="font-mono text-[12px] min-w-0 truncate max-w-[200px] sm:max-w-[280px]">
                            {project.api_key_prefix}
                          </code>
                        </div>

                        <div className="flex flex-wrap items-center gap-2">
                          {isConfirmClear ? (
                            <>
                              <button
                                type="button"
                                onClick={() => void handleConfirmClear(project)}
                                disabled={isBusy}
                                className="tb-btn tb-btn-danger"
                              >
                                {isBusy ? "Temizleniyor..." : "Onayla: Temizle"}
                              </button>
                              <button
                                type="button"
                                onClick={() => setConfirmAction(null)}
                                disabled={isBusy}
                                className="tb-btn"
                              >
                                Vazgeç
                              </button>
                            </>
                          ) : isConfirmDelete ? (
                            <>
                              <button
                                type="button"
                                onClick={() => void handleConfirmDelete(project)}
                                disabled={isBusy}
                                className="tb-btn tb-btn-danger"
                              >
                                {isBusy ? "Siliniyor..." : "Onayla: Sil"}
                              </button>
                              <button
                                type="button"
                                onClick={() => setConfirmAction(null)}
                                disabled={isBusy}
                                className="tb-btn"
                              >
                                Vazgeç
                              </button>
                            </>
                          ) : (
                            <>
                              <button
                                type="button"
                                onClick={() =>
                                  setConfirmAction({
                                    type: "clear",
                                    projectId: project.id,
                                  })
                                }
                                className="tb-btn"
                              >
                                <Eraser className="h-3.5 w-3.5" aria-hidden="true" />
                                Kayıtları temizle
                              </button>
                              <button
                                type="button"
                                onClick={() =>
                                  setConfirmAction({
                                    type: "delete",
                                    projectId: project.id,
                                  })
                                }
                                className="tb-btn"
                              >
                                <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                                Projeyi sil
                              </button>
                            </>
                          )}
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </section>
        </div>

        <div className="space-y-4 lg:col-span-5">
          <section className="tb-panel overflow-hidden">
            <div
              className="flex items-center justify-between border-b px-4 py-2.5"
              style={{
                borderColor: "var(--border-hairline)",
                backgroundColor: "var(--bg-surface-2)",
              }}
            >
              <div>
                <h2 className="tb-section-title">Python SDK</h2>
                <p className="caption-mono">
                  {selectedProject ? selectedProject.name : "Proje seçin"}
                </p>
              </div>
              {selectedProject && (
                <button
                  type="button"
                  onClick={() => void handleCopy("py-sdk", pythonSnippet)}
                  className="tb-btn h-7 px-2.5 text-[12px]"
                >
                  {copiedKey === "py-sdk" ? (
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
            <div className="p-4 space-y-2.5">
              {selectedProject ? (
                <>
                  <pre className="tb-inset m-0 whitespace-pre-wrap break-words p-3 font-mono text-[12px] leading-[19px]">
                    <code>{pythonSnippet}</code>
                  </pre>
                  {!selectedSessionKey && (
                    <p className="caption-mono break-words">
                      Tam API Key yalnızca proje oluşturulurken bir kez gösterilir;{" "}
                      <code style={{ color: "var(--text-body)" }}>
                        {"<PROJE_API_KEY>"}
                      </code>{" "}
                      yerine anahtarınızı yazın.
                    </p>
                  )}
                  <p className="caption-mono break-words">
                    Sıfır dış bağımlılık ·{" "}
                    <code style={{ color: "var(--text-body)" }}>
                      sdks/python/trace_beacon.py
                    </code>{" "}
                    veya{" "}
                    <code style={{ color: "var(--text-body)" }}>
                      pip install -e sdks/python
                    </code>
                  </p>
                </>
              ) : (
                <p className="caption-mono">Kurulum kodu için önce proje oluşturun.</p>
              )}
            </div>
          </section>

          <section className="tb-panel overflow-hidden">
            <div
              className="flex items-center justify-between border-b px-4 py-2.5"
              style={{
                borderColor: "var(--border-hairline)",
                backgroundColor: "var(--bg-surface-2)",
              }}
            >
              <div>
                <h2 className="tb-section-title">JavaScript SDK</h2>
                <p className="caption-mono">
                  {selectedProject ? selectedProject.name : "Proje seçin"}
                </p>
              </div>
              {selectedProject && (
                <button
                  type="button"
                  onClick={() => void handleCopy("js-sdk", jsSnippet)}
                  className="tb-btn h-7 px-2.5 text-[12px]"
                >
                  {copiedKey === "js-sdk" ? (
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
            <div className="p-4 space-y-2.5">
              {selectedProject ? (
                <>
                  <pre className="tb-inset m-0 whitespace-pre-wrap break-words p-3 font-mono text-[12px] leading-[19px]">
                    <code>{jsSnippet}</code>
                  </pre>
                  {!selectedSessionKey && (
                    <p className="caption-mono break-words">
                      Tam API Key yalnızca proje oluşturulurken bir kez gösterilir;{" "}
                      <code style={{ color: "var(--text-body)" }}>
                        {"<PROJE_API_KEY>"}
                      </code>{" "}
                      yerine anahtarınızı yazın.
                    </p>
                  )}
                  <p className="caption-mono break-words">
                    Sıfır dış bağımlılık · ESM (
                    <code style={{ color: "var(--text-body)" }}>
                      window.onerror
                    </code>{" "}
                    +{" "}
                    <code style={{ color: "var(--text-body)" }}>
                      unhandledrejection
                    </code>{" "}
                    otomatik bağlanır)
                  </p>
                </>
              ) : (
                <p className="caption-mono">Kurulum kodu için önce proje oluşturun.</p>
              )}
            </div>
          </section>
        </div>
      </div>
    </div>
  );
}
