import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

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
  const { t } = useTranslation("advanced");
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
      pushToast(t("toast.exported"), "success");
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
      pushToast(t("toast.exportCopied"), "success");
    } catch {
      pushToast(t("toast.clipboardUnavailable"), "warning");
    }
  };

  const restartBot = async () => {
    setRestarting(true);
    try {
      await api.restartBot();
      pushToast(t("toast.botRestartRequested"), "success");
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
          <p className="eyebrow">{t("header.eyebrow")}</p>
          <h1>{t("header.title")}</h1>
          <p className="muted">{t("header.description")}</p>
        </div>
      </div>

      <div className="grid grid-two">
        <section className="card info-card" aria-labelledby="env-import-heading">
          <h2 id="env-import-heading">{t("envImport.title")}</h2>
          {envSeeded.length > 0 ? (
            <>
              <p className="muted">
                {t("envImport.seededBeforeCode")} <code>.env</code>{" "}
                {t("envImport.seededAfterCode")}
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
            <p className="muted">{t("envImport.empty")}</p>
          )}
          <p className="help-text">
            {t("envImport.legacyCompatBeforeStatus")}{" "}
            <strong>
              {seeding.legacy_hide_compat
                ? t("envImport.legacyCompatEnabled")
                : t("envImport.legacyCompatNotNeeded")}
            </strong>
            {t("envImport.legacyCompatAfterStatus")}
          </p>
        </section>

        <section className="card info-card" aria-labelledby="bot-maintenance-heading">
          <h2 id="bot-maintenance-heading">{t("botMaintenance.title")}</h2>
          <p className="muted">{t("botMaintenance.description")}</p>
          <div className="button-row">
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => void restartBot()}
              disabled={restarting}
            >
              {restarting ? t("actions.restartingBot") : t("actions.restartBot")}
            </button>
          </div>
          <p className="help-text">
            {t("botMaintenance.helpBeforeCode")} <code>--check-config</code>
            {t("botMaintenance.helpAfterCode")}
          </p>
        </section>
      </div>

      <section className="card info-card" aria-labelledby="export-heading">
        <h2 id="export-heading">{t("export.title")}</h2>
        <p className="muted">{t("export.description")}</p>
        <label className="checkbox-row">
          <input
            type="checkbox"
            checked={includeSecrets}
            onChange={(event) => setIncludeSecrets(event.target.checked)}
          />
          <span>{t("export.includeSecrets")}</span>
        </label>
        <div className="button-row">
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => void runExport()}
            disabled={exporting}
          >
            {exporting ? t("actions.exporting") : t("actions.exportConfig")}
          </button>
          {exportPreview && (
            <>
              <button type="button" className="btn btn-secondary" onClick={downloadExport}>
                {t("actions.downloadJson")}
              </button>
              <button type="button" className="btn btn-secondary" onClick={() => void copyExport()}>
                {t("actions.copyJson")}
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
        <h2 id="legacy-settings-heading">{t("legacy.title")}</h2>
        <p className="muted">{t("legacy.description")}</p>
        {loading && !data && (
          <div className="card loading-card">
            <div className="spinner" aria-hidden="true" />
            <span>{t("legacy.loading")}</span>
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
              {t("actions.retry")}
            </button>
          </div>
        )}
        {entries.length > 0 ? (
          <SettingsGroup entries={entries} envSeeded={envSeeded} onSaved={() => void reload()} />
        ) : (
          data && (
            <div className="card">
              <p className="muted">{t("legacy.empty")}</p>
            </div>
          )
        )}
      </section>

      <section className="card info-card" aria-labelledby="logs-heading">
        <div className="setting-header">
          <h2 id="logs-heading">{t("logs.title")}</h2>
          <div className="button-row">
            {logsUpdatedAt && (
              <span className="muted small">
                {t("logs.updated", { date: formatDate(logsUpdatedAt) })}
              </span>
            )}
            <button
              type="button"
              className="btn btn-secondary btn-small"
              onClick={() => void loadLogs()}
              disabled={logsLoading}
            >
              {logsLoading ? t("actions.refreshing") : t("actions.refreshLogs")}
            </button>
          </div>
        </div>
        {logsError && (
          <div className="banner banner-error" role="alert">
            <span>{logsError}</span>
          </div>
        )}
        {logs.length === 0 && !logsLoading && !logsError ? (
          <p className="muted">{t("logs.empty")}</p>
        ) : (
          <pre className="code-block log-viewer" data-testid="log-viewer">
            {logs.join("\n")}
          </pre>
        )}
      </section>
    </div>
  );
}
