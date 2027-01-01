# usherr

<p align="center">
  <img src="assets/usherr.svg" alt="usherr icon" width="128" />
</p>

usherr is a Discord bot that manages the full lifecycle of media-server access for a
single server: self-serve, admin, auto-invited and guest-pass onboarding through the
**Wizarr → Jellyfin → Seerr → Questorr** chain, admin lifecycle controls (kick,
suspend, guestpass, blocklist), and generic outbound webhooks so automation such as
n8n can handle VPN onboarding and offboarding. It is configured through a Web UI on
port **8701**. usherr itself contains no VPN provider integrations.

> [!NOTE]
> **AI disclaimer:** The code in this project was written and tested by AI —
> DeepSeek V4.1 Flash, GLM-5.3, and Hy4.1 Flash — with architecture review passes,
> and hasn't been thoroughly reviewed or tested by hand. It works for my setup, but
> it may have bugs or security issues, so please look it over before running it on
> your own server.

## Prerequisites & integrations

Have these running and reachable from the usherr container before finishing setup:

| Integration | Status | What usherr uses it for |
| --- | --- | --- |
| [Discord](https://discord.com/developers/applications) | **Required** | Slash commands, member events, onboarding role swap, DMs |
| [Jellyfin](https://github.com/jellyfin/jellyfin) | **Required** | Media accounts and access enable/disable (suspensions, guest passes) |
| [Wizarr](https://github.com/wizarrrr/wizarr) | **Required** | Single-use invite links and Jellyfin account creation |
| [Seerr](https://github.com/seerr-team/seerr) | **Required** | Request-account import and cleanup on `/kick` |
| [Questorr](https://github.com/Jellyforge-Dev/Questorr) | **Required** | Discord ↔ Seerr user mapping |
| [n8n](https://n8n.io/) / any HTTP webhook receiver | Optional | VPN onboarding/offboarding via generic outbound webhooks (no native VPN integrations) |

All four media-stack integrations are required to complete the setup wizard. The
`/webhooks` page only configures **generic outbound HTTP hooks** — usherr has no VPN
code of its own. If you want VPN onboarding/offboarding (for example, an n8n workflow
that creates or removes a WireGuard client peer on your router and returns a `.conf`
file in the onboarding DM), point a hook at your own automation; see `/docs/webhooks`
for the event catalog and n8n recipes.

## Quick start (Docker Compose / Dockge)

Configuration lives in the Web UI; `.env` only holds a few bootstrap values. The
container boots the UI first on port
[**8701**](https://en.wikipedia.org/wiki/8701), then the 8-step setup wizard collects
your Discord and media-stack settings and starts the bot in-process.

`compose.yaml` in this repo is Dockge-ready:

```yaml
services:
  usherr:
    image: ghcr.io/mrccodes/usherr:latest
    container_name: usherr
    restart: unless-stopped
    user: "568:568"
    ports:
      - "${WEB_UI_PORT:-8701}:${WEB_UI_PORT:-8701}"
    env_file: .env
    volumes:
      - ${DATA_PATH:-./data}:/data
```

1. Create the data directory and give it to UID/GID `568` (or change `user:` in your
   copy of `compose.yaml` to the directory owner). `DATA_PATH` is read by Compose
   only and defaults to `./data`; inside the container the volume is always `/data`.

   ```bash
   mkdir -p /srv/usherr/data
   sudo chown 568:568 /srv/usherr/data
   ```

2. Copy `compose.yaml` and `.env.example` into your stack directory, rename
   `.env.example` to `.env`, and set `DATA_PATH` if needed. Optionally add
   `USHERR_ENCRYPTION_KEY` — **exactly 32 characters** from the base64 alphabet
   (`A-Za-z0-9+/=` or URL-safe `-_`). There is no default key and no key file; the
   wizard's **Generate a 32-character key** helper displays a candidate to paste
   into `.env` yourself. Without it, secrets are stored in plaintext and the UI
   warns; you can add it later and encrypt existing secrets with one click.
3. If the published GHCR package is private, make it public or run
   `docker login ghcr.io` with a `read:packages` token.
4. Start the stack (or click **Deploy** in Dockge) and open `http://<host>:8701`:

   ```bash
   docker compose up -d
   docker compose logs -f usherr
   ```

5. Complete the setup wizard and click **Finish Setup & Start Bot**. Optional
   validation without starting the bot:
   `docker compose run --rm usherr --check-config`.

### TrueNAS SCALE 25.10 (Goldeye)

TrueNAS SCALE 25.10 (**Goldeye**) runs Docker stacks on ZFS and redesigned the
**Datasets** and **Storage Dashboard** screens.

> **How TrueNAS paths map:** pools in **Storage → Datasets** (e.g. `storage` or
> `nvme-1`) live at `/mnt/<pool>/`. Creating a dataset named `usherr` under pool
> `storage` gives `/mnt/storage/usherr`; its `data` folder is
> `/mnt/storage/usherr/data`, which is mounted at `/data` in the container. Replace
> `<pool>` with your actual pool name.
>
> **Recommended: use a dedicated dataset.** Create a dedicated dataset for usherr's
> data on any local pool, then mount it at `/data`:
>
> ```yaml
> volumes:
>   - /mnt/<pool>/usherr/data:/data
> ```
>
> Replace `<pool>` with your pool name. The container runs as UID/GID 568 (`apps`),
> so that user needs write access to the dataset. Keep `/data` on **local ZFS**, never
> on an SMB/NFS share — SQLite WAL mode is unreliable on network filesystems.

1. **Create the `/usherr` dataset.** In **Storage → Datasets → Add Dataset**, create
   a dataset named `usherr` on any local pool and choose the **Apps** dataset preset
   (recommended). The **Apps** preset creates an NFSv4 ACL (Passthrough) with an ACE
   granting **modify control to group 568 (Apps)**; **Generic** creates POSIX Unix
   permissions (755). You do **not** need a separate `/data` dataset — just a `data`
   directory inside `/usherr` (created in step 2), or make `data` a child dataset if
   you want independent snapshots. The hidden `ix-apps` dataset is internal Docker
   storage — do not modify or share it.
2. **Set ownership on `/usherr` (covering `/data`).** TrueNAS SCALE's built-in `apps`
   user/group is **UID/GID 568**, which matches `user: "568:568"` in `compose.yaml`.
   Select the `/usherr` dataset → **Permissions** widget → **Edit** (the ACL Editor for
   NFSv4 or Unix Permissions Editor for POSIX). Set Owner and Owner Group to `apps`
   (568) with **Apply Owner** / **Apply Group** recursively. On an **Apps** preset
   dataset, group 568 already has a Modify ACE. Then from **System Settings → Shell**
   (or SSH), create `data` **first** and `chown -R` on the `/usherr` dataset root
   **afterwards** so the new `data` directory is covered too:

   ```bash
   ROOT=/mnt/<pool>/usherr
   mkdir -p "$ROOT/data"
   chown -R 568:568 "$ROOT"
   chmod 700 "$ROOT"
   getfacl "$ROOT"
   ```

   On an **Apps (NFSv4)** dataset, inherited ACL entries can override `chown`/`chmod`,
   so prefer the Permissions UI ACL Editor or strip ACLs in the UI before running
   `chown`. `setfacl -b` is for POSIX/Generic datasets only, not NFSv4.
3. **Install via YAML (recommended on 25.10).** In **Apps → Discover**, open the
   three-dot menu next to **Custom App** and choose **Install via YAML**. Enter a name
   that is lowercase alphanumeric, starts with a letter and may contain hyphens inside
   (for example `usherr`), then paste Compose YAML starting with `services:` or
   `name:`:

   ```yaml
   services:
     usherr:
       image: ghcr.io/mrccodes/usherr:latest
       container_name: usherr
       restart: unless-stopped
       user: "568:568"
       ports:
         - "8701:8701"
       environment:
         WEB_UI_PORT: "8701"
         DATA_DIR: /data
         # USHERR_ENCRYPTION_KEY: "replace-with-32-char-base64-key"
       volumes:
         - /mnt/<pool>/usherr/data:/data
   ```

   `env_file:` cannot be used with Install via YAML — put bootstrap variables inline
   under `environment:`. TrueNAS validates basic YAML syntax but **not** host paths or
   ports; a wrong `/mnt/...` path silently creates an empty folder, so double-check
   the `volumes:` host path. If the published GHCR package is private, make it public
   or run `docker login ghcr.io` from the shell first.
4. **Alternative: Custom App wizard.** **Apps → Discover → Custom App**: use image
   `ghcr.io/mrccodes/usherr:latest`, Run As user `568` / group `568`, **Storage
   Configuration** → **Host Path** `/mnt/<pool>/usherr/data` mounted to `/data`
   with **Enable ACL** adding ACE entries for UID/GID 568 (TrueNAS notes that mounting
   a host path does not automatically set permissions), port `8701` → `8701`, and
   individual environment variables `WEB_UI_PORT=8701`, `DATA_DIR=/data` and
   optionally `USHERR_ENCRYPTION_KEY` (the Custom App wizard takes individual
   variables rather than `env_file: .env`).
5. **Alternative: Dockge.** Dockge still works if installed. Paste `compose.yaml` and
   `.env` into a stack; `compose.yaml` keeps `- ${DATA_PATH:-./data}:/data` and
   `user: "568:568"` (matching TrueNAS SCALE's `apps` user/group). In `.env`, set
   `DATA_PATH` to an **absolute host path** pointing at your `data` directory, for
   example `DATA_PATH=/mnt/<pool>/usherr/data`. `DATA_PATH` is Compose-only — usherr
   itself does not read it — and must be absolute so Dockge mounts the dataset at
   `/data` rather than a folder inside the stack directory (its working directory is
   the stack folder, so the relative default `./data` would end up in the wrong place).
6. **Ports.** The TrueNAS GUI uses ports 80/443, so `8701` is normally free. Some
   media stacks use `8701` as an alternative qBittorrent Web UI port; if it is taken,
   set `WEB_UI_PORT` to a free port (and both sides of `ports:` in Install via YAML,
   for example `"8702:8702"` with `WEB_UI_PORT: "8702"`).
7. **Snapshots and backups.** Create snapshots with **Data Protection → Periodic
   Snapshot Tasks** for the usherr dataset. Snapshots capture `usherr.db`, which is
   secret-bearing (Discord IDs, webhook header templates). Stop the container briefly
   before a snapshot for a guaranteed consistent SQLite WAL state, and restrict
   access to replicated snapshots. Back up `USHERR_ENCRYPTION_KEY` **separately** from
   the dataset — without it, encrypted secrets cannot be decrypted. TrueNAS SCALE
   25.10's automatic apps pool migration applies to `ix-apps` (internal Docker
   storage) and does not move your separate data dataset, but re-check the host path
   after a pool migration.

### Bootstrap environment variables

| Variable | Default | Notes |
| --- | --- | --- |
| `WEB_UI_PORT` | `8701` | Web UI listen port; Compose publishes it on the same port. |
| `USHERR_ENCRYPTION_KEY` | unset | Optional 32-character base64-alphabet key for AES-256-GCM encryption at rest. No default, no key file. |
| `DATA_DIR` | `/data` | Directory for `usherr.db` and legacy `state.json` import. |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL`. |

`DATA_PATH` is Compose-only. Everything else — Discord, Wizarr, Jellyfin, Seerr,
Questorr, onboarding rules, webhooks, security — is configured in the Web UI. Full
operator documentation is in the UI under **Documentation** (`/docs`).

## Authentication & users

usherr has **no default Web UI credentials** and no passcode backdoor.

- **First run:** when the database has zero Web UI users, opening
  `http://<host>:8701` shows **Create admin account** (username + password of at least
  12 characters + confirm). Submitting creates the first administrator with all
  permissions and signs you in. This bootstrap is atomic; once any account exists it
  returns `409`.
- **Upgrading from v2.0.0:** the old passcode sign-in was removed and existing
  passcode sessions no longer work. The upgraded database has zero Web UI users, so
  the **first visitor must bootstrap the admin account immediately** — do it before
  exposing the UI to anyone else.
- **Sessions:** accounts sign in with username/password. Passwords are stored as
  salted PBKDF2-HMAC-SHA256 hashes; sessions are server-side and use an `HttpOnly`
  cookie with a **30-day sliding expiry** and **no idle timeout** (refreshed on every
  request). Cookies are marked `Secure` over HTTPS / `X-Forwarded-Proto: https`.
- **CSRF:** mutating API requests require the session-bound `X-CSRF-Token` header.
- **Sign out** (sidebar) revokes the session on the server and returns to the sign-in
  screen. Failed logins are rate limited (10 failures per IP per 60 seconds → `429`).
- **Users & permissions:** manage accounts on **Users** (`/users`, gated on
  `users:manage`). Administrators can create restricted users below admin with
  individual permission checkboxes and quick presets: **Read-only**, **Operator** and
  **Custom**. `users:manage` can create and manage **non-admin** users only: it cannot
  modify administrator accounts (password, disable, delete or permissions require an
  administrator), cannot grant permissions the caller does not hold, and cannot grant
  `users:manage` or `security:manage`. Restricted users never become administrators.
  Any signed-in user can change their own password on **My account** (`/account`),
  which keeps the current session and revokes their other sessions. Disabling a user
  revokes their sessions immediately; re-enabling does not revive old cookies. The
  last active administrator cannot be disabled or deleted. The backend enforces every
  permission check.
- **Permissions:** `settings:read`, `settings:write`, `webhooks:read`,
  `webhooks:write`, `security:reveal`, `security:manage`, `users:manage`,
  `setup:manage`. Administrators bypass all checks.
- **Locked out?** There is no CLI password-reset flag. As a last resort, stop the
  container, back up `usherr.db`, and remove the Web UI accounts and sessions:
  `sqlite3 /path/to/data/usherr.db "DELETE FROM webui_sessions; DELETE FROM webui_users;"`.
  Restart the container and the **Create admin account** screen returns (user data,
  settings, Discord data and webhooks are untouched).

Full details are in the in-app docs at `/docs/authentication` and `/docs/security`.

## Discord requirements

Create and invite the bot in the Discord Developer Portal:

1. Open the [Discord Developer Portal](https://discord.com/developers/applications)
   → **New Application**, name it `usherr`, and create it.
2. Open the **Bot** tab → set the bot username to `usherr` → **Reset Token** and
   **Copy** the token → paste it into **Setup → Discord → Discord Bot Token**.
   Treat the token like a password; reset it if it leaks.
3. Open **OAuth2 → URL Generator** → select the scopes `bot` and
   `applications.commands` → select the bot permissions:
   - **Manage Roles** (assign the onboarding role, then swap to the member role
     after mapping; the bot's highest role must sit **above** both roles)
   - **Kick Members** for `/kick`
   - **View Channels** and **Send Messages**
   - **Manage Channels** only while using the legacy `HIDE_INVITE_CHANNEL`
     compatibility mode

   Open the generated URL and click **Add to Server** to invite the bot.
4. Open **Bot → Privileged Gateway Intents** and enable **Server Members Intent**.
   It is required for startup, member events, auto-invite and blocklist rejoin
   detection.
5. In the Web UI, click **Setup → Discord → Check guild access & permissions**
   (or the equivalent check on the Discord settings page). It verifies the token,
   guild membership, slash-command scope and required permissions, and shows an
   **Invite / re-invite bot to your server** link if anything needs fixing.

Common errors:

- **401 Unauthorized** — the bot token is wrong or stale. Copy a fresh token from
  Developer Portal → your app → **Bot** → **Reset Token** and paste it in
  **Setup → Discord**.
- **403 / 50001 Missing Access** during slash-command sync — the bot is not in the
  configured guild, or it was invited without the `applications.commands` scope.
  Use **Check guild access & permissions** and re-invite with both `bot` and
  `applications.commands` scopes.

Other requirements:

- Members must allow DMs from server members to receive invite links and notices.
- Admin commands default to **Manage Server** (`default_permissions`), adjustable in
  Server Settings → Integrations.

The media stack expects Wizarr connected to Jellyfin, plus Seerr and Questorr; keys
and connection tests are covered in the setup wizard and `/docs/setup-walkthrough`.

## Commands

All commands are guild-only and respond ephemerally. Full semantics are in the UI
docs at `/docs/commands`.

| Command | Who can run it | What it does |
| --- | --- | --- |
| `/invite [user]` | Everyone (self-serve, gated); with `user`: Manage Server (default) | Send a personal invite link (or invite another member as an admin). |
| `/link-existing member seerr_user` | Manage Server (default) | Link a member to an existing Seerr user without an invite; swaps roles. |
| `/kick member [reason] [confirm]` | Manage Server (default) | Preview unless `confirm:true`; full offboarding and blocklist. |
| `/suspend member duration [reason]` | Manage Server (default) | Disable Jellyfin access until the duration elapses. |
| `/unsuspend member` | Manage Server (default) | End a suspension early and reconcile access. |
| `/guestpass member duration [reason]` | Manage Server (default) | Grant temporary access (invite, pending invite replacement, or expiry on an existing account). |
| `/unblock member` | Manage Server (default) | Remove a blocklist entry (accounts are not restored). |

## Upgrading from the original bot (`main`)

- Original `bot.py` + `.env` variable names are read **once** to seed the settings table and pre-fill the UI; UI-saved values are never overwritten by env.
- Existing `state.json` is imported automatically into SQLite and renamed `state.json.migrated`.
- `HIDE_INVITE_CHANNEL` is only a one-time upgrade seed (main defaulted it to `true`;
  if unset or `true` with `INVITES_CHANNEL_ID` set, channel hiding is preserved).
  Neither it nor `HIDE_CHANNELS_AFTER_ONBOARDING` is a supported v2 setting; the UI
  offers a one-click switch to role-based channel access.
- Webhooks live in the database and are managed on `/webhooks`; there is no YAML config file.
- Encryption is opt-in via `USHERR_ENCRYPTION_KEY`; existing secrets can be encrypted with one click.
- Renaming the GitHub repo / publishing the new GHCR image path is a manual action. Details are in the UI docs at `/docs/upgrade`.
- On TrueNAS SCALE 25.10 (Goldeye), keep the same ZFS dataset and stop the container before snapshotting or upgrading. 25.10's automatic apps pool migration affects `ix-apps`, not your separate data dataset — re-check the host path after a pool migration.

## Releases and versioning

The version is defined once in `src/usherr/__init__.py` (`__version__`);
`pyproject.toml` reads it via hatchling (`dynamic = ["version"]`), so the wheel,
`usherr --version`, startup logs and `/api/system/status` always agree.

- **Pull requests / feature branches:** CI only (tests, coverage gate, lint, mypy,
  frontend build/tests, `uv build`, Docker build sanity). Nothing is published.
- **Push to `main`:** CI + rolling multi-arch GHCR image tagged `:latest` and
  `:<sha>`. No semver tags and **no GitHub Release** — this keeps Dockge's `:latest`
  up to date and gives a per-commit rollback tag. `:latest` is **only** moved by `main`.
- **Push a `vX.Y.Z` tag:** CI + immutable semver image tagged `:X.Y.Z`, `:X.Y`, `:X`,
  `:<sha>` (does **not** move `:latest`) **and** a GitHub Release with generated notes
  plus the `.whl`/`.tar.gz` artifacts attached. The release job checks that the tag
  matches `__version__`. Pre-release tags like `v2.0.0-rc.1` publish only
  `:2.0.0-rc.1` and `:<sha>` (plus a prerelease GitHub Release).

To cut a release: update `CHANGELOG.md`, bump `__version__` (e.g. `2.0.1`), commit,
then tag and push the tag (`git tag v2.0.1 && git push origin v2.0.1`). You can tag
and test a release candidate from a feature branch before merging to `main` and
moving `:latest`. No PyPI publishing is configured; distribution is the GHCR image
and GitHub Release assets.

## Credits

Thanks to [@Gasi-Code](https://github.com/Gasi-Code) for recommending the generic
outbound webhook feature that became usherr's VPN onboarding/offboarding support.

## Contributing & translations

Found a bug? [Open an issue](https://github.com/mrccodes/usherr/issues)
with your version, deploy method, steps to reproduce, and redacted logs. Pull requests
are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md) for the short version (branch from
`main`, run the checks, keep PRs focused).

Want to help in another language? usherr ships English only today and we prefer
**human-written translations** (no raw machine-translated dumps or AI-generated language
packs). See the
**Translate** page in the Web UI (`/translate`) or
[translations.md](src/usherr/webui/docs/translations.md).

## Development and tests

Requires Python 3.12 with [uv](https://docs.astral.sh/uv/) and Node 22 with npm for
the Web UI. Operator documentation lives inside the app under **Documentation**
(`/docs`, UI docs are in `src/usherr/webui/docs/`). The built SPA is bundled in
`src/usherr/webui/static/`; rebuild it from `frontend/` after frontend changes.

```bash
uv sync --frozen
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run pytest --cov=usherr --cov-fail-under=85
uv build

cd frontend
npm ci
npm test
npm run build
```
