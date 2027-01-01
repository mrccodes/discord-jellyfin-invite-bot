# Getting started

usherr runs as a single container and is configured in a Web UI on port **8701**.
You do **not** need to put Discord, Wizarr, Jellyfin, Seerr or Questorr settings in
`.env` any more — the container boots the Web UI first, and the setup wizard collects
everything else. The bot starts and restarts in-process once configuration is
complete.

## Prerequisites

- Docker with Compose, or a Dockge stack.
- A host directory for `/data`, writable by UID/GID `568` (or change `user:` in
  Compose to match the directory owner).
- Discord, Wizarr, Jellyfin, Seerr and Questorr running and reachable from the
  container. Details and keys for each service are covered in the
  [Setup walkthrough](/docs/setup-walkthrough).

## Compose stack

`compose.yaml` in the repository is Dockge-ready:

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

Notes:

- `WEB_UI_PORT` (default `8701`) is used for both the container's listening port and
  the published host port, so changing it in `.env` keeps the mapping consistent.
- `user: "568:568"` matches the image's default UID/GID. If your host data directory
  is owned by another user, change `user:` to that UID/GID instead of fighting
  ownership.
- `${DATA_PATH:-./data}` is read by Docker Compose only (from your shell or from
  `.env` in the stack directory); usherr itself does not read `DATA_PATH`. Inside the
  container the data directory is always `/data` (`DATA_DIR` defaults to `/data`).
- If the published GHCR package is private, make it public in the package settings or
  run `docker login ghcr.io` on the host with a `read:packages` token before pulling.
- Keep `/data` on a local disk/dataset. SQLite WAL mode is unreliable on some network
  filesystems, and only one usherr instance should run at a time.
- On TrueNAS SCALE 25.10 (Goldeye), set `DATA_PATH` to an **absolute host path** such
  as `/mnt/tank/apps/usherr/data`. Dockge's working directory is the stack folder, so
  a relative `./data` can end up in the wrong place; TrueNAS **Install via YAML** does
  not accept `env_file:` and the **Custom App** wizard takes individual environment
  variables and a host-path → `/data` mount instead (see below).

## 1. Prepare the data directory

Create the data directory and give it to UID/GID `568` (or change `user:` in your
copy of `compose.yaml` to match its owner):

```bash
mkdir -p /srv/usherr/data
sudo chown 568:568 /srv/usherr/data
```

Then set `DATA_PATH=/srv/usherr/data` in `.env` (or leave the default `./data`, which
resolves relative to the stack directory). The directory must already exist and be
writable before the stack starts.

### TrueNAS SCALE 25.10 (Goldeye)

TrueNAS SCALE 25.10 (**Goldeye**) runs Docker stacks on ZFS and redesigned the
**Datasets** and **Storage Dashboard** screens.

1. **Create the dataset.** In **Storage → Datasets → Add Dataset**, create
   `tank/apps/usherr/data` and choose the **Apps** dataset preset (recommended). The
   **Apps** preset creates an NFSv4 ACL (Passthrough) with an ACE granting **modify
   control to group 568 (Apps)**; **Generic** creates POSIX Unix permissions (755).
   TrueNAS recommends separate datasets for application data; the hidden `ix-apps`
   dataset is internal Docker storage — do not modify or share it. Keep `/data` on
   local ZFS, not an SMB/NFS share — SQLite WAL mode is unreliable on network
   filesystems.
2. **Set ownership.** TrueNAS SCALE's built-in `apps` user/group is **UID/GID 568**,
   which matches `user: "568:568"` in `compose.yaml`. Select the dataset →
   **Permissions** widget → **Edit** (opens the ACL Editor for NFSv4 or the Unix
   Permissions Editor for POSIX). Set Owner and Owner Group to `apps` (568) with
   **Apply Owner** / **Apply Group** (apply recursively). On an **Apps** preset
   dataset, group 568 already has a Modify ACE.
3. **Install via YAML (recommended).** In **Apps → Discover**, open the three-dot
   menu next to **Custom App** → **Install via YAML**. Enter a name that is lowercase
   alphanumeric and starts with a letter (hyphens allowed inside), then paste Compose
   YAML starting with `services:` or `name:`. Use the ready-to-paste snippet in the
   repository `README.md`: `user: "568:568"`, `ports: ["8701:8701"]`, `environment:`
   with `WEB_UI_PORT: "8701"`, `DATA_DIR: /data` and optionally
   `USHURR_ENCRYPTION_KEY`, and `volumes: ["/mnt/tank/apps/usherr/data:/data"]`.
   `env_file:` cannot be used — put bootstrap variables inline under `environment:`.
   TrueNAS validates basic YAML syntax but **not** host paths or ports; a wrong
   `/mnt/...` path silently creates an empty folder.
4. **Shell alternative.** From **System Settings → Shell** (or SSH):

   ```bash
   DATASET=/mnt/tank/apps/usherr/data
   mkdir -p "$DATASET"
   chown -R 568:568 "$DATASET"
   chmod 700 "$DATASET"
   getfacl "$DATASET"
   ```

   On an **Apps (NFSv4)** dataset, inherited ACL entries can override `chown`/`chmod`,
   so prefer the Permissions UI ACL Editor or strip ACLs in the UI before running
   `chown`. `setfacl -b` is for POSIX/Generic datasets only, not NFSv4. The directory
   must exist and be writable before starting the stack.
