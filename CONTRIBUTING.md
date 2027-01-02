# Contributing to usherr

Short version: report bugs with logs, keep PRs focused, let CI pass.

## Found a bug?

[Open an issue](https://github.com/mrccodes/usherr/issues) with:

- usherr version (`usherr --version`) and how you run it (Dockge, TrueNAS 25.10, plain Docker)
- what you expected vs. what happened
- steps to reproduce
- relevant logs with tokens, API keys, and IDs redacted (`docker logs usherr`, or Settings → Advanced → Logs)

## Sending a PR

1. Branch from `main` and keep the change small and focused.
2. Run the checks locally:

   ```bash
   uv sync --frozen
   uv run ruff check . && uv run ruff format --check . && uv run mypy src
   uv run pytest --cov=usherr --cov-fail-under=85
   cd frontend && npm ci && npm test && npm run build
   ```

3. Push your branch and open a PR against `main`, describing what changed and why.

Please write or carefully review your own code before opening a PR.

## Translations

We prefer **human-written translations**. Tool-assisted drafts are allowed only when a
fluent speaker personally reviews and owns the final wording and technical accuracy —
no raw machine-translated dumps or AI-generated language packs, please. English is the
only language shipped today; the German pilot uses the canonical tag `de-DE`.

Start with the contributor workflow and full catalog map in
[src/usherr/webui/docs/translations.md](src/usherr/webui/docs/translations.md) (also in
the Web UI under **Translate**, `/translate`). Open a `Translation: <Language>` issue
first, translate values only (never keys or technical identifiers), and run the local
checks from `frontend/`:

```bash
npm run i18n:check                 # validation; exits non-zero only on hard errors
npm run i18n:report                # completion, missing, obsolete and needs-review keys
npm run i18n:accept-review de-DE   # after review: record English-source hashes
```

Partial translations and docs are welcome: missing keys, empty values and untranslated
docs fall back to English and are reported as warnings. Docs translations use
`<slug>.<tag>.md` (for example `getting-started.de-DE.md`) plus a minimal
`frontend/src/i18n/locales/de-DE/meta.json` for a docs-only PR.
