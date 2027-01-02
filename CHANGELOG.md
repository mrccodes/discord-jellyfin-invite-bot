# Changelog

All notable changes to usherr are documented here. Versions follow `vX.Y.Z` git tags;
the version is defined once in `src/usherr/__init__.py` (`__version__`), which
`pyproject.toml` reads via hatchling.

## Unreleased

End-to-end localization infrastructure, workflow documentation, and the docs slug fix.

### Added

- **Web UI localization:** `i18next` + `react-i18next` with bundled JSON catalogs
  (`frontend/src/i18n/locales/<tag>/`), synchronous init with English fallback,
  locale detection/persistence (`usherr-locale`), an accessible language selector
  (shown when more than one locale is found), `<html lang>`/`dir` and document-title
  updates, locale-aware date/number/boolean formatting, and RTL-ready styles.
- **Backend and Discord localization:** `src/usherr/i18n.py` plus JSON catalogs
  (`src/usherr/locales/<tag>/`) for slash command descriptions, ephemeral bot replies,
  DMs, admin notices, duration text, Web UI API labels/help/errors, setup and job
  checks, and CLI output; `CatalogTranslator` for Discord command localization via
  `discord_locales.json`; migration 4 adds nullable `users.locale`.
- **Two independent language settings:** `webui.default_locale` (Web UI API prose,
  overridden per request by `X-Usherr-Locale`) and `discord.locale` (bot DMs, admin
  notices and bot prose). Automated DMs resolve the target's stored `users.locale` →
  `discord.locale` → `en`; changing one setting never changes the other surface.
- **Localized in-app docs:** `/api/docs` entries gained additive `lang`/`base` metadata;
  the docs UI resolves `<slug>.<tag>.md`, groups localized docs under their base
  section, falls back to English with a localized notice, and rewrites internal
  `/docs/<base>` links to the active locale's slug. `translations.md` documents the
  seven-area catalog map, settings behavior, identifier rules and two-tier validation;
  the Translate page renders the catalog map and locale status from metadata.
- **Translation tooling and CI:** `npm run i18n:check`, `i18n:report`,
  `i18n:accept-review <tag>` and `i18n:extract`; `review-state.json` English-source
  hash sidecars for drift detection; two-tier validation (hard errors fail CI, while
  missing/empty/obsolete/changed-source keys are warnings with English fallback);
  `npm run i18n:check` runs in CI and writes its report to `$GITHUB_STEP_SUMMARY`.
- English is the only shipped locale; test-only fixtures live under
  `frontend/src/test/fixtures/i18n/` and `tests/`.

### Fixed

- **Docs slug handling:** dotted BCP 47 localized doc slugs such as
  `getting-started.de-DE` are accepted by the docs route validation and listed with
  `lang`/`base` metadata, with section grouping by base slug and traversal protections
  unchanged.

## v2.1.0 — 2026-12-31

Non-breaking Web UI overhaul and session/accessibility hardening.

### Changed

- **Navigation:** simplified top-level menu (Setup only while incomplete, Dashboard,
  expandable Settings sub-nav, Documentation, Translate, GitHub link), SVG icons on
  top-level items (no emojis), brand icon/title link to Dashboard, separated and
  outlined Sign out button, removed duplicate port hints from sidebar/topbar, and a
  subtle setup link on the Dashboard once configured.
- **Users page:** proper styled table with friendly permission chips, a single
  expandable three-dots disclosure menu per row (ported so it never clips, with focus
  restored on Escape), serialized status toggles, and guards against editing/toggling
  races.
- **Forms & links:** single-column aligned change-password form, `/webhooks` note
  explaining the gate response relay with a link to `/docs/webhooks#response-relay-contract`,
  and docs deep-link scrolling that clears the sticky header.
- **Session handling:** `Cache-Control: no-store` on SPA HTML prevents stale bundles
  calling removed endpoints after upgrades; only 401 falls back to the login gate
  (405 keeps the session and reports an error).

### Fixed

- Addressed all Copilot PR review findings (malformed URL fragments, docs scroll
  timing/offset, keyboard focus & disclosure semantics, edit/toggle overlap,
  405 session handling, and mobile dropdown clipping).

## v2.0.1 — 2026-12-31

