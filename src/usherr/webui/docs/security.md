# Security & encryption

This page covers how usherr protects secrets at rest, how the Web UI is protected,
what is stored in `/data`, and how to handle webhook signing and TLS.

## Encryption at rest

Encryption is **optional** and operator-supplied. There is **no default key and no
key file**: the app never ships, auto-generates or silently uses a key.

### `USHERR_ENCRYPTION_KEY`

- Must be **exactly 32 characters** from the base64 alphabet: `A-Za-z0-9+/=` or the
  URL-safe `-_`. Anything else is rejected.
- Set it in `.env` (or the container environment) and restart the container so it is
  read.
- The **Generate a 32-character key** helper in the Welcome & Security / Security
  pages displays a candidate key for you to paste into `.env` yourself. The app
  never stores the generated candidate.
- Keep the key safe with your backups. Secrets encrypted with a key can only be
  decrypted with that same key.

### What gets encrypted

When the key is set, these sensitive values are stored as AES-256-GCM ciphertext:

- `discord.token`
- `wizarr.api_key`
- `jellyfin.api_key`
- `seerr.api_key`
- `questorr.password`
- webhook signing secrets (`webhooks.*.secret`)
- webhook header values

Technical details:

- AES-256-GCM with a random 12-byte nonce per value.
- The key is derived via SHA-256 of the 32-character string.
- Ciphertext is stored in a versioned envelope:
  `v1:<base64 nonce>:<base64 ciphertext>`.
- Other settings (URLs, IDs, feature toggles, non-secret headers) are stored as plain
  JSON in SQLite.

### Without a key

If `USHERR_ENCRYPTION_KEY` is not set, secrets are stored in **plaintext** in
`usherr.db` and the UI shows a prominent warning with instructions. Everything still
works; protecting `/data` (below) is then your main safeguard.

### Enabling encryption later

If you add `USHERR_ENCRYPTION_KEY` to `.env` and restart, existing plaintext secrets
are **not** converted automatically. The Security page offers **Enable / Apply
encryption**, which encrypts all plaintext secret rows in one transaction. It is
idempotent (already-encrypted values are left alone), so it is safe to run again.

## Masked API responses and reveal audit

- Settings and webhook API responses never return secret plaintext. A configured
  secret is reported as `configured: true` with a masked hint such as `••••abcd`.
- An explicit **Reveal** action returns the value once. Every reveal is written to
  an audit line, visible in the reveal-audit log under **Security**.
- Use Reveal sparingly; prefer re-entering a new value or copying from your own
  password manager when possible.

## `/data` permissions and contents

`/data` (the container path; `DATA_DIR` defaults to `/data`) is secret-bearing:

- `usherr.db` (plus SQLite WAL/SHM files) contains Discord IDs and account
  identifiers, Web UI user accounts (including password hashes and session ids in
  `webui_users` / `webui_sessions`), and the `webhook_outbox` table stores webhook URLs and headers as
  **unexpanded templates** (sensitive header values sealed when encryption is enabled,
  plaintext only when no encryption key is configured), plus rendered payload bodies.
  `${ENV_VAR}` references are expanded only in memory at send time, never written to
  the outbox. Treat the database as secret-bearing either way.
- `state.json.migrated` keeps legacy `state.json` records from the original bot after
  a `state.json` import.
- `/data` is not safe to publish, share or ship in backups without protection.

Recommended permissions:

```bash
sudo chown 568:568 /srv/usherr/data
sudo chmod 700 /srv/usherr/data
```

