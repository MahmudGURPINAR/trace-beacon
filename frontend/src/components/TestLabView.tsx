import { useEffect, useState } from "react";
import { ArrowUpRight, Play } from "lucide-react";
import { createClient, type TraceBeaconClient } from "@sdk";
import type { LabScenario, ProjectSummary } from "../types/api";
import {
  API_BASE_URL,
  createLabDemoSession,
  triggerLabScenario,
} from "../lib/api";
import { formatTime } from "../lib/format";

const DEMO_PROJECT_NAME = "Varsayılan Demo Projesi";

interface TestLabViewProps {
  projects: ProjectSummary[];
  sessionApiKeys: Record<string, string>;
  onOpenIssue: (issueId: string) => void;
  onDataMutated: () => void;
}

interface DeliveryLogEntry {
  id: string;
  sdk: "Python SDK" | "JS SDK";
  label: string;
  ok: boolean;
  summary: string;
  issueId: string | null;
  reopened: boolean;
  spikeTriggered: boolean;
  timestamp: string;
}

const PYTHON_SCENARIOS: ReadonlyArray<{
  id: LabScenario;
  title: string;
  description: string;
}> = [
  {
    id: "zero_division",
    title: "ZeroDivisionError fırlat",
    description:
      "Gerçek sıfıra bölme hatası üretir ve Python SDK üzerinden canlı gönderir.",
  },
  {
    id: "key_error",
    title: "KeyError fırlat",
    description:
      "Eksik oturum anahtarı hatası oluşturup dosya/fonksiyon bazlı gruplar.",
  },
  {
    id: "sensitive_payload",
    title: "Hassas verili istek hatası gönder",
    description:
      "E-posta, şifre, Bearer token ve kredi kartı alanlarının [MASKED] edildiğini kanıtlar.",
  },
  {
    id: "regression",
    title: "Çözülen hatayı tekrar tetikle (Regression)",
    description:
      "Çözüldü durumundaki hatayı tekrar göndererek Yeniden Açıldı geçişini tetikler.",
  },
  {
    id: "spike_storm",
    title: "10'lu hata fırtınası başlat (Spike Alert)",
    description:
      "Arka arkaya 10 gerçek ConnectionError gönderip Sıçrama Uyarısı oluşturur.",
  },
];

function triggerBrowserCheckoutTypeError(): never {
  const checkoutPayload: { customer: { id: string } | null } = {
    customer: null,
  };
  return checkoutPayload.customer!.id as never;
}

function triggerBrowserUnhandledRejection(error: Error): void {
  void Promise.reject(error);
}

