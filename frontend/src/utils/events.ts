export const EVENT_CATALOG: Array<{ name: string; label: string; group: string }> = [
  { name: "onboarding.requested", label: "Onboarding requested (gate-capable)", group: "Onboarding" },
  { name: "invite.created", label: "Invite created", group: "Onboarding" },
  { name: "invite.redeemed", label: "Invite redeemed", group: "Onboarding" },
  { name: "user.mapped", label: "User mapped", group: "Onboarding" },
  { name: "user.suspended", label: "User suspended", group: "Lifecycle" },
  { name: "user.unsuspended", label: "User unsuspended", group: "Lifecycle" },
  { name: "user.kicked", label: "User kicked", group: "Lifecycle" },
  { name: "user.guestpass.granted", label: "Guest pass granted", group: "Lifecycle" },
  { name: "user.guestpass.expired", label: "Guest pass expired", group: "Lifecycle" },
  { name: "user.blocklisted", label: "User blocklisted", group: "Lifecycle" },
  { name: "user.unblocked", label: "User unblocked", group: "Lifecycle" },
  { name: "member.joined", label: "Member joined", group: "Membership" },
  { name: "member.left", label: "Member left", group: "Membership" },
  { name: "member.role_lost", label: "Watched role lost", group: "Membership" },
];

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
    return { ok: false, output: "", error: "Payload template must be valid JSON." };
  }
  return {
    ok: true,
    output: JSON.stringify(renderValue(parsed, envelope), null, 2),
  };
}
