# Webhooks & n8n recipes

usherr emits generic outbound HTTP webhooks for lifecycle events. It has **no native
VPN provider integrations**: automation such as n8n verifies eligibility, provisions
VPN accounts/peers/configs, pushes firewall rules, and returns DM content through
the gate response contract. Offboarding works the other way: usherr emits events
(kick, leave, role loss, suspension, guest-pass expiry) and your automation revokes
access.

## Managing hooks: the `/webhooks` page

All webhooks are managed in the Web UI at `/webhooks` — create, edit, enable/disable,
delete, send a test event, and inspect delivery history. Hooks are stored in the
database, not in a config file.

Each hook has these fields:

| Field | Default | Notes |
| --- | --- | --- |
| **Name** | required | Unique; letters, digits, `.`, `_`, `-` (`^[A-Za-z0-9._-]+$`). Used in delivery IDs and logs. |
| **Enabled** | on | Disabled hooks are skipped for new events. |
| **Events** | required | One or more event names from the catalog below, or `*` for all events. At least one is required. |
| **Method** | `POST` | One of `GET`, `POST`, `PUT`, `PATCH`. |
| **URL** | required | `http://` or `https://` URL. Supports `${ENV_VAR}` references. Prefer `https://`. |
| **Headers** | empty | Extra request headers (name → value). Values support `${ENV_VAR}` references. Secret values are encrypted individually when encryption is enabled. |
| **Signing secret** | none | Optional HMAC-SHA256 key. Supports `${ENV_VAR}` references; empty disables signing for this hook. Stored encrypted when encryption is enabled. |
| **Timeout (seconds)** | `20` | Per-attempt HTTP timeout (non-negative integer). |
| **Retries** | `5` | Additional attempts after the first; maximum attempts = `1 + retries` (non-negative integer). |
| **Gate** | off | Only meaningful for `onboarding.requested`: run inline before an invite is minted and parse the response relay contract. On other events a gate hook is treated as a normal async hook. |
| **Gate failure** | `block` | `block` or `continue`. Only relevant for gate hooks: abort onboarding or log and continue. |
| **Payload template** | default envelope | Optional custom JSON payload template with `${path}` placeholders (see below). Leave empty for the default JSON envelope. |

**Send test event** runs as a background job and records a delivery you can inspect
in the delivery history. The editor's sample preview renders your payload template
against a sample event envelope so you can check `${path}` placeholders before
saving.

An event is delivered to every **enabled** hook whose events include the type or
`*`. The delivery history shows status (`pending`, `delivering`, `gating`,
`delivered`, `failed`), attempts, HTTP status, last error, and a **Retry** action for
failed deliveries. Pending deliveries (and retried ones) are drained by the outbox
worker.

### `${ENV_VAR}` references vs `${path}` payload templates

These are two different mechanisms:

- **Environment references (`${ENV_VAR}`)** are available in the **URL**, **header
  values**, and **signing secret** only. `${NAME}` is replaced with the process
  environment variable `NAME` (for example from `.env`). An unknown variable is a
  configuration error (an empty value expands to an empty string). Environment
  variables are fixed when the container starts, so restart the container after
  changing `.env`.
- **Payload templating (`${path}`)** happens per event when rendering the payload
  template. It is **not** environment expansion. Placeholders are resolved against
  the event envelope (`event.*`, `data.*`, or root envelope keys). Secrets placed in
  a payload template are treated as template paths and resolve to an empty string
  (with a warning) — keep secrets in the URL, headers, or signing secret.

### Default payload

When the payload template is empty, the request body is the JSON envelope:

```json
{
  "id": "evt_9f1c...",
  "type": "user.mapped",
  "created_at": "2026-12-31T12:00:00+00:00",
  "data": { "...": "event-specific fields" }
}
```

### Custom payload rendering rules

- Strings are rendered recursively through the JSON structure.
- If a string is **exactly** one placeholder (`"${path}"`), the resolved value keeps
  its original type (boolean, number, list, object, `null`). `"${event.type}"`
  becomes a string; `"${data.guestpass}"` becomes a boolean;
  `"${data.discord.roles}"` becomes an array.
- If a placeholder is embedded in a larger string (`"user ${data.discord.id}"`),
  the value is converted to text: objects/arrays are JSON-encoded, `null` becomes
  `""`.
