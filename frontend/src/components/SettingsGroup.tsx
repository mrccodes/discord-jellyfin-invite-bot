import { useEffect, useMemo, useState } from "react";

import { api } from "../api/client";
import type { EncryptionStatus, SettingEntry } from "../api/types";
import { errorToMessage } from "../utils/format";
import {
  coerceFieldValue,
  importedEnvName,
  initialFieldValue,
  isBoolEntry,
  isImportedFromEnv,
  isListEntry,
  isNumberEntry,
  isSecretEntry,
  listToString,
  parseCommaList,
  secretMask,
  validateSettingValue,
} from "../utils/settings";
import { useToast } from "./ToastProvider";

interface SettingsGroupProps {
  entries: SettingEntry[];
  envSeeded?: string[];
  onSaved?: () => void;
}

export function EncryptionBadge({
  status,
}: {
  status?: EncryptionStatus | null;
}) {
  if (!status) return null;
  if (status.enabled) {
    return <span className="badge badge-success">Encryption enabled</span>;
  }
  return (
    <span className="badge badge-warn">
      {status.key_configured ? "Encryption key set · not applied" : "Encryption off"}
    </span>
  );
}

export function SettingsGroup({ entries, envSeeded = [], onSaved }: SettingsGroupProps) {
  const { pushToast } = useToast();
  const [values, setValues] = useState<Record<string, unknown>>({});
  const [dirty, setDirty] = useState<Set<string>>(new Set());
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [revealed, setRevealed] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState<Set<string>>(new Set());
  const [bulkSaving, setBulkSaving] = useState(false);

  const entriesSignature = useMemo(
    () =>
      JSON.stringify(
        entries.map((entry) => [
          entry.key,
          entry.value,
          entry.masked,
          entry.configured,
          entry.encrypted,
          entry.required,
          entry.readonly,
        ]),
      ),
    [entries],
  );

  useEffect(() => {
    const next: Record<string, unknown> = {};
    for (const entry of entries) {
      next[entry.key] = initialFieldValue(entry);
    }
    setValues(next);
    setDirty(new Set());
    setErrors({});
    setRevealed({});
    // Only reset local edits when the underlying server data actually changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [entriesSignature]);

  const setFieldValue = (entry: SettingEntry, raw: unknown) => {
    if (entry.readonly) return;
    setValues((current) => ({ ...current, [entry.key]: raw }));
    setDirty((current) => new Set(current).add(entry.key));
    const error = validateSettingValue(entry, raw, isSecretEntry(entry));
    setErrors((current) => {
      const next = { ...current };
      if (error) next[entry.key] = error;
      else delete next[entry.key];
      return next;
    });
  };

  const saveField = async (entry: SettingEntry) => {
    if (entry.readonly) return;
    const raw = values[entry.key];
    const error = validateSettingValue(entry, raw, isSecretEntry(entry));
    if (error) {
      setErrors((current) => ({ ...current, [entry.key]: error }));
      pushToast(error, "error");
      return;
    }
    setSaving((current) => new Set(current).add(entry.key));
    try {
      const value = coerceFieldValue(entry, raw);
      await api.updateSetting(entry.key, value);
      setDirty((current) => {
        const next = new Set(current);
        next.delete(entry.key);
        return next;
      });
      setErrors((current) => {
        const next = { ...current };
        delete next[entry.key];
        return next;
      });
      pushToast(`${entry.label} saved.`, "success");
      onSaved?.();
    } catch (caught) {
      pushToast(errorToMessage(caught), "error");
    } finally {
      setSaving((current) => {
        const next = new Set(current);
        next.delete(entry.key);
        return next;
      });
    }
  };

  const bulkSave = async () => {
    const changed = entries.filter((entry) => !entry.readonly && dirty.has(entry.key));
    if (changed.length === 0) return;
    const nextErrors: Record<string, string> = {};
    const payload: Record<string, unknown> = {};
    for (const entry of changed) {
      const raw = values[entry.key];
      const error = validateSettingValue(entry, raw, isSecretEntry(entry));
      if (error) nextErrors[entry.key] = error;
      payload[entry.key] = coerceFieldValue(entry, raw);
    }
    if (Object.keys(nextErrors).length > 0) {
      setErrors((current) => ({ ...current, ...nextErrors }));
      pushToast("Fix validation errors before saving.", "error");
      return;
    }
    setBulkSaving(true);
    try {
      await api.bulkUpdateSettings(payload);
      setDirty(new Set());
      pushToast("Settings saved.", "success");
      onSaved?.();
    } catch (caught) {
      pushToast(errorToMessage(caught), "error");
    } finally {
      setBulkSaving(false);
    }
  };

  const reveal = async (entry: SettingEntry) => {
    if (entry.readonly) return;
    if (revealed[entry.key] !== undefined) {
      setRevealed((current) => {
        const next = { ...current };
        delete next[entry.key];
        return next;
      });
      return;
    }
    try {
      const plain = await api.revealSetting(entry.key);
      setRevealed((current) => ({ ...current, [entry.key]: plain }));
    } catch (caught) {
      pushToast(errorToMessage(caught), "error");
    }
  };

  const imported = (entry: SettingEntry) => isImportedFromEnv(entry, envSeeded);
  const sourceLabel = (entry: SettingEntry) => {
    if (imported(entry)) return "Imported from environment";
    if (entry.source === "ui") return "Saved in UI";
    if (entry.source === "env") return "From environment";
    return "Default";
  };

  return (
    <div className="settings-group">
      {entries.map((entry) => {
        const secret = isSecretEntry(entry);
        const readonly = Boolean(entry.readonly);
        const isDirty = dirty.has(entry.key);
        const error = errors[entry.key];
        const value = values[entry.key];
        const envName = importedEnvName(entry);
        const id = `setting-${entry.key}`;
        const inputType = secret
          ? "password"
          : isNumberEntry(entry)
            ? "number"
            : "text";
        const listValues =
          isListEntry(entry) && typeof value === "string"
            ? parseCommaList(value, entry.type === "int_list" || entry.key.endsWith("_ids"))
            : [];
        return (
          <div className="card setting-card" key={entry.key} data-setting-key={entry.key}>
            <div className="setting-header">
              <label htmlFor={id} className="setting-label">
                {entry.label}
                {entry.required && <span className="required-mark" aria-label="required"> *</span>}
              </label>
              <div className="badge-row">
                <span className={`badge ${imported(entry) ? "badge-env" : "badge-muted"}`}>
                  {sourceLabel(entry)}
                </span>
                {envName && imported(entry) && (
                  <span className="badge badge-muted mono">{envName}</span>
                )}
                {readonly && <span className="badge badge-muted">Read-only</span>}
                {entry.encrypted && <span className="badge badge-success">Encrypted</span>}
                {secret && entry.configured && (
                  <span className="badge badge-muted">Configured</span>
                )}
              </div>
            </div>

            {isBoolEntry(entry) ? (
              <label className="switch-row">
                <input
                  id={id}
                  type="checkbox"
                  checked={Boolean(value)}
                  disabled={readonly}
                  onChange={(event) => setFieldValue(entry, event.target.checked)}
                />
                <span className="switch-track" aria-hidden="true" />
                <span>{Boolean(value) ? "Enabled" : "Disabled"}</span>
              </label>
            ) : (
              <div className="input-row">
                <input
                  id={id}
                  className="input"
                  type={inputType}
                  value={String(value ?? "")}
                  placeholder={
                    secret
                      ? secretMask(entry) || (entry.configured ? "••••••••" : "Not configured")
                      : listFieldPlaceholder(entry)
                  }
                  disabled={readonly}
                  onChange={(event) => setFieldValue(entry, event.target.value)}
                  autoComplete="off"
                />
                {secret && entry.configured && !readonly && (
                  <button
                    type="button"
                    className="btn btn-secondary"
                    onClick={() => void reveal(entry)}
                  >
                    {revealed[entry.key] !== undefined ? "Hide" : "Reveal"}
                  </button>
                )}
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={() => void saveField(entry)}
                  disabled={readonly || !isDirty || saving.has(entry.key)}
                >
                  {saving.has(entry.key) ? "Saving…" : "Save"}
                </button>
              </div>
            )}

            {isBoolEntry(entry) && (
              <div className="input-row setting-actions">
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={() => void saveField(entry)}
                  disabled={readonly || !isDirty || saving.has(entry.key)}
                >
                  {saving.has(entry.key) ? "Saving…" : "Save"}
                </button>
              </div>
            )}

            {secret && !readonly && revealed[entry.key] !== undefined && (
              <div className="secret-reveal" data-testid={`revealed-${entry.key}`}>
                <span className="muted">Revealed value (shown once here):</span>
                <code>{revealed[entry.key]}</code>
              </div>
            )}

            {listValues.length > 0 && (
              <div className="chips" aria-label={`Selected IDs for ${entry.label}`}>
                {listValues.map((item, index) => (
                  <span className="chip" key={`${entry.key}-${index}`}>
                    {String(item)}
                  </span>
                ))}
              </div>
            )}

            {entry.help && <p className="help-text">{entry.help}</p>}
            <p className="key-hint mono">{entry.key}</p>
            {error && (
              <p className="field-error" role="alert">
                {error}
              </p>
            )}
          </div>
        );
      })}
      <div className="group-actions">
        <button
          type="button"
          className="btn btn-primary"
          onClick={() => void bulkSave()}
          disabled={dirty.size === 0 || bulkSaving}
        >
          {bulkSaving ? "Saving changes…" : `Save all changes${dirty.size ? ` (${dirty.size})` : ""}`}
        </button>
      </div>
    </div>
  );
}

function listFieldPlaceholder(entry: SettingEntry): string {
  if (isListEntry(entry)) return "Comma-separated IDs, e.g. 111, 222";
  if (isSecretEntry(entry)) return "Not configured";
  return "";
}

export function legacyHideList(entries: SettingEntry[]): SettingEntry | undefined {
  return entries.find((entry) => entry.key === "legacy.hide_channels_after_onboarding");
}

export function listDisplay(entry: SettingEntry): string {
  return listToString(entry.value);
}
