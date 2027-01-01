# Upgrading from the original bot (`main`)

This page is for upgrading from the original single-file `discord-invite-bot` on `main`
(`bot.py` + `.env` + `state.json`) to usherr v2 with the Web UI. v2 moves configuration
into a SQLite-backed settings store fronted by a Web UI on port 8701, adds full
lifecycle commands and webhooks, and replaces per-member channel hiding with role swap.

## Before you start

1. **Back up `/data` and `.env`.** The volume holds `state.json` (and `usherr.db` once
   v2 starts).
2. Keep the same `/data` volume and host data directory. On **TrueNAS SCALE 25.10
   (Goldeye)**, keep the same dedicated dataset and the same `DATA_PATH` — for example
   `/mnt/<pool>/usherr/data` or `/mnt/<pool>/usherr/data` — so the existing
   `usherr.db` and imported `state.json` are reused.
3. Replace `compose.yaml` with the v2 stack — note the new `ports:` entry for the Web UI
   (default `8701`), and the unchanged `user: "568:568"`, `env_file: .env` and
   `${DATA_PATH:-./data}:/data` volume. Remove the old `/app/bot.py` bind mount.
   `DATA_PATH` is Compose-only (usherr itself does not read it) and on Dockge/TrueNAS
   must be an absolute host path to your dedicated dataset.
4. Optional: add `USHERR_ENCRYPTION_KEY` (exactly 32 base64-alphabet characters) to
   `.env` before first start. There is no default key and no key file; without it,
   secrets are stored in plaintext and the UI shows a warning. You can add it later and
   encrypt existing secrets with one click.

   ```dotenv
   WEB_UI_PORT=8701
   USHERR_ENCRYPTION_KEY=
   ```

5. If the published container image path moved from
   `ghcr.io/mrccodes/discord-invite-bot` to `ghcr.io/mrccodes/usherr`, update `image:`
   in your stack. Renaming the GitHub repository and publishing the new GHCR package
   path are **manual** maintainer/operator actions.
6. On **TrueNAS SCALE 25.10 (Goldeye)**, keep the same dedicated dataset (for example
   `/mnt/<pool>/usherr/data` or `/mnt/<pool>/usherr/data`) and the same
   `DATA_PATH` across the upgrade, and stop the container before snapshotting or
   upgrading so `usherr.db` is in a consistent SQLite WAL state. The container runs
   as UID/GID 568 (`apps`), so keep that user's write access on the dataset. 25.10's
   automatic apps pool migration moves `ix-apps` (internal Docker storage), not your
   separate data dataset; re-check the host path after a pool migration. ZFS
   snapshots are secret-bearing — back up `USHERR_ENCRYPTION_KEY` separately from the
   dataset.

## What happens on first start

- **Legacy `state.json` import:** if `usherr.db` has no users/invitations yet and
  `$DATA_DIR/state.json` exists, its `{invites: {...}}` records are imported once and
  the file is renamed `state.json.migrated` (kept, not deleted). A malformed file is
  logged and renamed; usherr starts empty rather than crashing. Repeated starts do
  nothing.
- **Environment seed:** the environment variables from the original bot are read once
  and used to seed the new `settings` table, pre-filling the Web UI:
  `DISCORD_TOKEN`, `GUILD_ID`, `INVITES_CHANNEL_ID`, `HIDE_INVITE_CHANNEL`,
  `AUTO_INVITE`, `USER_DEFAULT_DISCORD_ROLE_ID`, `ALLOWED_ROLE_IDS`,
  `ADMIN_CHANNEL_ID`, `WIZARR_*`, `JELLYFIN_*`, `SEERR_*`, `QUESTORR_*`,
  `POLL_INTERVAL`, `DATA_DIR`, `LOG_LEVEL`.
- **Seed is one-time and never overrides the UI:** a key is seeded only if it is
  absent from `settings`. Keys saved from the UI (`source: ui`) are never overwritten
  by the environment. Seeded keys show **Imported from environment** in the UI. To
  change a value later, edit it in the UI instead of `.env`.
- **Web UI boots first:** the container starts the Web UI on `WEB_UI_PORT` (default
  `8701`) even before configuration is complete, then starts/restarts the Discord bot
  in-process. Open `http://<host>:8701`, review the pre-filled setup steps, and click
  **Finish Setup & Start Bot**.

