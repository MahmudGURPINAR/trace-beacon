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
            className="flex items-center gap-2.5 text-left cursor-pointer rounded-[6px] py-1 pr-1"
            style={{ color: "var(--text-ink)" }}
            aria-label="TRACE BEACON ana sayfa"
          >
            <span
              className="inline-flex h-[32px] w-[32px] shrink-0 items-center justify-center rounded-[6px]"
              style={{
                backgroundColor: "var(--accent)",
                color: "var(--accent-fg)",
              }}
            >
              <svg
                width="24"
                height="24"
                viewBox="0 0 24 24"
                fill="none"
                xmlns="http://www.w3.org/2000/svg"
                aria-hidden="true"
              >
                <path
                  d="M 21.36 10.35 A 9.5 9.5 0 1 1 13.65 2.64"
                  stroke="currentColor"
                  strokeWidth="1.8"
                  strokeLinecap="round"
                />
                <path
                  d="M 17.5 12 A 5.5 5.5 0 1 1 12 6.5"
                  stroke="currentColor"
                  strokeWidth="1.8"
                  strokeLinecap="round"
                  strokeOpacity="0.55"
                />
                <circle cx="12" cy="12" r="2.1" fill="currentColor" />
                <circle cx="18.7" cy="5.3" r="2.1" fill="currentColor" />
              </svg>
            </span>
            <span
              className="text-[20px] leading-none font-bold uppercase tracking-[0.04em]"
              style={{ fontFamily: "var(--font-display)" }}
            >
              TRACE BEACON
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
