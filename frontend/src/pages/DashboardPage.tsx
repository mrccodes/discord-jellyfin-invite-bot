import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";

import { api } from "../api/client";
import type { SetupState, SystemStatus } from "../api/types";
import { errorToMessage, formatDate, formatCount, humanizeKey } from "../utils/format";

const COUNT_LABELS: Record<string, string> = {
  users: "Users",
  mapped_users: "Mapped users",
  pending_invites: "Pending invites",
  active_invites: "Active invites",
  invites: "Invites",
  active_suspensions: "Active suspensions",
  suspensions: "Active suspensions",
  active_guestpasses: "Active guestpasses",
  guestpasses: "Active guestpasses",
  blocklist: "Blocklisted users",
  blocklisted: "Blocklisted users",
  webhooks: "Webhooks",
  outbox_pending: "Outbox pending",
  outbox_failed: "Outbox failed",
  outbox_delivered: "Outbox delivered",
  outbox_sent: "Outbox sent",
};

function countLabel(key: string): string {
  return COUNT_LABELS[key] || humanizeKey(key);
}

function numericCount(
  source: Record<string, unknown> | undefined,
  key: string,
): number | null {
  if (!source) return null;
  const raw = source[key];
  if (typeof raw === "number" && Number.isFinite(raw)) return raw;
  if (typeof raw === "string" && raw.trim() !== "" && Number.isFinite(Number(raw))) {
    return Number(raw);
  }
  return null;
}

function outboxCount(
  status: SystemStatus | null,
  key: "outbox_pending" | "outbox_delivered" | "outbox_failed",
): number {
  const counts = status?.counts as Record<string, unknown> | undefined;
  const topLevel = status as unknown as Record<string, unknown> | null;
  return (
    numericCount(counts, key) ??
    numericCount(topLevel ?? undefined, key) ??
    0
  );
}

function orderedCountEntries(counts: Record<string, number>): Array<[string, number]> {
  const priority = Object.keys(COUNT_LABELS);
  return Object.entries(counts).sort(([a], [b]) => {
    const ai = priority.indexOf(a);
    const bi = priority.indexOf(b);
    if (ai === -1 && bi === -1) return a.localeCompare(b);
    if (ai === -1) return 1;
    if (bi === -1) return -1;
    return ai - bi;
  });
}

function encryptionLabel(status: SystemStatus | null): string {
  const encryption = status?.encryption;
  if (!encryption) return "Unknown";
  if (typeof encryption === "boolean") return encryption ? "Encryption enabled" : "Encryption off";
  if (typeof encryption === "string") return encryption;
  if (encryption.enabled) return "Encryption enabled";
  return encryption.key_configured ? "Encryption key set, not applied" : "Encryption off";
}

function eventType(event: Record<string, unknown>): string {
  for (const key of ["type", "event_type", "event", "action", "kind"]) {
    const value = event[key];
    if (typeof value === "string" && value.trim()) return value;
  }
  return "event";
}

function eventTimestamp(event: Record<string, unknown>): string | null {
  for (const key of ["created_at", "timestamp", "at", "time"]) {
    const value = event[key];
    if (typeof value === "string" && value.trim()) return value;
  }
  return null;
}

function eventSummary(event: Record<string, unknown>): string | null {
  for (const key of ["message", "summary", "description", "detail", "outcome"]) {
    const value = event[key];
    if (typeof value === "string" && value.trim()) return value;
  }
  return null;
}

