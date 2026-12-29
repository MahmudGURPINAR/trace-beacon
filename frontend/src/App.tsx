import { useCallback, useEffect, useRef, useState } from "react";
import type {
  ProjectCreateResponse,
  ProjectSummary,
  SpikeAlertItem,
} from "./types/api";
import {
  acknowledgeAlert,
  fetchAlerts,
  fetchProjects,
  getStreamUrl,
} from "./lib/api";
import {
  TopBar,
  type AppTab,
  type SseConnectionState,
  type ThemeMode,
} from "./components/TopBar";
import { IssueFeedView } from "./components/IssueFeedView";
import { IssueDetailView } from "./components/IssueDetailView";
import { ProjectsSdkView } from "./components/ProjectsSdkView";
import { TestLabView } from "./components/TestLabView";

const THEME_STORAGE_KEY = "trace-beacon-theme";
const SSE_EVENT_TYPES = [
  "event_ingested",
  "issue_updated",
  "spike_alert",
  "alert_acknowledged",
  "project_cleared",
  "project_deleted",
] as const;

function readInitialTheme(): ThemeMode {
  try {
    const saved = localStorage.getItem(THEME_STORAGE_KEY);
    return saved === "light" ? "light" : "dark";
  } catch {
    return "dark";
  }
}

export function App() {
  const [theme, setTheme] = useState<ThemeMode>(readInitialTheme);
  const [activeTab, setActiveTab] = useState<AppTab>("feed");
  const [selectedIssueId, setSelectedIssueId] = useState<string | null>(null);
  const [selectedProjectId, setSelectedProjectId] = useState<string>("");

  const [projects, setProjects] = useState<ProjectSummary[]>([]);
  const [sessionApiKeys, setSessionApiKeys] = useState<Record<string, string>>(
    {}
  );
  const [alerts, setAlerts] = useState<SpikeAlertItem[]>([]);
  const [sseState, setSseState] = useState<SseConnectionState>("connecting");
  const [refreshTick, setRefreshTick] = useState(0);

  const debounceRef = useRef<number | null>(null);
  const wasDisconnectedRef = useRef(false);
  const lastLoadFailedRef = useRef(false);

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    try {
      localStorage.setItem(THEME_STORAGE_KEY, theme);
    } catch {
      // Ignore restricted storage.
    }
  }, [theme]);

  const loadSharedData = useCallback(async () => {
    try {
      const [projectList, alertList] = await Promise.all([
        fetchProjects(),
        fetchAlerts(undefined, true),
      ]);
      lastLoadFailedRef.current = false;
      setProjects(projectList);
      setAlerts(alertList.items);
      setSelectedProjectId((current) =>
        current && !projectList.some((p) => p.id === current) ? "" : current
      );
      setSessionApiKeys((prev) => {
        const ids = new Set(projectList.map((p) => p.id));
        const entries = Object.entries(prev).filter(([id]) => ids.has(id));
        return entries.length === Object.keys(prev).length
          ? prev
          : Object.fromEntries(entries);
      });
    } catch {
      lastLoadFailedRef.current = true;
    }
  }, []);

  const scheduleRefresh = useCallback(() => {
    if (debounceRef.current !== null) {
      window.clearTimeout(debounceRef.current);
    }
    debounceRef.current = window.setTimeout(() => {
      debounceRef.current = null;
      void loadSharedData();
      setRefreshTick((n) => n + 1);
    }, 120);
  }, [loadSharedData]);

  useEffect(() => {
    void loadSharedData();
  }, [loadSharedData]);

  useEffect(() => {
    if (typeof EventSource === "undefined") return;

    const source = new EventSource(getStreamUrl());

    const handleConnected = () => {
      setSseState("connected");
      if (wasDisconnectedRef.current || lastLoadFailedRef.current) {
        wasDisconnectedRef.current = false;
        scheduleRefresh();
      }
    };

    const handleStreamMutation = () => {
      scheduleRefresh();
    };

    source.onopen = handleConnected;
    source.addEventListener("connected", handleConnected);
    for (const eventType of SSE_EVENT_TYPES) {
      source.addEventListener(eventType, handleStreamMutation);
    }

    source.onerror = () => {
      wasDisconnectedRef.current = true;
      setSseState("connecting");
    };

    return () => {
      source.removeEventListener("connected", handleConnected);
      for (const eventType of SSE_EVENT_TYPES) {
        source.removeEventListener(eventType, handleStreamMutation);
      }
      source.close();
      if (debounceRef.current !== null) {
        window.clearTimeout(debounceRef.current);
        debounceRef.current = null;
      }
    };
  }, [scheduleRefresh]);

  function handleSelectTab(tab: AppTab) {
    setSelectedIssueId(null);
    setActiveTab(tab);
  }

  function handleOpenIssue(issueId: string) {
    setSelectedIssueId(issueId);
    setActiveTab("feed");
  }

  async function handleAcknowledgeAlert(alertId: string) {
    await acknowledgeAlert(alertId);
    setAlerts((prev) => prev.filter((item) => item.id !== alertId));
    setRefreshTick((n) => n + 1);
  }

  function handleProjectCreated(created: ProjectCreateResponse) {
    setSessionApiKeys((prev) => ({
      ...prev,
      [created.id]: created.api_key,
    }));
  }

  function handleProjectDeleted(projectId: string) {
    setSessionApiKeys((prev) => {
      if (!(projectId in prev)) return prev;
      const next = { ...prev };
      delete next[projectId];
      return next;
    });
  }

  async function handleProjectsChanged() {
    await loadSharedData();
    setRefreshTick((n) => n + 1);
  }

  return (
    <div
      className="min-h-screen flex flex-col"
      style={{ backgroundColor: "var(--bg-canvas)", color: "var(--text-ink)" }}
    >
      <TopBar
        activeTab={activeTab}
        onSelectTab={handleSelectTab}
        theme={theme}
        onToggleTheme={() =>
          setTheme((prev) => (prev === "dark" ? "light" : "dark"))
        }
        sseState={sseState}
      />

      <main className="mx-auto w-full max-w-[1280px] flex-1 px-4 py-6 sm:px-6">
        {selectedIssueId ? (
          <IssueDetailView
            issueId={selectedIssueId}
            projects={projects}
            refreshTick={refreshTick}
            onBack={() => setSelectedIssueId(null)}
            onIssueUpdated={scheduleRefresh}
          />
        ) : activeTab === "feed" ? (
          <IssueFeedView
            projects={projects}
            alerts={alerts}
            refreshTick={refreshTick}
            selectedProjectId={selectedProjectId}
            onSelectProjectId={setSelectedProjectId}
            onOpenIssue={handleOpenIssue}
            onAcknowledgeAlert={handleAcknowledgeAlert}
            onNavigateLab={() => handleSelectTab("lab")}
          />
        ) : activeTab === "projects" ? (
          <ProjectsSdkView
            projects={projects}
            sessionApiKeys={sessionApiKeys}
            onProjectCreated={handleProjectCreated}
            onProjectDeleted={handleProjectDeleted}
            onProjectsChanged={handleProjectsChanged}
          />
        ) : (
          <TestLabView
            projects={projects}
            sessionApiKeys={sessionApiKeys}
            onOpenIssue={handleOpenIssue}
            onDataMutated={scheduleRefresh}
          />
        )}
      </main>
    </div>
  );
}
