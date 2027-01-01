# Setup walkthrough

The setup wizard has eight steps (Wizarr connection and server/library discovery are separate steps). Each step has inline "Where do I find this?" help,
plain-English labels, and validation. **Test Connection** runs as a background job
and reports its result inline, so it never blocks the wizard or times out behind a
reverse proxy. Every field autosaves as a draft, so you can close the tab, reload, or
restart the container and continue where you left off.

## Before you start

Enable **Developer Mode** in Discord (User Settings → Advanced) so you can right-click
and copy IDs:

- Server ID → **Copy Server ID**
- Channel ID → **Copy Channel ID**
- Role ID → **Copy Role ID**

Have your service URLs and keys ready:

| Service | What you need | Where to find it |
| --- | --- | --- |
| Discord | Bot token | Discord Developer Portal → your application → **Bot** → token (reset/copy it there) |
| Discord | Server Members Intent | Developer Portal → **Bot** → Privileged Gateway Intents → **Server Members Intent** (must be on) |
| Discord | Guild, channel and role IDs | Discord with Developer Mode on, right-click → Copy … ID |
| Wizarr | Internal URL, public URL, API key | Wizarr admin → **Settings → API Keys**; the public URL is what invitees open in a browser |
| Wizarr | Server and library IDs | Auto-discover in the wizard, or `GET {WIZARR_URL}/api/servers` and `/api/libraries` with header `X-API-Key: <key>` |
| Jellyfin | Internal URL, admin API key | Jellyfin dashboard → API Keys (create a key with admin rights) |
| Seerr | Internal URL, admin API key | Seerr admin settings → API key |
| Questorr | Internal URL, dashboard admin username and password | The admin login you use for the Questorr dashboard |

URLs should be reachable **from inside the usherr container** (the internal service
address). The Wizarr **public URL** is the exception: it is what guests open, so it
must be reachable from the internet (for example through a reverse proxy or
Cloudflare Tunnel).

## Step 1 — Welcome & Security

This step summarizes your environment and encryption state:

- **Encryption status.** If `USHURR_ENCRYPTION_KEY` is not set, you'll see a warning
  that secrets are stored in plaintext. The **Generate a 32-character key** helper
  displays a candidate key for you to paste into `.env` yourself; the app never
  stores it. After editing `.env`, restart the container so the new key is read. If
  the key is set and plaintext secrets already exist, use **Enable / Apply
  encryption** to encrypt them (one click, idempotent).
- **Data directory.** Shows the data directory (`/data`) and points you at the
  ownership/permission guidance.
- **Legacy import summary.** If you upgraded from the original bot (`main`), lists
  what was imported from your environment variables, any `state.json` migration
  result, and whether the deprecated `HIDE_INVITE_CHANNEL` compatibility setting was
  seeded.

The key must be exactly 32 characters from the base64 alphabet (`A-Za-z0-9+/=` or
URL-safe `-_`). There is no default key and no key file. See
[Security & encryption](/docs/security).

## Step 2 — Discord

Before filling in the fields, create and invite the bot in the Discord Developer
Portal:

1. Open the Discord Developer Portal → **New Application** named `usherr`.
2. Open the **Bot** tab → set the username to `usherr` → **Reset Token** /
   **Copy** → paste the token into **Discord Bot Token** below.
3. Open **OAuth2 → URL Generator** → select scopes `bot` +
   `applications.commands`; select permissions **Manage Roles**, **Kick Members**,
   **View Channels** and **Send Messages** (plus **Manage Channels** only if using
   legacy channel hiding) → open the generated URL → **Add to Server**.
4. Open **Bot → Privileged Gateway Intents** → enable **Server Members Intent**.
5. Click **Check guild access & permissions** below and fix anything reported as
   failed, using the **Invite / re-invite bot to your server** link if needed.

Fields:

- **Bot token** — from the Discord Developer Portal.
- **Guild ID** — recommended. Commands sync to this guild immediately (without it
  they sync globally and can take up to an hour), and member events are scoped to it.
- **Admin channel ID** — optional; where mapping, failure and lifecycle notices are
  posted. Leave empty to turn admin notifications off.

Checklist shown in this step:

- **Server Members Intent** is required. Without it, the bot cannot start and the
  live gateway check fails. Enable it in the Developer Portal → **Bot** → Privileged
  Gateway Intents → **Server Members Intent**.
- **Manage Roles** is required for the onboarding role and the post-mapping role
  swap. The bot's highest role must sit **above** both roles.
- **Kick Members** is required for `/kick`, and the bot's role must sit above the
  target member's highest role.
- The bot must be able to view and send messages in the admin channel.
- Members must allow DMs from server members to receive invite links and lifecycle
  notices.
- Slash commands require the bot to be invited with the `bot` and
  `applications.commands` scopes.

**Check guild access & permissions** runs as a background job that verifies the bot
token, guild access, `applications.commands` scope guidance and required permissions,
and renders pass/fail checks plus an invite / re-invite link. If Discord returns
`401 Unauthorized`, copy a fresh token from the Developer Portal → **Bot** →
**Reset Token**. If slash-command sync fails with `403 / 50001 Missing Access`, the
bot is not in the configured guild or was invited without the
`applications.commands` scope — re-invite it with both `bot` and
`applications.commands` scopes. See [Roles & channel access](/docs/roles-and-channels)
for the role model.

## Step 3 — Roles & Channel Access

Here you choose two roles:

- **Onboarding role** — assigned to every new member on join, regardless of whether
  auto-invite is enabled. On upgraded installs this is pre-filled from
  `USER_DEFAULT_DISCORD_ROLE_ID`.
