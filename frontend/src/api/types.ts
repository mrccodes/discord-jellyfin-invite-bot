export type Permission =
  | "settings:read"
  | "settings:write"
  | "webhooks:read"
  | "webhooks:write"
  | "security:reveal"
  | "security:manage"
  | "users:manage"
  | "setup:manage";

export type UserPreset = "read_only" | "operator" | "custom";

export interface User {
  id: number;
  username: string;
  is_admin: boolean;
  permissions: Permission[];
  disabled: boolean;
  created_at?: string;
  last_login_at?: string | null;
}

export interface UserCreateInput {
  username: string;
  password: string;
  permissions: Permission[];
  preset?: UserPreset;
}

export interface UserUpdateInput {
  permissions?: Permission[];
  disabled?: boolean;
  password?: string;
}

export interface SessionInfo {
  authenticated: boolean;
  bootstrapped: boolean;
  csrf_token: string;
  setup_complete: boolean;
  user: User | null;
  expires_at: string | null;
}

export interface EncryptionStatus {
  enabled?: boolean;
  key_configured?: boolean;
  plaintext_secrets?: number;
  encrypted_secrets?: number;
  [key: string]: unknown;
}

export interface SeedingSummary {
  env_seeded?: string[];
  legacy_hide_compat?: boolean;
  [key: string]: unknown;
}

export interface SetupState {
  step: number;
  completed_steps: number[];
  draft: Record<string, unknown>;
  configured_secrets: string[];
  masked_secrets: Record<string, string>;
  sources: Record<string, string>;
  seeding_summary: SeedingSummary;
  encryption_status: EncryptionStatus;
  checks?: unknown;
}

export interface SettingEntry {
  key: string;
  label: string;
  value: unknown;
  masked?: string;
  configured?: boolean;
  encrypted?: boolean;
  source?: string;
  type?: string;
  help?: string;
  required?: boolean;
  readonly?: boolean;
}

export interface SettingsResponse {
  groups: Record<string, SettingEntry[]>;
  encryption_status: EncryptionStatus;
  seeding_summary: SeedingSummary;
}

export interface WebhookRecord {
  id: number;
  name: string;
  enabled: boolean;
  url: string;
  method: string;
  events: string[];
  headers: Record<string, string>;
  secret?: string | null;
  timeout_seconds: number;
  retries: number;
  gate: boolean;
  gate_failure: "block" | "continue";
  payload: unknown;
  created_at?: string;
  updated_at?: string;
}

export interface WebhookInput {
  name: string;
  enabled: boolean;
  url: string;
  method: string;
  events: string[];
  headers: Record<string, string>;
  secret?: string | null;
  timeout_seconds: number;
  retries: number;
  gate: boolean;
  gate_failure: "block" | "continue";
  payload: unknown;
}

export type JobStatus =
  | "pending"
  | "queued"
  | "running"
  | "starting"
  | "in_progress"
  | "succeeded"
  | "success"
  | "completed"
  | "done"
  | "failed"
  | "error"
  | string;

export interface JobRecord {
  id: string;
  kind: string;
  status: JobStatus;
  progress?: number;
  result?: unknown;
  error?: string | null;
}

export interface DeliveryRecord {
  id: number | string;
  event_id?: string;
  event_type?: string;
  event?: string;
  hook_name?: string;
  hook_id?: number | null;
  url?: string;
  method?: string;
  attempts?: number;
  max_attempts?: number;
  status?: string;
  last_status?: number | null;
  last_error?: string | null;
  next_attempt_at?: string | null;
  created_at?: string;
  delivered_at?: string | null;
  [key: string]: unknown;
}

export interface SystemStatus {
  version?: string;
  setup_complete?: boolean;
  bot_running?: boolean;
  bot_state?: string;
  bot_error?: string | null;
  web_ui_port?: number;
  encryption?: EncryptionStatus | boolean | string;
  counts?: Record<string, number>;
  last_events?: Array<Record<string, unknown>>;
  [key: string]: unknown;
}

export interface DocIndexEntry {
  slug: string;
  title: string;
  section?: string;
  lang?: string;
  base?: string;
}

export interface DocContent {
  title: string;
  markdown: string;
}
