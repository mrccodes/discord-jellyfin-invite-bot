import type { SettingEntry, SettingsResponse } from "../api/types";
import i18n, { translateRaw } from "../i18n";

export const SECRET_KEYS = new Set([
  "discord.token",
  "wizarr.api_key",
  "jellyfin.api_key",
  "seerr.api_key",
  "questorr.password",
]);

export const ENV_TO_KEY: Record<string, string> = {
  DISCORD_TOKEN: "discord.token",
  GUILD_ID: "discord.guild_id",
  INVITES_CHANNEL_ID: "discord.invites_channel_id",
  AUTO_INVITE: "onboarding.auto_invite",
  USER_DEFAULT_DISCORD_ROLE_ID: "discord.onboarding_role_id",
  MEMBER_ROLE_ID: "discord.member_role_id",
  ALLOWED_ROLE_IDS: "roles.allowed_role_ids",
  ADMIN_CHANNEL_ID: "discord.admin_channel_id",
  WIZARR_URL: "wizarr.url",
  WIZARR_PUBLIC_URL: "wizarr.public_url",
  WIZARR_API_KEY: "wizarr.api_key",
  WIZARR_SERVER_IDS: "wizarr.server_ids",
  WIZARR_LIBRARY_IDS: "wizarr.library_ids",
  WIZARR_EXPIRES_DAYS: "wizarr.expires_days",
  WIZARR_DURATION: "wizarr.duration",
  WIZARR_ALLOW_DOWNLOADS: "wizarr.allow_downloads",
  WIZARR_ALLOW_LIVE_TV: "wizarr.allow_live_tv",
  JELLYFIN_URL: "jellyfin.url",
  JELLYFIN_API_KEY: "jellyfin.api_key",
  SEERR_URL: "seerr.url",
  SEERR_API_KEY: "seerr.api_key",
  QUESTORR_URL: "questorr.url",
  QUESTORR_USERNAME: "questorr.username",
  QUESTORR_PASSWORD: "questorr.password",
  POLL_INTERVAL: "lifecycle.poll_interval",
  WEB_UI_PORT: "webui.port",
  HIDE_INVITE_CHANNEL: "legacy.hide_channels_after_onboarding",
};

export const KEY_TO_ENV: Record<string, string> = Object.fromEntries(
  Object.entries(ENV_TO_KEY).map(([env, key]) => [key, env]),
);

export function isSecretEntry(entry: SettingEntry): boolean {
  return (
    entry.type === "secret" ||
    SECRET_KEYS.has(entry.key) ||
    (typeof entry.masked === "string" && entry.masked.length > 0)
  );
}

export function isListEntry(entry: SettingEntry): boolean {
  return (
    entry.type === "int_list" ||
    entry.type === "str_list" ||
    Array.isArray(entry.value)
  );
}

export function isBoolEntry(entry: SettingEntry): boolean {
  return entry.type === "bool" || typeof entry.value === "boolean";
}

export function isNumberEntry(entry: SettingEntry): boolean {
  return entry.type === "int" || typeof entry.value === "number";
}

export function isImportedFromEnv(entry: SettingEntry, envSeeded: string[]): boolean {
  if (entry.source === "env" || entry.source === "legacy") return true;
  const envName = KEY_TO_ENV[entry.key];
  return Boolean(envName && envSeeded.includes(envName));
}

export function importedEnvName(entry: SettingEntry): string | null {
  return KEY_TO_ENV[entry.key] || null;
}

export function secretMask(entry: SettingEntry): string {
  if (entry.masked) return entry.masked;
  if (typeof entry.value === "string" && entry.value.startsWith("••••")) {
    return entry.value;
  }
  return entry.configured ? "••••••••" : "";
}

export function listToString(value: unknown): string {
  if (Array.isArray(value)) return value.join(", ");
  if (typeof value === "string") return value;
  if (value === null || value === undefined) return "";
  return String(value);
}

export function initialFieldValue(entry: SettingEntry): unknown {
  if (isSecretEntry(entry) || entry.type === "secret") return "";
  if (isListEntry(entry)) return listToString(entry.value);
  if (isBoolEntry(entry)) return Boolean(entry.value);
  if (isNumberEntry(entry)) {
    return entry.value === null || entry.value === undefined ? "" : String(entry.value);
  }
  if (typeof entry.value === "string") {
    if (entry.value.startsWith("••••")) return "";
    return entry.value;
  }
  if (entry.value === null || entry.value === undefined) return "";
  return JSON.stringify(entry.value);
}

