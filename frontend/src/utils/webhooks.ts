import type { DeliveryRecord, WebhookInput, WebhookRecord } from "../api/types";
import i18n from "../i18n";
import { EVENT_CATALOG, ALL_EVENTS } from "./events";

export const VALID_WEBHOOK_METHODS = ["POST", "GET", "PUT", "PATCH"] as const;
export const WEBHOOK_NAME_RE = /^[A-Za-z0-9._-]+$/;

const ENV_VAR_REF_RE = /\$\{[A-Za-z_][A-Za-z0-9_]*\}/g;
const ENV_VAR_REF_FULL_RE = /^\$\{[A-Za-z_][A-Za-z0-9_]*\}$/;
const ENV_VAR_REF_PREFIX_RE = /^\$\{[A-Za-z_][A-Za-z0-9_]*\}/;
const ENV_VAR_REF_AT_RE = /^\$\{[A-Za-z_][A-Za-z0-9_]*\}/;

function hasMalformedEnvRef(text: string): boolean {
  let position = 0;
  while (true) {
    const start = text.indexOf("${", position);
    if (start === -1) return false;
    const match = text.slice(start).match(ENV_VAR_REF_AT_RE);
    if (!match) return true;
    position = start + match[0].length;
  }
}

function validateWebhookUrl(url: string): string | null {
  if (hasMalformedEnvRef(url)) {
    return i18n.t("webhooks:validation.urlMalformedEnv", { reference: "${ENV_VAR}" });
  }
  if (ENV_VAR_REF_FULL_RE.test(url)) return null;
  const probe = url.replace(ENV_VAR_REF_RE, "placeholder");
  try {
    const parsed = new URL(probe);
    if (!["http:", "https:"].includes(parsed.protocol)) {
      return i18n.t("webhooks:validation.urlScheme");
    }
    return null;
  } catch {
    const leading = url.match(ENV_VAR_REF_PREFIX_RE);
    if (leading && url.slice(leading[0].length).startsWith("/")) return null;
    return i18n.t("webhooks:validation.urlInvalid");
  }
}

export interface WebhookFormState {
  name: string;
  enabled: boolean;
  url: string;
  method: string;
  events: string[];
  headers: Array<{ key: string; value: string }>;
  secret: string;
  timeout_seconds: string;
  retries: string;
  gate: boolean;
  gate_failure: "block" | "continue";
  payload: string;
}

function parseMaybeJson(value: unknown): unknown {
  if (typeof value !== "string") return value;
  const trimmed = value.trim();
  if (!trimmed) return null;
  try {
    return JSON.parse(trimmed);
  } catch {
    return value;
  }
}

export function normalizeWebhook(raw: unknown): WebhookRecord {
  const record = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  const rawEvents = parseMaybeJson(record.events);
  const events = Array.isArray(rawEvents)
    ? rawEvents.map((item) => String(item))
    : [];
  const rawHeaders = parseMaybeJson(record.headers);
  const headers: Record<string, string> = {};
  if (rawHeaders && typeof rawHeaders === "object" && !Array.isArray(rawHeaders)) {
    for (const [key, value] of Object.entries(rawHeaders as Record<string, unknown>)) {
      headers[String(key)] = String(value ?? "");
    }
  }
  const payload =
    record.payload === null || record.payload === undefined || record.payload === ""
      ? null
      : parseMaybeJson(record.payload);
  return {
    id: Number(record.id ?? 0),
    name: String(record.name ?? ""),
    enabled: record.enabled === undefined ? true : Boolean(record.enabled),
    url: String(record.url ?? ""),
    method: String(record.method ?? "POST").toUpperCase(),
    events,
    headers,
    secret:
      record.secret === null || record.secret === undefined
        ? null
        : String(record.secret),
    timeout_seconds: Number(record.timeout_seconds ?? 20),
    retries: Number(record.retries ?? 5),
    gate: Boolean(record.gate),
    gate_failure: record.gate_failure === "continue" ? "continue" : "block",
    payload,
    created_at: record.created_at ? String(record.created_at) : undefined,
    updated_at: record.updated_at ? String(record.updated_at) : undefined,
  };
}

export function normalizeDelivery(raw: unknown): DeliveryRecord {
  const record = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  return {
    id: (record.id as number | string) ?? "",
    event_id: record.event_id ? String(record.event_id) : undefined,
    event_type: record.event_type
      ? String(record.event_type)
      : record.event
        ? String(record.event)
        : undefined,
    event: record.event ? String(record.event) : undefined,
    hook_name: record.hook_name ? String(record.hook_name) : undefined,
    hook_id: (record.hook_id as number | null | undefined) ?? null,
    url: record.url ? String(record.url) : undefined,
    method: record.method ? String(record.method) : undefined,
    attempts: Number(record.attempts ?? 0),
    max_attempts: Number(record.max_attempts ?? 0),
    status: record.status ? String(record.status) : undefined,
    last_status:
      record.last_status === null || record.last_status === undefined
        ? null
        : Number(record.last_status),
    last_error: record.last_error ? String(record.last_error) : null,
    next_attempt_at: record.next_attempt_at ? String(record.next_attempt_at) : null,
    created_at: record.created_at ? String(record.created_at) : undefined,
    delivered_at: record.delivered_at ? String(record.delivered_at) : null,
  };
}

