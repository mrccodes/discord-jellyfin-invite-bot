import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useLocation } from "react-router-dom";

import { api } from "../api/client";
import type {
  EncryptionStatus,
  JobRecord,
  SeedingSummary,
  SetupState,
} from "../api/types";
import { JobActionButton } from "../components/JobActionButton";
import { useToast } from "../components/ToastProvider";
import { useJob } from "../hooks/useJob";
import i18n, { translateRaw } from "../i18n";
import { errorToMessage } from "../utils/format";
import { generateKeyCandidate, parseCommaList, ENV_TO_KEY } from "../utils/settings";

type FieldType = "text" | "password" | "number" | "select" | "toggle" | "list";

interface FieldOptionDef {
  key: string;
  value: string;
  label: string;
}

interface FieldDef {
  key: string;
  label: string;
  type: FieldType;
  help: string;
  placeholder?: string;
  required?: boolean;
  options?: FieldOptionDef[];
  defaultValue?: unknown;
  envName?: string;
}

interface StepDef {
  id: number;
  fields: FieldDef[];
  testJobs?: Array<{ kind: string }>;
}

const KEY_ENV = ENV_TO_KEY;

const STEPS: StepDef[] = [
  {
    id: 1,
    fields: [],
  },
  {
    id: 2,
    fields: [
      {
        key: "discord.token",
        label: "Discord Bot Token",
        type: "password",
        required: true,
        envName: "DISCORD_TOKEN",
        placeholder: "Paste the bot token from the Developer Portal",
        help: "Discord Developer Portal → your application → Bot → Reset Token / Copy.",
      },
      {
        key: "discord.guild_id",
        label: "Guild ID",
        type: "text",
        envName: "GUILD_ID",
        placeholder: "Right-click your server → Copy Server ID",
        help: "Enable Developer Mode in Discord settings to copy IDs. Commands sync immediately to this guild.",
      },
      {
        key: "discord.admin_channel_id",
        label: "Admin Channel ID",
        type: "text",
        envName: "ADMIN_CHANNEL_ID",
        placeholder: "Channel for alerts and audit summaries",
        help: "Optional. Admin notifications, failures, and approval summaries are posted here.",
      },
      {
        key: "discord.invites_channel_id",
        label: "Invites Channel ID",
        type: "text",
        envName: "INVITES_CHANNEL_ID",
        placeholder: "Optional dedicated self-serve /invite channel",
        help: "Optional. Restricts self-serve /invite to a single channel.",
      },
    ],
  },
  {
    id: 3,
    fields: [
      {
        key: "discord.onboarding_role_id",
        label: "Onboarding Role ID",
        type: "text",
        envName: "USER_DEFAULT_DISCORD_ROLE_ID",
        placeholder: "Role assigned on join",
        help: "Given to new members while they are onboarding. This role can see your private invite channel.",
      },
      {
        key: "discord.member_role_id",
        label: "Member Role ID",
        type: "text",
        envName: "MEMBER_ROLE_ID",
        placeholder: "Role swapped in after mapping",
        help: "When onboarding completes, usherr removes the onboarding role and adds this member role.",
      },
    ],
  },
  {
    id: 4,
    fields: [
      {
        key: "wizarr.url",
        label: "Wizarr Internal URL",
        type: "text",
        required: true,
        envName: "WIZARR_URL",
        placeholder: "http://wizarr:5690",
        help: "The URL the bot uses to call Wizarr's API (usually on your internal Docker network).",
      },
      {
        key: "wizarr.public_url",
        label: "Wizarr Public URL",
        type: "text",
        required: true,
        envName: "WIZARR_PUBLIC_URL",
        placeholder: "https://join.example.com",
        help: "The URL guests open in their browser to redeem invitations.",
      },
      {
        key: "wizarr.api_key",
        label: "Wizarr API Key",
        type: "password",
        required: true,
        envName: "WIZARR_API_KEY",
        help: "Wizarr → Settings → API Keys → Create API key.",
      },
    ],
    testJobs: [{ kind: "test_wizarr" }],
  },
  {
    id: 5,
    fields: [
      {
        key: "wizarr.server_ids",
        label: "Wizarr Server IDs",
        type: "list",
        required: true,
        envName: "WIZARR_SERVER_IDS",
        placeholder: "e.g. 1, 2",
        help: "Use 'Scan Wizarr servers & libraries' above to find media server IDs automatically.",
      },
      {
        key: "wizarr.library_ids",
        label: "Wizarr Library IDs",
        type: "list",
        envName: "WIZARR_LIBRARY_IDS",
        placeholder: "Optional comma-separated library IDs",
        help: "Optional. Use 'Scan Wizarr servers & libraries' above to find library IDs automatically, or leave empty to use each server's defaults.",
      },
      {
        key: "wizarr.expires_days",
        label: "Invite Link Expiry",
        type: "select",
        envName: "WIZARR_EXPIRES_DAYS",
        defaultValue: "1",
        options: [
          { key: "oneDay", label: "1 day", value: "1" },
          { key: "sevenDays", label: "7 days", value: "7" },
          { key: "thirtyDays", label: "30 days", value: "30" },
          { key: "noExpiry", label: "No expiry (null)", value: "null" },
        ],
        help: "How long the invite link remains valid. Invitation links are always single-use.",
      },
      {
        key: "wizarr.duration",
        label: "Wizarr Account Duration",
        type: "text",
        envName: "WIZARR_DURATION",
        defaultValue: "unlimited",
        placeholder: "unlimited or days",
        help: "Account duration passed to Wizarr. Use 'unlimited' or a number of days.",
      },
      {
        key: "wizarr.allow_downloads",
        label: "Allow Downloads",
        type: "toggle",
        envName: "WIZARR_ALLOW_DOWNLOADS",
        defaultValue: false,
        help: "Allow invited users to download media from Jellyfin.",
      },
      {
        key: "wizarr.allow_live_tv",
        label: "Allow Live TV",
        type: "toggle",
        envName: "WIZARR_ALLOW_LIVE_TV",
        defaultValue: false,
        help: "Allow invited users to access Live TV.",
      },
    ],
  },
  {
    id: 6,
    fields: [
      {
        key: "jellyfin.url",
        label: "Jellyfin URL",
        type: "text",
        required: true,
        envName: "JELLYFIN_URL",
        placeholder: "http://jellyfin:8096",
        help: "Internal base URL of your Jellyfin server.",
      },
      {
        key: "jellyfin.api_key",
        label: "Jellyfin API Key",
        type: "password",
        required: true,
        envName: "JELLYFIN_API_KEY",
        help: "Jellyfin Dashboard → API Keys → create a key for usherr.",
      },
    ],
    testJobs: [{ kind: "test_jellyfin" }],
  },
  {
    id: 7,
    fields: [
      {
        key: "seerr.url",
        label: "Seerr URL",
        type: "text",
        required: true,
        envName: "SEERR_URL",
        placeholder: "http://seerr:5055",
        help: "Internal base URL of your Seerr instance.",
      },
      {
        key: "seerr.api_key",
        label: "Seerr API Key",
        type: "password",
        required: true,
        envName: "SEERR_API_KEY",
        help: "Seerr → Settings → API Key.",
      },
      {
        key: "questorr.url",
        label: "Questorr URL",
        type: "text",
        required: true,
        envName: "QUESTORR_URL",
        placeholder: "http://questorr:3000",
        help: "Internal base URL of your Questorr dashboard.",
      },
      {
        key: "questorr.username",
        label: "Questorr Username",
        type: "text",
        required: true,
        envName: "QUESTORR_USERNAME",
        help: "Questorr dashboard admin username.",
      },
      {
        key: "questorr.password",
        label: "Questorr Password",
        type: "password",
        required: true,
        envName: "QUESTORR_PASSWORD",
        help: "Questorr dashboard admin password.",
      },
    ],
    testJobs: [{ kind: "test_seerr" }, { kind: "test_questorr" }],
  },
  {
    id: 8,
    fields: [
      {
        key: "onboarding.auto_invite",
        label: "Auto-invite New Members",
        type: "toggle",
        envName: "AUTO_INVITE",
        defaultValue: true,
        help: "Automatically DM an invite when a new non-bot member joins.",
      },
      {
        key: "onboarding.self_serve",
        label: "Self-serve Invites",
        type: "toggle",
        defaultValue: true,
        help: "Let members run /invite themselves (subject to role/channel rules).",
      },
      {
        key: "roles.allowed_role_ids",
        label: "Allowed Role IDs for Self-serve",
        type: "list",
        envName: "ALLOWED_ROLE_IDS",
        placeholder: "Comma-separated role IDs (empty = everyone)",
        help: "Optional. Restricts self-serve /invite to members with one of these roles.",
      },
      {
        key: "roles.watch_role_ids",
        label: "Watched Role IDs",
        type: "list",
        placeholder: "Comma-separated role IDs",
        help: "Optional. Removing one of these roles fires the member.role_lost webhook.",
      },
      {
        key: "lifecycle.max_duration_days",
        label: "Max Duration (days)",
        type: "number",
        defaultValue: "365",
        help: "Upper bound for /suspend and /guestpass durations. Minimum duration is always 1 minute.",
      },
      {
        key: "lifecycle.guestpass_expiry_action",
        label: "Guestpass Expiry Action",
        type: "select",
        defaultValue: "disable",
        options: [
          { key: "disable", label: "Disable Jellyfin access (reversible)", value: "disable" },
          { key: "delete", label: "Delete media accounts", value: "delete" },
        ],
        help: "What happens when a guest pass expires.",
      },
      {
        key: "lifecycle.kick_delete_seerr",
        label: "Kick Deletes Seerr User",
        type: "toggle",
        defaultValue: true,
        help: "Also delete the Seerr user (and their requests) when /kick runs.",
      },
    ],
  },
];