export default function DashboardPage() {
  const [status, setStatus] = useState<SystemStatus | null>(null);
  const [setup, setSetup] = useState<SetupState | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [restarting, setRestarting] = useState(false);
  const [restartError, setRestartError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const next = await api.getSystemStatus();
      setStatus(next);
      setError(null);
    } catch (caught) {
      setError(errorToMessage(caught));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
    const interval = setInterval(() => void load(), 20_000);
    return () => clearInterval(interval);
  }, [load]);

  const restartBot = async () => {
    setRestarting(true);
    setRestartError(null);
    try {
      await api.restartBot();
      await load();
    } catch (caught) {
      setRestartError(errorToMessage(caught));
    } finally {
      setRestarting(false);
    }
  };

  useEffect(() => {
    let cancelled = false;
    api
      .getSetupState()
      .then((next) => {
        if (!cancelled) setSetup(next);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, []);

  const counts = status?.counts || {};
  const countEntries = useMemo(() => orderedCountEntries(counts), [counts]);
  const outboxEntries = useMemo<Array<[string, number]>>(
    () => [
      ["outbox_pending", outboxCount(status, "outbox_pending")],
      ["outbox_delivered", outboxCount(status, "outbox_delivered")],
      ["outbox_failed", outboxCount(status, "outbox_failed")],
    ],
    [status],
  );
  const events = Array.isArray(status?.last_events) ? status?.last_events || [] : [];
  const setupComplete = Boolean(status?.setup_complete);
  const setupStep = setup?.step ?? 1;
  const setupProgress = setupComplete
    ? 100
    : Math.max(0, Math.min(100, Math.round((setupStep / 8) * 100)));
  const botRunning = Boolean(status?.bot_running);
  const botState = status?.bot_state || "";
  const botError =
    typeof status?.bot_error === "string" && status.bot_error.trim()
      ? status.bot_error
      : null;
  const botFailed = Boolean(botError) || ["error", "needs_intents"].includes(botState);
  const botErrorMessage =
    botError ||
    (botState === "needs_intents"
      ? "Server Members Intent is required but not enabled in the Discord Developer Portal (Bot -> Privileged Gateway Intents -> Server Members Intent)."
      : `Discord bot failed to start (state: ${botState || "error"}).`);
  const port = status?.web_ui_port ?? 8701;

  return (
    <div className="page dashboard-page">
      <div className="page-header">
        <div>
          <p className="eyebrow">Dashboard</p>
          <h1>Overview</h1>
          <p className="muted">
            Setup status, bot health, inventory counts and recent audit events at a glance.
          </p>
        </div>
        <div className="button-row">
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => void load()}
            disabled={loading}
          >
            Refresh
          </button>
        </div>
      </div>

      {error && (
        <div className="banner banner-error" role="alert">
          <span>{error}</span>
          <button type="button" className="btn btn-secondary btn-small" onClick={() => void load()}>
            Retry
          </button>
        </div>
      )}

      {botFailed && (
        <div className="banner banner-error" role="alert">
          <div>
            <strong>Discord bot problem:</strong> {botErrorMessage}
            {restartError && <span> {restartError}</span>}
          </div>
          <div className="button-row">
            <Link className="btn btn-secondary btn-small" to="/setup" state={{ step: 2 }}>
              Open Discord setup
            </Link>
            <button
              type="button"
              className="btn btn-primary btn-small"
              onClick={() => void restartBot()}
              disabled={restarting}
            >
              {restarting ? "Restarting…" : "Restart bot"}
            </button>
          </div>
        </div>
      )}

      {loading && !status ? (
        <div className="card loading-card">
          <div className="spinner" aria-hidden="true" />
          <span>Loading system status…</span>
        </div>
      ) : (
        <>
          <div className="grid grid-two">
            <section className="card info-card" aria-labelledby="dashboard-setup-heading">
              <div className="setting-header">
                <h2 id="dashboard-setup-heading">Setup progress</h2>
                <span className={`badge ${setupComplete ? "badge-success" : "badge-warn"}`}>
                  {setupComplete ? "Complete" : "Action needed"}
                </span>
              </div>
              <div className="progress" aria-hidden="true">
                <div className="progress-bar" style={{ width: `${setupProgress}%` }} />
              </div>
              <p className="muted">
                {setupComplete
                  ? "usherr is configured and ready. Review services or add webhooks any time."
                  : setup
                    ? `Setup wizard is at step ${setupStep} of 8. Progress autosaves as you go.`
                    : "Finish the setup wizard to configure Discord and your media stack."}
              </p>
              <div className="button-row">
                <Link
                  className={setupComplete ? "btn btn-ghost btn-small" : "btn btn-primary"}
                  to="/setup"
                >
                  {setupComplete ? "Open setup wizard" : "Continue setup"}
                </Link>
                <Link className="btn btn-secondary" to="/webhooks">
                  Configure webhooks
                </Link>
              </div>
            </section>

            <section className="card info-card" aria-labelledby="dashboard-bot-heading">
              <div className="setting-header">
                <h2 id="dashboard-bot-heading">Bot status</h2>
                <span className={`badge ${botRunning ? "badge-success" : "badge-muted"}`}>
                  <span
                    className={`status-dot ${botRunning ? "status-dot-on" : ""}`}
                    aria-hidden="true"
                  />
                  {botRunning ? "Running" : "Stopped"}
                </span>
              </div>
              <dl className="kv-list">
                <div>
                  <dt>State</dt>
                  <dd>{status?.bot_state || (botRunning ? "connected" : "offline")}</dd>
                </div>
                <div>
                  <dt>Version</dt>
                  <dd>{status?.version || "—"}</dd>
                </div>
                <div>
                  <dt>Web UI port</dt>
                  <dd>{port}</dd>
                </div>
                <div>
                  <dt>Encryption</dt>
                  <dd>{encryptionLabel(status)}</dd>
                </div>
              </dl>
            </section>
          </div>

          <section aria-labelledby="dashboard-counts-heading">
            <h2 id="dashboard-counts-heading">Counts</h2>
            {countEntries.length === 0 ? (
              <div className="card">
                <p className="muted">No counts reported yet.</p>
              </div>
            ) : (
              <div className="stat-grid">
                {countEntries.map(([key, value]) => (
                  <div className="stat" key={key}>
                    <span className="stat-label">{countLabel(key)}</span>
                    <strong>{formatCount(value)}</strong>
                    <span className="stat-key mono">{key}</span>
                  </div>
                ))}
              </div>
            )}
          </section>

          <div className="grid grid-two">
            <section className="card info-card" aria-labelledby="dashboard-outbox-heading">
              <h2 id="dashboard-outbox-heading">Webhook outbox health</h2>
              <div className="stat-grid stat-grid-compact">
                {outboxEntries.map(([key, value]) => (
                  <div className="stat" key={key}>
                    <span className="stat-label">{countLabel(key)}</span>
                    <strong>{formatCount(value)}</strong>
                  </div>
                ))}
              </div>
              <div className="button-row">
                <Link className="btn btn-secondary btn-small" to="/webhooks">
                  Open webhook deliveries
                </Link>
              </div>
            </section>

            <section className="card info-card" aria-labelledby="dashboard-links-heading">
              <h2 id="dashboard-links-heading">Quick links</h2>
              <div className="quick-links">
                <Link to="/discord">Discord connection & roles</Link>
                <Link to="/media">Media stack services</Link>
                <Link to="/lifecycle">Onboarding & lifecycle</Link>
                <Link to="/security">Security & encryption</Link>
                <Link to="/docs">Documentation</Link>
                <Link to="/advanced">Logs & maintenance</Link>
              </div>
            </section>
          </div>

          <section className="card info-card" aria-labelledby="dashboard-events-heading">
            <h2 id="dashboard-events-heading">Recent audit events</h2>
            {events.length === 0 ? (
              <p className="muted">No recent events yet.</p>
            ) : (
              <ul className="event-list">
                {events.map((event, index) => {
                  const type = eventType(event);
                  const timestamp = eventTimestamp(event);
                  const summary = eventSummary(event);
                  return (
                    <li key={`${type}-${timestamp || index}`} className="event-row">
                      <span className="badge badge-muted mono">{type}</span>
                      <div className="event-body">
                        {summary && <span>{summary}</span>}
                        {timestamp && <span className="muted small">{formatDate(timestamp)}</span>}
                      </div>
                    </li>
                  );
                })}
              </ul>
            )}
          </section>
        </>
      )}
    </div>
  );
}