export function webhookToForm(webhook: WebhookRecord | null): WebhookFormState {
  if (!webhook) {
    return {
      name: "",
      enabled: true,
      url: "",
      method: "POST",
      events: ["onboarding.requested"],
      headers: [],
      secret: "",
      timeout_seconds: "20",
      retries: "5",
      gate: false,
      gate_failure: "block",
      payload: "",
    };
  }
  return {
    name: webhook.name,
    enabled: webhook.enabled,
    url: webhook.url,
    method: webhook.method || "POST",
    events: webhook.events.length ? webhook.events : ["*"],
    headers: Object.entries(webhook.headers).map(([key, value]) => ({
      key,
      value,
    })),
    secret: "",
    timeout_seconds: String(webhook.timeout_seconds ?? 20),
    retries: String(webhook.retries ?? 5),
    gate: webhook.gate,
    gate_failure: webhook.gate_failure,
    payload:
      webhook.payload === null || webhook.payload === undefined
        ? ""
        : typeof webhook.payload === "string"
          ? webhook.payload
          : JSON.stringify(webhook.payload, null, 2),
  };
}

export interface WebhookFormErrors {
  name?: string;
  url?: string;
  events?: string;
  method?: string;
  headers?: string;
  timeout_seconds?: string;
  retries?: string;
  payload?: string;
  secret?: string;
}

export function validateWebhookForm(form: WebhookFormState): WebhookFormErrors {
  const errors: WebhookFormErrors = {};
  const name = form.name.trim();
  if (!name) {
    errors.name = i18n.t("webhooks:validation.nameRequired");
  } else if (!WEBHOOK_NAME_RE.test(name)) {
    errors.name = i18n.t("webhooks:validation.nameInvalid");
  }
  const url = form.url.trim();
  if (!url) {
    errors.url = i18n.t("webhooks:validation.urlRequired");
  } else {
    const urlError = validateWebhookUrl(url);
    if (urlError) errors.url = urlError;
  }
  if (!VALID_WEBHOOK_METHODS.includes(form.method as (typeof VALID_WEBHOOK_METHODS)[number])) {
    errors.method = i18n.t("webhooks:validation.methodInvalid");
  }
  if (form.events.length === 0) {
    errors.events = i18n.t("webhooks:validation.eventsRequired");
  }
  const known = new Set([...EVENT_CATALOG.map((entry) => entry.name), ALL_EVENTS]);
  if (form.events.some((event) => !known.has(event))) {
    errors.events = i18n.t("webhooks:validation.eventsUnknown");
  }
  for (const header of form.headers) {
    if (!header.key.trim() && header.value.trim()) {
      errors.headers = i18n.t("webhooks:validation.headerNameRequired");
      break;
    }
  }
  if (!/^\d+$/.test(form.timeout_seconds.trim())) {
    errors.timeout_seconds = i18n.t("webhooks:validation.timeoutInteger");
  } else if (Number(form.timeout_seconds) < 0) {
    errors.timeout_seconds = i18n.t("webhooks:validation.timeoutNonNegative");
  }
  if (!/^\d+$/.test(form.retries.trim())) {
    errors.retries = i18n.t("webhooks:validation.retriesInteger");
  } else if (Number(form.retries) < 0) {
    errors.retries = i18n.t("webhooks:validation.retriesNonNegative");
  }
  if (form.payload.trim()) {
    try {
      JSON.parse(form.payload);
    } catch {
      errors.payload = i18n.t("webhooks:validation.payloadJson");
    }
  }
  return errors;
}

export function formToPayload(form: WebhookFormState): WebhookInput {
  const headers: Record<string, string> = {};
  for (const header of form.headers) {
    const key = header.key.trim();
    if (key) headers[key] = header.value;
  }
  let payload: unknown = null;
  if (form.payload.trim()) {
    try {
      payload = JSON.parse(form.payload);
    } catch {
      payload = form.payload;
    }
  }
  const trimmedSecret = form.secret.trim();
  const result: WebhookInput = {
    name: form.name.trim(),
    enabled: form.enabled,
    url: form.url.trim(),
    method: form.method,
    events: form.events,
    headers,
    timeout_seconds: Number(form.timeout_seconds || 0),
    retries: Number(form.retries || 0),
    gate: form.gate,
    gate_failure: form.gate_failure,
    payload,
  };
  if (trimmedSecret) result.secret = trimmedSecret;
  return result;
}
