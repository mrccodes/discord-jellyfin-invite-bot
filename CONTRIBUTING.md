# Contributing to usherr

Short version: report bugs with logs, keep PRs focused, let CI pass.

## Found a bug?

[Open an issue](https://github.com/mrccodes/discord-jellyfin-invite-bot/issues) with:

- usherr version (`usherr --version`) and how you run it (Dockge, TrueNAS 25.10, plain Docker)
- what you expected vs. what happened
- steps to reproduce
- relevant logs with tokens, API keys, and IDs redacted (`docker logs usherr`, or Settings → Advanced → Logs)

## Sending a PR

1. Branch from `usherr` (not `main`) and keep the change small and focused.
2. Run the checks locally:

   ```bash
   uv sync --frozen
   uv run ruff check . && uv run ruff format --check . && uv run mypy src
   uv run pytest --cov=usherr --cov-fail-under=85
   cd frontend && npm ci && npm test && npm run build
   ```

3. Push your branch and open a PR against `usherr`, describing what changed and why.

Please write or carefully review your own code — unreviewed machine-generated PRs
aren't a great fit here.

## Translations

We prefer **human-written translations** — no raw machine-translated dumps or
AI-generated language packs, please. English is the only language shipped today. See
the **Translate** page in the
Web UI (`/translate`) or [src/usherr/webui/docs/translations.md](src/usherr/webui/docs/translations.md).
