# Troubleshooting

This page covers the most common setup and runtime problems. For validation without
starting the bot, see [`--check-config`](#check-config) at the end.

## Discord

### 401 Unauthorized: Invalid Discord bot token

**Symptom:** startup or **Check guild access & permissions** reports
`Invalid Discord bot token (401 Unauthorized)` or `Discord rejected the bot token`.

**Fix:** in the Discord Developer Portal → your application → **Bot**, click
**Reset Token**, copy the fresh token, and paste it into **Setup → Discord → Discord
Bot Token**. Tokens are only shown once after resetting; do not keep using an old or
revoked token. Save the wizard step, then run **Check guild access & permissions**
again.

### 403 / 50001 Missing Access during slash-command sync

**Symptom:** after finishing setup the bot stops with
`Discord rejected slash-command sync (403 / 50001 Missing Access)` or the check
reports `Discord returned Missing Access (50001): the bot is not in guild <id> or
lacks access.`

**Cause:** the bot is not actually in the configured guild, or it was invited without
the `applications.commands` scope (so Discord refuses `tree.sync`).

**Fix:**

1. In **Setup → Discord**, click **Check guild access & permissions**.
2. Use the **Invite / re-invite bot to your server** link shown by the check (it
   includes both the `bot` and `applications.commands` scopes and the required
   permissions), then approve **Add to Server** for the correct guild.
3. Confirm the configured **Guild ID** matches the server you invited the bot to
   (Developer Mode → right-click server → **Copy Server ID**).
4. Run **Check guild access & permissions** again; all checks should pass.
5. Finish setup (or restart the bot from the Dashboard). Setup will not report
   success while bot startup fails.

You can also build the invite in Developer Portal → **OAuth2 → URL Generator** with
scopes `bot` + `applications.commands`, and permissions **Manage Roles**, **Kick
Members**, **View Channels**, **Send Messages** (plus **Manage Channels** only while
using legacy channel hiding).

### Bot fails to start: Server Members Intent

**Symptom:** the bot task stops with a message like
`Error: the Server Members Intent is required but is not enabled.`

**Fix:** in the Discord Developer Portal → your application → **Bot** → Privileged
Gateway Intents, turn on **Server Members Intent**, then save and restart (or
restart the bot from the Dashboard/Advanced page). usherr always requires this
intent for member joins/leaves/updates, auto-invite, onboarding role assignment and
blocklist rejoin detection. Re-run **Test Connection** in the Discord step to confirm
the live gateway check passes.

### Role assignment or role swap fails (Manage Roles / hierarchy)

**Symptom:** new members don't get the onboarding role, the role swap after mapping
does not stick, or the admin channel reports a permission warning such as
`Could not give default role ...` / a failed role swap.

**Fix:**

1. Give the bot the **Manage Roles** permission.
2. In Server Settings → Roles, drag the bot's role **above** both the onboarding
   role and the member role. Discord only lets a bot manage roles below its highest
   role.
3. Confirm the configured role IDs exist in this server (re-copy them with
   Developer Mode on).
4. For role-swap visibility, check channel/category permissions: invite channels
   visible to the onboarding role only, member channels visible to the member role
   only.

After fixing the hierarchy, the startup backfill applies the swap to already-mapped
members. See [Roles & channel access](/docs/roles-and-channels).

### Members don't receive invites (DMs closed)

**Symptom:** `/invite` replies "I couldn't DM you", or the admin channel says a new
member has DMs closed.

**Behavior:** if the invite DM cannot be delivered, usherr deletes the fresh Wizarr
invitation and stores no user/invitation state (invite links are never left dangling
in Wizarr). For auto-invite, the admin channel is told the member can run `/invite`
once DMs are open.

**Fix:** ask the member to enable **Privacy Settings → Direct Messages → allow DMs
from server members** (and ensure they haven't blocked the bot), then run `/invite`
again or re-run `/invite @user`.

### `/kick` Discord step fails

The Discord kick needs **Kick Members** and the bot's role above the target member's
highest role. The kick report in the admin channel records the failed `discord` step;
the other steps still run (failures are reported per step rather than rolled back).
Kick requires `confirm:true`; without it the command only returns a preview.

## Questorr

### Questorr login fails / 401 or 403

usherr logs in to Questorr with the dashboard admin username and password
(`/api/auth/login`), caches the auth cookie, and re-logs in on 401/403. If mapping
keeps failing:

- Re-check the Questorr URL, username and password (use **Test Connection** in the
  Seerr & Questorr step).
- Questorr's `/api/user-mappings` and `/api/seerr-users` endpoints are its internal
  dashboard API (cookie JWT), not a documented versioned API. If a Questorr update
  changes them, mapping fails — usherr retries every poll and alerts the admin
  channel after 3 failed attempts. Pin your Questorr image tag.

### Mapping failures keep retrying

Provisioning failures are retried on every poll interval; after 3 attempts the admin
channel is notified once for that user (the counter resets on success). Check the
admin channel notice and the logs for which step failed (Jellyfin lookup, Seerr
import, or Questorr mapping). The user stays in `used` status and the poll keeps
retrying until the issue is fixed or the user is kicked/blocked.

## Wizarr

### `used_by` shows `<User 6>`

Wizarr's invitation API can return `used_by` as an ORM repr (`"<User 6>"`) instead of
the username. usherr resolves the numeric id via `GET /api/users` before looking the
user up in Jellyfin. A plain username is used as-is. If mapping fails with
"Jellyfin user ... not found", confirm the Wizarr user exists and that its Jellyfin
account was actually created (check Wizarr → Users and Jellyfin → Users).

### Invitation list or lookup fails

If `GET /api/invitations` fails or is unreachable, the poll logs a warning and tries
again next interval; nothing is lost. Verify the internal Wizarr URL (reachable from
the usherr container), API key, and server/library IDs (use **Auto-discover** or
**Test Connection**). Invitation `url` values from the API are paths (`/j/<code>`),
so usherr prefixes the configured public URL — if invite links open the wrong host,
fix the Wizarr public URL.

### Guest-pass expiry update in Wizarr fails

Wizarr has no invitation-update endpoint, so changing a pending invite means delete +
create. Per-user expiry (`PUT /api/users/{id}/update-expiry`) is best-effort and
non-fatal; usherr's scheduler and database are the authoritative expiry engine. A
warning in the logs is normal if Wizarr rejects the expiry update.

## Jellyfin

### 403 Forbidden when suspending or reconciling access

Jellyfin refuses policy changes for **server admin/owner accounts** — they cannot be
disabled by usherr. `/suspend` surfaces this clearly, and `reconcile_access` posts a
warning to the admin channel. Also make sure the configured Jellyfin API key belongs
to an admin and is valid.

### `/suspend` refuses: account already disabled outside usherr

usherr will not take ownership of a Jellyfin account that is already `IsDisabled=true`
(for example disabled manually in Jellyfin). Re-enable it in Jellyfin first if you
want usherr to manage it, then run `/suspend` again.

### 401 from Jellyfin (MediaBrowser token)

usherr sends `Authorization: MediaBrowser Token="<api key>"`; the legacy
`X-Emby-Token` header returns 401 on Jellyfin 10.11+ / 12. If you see 401s, check the
API key is correct and current and that you are not placing a reverse proxy in front
that strips the `Authorization` header.

### "No Jellyfin account found"

The member may not have finished Wizarr onboarding yet, or their Jellyfin username
differs from the stored username. Check Wizarr → Users **used_by** and Jellyfin →
Users. `/guestpass` on a mapped user with no resolvable Jellyfin account refuses with
"re-invite them first".

## Seerr

- The Seerr import payload field is `jellyfinUserIds` (not `jellyfinIds`, a known
  docs typo). If import fails, check the Seerr admin API key and URL, and try
  **Test Connection**.
- `/kick` deletes the Seerr user (and their Seerr requests) by default. If you want
  to keep Seerr data, turn off **Kick deletes Seerr user**.
- If Seerr lookup/deletion errors during `/kick`, they appear as a failed `seerr`
  step in the kick report; `404` is treated as already gone.

## Webhooks

### Gate blocks onboarding

With `gate_failure: block` (the default), a failing gate hook aborts onboarding and
the invoker sees `Onboarding is temporarily unavailable — an admin has been
notified.` The admin channel gets `⚠️ Onboarding gate '<hook>' failed ...`.

Things to check:

- Open `/webhooks` → the hook's **delivery history** for the failed row (status
  `failed`, attempts, last error) and fix the receiver.
- Gate retries: default 6 attempts with 2s/4s/8s/16s backoff inside a **60-second
  total budget**; each attempt uses the hook timeout (default 20s). Slow receivers
  can exhaust the budget.
- Confirm the receiver returns a `2xx` status promptly and responds with JSON using
  the relay contract if you need `dm_message` / `dm_files`.
- Check `${ENV_VAR}` references in the URL/headers/secret resolve in the container
  environment (missing variables are a configuration error; restart the container
  after changing `.env`).
- Use **Send test event** to test the receiver from the UI.

To let onboarding proceed when automation is down, set **Gate failure** to
`continue` (accepting that onboarding is no longer gated on provisioning).

### Response relay content is ignored

- `dm_message` must be a non-empty string; it is capped at 1900 characters.
- `dm_files` needs objects with `filename` and `content_base64`; invalid base64,
  empty/unsafe filenames, more than 5 files, or more than 7 MiB decoded total are
  ignored with warnings in the logs.
- Non-JSON response bodies are ignored (with a warning). Check the admin/log output
  for the specific warning.

### Webhook deliveries stay pending or fail permanently

- Async deliveries are drained every poll interval (default 30 seconds), up to 50
  due rows per sweep. Retries use `15s`, `1m`, `5m`, `15m`, `1h` backoff; final
  failure posts an admin-channel notice.
- If a pending outbox row references a hook name that no longer exists (for example
  after recreating hooks during an upgrade), it is marked failed with
  `unknown webhook hook: <name>`. Recreate the hook with the same name if you need
  in-flight rows to resolve, or delete/recreate the delivery from the history.
- A gate interrupted by a container restart is marked failed with
  `gate interrupted by restart` and reported to the admin channel; re-run the invite
  after the restart.
- Verify the hook is **enabled** and its **events** include the event type (or `*`).

## Data directory and `usherr.db`

### Permission errors writing `/data` (UID 568)

**Symptom:** startup fails to create/open `usherr.db`, or SQLite reports read-only /
unable to open database file.

**Fix:** make the host data directory owned and writable by the container user
(`user: "568:568"` in `compose.yaml`):

```bash
sudo chown -R 568:568 /srv/usherr/data
sudo chmod 700 /srv/usherr/data
```

If you changed `user:` in compose, chown the directory to that UID/GID instead. On
TrueNAS SCALE 25.10 (Goldeye), use a dedicated dataset (for example
`/mnt/<pool>/usherr/data`); see the TrueNAS fixes
below. Make sure the directory exists before `docker compose up -d`. Keep `/data` on
a local disk (WAL mode is unreliable on some network filesystems) and don't mount the
same data directory into two running usherr containers.

### TrueNAS: `unable to open database file` / permission denied

**Symptom:** on TrueNAS SCALE 25.10 (Goldeye) the container logs
`unable to open database file` or `permission denied` for `/data` even after `chown`.

**Cause:** inherited ACL entries on TrueNAS ZFS datasets can silently override a plain
`chown`/`chmod` — on an **Apps** preset dataset (NFSv4 ACL, Passthrough) especially.
Also, `chown` on only `/data` leaves the parent `/usherr` dataset root-owned, which
can block UID/GID 568 from traversing or recreating files there.

**Fix:** TrueNAS SCALE's built-in `apps` user/group is UID/GID `568` (matching
`user: "568:568"` in `compose.yaml`). Create a dedicated `/usherr` dataset on a local
pool (Apps preset recommended), select it → **Permissions** widget → **Edit** (ACL
Editor for NFSv4, Unix Permissions Editor for POSIX), set Owner and Owner Group to
`apps` (568) with **Apply Owner** / **Apply Group** recursively. On an **Apps** preset
dataset, group 568 already has a Modify ACE. Then from **System Settings → Shell** (or
SSH), create `data` **first** and `chown -R` on the `/usherr` dataset root **afterwards**
so the new `data` directory is covered too:

```bash
ROOT=/mnt/<pool>/usherr
mkdir -p "$ROOT/data"
chown -R 568:568 "$ROOT"
chmod 700 "$ROOT"
getfacl "$ROOT"
```

Keep the same dedicated dataset across upgrades and snapshots. On an **Apps (NFSv4)**
dataset, inherited ACL entries can override `chown`/`chmod`, so prefer the Permissions
UI ACL Editor or strip ACLs in the UI before running `chown`. `setfacl -b` is for
POSIX/Generic datasets only, not NFSv4. Inspect existing ACLs with `getfacl "$ROOT"`.
If you deployed with the **Custom App** wizard, add UID/GID 568 ACE entries under
**Storage Configuration** → **Enable ACL**; mounting a host path does not automatically
set permissions.

### TrueNAS: Install via YAML creates an empty data folder / wrong host path

**Symptom:** after installing with **Apps → Discover → three-dot menu next to Custom
App → Install via YAML**, usherr starts with an empty `/data` directory or fresh
configuration.

**Cause:** TrueNAS 25.10 validates basic YAML syntax for Install via YAML but **not**
host paths or ports; a wrong `/mnt/...` volume path silently creates an empty folder.

**Fix:** check that the `volumes:` host path (for example
`/mnt/<pool>/usherr/data:/data`) matches the `data` directory inside your dedicated
`/usherr` dataset (owned by 568), and correct the volume path in the app. `env_file:`
cannot be used with Install via YAML — put
`WEB_UI_PORT`, `DATA_DIR` and optional `USHERR_ENCRYPTION_KEY` inline under
`environment:`.

