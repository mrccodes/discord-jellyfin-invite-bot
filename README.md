# usherr

usherr is a Discord bot that manages the full lifecycle of media-server access for a
single server: self-serve, admin, auto-invited and guest-pass onboarding through the
**Wizarr → Jellyfin → Seerr → Questorr** chain, admin lifecycle controls (kick,
suspend, guestpass, blocklist), and generic outbound webhooks so automation such as
n8n can handle VPN onboarding and offboarding. It is configured through a Web UI on
port **8701**. usherr itself contains no VPN provider integrations.

> [!NOTE]
> **AI disclaimer:** The code in this project was written and tested by AI —
> DeepSeek V4.1 Flash, GLM-5.2, and Hy4.1 Flash — with architecture review passes,
> and hasn't been thoroughly reviewed or tested by hand. It works for my setup, but
> it may have bugs or security issues, so please look it over before running it on
> your own server.

## Quick start (Docker Compose / Dockge)

Configuration lives in the Web UI; `.env` only holds a few bootstrap values. The
container boots the UI first on port **8701** (a nod to Usher's 2001 album *8701*),
then the 7-step setup wizard collects your Discord and media-stack settings and
starts the bot in-process.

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
   `USHURR_ENCRYPTION_KEY` — **exactly 32 characters** from the base64 alphabet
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

### Bootstrap environment variables

| Variable | Default | Notes |
| --- | --- | --- |
| `WEB_UI_PORT` | `8701` | Web UI listen port; Compose publishes it on the same port. |
| `USHURR_ENCRYPTION_KEY` | unset | Optional 32-character base64-alphabet key for AES-256-GCM encryption at rest. No default, no key file. |
| `DATA_DIR` | `/data` | Directory for `usherr.db` and legacy `state.json` import. |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL`. |

`DATA_PATH` is Compose-only. Everything else — Discord, Wizarr, Jellyfin, Seerr,
Questorr, onboarding rules, webhooks, security — is configured in the Web UI. Full
operator documentation is in the UI under **Documentation** (`/docs`).

## Discord requirements

- A Discord application invited with the `bot` and `applications.commands` scopes.
- **Server Members Intent** enabled (Developer Portal → Bot → Privileged Gateway
  Intents). It is required for startup, member events, auto-invite and blocklist
  rejoin detection.
- Bot permissions: **Manage Roles** (assign the onboarding role, then swap to the
  member role after mapping; the bot's highest role must sit **above** both roles),
  **Kick Members** for `/kick`, and access to the admin channel. **Manage Channels**
  is only needed while using the legacy `HIDE_INVITE_CHANNEL` compatibility mode.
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
- Encryption is opt-in via `USHURR_ENCRYPTION_KEY`; existing secrets can be encrypted with one click.
- Renaming the GitHub repo / publishing the new GHCR image path is a manual action. Details are in the UI docs at `/docs/upgrade`.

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
