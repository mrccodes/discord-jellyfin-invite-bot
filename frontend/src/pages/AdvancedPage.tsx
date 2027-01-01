import { useCallback, useEffect, useState } from "react";

import { api } from "../api/client";
import { SettingsGroup } from "../components/SettingsGroup";
import { useToast } from "../components/ToastProvider";
import { useSettingsData } from "../hooks/useSettingsData";
import { errorToMessage, formatDate } from "../utils/format";
import { envSeededFrom, groupEntries } from "../utils/settings";

function normalizeLogs(raw: unknown): string[] {
  if (typeof raw === "string") {
    return raw.split(/\r?\n/).filter((line) => line.length > 0);
  }
  if (Array.isArray(raw)) {
    return raw.map((item) =>
      typeof item === "string" ? item : JSON.stringify(item),
    );
  }
  if (raw && typeof raw === "object") {
    const record = raw as Record<string, unknown>;
    for (const key of ["lines", "logs", "entries", "items"]) {
      if (key in record) return normalizeLogs(record[key]);
    }
    if (typeof record.text === "string") return normalizeLogs(record.text);
  }
  return [];
}

export default function AdvancedPage() {
  const { data, loading, error, reload } = useSettingsData();
  const { pushToast } = useToast();
  const [logs, setLogs] = useState<string[]>([]);
  const [logsLoading, setLogsLoading] = useState(true);
  const [logsError, setLogsError] = useState<string | null>(null);
  const [logsUpdatedAt, setLogsUpdatedAt] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);
  const [exportPreview, setExportPreview] = useState<string | null>(null);
  const [includeSecrets, setIncludeSecrets] = useState(false);
  const [restarting, setRestarting] = useState(false);

  const entries = groupEntries(data, "legacy");
  const envSeeded = envSeededFrom(data);
  const seeding = data?.seeding_summary || {};

  const loadLogs = useCallback(async () => {
    setLogsLoading(true);
    try {
      const raw = await api.getLogs(100);
      setLogs(normalizeLogs(raw));
      setLogsUpdatedAt(new Date().toISOString());
      setLogsError(null);
    } catch (caught) {
      setLogsError(errorToMessage(caught));
    } finally {
      setLogsLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadLogs();
  }, [loadLogs]);

  const runExport = async () => {
    setExporting(true);
    setExportError(null);
    try {
      const exported = await api.exportSettings(includeSecrets);
      setExportPreview(JSON.stringify(exported, null, 2));
      pushToast("Configuration exported.", "success");
    } catch (caught) {
      const message = errorToMessage(caught);
      setExportError(message);
      pushToast(message, "error");
    } finally {
      setExporting(false);
    }
  };

  const downloadExport = () => {
    if (!exportPreview) return;
    const blob = new Blob([exportPreview], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = "usherr-config.json";
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    URL.revokeObjectURL(url);
  };

  const copyExport = async () => {
    if (!exportPreview) return;
    try {
      await navigator.clipboard.writeText(exportPreview);
      pushToast("Export copied to clipboard.", "success");
    } catch {
      pushToast("Clipboard is not available in this browser.", "warning");
    }
  };

  const restartBot = async () => {
    setRestarting(true);
    try {
      await api.restartBot();
      pushToast("Bot restart requested.", "success");
    } catch (caught) {
      pushToast(errorToMessage(caught), "error");
    } finally {
      setRestarting(false);
    }
  };

  return (
    <div className="page">
      <div className="page-header">
        <div>
          <p className="eyebrow">Advanced</p>
          <h1>Environment, export, logs & maintenance</h1>
          <p className="muted">
            Inspect imported environment settings, legacy migration options, configuration export,
            server logs and bot lifecycle.
          </p>
        </div>
      </div>

      <div className="grid grid-two">
        <section className="card info-card" aria-labelledby="env-import-heading">
          <h2 id="env-import-heading">Environment import status</h2>
          {envSeeded.length > 0 ? (
            <>
              <p className="muted">
                These legacy environment variables were seeded into the database on first start.
                They are safe to remove from <code>.env</code> once you have confirmed the values
                in the UI.
              </p>
              <div className="chips">
                {envSeeded.map((name) => (
                  <span className="chip mono" key={name}>
                    {name}
                  </span>
                ))}
              </div>
            </>
          ) : (
            <p className="muted">
              No legacy environment variables were imported. Everything is managed in the Web UI.
            </p>
          )}
          <p className="help-text">
            Legacy channel-hiding compatibility:{" "}
            <strong>{seeding.legacy_hide_compat ? "Enabled" : "Not needed"}</strong>. Role swap is
            the recommended channel-access model.
          </p>
        </section>

        <section className="card info-card" aria-labelledby="bot-maintenance-heading">
          <h2 id="bot-maintenance-heading">Bot maintenance</h2>
          <p className="muted">
            Restart the Discord bot in-process after changing gateway, channel or role settings.
            The Web UI stays available while the bot reconnects.
          </p>
          <div className="button-row">
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => void restartBot()}
              disabled={restarting}
            >
              {restarting ? "Restarting bot…" : "Restart Discord bot"}
            </button>
          </div>
          <p className="help-text">
            Configuration checks (equivalent to <code>--check-config</code>) run automatically on
            startup; results are shown in the dashboard and setup wizard.
          </p>
        </section>
      </div>

      <section className="card info-card" aria-labelledby="export-heading">
        <h2 id="export-heading">Configuration export</h2>
        <p className="muted">
          Download the effective settings as JSON. Secrets stay redacted unless you explicitly opt
          in — treat exports that include secrets as sensitive files.
        </p>
        <label className="checkbox-row">
          <input
            type="checkbox"
            checked={includeSecrets}
            onChange={(event) => setIncludeSecrets(event.target.checked)}
          />
          <span>Include secret values (not recommended)</span>
        </label>
        <div className="button-row">
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => void runExport()}
            disabled={exporting}
          >
            {exporting ? "Exporting…" : "Export config JSON"}
          </button>
          {exportPreview && (
            <>
              <button type="button" className="btn btn-secondary" onClick={downloadExport}>
                Download JSON
              </button>
              <button type="button" className="btn btn-secondary" onClick={() => void copyExport()}>
                Copy JSON
              </button>
            </>
          )}
        </div>
        {exportError && (
          <p className="field-error" role="alert">
            {exportError}
          </p>
        )}
        {exportPreview && (
          <pre className="code-block export-preview" data-testid="export-preview">
            {exportPreview}
          </pre>
        )}
      </section>

      <section aria-labelledby="legacy-settings-heading">
        <h2 id="legacy-settings-heading">Legacy settings</h2>
        <p className="muted">
          Options kept for installations upgraded from the original single-file bot. New installs
          can ignore this section.
        </p>
        {loading && !data && (
          <div className="card loading-card">
            <div className="spinner" aria-hidden="true" />
            <span>Loading legacy settings…</span>
          </div>
        )}
        {error && (
          <div className="banner banner-error" role="alert">
            <span>{error}</span>
            <button
              type="button"
              className="btn btn-secondary btn-small"
              onClick={() => void reload()}
            >
              Retry
            </button>
          </div>
        )}
        {entries.length > 0 ? (
          <SettingsGroup entries={entries} envSeeded={envSeeded} onSaved={() => void reload()} />
        ) : (
          data && (
            <div className="card">
              <p className="muted">No legacy settings are present.</p>
            </div>
          )
        )}
      </section>

      <section className="card info-card" aria-labelledby="logs-heading">
        <div className="setting-header">
          <h2 id="logs-heading">Server logs</h2>
          <div className="button-row">
            {logsUpdatedAt && (
              <span className="muted small">Updated {formatDate(logsUpdatedAt)}</span>
            )}
            <button
              type="button"
              className="btn btn-secondary btn-small"
              onClick={() => void loadLogs()}
              disabled={logsLoading}
            >
              {logsLoading ? "Refreshing…" : "Refresh logs"}
            </button>
          </div>
        </div>
        {logsError && (
          <div className="banner banner-error" role="alert">
            <span>{logsError}</span>
          </div>
        )}
        {logs.length === 0 && !logsLoading && !logsError ? (
          <p className="muted">No log lines returned.</p>
        ) : (
          <pre className="code-block log-viewer" data-testid="log-viewer">
            {logs.join("\n")}
          </pre>
        )}
      </section>
    </div>
  );
}