const STEP_COUNT = STEPS.length;
const SECRET_FIELD_KEYS = new Set(
  STEPS.flatMap((stepDef) =>
    stepDef.fields.filter((field) => field.type === "password").map((field) => field.key),
  ),
);
const FIELD_BY_KEY = new Map(
  STEPS.flatMap((stepDef) => stepDef.fields.map((field) => [field.key, field] as const)),
);

function fieldLabel(field: FieldDef): string {
  return translateRaw(`setup:fields.${field.key}.label`, { defaultValue: field.label });
}

function fieldLabelByKey(key: string): string {
  const field = FIELD_BY_KEY.get(key);
  return field ? fieldLabel(field) : key;
}

function fieldHelp(field: FieldDef, params: Record<string, unknown> = {}): string {
  return translateRaw(`setup:fields.${field.key}.help`, {
    defaultValue: field.help,
    ...params,
  });
}

function fieldPlaceholder(field: FieldDef, params: Record<string, unknown> = {}): string {
  if (!field.placeholder) return "";
  return translateRaw(`setup:fields.${field.key}.placeholder`, {
    defaultValue: field.placeholder,
    ...params,
  });
}

function fieldOptionLabel(
  field: FieldDef,
  option: FieldOptionDef,
  params: Record<string, unknown> = {},
): string {
  return translateRaw(`setup:fields.${field.key}.options.${option.key}`, {
    defaultValue: option.label,
    ...params,
  });
}

function normalizeStep(raw: unknown): number {
  const value = Number(raw);
  if (!Number.isFinite(value)) return 1;
  return Math.min(STEP_COUNT, Math.max(1, Math.trunc(value)));
}

function defaultFieldValue(field: FieldDef): unknown {
  if (field.defaultValue !== undefined) return field.defaultValue;
  if (field.type === "toggle") return false;
  if (field.type === "select" && field.options?.length) return field.options[0].value;
  return "";
}

function fieldEnvName(field: FieldDef): string | null {
  return field.envName || KEY_ENV[field.key] || null;
}

function isEmptyValue(value: unknown): boolean {
  if (value === null || value === undefined) return true;
  if (typeof value === "string") return value.trim() === "";
  if (Array.isArray(value)) return value.length === 0;
  return false;
}

interface ValidateContext {
  envSeeded?: string[];
  configuredSecrets?: string[];
  sources?: Record<string, string>;
}

