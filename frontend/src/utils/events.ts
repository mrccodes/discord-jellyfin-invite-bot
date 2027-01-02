import i18n from "../i18n";

export type WebhookEventGroup = "onboarding" | "lifecycle" | "membership";

export const EVENT_CATALOG: Array<{ name: string; group: WebhookEventGroup }> = [
  { name: "onboarding.requested", group: "onboarding" },
  { name: "invite.created", group: "onboarding" },
  { name: "invite.redeemed", group: "onboarding" },
  { name: "user.mapped", group: "onboarding" },
  { name: "user.suspended", group: "lifecycle" },
  { name: "user.unsuspended", group: "lifecycle" },
  { name: "user.kicked", group: "lifecycle" },
  { name: "user.guestpass.granted", group: "lifecycle" },
  { name: "user.guestpass.expired", group: "lifecycle" },
  { name: "user.blocklisted", group: "lifecycle" },
  { name: "user.unblocked", group: "lifecycle" },
  { name: "member.joined", group: "membership" },
  { name: "member.left", group: "membership" },
  { name: "member.role_lost", group: "membership" },
];

export function eventLabel(name: string): string {
  switch (name) {
    case "onboarding.requested":
      return i18n.t("webhooks:events.onboardingRequested");
    case "invite.created":
      return i18n.t("webhooks:events.inviteCreated");
    case "invite.redeemed":
      return i18n.t("webhooks:events.inviteRedeemed");
    case "user.mapped":
      return i18n.t("webhooks:events.userMapped");
    case "user.suspended":
      return i18n.t("webhooks:events.userSuspended");
    case "user.unsuspended":
      return i18n.t("webhooks:events.userUnsuspended");
    case "user.kicked":
      return i18n.t("webhooks:events.userKicked");
    case "user.guestpass.granted":
      return i18n.t("webhooks:events.guestpassGranted");
    case "user.guestpass.expired":
      return i18n.t("webhooks:events.guestpassExpired");
    case "user.blocklisted":
      return i18n.t("webhooks:events.userBlocklisted");
    case "user.unblocked":
      return i18n.t("webhooks:events.userUnblocked");
    case "member.joined":
      return i18n.t("webhooks:events.memberJoined");
    case "member.left":
      return i18n.t("webhooks:events.memberLeft");
    case "member.role_lost":
      return i18n.t("webhooks:events.memberRoleLost");
    default:
      return name;
  }
}

export function eventGroupLabel(group: WebhookEventGroup): string {
  switch (group) {
    case "onboarding":
      return i18n.t("webhooks:events.groups.onboarding");
    case "lifecycle":
      return i18n.t("webhooks:events.groups.lifecycle");
    case "membership":
      return i18n.t("webhooks:events.groups.membership");
    default:
      return group;
  }
}

export const ALL_EVENTS = "*";

export const SAMPLE_ENVELOPE = {
  id: "evt_01hxample",
  type: "onboarding.requested",
  created_at: "2026-01-01T12:00:00+00:00",
  data: {
    discord: {
      id: "123456789012345678",
      username: "alice",
      display_name: "Alice",
      roles: ["111111111111111111"],
    },
    guild_id: "987654321098765432",
    source: "command",
    guestpass: false,
    duration_seconds: null,
  },
};

function resolvePath(path: string, envelope: Record<string, unknown>): unknown {
  const parts = path.split(".").filter(Boolean);
  let current: unknown = envelope;
  if (parts[0] === "event") {
    current = envelope;
    parts.shift();
  } else if (parts[0] === "data") {
    current = envelope.data;
    parts.shift();
  }
  for (const part of parts) {
    if (Array.isArray(current) && /^\d+$/.test(part)) {
      const index = Number(part);
      current = index < current.length ? current[index] : undefined;
    } else if (current && typeof current === "object" && part in current) {
      current = (current as Record<string, unknown>)[part];
    } else {
      return "";
    }
  }
  return current === undefined || current === null ? "" : current;
}

const SINGLE_PLACEHOLDER = /^\$\{([^{}]+)\}$/;
const PLACEHOLDER = /\$\{([^{}]+)\}/g;

function renderValue(value: unknown, envelope: Record<string, unknown>): unknown {
  if (typeof value === "string") {
    const whole = value.match(SINGLE_PLACEHOLDER);
    if (whole) {
      return resolvePath(whole[1], envelope);
    }
    return value.replace(PLACEHOLDER, (_match, path: string) => {
      const resolved = resolvePath(path, envelope);
      if (typeof resolved === "string") return resolved;
      if (resolved === null || resolved === undefined) return "";
      if (typeof resolved === "object") return JSON.stringify(resolved);
      return String(resolved);
    });
  }
  if (Array.isArray(value)) return value.map((item) => renderValue(item, envelope));
  if (value && typeof value === "object") {
    const out: Record<string, unknown> = {};
    for (const [key, item] of Object.entries(value as Record<string, unknown>)) {
      out[key] = renderValue(item, envelope);
    }
    return out;
  }
  return value;
}

export interface TemplatePreview {
  ok: boolean;
  output: string;
  error?: string;
}

export function previewWebhookPayload(
  templateText: string,
  envelope: Record<string, unknown> = SAMPLE_ENVELOPE,
): TemplatePreview {
  const text = templateText.trim();
  if (!text) {
    return { ok: true, output: JSON.stringify(envelope, null, 2) };
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch {
    return { ok: false, output: "", error: i18n.t("webhooks:validation.payloadJson") };
  }
  return {
    ok: true,
    output: JSON.stringify(renderValue(parsed, envelope), null, 2),
  };
}