Hotfix to v2.0.0: fixes the encryption key env var typo, adds real Web UI
authentication and user management, and clarifies TrueNAS dataset setup.

### Changed

- **Breaking env var rename:** `USHURR_ENCRYPTION_KEY` → `USHERR_ENCRYPTION_KEY`
  everywhere (old spelling removed). If you set the old key on v2.0.0 and encrypted
  secrets, rename the variable in `.env` before upgrading or encrypted secrets cannot
  be decrypted.
- **Web UI authentication:** no default admin password. First visit creates an admin
  account (username + password), followed by normal login and a working **Sign out**.
  Sessions are DB-backed with a 30-day sliding expiry (no idle timeout), CSRF, and
  PBKDF2 password hashes.
- **Users & permissions:** admins can create restricted users below admin with
  permission checkboxes and presets (Read-only / Operator / Custom), disable users
  (immediately revoking sessions), and manage passwords from **My account** (`/account`).
  `users:manage` cannot modify admin accounts or grant unheld permissions.
- **Docs:** TrueNAS SCALE 25.10 (Goldeye) guidance now recommends a dedicated
  `/usherr` dataset with `/data` as a directory inside it, `chown -R 568:568 /usherr`
  after creating `/data`, and generic `/mnt/<pool>/usherr/data` paths. New
  **Authentication & users** docs in the README and Web UI (`/docs/authentication`).
- **CI/tests:** raised Vitest timeout to avoid runner-load flakes.

## v2.0.0 — 2026-12-31

Major release: database-driven configuration, a Web UI setup walkthrough on port
**8701**, encrypted secrets, role-based channel access, and webhooks managed in the UI.
Only `main`-branch (original `bot.py`) features and `state.json` are backwards
compatible; v1.0.0-only env vars and `webhooks.yaml` were removed.

### Added