5. **Custom App wizard.** **Apps → Discover → Custom App**: use image
   `ghcr.io/mrccodes/usherr:latest`, Run As user `568` / group `568`, **Storage
   Configuration** → **Host Path** `/mnt/tank/apps/usherr/data` mounted to `/data`
   with **Enable ACL** adding ACE entries for UID/GID 568 (TrueNAS notes that mounting
   a host path does not automatically set permissions), port `8701`, and individual
   environment variables `WEB_UI_PORT=8701`, `DATA_DIR=/data` and optionally
   `USHURR_ENCRYPTION_KEY`.
6. **Dockge.** Still works if installed: paste `compose.yaml` and `.env` and set
   `DATA_PATH=/mnt/tank/apps/usherr/data` (an **absolute host path**). Dockge's
   working directory is the stack folder, so relative `./data` can end up in the
   wrong place.

The TrueNAS GUI uses ports 80/443, so `8701` is normally free; some media stacks use
`8701` as an alternative qBittorrent Web UI port. If it is taken, set `WEB_UI_PORT`
(and both sides of `ports:` in Install via YAML).

## 2. Create `.env`

Copy `compose.yaml` and `.env.example` into your stack directory (for example a
Dockge stack) and rename `.env.example` to `.env`. Only bootstrap values belong
there; everything else is entered in the wizard and stored in the database:

```dotenv
WEB_UI_PORT=8701
# Optional — see step 3
USHURR_ENCRYPTION_KEY=
DATA_PATH=./data
```

### 3. Optional: encryption key

Secrets are encrypted at rest only when you supply your own key:

- `USHURR_ENCRYPTION_KEY` must be **exactly 32 characters** from the base64 alphabet
  (`A-Za-z0-9+/=` or URL-safe `-_`).
- There is **no default key and no key file**. The app never ships, auto-generates or
  silently uses a key.
- The Welcome & Security step of the wizard includes a **Generate a 32-character
  key** helper that displays a candidate. Copy it into `.env` yourself (the app never
  stores it), then restart the container so it picks up the new environment.
- You can also generate one locally, for example with `openssl rand -base64 24`
  (produces 32 base64 characters).

Without `USHURR_ENCRYPTION_KEY`, secrets are stored in plaintext and the UI shows a
prominent warning with instructions. If you add the key later, the Security page
offers **Enable / Apply encryption** to encrypt existing plaintext secrets in one
click. Keep the key safe with your backups: secrets encrypted with it can only be
decrypted with the same key.

## 4. Deploy and open the Web UI

```bash
docker compose up -d
docker compose logs -f usherr
```

In Dockge, paste the stack and click **Deploy**. Then open:

```text
http://<host>:8701
```

(or whichever port you set in `WEB_UI_PORT`).

The Web UI comes up even with an empty `.env` and an empty `/data` directory. Walk
through the 8-step [Setup walkthrough](/docs/setup-walkthrough) and click
**Finish Setup & Start Bot**. From then on, saving Discord-affecting settings from
the UI gracefully restarts the Discord bot in-process.

Optional validation without starting the bot:

```bash
docker compose run --rm usherr --check-config
```

`--check-config` validates the bootstrap environment and the stored settings and
webhooks, prints every problem it finds, and exits `1` on error (or prints
`Configuration OK` and exits `0`). See [Troubleshooting](/docs/troubleshooting).

## Why the wizard never times out

- **Autosave.** Every wizard step saves its draft to the `settings` table
  immediately, so a browser reload, container restart or network blip resumes
  exactly where you left off. Drafts are cleared when you finish setup.
- **Background jobs.** Connection tests, auto-discovery, encryption conversion and
  test webhook deliveries run as background jobs (`POST /api/jobs` followed by
  polling `GET /api/jobs/{id}`). No HTTP request blocks on an external service
  timeout, so a reverse proxy cannot time out the wizard.
- **Long-lived session.** The session is a signed HttpOnly cookie with a **30-day
  sliding expiry** and **no idle timeout**, refreshed on every request. An optional
  UI passcode can be enabled later under Security and is never forced during first
  setup.

## Files in `/data`

The `/data` volume holds `usherr.db` (plus SQLite WAL/SHM files) and, after a legacy
import, `state.json.migrated`. Treat `/data` as secret-bearing — the database stores
Discord IDs, account identifiers and webhook URL/header templates (sealed when
encryption is enabled). See
[Security & encryption](/docs/security) and
[Upgrading from the original bot (`main`)](/docs/upgrade).

## Next steps

- [Setup walkthrough](/docs/setup-walkthrough) — what each wizard step asks for.
- [Roles & channel access](/docs/roles-and-channels) — set up your Discord roles
  and channel permissions before inviting members.
- [Commands & durations](/docs/commands) — what members and admins can run in
  Discord.
