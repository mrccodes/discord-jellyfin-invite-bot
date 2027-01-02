import type {
  DeliveryRecord,
  DocContent,
  DocIndexEntry,
  JobRecord,
  SessionInfo,
  SettingsResponse,
  SetupState,
  SystemStatus,
  User,
  UserCreateInput,
  UserUpdateInput,
  WebhookInput,
  WebhookRecord,
} from "./types";
import { i18n } from "../i18n";

let csrfToken = "";

export function setCsrfToken(token: string): void {
  csrfToken = token || "";
}

export function getCsrfToken(): string {
  return csrfToken;
}

export class ApiError extends Error {
  status: number;
  data: unknown;

  constructor(message: string, status = 0, data: unknown = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.data = data;
  }
}

const RETRYABLE_STATUSES = new Set([502, 503, 504]);
const MAX_RETRIES = 3;

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function errorMessageFrom(data: unknown, fallback: string): string {
  if (typeof data === "string" && data.trim()) return data.trim();
  if (data && typeof data === "object") {
    const record = data as Record<string, unknown>;
    for (const key of ["detail", "error", "bot_error", "message", "errors"]) {
      const value = record[key];
      if (typeof value === "string" && value.trim()) return value.trim();
      if (Array.isArray(value) && value.length > 0) {
        const first = value[0];
        if (typeof first === "string") return first;
        if (first && typeof first === "object") {
          const msg = (first as Record<string, unknown>).msg;
          if (typeof msg === "string") return msg;
        }
      }
    }
  }
  return fallback;
}

async function parseResponse(response: Response): Promise<unknown> {
  const contentType = response.headers.get("content-type") || "";
  if (response.status === 204) return null;
  if (contentType.includes("application/json")) {
    const text = await response.text();
    if (!text.trim()) return null;
    try {
      return JSON.parse(text);
    } catch {
      return text;
    }
  }
  const text = await response.text();
  if (!text.trim()) return null;
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}

interface RequestOptions {
  method?: string;
  body?: unknown;
  signal?: AbortSignal;
}

export async function apiRequest<T>(
  path: string,
  options: RequestOptions = {},
): Promise<T> {
  const method = (options.method || "GET").toUpperCase();
  const mutating = !["GET", "HEAD", "OPTIONS"].includes(method);
  const headers: Record<string, string> = { Accept: "application/json" };
  if (path.startsWith("/api")) {
    const activeLocale = i18n.language || "en";
    headers["X-Usherr-Locale"] = activeLocale;
  }
  if (mutating) {
    headers["Content-Type"] = "application/json";
    if (csrfToken) headers["X-CSRF-Token"] = csrfToken;
  }
  const init: RequestInit = {
    method,
    headers,
    credentials: "include",
    signal: options.signal,
  };
  if (options.body !== undefined) {
    init.body = JSON.stringify(options.body);
  }

  let lastError: ApiError | null = null;
  for (let attempt = 0; attempt <= MAX_RETRIES; attempt += 1) {
    try {
      const response = await fetch(path, init);
      if (RETRYABLE_STATUSES.has(response.status) && attempt < MAX_RETRIES) {
        await sleep(300 * 2 ** attempt);
        continue;
      }
      const data = await parseResponse(response);
      if (!response.ok) {
        throw new ApiError(
          errorMessageFrom(
            data,
            i18n.t("common:errors.httpStatus", { status: response.status }),
          ),
          response.status,
          data,
        );
      }
      return data as T;
    } catch (error) {
      if (error instanceof ApiError) throw error;
      lastError = new ApiError(i18n.t("common:errors.network"), 0, null);
      if (attempt < MAX_RETRIES) {
        await sleep(300 * 2 ** attempt);
        continue;
      }
    }
  }
  throw lastError ?? new ApiError(i18n.t("common:errors.networkRequestFailed"), 0, null);
}

function unwrapList<T>(data: unknown, keys: string[]): T[] {
  if (Array.isArray(data)) return data as T[];
  if (data && typeof data === "object") {
    for (const key of keys) {
      const value = (data as Record<string, unknown>)[key];
      if (Array.isArray(value)) return value as T[];
    }
  }
  return [];
}