export function parseCommaList(raw: string, numeric: boolean): Array<number | string> {
  return raw
    .split(",")
    .map((part) => part.trim())
    .filter(Boolean)
    .map((part) => {
      if (!numeric) return part;
      const parsed = Number(part);
      return Number.isFinite(parsed) ? Math.trunc(parsed) : part;
    });
}

export function coerceFieldValue(entry: SettingEntry, raw: unknown): unknown {
  if (isSecretEntry(entry) || entry.type === "secret") return String(raw ?? "");
  if (isBoolEntry(entry)) return Boolean(raw);
  if (isListEntry(entry)) {
    if (Array.isArray(raw)) return raw;
    const text = String(raw ?? "");
    const numeric = entry.type === "int_list" || entry.key.endsWith("_ids");
    return parseCommaList(text, numeric);
  }
  if (isNumberEntry(entry)) {
    if (raw === "" || raw === null || raw === undefined) return null;
    const parsed = Number(raw);
    return Number.isFinite(parsed) ? Math.trunc(parsed) : raw;
  }
  return raw === null || raw === undefined ? "" : String(raw);
}

export function settingLabel(entry: SettingEntry): string {
  return translateRaw(`settings:fields.${entry.key}.label`, { defaultValue: entry.label });
}

export function settingHelp(entry: SettingEntry): string {
  if (!entry.help) return "";
  return translateRaw(`settings:fields.${entry.key}.help`, { defaultValue: entry.help });
}

export function validateSettingValue(entry: SettingEntry, raw: unknown, isSecret: boolean): string | null {
  const empty =
    raw === "" ||
    raw === null ||
    raw === undefined ||
    (Array.isArray(raw) && raw.length === 0);
  if (entry.required && empty) {
    if (isSecret && entry.configured) return null;
    return i18n.t("settings:validation.required", { label: settingLabel(entry) });
  }
  if (isListEntry(entry) && typeof raw === "string" && raw.trim()) {
    const numeric = entry.type === "int_list" || entry.key.endsWith("_ids");
    const parts = raw
      .split(",")
      .map((part) => part.trim())
      .filter(Boolean);
    if (numeric && parts.some((part) => !/^-?\d+$/.test(part))) {
      return i18n.t("settings:validation.numericIdList", { label: settingLabel(entry) });
    }
  }
  if (
    !isSecret &&
    typeof raw === "string" &&
    raw.trim() &&
    (entry.key.endsWith(".url") || entry.key === "wizarr.public_url")
  ) {
    try {
      const parsed = new URL(raw.trim());
      if (!["http:", "https:"].includes(parsed.protocol)) {
        return i18n.t("settings:validation.httpUrl", { label: settingLabel(entry) });
      }
    } catch {
      return i18n.t("settings:validation.httpUrl", { label: settingLabel(entry) });
    }
  }
  if (isNumberEntry(entry) && !isSecret) {
    if (raw !== "" && raw !== null && raw !== undefined && !/^-?\d+$/.test(String(raw).trim())) {
      return i18n.t("settings:validation.integer", { label: settingLabel(entry) });
    }
  }
  return null;
}

export function generateKeyCandidate(): string {
  const bytes = new Uint8Array(24);
  if (typeof crypto !== "undefined" && crypto.getRandomValues) {
    crypto.getRandomValues(bytes);
  } else {
    for (let i = 0; i < bytes.length; i += 1) bytes[i] = Math.floor(Math.random() * 256);
  }
  let binary = "";
  bytes.forEach((byte) => {
    binary += String.fromCharCode(byte);
  });
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_");
}

export function groupEntries(
  data: SettingsResponse | null,
  group: string,
): SettingEntry[] {
  if (!data || !data.groups) return [];
  const groups = data.groups as unknown;
  if (Array.isArray(groups)) {
    return (groups as Array<SettingEntry & { group?: string }>).filter(
      (entry) => (entry as { group?: string }).group === group,
    );
  }
  const record = groups as Record<string, unknown>;
  const entries = record[group];
  return Array.isArray(entries) ? (entries as SettingEntry[]) : [];
}

export function envSeededFrom(data: SettingsResponse | null): string[] {
  const seeded = data?.seeding_summary?.env_seeded;
  return Array.isArray(seeded) ? seeded.map(String) : [];
}