### TrueNAS: `/data` on an SMB/NFS share

**Symptom:** SQLite reports `disk I/O error`, `database is locked` or WAL-related
failures, especially under concurrent requests or snapshots.

**Cause:** SQLite WAL mode is unreliable on some network filesystems.

**Fix:** keep `/data` on a local ZFS dataset (for example `<pool>/usherr/data`), not an SMB or NFS share. Run only one usherr instance per
database.

### Deleting `usherr.db`

Deleting `usherr.db` forgets existing invite/mapping tracking, blocklist,
suspension/guestpass records, settings and webhooks. Accounts already in Jellyfin,
Seerr and Questorr are unaffected. To re-import a legacy file, delete
`state.json.migrated` as well (and restore `state.json` first if needed). Back up
`/data` before making changes.

## Web UI and port

### Web UI not reachable / port conflict

- The default port is **8701**. If another service on the host already uses 8701,
  set `WEB_UI_PORT` to a free port in `.env`, for example `WEB_UI_PORT=8702`.
  Compose publishes `${WEB_UI_PORT:-8701}:${WEB_UI_PORT:-8701}`, and usherr reads
  `WEB_UI_PORT` for its listen port, so a single change keeps host and container in
  sync. Recreate the stack after changing `.env`.
- Check `docker compose logs usherr` (or `docker compose ps`) to confirm the container
  is running and listening.
