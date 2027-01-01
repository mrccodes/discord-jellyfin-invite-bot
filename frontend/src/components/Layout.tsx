import { useEffect, useState } from "react";
import { NavLink, Outlet } from "react-router-dom";

import { api } from "../api/client";
import type { SystemStatus } from "../api/types";
import { useSession } from "../state/SessionContext";

const NAV_ITEMS = [
  { to: "/setup", label: "Setup", icon: "🚀", end: false },
  { to: "/", label: "Dashboard", icon: "📊", end: true },
  { to: "/discord", label: "Discord", icon: "🎮", end: false },
  { to: "/media", label: "Media Stack", icon: "🎬", end: false },
  { to: "/lifecycle", label: "Onboarding & Lifecycle", icon: "♻️", end: false },
  { to: "/webhooks", label: "Webhooks", icon: "🔗", end: false },
  { to: "/security", label: "Security", icon: "🔐", end: false },
  { to: "/docs", label: "Documentation", icon: "📚", end: false },
  { to: "/translate", label: "Translate", icon: "🌐", end: true },
  { to: "/advanced", label: "Advanced", icon: "⚙️", end: false },
];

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

export function Layout() {
  const { session, error, refresh, logout } = useSession();
  const [status, setStatus] = useState<SystemStatus | null>(null);
  const [sidebarOpen, setSidebarOpen] = useState(false);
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

  const setupComplete = Boolean(session?.setup_complete ?? status?.setup_complete);
  const port = status?.web_ui_port ?? 8701;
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
        <div className="sidebar-brand">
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
        </div>
        <nav className="sidebar-nav">
          {NAV_ITEMS.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              className={({ isActive }) => `nav-link ${isActive ? "nav-link-active" : ""}`}
              onClick={() => setSidebarOpen(false)}
            >
              <span aria-hidden="true">{item.icon}</span>
              <span>{item.label}</span>
            </NavLink>
          ))}
        </nav>
        <div className="sidebar-footer">
          <span className="port-hint">Default port 8701</span>
          {session?.authenticated && (
            <button type="button" className="btn btn-ghost btn-small" onClick={() => void logout()}>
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
            ☰
          </button>
          <div className="topbar-badges">
            <span className={`badge ${setupComplete ? "badge-success" : "badge-warn"}`}>
              {setupComplete ? "Setup complete" : "Setup needed"}
            </span>
            <span className={`badge ${botRunning ? "badge-success" : "badge-muted"}`}>
              <span className={`status-dot ${botRunning ? "status-dot-on" : ""}`} aria-hidden="true" />
              {botLabel}
            </span>
            <span className="badge badge-muted mono">
              {port === 8701 ? "Port 8701" : `Port ${port} (default 8701)`}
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
              {theme === "dark" ? "☀️ Light" : "🌙 Dark"}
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