function validateFields(
  fields: FieldDef[],
  values: Record<string, unknown>,
  context: ValidateContext = {},
): Record<string, string> {
  const envSeeded = context.envSeeded || [];
  const configuredSecrets = new Set(context.configuredSecrets || []);
  const sources = context.sources || {};
  const errors: Record<string, string> = {};
  for (const field of fields) {
    const value = values[field.key];
    const envName = fieldEnvName(field);
    const imported =
      sources[field.key] === "env" || Boolean(envName && envSeeded.includes(envName));
    const secret = field.type === "password" || SECRET_FIELD_KEYS.has(field.key);
    const configuredSecret = secret && configuredSecrets.has(field.key);
    const text = typeof value === "string" ? value.trim() : value;
    const empty = isEmptyValue(text);
    const label = fieldLabel(field);
    if (field.required && empty && !configuredSecret && !imported) {
      errors[field.key] = i18n.t("setup:validation.required", { label });
      continue;
    }
    if (field.type === "list" && typeof text === "string" && text) {
      const parts = parseCommaList(text, true);
      if (parts.some((item) => typeof item !== "number")) {
        errors[field.key] = i18n.t("setup:validation.numericIdList", { label });
      }
    }
    if (
      field.type === "number" &&
      text !== "" &&
      text !== null &&
      text !== undefined &&
      !/^-?\d+$/.test(String(text))
    ) {
      errors[field.key] = i18n.t("setup:validation.wholeNumber", { label });
    }
    if (
      typeof text === "string" &&
      text &&
      (field.key.endsWith(".url") || field.key === "wizarr.public_url")
    ) {
      try {
        const parsed = new URL(text);
        if (!["http:", "https:"].includes(parsed.protocol)) {
          errors[field.key] = i18n.t("setup:validation.httpUrl", { label });
        }
      } catch {
        errors[field.key] = i18n.t("setup:validation.validHttpUrl", { label });
      }
    }
  }
  return errors;
}

interface DiscoveredItem {
  id: string;
  name: string;
}

function extractDiscovered(raw: unknown): DiscoveredItem[] {
  if (!raw) return [];
  if (!Array.isArray(raw)) {
    if (typeof raw === "object") {
      const record = raw as Record<string, unknown>;
      for (const key of ["items", "results", "servers", "libraries"]) {
        if (key in record) return extractDiscovered(record[key]);
      }
    }
    return [];
  }
  const items: DiscoveredItem[] = [];
  for (const item of raw) {
    if (item && typeof item === "object") {
      const record = item as Record<string, unknown>;
      const rawId = record.id ?? record.server_id ?? record.library_id ?? record.value;
      if (rawId === undefined || rawId === null || String(rawId) === "") continue;
      const id = String(rawId);
      const rawName = record.name ?? record.title;
      const name = rawName === undefined || rawName === null ? "" : String(rawName).trim();
      items.push({ id, name: name && name !== id ? name : "" });
    } else if (item !== undefined && item !== null && String(item) !== "") {
      const id = String(item);
      items.push({ id, name: "" });
    }
  }
  return items;
}

function extractIds(raw: unknown): string[] {
  if (!raw) return [];
  if (Array.isArray(raw)) {
    return raw
      .map((item) => {
        if (item && typeof item === "object") {
          const record = item as Record<string, unknown>;
          const id = record.id ?? record.server_id ?? record.library_id ?? record.value;
          return id === undefined || id === null ? "" : String(id);
        }
        return String(item);
      })
      .filter(Boolean);
  }
  if (typeof raw === "object") {
    const record = raw as Record<string, unknown>;
    for (const key of ["items", "results", "servers", "libraries"]) {
      if (key in record) return extractIds(record[key]);
    }
  }
  return [];
}

