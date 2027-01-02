import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";

import { api } from "../api/client";
import type { DeliveryRecord, WebhookRecord } from "../api/types";
import { useToast } from "../components/ToastProvider";
import { useJob } from "../hooks/useJob";
import {
  ALL_EVENTS,
  EVENT_CATALOG,
  eventGroupLabel,
  eventLabel,
  previewWebhookPayload,
  type WebhookEventGroup,
} from "../utils/events";
import { errorToMessage, formatDate } from "../utils/format";
import {
  formToPayload,
  normalizeDelivery,
  normalizeWebhook,
  validateWebhookForm,
  webhookToForm,
  type WebhookFormErrors,
  type WebhookFormState,
} from "../utils/webhooks";

function unwrapWebhookResponse(raw: unknown): WebhookRecord {
  if (raw && typeof raw === "object" && !Array.isArray(raw)) {
    const record = raw as Record<string, unknown>;
    if (record.webhook && typeof record.webhook === "object") {
      return normalizeWebhook(record.webhook);
    }
    if (record.data && typeof record.data === "object") {
      return normalizeWebhook(record.data);
    }
  }
  return normalizeWebhook(raw);
}

function deliveryTone(status?: string): string {
  const value = (status || "").toLowerCase();
  if (["delivered", "sent", "success", "succeeded", "ok", "completed"].includes(value)) {
    return "badge-success";
  }
  if (["failed", "dead", "error", "exhausted", "cancelled"].includes(value)) {
    return "badge-danger";
  }
  if (["pending", "retrying", "queued", "scheduled"].includes(value)) {
    return "badge-warn";
  }
  return "badge-muted";
}

function errorId(field: keyof WebhookFormErrors): string {
  return `webhook-${field}-error`;
}

