# usherr

usherr is a Discord bot that manages the full lifecycle of media-server access for
a single server: self-serve, admin, auto-invited and guest-pass onboarding; the
**Wizarr → Jellyfin → Seerr → Questorr** provisioning chain; and admin lifecycle
controls (kick, suspend, guestpass, blocklist). It also emits generic outbound
webhooks so automation such as n8n can handle VPN onboarding and offboarding — usherr
itself contains no VPN provider integrations.

> [!NOTE]
> The code in this project was written and tested by AI (DeepSeek V4.1 Flash) and hasn't been thoroughly reviewed or tested by hand. It works for my setup, but it may have bugs or security issues, so please look it over before running it on your own server.

## How it works

1. A member gets an invite link in a DM. It comes from one of:
   - `/invite` (self-serve, subject to `SELF_SERVE`, channel and role gates),
   - `/invite @user` (admin),
   - `AUTO_INVITE` on join,
   - `/guestpass` (a time-limited guest pass, with or without an existing account).
2. usherr creates a single-use [Wizarr](https://github.com/wizarrrr/wizarr) invitation
   and DMs the link. If an onboarding webhook gate is configured, it runs **first**
   and may block the invite or return extra DM text/files (for example a WireGuard
   profile). A DM that cannot be delivered is cleaned up: the Wizarr invitation is
   deleted and no state is stored.
3. The member opens the link and creates their Jellyfin account through Wizarr's
   invite wizard (Wizarr creates the account on Jellyfin).
4. A background poll notices the invitation was used (`status: "used"`, `used_by` =
   Jellyfin username) and completes the chain:
   - resolves the user in Jellyfin (`GET /Users`),
   - imports or looks up the user in [Seerr](https://github.com/seerr-team/seerr)
     (`POST /api/v1/user/import-from-jellyfin`, else search),
   - writes the Discord ↔ Seerr mapping in
     [Questorr](https://github.com/Jellyforge-Dev/Questorr) (`POST /api/user-mappings`).
5. The member gets a confirmation DM; the invites channel is hidden from them (member
   overwrite `view_channel=False`). The admin channel gets a line for every mapping
   and for failures that keep retrying.

Admin commands manage the rest of the lifecycle: `/kick` (blocklist + full
offboarding), `/suspend` and `/unsuspend` (Jellyfin access), `/guestpass` (temporary
access), `/unblock`, and `/link-existing` (attach an existing Seerr user without an
invite). Every state change also emits an audit event that can be delivered to
outbound webhooks (see [docs/WEBHOOKS.md](docs/WEBHOOKS.md)).

## Architecture

```text
src/usherr/
  __init__.py          # __version__
  __main__.py          # CLI entry: run bot, --check-config, --version
  config.py            # Settings dataclass, env parsing and aggregate validation
  logging_setup.py
  clock.py             # Clock protocol + SystemClock
  models.py            # domain dataclasses/enums (TargetUser, results, events, errors)
  duration.py          # human duration parser (30m, 12h, 7d, 2w, 1d12h)
  state.py             # SQLite repository, schema migrations, legacy state.json import
  bot.py               # UsherrBot(commands.Bot): wiring, tree sync, lifecycle
  notifications.py     # Notifier protocol + DiscordNotifier (DM/admin/hide/role/kick)
  scheduler.py         # periodic loop: invite poll, maintenance, webhook outbox
  clients/
    http.py            # shared aiohttp JSON helper, ApiError, timeout
    wizarr.py          # invitations, users, expiry, used_by resolution
    jellyfin.py        # find/get/delete user, get/update policy
    seerr.py           # import/ensure/find/delete user
    questorr.py        # login, seerr-users, upsert/delete mapping
    webhooks.py        # YAML loader, env expansion, templating, signing, relay parsing
  services/
    onboarding.py      # issue/reissue invite, provisioning chain, link-existing, hide backfill
    membership.py      # join / leave / role-loss handling and webhook events
    access.py          # kick, suspend/unsuspend, guestpass, unblock, access reconciliation
    webhooks.py        # event emission, gate execution, outbox worker, admin alerts
  cogs/
    invites.py         # /invite, /link-existing
    admin.py           # /kick, /suspend, /unsuspend, /guestpass, /unblock
    listeners.py       # on_member_join/remove/update, on_ready backfill
tests/                 # pytest suite (unit + integration, all HTTP mocked)
```

- **Cogs** are thin Discord adapters (defer/respond, translate members into a plain
  `TargetUser`) and call services. Business logic never uses Discord UI types.
- **Services** receive explicit collaborators (settings, repository, clients,
  notifier, clock, webhook service) and have no module-level globals.
- **State** is SQLite at `$DATA_DIR/usherr.db` (WAL mode, `busy_timeout`, schema
  versioning with forward migrations). Tables: `users`, `invitations`, `suspensions`,
  `guestpasses`, `blocklist`, `events`, `webhook_outbox`.
- **Legacy import:** on first start, if `usherr.db` has no users/invitations yet and
  `$DATA_DIR/state.json` exists, its `{invites: {...}}` records are imported once and
  the file is renamed to `state.json.migrated` (kept, not deleted). A malformed file
  is logged and renamed; usherr starts empty rather than crashing. Repeated starts do
  nothing.
- **Scheduler:** every `POLL_INTERVAL` seconds it polls Wizarr invitations, runs
  maintenance (suspension/guestpass expiry, access reconciliation), and drains the
  webhook outbox.

## Quick start (Docker Compose / Dockge)

The image is self-contained (Python 3.12, dependencies and usherr wheel baked in;
only `/data` is a volume). `compose.yaml` in this repo is:

```yaml
services:
  usherr:
    image: ghcr.io/mrccodes/usherr:latest
    container_name: usherr
    restart: unless-stopped
    user: "568:568"
    env_file: .env
    volumes:
      - ${DATA_PATH:-./data}:/data
```

1. Create the data directory and make it writable by UID/GID `568` (inside the
   container), or change `user:` in your copy of `compose.yaml` to match the
   directory owner:

   ```bash
   mkdir -p /srv/usherr/data
   chown 568:568 /srv/usherr/data
   ```

   `DATA_PATH` is read by Docker Compose for the volume mapping — from your shell or
   from `.env` in the stack directory — and defaults to `./data`. It is **not** read by
   the usherr application; `/data` inside the container is fixed and is the app's
   `DATA_DIR` default.
2. Copy `compose.yaml` and `.env.example` into your stack directory (for example a
   Dockge stack), rename `.env.example` to `.env`, and fill in the values. Required
   variables are listed in [Configuration](#configuration).
3. If the published GHCR package is private, either make it public in the package
   settings or run `docker login ghcr.io` on the host with a `read:packages` token.
4. Start the stack (or use Dockge's Deploy):

   ```bash
   docker compose up -d
   docker compose logs -f usherr
   ```

Optional validation without connecting to Discord:

```bash
docker compose run --rm usherr --check-config
```

`--check-config` validates all environment variables and, if the webhooks YAML file
exists, its contents. It prints every problem found and exits `1` on error (or
`Configuration OK` and `0`).

The `/data` volume holds `usherr.db` (plus SQLite WAL/SHM files), an optional
`webhooks.yaml`, and `state.json.migrated` after a legacy import. Treat it as
secret-bearing — see [Security notes](#security-notes).

### Run locally without Docker

Requires Python 3.12 and [uv](https://docs.astral.sh/uv/):

```bash
uv sync --frozen
uv run usherr --check-config
uv run usherr
```

`uv run python -m usherr` (or `python -m usherr` in the activated venv) is equivalent.
`usherr --version` prints the version. The app reads the process environment and does
**not** load `.env` automatically: export the variables from `.env` into your shell
(or use `docker compose`). Set `DATA_DIR` to a writable path if `/data` is not
available locally.

## Requirements

- **Jellyfin** server and an admin API key.
- **Wizarr** connected to that Jellyfin server, with an API key, reachable by invitees
  at a **public URL** (the browser flow happens on Wizarr; a Cloudflare Tunnel or
  reverse proxy hostname works).
- **Seerr** with an admin API key.
- **Questorr** with a dashboard admin login (its internal API uses a cookie JWT; pin
  your Questorr image tag — see [Notes and caveats](#notes-and-caveats)).
- A **Discord application** invited with the `bot` and `applications.commands`
  scopes.

### Discord permissions and intents

| Feature | Requirement |
| --- | --- |
| All member events: `AUTO_INVITE`, default role on join, blocklist rejoin detection, `member.joined` / `member.left` / `member.role_lost` webhooks | **Server Members Intent** (privileged). This intent is **required** — enable it in the Discord Developer Portal → your application → Bot → Privileged Gateway Intents → Server Members Intent. Without it, startup prints instructions and exits `1`. |
| Applying `USER_DEFAULT_DISCORD_ROLE_ID` on join | Bot permission `Manage Roles`; the bot's highest role must sit **above** the default role. |
| Hiding `INVITES_CHANNEL_ID` after mapping (`HIDE_INVITE_CHANNEL`) | Bot permission `Manage Channels` on that channel; the bot's highest role must sit **above the member's highest role** (members with `Administrator` bypass overwrites and cannot be hidden). |
| Admin `/kick` Discord kick | Bot permission `Kick Members`; the bot's highest role must sit **above the target member's highest role**. |
| Admin notifications (`ADMIN_CHANNEL_ID`) | Bot can see the channel and send messages there. |
| Slash commands, DMs, invite links, relay files | Bot scope + `applications.commands` scope. Members must allow DMs from server members to receive invite links, relayed files and lifecycle notices. |
| `/link-existing`, `/kick`, `/suspend`, `/unsuspend`, `/guestpass`, `/unblock`, and `/invite @user` | Invoking user needs **Manage Server** (`manage_guild`; `Administrator` also passes) by default. The six purely admin commands are registered with `default_permissions(manage_guild=True)`, which Discord admins can override per command in Server Settings → Integrations; `/invite @user` checks Manage Server in the handler. |
| Self-serve `/invite` | Open to everyone by default, subject to `SELF_SERVE`, `INVITES_CHANNEL_ID`, `ALLOWED_ROLE_IDS`, and the blocklist. |

Slash commands are guild-only. With `GUILD_ID` set they sync to that guild
immediately; without it they sync globally and can take up to an hour to appear.

## Configuration

All configuration is via environment variables (`.env` is untracked; `.env.example`
is the template). Values marked **required** must be set. Validation collects every
problem into one error list; blank optional values use the defaults below. Booleans
accept `1/true/yes/on` and `0/false/no/off` (case-insensitive); list values are
comma-separated integers.

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| **Discord** | | | |
| `DISCORD_TOKEN` | yes | — | Bot token from the Discord Developer Portal |
| `GUILD_ID` | recommended | — | Guild ID to sync slash commands to immediately and to scope member events (otherwise commands sync globally and can take up to an hour) |
| `INVITES_CHANNEL_ID` | no | any channel | If set, self-serve `/invite` only works in this channel, and it is the channel hidden after mapping |
| `HIDE_INVITE_CHANNEL` | no | `true` | After a successful mapping, deny `View Channel` on `INVITES_CHANNEL_ID` for that member (requires `INVITES_CHANNEL_ID`; startup backfill hides it for already-mapped users) |
| `AUTO_INVITE` | no | `true` | DM an invite automatically when a new non-bot member joins |
| `USER_DEFAULT_DISCORD_ROLE_ID` | no | — | Role ID given to every new member on join, regardless of `AUTO_INVITE` |
| `ALLOWED_ROLE_IDS` | no | everyone | Comma-separated role IDs allowed to run self-serve `/invite` (empty = everyone in the channel) |
| `ADMIN_CHANNEL_ID` | no | off | Channel for mapping, failure and lifecycle notifications (empty = off) |
| `SELF_SERVE` | no | `true` | When `false`, members cannot run no-arg `/invite` ("Self-serve invites are disabled — ask an admin."); admin `/invite @user` and `AUTO_INVITE` are unaffected |
| `WATCH_ROLE_IDS` | no | empty | Comma-separated role IDs; removing one of these from a member emits `member.role_lost` (empty = disabled) |
| **Wizarr** | | | |
| `WIZARR_URL` | yes | — | Internal base URL the bot calls (e.g. `http://<host>:5690`) |
| `WIZARR_PUBLIC_URL` | yes | — | Public base URL guests open; prefixed to invitation paths |
| `WIZARR_API_KEY` | yes | — | Wizarr API key (Settings → API Keys) |
| `WIZARR_SERVER_IDS` | yes | — | Comma-separated Wizarr media server IDs (must contain at least one; see `GET /api/servers`) |
| `WIZARR_LIBRARY_IDS` | no | server defaults | Comma-separated Wizarr library IDs to restrict invites to |
| `WIZARR_EXPIRES_DAYS` | no | `1` | Invitation link expiry in days: `1`, `7`, `30`, `null` (or `none`) for no expiry; single-use is always enforced |
| `WIZARR_DURATION` | no | `unlimited` | Account access duration passed to Wizarr: `unlimited` or a number of days as a string |
| `WIZARR_ALLOW_DOWNLOADS` | no | `false` | Allow downloads for invited users |
| `WIZARR_ALLOW_LIVE_TV` | no | `false` | Allow Live TV for invited users |
| **Jellyfin** | | | |
| `JELLYFIN_URL` | yes | — | Internal base URL of Jellyfin |
| `JELLYFIN_API_KEY` | yes | — | Jellyfin admin API key |
| **Seerr** | | | |
| `SEERR_URL` | yes | — | Internal base URL of Seerr (API calls use `/api/v1`) |
| `SEERR_API_KEY` | yes | — | Seerr admin API key |
| **Questorr** | | | |
| `QUESTORR_URL` | yes | — | Internal base URL of Questorr |
| `QUESTORR_USERNAME` | yes | — | Questorr dashboard admin username |
| `QUESTORR_PASSWORD` | yes | — | Questorr dashboard admin password |
| **Lifecycle** | | | |
| `MAX_DURATION_DAYS` | no | `365` | Upper bound in days for `/suspend` and `/guestpass` durations (minimum 1; minimum duration is 1 minute; must be ≥ 1) |
| `GUESTPASS_EXPIRY_ACTION` | no | `disable` | On guest-pass expiry: `disable` (Jellyfin `IsDisabled=true`, keeps accounts/mapping; reversible) or `delete` (removes Jellyfin and Seerr users and the Questorr mapping) |
| `KICK_DELETE_SEERR` | no | `true` | `/kick` deletes the Seerr user and their Seerr requests (if `false`, Seerr is left untouched) |
| **Webhooks** | | | |
| `WEBHOOKS_FILE` | no | `$DATA_DIR/webhooks.yaml` (`/data/webhooks.yaml`) | Path to the YAML webhook config; missing or empty = webhooks disabled |
| **Runtime** | | | |
| `POLL_INTERVAL` | no | `30` | Seconds between Wizarr polls, maintenance sweeps and outbox drains (minimum 10) |
| `DATA_DIR` | no | `/data` | Directory for `usherr.db`, the default `webhooks.yaml` and legacy `state.json` import |
| `LOG_LEVEL` | no | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL` |

`DATA_PATH` is a Compose-only variable used by `compose.yaml` for the host volume
path; it is not read by the Python application.

### Where to get things

- **Discord IDs** (guild, channel, role): enable Developer Mode in Discord
  (User Settings → Advanced), then right-click → Copy Server ID / Copy Channel ID /
  Copy Role ID.
- **Wizarr API key:** Wizarr admin → Settings → API Keys.
- **Wizarr server / library IDs:** `GET {WIZARR_URL}/api/servers` and
  `GET {WIZARR_URL}/api/libraries` with header `X-API-Key: <key>`.
- **Questorr:** usherr logs in with the dashboard admin account and caches the auth
  cookie, re-logging in on 401/403.

## Commands

Full semantics are in [docs/COMMANDS.md](docs/COMMANDS.md). All command responses are
ephemeral.

| Command | Who can run it | What it does |
| --- | --- | --- |
| `/invite [user]` | Everyone (self-serve, gated by `SELF_SERVE`, channel, `ALLOWED_ROLE_IDS`, blocklist); with `user`: Manage Server (default) | No `user`: send the caller a personal invite link. With `user`: send an invite to that member, bypassing self-serve gates (refuses bots, outside-guild users and blocklisted users) |
| `/link-existing member seerr_user` | Manage Server (default) | Link a Discord member to an existing Seerr user (by numeric id or exact case-insensitive username/display name/email) without an invite |
| `/kick member [reason] [confirm]` | Manage Server (default) | Full offboarding: blocklist, pending invite removal, Jellyfin/Seerr/Questorr cleanup, Wizarr user cleanup (best effort), Discord kick. Preview unless `confirm:true` |
| `/suspend member duration [reason]` | Manage Server (default) | Disable the member's Jellyfin account until `duration` elapses (or `/unsuspend`) |
| `/unsuspend member` | Manage Server (default) | End an active suspension early and reconcile Jellyfin access |
| `/guestpass member duration [reason]` | Manage Server (default) | Grant temporary access for `duration`: new guestpass-scoped invite, replace a pending invite, or set/replace expiry on an existing account |
| `/unblock member` | Manage Server (default) | Remove a member from the blocklist (does not restore media accounts) |

`/kick`, `/suspend`, `/unsuspend`, `/guestpass` and `/unblock` are registered with
`default_permissions(manage_guild=True)` and `/link-existing` likewise; Discord
admins can adjust each command's permissions in Server Settings → Integrations.
`/invite` is open by default; its admin check for the optional `user` target is done
in the handler.

## Behaviour and invariants

- **One pending invite per Discord user** (enforced by a unique partial index in
  SQLite and by the invite service). Re-running `/invite` re-DMs the existing pending
  link; if the stored invite was used but mapping hasn't finished it says so and the
  poll keeps retrying; if the user is already mapped it refuses with "already set
  up". Expired invites are marked `expired` and the next `/invite` (or `/guestpass`)
  issues a fresh one.
- **DM failures clean up:** if the invite DM cannot be delivered (`DMs closed`), the
  freshly created Wizarr invitation is deleted and no user/invitation state is
  stored.
- **Provisioning:** the poll retries mapping every `POLL_INTERVAL`; after 3 failed
  attempts the admin channel is notified once for that user (counter resets on
  success). Invitation labels are `discord:<user id> (<username>)` (guest passes use
  `guestpass:<user id> (<username>)`) so invites can be traced in Wizarr.
- **Auto-invite and join handling:** on join (non-bot member in the configured
  guild), usherr emits `member.joined`, applies `USER_DEFAULT_DISCORD_ROLE_ID`
  first if set, then checks the blocklist. A blocklisted rejoiner gets **no** invite
  and the admin channel is notified. Already-mapped or already-used users are
  skipped; a still-pending invite is re-sent instead of duplicated; otherwise a new
  invite is issued with source `auto` (the onboarding gate still runs). Onboarding
  `INVITES_CHANNEL_ID` / `ALLOWED_ROLE_IDS` gates do not apply to auto-invites. If
  the member has DMs closed, the invite is cleaned up and the admin channel is told
  they can run `/invite` once DMs are open. A member leaving emits `member.left`;
  losing a role in `WATCH_ROLE_IDS` emits `member.role_lost` — neither deletes media
  accounts automatically.
- **Blocklist:** `/kick` adds the blocklist entry **before** the Discord kick so a
  rejoin cannot race auto-invite. Blocklisted users get no auto-invite, cannot run
  self-serve `/invite`, are refused by admin `/invite @user`, and are refused by
  `/guestpass`. `/unblock` only removes the blocklist row; accounts are not
  restored. `/kick` never deletes the `users` row (it marks status `kicked` and
  retains identifiers for audit).
- **Suspension and guestpass precedence:** access state is derived, not guessed.
  `reconcile_access` computes whether the Jellyfin account should be disabled:
  disabled iff there is an active suspension **or** the latest guestpass is expired
  with action `disable`. Suspensions never stack (re-running `/suspend` updates
  `ends_at`); guest passes never stack (re-running `/guestpass` replaces the expiry
  on the single open row). A suspension beats a guest pass: the account stays
  disabled while a suspension is active. Re-enabling only happens once neither
  condition requires disabled. `/suspend` refuses to take ownership of a Jellyfin
  account that is already disabled outside usherr; server admin/owner accounts
  cannot be disabled by Jellyfin and the 403 is surfaced clearly. Expiry `delete`
  removes the Jellyfin user, Seerr user and Questorr mapping and sets status
  `guestpass_expired` (re-invite needed before another guest pass); `disable`
  keeps them and marks the guestpass `expired`.
- **Partial-failure reporting:** `/kick` runs every step independently, tolerates
  already-gone (404) resources, and continues after failures so one unreachable
  service does not leave the user half-removed. Step results are reported to the
  admin channel (`ADMIN_CHANNEL_ID`); the invoking admin gets an ephemeral summary
  (preview, completed, or completed with issues). A blocklist write failure aborts
  the kick before any other change.
- **Hiding the invites channel:** after mapping, `hide_invite_channel` adds a member
  overwrite denying `View Channel` on `INVITES_CHANNEL_ID`. Failure is non-fatal
  (the mapping completes and the admin channel is alerted). On startup, usherr
  backfills hiding for every `mapped` user whose `channel_hidden` is not true.
  `HIDE_INVITE_CHANNEL=false` or an empty `INVITES_CHANNEL_ID` disables hiding.
- **User statuses:** `pending` → `used` → `mapped`, or `expired`, `kicked`,
  `guestpass_expired`. Invitation statuses: `pending`, `used`, `expired`, `deleted`.
  Sources: `command`, `admin`, `auto`, `manual` (`/link-existing`), `guestpass`.
- **Webhooks:** see [docs/WEBHOOKS.md](docs/WEBHOOKS.md). Every state change records
  an event in the `events` table and matching outbound hooks are delivered from a
  persistent SQLite outbox with retries. `onboarding.requested` gates run inline
  before an invite is minted; their failures block onboarding by default and their
  responses can relay a DM message and up to 5 files (7 MiB decoded total) to the
  member.

## Security notes

- **No secrets in logs:** API clients and the webhook delivery client never log
  request headers, tokens, passwords or request bodies. Delivery errors carry only
  the HTTP status and a short response snippet; error strings are truncated.
- **`.env` is untracked:** `.env` and `.env.*` (except `.env.example`) are gitignored;
  never commit real credentials or a real `webhooks.yaml` (also gitignored).
- **`/data` is secret-bearing:** `usherr.db` stores expanded webhook URLs, headers
  and bodies in `webhook_outbox` (for example a `Authorization: Bearer ...` header
  resolved from an env reference), plus Discord user IDs and account identifiers.
  `state.json.migrated` keeps the legacy records too. Restrict permissions on the
  data directory to the container user (for example `chmod 700` on the host
  directory and treat backups as sensitive). `webhooks.yaml` also lives there and
  should be readable only by that user; prefer `${ENV_VAR}` references over literal
  secrets in the file.
- **Webhook signing and TLS:** optional HMAC-SHA256 signing via a per-hook `secret`
  (`X-Usherr-Signature: sha256=<hex>` over the exact request body). TLS certificate
  verification stays on for all outbound HTTP; there is no option to disable it —
  use `https://` webhook URLs.
- **Webhook relay limits:** gate responses may supply `dm_message` (capped at 1900
  characters) and up to 5 `dm_files` with a total decoded size of 7 MiB; invalid
  filenames/base64 and oversized entries are ignored with a warning. usherr never
  follows URLs or executes anything from a webhook response.
- **Destructive defaults:** `/kick` deletes the Seerr user (including their Seerr
  requests) by default — set `KICK_DELETE_SEERR=false` to keep Seerr. Guest-pass
  expiry defaults to reversible `disable`; `GUESTPASS_EXPIRY_ACTION=delete` removes
  Jellyfin, Seerr and Questorr data. `/kick` requires `confirm:true` to execute.
- **SQLite storage:** keep `/data` on a local disk/dataset (WAL mode is unreliable
  on some network filesystems) and run a single bot instance (Discord's gateway
  already implies one connection).

## Upgrade and migration from `discord-invite-bot`

- **New image:** `ghcr.io/mrccodes/discord-invite-bot` → `ghcr.io/mrccodes/usherr`.
  Update your `compose.yaml`/stack to the new image (see
  [Quick start](#quick-start-docker-compose--dockge)). The code is now baked into the
  image: remove any host `bot.py` bind mount. The old `bot.py` no longer exists in
  the project.
- **Keep `/data`:** existing env var names are unchanged; keep your `.env` and point
  the same host data directory at `/data`. The app still defaults to `DATA_DIR=/data`.
- **Automatic state migration:** on first start with no `usherr.db`, an existing
  `$DATA_DIR/state.json` is imported into SQLite (users, invitations, `used_by`,
  error counters, `channel_hidden`, statuses including `source: "manual"` → mapped)
  and renamed to `state.json.migrated`. If `usherr.db` already has users/invitations
  or `state.json.migrated` exists, the import is skipped. A malformed legacy file is
  logged and renamed; usherr starts with an empty database.
- **Server Members Intent is now required:** previously it was only needed for
  `AUTO_INVITE` / default role; usherr now always requests and requires it (blocklist
  rejoin detection and member events). Enable **Server Members Intent** in the
  Discord Developer Portal before upgrading, or startup exits `1` with instructions.
- **New command permissions:** the new admin commands default to **Manage Server**;
  adjust in Server Settings → Integrations if needed. Ensure the bot has
  `Kick Members` for `/kick`. New optional env vars (`SELF_SERVE`,
  `MAX_DURATION_DAYS`, `GUESTPASS_EXPIRY_ACTION`, `KICK_DELETE_SEERR`,
  `WATCH_ROLE_IDS`, `WEBHOOKS_FILE`) can be left unset for defaults.
- **GitHub/GHCR rename is manual:** renaming the GitHub repository and making the
  new `ghcr.io/<owner>/usherr` container package available are manual operator /
  maintainer actions, as is optionally publishing the old image name as a
  deprecation alias. Environment variable names, the `/data` path and state are
  preserved so existing deployments only need the new image and compose file.

## Development and tests

Requires Python 3.12 and uv. Full setup, test layout, architecture contracts, Docker
build, CI and release procedures are in [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).

```bash
uv sync --frozen
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run pytest --cov=usherr --cov-fail-under=85
uv build
uv run usherr --check-config
```

## Notes and caveats

- **Questorr's `/api/user-mappings` and `/api/seerr-users`** are Questorr's internal
  dashboard API (cookie JWT from `/api/auth/login`), not a documented versioned API.
  If a Questorr update changes them, mapping fails — usherr keeps retrying and
  alerts the admin channel. Pin your Questorr image tag.
- Seerr's import payload field is `jellyfinUserIds` (not `jellyfinIds`, a known docs
  typo).
- Jellyfin is queried with `Authorization: MediaBrowser Token="<api key>"`; the
  legacy `X-Emby-Token` header returns 401 on Jellyfin 10.11+ / 12.
- Wizarr's invitation API can return `used_by` as the ORM repr (`"<User 6>"`) instead
  of the username; usherr resolves the numeric id via `GET /api/users` before
  looking the user up in Jellyfin. A plain username is used as-is.
- Wizarr's invitation `url` from the API is a path (`/j/<code>`), so usherr prefixes
  `WIZARR_PUBLIC_URL`.
- Wizarr has no invitation-update endpoint: changing a pending invite requires
  delete + create (guest passes do this). Per-user expiry
  (`PUT /api/users/{id}/update-expiry`) is best-effort; usherr's scheduler and
  database are the authoritative expiry engine.
- Deleting `usherr.db` (and `state.json.migrated` if you want to re-import) forgets
  existing invite/mapping tracking and blocklist/suspension/guestpass records;
  accounts already stored in Jellyfin, Seerr and Questorr are unaffected.
- Because it's a plain Discord bot, the same bot token can still be used by other
  REST-only scripts (cron jobs, dashboards, etc.) — this process just adds a Gateway
  connection for interactions.