export function TestLabView({
  projects,
  sessionApiKeys,
  onOpenIssue,
  onDataMutated,
}: TestLabViewProps) {
  const [targetProjectId, setTargetProjectId] = useState<string>("");
  const [manualApiKey, setManualApiKey] = useState<string>("");
  const [runningKey, setRunningKey] = useState<string | null>(null);
  const [logs, setLogs] = useState<DeliveryLogEntry[]>([]);
  const [logSeq, setLogSeq] = useState(0);

  useEffect(() => {
    if (projects.length === 0) {
      setTargetProjectId("");
      return;
    }
    if (!projects.some((p) => p.id === targetProjectId)) {
      const demo = projects.find((p) => p.name === DEMO_PROJECT_NAME);
      setTargetProjectId((demo ?? projects[0]).id);
    }
  }, [projects, targetProjectId]);

  useEffect(() => {
    setManualApiKey("");
  }, [targetProjectId]);

  const targetProject =
    projects.find((p) => p.id === targetProjectId) ?? null;
  const isDemoProject = targetProject?.name === DEMO_PROJECT_NAME;
  const sessionKeyForTarget = targetProject
    ? sessionApiKeys[targetProject.id] ?? ""
    : "";
  const effectiveCustomApiKey = sessionKeyForTarget || manualApiKey.trim();
  const canRunJsSdk = Boolean(
    targetProject && (isDemoProject || effectiveCustomApiKey)
  );

  function appendLog(entry: Omit<DeliveryLogEntry, "id" | "timestamp">) {
    const nextSeq = logSeq + 1;
    setLogSeq(nextSeq);
    setLogs((prev) => [
      {
        ...entry,
        id: `log-${Date.now()}-${nextSeq}`,
        timestamp: new Date().toISOString(),
      },
      ...prev.slice(0, 19),
    ]);
  }

  async function handlePythonScenario(scenario: LabScenario, label: string) {
    if (!targetProject) return;
    setRunningKey(`py-${scenario}`);
    try {
      const res = await triggerLabScenario(targetProject.id, scenario);
      appendLog({
        sdk: "Python SDK",
        label,
        ok: res.delivered_count > 0,
        summary: `Teslim: ${res.delivered_count}/${res.sent_count} · ${res.detail}`,
        issueId: res.issue_id,
        reopened: res.reopened,
        spikeTriggered: res.spike_triggered,
      });
      onDataMutated();
    } catch (err: unknown) {
      appendLog({
        sdk: "Python SDK",
        label,
        ok: false,
        summary: err instanceof Error ? err.message : "Tetikleme başarısız oldu.",
        issueId: null,
        reopened: false,
        spikeTriggered: false,
      });
    } finally {
      setRunningKey(null);
    }
  }

  async function resolveJsApiKey(): Promise<string> {
    if (isDemoProject) {
      const session = await createLabDemoSession();
      return session.ingest_key;
    }
    return effectiveCustomApiKey;
  }

  async function handleJsTypeError() {
    if (!targetProject || !canRunJsSdk) return;
    const label = "Gerçek tarayıcı TypeError";
    setRunningKey("js-typeerror");
    let client: TraceBeaconClient | null = null;

    try {
      const apiKey = await resolveJsApiKey();
      client = createClient({
        endpoint: API_BASE_URL,
        apiKey,
        environment: "browser-lab",
        timeoutMs: 3000,
      });

      try {
        triggerBrowserCheckoutTypeError();
      } catch (err: unknown) {
        await client.captureException(err, {
          extra: {
            scenario: "browser_type_error",
            source: "test-lab",
            user_email: "tarayici.test@example.com",
          },
          requestContext: {
            method: "POST",
            url: window.location.href,
            headers: {
              "X-Client-Source": "trace-beacon-browser-lab",
            },
          },
        });
      }

      await client.flush(3000);
      const stats = client.getStats();
      const ack = stats.lastResponse;

      appendLog({
        sdk: "JS SDK",
        label,
        ok: stats.delivered > 0,
        summary:
          stats.delivered > 0
            ? `HTTP ${stats.lastStatus ?? 201} · Tarayıcı TypeError canlı iletildi.`
            : `Gönderim başarısız (HTTP ${stats.lastStatus ?? "ağ hatası"}).`,
        issueId: ack?.issue_id ?? null,
        reopened: Boolean(ack?.reopened),
        spikeTriggered: Boolean(ack?.spike_triggered),
      });
      if (stats.delivered > 0) {
        onDataMutated();
      }
    } catch (err: unknown) {
      appendLog({
        sdk: "JS SDK",
        label,
        ok: false,
        summary:
          err instanceof Error ? err.message : "JS SDK oturumu başlatılamadı.",
        issueId: null,
        reopened: false,
        spikeTriggered: false,
      });
    } finally {
      client?.uninstall();
      setRunningKey(null);
    }
  }

  async function handleJsUnhandledRejection() {
    if (!targetProject || !canRunJsSdk) return;
    const label = "Yakalanmamış Promise reddi (unhandledrejection)";
    setRunningKey("js-rejection");

    const rejectionError = new Error(
      "Tarayıcı oturum yenileme Promise reddi (Test Laboratuvarı)"
    );

    const suppressConsoleNoise = (event: PromiseRejectionEvent) => {
      if (event.reason === rejectionError) {
        event.preventDefault();
      }
    };

    let client: TraceBeaconClient | null = null;
    let listenerAttached = false;

    try {
      const apiKey = await resolveJsApiKey();
      client = createClient({
        endpoint: API_BASE_URL,
        apiKey,
        environment: "browser-lab",
        timeoutMs: 3000,
        attachGlobalHandlers: true,
      });

      window.addEventListener("unhandledrejection", suppressConsoleNoise, {
        once: true,
      });
      listenerAttached = true;

      triggerBrowserUnhandledRejection(rejectionError);
      await new Promise((resolve) => window.setTimeout(resolve, 60));
      await client.flush(3000);

      const stats = client.getStats();
      const ack = stats.lastResponse;

      appendLog({
        sdk: "JS SDK",
        label,
        ok: stats.delivered > 0,
        summary:
          stats.delivered > 0
            ? `HTTP ${stats.lastStatus ?? 201} · unhandledrejection dinleyicisi olayı canlı iletti.`
            : `Gönderim başarısız (HTTP ${stats.lastStatus ?? "ağ hatası"}).`,
        issueId: ack?.issue_id ?? null,
        reopened: Boolean(ack?.reopened),
        spikeTriggered: Boolean(ack?.spike_triggered),
      });
      if (stats.delivered > 0) {
        onDataMutated();
      }
    } catch (err: unknown) {
      appendLog({
        sdk: "JS SDK",
        label,
        ok: false,
        summary:
          err instanceof Error ? err.message : "JS SDK oturumu başlatılamadı.",
        issueId: null,
        reopened: false,
        spikeTriggered: false,
      });
    } finally {
      if (listenerAttached) {
        window.removeEventListener("unhandledrejection", suppressConsoleNoise);
      }
      client?.uninstall();
      setRunningKey(null);
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="tb-page-title">Test laboratuvarı</h1>
          <p className="mt-1 text-[13px]" style={{ color: "var(--text-body)" }}>
            Tüm tetikleyiciler gerçek Python ve JavaScript SDK'ları üzerinden canlı{" "}
            <code className="font-mono text-[12px]">POST /api/v1/ingest</code>{" "}
            akışını çalıştırır.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <label htmlFor="lab-project-select" className="caption-mono">
            Hedef proje
          </label>
          <select
            id="lab-project-select"
            value={targetProjectId}
            onChange={(e) => setTargetProjectId(e.target.value)}
            className="tb-input min-w-[210px]"
            disabled={projects.length === 0}
          >
            {projects.length === 0 ? (
              <option value="">Proje bulunamadı</option>
            ) : (
              projects.map((project) => (
                <option key={project.id} value={project.id}>
                  {project.name}
                </option>
              ))
            )}
          </select>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        <div className="space-y-4 lg:col-span-7">
          <section className="tb-panel overflow-hidden">
            <div
              className="flex items-center justify-between border-b px-4 py-2.5"
              style={{
                borderColor: "var(--border-hairline)",
                backgroundColor: "var(--bg-surface-2)",
              }}
            >
              <h2 className="tb-section-title">Backend — Python SDK</h2>
              <span className="caption-mono">POST /api/v1/lab/trigger</span>
            </div>

            <div className="divide-y" style={{ borderColor: "var(--border-hairline)" }}>
              {PYTHON_SCENARIOS.map((item) => {
                const key = `py-${item.id}`;
                const isRunning = runningKey === key;
                return (
                  <div
                    key={item.id}
                    className="flex flex-wrap items-center justify-between gap-3 px-4 py-3.5"
                    style={{ borderColor: "var(--border-hairline)" }}
                  >
                    <div className="min-w-0 flex-1">
                      <div
                        className="text-[14px] font-medium"
                        style={{ color: "var(--text-ink)" }}
                      >
                        {item.title}
                      </div>
                      <p
                        className="mt-0.5 text-[13px]"
                        style={{ color: "var(--text-body)" }}
                      >
                        {item.description}
                      </p>
                    </div>
                    <button
                      type="button"
                      onClick={() => void handlePythonScenario(item.id, item.title)}
                      disabled={!targetProject || runningKey !== null}
                      className={
                        item.id === "spike_storm"
                          ? "tb-btn tb-btn-primary shrink-0"
                          : "tb-btn shrink-0"
                      }
                    >
                      <Play className="h-3 w-3" aria-hidden="true" />
                      {isRunning ? "Gönderiliyor..." : "Tetikle"}
                    </button>
                  </div>
                );
              })}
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
              <h2 className="tb-section-title">Frontend — JS SDK</h2>
              <span className="caption-mono">sdks/js/trace-beacon.js</span>
            </div>

            <div className="divide-y" style={{ borderColor: "var(--border-hairline)" }}>
              {targetProject && !isDemoProject && (
                <div
                  className="px-4 py-3 space-y-2"
                  style={{ borderColor: "var(--border-hairline)" }}
                >
                  {sessionKeyForTarget ? (
                    <p className="caption-mono">
                      Bu oturumda oluşturulan proje API Key'i otomatik kullanılıyor.
                    </p>
                  ) : (
                    <>
                      <label
                        htmlFor="lab-custom-api-key"
                        className="block caption-mono"
                      >
                        Proje API Key (yalnızca bu sekmede kullanılır, kaydedilmez)
                      </label>
                      <input
                        id="lab-custom-api-key"
                        type="password"
                        autoComplete="off"
                        value={manualApiKey}
                        onChange={(e) => setManualApiKey(e.target.value)}
                        placeholder="tb_live_..."
                        className="tb-input w-full"
                      />
                      {!effectiveCustomApiKey && (
                        <p
                          className="text-[12px]"
                          style={{ color: "var(--text-body)" }}
                        >
                          Özel projelerde JS SDK tetikleyicilerini çalıştırmak için proje oluştururken verilen API Key'i yapıştırın.
                        </p>
                      )}
                    </>
                  )}
                </div>
              )}

              <div
                className="flex flex-wrap items-center justify-between gap-3 px-4 py-3.5"
                style={{ borderColor: "var(--border-hairline)" }}
              >
                <div className="min-w-0 flex-1">
                  <div
                    className="text-[14px] font-medium"
                    style={{ color: "var(--text-ink)" }}
                  >
                    Gerçek tarayıcı TypeError tetikle
                  </div>
                  <p
                    className="mt-0.5 text-[13px]"
                    style={{ color: "var(--text-body)" }}
                  >
                    Adlandırılmış fonksiyonda gerçek TypeError fırlatır ve tarayıcıdan JS SDK ile canlı gönderir.
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => void handleJsTypeError()}
                  disabled={!canRunJsSdk || runningKey !== null}
                  className="tb-btn shrink-0"
                >
                  <Play className="h-3 w-3" aria-hidden="true" />
                  {runningKey === "js-typeerror" ? "Gönderiliyor..." : "Tetikle"}
                </button>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3.5">
                <div className="min-w-0 flex-1">
                  <div
                    className="text-[14px] font-medium"
                    style={{ color: "var(--text-ink)" }}
                  >
                    Yakalanmamış Promise reddi (unhandledrejection)
                  </div>
                  <p
                    className="mt-0.5 text-[13px]"
                    style={{ color: "var(--text-body)" }}
                  >
                    JS SDK global unhandledrejection dinleyicisini bağlar, gerçek reddedilen Promise'i yakalayıp iletir.
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => void handleJsUnhandledRejection()}
                  disabled={!canRunJsSdk || runningKey !== null}
                  className="tb-btn shrink-0"
                >
                  <Play className="h-3 w-3" aria-hidden="true" />
                  {runningKey === "js-rejection" ? "Gönderiliyor..." : "Tetikle"}
                </button>
              </div>
            </div>
          </section>
        </div>

        <section
          className="tb-panel overflow-hidden lg:col-span-5 flex flex-col"
          aria-label="Gönderim durum günlüğü"
        >
          <div
            className="flex items-center justify-between border-b px-4 py-2.5"
            style={{
              borderColor: "var(--border-hairline)",
              backgroundColor: "var(--bg-surface-2)",
            }}
          >
            <h2 className="tb-section-title">Gönderim günlüğü</h2>
            <span className="caption-mono tabular-nums">{logs.length} kayıt</span>
          </div>

          {logs.length === 0 ? (
            <div className="p-6 text-center text-[13px]" style={{ color: "var(--text-body)" }}>
              Soldaki senaryolardan birini tetiklediğinizde canlı HTTP teslimat sonucu ve hata bağlantısı burada görünür.
            </div>
          ) : (
            <div className="divide-y" style={{ borderColor: "var(--border-hairline)" }}>
              {logs.map((entry) => (
                <div
                  key={entry.id}
                  className="p-4 space-y-2"
                  style={{
                    borderColor: "var(--border-hairline)",
                    borderLeft: `3px solid ${entry.ok ? "var(--sem-live)" : "var(--sem-error)"}`,
                  }}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="inline-flex items-center gap-1.5 caption-mono">
                      <span
                        className="inline-block h-1.5 w-1.5 rounded-full"
                        style={{
                          backgroundColor: entry.ok
                            ? "var(--sem-live)"
                            : "var(--sem-error)",
                        }}
                      />
                      <span style={{ color: "var(--text-ink)" }}>
                        {entry.sdk}
                      </span>
                    </span>
                    <span className="caption-mono tabular-nums">
                      {formatTime(entry.timestamp)}
                    </span>
                  </div>

                  <div
                    className="text-[13px] font-medium"
                    style={{ color: "var(--text-ink)" }}
                  >
                    {entry.label}
                  </div>

                  <p className="text-[12px]" style={{ color: "var(--text-body)" }}>
                    {entry.summary}
                  </p>

                  {(entry.reopened || entry.spikeTriggered || entry.issueId) && (
                    <div className="flex flex-wrap items-center gap-2 pt-0.5">
                      {entry.reopened && (
                        <span
                          className="rounded-[4px] border px-1.5 py-0.5 caption-mono"
                          style={{
                            backgroundColor: "var(--sem-warning-soft)",
                            borderColor: "var(--sem-warning-border)",
                            color: "var(--sem-warning-text)",
                          }}
                        >
                          Yeniden Açıldı
                        </span>
                      )}
                      {entry.spikeTriggered && (
                        <span
                          className="rounded-[4px] border px-1.5 py-0.5 caption-mono"
                          style={{
                            backgroundColor: "var(--sem-error-soft)",
                            borderColor: "var(--sem-error-border)",
                            color: "var(--sem-error-text)",
                          }}
                        >
                          Sıçrama Uyarısı
                        </span>
                      )}
                      {entry.issueId && (
                        <button
                          type="button"
                          onClick={() => onOpenIssue(entry.issueId!)}
                          className="inline-flex items-center gap-1 caption-mono cursor-pointer hover:underline"
                          style={{ color: "var(--accent-text)" }}
                        >
                          Hata Detayına Git
                          <ArrowUpRight className="h-3 w-3" aria-hidden="true" />
                        </button>
                      )}
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
