import { useCallback, useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";

import { api } from "../api/client";
import type { SetupState, SystemStatus } from "../api/types";
import { errorToMessage, formatDate, formatCount, humanizeKey } from "../utils/format";

const COUNT_KEYS = [
  "users",
  "mapped_users",
  "pending_invites",
  "active_invites",
  "invites",
  "active_suspensions",
  "suspensions",
  "active_guestpasses",
  "guestpasses",
  "blocklist",
  "blocklisted",
  "webhooks",
  "outbox_pending",
  "outbox_failed",
  "outbox_delivered",
  "outbox_sent",
];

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
  const priority = COUNT_KEYS;
  return Object.entries(counts).sort(([a], [b]) => {
    const ai = priority.indexOf(a);
    const bi = priority.indexOf(b);
    if (ai === -1 && bi === -1) return a.localeCompare(b);
    if (ai === -1) return 1;
    if (bi === -1) return -1;
    return ai - bi;
  });
}

function eventType(event: Record<string, unknown>): string | null {
  for (const key of ["type", "event_type", "event", "action", "kind"]) {
    const value = event[key];
    if (typeof value === "string" && value.trim()) return value;
  }
  return null;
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
  const { t } = useTranslation("dashboard");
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

  const countLabel = (key: string): string => {
    switch (key) {
      case "users":
        return t("counts.users");
      case "mapped_users":
        return t("counts.mappedUsers");
      case "pending_invites":
        return t("counts.pendingInvites");
      case "active_invites":
        return t("counts.activeInvites");
      case "invites":
        return t("counts.invites");
      case "active_suspensions":
      case "suspensions":
        return t("counts.activeSuspensions");
      case "active_guestpasses":
      case "guestpasses":
        return t("counts.activeGuestpasses");
      case "blocklist":
      case "blocklisted":
        return t("counts.blocklistedUsers");
      case "webhooks":
        return t("counts.webhooks");
      case "outbox_pending":
        return t("counts.outboxPending");
      case "outbox_failed":
        return t("counts.outboxFailed");
      case "outbox_delivered":
        return t("counts.outboxDelivered");
      case "outbox_sent":
        return t("counts.outboxSent");
      default:
        return humanizeKey(key);
    }
  };

  const encryption = status?.encryption;
  let encryptionText: string;
  if (!encryption) {
    encryptionText = t("encryption.unknown");
  } else if (typeof encryption === "boolean") {
    encryptionText = encryption ? t("encryption.enabled") : t("encryption.off");
  } else if (typeof encryption === "string") {
    encryptionText = encryption;
  } else if (encryption.enabled) {
    encryptionText = t("encryption.enabled");
  } else {
    encryptionText = encryption.key_configured
      ? t("encryption.keySetNotApplied")
      : t("encryption.off");
  }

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
      ? t("bot.needsIntents")
      : t("bot.failedWithState", { state: botState || "error" }));
  const port = status?.web_ui_port ?? 8701;

  return (
    <div className="page dashboard-page">
      <div className="page-header">
        <div>
          <p className="eyebrow">{t("header.eyebrow")}</p>
          <h1>{t("header.title")}</h1>
          <p className="muted">{t("header.description")}</p>
        </div>
        <div className="button-row">
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => void load()}
            disabled={loading}
          >
            {t("actions.refresh")}
          </button>
        </div>
      </div>

      {error && (
        <div className="banner banner-error" role="alert">
          <span>{error}</span>
          <button type="button" className="btn btn-secondary btn-small" onClick={() => void load()}>
            {t("actions.retry")}
          </button>
        </div>
      )}

      {botFailed && (
        <div className="banner banner-error" role="alert">
          <div>
            <strong>{t("bot.errorTitle")}</strong> {botErrorMessage}
            {restartError && <span> {restartError}</span>}
          </div>
          <div className="button-row">
            <Link className="btn btn-secondary btn-small" to="/setup" state={{ step: 2 }}>
              {t("actions.openDiscordSetup")}
            </Link>
            <button
              type="button"
              className="btn btn-primary btn-small"
              onClick={() => void restartBot()}
              disabled={restarting}
            >
              {restarting ? t("actions.restarting") : t("actions.restartBot")}
            </button>
          </div>
        </div>
      )}

      {loading && !status ? (
        <div className="card loading-card">
          <div className="spinner" aria-hidden="true" />
          <span>{t("loading")}</span>
        </div>
      ) : (
        <>
          <div className="grid grid-two">
            <section className="card info-card" aria-labelledby="dashboard-setup-heading">
              <div className="setting-header">
                <h2 id="dashboard-setup-heading">{t("setup.title")}</h2>
                <span className={`badge ${setupComplete ? "badge-success" : "badge-warn"}`}>
                  {setupComplete ? t("setup.badge.complete") : t("setup.badge.actionNeeded")}
                </span>
              </div>
              <div className="progress" aria-hidden="true">
                <div className="progress-bar" style={{ width: `${setupProgress}%` }} />
              </div>
              <p className="muted">
                {setupComplete
                  ? t("setup.description.complete")
                  : setup
                    ? t("setup.description.step", { step: setupStep })
                    : t("setup.description.incomplete")}
              </p>
              <div className="button-row">
                <Link
                  className={setupComplete ? "btn btn-ghost btn-small" : "btn btn-primary"}
                  to="/setup"
                >
                  {setupComplete ? t("actions.openSetupWizard") : t("actions.continueSetup")}
                </Link>
                <Link className="btn btn-secondary" to="/webhooks">
                  {t("actions.configureWebhooks")}
                </Link>
              </div>
            </section>

            <section className="card info-card" aria-labelledby="dashboard-bot-heading">
              <div className="setting-header">
                <h2 id="dashboard-bot-heading">{t("status.title")}</h2>
                <span className={`badge ${botRunning ? "badge-success" : "badge-muted"}`}>
                  <span
                    className={`status-dot ${botRunning ? "status-dot-on" : ""}`}
                    aria-hidden="true"
                  />
                  {botRunning ? t("bot.status.running") : t("bot.status.stopped")}
                </span>
              </div>
              <dl className="kv-list">
                <div>
                  <dt>{t("status.state")}</dt>
                  <dd>
                    {status?.bot_state ||
                      (botRunning ? t("bot.state.connected") : t("bot.state.offline"))}
                  </dd>
                </div>
                <div>
                  <dt>{t("status.version")}</dt>
                  <dd>{status?.version || "—"}</dd>
                </div>
                <div>
                  <dt>{t("status.webUiPort")}</dt>
                  <dd>{port}</dd>
                </div>
                <div>
                  <dt>{t("status.encryption")}</dt>
                  <dd>{encryptionText}</dd>
                </div>
              </dl>
            </section>
          </div>

          <section aria-labelledby="dashboard-counts-heading">
            <h2 id="dashboard-counts-heading">{t("counts.title")}</h2>
            {countEntries.length === 0 ? (
              <div className="card">
                <p className="muted">{t("counts.empty")}</p>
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
              <h2 id="dashboard-outbox-heading">{t("outbox.title")}</h2>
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
                  {t("actions.openWebhookDeliveries")}
                </Link>
              </div>
            </section>

            <section className="card info-card" aria-labelledby="dashboard-links-heading">
              <h2 id="dashboard-links-heading">{t("quickLinks.title")}</h2>
              <div className="quick-links">
                <Link to="/discord">{t("links.discord")}</Link>
                <Link to="/media">{t("links.media")}</Link>
                <Link to="/lifecycle">{t("links.lifecycle")}</Link>
                <Link to="/security">{t("links.security")}</Link>
                <Link to="/docs">{t("links.docs")}</Link>
                <Link to="/advanced">{t("links.advanced")}</Link>
              </div>
            </section>
          </div>

          <section className="card info-card" aria-labelledby="dashboard-events-heading">
            <h2 id="dashboard-events-heading">{t("events.title")}</h2>
            {events.length === 0 ? (
              <p className="muted">{t("events.empty")}</p>
            ) : (
              <ul className="event-list">
                {events.map((event, index) => {
                  const type = eventType(event) ?? t("events.fallbackType");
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