- If you access the UI through a reverse proxy, make sure it forwards to
  `http://<host>:<WEB_UI_PORT>` and does not strip the session cookie or CSRF
  headers.
- The UI has no built-in TLS; use a trusted network or your own HTTPS reverse proxy.

### TrueNAS: port 8701 already in use

**Symptom:** the stack fails to start or the UI is unreachable because port `8701` is
already bound on TrueNAS SCALE 25.10 (Goldeye).

**Fix:** set a free port in `.env`, for example `WEB_UI_PORT=8702`. The TrueNAS GUI
uses ports 80/443, so `8701` is normally free, but some media stacks use `8701` as an
alternative qBittorrent Web UI port. Both the published host port and the container's
listen port follow `WEB_UI_PORT`, so one change keeps them in sync; recreate the
stack after editing `.env`. If you deployed through **Install via YAML**, change
`WEB_UI_PORT` and both sides of `ports:` (for example `"8702:8702"` with
`WEB_UI_PORT: "8702"`). If you deployed through TrueNAS Apps → **Custom App**,
update both the `WEB_UI_PORT` environment variable and the host port mapping (`8701`
→ container `8701` by default).

### Setup wizard seems stuck / connection tests

Connection tests, auto-discovery, encryption conversion and test webhook deliveries
run as background jobs, so the page may show "running" while a service is slow or
unreachable. The job finishes with a result or error; the wizard itself does not
time out, and your answers are autosaved. Check the service URL is reachable from
inside the container (`docker compose exec usherr ...`) and re-run **Test Connection**.

## `--check-config`

Validate bootstrap configuration and stored settings (including webhooks from the
database) without starting the bot:

```bash
docker compose run --rm usherr --check-config
```

- Prints every problem found and exits `1` on error, or prints `Configuration OK` and
  exits `0`.
- The **Advanced** page in the UI offers the equivalent check.
- If the container cannot open `/data`, fix ownership/permissions first (above).
