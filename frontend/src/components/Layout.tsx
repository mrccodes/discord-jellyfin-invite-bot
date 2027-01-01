import { useEffect, useState } from "react";
import { BookOpen, Languages, LayoutDashboard, Rocket, Settings as SettingsIcon } from "lucide-react";
import { Link, NavLink, Outlet, useLocation } from "react-router-dom";

import { api } from "../api/client";
import type { Permission, SystemStatus } from "../api/types";
import { useSession } from "../state/SessionContext";
import { errorToMessage } from "../utils/format";
import { useToast } from "./ToastProvider";

interface NavItem {
  to: string;
  label: string;
  end?: boolean;
  requireAny?: Permission[];
}

const SETUP_NAV_ITEM: NavItem = {
  to: "/setup",
  label: "Setup",
  requireAny: ["setup:manage"],
};

const DASHBOARD_NAV_ITEM: NavItem = {
  to: "/",
  label: "Dashboard",
  end: true,
  requireAny: ["settings:read"],
};

const SETTINGS_NAV_ITEMS: NavItem[] = [
  { to: "/discord", label: "Discord", requireAny: ["settings:read"] },
  { to: "/media", label: "Media Stack", requireAny: ["settings:read"] },
  {
    to: "/lifecycle",
    label: "Onboarding & Lifecycle",
    requireAny: ["settings:read"],
  },
  {
    to: "/webhooks",
    label: "Webhooks",
    requireAny: ["webhooks:read", "webhooks:write"],
  },
  {
    to: "/security",
    label: "Security",
    requireAny: ["settings:read", "security:reveal", "security:manage"],
  },
  { to: "/users", label: "Users", requireAny: ["users:manage"] },
  { to: "/account", label: "My account" },
  { to: "/advanced", label: "Advanced", requireAny: ["settings:read"] },
];

const GITHUB_LINK = "https://github.com/mrccodes/usherr";

function GitHubIcon() {
  return (
    <svg
      className="nav-icon"
      width="18"
      height="18"
      viewBox="0 0 24 24"
      fill="currentColor"
      aria-hidden="true"
    >
      <path d="M12 .5C5.65.5.5 5.65.5 12c0 5.08 3.29 9.39 7.86 10.91.58.11.79-.25.79-.56 0-.28-.01-1.02-.02-2-3.2.7-3.88-1.54-3.88-1.54-.52-1.33-1.28-1.69-1.28-1.69-1.05-.72.08-.7.08-.7 1.16.08 1.77 1.19 1.77 1.19 1.03 1.77 2.7 1.26 3.36.96.1-.75.4-1.26.73-1.55-2.55-.29-5.23-1.28-5.23-5.68 0-1.25.45-2.28 1.18-3.08-.12-.29-.51-1.46.11-3.04 0 0 .96-.31 3.15 1.18a10.94 10.94 0 0 1 5.74 0c2.19-1.49 3.15-1.18 3.15-1.18.62 1.58.23 2.75.11 3.04.74.8 1.18 1.83 1.18 3.08 0 4.41-2.69 5.38-5.25 5.67.41.36.78 1.06.78 2.14 0 1.55-.01 2.79-.01 3.17 0 .31.21.68.8.56A11.51 11.51 0 0 0 23.5 12C23.5 5.65 18.35.5 12 .5Z" />
    </svg>
  );
}

function encryptionLabel(status: SystemStatus | null): string {
  if (!status?.encryption) return "Encryption unknown";
  if (typeof status.encryption === "boolean") {
    return status.encryption ? "Encryption on" : "Encryption off";
  }
  if (typeof status.encryption === "string") {
    return status.encryption;
  }
  if (status.encryption.enabled) return "Encryption enabled";
  return status.encryption.key_configured ? "Encryption key set" : "Encryption off";
}

function encryptionOn(status: SystemStatus | null): boolean {
  if (!status?.encryption) return false;
  if (typeof status.encryption === "boolean") return status.encryption;
  if (typeof status.encryption === "object") return Boolean(status.encryption.enabled);
  return status.encryption === "enabled";
}

