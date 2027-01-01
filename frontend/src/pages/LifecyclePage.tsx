import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { api } from "../api/client";
import type { SystemStatus } from "../api/types";
import { SettingsGroup } from "../components/SettingsGroup";
import { useSettingsData } from "../hooks/useSettingsData";
import { envSeededFrom, groupEntries } from "../utils/settings";

export default function LifecyclePage() {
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
          <p className="eyebrow">Onboarding & lifecycle</p>
          <h1>Onboarding rules & lifecycle</h1>
          <p className="muted">
            Role swap, auto-invite, self-serve rules, watched roles, suspension/guestpass limits and
            kick behavior.
          </p>
        </div>
      </div>

      <div className="card info-card">
        <h2>Blocklist overview</h2>
        <div className="stat-grid">
          <div className="stat">
            <span className="stat-label">Blocklisted users</span>
            <strong>{String(counts.blocklist ?? counts.blocklisted ?? 0)}</strong>
          </div>
          <div className="stat">
            <span className="stat-label">Active suspensions</span>
            <strong>{String(counts.active_suspensions ?? counts.suspensions ?? 0)}</strong>
          </div>
          <div className="stat">
            <span className="stat-label">Active guest passes</span>
            <strong>{String(counts.active_guestpasses ?? counts.guestpasses ?? 0)}</strong>
          </div>
        </div>
        <p className="help-text">
          Individual blocklist entries can be reviewed on the Dashboard and removed with{" "}
          <code>/unblock</code> in Discord. New users are onboarded with a role swap instead of
          channel overwrites; legacy channel hiding stays available under{" "}
          <Link to="/advanced">Advanced</Link>.
        </p>
      </div>

      {loading && !data && (
        <div className="card loading-card">
          <div className="spinner" aria-hidden="true" />
          <span>Loading lifecycle settings…</span>
        </div>
      )}
      {error && (
        <div className="banner banner-error" role="alert">
          <span>{error}</span>
          <button type="button" className="btn btn-secondary btn-small" onClick={() => void reload()}>
            Retry
          </button>
        </div>
      )}
      {entries.length > 0 && (
        <SettingsGroup entries={entries} envSeeded={envSeeded} onSaved={() => void reload()} />
      )}
      {data && entries.length === 0 && (
        <div className="card">
          <p className="muted">No lifecycle settings are available yet.</p>
        </div>
      )}
    </div>
  );
}
