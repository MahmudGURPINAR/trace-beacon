import { Moon, Sun } from "lucide-react";

export type AppTab = "feed" | "projects" | "lab";
export type ThemeMode = "dark" | "light";
export type SseConnectionState = "connected" | "connecting";

interface TopBarProps {
  activeTab: AppTab;
  onSelectTab: (tab: AppTab) => void;
  theme: ThemeMode;
  onToggleTheme: () => void;
  sseState: SseConnectionState;
}

const NAV_TABS: ReadonlyArray<{ id: AppTab; label: string }> = [
  { id: "feed", label: "Hata Akışı" },
  { id: "projects", label: "Projeler & SDK" },
  { id: "lab", label: "Test Laboratuvarı" },
];

export function TopBar({
  activeTab,
  onSelectTab,
  theme,
  onToggleTheme,
  sseState,
}: TopBarProps) {
  const isLive = sseState === "connected";

  return (
    <header
      className="sticky top-0 z-30 h-14 border-b"
      style={{
        backgroundColor: "var(--bg-canvas)",
        borderColor: "var(--border-hairline)",
      }}
    >
      <div className="mx-auto flex h-full max-w-[1280px] items-center justify-between gap-4 px-4 sm:px-6">
        <div className="flex items-center gap-3 min-w-0">
          <button
            type="button"
            onClick={() => onSelectTab("feed")}
            className="flex items-center gap-2 text-left cursor-pointer rounded-[6px] py-1 pr-1"
            style={{ color: "var(--text-ink)" }}
            aria-label="trace-beacon ana sayfa"
          >
            <svg
              width="20"
              height="20"
              viewBox="0 0 24 24"
              fill="none"
              aria-hidden="true"
            >
              <path
                d="M12 3.5L21 19.5H3L12 3.5Z"
                stroke="currentColor"
                strokeWidth="1.75"
                strokeLinejoin="round"
              />
              <circle cx="12" cy="14.5" r="1.75" fill="currentColor" />
            </svg>
            <span className="font-mono text-[14px] font-semibold tracking-[-0.02em]">
              trace-beacon
            </span>
          </button>

          <span
            role="status"
            aria-live="polite"
            className="hidden sm:inline-flex items-center gap-1.5 rounded-[6px] border px-2 py-0.5 caption-mono"
            style={{
              borderColor: "var(--border-hairline)",
              backgroundColor: "var(--bg-surface)",
              color: isLive ? "var(--text-body)" : "var(--text-caption)",
            }}
            title={
              isLive
                ? "SSE canlı akış bağlantısı aktif"
                : "SSE sunucusuna bağlanılıyor"
            }
          >
            <span
              className="inline-block h-1.5 w-1.5 rounded-full"
              style={{
                backgroundColor: isLive
                  ? "var(--sem-live)"
                  : "var(--sem-warning)",
              }}
            />
            {isLive ? "Canlı" : "Bağlanıyor"}
          </span>
        </div>

        <nav
          aria-label="Ana gezinme"
          className="flex h-full items-stretch gap-1 overflow-x-auto"
        >
          {NAV_TABS.map((tab) => {
            const isActive = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => onSelectTab(tab.id)}
                aria-current={isActive ? "page" : undefined}
                className="tb-nav-tab relative flex items-center px-3 text-[13px] font-medium whitespace-nowrap cursor-pointer transition-colors duration-150"
              >
                {tab.label}
                {isActive && (
                  <span
                    className="absolute inset-x-2 bottom-0 h-[2px]"
                    style={{ backgroundColor: "var(--text-ink)" }}
                  />
                )}
              </button>
            );
          })}
        </nav>

        <div className="flex items-center gap-2 shrink-0">
          <button
            type="button"
            onClick={onToggleTheme}
            className="tb-btn"
            aria-label={
              theme === "dark" ? "Açık temaya geç" : "Koyu temaya geç"
            }
            title={theme === "dark" ? "Açık temaya geç" : "Koyu temaya geç"}
          >
            {theme === "dark" ? (
              <Sun className="h-3.5 w-3.5" aria-hidden="true" />
            ) : (
              <Moon className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            <span className="hidden sm:inline">
              {theme === "dark" ? "Açık" : "Koyu"}
            </span>
          </button>
        </div>
      </div>
    </header>
  );
}
