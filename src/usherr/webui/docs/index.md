# Welcome to usherr

usherr is a Discord bot that manages the full lifecycle of media-server access for a
single Discord server. It handles self-serve, admin, auto-invited and guest-pass
onboarding through the **Wizarr → Jellyfin → Seerr → Questorr** chain, admin lifecycle
controls (kick, suspend, guestpass, blocklist), and generic outbound webhooks so
automation such as n8n can handle VPN onboarding and offboarding. usherr itself
contains no VPN provider integrations.

Everything is configured in this Web UI: settings, secrets, webhooks and these docs
live in the app. Only a few bootstrap variables belong in `.env` (see
[Getting started](/docs/getting-started)).

> **AI disclaimer:** The code in this project was written and tested by AI —
> DeepSeek V4.1 Flash, GLM-5.3, and Hy4.1 Flash — with architecture review passes,
> and hasn't been thoroughly reviewed or tested by hand. It works for my setup, but
> it may have bugs or security issues, so please look it over before running it on
> your own server.

## Start here

- [Getting started](/docs/getting-started) — Dockge/Compose quick start, data
  directory ownership, the optional encryption key, and how the Web UI boots before
  the bot.
- [Authentication & users](/docs/authentication) — first-run admin creation, 30-day
  sliding sessions, CSRF, sign out, and creating restricted users with permission
  checkboxes and presets on [Users](/users).
- [Setup walkthrough](/docs/setup-walkthrough) — every field in the 8-step wizard,
  where to find each key and ID, and what Test Connection checks.
- [Roles & channel access](/docs/roles-and-channels) — the role swap model
  (onboarding role → member role), Discord channel permission recipes, and the
  legacy channel-hiding migration.
- [Commands & durations](/docs/commands) — `/invite`, `/link-existing`, `/kick`,
  `/suspend`, `/unsuspend`, `/guestpass`, `/unblock`, duration syntax, permissions
  and emitted events.
- [Lifecycle rules](/docs/lifecycle) — onboarding chain, one pending invite,
  blocklist, suspension and guest-pass precedence, access reconciliation and
  auto-invite.
- [Webhooks & n8n recipes](/docs/webhooks) — `/webhooks` manager, 14-event catalog,
  payload templates, HMAC signing, retries, gates, response relay and delivery
  history.
- [Security & encryption](/docs/security) — encryption at rest, masked API
  responses, reveal audit, `/data` permissions, UI sessions and secret hygiene.
- [Troubleshooting](/docs/troubleshooting) — Discord intents and role hierarchy,
  DM failures, Questorr 401s, Wizarr `used_by`, Jellyfin 403s, webhook gates, file
  permissions, port conflicts and `--check-config`.
- [Upgrading from the original bot (`main`)](/docs/upgrade) — how the original
  `bot.py` env vars, `state.json` and `HIDE_INVITE_CHANNEL` are handled when moving
  to v2.
- [Translate](/translate) — help add usherr in your language (human translations
  preferred); also available at [Translations](/docs/translations).

## What's new in v2

- **Database-backed settings.** Environment variables from the original bot seed the
  new `settings` table once and pre-fill the UI; after that, the UI is the source of
  truth.
- **Web UI on port 8701.** An 8-step setup wizard, grouped settings, live connection
  tests, the `/webhooks` manager and these docs. The bot starts and restarts
  in-process once configuration is complete.
- **Real user accounts and permissions.** Create the first admin on first run, then
  add restricted users with permission checkboxes and presets on `/users`. Sessions
  slide for 30 days with no idle timeout, and Sign out revokes the session.
- **Role-based channel access.** Members get an onboarding role on join and are
  swapped to a member role after mapping, replacing per-member channel overwrites.
  Installs from the original bot keep their `HIDE_INVITE_CHANNEL` behavior until you
  switch to role-based access.
- **Webhooks in the database.** Manage hooks on `/webhooks`, with an enabled toggle,
  delivery history and retry.
- **Optional encryption at rest.** Supply your own 32-character key in
  `USHERR_ENCRYPTION_KEY`; there is no default key and no key file.
