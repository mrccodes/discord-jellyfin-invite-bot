# Development

## Prerequisites

- Python 3.12
- [uv](https://docs.astral.sh/uv/) (lockfile `uv.lock` is committed; use `--frozen`)
- Docker (optional, for building/running the image locally)
- Git

## Setup and daily commands

```bash
uv sync --frozen
```

`uv sync` installs the project in editable form plus the `dev` dependency group
(`pytest`, `pytest-asyncio`, `aioresponses`, `pytest-cov`, `ruff`, `mypy`,
`types-PyYAML`).

The same commands CI runs:

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run pytest --cov=usherr --cov-fail-under=85
uv build
uv run usherr --check-config
```

- `ruff` config lives in `pyproject.toml` (`line-length = 100`, `target-version =
  "py312"`, rules `E, F, I, UP, B, SIM, C4`, `E501` ignored; tests ignore `B017`).
- `mypy` checks `src` with strict-ish settings (`disallow_untyped_defs`,
  `disallow_incomplete_defs`, `check_untyped_defs`, `no_implicit_optional`,
  `warn_return_any`, `warn_unused_ignores`, `ignore_missing_imports`).
- `pytest` config: `testpaths = ["tests"]`, `asyncio_mode = "auto"`,
  `addopts = "-ra --strict-markers"`. Coverage measures `usherr` with branch
  coverage and fails under 85%.
- `uv build` writes the sdist and wheel to `dist/` (hatchling builds
  `src/usherr`). The Dockerfile builds the same wheel.

### Running locally

The application reads the process environment; it does not load `.env` itself.
Export the variables from `.env` into your shell (or use `docker compose`), and set
a writable `DATA_DIR` if `/data` is unavailable locally:

```bash
uv run usherr --check-config   # validates env + webhooks YAML if present, exits 0/1
uv run usherr --version        # prints "usherr <version>"
uv run usherr                  # runs the bot (or: uv run python -m usherr)
```

`python -m usherr` is equivalent once the virtualenv is active. Importing any
`usherr` module has no side effects; configuration is parsed once in
`usherr.__main__` and passed into the bot/services.

## Test layout

All HTTP is mocked with `aioresponses`; tests never touch the network or a real
Discord gateway.

```text
tests/
  conftest.py          # shared fixtures and fakes
  unit/
    test_config.py     # env parsing, defaults, aggregate errors, new settings
    test_cli.py        # --version, --check-config (env + webhooks), intent exit path
    test_duration.py   # duration parser: units, combined, limits, errors
    test_state.py      # schema, CRUD, invariants, transactions, legacy state.json import
    test_http.py       # shared aiohttp helper: JSON/text/empty, errors, timeouts
    test_wizarr.py     # invites, used_by resolution, expiry, delete
    test_jellyfin.py   # find/get/delete/policy, 403/404
    test_seerr.py      # import/ensure/find/delete, matching
    test_questorr.py   # login, 401/403 re-login, seerr-users, mappings
    test_webhooks_client.py  # YAML load/validation, env expansion, templating, signing, relay
    test_models.py
    test_clock.py
    test_notifications.py
    test_scheduler.py
    test_bot.py        # wiring, intents, setup_hook, close
    test_onboarding.py # invite issuance, gates, DM cleanup, poll/provision, link-existing, backfill
    test_membership.py # join (default role, blocklist, auto-invite), leave, role loss
    test_access.py     # kick steps/partial failures, suspend/unsuspend, guestpass, unblock, reconcile
    test_webhooks_service.py # emission, gate flow, relay merge/limits, retries, outbox
    test_cogs_invites.py     # /invite dual mode and /link-existing adapters
    test_cogs_admin.py       # admin command decorators, arg parsing, error responses
    test_cogs_listeners.py   # gateway listeners and startup backfill
  integration/
    test_scaffold.py   # settings + repository + clients smoke
    test_lifecycle.py  # full flows with fake HTTP: join→gate→invite→redeem→mapping,
                       # kick cleanup, guestpass pending→redeem→expire, suspension→restore
```

Shared fakes in `tests/conftest.py`:

- `FakeClock` — deterministic UTC clock (`now`, `iso`, `advance`, `set`).
- `FakeNotifier` — records DMs (including relay files), admin messages, hidden
  channels, granted roles and kicks; failures can be toggled per test.
- `FakeMember`, `FakeInteraction`, `FakeResponse`, `FakeFollowup` — minimal Discord
  stand-ins for cog tests (including `manage_guild` / `administrator` permissions).
- `valid_env` / `base_env` and `make_settings` — complete env mappings and `Settings`
  factories; `repository` (temporary SQLite) and `aiohttp_session` fixtures.

## Architecture and layering contracts

The package layout and responsibilities are summarized in the README. Rules to
preserve when changing code:

- **Cogs are thin Discord adapters.** They defer and respond, validate Discord-side
  arguments, convert `discord.Member`/`User` into a plain `TargetUser`
  (`discord_id`, `username`, `display_name`, `roles`, `in_guild`, `is_bot`), and call
  services. Business logic must not import Discord UI types.
- **Services take explicit collaborators.** `OnboardingService`, `MembershipService`,
  `AccessService` and `WebhookService` receive settings, repository, HTTP clients,
  `Notifier`, `Clock`, etc. via constructor injection. No module-level globals, no
  side effects at import time. Config is parsed once in `__main__`.
- **All outbound HTTP uses `clients/http.py`** (`http_json` + `ApiError`) or the
  dedicated clients, with consistent timeouts (20s for service clients) and error
  handling. Questorr uses its own cookie login helper with re-login on 401/403.
- **State access goes through `state.Repository`.** SQLite uses WAL, `busy_timeout`,
  `BEGIN IMMEDIATE` write transactions serialized across tasks, and forward
  migrations tracked in `schema_version`. Invariants are enforced in the database
  (unique partial indexes for one pending invitation per user, one active suspension
  per user, one open guestpass per user) as well as in repository methods.
- **Access state is derived, not guessed.** `AccessService.reconcile_access`
  computes the desired Jellyfin `IsDisabled` from records (active suspension or
  expired `disable` guest pass) and applies it by GET-modifying-POST of the full
  policy, preserving unrelated fields. Commands and the scheduler call it so
  suspension and guest-pass expiry cannot fight each other.
- **Commands return structured results.** `OperationResult` carries `summary`,
  `user_facing`, and per-step `StepResult`s; multi-step admin commands report partial
  failures rather than aborting silently (except `/kick`, which aborts if the
  blocklist entry cannot be written).
- **The `Notifier` protocol is the side-effect boundary** for DMs, relay files, admin
  messages, channel hiding, default roles and kicks. Tests use `FakeNotifier`.
- **Webhooks are best-effort and never crash the bot.** Events are recorded in
  `events`; async deliveries are persisted in `webhook_outbox` and drained by the
  scheduler; onboarding gate failures are handled explicitly via `GateBlocked`.
- **The clock is injected** (`Clock` protocol, `SystemClock`, `FakeClock`) so expiry
  and scheduling logic is deterministic in tests.

## Docker and local Compose

Build the image locally (multi-stage: uv builder → `python:3.12-slim-bookworm`,
code and dependencies baked in, non-root UID/GID 568, `ENTRYPOINT ["usherr"]`,
`VOLUME ["/data"]`):

```bash
docker build -t usherr .
```

Run with Compose (requires a `.env` file in the project directory and a data
directory writable by UID/GID 568, or override `user:`):

```bash
mkdir -p data && sudo chown 568:568 data   # or adjust user:
cp .env.example .env                       # then fill in values
docker compose up -d
docker compose run --rm usherr --check-config
```

`compose.yaml` uses `image: ghcr.io/mrccodes/usherr:latest`, `user: "568:568"`,
`env_file: .env`, and `${DATA_PATH:-./data}:/data`; there is no source bind mount
and the build context excludes tests, docs, `.env*`, local state and caches via
`.dockerignore`.

## CI

- **`.github/workflows/ci.yml`** — reusable workflow (`workflow_call`), also runs on
  `push` to branches other than `main` and on `pull_request`. Job `test` on
  `ubuntu-latest`: checkout, setup uv with Python 3.12 and cache, `uv sync --frozen`,
  `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy src`,
  `uv run pytest --cov=usherr --cov-fail-under=85`, `uv build`, and a single-platform
  `docker build -t usherr-ci .` sanity check.
- **`.github/workflows/build.yml`** — runs on `push` to `main`, on tags `v*`, and on
  `workflow_dispatch`. Job `ci` calls the reusable `ci.yml`; job `build` needs `ci`
  and builds/pushes `ghcr.io/<owner>/usherr` multi-arch (`linux/amd64,linux/arm64`)
  with `latest`, the full commit SHA, and semver tags (`{{version}}`,
  `{{major}}.{{minor}}`) when the ref is a version tag. The Docker build only runs
  after lint, types, tests and the wheel build pass.

## Release process

1. Ensure `main` contains the release changes (see branch policy below).
2. Update the version in **both** places (they are maintained manually and must
   match):
   - `pyproject.toml` → `[project] version`
   - `src/usherr/__init__.py` → `__version__`
3. Update `CHANGELOG.md` with the release notes.
4. Run the full local check suite:

   ```bash
   uv sync --frozen
   uv run ruff check .
   uv run ruff format --check .
   uv run mypy src
   uv run pytest --cov=usherr --cov-fail-under=85
   uv build
   ```

5. Commit, then tag the release on `main`:

   ```bash
   git tag vX.Y.Z
   git push origin main vX.Y.Z
   ```

   Pushing the `v*` tag triggers `build.yml`: CI runs first, then the multi-arch
   image is pushed to `ghcr.io/<owner>/usherr` tagged with `latest`, the full SHA,
   `X.Y.Z`, and `X.Y`. Pushes to `main` also rebuild and push `latest` + SHA after
   CI passes.
6. Verify the tag and packages (for example check the Actions run and
   `docker pull ghcr.io/mrccodes/usherr:X.Y.Z`).

## Branch policy

- All feature work happens on the existing **`expand-functionality`** branch — never
  directly on `main`.
- Do not merge into `main`, push, or open a pull request unless explicitly asked.
- Keep the bot working at every merge point; tests and docs are written alongside
  each change rather than deferred.
- Dependencies are locked in `uv.lock`; commit lockfile changes with the code that
  requires them.