- **Web UI** (FastAPI + React/TypeScript/Vite SPA, bundled into the wheel and image)
  listening on `WEB_UI_PORT` (default `8701` — a nod to Usher's album *8701*):
  - 7-step setup walkthrough with autosave/resume, inline help, and background-job
    connection tests/auto-discovery so long setups never time out or lose auth.
  - Long-lived signed session (30-day sliding expiry, no idle timeout), CSRF, optional
    passcode, grouped settings pages, dashboard, security/advanced pages.
  - `/webhooks` editor with event subscriptions, `${ENV_VAR}` references, HMAC signing,
    gate settings, payload templates, test deliveries, and delivery history/retry.
  - In-app Documentation (`/docs`) with searchable Markdown guides; top-level `docs/`
    removed and README slimmed to a quick start (including TrueNAS SCALE 25.10 Goldeye
    instructions and an updated AI disclaimer).
- **Database-backed settings** in SQLite (`settings` table, schema v2) seeded once
  from main-branch env vars and pre-filling the UI; UI edits take precedence.
  Bootstrap env vars are only `DATA_DIR`, `WEB_UI_PORT`, `USHERR_ENCRYPTION_KEY`,
  and `LOG_LEVEL`.
- **Optional encryption at rest** (AES-256-GCM) using an operator-supplied
  32-character base64-alphabet `USHERR_ENCRYPTION_KEY` — no default key and no key
  file; wizard key generator, one-click encryption of existing secrets, masked API
  responses with audited reveal. Webhook outbox stores unexpanded/sealed header
  templates, never expanded secrets.
- **Role-based channel access:** onboarding role (from `USER_DEFAULT_DISCORD_ROLE_ID`)
  swapped to a member role after onboarding; replaces per-member channel overwrites
  and `HIDE_INVITE_CHANNEL` logic.
- **Native TrueNAS SCALE 25.10 (Goldeye) deployment guide:** ZFS dataset + Apps
  preset/group 568 permissions, Install via YAML, Custom App, Dockge, snapshots.

### Changed

- Webhooks are stored in the `webhooks` database table; YAML config and `WEBHOOKS_FILE`
  were removed (never shipped).
- Bot startup boots the Web UI first and starts/restarts the Discord bot in-process
  when configuration is complete, instead of crashing on missing env vars.
- Version is derived from a single source (`src/usherr/__init__.py`) via hatchling.

### Credits

- Huge thanks to **[@Gasi-Code](https://github.com/Gasi-Code)** for recommending the
  generic outbound webhook feature — the idea behind usherr's VPN onboarding and
  offboarding integrations.

### Upgrade notes

Point at the new image, keep the `/data` dataset, optionally add
`USHERR_ENCRYPTION_KEY` (32 chars) to `.env`, and open `http://<host>:8701`.
Existing `state.json` imports automatically; main-branch env vars seed and pre-fill
the UI once; `HIDE_INVITE_CHANNEL` is preserved only as an upgrade-compatibility seed
with a one-click switch to role-based access. See `/docs/upgrade` in the UI.

## v1.0.0 — 2026-12-31

First release as **usherr** (formerly `discord-invite-bot`): a packaged, tested,
lifecycle-managed media access bot with outbound webhooks.

### Added

- **Lifecycle commands** (guild-only, ephemeral, admin commands default to Manage
  Server):
  - `/invite [user]` — dual mode: self-serve (gated by `SELF_SERVE`,
    `INVITES_CHANNEL_ID`, `ALLOWED_ROLE_IDS`, blocklist) and admin invite for a
    target member (`source: admin`).
  - `/kick member [reason] [confirm]` — preview unless `confirm:true`; ordered
    offboarding: blocklist entry, pending Wizarr invitation removal, Jellyfin delete,
    optional Seerr delete (`KICK_DELETE_SEERR`), Questorr mapping delete, best-effort
    Wizarr user cleanup, Discord kick, state updates, per-step reporting to the admin
    channel with partial-failure handling.
  - `/suspend member duration [reason]` and `/unsuspend member` — disable/re-enable
    Jellyfin access with one active suspension per user, refusal to take over
    externally disabled accounts, and scheduler-driven restoration via
    `reconcile_access`.
  - `/guestpass member duration [reason]` — guestpass-scoped invites with a
    redemption-started clock (`pending_redemption` → `active`), pending-invite
    replacement, expiry updates on existing accounts, and configurable expiry action
    (`disable` by default, or `delete`).
  - `/unblock member` — remove a blocklist entry.
- **Duration parser** for `30m`, `12h`, `7d`, `2w`, combined forms like `1d12h`
  (minimum 1 minute, maximum `MAX_DURATION_DAYS`, default 365).
- **Blocklist**: persisted in SQLite, checked by auto-invite, self-serve/admin
  `/invite`, and `/guestpass`; blocklisted rejoins notify the admin channel; `/kick`
  blocks before kicking so a rejoin cannot race auto-invite.
- **Access reconciliation**: derived Jellyfin enabled state from suspensions and
  expired guest passes so they cannot conflict.
- **Webhook system** for VPN onboarding/offboarding (no native VPN integrations):
  - YAML config at `WEBHOOKS_FILE` (default `$DATA_DIR/webhooks.yaml`) with
    `${ENV_VAR}` expansion for URLs, headers and signing secrets; hook validation
    and aggregate errors.
  - Default JSON event envelope and custom `${path}` payload templates.
  - 14-event catalog: `onboarding.requested`, `invite.created`, `invite.redeemed`,
    `user.mapped`, `user.suspended`, `user.unsuspended`, `user.kicked`,
    `user.guestpass.granted`, `user.guestpass.expired`, `user.blocklisted`,
    `user.unblocked`, `member.joined`, `member.left`, `member.role_lost`.
  - Inline `onboarding.requested` gate before minting invites with retries (2s/4s/8s
    style backoff inside a 60s budget), `gate_failure: block|continue`, and a
    response relay contract (`dm_message`, `dm_files` up to 5 files / 7 MiB decoded)
    attached to the invite DM.
  - Persistent SQLite outbox with exponential backoff (15s/1m/5m/15m/1h, default 5
    retries), HMAC-SHA256 signing (`X-Usherr-Signature`), event/delivery/attempt
    headers, admin alert on final failure, and restart recovery.
  - Role-loss events via `WATCH_ROLE_IDS`.
- **SQLite state** at `$DATA_DIR/usherr.db` (WAL mode, schema versioning, forward
  migrations, serialized transactions) with tables for users, invitations,
  suspensions, guestpasses, blocklist, events and webhook outbox; database-enforced
  invariants (one pending invite, one active suspension, one open guestpass per
  user).
- **Legacy `state.json` migration**: automatic one-time import into SQLite on first
  start; the legacy file is renamed `state.json.migrated`; malformed files are
  logged and skipped rather than crashing; repeated starts are no-ops.
- **New configuration variables** (all optional): `SELF_SERVE`,
  `MAX_DURATION_DAYS`, `GUESTPASS_EXPIRY_ACTION`, `KICK_DELETE_SEERR`,
  `WATCH_ROLE_IDS`, `WEBHOOKS_FILE`.
- **CLI and packaging**: `pyproject.toml` + `uv.lock`; console script `usherr`
  (`python -m usherr` equivalent); `--check-config` (validates env + webhooks YAML)
  and `--version`; wheel/sdist builds via `uv build`.
- **Container image**: multi-stage Dockerfile builds the wheel and bakes code and
  dependencies into a slim Python 3.12 image running as UID/GID 568 with
  `ENTRYPOINT ["usherr"]` and `/data` as the only volume. `compose.yaml` is
  Dockge-ready (`env_file: .env`, `${DATA_PATH:-./data}:/data`, no code bind mount).
- **Tests and tooling**: pytest suite (`tests/unit`, `tests/integration`) with
  `aioresponses` HTTP mocks and fake notifier/clock/repository; coverage gate 85%,
  `ruff` lint/format, `mypy` on `src`.
- **CI**: reusable `ci.yml` (ruff, format check, mypy, pytest + coverage, `uv build`,
  Docker build sanity); `build.yml` calls CI before publishing multi-arch
  (`linux/amd64,linux/arm64`) `ghcr.io/<owner>/usherr` with `latest`, SHA and semver
  tags.
- **Documentation**: rewritten README, `docs/COMMANDS.md`, `docs/WEBHOOKS.md`,
  `docs/DEVELOPMENT.md`, and this changelog.
- **Secret hygiene**: `.gitignore` added; `.env` removed from tracking and replaced
  with a fully commented `.env.example`.

### Changed

- Renamed the project, package, logger, container, CLI, database and image to
  **usherr** (`ghcr.io/mrccodes/usherr`), replacing the single-file `bot.py` with a
  modular package under `src/usherr` (config, clients, state, services, cogs,
  scheduler, notifications).
- `/invite` now accepts an optional `user` target for admins; `/link-existing` was
  refactored onto the services/repository with the same matching behaviour.
- Admin commands use Discord's `default_permissions(manage_guild=True)` and can be
  overridden per command in Server Settings → Integrations.
- Startup validation reports all configuration problems at once; invalid webhook
  configuration fails startup (and `--check-config` exits `1`).
- Startup now requires the **Server Members Intent** (previously only needed when
  `AUTO_INVITE` or default-role assignment was enabled); missing intent prints
  instructions and exits `1`.
- Docker image no longer needs `bot.py` or any host source mount; only `/data` is
  persisted.

### Upgrade notes

- **Image rename:** switch from `ghcr.io/mrccodes/discord-invite-bot` to
  `ghcr.io/mrccodes/usherr` and remove the old `bot.py` bind mount. Renaming the
  GitHub repository / publishing the new GHCR path (and optionally an alias for the
  old image name) are manual maintainer/operator actions.
- **Keep `/data`:** existing environment variable names and `/data` are unchanged. On
  first start with an empty database, `state.json` is imported automatically and
  renamed `state.json.migrated`.
- **Enable Server Members Intent** in the Discord Developer Portal (Bot → Privileged
  Gateway Intents) before upgrading; usherr exits with instructions if it is off.
- Give the bot **Kick Members** if you plan to use `/kick` (and `Manage Roles` /
  `Manage Channels` as before for default role and channel hiding).
- Review the new admin command permissions (Manage Server by default) in Server
  Settings → Integrations if non-admins should run any of them.
- New optional variables default to the previous behaviour where applicable
  (`SELF_SERVE=true`, `KICK_DELETE_SEERR=true`, `GUESTPASS_EXPIRY_ACTION=disable`).
- The `/data` directory is secret-bearing: `usherr.db` stores expanded webhook
  headers/URLs/bodies in the outbox. Restrict its permissions and treat backups as
  sensitive.