function canSeeNav(item: NavItem, session: ReturnType<typeof useSession>["session"]): boolean {
  if (!item.requireAny || item.requireAny.length === 0) return true;
  const user = session?.user;
  if (!user) return false;
  if (user.is_admin) return true;
  return item.requireAny.some((permission) => user.permissions.includes(permission));
}

function isSettingsPath(pathname: string): boolean {
  return SETTINGS_NAV_ITEMS.some(
    (item) => pathname === item.to || pathname.startsWith(`${item.to}/`),
  );
}

export function Layout() {
  const { session, error, refresh } = useSession();
  const { pushToast } = useToast();
  const location = useLocation();
  const [status, setStatus] = useState<SystemStatus | null>(null);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(() => isSettingsPath(location.pathname));
  const [theme, setTheme] = useState<"light" | "dark">(() => {
    if (typeof window === "undefined") return "light";
    const stored = window.localStorage.getItem("usherr-theme");
    if (stored === "light" || stored === "dark") return stored;
    return window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches
      ? "dark"
      : "light";
  });

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    window.localStorage.setItem("usherr-theme", theme);
  }, [theme]);

  useEffect(() => {
    if (isSettingsPath(location.pathname)) {
      setSettingsOpen(true);
    }
  }, [location.pathname]);

  useEffect(() => {
    let cancelled = false;
    const loadStatus = async () => {
      try {
        const next = await api.getSystemStatus();
        if (!cancelled) setStatus(next);
      } catch {
        // Top bar status is best-effort; pages render their own errors.
      }
    };
    void loadStatus();
    const interval = setInterval(() => void loadStatus(), 20_000);
    return () => {
      cancelled = true;
      clearInterval(interval);
    };
  }, []);

  const signOut = async () => {
    try {
      await api.logout();
    } catch (caught) {
      pushToast(errorToMessage(caught), "error");
    }
    await refresh();
  };

  const setupComplete = Boolean(session?.setup_complete ?? status?.setup_complete);
  const setupVisible = !setupComplete && canSeeNav(SETUP_NAV_ITEM, session);
  const dashboardVisible = canSeeNav(DASHBOARD_NAV_ITEM, session);
  const visibleSettingsItems = SETTINGS_NAV_ITEMS.filter((item) =>
    canSeeNav(item, session),
  );
  const settingsVisible = visibleSettingsItems.length > 0;
  const botRunning = Boolean(status?.bot_running);
  const botLabel = botRunning
    ? "Bot running"
    : status?.bot_state
      ? `Bot: ${status.bot_state}`
      : "Bot offline";

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">
        Skip to content
      </a>
      <aside className={`sidebar ${sidebarOpen ? "sidebar-open" : ""}`} aria-label="Main navigation">
        <Link
          className="sidebar-brand"
          to="/"
          aria-label="usherr"
          onClick={() => setSidebarOpen(false)}
        >
          <img
            src="/usherr-icon-white.png"
            alt=""
            className="brand-mark brand-mark-light"
            aria-hidden="true"
          />
          <img
            src="/usherr-icon.png"
            alt=""
            className="brand-mark brand-mark-dark"
            aria-hidden="true"
          />
          <div>
            <strong>usherr</strong>
            <span className="brand-sub">Media access, in order.</span>
          </div>
        </Link>
        <nav className="sidebar-nav">
          {setupVisible && (
            <NavLink
              to={SETUP_NAV_ITEM.to}
              className={({ isActive }) => `nav-link ${isActive ? "nav-link-active" : ""}`}
              onClick={() => setSidebarOpen(false)}
            >
              <Rocket size={18} className="nav-icon" aria-hidden="true" />
              Setup
            </NavLink>
          )}
          {dashboardVisible && (
            <NavLink
              to={DASHBOARD_NAV_ITEM.to}
              end={DASHBOARD_NAV_ITEM.end}
              className={({ isActive }) => `nav-link ${isActive ? "nav-link-active" : ""}`}
              onClick={() => setSidebarOpen(false)}
            >
              <LayoutDashboard size={18} className="nav-icon" aria-hidden="true" />
              Dashboard
            </NavLink>
          )}
          {settingsVisible && (
            <div className="nav-group">
              <button
                type="button"
                className={`nav-link nav-group-toggle ${settingsOpen ? "nav-group-toggle-open" : ""}`}
                aria-expanded={settingsOpen}
                aria-controls="settings-subnav"
                onClick={() => setSettingsOpen((open) => !open)}
              >
                <span className="nav-label">
                  <SettingsIcon size={18} className="nav-icon" aria-hidden="true" />
                  Settings
                </span>
                <span className="nav-caret" aria-hidden="true" />
              </button>
              {settingsOpen && (
                <div className="nav-subgroup" id="settings-subnav">
                  <span className="nav-group-heading">Configuration</span>
                  {visibleSettingsItems.map((item) => (
                    <NavLink
                      key={item.to}
                      to={item.to}
                      end={item.end}
                      className={({ isActive }) =>
                        `nav-link nav-sublink ${isActive ? "nav-link-active" : ""}`
                      }
                      onClick={() => setSidebarOpen(false)}
                    >
                      {item.label}
                    </NavLink>
                  ))}
                </div>
              )}
            </div>
          )}
          <NavLink
            to="/docs"
            className={({ isActive }) => `nav-link ${isActive ? "nav-link-active" : ""}`}
            onClick={() => setSidebarOpen(false)}
          >
            <BookOpen size={18} className="nav-icon" aria-hidden="true" />
            Documentation
          </NavLink>
          <NavLink
            to="/translate"
            end
            className={({ isActive }) => `nav-link ${isActive ? "nav-link-active" : ""}`}
            onClick={() => setSidebarOpen(false)}
          >
            <Languages size={18} className="nav-icon" aria-hidden="true" />
            Translate
          </NavLink>
          <a
            className="nav-link nav-external"
            href={GITHUB_LINK}
            target="_blank"
            rel="noreferrer"
            onClick={() => setSidebarOpen(false)}
          >
            <GitHubIcon />
            GitHub
          </a>
        </nav>
        <div className="sidebar-footer">
          {session?.user && (
            <span className="user-hint">
              Signed in as <strong>{session.user.username}</strong>
            </span>
          )}
          {session?.authenticated && (
            <button
              type="button"
              className="btn btn-outline btn-small sidebar-signout"
              onClick={() => void signOut()}
            >
              Sign out
            </button>
          )}
        </div>
      </aside>

      <div className="main-area">
        <header className="topbar">
          <button
            type="button"
            className="hamburger"
            aria-label="Toggle navigation"
            onClick={() => setSidebarOpen((open) => !open)}
          >
            Menu
          </button>
          <div className="topbar-badges">
            <span className={`badge ${setupComplete ? "badge-success" : "badge-warn"}`}>
              {setupComplete ? "Setup complete" : "Setup needed"}
            </span>
            <span className={`badge ${botRunning ? "badge-success" : "badge-muted"}`}>
              <span className={`status-dot ${botRunning ? "status-dot-on" : ""}`} aria-hidden="true" />
              {botLabel}
            </span>
            <span className={`badge ${encryptionOn(status) ? "badge-success" : "badge-warn"}`}>
              {encryptionLabel(status)}
            </span>
          </div>
          <div className="topbar-actions">
            <button
              type="button"
              className="btn btn-ghost btn-small"
              onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
              aria-label="Toggle color theme"
            >
              {theme === "dark" ? "Light" : "Dark"}
            </button>
          </div>
        </header>

        {error && (
          <div className="banner banner-error" role="alert">
            <span>{error}</span>
            <button type="button" className="btn btn-secondary btn-small" onClick={() => void refresh()}>
              Retry
            </button>
          </div>
        )}

        <main id="main-content" className="content">
          <Outlet context={{ systemStatus: status }} />
        </main>
      </div>
    </div>
  );
}

export interface LayoutOutletContext {
  systemStatus: SystemStatus | null;
}
