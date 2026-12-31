# Changelog

All notable changes to usherr are documented here. Versions follow the `vX.Y.Z` git
tags and the versions in `pyproject.toml` / `src/usherr/__init__.py`.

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