export default function WebhooksPage() {
  const { t, i18n } = useTranslation("webhooks");
  const { pushToast } = useToast();
  const { pollJob } = useJob(900);
  const [webhooks, setWebhooks] = useState<WebhookRecord[]>([]);
  const [deliveries, setDeliveries] = useState<DeliveryRecord[]>([]);
  const [listLoading, setListLoading] = useState(true);
  const [listError, setListError] = useState<string | null>(null);
  const [deliveriesLoading, setDeliveriesLoading] = useState(true);
  const [deliveriesError, setDeliveriesError] = useState<string | null>(null);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [form, setForm] = useState<WebhookFormState>(() => webhookToForm(null));
  const [errors, setErrors] = useState<WebhookFormErrors>({});
  const [saving, setSaving] = useState(false);
  const [testingId, setTestingId] = useState<number | null>(null);
  const [testMessage, setTestMessage] = useState<string | null>(null);
  const [retryingId, setRetryingId] = useState<string | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null);
  const [showSecret, setShowSecret] = useState(false);

  const eventGroups = useMemo(() => {
    const groups: Array<{
      group: WebhookEventGroup;
      label: string;
      items: Array<{ name: string; label: string }>;
    }> = [];
    for (const event of EVENT_CATALOG) {
      const existing = groups.find((entry) => entry.group === event.group);
      const item = { name: event.name, label: eventLabel(event.name) };
      if (existing) {
        existing.items.push(item);
      } else {
        groups.push({
          group: event.group,
          label: eventGroupLabel(event.group),
          items: [item],
        });
      }
    }
    return groups;
  }, [i18n.language]);

  const loadWebhooks = useCallback(async () => {
    setListLoading(true);
    try {
      const items = await api.listWebhooks();
      setWebhooks(items.map((item) => normalizeWebhook(item)));
      setListError(null);
    } catch (caught) {
      setListError(errorToMessage(caught));
    } finally {
      setListLoading(false);
    }
  }, []);

  const loadDeliveries = useCallback(async () => {
    setDeliveriesLoading(true);
    try {
      const items = await api.getDeliveries();
      setDeliveries(items.map((item) => normalizeDelivery(item)));
      setDeliveriesError(null);
    } catch (caught) {
      setDeliveriesError(errorToMessage(caught));
    } finally {
      setDeliveriesLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadWebhooks();
    void loadDeliveries();
  }, [loadWebhooks, loadDeliveries]);

  const preview = useMemo(
    () => previewWebhookPayload(form.payload),
    [form.payload, i18n.language],
  );
  const editingWebhook = useMemo(
    () => webhooks.find((item) => item.id === editingId) || null,
    [webhooks, editingId],
  );

  const clearError = (field: keyof WebhookFormErrors) => {
    setErrors((current) => {
      if (!(field in current)) return current;
      const next = { ...current };
      delete next[field];
      return next;
    });
  };

  const setField = <K extends keyof WebhookFormState>(
    key: K,
    value: WebhookFormState[K],
  ) => {
    setForm((current) => ({ ...current, [key]: value }));
    clearError(key as keyof WebhookFormErrors);
  };

  const toggleEvent = (eventName: string) => {
    setForm((current) => {
      let nextEvents: string[];
      if (eventName === ALL_EVENTS) {
        nextEvents = current.events.includes(ALL_EVENTS) ? [] : [ALL_EVENTS];
      } else {
        const withoutAll = current.events.filter((item) => item !== ALL_EVENTS);
        nextEvents = withoutAll.includes(eventName)
          ? withoutAll.filter((item) => item !== eventName)
          : [...withoutAll, eventName];
      }
      return { ...current, events: nextEvents };
    });
    clearError("events");
  };

  const updateHeader = (index: number, field: "key" | "value", value: string) => {
    setForm((current) => ({
      ...current,
      headers: current.headers.map((header, itemIndex) =>
        itemIndex === index ? { ...header, [field]: value } : header,
      ),
    }));
    clearError("headers");
  };

  const addHeader = () => {
    setForm((current) => ({
      ...current,
      headers: [...current.headers, { key: "", value: "" }],
    }));
  };

  const removeHeader = (index: number) => {
    setForm((current) => ({
      ...current,
      headers: current.headers.filter((_, itemIndex) => itemIndex !== index),
    }));
  };

  const startNew = () => {
    setEditingId(null);
    setForm(webhookToForm(null));
    setErrors({});
    setTestMessage(null);
    setShowSecret(false);
    setConfirmDeleteId(null);
  };

  const startEdit = (webhook: WebhookRecord) => {
    setEditingId(webhook.id);
    setForm(webhookToForm(webhook));
    setErrors({});
    setTestMessage(null);
    setShowSecret(false);
    setConfirmDeleteId(null);
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const found = validateWebhookForm(form);
    setErrors(found);
    if (Object.keys(found).length > 0) {
      pushToast(t("toast.fixFields"), "error");
      return;
    }
    setSaving(true);
    try {
      const payload = formToPayload(form);
      if (editingId !== null) {
        const response = unwrapWebhookResponse(await api.updateWebhook(editingId, payload));
        const saved = response.name
          ? response
          : normalizeWebhook({ ...payload, id: response.id || editingId });
        const nextId = saved.id || editingId;
        setWebhooks((current) =>
          current.map((item) => (item.id === editingId ? { ...saved, id: nextId } : item)),
        );
        setEditingId(nextId);
        setForm(webhookToForm({ ...saved, id: nextId }));
        pushToast(t("toast.updated"), "success");
      } else {
        const response = unwrapWebhookResponse(await api.createWebhook(payload));
        const saved = response.name
          ? response
          : normalizeWebhook({ ...payload, id: response.id });
        setWebhooks((current) => [...current, saved]);
        setEditingId(saved.id || null);
        setForm(webhookToForm(saved));
        pushToast(t("toast.created"), "success");
      }
      setErrors({});
    } catch (caught) {
      pushToast(errorToMessage(caught), "error");
    } finally {
      setSaving(false);
    }
  };

  const removeWebhook = async (id: number) => {
    try {
      await api.deleteWebhook(id);
      setWebhooks((current) => current.filter((item) => item.id !== id));
      setConfirmDeleteId(null);
      if (editingId === id) startNew();
      pushToast(t("toast.deleted"), "success");
    } catch (caught) {
      pushToast(errorToMessage(caught), "error");
    }
  };

  const sendTest = async (webhook: WebhookRecord) => {
    setTestingId(webhook.id);
    setTestMessage(null);
    try {
      const response = await api.testWebhook(webhook.id);
      const jobId = response?.job_id || response?.id;
      if (!jobId) throw new Error(t("test.noJobId"));
      const job = await pollJob(String(jobId));
      let summary = t("test.completed");
      if (job.result !== undefined && job.result !== null) {
        const resultText =
          typeof job.result === "string" ? job.result : JSON.stringify(job.result);
        summary = t("test.delivery", { result: resultText });
      }
      setTestMessage(summary);
      pushToast(t("toast.testCompleted"), "success");
      void loadDeliveries();
    } catch (caught) {
      const message = errorToMessage(caught);
      setTestMessage(message);
      pushToast(message, "error");
    } finally {
      setTestingId(null);
    }
  };

  const retryDelivery = async (delivery: DeliveryRecord) => {
    const key = String(delivery.id);
    setRetryingId(key);
    try {
      await api.retryDelivery(delivery.id);
      pushToast(t("toast.retryRequested"), "success");
      await loadDeliveries();
    } catch (caught) {
      pushToast(errorToMessage(caught), "error");
    } finally {
      setRetryingId(null);
    }
  };

  return (
    <div className="page webhooks-page">
      <div className="page-header">
        <div>
          <p className="eyebrow">{t("page.eyebrow")}</p>
          <h1>{t("page.title")}</h1>
          <p className="muted">
            {t("page.descriptionLead")}{" "}
            <code>{"${event.type}"}</code>{" "}
            {t("page.descriptionAnd")}{" "}
            <code>{"${data.*}"}</code> {t("page.descriptionTail")}
          </p>
        </div>
        <div className="button-row">
          <button type="button" className="btn btn-secondary" onClick={startNew}>
            {t("actions.new")}
          </button>
        </div>
      </div>

      <div className="webhooks-layout">
        <section className="card info-card" aria-labelledby="webhook-list-heading">
          <div className="setting-header">
            <h2 id="webhook-list-heading">{t("list.heading")}</h2>
            <button
              type="button"
              className="btn btn-secondary btn-small"
              onClick={() => void loadWebhooks()}
              disabled={listLoading}
            >
              {listLoading ? t("actions.loading") : t("actions.refresh")}
            </button>
          </div>
          {listError && (
            <div className="banner banner-error" role="alert">
              <span>{listError}</span>
              <button
                type="button"
                className="btn btn-secondary btn-small"
                onClick={() => void loadWebhooks()}
              >
                {t("actions.retry")}
              </button>
            </div>
          )}
          {listLoading && webhooks.length === 0 && !listError && (
            <div className="loading-row">
              <div className="spinner" aria-hidden="true" />
              <span>{t("list.loading")}</span>
            </div>
          )}
          {!listLoading && !listError && webhooks.length === 0 && (
            <p className="muted">
              {t("list.empty")}
            </p>
          )}
          <ul className="webhook-list">
            {webhooks.map((webhook) => {
              const active = editingId === webhook.id;
              return (
                <li
                  key={webhook.id}
                  className={`webhook-item ${active ? "webhook-item-active" : ""}`}
                >
                  <div className="webhook-item-head">
                    <div>
                      <strong>{webhook.name}</strong>
                      <span className={`badge ${webhook.enabled ? "badge-success" : "badge-muted"}`}>
                        {webhook.enabled
                          ? t("status.enabled")
                          : t("status.disabled")}
                      </span>
                      {webhook.gate && (
                        <span className="badge badge-warn">{t("list.gateBadge")}</span>
                      )}
                    </div>
                    <span className="badge badge-muted mono">{webhook.method}</span>
                  </div>
                  <p className="mono small webhook-url">{webhook.url}</p>
                  <div className="chips">
                    {webhook.events.map((eventName) => (
                      <span className="chip mono" key={eventName}>
                        {eventName}
                      </span>
                    ))}
                  </div>
                  <div className="button-row">
                    <button
                      type="button"
                      className="btn btn-secondary btn-small"
                      onClick={() => startEdit(webhook)}
                    >
                      {t("actions.edit")}
                    </button>
                    <button
                      type="button"
                      className="btn btn-secondary btn-small"
                      onClick={() => void sendTest(webhook)}
                      disabled={testingId !== null}
                    >
                      {testingId === webhook.id
                        ? t("actions.testing")
                        : t("actions.sendTest")}
                    </button>
                    {confirmDeleteId === webhook.id ? (
                      <>
                        <button
                          type="button"
                          className="btn btn-danger btn-small"
                          onClick={() => void removeWebhook(webhook.id)}
                        >
                          {t("actions.confirmDelete")}
                        </button>
                        <button
                          type="button"
                          className="btn btn-ghost btn-small"
                          onClick={() => setConfirmDeleteId(null)}
                        >
                          {t("actions.cancel")}
                        </button>
                      </>
                    ) : (
                      <button
                        type="button"
                        className="btn btn-ghost btn-small"
                        onClick={() => setConfirmDeleteId(webhook.id)}
                      >
                        {t("actions.delete")}
                      </button>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
        </section>

        <section className="card info-card webhook-editor" aria-labelledby="webhook-editor-heading">
          <div className="setting-header">
            <h2 id="webhook-editor-heading">
              {editingId !== null
                ? t("editor.titleEdit")
                : t("actions.new")}
            </h2>
            {editingId !== null && (
              <button type="button" className="btn btn-ghost btn-small" onClick={startNew}>
                {t("actions.startNew")}
              </button>
            )}
          </div>

          <form className="webhook-form" onSubmit={(event) => void submit(event)} noValidate>
            <div className="form-row">
              <div className="field">
                <label className="setting-label" htmlFor="webhook-name">
                  {t("form.nameLabel")} <span className="required-mark">*</span>
                </label>
                <input
                  id="webhook-name"
                  className="input"
                  type="text"
                  value={form.name}
                  onChange={(event) => setField("name", event.target.value)}
                  placeholder="n8n-vpn-onboarding"
                  aria-invalid={Boolean(errors.name)}
                  aria-describedby={errors.name ? errorId("name") : undefined}
                />
                {errors.name && (
                  <p className="field-error" id={errorId("name")} role="alert">
                    {errors.name}
                  </p>
                )}
                <p className="help-text">{t("form.nameHelp")}</p>
              </div>
              <div className="field field-narrow">
                <label className="setting-label" htmlFor="webhook-method">
                  {t("form.methodLabel")}
                </label>
                <select
                  id="webhook-method"
                  className="input"
                  value={form.method}
                  onChange={(event) => setField("method", event.target.value)}
                  aria-invalid={Boolean(errors.method)}
                >
                  <option value="POST">POST</option>
                  <option value="PUT">PUT</option>
                  <option value="PATCH">PATCH</option>
                  <option value="GET">GET</option>
                </select>
                {errors.method && (
                  <p className="field-error" role="alert">
                    {errors.method}
                  </p>
                )}
              </div>
            </div>

            <label className="switch-row">
              <input
                type="checkbox"
                checked={form.enabled}
                onChange={(event) => setField("enabled", event.target.checked)}
              />
              <span className="switch-track" aria-hidden="true" />
              <span>
                {form.enabled
                  ? t("status.enabled")
                  : t("status.disabled")}
              </span>
            </label>

            <div className="field">
              <label className="setting-label" htmlFor="webhook-url">
                {t("form.urlLabel")} <span className="required-mark">*</span>
              </label>
              <input
                id="webhook-url"
                className="input"
                type="text"
                value={form.url}
                onChange={(event) => setField("url", event.target.value)}
                placeholder="https://n8n.example.com/webhook/usherr"
                aria-invalid={Boolean(errors.url)}
                aria-describedby={errors.url ? errorId("url") : undefined}
              />
              {errors.url && (
                <p className="field-error" id={errorId("url")} role="alert">
                  {errors.url}
                </p>
              )}
              <p className="help-text">
                {t("form.urlHelpLead")}{" "}
                <code>{"${ENV_VAR}"}</code>{" "}
                {t("form.urlHelpTail")}
              </p>
            </div>

            <fieldset className="fieldset">
              <legend className="setting-label">
                {t("form.eventsLabel")} <span className="required-mark">*</span>
              </legend>
              {errors.events && (
                <p className="field-error" id={errorId("events")} role="alert">
                  {errors.events}
                </p>
              )}
              <label className="checkbox-row checkbox-wildcard">
                <input
                  type="checkbox"
                  checked={form.events.includes(ALL_EVENTS)}
                  onChange={() => toggleEvent(ALL_EVENTS)}
                />
                <span>
                  {t("form.allEvents")} <code>*</code>
                </span>
              </label>
              {eventGroups.map((group) => (
                <div className="event-group" key={group.group}>
                  <h3>{group.label}</h3>
                  <div className="event-grid">
                    {group.items.map((event) => (
                      <label className="checkbox-row" key={event.name}>
                        <input
                          type="checkbox"
                          checked={
                            form.events.includes(ALL_EVENTS) ||
                            form.events.includes(event.name)
                          }
                          onChange={() => toggleEvent(event.name)}
                        />
                        <span>
                          {event.label} <code className="small">{event.name}</code>
                        </span>
                      </label>
                    ))}
                  </div>
                </div>
              ))}
            </fieldset>

            <div className="field">
              <label className="setting-label" htmlFor="webhook-secret">
                {t("form.secretLabel")}
              </label>
              <div className="input-row">
                <input
                  id="webhook-secret"
                  className="input"
                  type={showSecret ? "text" : "password"}
                  value={form.secret}
                  onChange={(event) => setField("secret", event.target.value)}
                  placeholder={
                    editingId !== null
                      ? t("form.secretPlaceholderExisting")
                      : t("form.secretPlaceholderNew")
                  }
                  autoComplete="off"
                />
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={() => setShowSecret((value) => !value)}
                >
                  {showSecret
                    ? t("form.secretHide")
                    : t("form.secretShow")}
                </button>
              </div>
              <p className="help-text">
                {editingId !== null
                  ? t("form.secretHelpExisting")
                  : t("form.secretHelpNew")}
              </p>
            </div>

            <div className="field">
              <div className="setting-header">
                <span className="setting-label">{t("form.headersLabel")}</span>
                <button type="button" className="btn btn-secondary btn-small" onClick={addHeader}>
                  {t("form.addHeader")}
                </button>
              </div>
              <p className="help-text">
                {t("form.headerHelpLead")}{" "}
                <code>{"${ENV_VAR}"}</code>
                {t("form.headerHelpTail")}
              </p>
              {errors.headers && (
                <p className="field-error" role="alert">
                  {errors.headers}
                </p>
              )}
              {form.headers.length === 0 && (
                <p className="muted small">{t("form.noHeaders")}</p>
              )}
              {form.headers.map((header, index) => (
                <div className="header-row" key={index}>
                  <input
                    className="input"
                    type="text"
                    aria-label={t("form.headerNameAria", { index: index + 1 })}
                    placeholder="Authorization"
                    value={header.key}
                    onChange={(event) => updateHeader(index, "key", event.target.value)}
                  />
                  <input
                    className="input"
                    type="text"
                    aria-label={t("form.headerValueAria", { index: index + 1 })}
                    placeholder="${N8N_AUTH_HEADER}"
                    value={header.value}
                    onChange={(event) => updateHeader(index, "value", event.target.value)}
                  />
                  <button
                    type="button"
                    className="btn btn-ghost btn-small"
                    onClick={() => removeHeader(index)}
                  >
                    {t("form.removeHeader")}
                  </button>
                </div>
              ))}
            </div>

            <div className="form-row">
              <div className="field">
                <label className="setting-label" htmlFor="webhook-timeout">
                  {t("form.timeoutLabel")}
                </label>
                <input
                  id="webhook-timeout"
                  className="input"
                  type="number"
                  min={0}
                  value={form.timeout_seconds}
                  onChange={(event) => setField("timeout_seconds", event.target.value)}
                  aria-invalid={Boolean(errors.timeout_seconds)}
                />
                {errors.timeout_seconds && (
                  <p className="field-error" role="alert">
                    {errors.timeout_seconds}
                  </p>
                )}
              </div>
              <div className="field">
                <label className="setting-label" htmlFor="webhook-retries">
                  {t("form.retriesLabel")}
                </label>
                <input
                  id="webhook-retries"
                  className="input"
                  type="number"
                  min={0}
                  value={form.retries}
                  onChange={(event) => setField("retries", event.target.value)}
                  aria-invalid={Boolean(errors.retries)}
                />
                {errors.retries && (
                  <p className="field-error" role="alert">
                    {errors.retries}
                  </p>
                )}
              </div>
            </div>

            <div className="form-row">
              <label className="switch-row">
                <input
                  type="checkbox"
                  checked={form.gate}
                  onChange={(event) => setField("gate", event.target.checked)}
                />
                <span className="switch-track" aria-hidden="true" />
                <span>{t("form.gateLabel")}</span>
              </label>
              <div className="field field-narrow">
                <label className="setting-label" htmlFor="webhook-gate-failure">
                  {t("form.gateFailureLabel")}
                </label>
                <select
                  id="webhook-gate-failure"
                  className="input"
                  value={form.gate_failure}
                  onChange={(event) =>
                    setField(
                      "gate_failure",
                      event.target.value === "continue" ? "continue" : "block",
                    )
                  }
                  disabled={!form.gate}
                >
                  <option value="block">{t("form.gateFailureBlock")}</option>
                  <option value="continue">{t("form.gateFailureContinue")}</option>
                </select>
              </div>
            </div>
            <p className="help-text">
              {t("form.gateHelpLead")}{" "}
              <code>block</code> {t("form.gateHelpBlock")}{" "}
              <code>continue</code> {t("form.gateHelpContinue")}
            </p>

            <div className="field">
              <label className="setting-label" htmlFor="webhook-payload">
                {t("form.payloadLabel")}
              </label>
              <textarea
                id="webhook-payload"
                className="input textarea mono"
                rows={8}
                value={form.payload}
                onChange={(event) => setField("payload", event.target.value)}
                placeholder={'{\n  "event": "${event.type}",\n  "user": "${data.discord.id}"\n}'}
                aria-invalid={Boolean(errors.payload)}
              />
              {errors.payload && (
                <p className="field-error" role="alert">
                  {errors.payload}
                </p>
              )}
              <p className="help-text">
                {t("form.payloadHelpLead")}{" "}
                <code>{"${event.type}"}</code>,{" "}
                <code>{"${event.id}"}</code> {t("form.payloadHelpAnd")}{" "}
                <code>{"${data.*}"}</code> {t("form.payloadHelpTail")}
              </p>
              <p className="help-text webhook-relay-note">
                {t("form.relayLead")}
                <code>onboarding.requested</code>
                {t("form.relayReturn")}{" "}
                <code>
                  {
                    '{"dm_message": "...", "dm_files": [{"filename": "usherr.conf", "content_base64": "..."}]}'
                  }
                </code>{" "}
                {t("form.relayAttach")}{" "}
                <Link to="/docs/webhooks#response-relay-contract">
                  {t("form.relayLink")}
                </Link>
                .
              </p>
            </div>

            <div className="payload-preview">
              <h3>{t("preview.heading")}</h3>
              {preview.ok ? (
                <pre className="code-block" data-testid="webhook-preview">
                  {preview.output}
                </pre>
              ) : (
                <p className="field-error" role="alert">
                  {preview.error}
                </p>
              )}
            </div>

            {testMessage && (
              <div className="banner banner-info" role="status">
                <span>{testMessage}</span>
              </div>
            )}

            <div className="button-row webhook-form-actions">
              <button type="submit" className="btn btn-primary" disabled={saving}>
                {saving
                  ? t("actions.saving")
                  : editingId !== null
                    ? t("actions.saveChanges")
                    : t("actions.create")}
              </button>
              {editingId !== null && editingWebhook && (
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={() => void sendTest(editingWebhook)}
                  disabled={testingId !== null}
                >
                  {testingId === editingWebhook.id
                    ? t("actions.sendingTest")
                    : t("actions.sendTestEvent")}
                </button>
              )}
              <button type="button" className="btn btn-ghost" onClick={startNew}>
                {t("actions.reset")}
              </button>
            </div>
            <p className="help-text">
              {t("form.saveBeforeTestHelp")}
            </p>
          </form>
        </section>
      </div>

      <section className="card info-card" aria-labelledby="deliveries-heading">
        <div className="setting-header">
          <h2 id="deliveries-heading">{t("deliveries.heading")}</h2>
          <button
            type="button"
            className="btn btn-secondary btn-small"
            onClick={() => void loadDeliveries()}
            disabled={deliveriesLoading}
          >
            {deliveriesLoading
              ? t("actions.refreshing")
              : t("actions.refreshDeliveries")}
          </button>
        </div>
        {deliveriesError && (
          <div className="banner banner-error" role="alert">
            <span>{deliveriesError}</span>
            <button
              type="button"
              className="btn btn-secondary btn-small"
              onClick={() => void loadDeliveries()}
            >
              {t("actions.retry")}
            </button>
          </div>
        )}
        {deliveries.length === 0 && !deliveriesLoading && !deliveriesError ? (
          <p className="muted">{t("deliveries.empty")}</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <caption className="sr-only">{t("deliveries.caption")}</caption>
              <thead>
                <tr>
                  <th scope="col">{t("deliveries.columns.time")}</th>
                  <th scope="col">{t("deliveries.columns.webhook")}</th>
                  <th scope="col">{t("deliveries.columns.event")}</th>
                  <th scope="col">{t("deliveries.columns.status")}</th>
                  <th scope="col">{t("deliveries.columns.attempts")}</th>
                  <th scope="col">{t("deliveries.columns.lastError")}</th>
                  <th scope="col">{t("deliveries.columns.actions")}</th>
                </tr>
              </thead>
              <tbody>
                {deliveries.map((delivery) => {
                  const key = String(delivery.id);
                  const status = delivery.status || t("deliveries.unknownStatus");
                  const eventName =
                    delivery.event_type || delivery.event || delivery.event_id || "—";
                  const hookLabel =
                    delivery.hook_name ||
                    (delivery.hook_id !== null && delivery.hook_id !== undefined
                      ? `#${delivery.hook_id}`
                      : "—");
                  return (
                    <tr key={key}>
                      <td>{formatDate(delivery.created_at)}</td>
                      <td>
                        <div>{hookLabel}</div>
                        {delivery.url && <span className="mono small muted">{delivery.url}</span>}
                      </td>
                      <td className="mono small">{eventName}</td>
                      <td>
                        <span className={`badge ${deliveryTone(delivery.status)}`}>{status}</span>
                        {delivery.last_status !== null && delivery.last_status !== undefined && (
                          <span className="muted small">
                            {" "}
                            {t("deliveries.httpStatus", {
                              status: delivery.last_status,
                            })}
                          </span>
                        )}
                      </td>
                      <td>
                        {delivery.attempts ?? 0}
                        {delivery.max_attempts ? ` / ${delivery.max_attempts}` : ""}
                      </td>
                      <td className="error-cell">
                        {delivery.last_error ? (
                          <span title={delivery.last_error}>{delivery.last_error}</span>
                        ) : (
                          <span className="muted">—</span>
                        )}
                      </td>
                      <td>
                        <button
                          type="button"
                          className="btn btn-secondary btn-small"
                          onClick={() => void retryDelivery(delivery)}
                          disabled={retryingId === key}
                        >
                          {retryingId === key
                            ? t("actions.retrying")
                            : t("actions.retry")}
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