export const api = {
  getSession: () => apiRequest<SessionInfo>("/api/session"),
  bootstrapAdmin: (username: string, password: string) =>
    apiRequest<SessionInfo>("/api/auth/bootstrap", {
      method: "POST",
      body: { username, password },
    }),
  login: (username: string, password: string) =>
    apiRequest<SessionInfo>("/api/auth/login", {
      method: "POST",
      body: { username, password },
    }),
  logout: () => apiRequest<unknown>("/api/auth/logout", { method: "POST" }),
  changePassword: (current_password: string, new_password: string) =>
    apiRequest<unknown>("/api/auth/password", {
      method: "POST",
      body: { current_password, new_password },
    }),

  listUsers: async () =>
    unwrapList<User>(await apiRequest<unknown>("/api/users"), ["users", "items"]),
  createUser: (input: UserCreateInput) =>
    apiRequest<User>("/api/users", { method: "POST", body: input }),
  updateUser: (id: number, input: UserUpdateInput) =>
    apiRequest<User>(`/api/users/${id}`, { method: "PUT", body: input }),
  deleteUser: (id: number) =>
    apiRequest<unknown>(`/api/users/${id}`, { method: "DELETE" }),

  getSetupState: () => apiRequest<SetupState>("/api/setup/state"),
  saveSetupDraft: (step: number, values: Record<string, unknown>) =>
    apiRequest<unknown>("/api/setup/draft", {
      method: "POST",
      body: { step, values },
    }),
  finishSetup: () =>
    apiRequest<unknown>("/api/setup/finish", { method: "POST" }),

  getSettings: () => apiRequest<SettingsResponse>("/api/settings"),
  updateSetting: (key: string, value: unknown) =>
    apiRequest<unknown>(`/api/settings/${encodeURIComponent(key)}`, {
      method: "PUT",
      body: { value },
    }),
  bulkUpdateSettings: (values: Record<string, unknown>) =>
    apiRequest<unknown>("/api/settings/bulk", {
      method: "POST",
      body: { values },
    }),
  applyEncryption: () =>
    apiRequest<unknown>("/api/settings/encryption/apply", { method: "POST" }),
  revealSetting: async (key: string): Promise<string> => {
    const data = await apiRequest<unknown>(
      `/api/settings/${encodeURIComponent(key)}/reveal`,
    );
    if (typeof data === "string") return data;
    if (data && typeof data === "object") {
      const record = data as Record<string, unknown>;
      for (const field of ["value", "secret", "plaintext"]) {
        if (typeof record[field] === "string") return record[field] as string;
      }
    }
    return "";
  },
  exportSettings: (includeSecrets = false) =>
    apiRequest<unknown>(
      `/api/settings/export?include_secrets=${includeSecrets ? "true" : "false"}`,
    ),

  listWebhooks: async () =>
    unwrapList<WebhookRecord>(await apiRequest<unknown>("/api/webhooks"), [
      "webhooks",
      "items",
    ]),
  createWebhook: (payload: WebhookInput) =>
    apiRequest<WebhookRecord>("/api/webhooks", {
      method: "POST",
      body: payload,
    }),
  updateWebhook: (id: number, payload: WebhookInput) =>
    apiRequest<WebhookRecord>(`/api/webhooks/${id}`, {
      method: "PUT",
      body: payload,
    }),
  deleteWebhook: (id: number) =>
    apiRequest<unknown>(`/api/webhooks/${id}`, { method: "DELETE" }),
  testWebhook: (id: number) =>
    apiRequest<{ job_id?: string; id?: string }>(`/api/webhooks/${id}/test`, {
      method: "POST",
    }),
  getDeliveries: async () =>
    unwrapList<DeliveryRecord>(
      await apiRequest<unknown>("/api/webhooks/deliveries"),
      ["deliveries", "items", "results"],
    ),
  retryDelivery: (id: number | string) =>
    apiRequest<unknown>(`/api/webhooks/deliveries/${id}/retry`, {
      method: "POST",
    }),

  createJob: (kind: string, target?: unknown) =>
    apiRequest<{ id: string }>("/api/jobs", {
      method: "POST",
      body: { kind, target: target ?? null },
    }),
  getJob: (id: string) => apiRequest<JobRecord>(`/api/jobs/${id}`),
  listJobs: async () =>
    unwrapList<JobRecord>(await apiRequest<unknown>("/api/jobs"), ["jobs"]),

  getSystemStatus: () => apiRequest<SystemStatus>("/api/system/status"),
  restartBot: () =>
    apiRequest<unknown>("/api/system/bot/restart", { method: "POST" }),
  getLogs: (lines = 100) =>
    apiRequest<unknown>(`/api/system/logs?lines=${lines}`),

  listDocs: async () =>
    unwrapList<DocIndexEntry>(await apiRequest<unknown>("/api/docs"), ["docs"]),
  getDoc: (slug: string) =>
    apiRequest<DocContent>(`/api/docs/${encodeURIComponent(slug)}`),
};
