import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";

import { api } from "../api/client";
import type { SystemStatus } from "../api/types";
import { SettingsGroup } from "../components/SettingsGroup";
import { useSettingsData } from "../hooks/useSettingsData";
import { envSeededFrom, groupEntries } from "../utils/settings";

export default function LifecyclePage() {
  const { t } = useTranslation("settings");
  const { data, loading, error, reload } = useSettingsData();
  const [status, setStatus] = useState<SystemStatus | null>(null);
  const entries = [
    ...groupEntries(data, "onboarding"),
    ...groupEntries(data, "roles"),
    ...groupEntries(data, "lifecycle"),
  ];
  const envSeeded = envSeededFrom(data);

  useEffect(() => {
    let cancelled = false;
    api
      .getSystemStatus()
      .then((next) => {
        if (!cancelled) setStatus(next);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, []);

  const counts = status?.counts || {};

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <p className="eyebrow">{t("pages.lifecycle.eyebrow")}</p>
          <h1>{t("pages.lifecycle.title")}</h1>
          <p className="muted">{t("pages.lifecycle.description")}</p>
        </div>
      </div>

      <div className="card info-card">
        <h2>{t("pages.lifecycle.blocklistTitle")}</h2>
        <div className="stat-grid">
          <div className="stat">
            <span className="stat-label">{t("pages.lifecycle.blocklistedUsers")}</span>
            <strong>{String(counts.blocklist ?? counts.blocklisted ?? 0)}</strong>
          </div>
          <div className="stat">
            <span className="stat-label">{t("pages.lifecycle.activeSuspensions")}</span>
            <strong>{String(counts.active_suspensions ?? counts.suspensions ?? 0)}</strong>
          </div>
          <div className="stat">
            <span className="stat-label">{t("pages.lifecycle.activeGuestPasses")}</span>
            <strong>{String(counts.active_guestpasses ?? counts.guestpasses ?? 0)}</strong>
          </div>
        </div>
        <p className="help-text">
          {t("pages.lifecycle.blocklistHelp.beforeCommand")} <code>/unblock</code>{" "}
          {t("pages.lifecycle.blocklistHelp.afterCommand")}{" "}
          <Link to="/advanced">{t("links.advanced")}</Link>.
        </p>
      </div>

      {loading && !data && (
        <div className="card loading-card">
          <div className="spinner" aria-hidden="true" />
          <span>{t("pages.lifecycle.loading")}</span>
        </div>
      )}
      {error && (
        <div className="banner banner-error" role="alert">
          <span>{error}</span>
          <button type="button" className="btn btn-secondary btn-small" onClick={() => void reload()}>
            {t("actions.retry")}
          </button>
        </div>
      )}
      {entries.length > 0 && (
        <SettingsGroup entries={entries} envSeeded={envSeeded} onSaved={() => void reload()} />
      )}
      {data && entries.length === 0 && (
        <div className="card">
          <p className="muted">{t("pages.lifecycle.empty")}</p>
        </div>
      )}
    </div>
  );
}