The container runs as UID/GID 568 by default (`user: "568:568"` in `compose.yaml`,
which is TrueNAS SCALE's `apps` user/group); if you change `user:`, make the directory
owned by that UID/GID instead. Treat backups of `/data` as sensitive, and keep `/data`
on a local disk (SQLite WAL mode is unreliable on some network filesystems). Run a
single usherr instance per database.

On TrueNAS SCALE 25.10 (Goldeye), **ZFS snapshots and replication of your separate
usherr dataset capture `usherr.db`, so snapshots are secret-bearing** — they include
Discord IDs and webhook header templates, and plaintext secrets when no encryption key
is configured. Create snapshots with **Data Protection → Periodic Snapshot Tasks**;
the hidden `ix-apps` dataset is internal Docker storage, not your data. Stop the
container briefly before taking a snapshot for a guaranteed consistent SQLite WAL
state, and restrict access to replicated snapshots. Back up `USHERR_ENCRYPTION_KEY`
**separately** from the dataset: without it, encrypted secrets cannot be decrypted.

See [Upgrading from the original bot (`main`)](/docs/upgrade) for how legacy
`state.json` records and environment variables are handled.

## Web UI authentication, sessions and CSRF

- **Accounts, not a passcode:** the Web UI has no default credentials and no
  passcode backdoor. On a fresh database the first visit shows **Create admin
  account** (username plus password of at least 12 characters); submitting creates
  the administrator and signs you in. See
  [Authentication & users](/docs/authentication).
- **Password storage:** passwords are hashed with PBKDF2-HMAC-SHA256 (200,000
  iterations, 16-byte random salt). Hashes are never returned by the API or logged.
- **Sessions:** server-side session rows in `usherr.db` referenced by an `HttpOnly`,
  `SameSite=Lax` cookie with a **30-day sliding expiry** and **no idle timeout**,
  refreshed on every request. Cookies are marked `Secure` for HTTPS or
  `X-Forwarded-Proto: https`. **Sign out** revokes the session immediately. Disabling
  or deleting a user, or changing a password, revokes that user's sessions.
- **CSRF:** a CSRF token bound to the session is required for mutating requests.
- **Permissions:** administrators have all permissions; restricted users get exactly
  the checkboxes or **Read-only** / **Operator** / **Custom** preset chosen on
  [Users](/users). The last active administrator cannot be disabled or deleted.
  Permission checks are enforced by the API.
- **Login throttling:** 10 failed login/bootstrap attempts per IP within 60 seconds
  return `429`.
- **TLS is not built in:** the UI is intended for a trusted LAN or to sit behind
  your own HTTPS reverse proxy. Do not expose port 8701 directly to the internet
  without TLS in front of it.

## Webhooks: HMAC and TLS

- **HMAC signing (optional per hook):** a non-empty signing secret adds
  `X-Usherr-Signature: sha256=<lowercase hex HMAC-SHA256 of the exact request body>`.
  Verify it against the raw request bytes with a constant-time comparison before
  parsing/re-serializing JSON; the receiver snippet is in
  [Webhooks & n8n recipes](/docs/webhooks).
- **TLS verification is always on:** all outbound HTTP requests verify TLS
  certificates and there is no setting to disable it. Use `https://` endpoints for
  webhooks that carry tokens or VPN configs.
- **Delivery headers:** every delivery includes `X-Usherr-Event`,
  `X-Usherr-Event-Id`, `X-Usherr-Delivery`, and `X-Usherr-Attempt` for routing and
  idempotency.
- **No secret logging:** API clients and the webhook delivery client never log
  request headers, tokens, passwords or request bodies. Delivery errors carry only
  the HTTP status and a short response snippet (up to 200 characters), and error
  strings are truncated. Avoid returning secrets in error responses from your
  webhook receiver.

## Secret hygiene checklist

- Keep `.env` untracked and restricted; `.env` and `.env.*` (except `.env.example`)
  are gitignored. Never commit real credentials.
- Prefer `${ENV_VAR}` references in webhook URLs, headers and signing secrets so
  tokens can stay in `.env`; payload templates are **not** env-expanded, so never put
  secrets there.
- When encryption is enabled, literal webhook header values and signing secrets
  entered in the UI are encrypted at rest; the rest of the DB is not.
- Rotate a leaked service key in that service's admin UI, then update it in the
  usherr UI and re-run **Test Connection**.
- Treat relay content from webhook gate responses as untrusted: usherr already
  ignores invalid filenames, invalid base64, oversized files and extra files, and
  never follows URLs or executes content from a response.
- Review the **reveal-audit log** occasionally to see which secrets were revealed and
  by when.

## Destructive defaults

- `/kick` deletes the Seerr user (including their Seerr requests) by default; turn
  off **Kick deletes Seerr user** in Onboarding & Lifecycle to keep Seerr.
- Guest-pass expiry defaults to reversible `disable`; choosing `delete` removes
  Jellyfin, Seerr and Questorr data on expiry.
- `/kick` requires `confirm:true` to execute (otherwise it only previews).

See [Lifecycle rules](/docs/lifecycle) for the full behavior.