export default function SetupPage() {
  const { t } = useTranslation("setup");
  const { pushToast } = useToast();
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [step, setStep] = useState(1);
  const [completedSteps, setCompletedSteps] = useState<number[]>([]);
  const [values, setValues] = useState<Record<string, unknown>>({});
  const [editedKeys, setEditedKeys] = useState<Set<string>>(() => new Set());
  const [configuredSecrets, setConfiguredSecrets] = useState<string[]>([]);
  const [maskedSecrets, setMaskedSecrets] = useState<Record<string, string>>({});
  const [sources, setSources] = useState<Record<string, string>>({});
  const [seeding, setSeeding] = useState<SeedingSummary>({});
  const [encryption, setEncryption] = useState<EncryptionStatus>({});
  const [checks, setChecks] = useState<unknown>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [saveStatus, setSaveStatus] = useState<"idle" | "dirty" | "saving" | "saved" | "error">("idle");
  const [finishing, setFinishing] = useState(false);
  const [finishError, setFinishError] = useState<string | null>(null);
  const [finished, setFinished] = useState(false);
  const [legacyCleared, setLegacyCleared] = useState(false);
  const [keyCandidate, setKeyCandidate] = useState<string | null>(null);
  const [discoveredServers, setDiscoveredServers] = useState<DiscoveredItem[]>([]);
  const [discoveredLibraries, setDiscoveredLibraries] = useState<DiscoveredItem[]>([]);
  const [selectedServerIds, setSelectedServerIds] = useState<string[]>([]);
  const [selectedLibraryIds, setSelectedLibraryIds] = useState<string[]>([]);
  const [discoverError, setDiscoverError] = useState<string | null>(null);
  const [wizarrVerified, setWizarrVerified] = useState(false);
  const [discordCheck, setDiscordCheck] = useState<Record<string, unknown> | null>(null);
  const location = useLocation();

  const hydrated = useRef(false);
  const initialValues = useRef<Record<string, unknown>>({});
  const lastSaved = useRef("");
  const saveTimer = useRef<number | null>(null);
  const discoverJob = useJob();

  const loadState = useCallback(async (showSpinner = true) => {
    if (showSpinner) setLoading(true);
    try {
      const state: SetupState = await api.getSetupState();
      const navState = location.state as { step?: unknown } | null;
      const queryStep = new URLSearchParams(location.search).get("step");
      const requestedStep =
        navState && navState.step !== undefined ? navState.step : queryStep;
      const nextStep = normalizeStep(requestedStep ?? state.step);
      const draft =
        state.draft && typeof state.draft === "object" && !Array.isArray(state.draft)
          ? { ...(state.draft as Record<string, unknown>) }
          : {};
      const configured = Array.isArray(state.configured_secrets)
        ? state.configured_secrets.map(String)
        : [];
      const masks =
        state.masked_secrets &&
        typeof state.masked_secrets === "object" &&
        !Array.isArray(state.masked_secrets)
          ? (state.masked_secrets as Record<string, string>)
          : {};
      const nextSources =
        state.sources && typeof state.sources === "object" && !Array.isArray(state.sources)
          ? (state.sources as Record<string, string>)
          : {};
      initialValues.current = { ...draft };
      lastSaved.current = JSON.stringify({ step: nextStep, values: {} });
      setStep(nextStep);
      setCompletedSteps(Array.isArray(state.completed_steps) ? state.completed_steps : []);
      setValues(draft);
      setEditedKeys(new Set());
      setConfiguredSecrets(configured);
      setMaskedSecrets(masks);
      setSources(nextSources);
      setSeeding(state.seeding_summary || {});
      setEncryption(state.encryption_status || {});
      setChecks(state.checks ?? null);
      setFieldErrors({});
      setWizarrVerified(false);
      setDiscoverError(null);
      setDiscoveredServers([]);
      setDiscoveredLibraries([]);
      setSelectedServerIds([]);
      setSelectedLibraryIds([]);
      hydrated.current = true;
      setSaveStatus("idle");
      setLoadError(null);
      setLegacyCleared(false);
    } catch (caught) {
      setLoadError(errorToMessage(caught));
    } finally {
      if (showSpinner) setLoading(false);
    }
  }, [location.search, location.state]);

  useEffect(() => {
    void loadState();
    return () => {
      if (saveTimer.current) window.clearTimeout(saveTimer.current);
    };
  }, [loadState]);

  const draftValues = useMemo(() => {
    const payload: Record<string, unknown> = {};
    for (const key of editedKeys) {
      if (!(key in values)) continue;
      const value = values[key];
      if (SECRET_FIELD_KEYS.has(key) && isEmptyValue(value)) continue;
      payload[key] = value;
    }
    return payload;
  }, [editedKeys, values]);

  const signature = useMemo(
    () => JSON.stringify({ step, values: draftValues }),
    [step, draftValues],
  );

  useEffect(() => {
    if (!hydrated.current || finished) return;
    if (signature === lastSaved.current) {
      setSaveStatus((current) =>
        current === "dirty" || current === "error" ? "idle" : current,
      );
      return;
    }
    setSaveStatus("dirty");
    if (saveTimer.current) window.clearTimeout(saveTimer.current);
    const pendingSignature = signature;
    const pendingStep = step;
    const pendingValues = draftValues;
    saveTimer.current = window.setTimeout(async () => {
      setSaveStatus("saving");
      try {
        await api.saveSetupDraft(pendingStep, pendingValues);
        lastSaved.current = pendingSignature;
        setSaveStatus("saved");
      } catch {
        setSaveStatus("error");
      }
    }, 600);
    return () => {
      if (saveTimer.current) window.clearTimeout(saveTimer.current);
    };
  }, [signature, step, draftValues, finished]);

  const envSeeded = useMemo(
    () => (Array.isArray(seeding.env_seeded) ? seeding.env_seeded.map(String) : []),
    [seeding],
  );
  const legacyCompat = Boolean(seeding.legacy_hide_compat);
  const currentStep = STEPS.find((item) => item.id === step) || STEPS[0];
  const stepTitles: Record<number, string> = {
    1: t("steps.1.title"),
    2: t("steps.2.title"),
    3: t("steps.3.title"),
    4: t("steps.4.title"),
    5: t("steps.5.title"),
    6: t("steps.6.title"),
    7: t("steps.7.title"),
    8: t("steps.8.title"),
  };
  const stepSubtitles: Record<number, string> = {
    1: t("steps.1.subtitle"),
    2: t("steps.2.subtitle"),
    3: t("steps.3.subtitle"),
    4: t("steps.4.subtitle"),
    5: t("steps.5.subtitle"),
    6: t("steps.6.subtitle"),
    7: t("steps.7.subtitle"),
    8: t("steps.8.subtitle"),
  };
  const testJobLabels: Record<string, string> = {
    test_wizarr: t("testJobs.wizarr"),
    test_jellyfin: t("testJobs.jellyfin"),
    test_seerr: t("testJobs.seerr"),
    test_questorr: t("testJobs.questorr"),
  };
  const fieldParams = {
    command: "/invite",
    action: t("discovery.scanAction"),
    event: "member.role_lost",
    suspend: "/suspend",
    guestpass: "/guestpass",
  };

  const setField = (key: string, value: unknown) => {
    if (key === "wizarr.url" || key === "wizarr.api_key") {
      setWizarrVerified(false);
    }
    setValues((current) => ({ ...current, [key]: value }));
    setEditedKeys((current) => {
      const next = new Set(current);
      if (SECRET_FIELD_KEYS.has(key) && isEmptyValue(value)) {
        next.delete(key);
      } else {
        next.add(key);
      }
      return next;
    });
    setFieldErrors((current) => {
      const next = { ...current };
      delete next[key];
      return next;
    });
  };

  const validateStep = (targetStep: number): boolean => {
    const def = STEPS.find((item) => item.id === targetStep);
    if (!def) return true;
    const errors = validateFields(def.fields, values, {
      envSeeded,
      configuredSecrets,
      sources,
    });
    setFieldErrors(errors);
    return Object.keys(errors).length === 0;
  };

  const goNext = () => {
    if (!validateStep(step)) {
      pushToast(t("toast.fixFieldsBeforeContinuing"), "error");
      return;
    }
    setCompletedSteps((current) => (current.includes(step) ? current : [...current, step]));
    setFieldErrors({});
    setStep((current) => Math.min(STEP_COUNT, current + 1));
  };

  const goBack = () => {
    setFieldErrors({});
    setStep((current) => Math.max(1, current - 1));
  };

  const jumpToStep = (target: number) => {
    setFieldErrors({});
    setStep(Math.min(STEP_COUNT, Math.max(1, target)));
  };

  const handleDiscordCheckComplete = (completedJob: JobRecord) => {
    const raw = completedJob.result;
    const result: Record<string, unknown> =
      raw && typeof raw === "object" && !Array.isArray(raw)
        ? { ...(raw as Record<string, unknown>) }
        : {};
    if (typeof result.ok !== "boolean") {
      result.ok = completedJob.status === "done";
    }
    if (!result.error && completedJob.error) {
      result.error = completedJob.error;
    }
    setDiscordCheck(result);
  };

  const finishSetup = async () => {
    if (!validateStep(STEP_COUNT)) {
      pushToast(t("toast.fixFieldsBeforeFinishing"), "error");
      return;
    }
    setFinishing(true);
    setFinishError(null);
    try {
      const finalValues = draftValues;
      await api.saveSetupDraft(STEP_COUNT, finalValues);
      lastSaved.current = JSON.stringify({ step: STEP_COUNT, values: finalValues });
      setSaveStatus("saved");
      await api.finishSetup();
      setFinished(true);
      setCompletedSteps((current) =>
        current.includes(STEP_COUNT) ? current : [...current, STEP_COUNT],
      );
      pushToast(t("toast.setupComplete"), "success");
    } catch (caught) {
      const message = errorToMessage(caught);
      setFinishError(message);
      pushToast(message, "error");
    } finally {
      setFinishing(false);
    }
  };

  const clearLegacyCompat = async () => {
    try {
      await api.bulkUpdateSettings({ "legacy.hide_channels_after_onboarding": [] });
      setLegacyCleared(true);
      setSeeding((current) => ({ ...current, legacy_hide_compat: false }));
      pushToast(t("toast.switchedToRoleBased"), "success");
    } catch (caught) {
      pushToast(errorToMessage(caught), "error");
    }
  };

  const applyDiscoverSelection = () => {
    if (selectedServerIds.length > 0) {
      setField("wizarr.server_ids", selectedServerIds.join(", "));
    }
    if (selectedLibraryIds.length > 0) {
      setField("wizarr.library_ids", selectedLibraryIds.join(", "));
    }
    pushToast(t("toast.discoverySelectionApplied"), "success");
  };

  const clearDiscovery = () => {
    setDiscoveredServers([]);
    setDiscoveredLibraries([]);
    setSelectedServerIds([]);
    setSelectedLibraryIds([]);
  };

  const runDiscover = async () => {
    try {
      const job: JobRecord = await discoverJob.runJob("discover_wizarr_servers", null);
      const result = (job.result || {}) as Record<string, unknown>;
      if (job.status === "failed" || result.ok === false) {
        const message = String(job.error || result.error || t("discovery.failed"));
        setDiscoverError(message);
        clearDiscovery();
        pushToast(message, "error");
        return;
      }
      const serversRaw = Array.isArray(result.servers)
        ? result.servers
        : Array.isArray(job.result)
          ? job.result
          : [];
      const librariesRaw = Array.isArray(result.libraries) ? result.libraries : [];
      setDiscoveredServers(extractDiscovered(serversRaw));
      setDiscoveredLibraries(extractDiscovered(librariesRaw));
      setSelectedServerIds(extractIds(serversRaw));
      setSelectedLibraryIds(extractIds(librariesRaw));
      setDiscoverError(null);
      pushToast(t("toast.discoveryFinished"), "success");
    } catch (caught) {
      const message = errorToMessage(caught) || t("discovery.failed");
      setDiscoverError(message);
      clearDiscovery();
      pushToast(message, "error");
    }
  };

  if (loading) {
    return (
      <div className="page">
        <div className="card">
          <div className="spinner" aria-hidden="true" />
          <p>{t("loading.setup")}</p>
        </div>
      </div>
    );
  }

  if (loadError && !hydrated.current) {
    return (
      <div className="page">
        <div className="banner banner-error" role="alert">
          <span>{loadError}</span>
          <button type="button" className="btn btn-secondary" onClick={() => void loadState()}>
            {t("actions.retry")}
          </button>
        </div>
      </div>
    );
  }

  const wizarrReady =
    wizarrVerified || Boolean(String(values["wizarr.server_ids"] || "").trim());

  const toggleId = (list: string[], id: string, setter: (next: string[]) => void) => {
    setter(list.includes(id) ? list.filter((item) => item !== id) : [...list, id]);
  };

  const saveLabel =
    saveStatus === "saving"
      ? t("save.saving")
      : saveStatus === "saved"
        ? t("save.saved")
        : saveStatus === "dirty"
          ? t("save.dirty")
          : saveStatus === "error"
            ? t("save.error")
            : t("save.idle");

  return (
    <div className="page setup-page">
      <div className="page-header">
        <div>
          <p className="eyebrow">{t("header.eyebrow")}</p>
          <h1>{t("header.title")}</h1>
          <p className="muted">
            {t("header.stepProgress", {
              step,
              total: STEP_COUNT,
              title: stepTitles[step] ?? "",
            })}
          </p>
        </div>
        <span
          className={`badge save-indicator save-${saveStatus}`}
          data-testid="save-status"
          role="status"
        >
          {saveLabel}
        </span>
      </div>

      <div className="wizard-progress">
        <div className="progress" aria-hidden="true">
          <div
            className="progress-bar"
            style={{ width: `${Math.round((step / STEP_COUNT) * 100)}%` }}
          />
        </div>
        <div className="step-pills" role="navigation" aria-label={t("nav.stepsAria")}>
          {STEPS.map((item) => {
            const done = completedSteps.includes(item.id) && item.id !== step;
            return (
              <button
                key={item.id}
                type="button"
                className={`step-pill ${item.id === step ? "step-pill-active" : ""} ${done ? "step-pill-done" : ""}`}
                onClick={() => jumpToStep(item.id)}
                aria-current={item.id === step ? "step" : undefined}
              >
                <span className="step-number">{done ? "✓" : item.id}</span>
                <span className="step-name">{stepTitles[item.id]}</span>
              </button>
            );
          })}
        </div>
      </div>

      {finished ? (
        <div className="card success-card" role="status">
          <h2>{t("finish.title")}</h2>
          <p>{t("finish.description")}</p>
          <div className="button-row">
            <Link className="btn btn-primary" to="/">
              {t("finish.goToDashboard")}
            </Link>
            <Link className="btn btn-secondary" to="/webhooks">
              {t("finish.configureWebhooks")}
            </Link>
          </div>
        </div>
      ) : (
        <section className="card wizard-card" aria-labelledby="wizard-step-title">
          <h2 id="wizard-step-title">{stepTitles[step]}</h2>
          <p className="muted">{stepSubtitles[step]}</p>

          {checks !== null && checks !== undefined && (
            <div className="checks-card">
              <h3>{t("checksCard.title")}</h3>
              {Array.isArray(checks) ? (
                <ul>
                  {(checks as Array<Record<string, unknown>>).map((check, index) => {
                    const checkName = typeof check.name === "string" ? check.name : "";
                    const rawLabel =
                      typeof check.label === "string" && check.label
                        ? check.label
                        : checkName || t("checksCard.fallbackLabel");
                    const label =
                      checkName === "configuration" || checkName === "encryption"
                        ? translateRaw(`setup:checks.${checkName}.label`, {
                            defaultValue: rawLabel,
                          })
                        : rawLabel;
                    const rawStatus = String(check.status || check.ok || "");
                    const status =
                      rawStatus === "ok"
                        ? t("status.ok")
                        : rawStatus === "error"
                          ? t("status.error")
                          : rawStatus === "warning"
                            ? t("status.warning")
                            : rawStatus;
                    let detail = check.detail ? String(check.detail) : "";
                    if (
                      detail &&
                      (check.ok === true || check.status === "ok") &&
                      (checkName === "configuration" || checkName === "encryption")
                    ) {
                      detail = translateRaw(`setup:checks.${checkName}.detail`, {
                        defaultValue: detail,
                      });
                    }
                    return (
                      <li key={index}>
                        {detail
                          ? t("checksCard.itemWithDetail", { label, status, detail })
                          : t("checksCard.item", { label, status })}
                      </li>
                    );
                  })}
                </ul>
              ) : typeof checks === "object" ? (
                <pre className="code-block">{JSON.stringify(checks, null, 2)}</pre>
              ) : (
                <p>{String(checks)}</p>
              )}
            </div>
          )}

          {step === 1 && (
            <div className="wizard-step-content">
              <div className="grid grid-two">
                <div className="info-card">
                  <h3>{t("encryption.heading")}</h3>
                  {encryption.enabled ? (
                    <p>
                      <span className="badge badge-success">{t("encryption.enabledBadge")}</span>{" "}
                      {t("encryption.enabledDetail")}
                    </p>
                  ) : (
                    <div className="banner banner-warn">
                      <div>
                        <strong>{t("encryption.offTitle")}</strong>{" "}
                        {t("encryption.offDetail", {
                          variable: "USHERR_ENCRYPTION_KEY",
                          file: ".env",
                        })}
                      </div>
                    </div>
                  )}
                  <p className="muted">
                    {t("encryption.keyConfigured", {
                      value: encryption.key_configured ? t("values.yes") : t("values.no"),
                    })}
                    {" · "}
                    {t("encryption.plaintextSecrets", {
                      value: String(Number(encryption.plaintext_secrets ?? 0)),
                    })}
                    {" · "}
                    {t("encryption.encryptedSecrets", {
                      value: String(Number(encryption.encrypted_secrets ?? 0)),
                    })}
                  </p>
                  <div className="button-row">
                    <button
                      type="button"
                      className="btn btn-secondary"
                      onClick={() => setKeyCandidate(generateKeyCandidate())}
                    >
                      {t("encryption.generateKey")}
                    </button>
                    <JobActionButton
                      kind="apply_encryption"
                      label={t("encryption.apply")}
                      disabled={
                        !encryption.enabled || Number(encryption.plaintext_secrets ?? 0) === 0
                      }
                      onComplete={() => void loadState(false)}
                    />
                  </div>
                  {keyCandidate && (
                    <div className="key-candidate">
                      <p className="help-text">
                        {t("encryption.keyHelp", {
                          file: ".env",
                          variable: "USHERR_ENCRYPTION_KEY=…",
                        })}
                      </p>
                      <code data-testid="key-candidate">{keyCandidate}</code>
                      <button
                        type="button"
                        className="btn btn-secondary btn-small"
                        onClick={() => {
                          if (navigator.clipboard) {
                            void navigator.clipboard.writeText(keyCandidate);
                            pushToast(t("toast.keyCandidateCopied"), "success");
                          }
                        }}
                      >
                        {t("actions.copy")}
                      </button>
                    </div>
                  )}
                </div>

                <div className="info-card">
                  <h3>{t("data.title")}</h3>
                  <p className="muted">
                    {t("data.directoryPrefix", { dataDir: "DATA_DIR", defaultDir: "/data" })}{" "}
                    <strong>
                      <a
                        href="https://en.wikipedia.org/wiki/8701"
                        target="_blank"
                        rel="noreferrer"
                      >
                        8701
                      </a>
                    </strong>{" "}
                    {t("data.directorySuffix", { envVar: "WEB_UI_PORT" })}
                  </p>
                  <h4>{t("data.envImportTitle")}</h4>
                  {envSeeded.length > 0 ? (
                    <p>{t("data.seededFromEnv", { variables: envSeeded.join(", ") })}</p>
                  ) : (
                    <p className="muted">{t("data.noEnvSeeded")}</p>
                  )}
                  {legacyCompat && (
                    <div className="banner banner-warn">
                      <div>
                        <strong>{t("data.legacyDetectedTitle")}</strong>{" "}
                        {t("data.legacyDetectedDetail", { variable: "HIDE_INVITE_CHANNEL" })}
                      </div>
                    </div>
                  )}
                </div>
              </div>
            </div>
          )}

          {step === 2 && (
            <div className="wizard-step-content">
              <div className="info-card">
                <h3>{t("discord.title")}</h3>
                <ol className="checklist">
                  <li>{t("discord.steps.createApplication", { app: "usherr" })}</li>
                  <li>
                    {t("discord.steps.copyToken", {
                      app: "usherr",
                      field: fieldLabelByKey("discord.token"),
                    })}
                  </li>
                  <li>
                    {t("discord.steps.inviteBot", {
                      botScope: "bot",
                      commandsScope: "applications.commands",
                      manageRoles: "Manage Roles",
                      kickMembers: "Kick Members",
                      viewChannels: "View Channels",
                      sendMessages: "Send Messages",
                      manageChannels: "Manage Channels",
                    })}
                  </li>
                  <li>{t("discord.steps.enableIntent")}</li>
                  <li>{t("discord.steps.runCheck")}</li>
                </ol>
              </div>
              <div className="info-card">
                <h3>{t("discord.permissionsTitle")}</h3>
                <ul className="checklist">
                  <li>{t("discord.permissions.membersIntent")}</li>
                  <li>
                    {t("discord.permissions.invite", {
                      manageRoles: "Manage Roles",
                      kickMembers: "Kick Members",
                      viewChannels: "View Channels",
                      sendMessages: "Send Messages",
                    })}
                  </li>
                  <li>{t("discord.permissions.roleHierarchy")}</li>
                </ul>
              </div>
              <div className="info-card">
                <h3>{t("guildCheck.title")}</h3>
                <p className="help-text">{t("guildCheck.help")}</p>
                <div className="button-row">
                  <JobActionButton
                    kind="check_discord_guild"
                    label={t("guildCheck.action")}
                    successMessage={t("guildCheck.success")}
                    inlineError={false}
                    onComplete={handleDiscordCheckComplete}
                  />
                </div>
                {discordCheck && discordCheck.ok === false && (
                  <div className="banner banner-error" role="alert">
                    <div>
                      <strong>{t("guildCheck.failedTitle")}</strong>{" "}
                      {String(
                        discordCheck.error ||
                          discordCheck.detail ||
                          t("guildCheck.unknownError"),
                      )}
                    </div>
                  </div>
                )}
                {discordCheck &&
                  Array.isArray(discordCheck.checks) &&
                  (discordCheck.checks as Array<Record<string, unknown>>).length > 0 && (
                    <ul className="checklist" aria-label={t("guildCheck.resultsAria")}>
                      {(discordCheck.checks as Array<Record<string, unknown>>).map(
                        (check, index) => {
                          const passed = Boolean(check.ok);
                          return (
                            <li key={`discord-check-${index}`}>
                              <span
                                className={`badge ${passed ? "badge-success" : "badge-danger"}`}
                              >
                                {passed ? t("guildCheck.pass") : t("guildCheck.fail")}
                              </span>{" "}
                              <strong>
                                {String(check.label || t("guildCheck.checkFallback"))}
                              </strong>
                              {check.detail ? <> — {String(check.detail)}</> : null}
                            </li>
                          );
                        },
                      )}
                    </ul>
                  )}
                {discordCheck &&
                  typeof discordCheck.invite_url === "string" &&
                  discordCheck.invite_url && (
                    <p>
                      <a
                        className="btn btn-primary"
                        href={discordCheck.invite_url}
                        target="_blank"
                        rel="noreferrer"
                      >
                        {t("guildCheck.inviteLink")}
                      </a>
                    </p>
                  )}
              </div>
            </div>
          )}

          {step === 3 && (
            <div className="wizard-step-content">
              <div className="info-card">
                <h3>{t("roleSwap.title")}</h3>
                <div className="role-flow" aria-label={t("roleSwap.flowAria")}>
                  <div className="role-node">
                    <strong>{t("roleSwap.step1.title")}</strong>
                    <span>{t("roleSwap.step1.detail")}</span>
                  </div>
                  <span className="role-arrow" aria-hidden="true">→</span>
                  <div className="role-node">
                    <strong>{t("roleSwap.step2.title")}</strong>
                    <span>{t("roleSwap.step2.detail")}</span>
                  </div>
                  <span className="role-arrow" aria-hidden="true">→</span>
                  <div className="role-node">
                    <strong>{t("roleSwap.step3.title")}</strong>
                    <span>{t("roleSwap.step3.detail")}</span>
                  </div>
                </div>
                <p className="help-text">{t("roleSwap.help")}</p>
              </div>
              {(legacyCompat || !legacyCleared) && legacyCompat && (
                <div className="banner banner-warn legacy-card">
                  <div>{t("roleSwap.legacyCard")}</div>
                  <button
                    type="button"
                    className="btn btn-primary"
                    onClick={() => void clearLegacyCompat()}
                    disabled={legacyCleared}
                  >
                    {t("roleSwap.switchAction")}
                  </button>
                </div>
              )}
            </div>
          )}

          {step === 5 && (
            <div className="wizard-step-content">
              <div className="info-card">
                <h3>{t("discovery.title")}</h3>
                <p className="help-text">{t("discovery.help")}</p>
                {!wizarrReady && (
                  <div className="banner banner-warn" role="status">
                    <div>
                      <strong>{t("discovery.notConfirmedTitle")}</strong>{" "}
                      {t("discovery.notConfirmedDetail")}
                    </div>
                    <button
                      type="button"
                      className="btn btn-secondary btn-small"
                      onClick={() => jumpToStep(4)}
                    >
                      {t("discovery.goToConnection")}
                    </button>
                  </div>
                )}
                {wizarrReady && (
                  <p>
                    <span className="badge badge-success">{t("discovery.verified")}</span>
                  </p>
                )}
                <div className="button-row">
                  <button
                    type="button"
                    className="btn btn-primary"
                    onClick={() => void runDiscover()}
                    disabled={!wizarrReady || discoverJob.running}
                  >
                    {discoverJob.running ? t("discovery.scanning") : t("discovery.scanAction")}
                  </button>
                  {discoverJob.running && (
                    <span className="job-status">{t("discovery.running")}</span>
                  )}
                </div>
                {discoverError && (
                  <div className="banner banner-error" role="alert">
                    <div>
                      <strong>{t("discovery.failedTitle")}</strong> {discoverError}
                      <p className="help-text">{t("discovery.authErrorHelp")}</p>
                    </div>
                  </div>
                )}
                {(discoveredServers.length > 0 || discoveredLibraries.length > 0) && (
                  <div className="discover-results">
                    {discoveredServers.length > 0 && (
                      <div>
                        <h4>{t("discovery.servers")}</h4>
                        {discoveredServers.map((item) => (
                          <label key={`server-${item.id}`} className="checkbox-row">
                            <input
                              type="checkbox"
                              checked={selectedServerIds.includes(item.id)}
                              onChange={() =>
                                toggleId(selectedServerIds, item.id, setSelectedServerIds)
                              }
                            />
                            {item.name ? (
                              <>
                                <span className="mono">{item.id}</span>{" "}
                                <span>{item.name}</span>
                              </>
                            ) : (
                              <span>{t("discovery.serverFallback", { id: item.id })}</span>
                            )}
                          </label>
                        ))}
                      </div>
                    )}
                    {discoveredLibraries.length > 0 && (
                      <div>
                        <h4>{t("discovery.libraries")}</h4>
                        {discoveredLibraries.map((item) => (
                          <label key={`library-${item.id}`} className="checkbox-row">
                            <input
                              type="checkbox"
                              checked={selectedLibraryIds.includes(item.id)}
                              onChange={() =>
                                toggleId(selectedLibraryIds, item.id, setSelectedLibraryIds)
                              }
                            />
                            {item.name ? (
                              <>
                                <span className="mono">{item.id}</span>{" "}
                                <span>{item.name}</span>
                              </>
                            ) : (
                              <span>{t("discovery.libraryFallback", { id: item.id })}</span>
                            )}
                          </label>
                        ))}
                      </div>
                    )}
                    <button
                      type="button"
                      className="btn btn-secondary"
                      onClick={applyDiscoverSelection}
                    >
                      {t("discovery.applySelection")}
                    </button>
                  </div>
                )}
              </div>
            </div>
          )}

          {currentStep.fields.length > 0 && (
            <div className="wizard-fields">
              {currentStep.fields.map((field) => {
                const envName = fieldEnvName(field);
                const imported = sources[field.key] === "env";
                const configuredSecret =
                  field.type === "password" && configuredSecrets.includes(field.key);
                const secretMask = maskedSecrets[field.key];
                const id = `setup-${field.key}`;
                const raw = values[field.key];
                const displayValue =
                  raw === undefined || raw === null
                    ? field.type === "select" &&
                      raw === null &&
                      field.options?.some((option) => option.value === "null")
                      ? "null"
                      : field.type === "toggle"
                        ? Boolean(defaultFieldValue(field))
                        : String(defaultFieldValue(field))
                    : raw;
                const error = fieldErrors[field.key];
                const localizedLabel = fieldLabel(field);
                const localizedHelp = fieldHelp(field, fieldParams);
                const localizedPlaceholder = fieldPlaceholder(field, fieldParams);
                return (
                  <div className="card setting-card" key={field.key} data-field-key={field.key}>
                    <div className="setting-header">
                      <label className="setting-label" htmlFor={id}>
                        {localizedLabel}
                        {field.required && (
                          <span className="required-mark" aria-label={t("aria.required")}>
                            {" "}
                            *
                          </span>
                        )}
                      </label>
                      <div className="badge-row">
                        {imported && (
                          <span className="badge badge-env">
                            {t("badges.importedFromEnv")}
                            {envName && (
                              <>
                                {" · "}
                                <span className="mono">{envName}</span>
                              </>
                            )}
                          </span>
                        )}
                        {configuredSecret && (
                          <>
                            <span className="badge badge-muted">{t("badges.configured")}</span>
                            {secretMask && (
                              <span className="badge badge-muted mono">{secretMask}</span>
                            )}
                          </>
                        )}
                      </div>
                    </div>
                    {field.type === "toggle" ? (
                      <label className="switch-row" htmlFor={id}>
                        <input
                          id={id}
                          type="checkbox"
                          checked={Boolean(displayValue)}
                          onChange={(event) => setField(field.key, event.target.checked)}
                        />
                        <span className="switch-track" aria-hidden="true" />
                        <span>
                          {Boolean(displayValue) ? t("toggle.enabled") : t("toggle.disabled")}
                        </span>
                      </label>
                    ) : field.type === "select" ? (
                      <select
                        id={id}
                        className="input"
                        value={String(displayValue)}
                        onChange={(event) => setField(field.key, event.target.value)}
                      >
                        {(field.options || []).map((option) => (
                          <option key={option.value} value={option.value}>
                            {fieldOptionLabel(field, option, fieldParams)}
                          </option>
                        ))}
                      </select>
                    ) : (
                      <input
                        id={id}
                        className="input"
                        type={
                          field.type === "password"
                            ? "password"
                            : field.type === "number"
                              ? "number"
                              : "text"
                        }
                        value={String(displayValue)}
                        placeholder={
                          configuredSecret
                            ? secretMask || "••••••••"
                            : imported && String(displayValue) === ""
                              ? t("placeholder.importedFromEnv")
                              : localizedPlaceholder
                        }
                        onChange={(event) => setField(field.key, event.target.value)}
                        autoComplete="off"
                      />
                    )}
                    {field.type === "list" && String(displayValue) !== "" && (
                      <div className="chips">
                        {parseCommaList(String(displayValue), true).map((item, index) => (
                          <span className="chip" key={`${field.key}-${index}`}>
                            {String(item)}
                          </span>
                        ))}
                      </div>
                    )}
                    <p className="help-text">{localizedHelp}</p>
                    <p className="key-hint mono">{field.key}</p>
                    {error && (
                      <p className="field-error" role="alert">
                        {error}
                      </p>
                    )}
                  </div>
                );
              })}
            </div>
          )}

          {step === 8 && (
            <div className="info-card">
              <p className="help-text">
                {t("finishStep.webhooksPrefix")}{" "}
                <Link to="/webhooks">{t("finishStep.webhooksLink")}</Link>{" "}
                {t("finishStep.webhooksSuffix")}
              </p>
            </div>
          )}

          {currentStep.testJobs && currentStep.testJobs.length > 0 && (
            <div className="test-connection-row">
              <h3>{t("testJobs.title")}</h3>
              <div className="button-row">
                {currentStep.testJobs.map((job) => {
                  const jobLabel = testJobLabels[job.kind] ?? job.kind;
                  return (
                    <JobActionButton
                      key={job.kind}
                      kind={job.kind}
                      label={jobLabel}
                      successMessage={t("testJobs.succeeded", { label: jobLabel })}
                      onComplete={(completedJob) => {
                        if (
                          completedJob.kind === "test_wizarr" &&
                          completedJob.status === "done"
                        ) {
                          setWizarrVerified(true);
                          setDiscoverError(null);
                        }
                      }}
                    />
                  );
                })}
              </div>
            </div>
          )}

          {finishError && (
            <div className="banner banner-error" role="alert">
              <span>{finishError}</span>
            </div>
          )}

          <div className="wizard-actions">
            <button
              type="button"
              className="btn btn-secondary"
              onClick={goBack}
              disabled={step === 1 || finishing}
            >
              {t("actions.back")}
            </button>
            <div className="spacer" />
            {step < STEP_COUNT ? (
              <button type="button" className="btn btn-primary" onClick={goNext}>
                {t("actions.next")}
              </button>
            ) : (
              <button
                type="button"
                className="btn btn-primary btn-large"
                onClick={() => void finishSetup()}
                disabled={finishing}
              >
                {finishing ? t("actions.finishing") : t("actions.finish")}
              </button>
            )}
          </div>
        </section>
      )}
    </div>
  );
}