## `USER_DEFAULT_DISCORD_ROLE_ID` → onboarding role

`USER_DEFAULT_DISCORD_ROLE_ID` is mapped to the **onboarding role**
(`discord.onboarding_role_id`) used by the role swap model: assigned on join, then
removed when the member is swapped to the **member role**
(`discord.member_role_id`) after mapping.

Review the **Roles & Channel Access** step/settings:

1. Confirm the onboarding role (pre-filled from `USER_DEFAULT_DISCORD_ROLE_ID`).
2. Choose a member role (`discord.member_role_id`) — new in v2.
3. Ensure the bot has **Manage Roles** and its highest role sits above both roles.
4. Configure Discord channel permissions: invite channels visible to the onboarding
   role, member channels visible to the member role. See
   [Roles & channel access](/docs/roles-and-channels).

You can also seed the member role on first start with the optional `MEMBER_ROLE_ID`
environment variable; otherwise set it in the UI.

## `HIDE_INVITE_CHANNEL` legacy compatibility

Because the original bot defaulted `HIDE_INVITE_CHANNEL` to `true`, upgraded installs
keep their existing per-member channel hiding until you explicitly switch:

- If `HIDE_INVITE_CHANNEL` is unset or `true` **and** `INVITES_CHANNEL_ID` is set, usherr
  seeds the deprecated setting `legacy.hide_channels_after_onboarding` with the invites
  channel ID so channel hiding continues as before.
- **Neither `HIDE_INVITE_CHANNEL` nor `HIDE_CHANNELS_AFTER_ONBOARDING` is a supported v2
  setting.** The legacy `HIDE_INVITE_CHANNEL` name is recognized only for this one-time
  upgrade seed, with a deprecation note in the UI and logs.
- Fresh installs (no legacy env vars) never seed the legacy setting.
- The Roles & Channel Access step offers a one-click **Switch to role-based access
  (recommended)** card. Before clicking it, configure the onboarding/member roles and
  Discord channel permissions described above. Full recipes are in
  [Roles & channel access](/docs/roles-and-channels).

`INVITES_CHANNEL_ID` is still imported: under role-based access it remains the channel
where self-serve `/invite` is allowed (visibility is controlled by Discord role
permissions).

## Encryption is opt-in

- Without `USHERR_ENCRYPTION_KEY`, secrets are stored in plaintext in the database and
  the UI warns.
- With a 32-character key in `.env`, restart the container and use **Enable / Apply
  encryption** (Security or Welcome & Security step) to encrypt existing plaintext
  secrets in one transaction.
- There is no default key and no key file; the app can display a generated candidate for
  you to paste into `.env`, but never stores it.

## Discord permissions checklist

- **Server Members Intent** is required (enable in Discord Developer Portal → Bot →
  Privileged Gateway Intents); usherr exits with actionable guidance if it is off.
- **Manage Roles** is used for both the onboarding role assignment and the post-mapping
  role swap; the bot's highest role must sit above both roles.
- **Manage Channels** is only needed while the legacy `HIDE_INVITE_CHANNEL`
  compatibility setting is active; role-based access does not use per-member channel
  overwrites.
- **Kick Members** is needed for `/kick`.
- Admin command permissions default to **Manage Server**; adjust in Server Settings →
  Integrations if needed.

## Quick checklist

1. Back up `/data` and `.env`.
2. Update `compose.yaml` (add `ports`, keep `user`, `.env`, `/data`; remove the
   `bot.py` bind mount) and the image reference if it changed. Keep the same
   `DATA_PATH` / dedicated dataset on TrueNAS SCALE 25.10 (Goldeye).
3. Optionally set `USHERR_ENCRYPTION_KEY` (32 base64-alphabet characters) in `.env`.
4. Start the stack and open `http://<host>:8701`.
5. Review pre-filled settings; set a member role and Discord channel permissions.
6. Click **Finish Setup & Start Bot**, then walk through `/webhooks` and `/docs` to
   enable optional webhooks and read the in-app guides.
7. When ready, click **Switch to role-based access (recommended)** in Roles & Channel
   Access to retire legacy channel hiding.