- **Member role** — the role members are swapped to once their invite is mapped
  (provisioning completes or `/link-existing` runs).

The step includes a visual explanation of the model:

1. A new member gets the **onboarding role**, which can see invite channels.
2. After their media account is mapped, usherr removes the onboarding role and adds
   the **member role**.
3. Discord channel permissions decide what members see: invite channels only for
   the onboarding role, member channels only for the member role.

Make sure the bot has **Manage Roles** and its role is above both roles. Full channel
permission examples are in [Roles & channel access](/docs/roles-and-channels).

**Legacy compatibility card:** if this install came from the original bot with
`HIDE_INVITE_CHANNEL` unset or `true` and `INVITES_CHANNEL_ID` set (the original
default was `true`), the deprecated compatibility setting
(`legacy.hide_channels_after_onboarding`) is seeded so existing channel hiding keeps
working unchanged. The card offers a one-click **Switch to role-based access
(recommended)** migration. Set up your Discord channel permissions for the two roles
before switching, or members may see channels differently than expected. Fresh
installs never see this card.

## Step 4 — Wizarr

Fields:

- **Internal URL** — base URL the bot calls (for example `http://<host>:5690`).
- **Public URL** — base URL guests open (for example `https://join.example.com`).
  usherr prefixes invitation paths (`/j/<code>`) with this URL.
- **API key** — Wizarr admin → Settings → API Keys.
- **Server IDs** — one or more Wizarr media server IDs. Use **Auto-discover** to
  list servers and libraries from Wizarr, or enter IDs from `GET /api/servers`. At
  least one server ID is required.
- **Library IDs** — optional; leave empty to use the server defaults.
- **Invitation link expiry** — `1`, `7`, `30` days, or no expiry (`null`). Single-use
  is always enforced.
- **Account access duration** — `unlimited` or a number of days.
- **Allow downloads** and **Allow Live TV** — optional permissions for invited
  users.

**Test Connection** verifies the URL, API key, and server/library discovery as a
background job. Invitees redeem links through Wizarr, so the public URL must be
reachable by them.

## Step 5 — Jellyfin

Fields:

- **Internal URL** — base URL of Jellyfin.
- **API key** — a Jellyfin admin API key.

**Test Connection** checks connectivity and that the key has admin access (usherr
needs to read and update user policies and delete users). usherr sends
`Authorization: MediaBrowser Token="<api key>"`, which is required on Jellyfin
10.11+ / 12.

## Step 6 — Seerr & Questorr

Fields:

- **Seerr URL** — base URL of Seerr; usherr calls `/api/v1`.
- **Seerr API key** — a Seerr admin API key.
- **Questorr URL** — base URL of Questorr.
- **Questorr username** and **password** — the Questorr dashboard admin login.
  usherr logs in through Questorr's login endpoint, caches the session cookie, and
  re-logs in on 401/403.

**Test Connection** verifies the Seerr API key and a Questorr login as background
jobs. If Questorr login fails, re-check the credentials and URL — see
[Troubleshooting](/docs/troubleshooting).

## Step 7 — Onboarding Rules & Finish

Final behavior settings:

- **Auto-invite** — DM an invite automatically when a new non-bot member joins
  (default on).
- **Self-serve** — allow members to run no-argument `/invite` (default on). Admin
  `/invite @user` and auto-invite are unaffected.
- **Allowed roles** — optional role IDs allowed to run self-serve `/invite`; empty
  means everyone in the invite channel.
- **Watch roles** — optional role IDs; removing one from a member emits
  `member.role_lost` for your webhooks (empty disables it).
- **Maximum duration (days)** — upper bound for `/suspend` and `/guestpass`
  durations (default 365; minimum duration is 1 minute).
- **Guest-pass expiry action** — `disable` (default: disables Jellyfin access and
  keeps accounts/mapping, reversible) or `delete` (removes Jellyfin and Seerr users
  and the Questorr mapping).
- **Kick deletes Seerr user** — when on (default), `/kick` deletes the Seerr user and
  their Seerr requests; when off, Seerr is left untouched.
- **Optional webhooks** — you can jump to the `/webhooks` page now or later. Nothing
  is required here to finish setup. See [Webhooks & n8n recipes](/docs/webhooks).

Click **Finish Setup & Start Bot**. Drafts are cleared, settings are saved, and the
Discord bot is started (or gracefully restarted) in-process. If Discord configuration
is still incomplete or invalid, the Dashboard shows the bot status and the reason.

## After setup

The sidebar gives you the Dashboard, Discord, Media Stack (Wizarr / Jellyfin / Seerr
/ Questorr tabs), Onboarding & Lifecycle, Webhooks (`/webhooks`), Security,
Documentation (`/docs`) and Advanced (environment import status, legacy settings,
config export/import with secrets redacted by default, logs, bot restart and the
`--check-config` equivalent). Saving settings that affect Discord gracefully
restarts the bot in-process.

## Resuming after a reload or restart

- Every wizard field is saved to the database as you edit it. Reloading the browser,
  closing the tab, a network blip or a container restart resumes at the same step
  with your answers intact.
- The browser session lasts 30 days from your last request (sliding expiry) with no
  idle logout. An optional UI passcode can be enabled later under Security; it is
  never required during first setup.
- Connection tests and other operations run as background jobs so the page never
  hangs. If a background test was in progress when the container restarted, run
  **Test Connection** again after the restart.
- Drafts are cleared only when you click **Finish Setup & Start Bot**.
