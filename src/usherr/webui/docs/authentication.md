---
section: Guides
---

# Authentication & users

usherr has no default Web UI credentials and no hidden backdoor or passcode. Every
Web UI action runs as a signed-in user account stored in `usherr.db`. Accounts are
managed in the Web UI on the [Users](/users) page, and every user can change their own
password on [My account](/account).

## First run: create the admin account

When the database has **zero Web UI users** (a fresh install), opening the Web UI
shows a **Create admin account** screen instead of the setup wizard. Enter:

- **Username** — 2–32 characters using letters, digits, `.`, `_` or `-` (case
  insensitive for uniqueness).
- **Password** — at least 12 characters.
- **Confirm password** — must match.

Submitting creates the first account with **administrator** status (all
permissions), starts a session and signs you in. This screen disappears permanently
after the first account exists; the bootstrap check and insert are atomic, so
concurrent requests have exactly one winner and `POST /api/auth/bootstrap` returns
`409` once the instance is bootstrapped. There is no default username or password to
change.

If you later lose your only admin account, see
[Locked out](#locked-out-forgotten-admin-password).

### Upgrading from v2.0.0

v2.0.0 used a shared Web UI passcode. That passcode login and its sessions have been
removed: old passcode sessions no longer work, and the upgraded database starts with
zero Web UI users. The **first visitor must bootstrap the admin account immediately**
after upgrading, before exposing the Web UI to anyone else — whoever submits the
bootstrap form first becomes the administrator.

## Signing in and out

- **Sign in** with your username and password. Passwords are stored as salted
  PBKDF2-HMAC-SHA256 hashes (200,000 iterations, 16-byte random salt) and are never
  returned by the API or written to logs.
- **Sign out** (sidebar) revokes the server-side session immediately and returns you
  to the sign-in screen. Closing a tab does not sign out.
- **Sessions** are database-backed, `HttpOnly`, `SameSite=Lax` cookies with a
  **30-day sliding expiry** and **no idle timeout**. Each authenticated request slides
  the expiry forward 30 days from now, so a long setup or an overnight tab will not
  log you out. Cookies are marked `Secure` when the UI is served over HTTPS or behind
  a proxy that sends `X-Forwarded-Proto: https`.
- **CSRF:** mutating API requests require the session-bound `X-CSRF-Token` header.
  The token is delivered by `GET /api/session` and is not available to anonymous
  callers.
- **Failed logins** are rate limited in memory: after 10 failed attempts from one IP
  within 60 seconds, login and bootstrap requests return `429` until the window
  clears. Stale per-IP counters are evicted so the tracking map stays bounded.
- Disabling or deleting a user, or changing a user's password, revokes that user's
  sessions immediately. Re-enabling a disabled user does not revive old cookies.

## Users, permissions and presets

Administrators (and restricted users granted `users:manage`) manage accounts on
`/users`: create a user with a username and password (at least 12 characters), tick
individual permission checkboxes, or use a preset. Restricted users without
`users:manage` do not see `/users`; they change their own password on
[My account](/account).

| Preset | Permissions |
| --- | --- |
| **Read-only** | `settings:read`, `webhooks:read` |
| **Operator** | `settings:read`, `settings:write`, `webhooks:read`, `webhooks:write`, `setup:manage` |
| **Custom** | Pick individual permissions with the checkboxes |

Permission reference:

| Permission | Allows |
| --- | --- |
| `settings:read` | View settings, system status, logs and job status |
| `settings:write` | Edit settings, run connection tests and discovery jobs |
| `webhooks:read` | View webhooks and delivery history |
| `webhooks:write` | Create, edit, delete, test and retry webhooks |
| `security:reveal` | Reveal secret values and export config with secrets |
| `security:manage` | Apply encryption to stored secrets |
| `users:manage` | Create, edit and delete non-admin Web UI users |
| `setup:manage` | Use the setup wizard and restart the bot |

- **Administrators (`is_admin`)** always have every permission and bypass permission
  checks; the UI marks them as **Admin** and does not offer per-permission editing.
  Administrator status is immutable after account creation.
- **`users:manage` scope:** restricted users with `users:manage` can create and manage
  **non-admin users only**. Modifying an administrator account — password reset,
  disable, delete or permission edit — requires the caller to be an administrator
  (`403` otherwise).
- **No permission escalation:** a non-admin caller with `users:manage` cannot grant a
  permission they do not themselves hold, and can never grant `users:manage` or
  `security:manage` on new or edited users. Restricted users never become
  administrators.
- **Your own password:** every signed-in user can change their own password on
  [My account](/account) (`/account`), which keeps the current session signed in and
  revokes their other sessions. Administrators can also use the password form on
  `/users`.
- The **last active administrator cannot be disabled or deleted**; the API returns
  `409` and the UI disables those controls.
- Every API check is enforced on the server — hiding a control in the UI is only a
  convenience. Users without `settings:read` cannot read settings even though they
  can reach the SPA shell; authenticated users of any permission level can read the
  in-app documentation under `/docs`.

## Locked out (forgotten admin password)

There is no CLI password-reset flag. If you lose access and have no other admin
account, stop the container, back up `usherr.db`, and remove the Web UI accounts and
sessions directly from SQLite:

```bash
sqlite3 /path/to/data/usherr.db \
  "DELETE FROM webui_sessions; DELETE FROM webui_users;"
```

Start the container again and the Web UI returns to the **Create admin account**
screen. This only removes Web UI accounts and sessions; settings, Discord/onboarding
data, webhooks and outbox history are untouched. You can also delete a single user
row (`DELETE FROM webui_users WHERE username = '...'`) and their sessions if you only
need to remove one account. Treat this as a last resort and keep the backup until you
have signed in successfully.

## Reverse proxy and TLS

TLS is not built in. Run the UI on a trusted LAN or behind your own HTTPS reverse
proxy; forward `X-Forwarded-Proto: https` so session cookies are marked `Secure`.
Never expose port 8701 directly to the internet without TLS in front of it.