- A missing path resolves to `""` and logs a warning.
- Malformed placeholder syntax (unclosed `${`, invalid path characters) is rejected
  by validation. Paths use dot segments; `event.id`, `event.type`,
  `event.created_at`, and `data.*` are the supported forms (root envelope keys such
  as `id` also resolve).
- If the template is a plain string instead of a JSON structure, that string is the
  request body; structures are serialized as JSON.

Example template:

```json
{
  "event": "${event.type}",
  "discord_id": "${data.discord.id}",
  "username": "${data.discord.username}",
  "roles": "${data.discord.roles}",
  "source": "${data.source}",
  "guestpass": "${data.guestpass}",
  "duration_seconds": "${data.duration_seconds}"
}
```

Note that the example above targets `onboarding.requested`; fields not present on
other events resolve to `""`.

## Event catalog

Every event gets a unique ID `evt_<32 hex chars>` and a UTC ISO-8601 `created_at`.
Payloads contain Discord IDs as strings and never include API keys, tokens, or
passwords. Events are always recorded in the `events` table; they are delivered only
to matching hooks.

| Event | When | Key `data` fields |
| --- | --- | --- |
| `onboarding.requested` | Before minting an invite (self-serve `/invite`, admin `/invite @user`, auto-invite on join, `/guestpass` when an invite is needed). Gate-capable. Only recorded when at least one hook matches this event. | `discord` (`id`, `username`, `display_name`, `roles`), `guild_id`, `source` (`auto` \| `command` \| `admin` \| `guestpass`), `guestpass` (bool), `duration_seconds` (int for guestpass, otherwise `null`) |
| `invite.created` | New Wizarr invitation created, DM delivered, and stored | `discord`, `invite_id`, `invite_code`, `invite_url`, `source` |
| `invite.redeemed` | The poll, `/invite` handler, or join handler sees an invitation with `status=used` | `discord`, `invite_id`, `used_by` (raw Wizarr `used_by`: usually `<User N>` or a username; may be `null`) |
| `user.mapped` | Jellyfin → Seerr → Questorr chain completes, or `/link-existing` succeeds | `discord`, `jellyfin_user_id`, `jellyfin_username`, `seerr_user_id` (`jellyfin_*` are `""` for `/link-existing` when unknown) |
| `user.suspended` | `/suspend` applied or updated | `discord`, `jellyfin_user_id`, `until` (UTC ISO), `reason` |
| `user.unsuspended` | `/unsuspend`, or a suspension expires in the scheduler | `discord`, `jellyfin_user_id`, `until` (the suspension's `ends_at` or end time), `reason` |
| `user.kicked` | `/kick` completed (after all steps) | `discord`, `reason`, `steps` (list of `{name, ok, detail}`) |
| `user.guestpass.granted` | Guest pass created/updated, or a pending guest pass activates on redemption | `discord`, `jellyfin_user_id`, `expires_at`, `action` (`disable` \| `delete`); when awaiting redemption `jellyfin_user_id` and `expires_at` are `null` and `duration_seconds` is included |
| `user.guestpass.expired` | Active guest pass expires in the scheduler | `discord`, `jellyfin_user_id`, `expires_at`, `action` |
| `user.blocklisted` | `/kick` adds the blocklist entry | `discord`, `reason`, `by` (admin string) |
| `user.unblocked` | `/unblock` removed a blocklist entry | `discord`, `reason` (`""`), `by` |
| `member.joined` | Non-bot member joins the configured guild | `discord`, `guild_id` |
| `member.left` | Member leaves or is removed (including kicks/bans observed via the gateway); no media accounts are deleted automatically | `discord`, `guild_id` |
| `member.role_lost` | A role listed in watch roles is removed from a member | `discord`, `removed_roles` (list of role ID strings), `remaining_roles` (list of role ID strings) |

`discord` is an object `{"id": "...", "username": "...", "display_name": "...",
"roles": ["..."]}`. Events built from stored user rows (poll redemption, scheduler
expiry, kick/suspend notifications) carry `roles: []`; events built from a live
member carry their role ID strings. `guild_id` is a string (`""` if no guild is
configured).

Example `user.kicked` envelope (default payload):

```json
{
  "id": "evt_5d2b0f0c9a4e4e5f8a1b2c3d4e5f6a7b",
  "type": "user.kicked",
  "created_at": "2026-12-31T12:34:56+00:00",
  "data": {
    "discord": {
      "id": "123456789012345678",
      "username": "alice",
      "display_name": "Alice",
      "roles": []
    },
    "reason": "abuse",
    "steps": [
      {"name": "blocklist", "ok": true, "detail": ""},
      {"name": "wizarr_invitation", "ok": true, "detail": "no pending invitation"},
      {"name": "jellyfin", "ok": true, "detail": "deleted user abc"},
      {"name": "seerr", "ok": true, "detail": "deleted user 7"},
      {"name": "questorr", "ok": true, "detail": "deleted mapping"},
      {"name": "wizarr_user", "ok": true, "detail": "not resolvable"},
      {"name": "discord", "ok": true, "detail": ""},
      {"name": "state", "ok": true, "detail": ""}
    ]
  }
}
```

## Request format and headers

Every delivery is an HTTP request with the rendered payload as the UTF-8 body (a
default JSON envelope or the serialized custom payload).

| Header | Value |
| --- | --- |
| `Content-Type` | `application/json` by default; a hook header with the same name overrides it |
| `X-Usherr-Event` | Event type, e.g. `user.mapped` |
| `X-Usherr-Event-Id` | Event ID, e.g. `evt_...` (same for all hooks/deliveries of that event) |
| `X-Usherr-Delivery` | Delivery ID `dlv_<event id>_<hook name>`; stable across retries of the same event+hook |
| `X-Usherr-Attempt` | Attempt number as a decimal string, starting at `1` |
| `X-Usherr-Signature` | Only when the hook has a non-empty signing secret: `sha256=<lowercase hex HMAC-SHA256 of the exact request body bytes>` |

Hook-configured headers are sent as given; the `X-Usherr-*` headers above take
precedence over a hook header with the same name. `GET`/`POST`/`PUT`/`PATCH` are
allowed; the body is sent even for `GET` (use `POST` in practice).

### Verifying the signature

The HMAC is computed over the exact raw request body bytes with the hook signing
secret (UTF-8 encoded):

```python
import hashlib
import hmac


def verify_signature(secret: str, raw_body: bytes, header_value: str) -> bool:
    expected = "sha256=" + hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header_value)
```

Always verify against the raw bytes received, before JSON parsing or
re-serialisation, and use a constant-time comparison. A `2xx` response counts as
delivered; any other status, timeout, or network error is a failed attempt.

## Gate hooks (`onboarding.requested`)

Gate hooks run inline, in hook order, before an invite is created:

- Maximum attempts = `1 + retries` (default `retries: 5` → 6 attempts).
- After failed attempt *n*, usherr waits `2^n` seconds before the next attempt:
  `2s`, `4s`, `8s`, `16s`, `32s`, …
- All retries for a gate hook are bounded by a **60 second total budget** measured
  from the first attempt (request time and sleeps both count). A delay is only taken
  if elapsed + delay ≤ 60 seconds; otherwise retries stop and the hook fails. With
  defaults and fast failures this allows 5 attempts (2 + 4 + 8 + 16 = 30s of waits; a
  32s wait would exceed the budget).
- Each attempt uses the hook's timeout (default 20 seconds).
- The delivery is also recorded in the outbox for audit: the row starts as `gating`,
  is updated after each failed attempt (attempts, status, error, `next_attempt_at`),
  and ends `delivered` or `failed`.

Gate flow:

1. If no hook matches `onboarding.requested`, the event is not recorded and
   onboarding proceeds with no relay content.
2. Otherwise the event is recorded. Matching **non-gate** hooks are enqueued to the
   outbox for async delivery. Matching **gate** hooks run inline in hook order.
3. Each gate hook is sent with its rendered payload and the standard
   headers/signature.
4. On a `2xx` response the body is parsed for optional relay content (below).
5. On final failure:
   - `gate_failure: block` (default): the admin channel is notified
     (`⚠️ Onboarding gate '<hook>' failed (event evt_...): <error>`) and onboarding is
     aborted. No invite is created, no guest-pass state changes, and an existing
     pending invitation is preserved. Remaining gate hooks are not run. The invoking
     admin/member is told `Onboarding is temporarily unavailable — an admin has been
     notified.` Non-gate hooks for the same event that were already enqueued still
     deliver.
   - `gate_failure: continue`: the failure is logged and onboarding proceeds as if
     the hook succeeded; subsequent gate hooks still run and their relay content is
     still used.
6. If one gate hook fails with `continue` and a later gate hook fails with `block`,
   onboarding is blocked.

`onboarding.requested` is emitted only when an invite is about to be minted:
self-serve `/invite`, admin `/invite @user`, auto-invite on join, and `/guestpass`
when no Jellyfin account exists (including replacing a pending guest-pass invite).
It is **not** emitted for `/guestpass` on an existing Jellyfin account,
`/link-existing`, or any other command.

### Response relay contract

On a `2xx` gate response, usherr optionally parses a JSON object:

```json
{
  "dm_message": "Open WireGuard, import the attached profile, then finish your media invite below.",
  "dm_files": [
    {
      "filename": "usherr.conf",
      "content_base64": "W0ludGVyZmFjZV0K..."
    }
  ]
}
```

Rules and limits:

- Empty, non-JSON, or non-object bodies mean "no relay content" (non-JSON logs a
  warning). Unknown keys are ignored.
- `dm_message` must be a non-empty string; it is capped at 1900 characters (the DM
  itself is also capped at 1900 characters by Discord).
- `dm_files` must be a list of objects with string `filename` and string
  `content_base64`. Entries are ignored with a warning if:
  - `filename` is empty, `.` or `..`, contains `/`, `\`, or `..`, or contains a
    control character;
  - `content_base64` is invalid base64;
  - the file would push the total decoded size over **7 MiB**
    (`7 * 1024 * 1024` bytes). At most **5 files** are kept per response; extras are
    ignored with a warning.
- Response bodies are read up to a 12 MiB text cap (enough for a 7 MiB decoded file
  in base64 plus JSON overhead); larger responses are truncated and likely fail JSON
  parsing (ignored with a warning).
- Across multiple gate hooks for one onboarding, messages are joined with a blank
  line and files are merged in hook order, still capped at 5 files and 7 MiB decoded
  total across all of them; extras are ignored with a warning.
- usherr never fetches URLs or executes anything from the response; relay content is
  only attached to the user's DM.

### How relayed content is delivered

- When an invite is issued, the DM text starts with the relayed `dm_message`
  (if any), then the greeting, the invite link, single-use/expiry (and guest-pass
  clock) text, and instructions. Relayed `dm_files` are attached to that same DM.
- For `/guestpass` on an existing Jellyfin account, no invite is issued and no
  `onboarding.requested` gate runs, so no relay is collected there; the grant DM is
  the standard expiry message.
- If the invite DM cannot be delivered, the Wizarr invitation is deleted and the
  error is reported to the invoker (and admin channel where applicable); relayed
  files are not stored.

## Async hooks, retries, and the outbox

Non-gate deliveries are enqueued in `webhook_outbox` in the same transaction that
records the event, then delivered by the scheduler's outbox worker, which runs every
poll interval (default 30 seconds):

- The worker claims up to 50 due `pending` rows per sweep (`next_attempt_at` is null
  or ≤ now), marks them `delivering`, and sends them sequentially (one drain at a
  time, no duplicate claims).
- Maximum attempts = `1 + retries` (default 5 retries → 6 attempts total).
- On a failed non-final attempt, the next attempt is scheduled with exponential
  backoff: `15s`, `1m`, `5m`, `15m`, `1h` (the 1h delay is the cap for further
  attempts).
- `2xx` → `delivered`. Final failure → `failed` plus one admin-channel notice
  (`⚠️ Webhook '<hook>' failed permanently after N attempts (event evt_...): <error>`).
- Gate decisions are not repeated in the outbox: a gate hook's inline outcome is
  final (the outbox row is only an audit/attempt record).

### Persistence and restart recovery

- Pending, retried and due deliveries survive restarts in SQLite (`webhook_outbox`).
- On startup, interrupted rows are recovered before the scheduler starts:
  - rows left `delivering` (interrupted mid-send) are reset to `pending` and retried;
  - rows left `gating` (a gate interrupted by a restart) are marked `failed` with
    `last_error = "gate interrupted by restart"` and an admin-channel notice is
    posted;
  - `pending` rows resume on the next sweep.
- Outbox rows store the URL and headers as unexpanded templates (sensitive header
  values sealed when encryption is enabled), plus the rendered payload body.
  `${ENV_VAR}` references are expanded only in memory at send time. A hook's signing
  secret and timeout are read from the current hook record at delivery time, and the
  hook must still exist: if a row references a hook name that no longer exists, the
  row is marked `failed` (`unknown webhook hook: <name>`) with no delivery. Avoid
  removing or renaming hooks while deliveries are pending.
- Delivery IDs (`dlv_<event id>_<hook name>`) are stable across retries and restarts,
  enabling receiver-side idempotency. Delivery is at-least-once; do not rely on
  strict ordering between different events.

## n8n walkthrough (generic HTTP Request nodes)

usherr does not talk to any VPN system; n8n does. The examples below describe node
roles rather than exact UI labels, which vary between n8n versions or fork names.

### Onboarding (`onboarding.requested` gate → VPN profile in the invite DM)

Create a hook on `/webhooks`:

| Field | Value |
| --- | --- |
| Name | `vpn-onboard` |
| Events | `onboarding.requested` (or `*`) |
| URL | `https://n8n.example.com/webhook/usherr-onboard` (or `${N8N_WEBHOOK_BASE}/webhook/usherr-onboard`) |
| Method | `POST` |
| Headers | `Authorization: Bearer ${VPN_WEBHOOK_TOKEN}` |
| Signing secret | `${VPN_WEBHOOK_SECRET}` (or a literal secret, encrypted at rest) |
| Gate | On |
| Gate failure | `block` |
| Payload template | Leave empty for the default envelope |

Workflow:

1. **Webhook node** — `POST` on path `usherr-onboard`, responding with a **Respond
   to Webhook** node (not the default immediate acknowledgement, because the gate
   needs your JSON response). The gate has a timeout (default 20s) and a 60s retry
   budget, so keep provisioning fast.
2. **Optional verification** — check the `Authorization` header and/or the
   `X-Usherr-Signature` HMAC over the exact raw body (the body bytes usherr sent).
   If your n8n version's Webhook node only exposes parsed JSON, compute the HMAC on
   the raw body in a reverse proxy / API gateway, or rely on HTTPS plus the bearer
   token and treat signature verification as optional. Header names may arrive
   lowercased in n8n.
3. **Eligibility (IF/Switch node)** — inspect `data.discord.id`, `data.discord.roles`
   (role ID strings), `data.source`, `data.guestpass`, and `data.duration_seconds`.
   For example, skip VPN provisioning for guest passes or require a specific role ID
   from your own configuration. Returning a non-2xx response blocks onboarding (with
   the default `gate_failure: block`), so only fail here deliberately.
4. **Provision (HTTP Request nodes, or SSH/Execute Command)** — call your
   VPN/firewall API to create or replace the peer/config for `data.discord.id`. Make
   it idempotent (derive peer names from the Discord ID) because the gate may retry
   the same event; use the `X-Usherr-Delivery` header to deduplicate if needed.
5. **Build response (Code node)** — produce the relay JSON and return it from the
   Respond to Webhook node as JSON:

   ```js
   const config = "[Interface]\nPrivateKey = ...\n"; // generated WireGuard config
   return [
     {
       json: {
         dm_message:
           "Open WireGuard, import the attached profile, then finish your media invite below.",
         dm_files: [
           {
             filename: "usherr.conf",
             content_base64: Buffer.from(config, "utf8").toString("base64"),
           },
         ],
       },
     },
   ];
   ```

6. **Respond to Webhook** — return that JSON with status `200`. usherr DMs the
   `dm_message`, attaches the `dm_files`, and includes the Wizarr invite link in the
   same DM. If provisioning fails, let the request fail (or return non-2xx): the gate
   retries, then blocks the invite and alerts the admin channel; nothing is half
   provisioned from usherr's side.

If you also want an audit copy of every onboarding attempt without gating, add a
separate hook with **Gate off** on `onboarding.requested`; it is delivered
asynchronously from the outbox even when a gate blocks.

### Offboarding (kick, leave, role loss, suspension, guest-pass expiry)

Create a hook on `/webhooks`:

| Field | Value |
| --- | --- |
| Name | `vpn-offboard` |
| Events | `user.kicked`, `member.left`, `member.role_lost`, `user.suspended`, `user.guestpass.expired` |
| URL | `https://n8n.example.com/webhook/usherr-offboard` (or `${N8N_WEBHOOK_BASE}/webhook/usherr-offboard`) |
| Method | `POST` |
| Headers | `Authorization: Bearer ${VPN_WEBHOOK_TOKEN}` |
| Signing secret | `${VPN_WEBHOOK_SECRET}` |
| Gate | Off |

- `member.role_lost` only fires when watch roles are configured in Onboarding &
  Lifecycle. `member.left` fires on member removal (leave/kick/ban as delivered by
  Discord) and `user.kicked` fires from `/kick`, so a single `/kick` can produce
  both — make the revocation idempotent.
- Workflow: **Webhook node** → optional signature/bearer check → **Switch/IF node** on
  `body.type` (or a separate webhook path per event) → **HTTP Request node(s)**
  against your VPN/firewall API to delete the peer/config and firewall rules, using
  `data.discord.id` (and `data.removed_roles` for role-based access) → respond `2xx`.
- The request body is the JSON envelope (`type`, `id`, `data`); headers include
  `X-Usherr-Event`, `X-Usherr-Event-Id`, `X-Usherr-Delivery`, `X-Usherr-Attempt`, and
  `X-Usherr-Signature` when a secret is set.
- Return a `2xx` quickly to acknowledge; failures are retried with the outbox backoff
  (`15s`, `1m`, `5m`, `15m`, `1h`; default 5 retries) and a final failure is reported
  in the admin channel. Deduplicate on `X-Usherr-Delivery`.
- `user.suspended` / `user.unsuspended` can optionally disable/re-enable VPN access
  if that matches your policy; `user.guestpass.expired` is useful for revoking
  temporary access. No media account is deleted by usherr on `member.left` or
  `member.role_lost` — those events are purely signals for your automation.

## Security guidance

- **Secrets stay in environment references where possible:** store tokens and HMAC
  secrets in `.env` and reference them as `${ENV_VAR}` in the URL, headers, or signing
  secret. Alternatively store literal secrets in the hook; they are encrypted at rest
  when encryption is enabled (see [Security & encryption](/docs/security)). Do not
  put secrets in the payload template (it is not env-expanded).
- **Protect the data directory:** `/data/usherr.db` stores webhook URLs, unexpanded
  header templates (with sensitive values encrypted when encryption is enabled) and
  bodies in `webhook_outbox`, plus Discord IDs and account identifiers. Restrict
  permissions on the data directory (for example `chmod 700` on the host directory,
  owned by UID/GID 568) and treat backups as sensitive. `/data` is not safe to
  publish or share.
- **No secret logging:** usherr does not log request headers, secrets, or request
  bodies. Delivery failures record the HTTP status and a short response snippet (up
  to 200 characters), and logs never include full response bodies. Avoid returning
  secrets in error responses from your webhook receiver.
- **TLS verification is always on:** outbound requests verify TLS certificates and
  there is no option to disable it. Use `https://` endpoints for webhooks that carry
  tokens or VPN configs.
- **Sign and verify:** set a signing secret on hooks and verify `X-Usherr-Signature`
  with a constant-time comparison over the exact raw body. For replay protection,
  deduplicate on `X-Usherr-Delivery` / `X-Usherr-Event-Id` and optionally reject
  events whose `created_at` is too old.
- **Idempotent receivers:** delivery is at-least-once with retries and restart
  recovery. Use `X-Usherr-Delivery` (stable across retries and restarts) as the
  idempotency key and avoid side effects that cannot be repeated.
- **Treat relay content as untrusted:** usherr already ignores invalid filenames,
  invalid base64, oversized files, and extra files, and never follows URLs or
  executes content from a webhook response; keep your receiver's output limited to
  the `dm_message` / `dm_files` contract.
- **Fail closed by default:** `gate_failure: block` prevents media invites from being
  issued before VPN provisioning succeeds. Use `continue` only when you accept that
  onboarding proceeds even when your automation is down.
