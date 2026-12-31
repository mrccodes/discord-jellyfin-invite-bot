# Discord Jellyfin Invite Bot

A small always-on Discord bot that lets server members self-serve a Jellyfin invite with
`/invite`, then wires everything else up automatically once the invite is claimed:
**Wizarr** creates the Jellyfin account, **Seerr** gets the matching request account, and
**Questorr** gets the Discord ↔ Seerr user mapping.

> [!NOTE]
> The code in this project was written and tested by AI (DeepSeek V4.1 Flash) and hasn't been thoroughly reviewed or tested by hand. It works for my setup, but it may have bugs or security issues, so please look it over before running it on your own server.

## How it works

1. A member runs `/invite` in the configured channel — or, with `AUTO_INVITE` on (the
   default), the bot does this step automatically the moment someone joins the server.
2. The bot creates a single-use [Wizarr](https://github.com/wizarrrr/wizarr) invitation and
   DMs the link to the member.
3. The member opens the link and creates their Jellyfin account through Wizarr's invite
   wizard (Wizarr creates the account on the Jellyfin server).
4. A background poll notices the invitation was used (`status: "used"`, `used_by` = Jellyfin
   username) and completes the chain:
   - looks the user up in Jellyfin (`GET /Users`),
   - imports the user into [Seerr](https://github.com/seerr-team/seerr)
     (`POST /api/v1/user/import-from-jellyfin`, or looks up an existing Seerr user),
   - maps the Discord user to that Seerr user in
     [Questorr](https://github.com/Jellyforge-Dev/Questorr) (`POST /api/user-mappings`).
5. The member gets a DM confirming the link; the bot then hides the invite channel from them
   (member overwrite `view_channel=False`). An optional admin channel gets a line for every
   mapping (and for failures that keep retrying).

Because it's a plain Discord bot, the same bot token can still be used by other REST-only
scripts (cron jobs, dashboards, etc.) — this process just adds a Gateway connection for
interactions.

## Requirements

- A Jellyfin server and an admin API key
- Wizarr connected to that Jellyfin server, with an API key, reachable by invitees at a
  **public URL** (the browser flow happens on Wizarr, so guests need to load it from wherever
  they are; a Cloudflare Tunnel / reverse proxy hostname works)
- Seerr with an admin API key
- Questorr with a dashboard admin login
- A Discord application invited with the `bot` and `applications.commands` scopes.
  - With `AUTO_INVITE` on (default) or `USER_DEFAULT_DISCORD_ROLE_ID` set, enable
    **Server Members Intent** for the bot in the Discord Developer Portal
    (Bot → Privileged Gateway Intents). Without it the bot can still run when
    `AUTO_INVITE=false` and no default role is configured — no privileged intents are
    needed then.
  - To assign a role on join (`USER_DEFAULT_DISCORD_ROLE_ID`), the bot needs
    `Manage Roles` and its role must sit above that role.
  - To hide the invites channel from members after signup, the bot needs `Manage Channels`
    on that channel **and its highest role must be above the member's highest role** (a
    member with no roles only has `@everyone`, which any bot role is above — but a member
    with a role placed higher than the bot's role cannot be managed; `Administrator`
    bypasses overwrites entirely).

## Deploy

The repo ships a small image (Python 3.12 + `discord.py`, code is **not** baked in):

```
ghcr.io/mrccodes/discord-invite-bot:latest
```

The GitHub Actions workflow (`.github/workflows/build.yml`) builds `linux/amd64` +
`linux/arm64` on every push to `main` or manual dispatch, tagged `:latest` and `:<sha>`.
The package is private by default — either make it public in the package settings or
`docker login ghcr.io` on the host with a `read:packages` token.

Layout on the host (adjust paths to taste):

```
/path/to/discord-invite-bot/
  bot.py              # mount read-only at /app/bot.py
  data/               # mount at /data; only writable path (state.json lives here)
```

Copy `compose.yaml` + `.env` into your stack directory (e.g. a Dockge stack), fill in `.env`,
and deploy. Build it yourself instead with:

```bash
docker build -t discord-invite-bot .
```

or run without Docker: Python 3.12 + `pip install "discord.py>=2.4,<3"` then
`python3 bot.py` with the same env vars.

## Configuration

All configuration is via environment variables; `.env` in this repo is the blank template.
Values marked **required** must be set.

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `DISCORD_TOKEN` | yes | — | Discord bot token |
| `GUILD_ID` | recommended | — | Guild (server) ID to sync slash commands to. Without it commands sync globally and can take up to an hour to appear |
| `INVITES_CHANNEL_ID` | no | any channel | If set, `/invite` only works in this channel |
| `HIDE_INVITE_CHANNEL` | no | `true` | After a successful mapping, deny `View Channel` on `INVITES_CHANNEL_ID` for that member |
| `AUTO_INVITE` | no | `true` | DM an invite automatically when a new member joins the server (requires Server Members Intent) |
| `USER_DEFAULT_DISCORD_ROLE_ID` | no | — | Role ID given to every new member on join (e.g. `Viewer`); applied on join regardless of `AUTO_INVITE`. Requires Manage Roles + Server Members Intent |
| `ALLOWED_ROLE_IDS` | no | everyone | Comma-separated role IDs allowed to run `/invite` |
| `ADMIN_CHANNEL_ID` | no | off | Channel for mapping success/failure notifications |
| `WIZARR_URL` | yes | — | Internal base URL of Wizarr (what the bot calls, e.g. `http://<host>:5690`) |
| `WIZARR_PUBLIC_URL` | yes | — | Public base URL guests open (the bot prefixes it to the invitation path) |
| `WIZARR_API_KEY` | yes | — | Wizarr API key (Wizarr → Settings → API Keys) |
| `WIZARR_SERVER_IDS` | yes | — | Comma-separated Wizarr media server IDs (`GET /api/servers`) |
| `WIZARR_LIBRARY_IDS` | no | server defaults | Comma-separated Wizarr library IDs to restrict invites to |
| `WIZARR_EXPIRES_DAYS` | no | `1` | Invitation link expiry in days: `1`, `7`, `30` or `null` |
| `WIZARR_DURATION` | no | `unlimited` | How long the account keeps access: `unlimited` or a number of days as a string |
| `WIZARR_ALLOW_DOWNLOADS` | no | `false` | Allow downloads for invited users |
| `WIZARR_ALLOW_LIVE_TV` | no | `false` | Allow Live TV for invited users |
| `JELLYFIN_URL` | yes | — | Internal base URL of Jellyfin |
| `JELLYFIN_API_KEY` | yes | — | Jellyfin admin API key |
| `SEERR_URL` | yes | — | Internal base URL of Seerr |
| `SEERR_API_KEY` | yes | — | Seerr admin API key |
| `QUESTORR_URL` | yes | — | Internal base URL of Questorr |
| `QUESTORR_USERNAME` | yes | — | Questorr dashboard admin username |
| `QUESTORR_PASSWORD` | yes | — | Questorr dashboard admin password |
| `POLL_INTERVAL` | no | `30` | Seconds between Wizarr polls (minimum 10) |
| `DATA_DIR` | no | `/data` | Where `state.json` is stored |

Required env vars that are missing abort the bot at startup with a list of what's missing.

### Where to get things

- **Discord IDs** (guild, channel, role): enable Developer Mode in Discord
  (User Settings → Advanced), then right-click → Copy Server ID / Copy Channel ID /
  Copy Role ID.
- **Wizarr API key**: Wizarr admin → Settings → API Keys.
- **Wizarr server / library IDs**: `GET {WIZARR_URL}/api/servers` and
  `GET {WIZARR_URL}/api/libraries` with header `X-API-Key: <key>`.
- **Questorr**: the bot logs in with the single dashboard admin account and caches the
  7-day cookie, re-logging in on 401/403.

## Commands

| Command | Who | What |
| --- | --- | --- |
| `/invite` | members (in `INVITES_CHANNEL_ID` if set, with `ALLOWED_ROLE_IDS` if set) | Creates a single-use Wizarr invite and DMs the link |
| `/link-existing member seerr_user` | admins (Discord default: Manage Server; adjust in Server Settings → Integrations) | Links a Discord member to an **existing** Seerr user without an invite: matches `seerr_user` by numeric Seerr id or exact (case-insensitive) Seerr username / display name / email via Questorr's `/api/seerr-users`, writes the Questorr mapping, marks the record `mapped` (`source: "manual"`), deletes any unused pending Wizarr invite, hides the invites channel, DMs the member and notes it in the admin channel. No-op for bots / members outside the guild. |

## Behaviour

- **One active invite per Discord user**: running `/invite` again re-DMs the same pending
  link instead of minting another.
- If the stored invite was used but the mapping hasn't finished, `/invite` says so and the
  poll keeps retrying. Once mapped, `/invite` refuses with "already set up".
- If a DM can't be delivered (DMs closed), the freshly created Wizarr invitation is deleted
  and the user is told to enable DMs.
- Expired invitations are marked `expired`; the next `/invite` issues a fresh one.
- Mapping failures retry every poll; after 3 failed attempts the admin channel is notified
  once for that user.
- Invitation `label` is `discord:<user id> (<username>)` so invites can be traced in Wizarr.
- **Auto-invite**: with `AUTO_INVITE=true`, a new member joining the server gets the same
  single-use invite DM automatically (the bot requests the Server Members Intent only when
  this is on, so `AUTO_INVITE=false` works without enabling it in the Developer Portal).
  Bots, other guilds, and users who already have a `mapped` or `used` record are skipped; a
  still-pending invite is re-sent rather than duplicated. If the new member has DMs closed,
  the invite is cleaned up and the admin channel gets a note that they can run `/invite`
  once DMs are open. The `/invite` channel/role restrictions don't apply to auto-invites.
- Records carry `source: "command" | "auto" | "manual"` in `state.json`.
- **Existing users without needing an invite**: use `/link-existing` (see Commands) — it skips Wizarr entirely, only needs the Seerr account to already exist (they log into Seerr once, or the admin imported them).
- **Hiding the invite channel**: after the mapping succeeds the bot adds a member-specific
  channel permission overwrite denying `View Channel` on `INVITES_CHANNEL_ID` (so no webhook
  or manual step is needed — it's a normal Discord REST call). It requires the bot to have
  `Manage Channels` on that channel and a role above the member's highest role; users with
  `Administrator` bypass channel overwrites anyway. If this fails it is non-fatal: the
  mapping still completes and the admin channel is alerted. On startup the bot also retries
  hiding for any `mapped` record whose `channel_hidden` isn't `true` yet, so fixing
  permissions or setting `INVITES_CHANNEL_ID` later applies on the next restart.
  `HIDE_INVITE_CHANNEL`/`INVITES_CHANNEL_ID` empty means nothing is hidden, and `/invite`
  works in every channel. Discord only allows a bot to edit overwrites for members whose
  highest role is below the bot's highest role, so put the bot's role above the default
  role / any member roles it should be able to manage.
- **Default role on join**: if `USER_DEFAULT_DISCORD_ROLE_ID` is set, every new (non-bot)
  member is given that role the moment they join — independent of `AUTO_INVITE`. This runs
  before the auto-invite logic and also fires for members who join while `AUTO_INVITE` is
  off. Failures (missing `Manage Roles`, role above the bot) are logged and reported to the
  admin channel.

State is a single JSON file, `$DATA_DIR/state.json`, one record per Discord user
(`pending` → `used` → `mapped`, or `expired`).

## Notes and caveats

- **Questorr's `/api/user-mappings` and `/api/seerr-users` are Questorr's internal dashboard
  API** (cookie JWT from `/api/auth/login`), not a documented versioned API. If a Questorr
  update changes them, mapping fails — `state.json` keeps retrying and the admin channel is
  alerted. Pin your Questorr image tag.
- Seerr's import payload field is `jellyfinUserIds` (not `jellyfinIds`, a known docs typo).
- Jellyfin is queried with `Authorization: MediaBrowser Token="<api key>"`; the legacy
  `X-Emby-Token` header returns 401 on Jellyfin 10.11+ / 12.
- Wizarr's invitation API currently returns `used_by` as the ORM repr (`"<User 6>"`) instead
  of the username; the bot resolves the numeric id via `GET /api/users` before looking the
  user up in Jellyfin. A plain username in `used_by` is used as-is.
- Wizarr's invitation `url` from the API is a path (`/j/<code>`), so the bot prefixes
  `WIZARR_PUBLIC_URL`.
- Deleting `state.json` makes the bot forget existing invite/mapping tracking; mappings
  already stored in Questorr and users in Seerr/Jellyfin are unaffected.
- No privileged Discord intents are used (`Intents(guilds=True)` only).
