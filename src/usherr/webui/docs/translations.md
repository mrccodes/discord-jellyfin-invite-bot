# Translating usherr

English is the only language shipped today. We'd love to add more — ideally from
people who speak the language and actually use usherr. The first planned
contribution is German with the canonical tag **`de-DE`**.

## Human translations, please

We deliberately keep translations **human-written**: setup steps and Discord permission
wording need nuance. Please don't submit raw machine-translated dumps or AI-generated
language packs. If you use tools to help (drafting, spell-checking, terminology
lookup), review the result yourself and own the final wording and technical accuracy
as a fluent speaker before submitting. Every submitted string must be reviewed or
authored by a fluent human.

Partial translations are welcome. Untranslated keys, empty values and untranslated
docs fall back to English at runtime and are reported as warnings, never as release
blockers. A locale does not have to be complete to be merged.

## Canonical language tags

Use the same canonical BCP 47 tag everywhere: catalog folders, `meta.json`, the
`translations`/docs suffixes, `review-state.json` entries and the optional Discord
locale mapping. Tags are case-sensitive for files and folders:

- English is `en` and is the source language. English docs have no suffix
  (`getting-started.md`, never `getting-started.en.md`).
- German uses `de-DE` (not `de`): `frontend/src/i18n/locales/de-DE/`,
  `src/usherr/locales/de-DE/`, `getting-started.de-DE.md`.

User/browser/input tags are matched case-insensitively with English fallback: an exact
canonical tag first, then a unique shipped tag with the same base language (so `de`,
`de-AT` and `de-DE` select `de-DE` when it is the only shipped German catalog), then
the configured default, then `en`. A bare base language is never guessed when two
shipped locales share it.

## Contributor workflow

1. Open an issue titled `Translation: <Language>` first (for example
   `Translation: German (de-DE)`) so work is not duplicated, and agree the canonical
   tag with the maintainers.
2. **Tool-assisted drafts are allowed** when a fluent speaker personally reviews the
   wording and technical accuracy and owns the final translation before submitting.
   Do not submit raw machine-translated dumps or AI-generated language packs.
3. Copy the English catalogs and translate only **values**, keeping keys, JSON nesting,
   plural suffixes (`_one`, `_other`, ...) and `{{placeholder}}` names exactly intact:
   - Frontend: copy `frontend/src/i18n/locales/en/` to
     `frontend/src/i18n/locales/de-DE/` (all namespace files plus `meta.json`).
   - Backend: copy `src/usherr/locales/en/` to `src/usherr/locales/de-DE/`.
4. Optionally add in-app docs: `src/usherr/webui/docs/<slug>.de-DE.md`, one file per
   translated doc (and optionally `translations.de-DE.md`). A docs-only PR is valid but
   must also add a minimal `frontend/src/i18n/locales/de-DE/meta.json` (no namespace
   JSON needed yet) so the tag is a registered locale; see "In-app documentation".
5. Run the checks from `frontend/`:
   - `npm run i18n:check` — validates every catalog, docs suffix, Discord constraint
     and parity rule; exits non-zero only on hard errors.
   - `npm run i18n:report` — shows completion, missing, empty, obsolete and
     needs-review counts per language and namespace.
   - After reviewing the wording, run `npm run i18n:accept-review de-DE` to record the
     reviewed English-source hashes in the `review-state.json` sidecars. For a first
     imported translation set, `npm run i18n:check -- --baseline de-DE` is the
     one-time adoption path.
   - Run the frontend and backend tests locally (`npm test`, `uv run pytest`).
6. Open one focused PR against `main`. Maintainers review wording and policy; CI runs
   `npm run i18n:check` and attaches the status report to the run summary. A partial
   locale is mergeable because missing and empty translations fall back to English.

## Where translations live (seven areas)

All artifacts for a language use the same canonical tag; for the German pilot that is
`de-DE`.

| Issue area | Where the translation goes for `de-DE` |
| --- | --- |
| Web UI and dashboard | `frontend/src/i18n/locales/de-DE/common.json`, `dashboard.json`, `docs.json` and `meta.json` |
| Complete setup wizard | `frontend/src/i18n/locales/de-DE/setup.json` and matching setup-check keys in `src/usherr/locales/de-DE/api.json` |
| Settings and administration | `frontend/src/i18n/locales/de-DE/settings.json` (including `fields.webui.default_locale` and `fields.discord.locale` label/help) and matching `settings.*` keys in `src/usherr/locales/de-DE/api.json` |
| In-app documentation | `src/usherr/webui/docs/<slug>.de-DE.md` (one file per doc, optional per file) and `src/usherr/webui/docs/translations.de-DE.md` |
| Discord bot responses and direct messages | `src/usherr/locales/de-DE/bot.json` (slash replies, automated DMs such as guest pass expiry, suspension end, auto-invite and mapped notices, admin notices) and `cogs.json` |
| Slash command descriptions | `src/usherr/locales/de-DE/commands.json` plus the Discord locale mapping `"de-DE": "de"` in `src/usherr/locales/discord_locales.json` |
| Notifications, error messages and help texts | `src/usherr/locales/de-DE/bot.json`, `cogs.json`, `api.json`, `cli.json` and the validation/help/error keys in `frontend/src/i18n/locales/de-DE/*.json` |

The remaining frontend namespaces are `advanced.json`, `users.json` and
`webhooks.json`. Backend catalogs are one file per namespace: `commands.json`,
`cogs.json`, `bot.json`, `api.json` and `cli.json`. English source files are the
source of truth for keys and English fallback values.

Adding a new language adds a complete folder to each tree; no code change is needed.
If the tag exists in only one tree, the report warns about the missing surface (that
surface falls back to English) rather than failing the build.

`src/usherr/locales/discord_locales.json` maps canonical shipped tags to Discord's
locale codes (`"de-DE": "de"`). Add the mapping entry for a new non-English tag;
`i18n:check` requires every shipped non-`en` backend tag to have a unique valid
Discord locale value.

## Identifiers stay untranslated

**Translate values only, never keys or technical identifiers.** Catalog JSON keys are
fixed identifiers; a non-English key that is not present in English is reported as an
obsolete key and never accepted as a translation. Do not translate:

- API field names, JSON request/response fields or catalog keys
- webhook event names and payload keys (for example `member.role_lost`)
- setting keys (`webui.default_locale`, `discord.locale`, `discord.token`), environment
  variables (`USHERR_LOCALE`, `WEB_UI_PORT`), CLI flags (`--check-config`)
- slash command names (`kick`, `invite`), Discord IDs, mentions, permission IDs
- URLs, HTTP methods and service/brand names (`usherr`, `Wizarr`, `Jellyfin`, `Seerr`,
  `Questorr`, `Discord`, `GitHub`)

Those values are passed into translated templates as parameters (for example
`{{command}}`, `{{username}}`, `{{expires_at}}`). Keep named placeholders unchanged;
use complete sentences with interpolation instead of concatenating translated
fragments. Setting keys use dot-separated nesting in JSON
(`{"fields": {"discord": {"locale": {"label": "..."}}}}`), never a literal dotted key
inside an object.

## Two independent language settings

Admins configure two separate settings. Both default to `en`, both are validated
against shipped catalogs, and neither is derived from the other. Changing one never
changes the other or the other surface's language.

| Setting | Group | Default | Governs | Does not govern |
| --- | --- | --- | --- | --- |
| `webui.default_locale` | `webui` | `en` | Default language for Web UI API prose: setting labels/help, setup and job check text, validation and HTTP error `detail`, and any Web UI API request without `X-Usherr-Locale`. The SPA sends its active UI locale as `X-Usherr-Locale`, which overrides it per request. | The SPA interface language (a browser preference); any Discord bot message |
| `discord.locale` | `discord` | `en` | Default language for the Discord bot's automated DMs, admin notices, slash-reply fallback and other bot prose. | Web UI API prose; the SPA interface language; CLI output |

The dashboard language selector is a browser-local preference (`localStorage`). It
never writes `webui.default_locale` or `discord.locale`, and neither admin setting
changes an existing user's stored UI language.

### Locale selection per message

- **Slash interactions:** `interaction.locale` → `interaction.guild_locale` →
  `discord.locale` → `en` (Discord locale codes are mapped back to canonical tags via
  `discord_locales.json`).
- **All direct messages, automated and interaction-triggered:** the target user's
  stored `users.locale` (recorded only from that user's own slash/component
  interactions, never from an admin acting on them) → `discord.locale` → `en`. A user
  with no recorded locale (common for Wizarr-onboarded users who never ran a slash
  command) resolves to `discord.locale` → `en` without an error.
- **Admin-channel notifications and permission/role warnings:** `discord.locale` →
  `en`, never the target user's locale.
- **Web UI API:** request header `X-Usherr-Locale` → `webui.default_locale` → `en`.
  Requests without the header get `webui.default_locale`, which is English by default.
- **CLI:** `USHERR_LOCALE` → `en`; independent of both admin settings.
- **Server logs, internal exception text and framework validation messages:** remain
  English (not translation targets). Localized templates may interpolate raw exception
  text.

## Validation, reports and review-state hashes

Translation validation is **two-tier and non-blocking**: English source and English
fallback are authoritative, so a release or merge never stalls on translation
completeness. Run the checks from `frontend/`:

```bash
cd frontend
npm run i18n:check        # exits non-zero only on hard errors; always prints the report
npm run i18n:report       # informational: completion/missing/obsolete/needs-review
npm run i18n:accept-review de-DE   # after reviewing: records reviewed English hashes
npm run i18n:extract      # optional; updates English catalogs only (keepRemoved: false)
```

`npm run i18n:check` is the single contributor command and covers frontend, backend,
docs and Discord constraints. It accepts `--json`, `--root <dir>`,
`--update-hashes <tag>` and `--baseline <tag>`. When CI runs it, the Markdown status
report is also appended to `$GITHUB_STEP_SUMMARY`. Reports are generated output and
must not be committed.

### Hard errors (fail `i18n:check` and CI)

- Invalid JSON or house style (catalog JSON is sorted keys, 2-space indentation, LF)
- Invalid or non-BCP-47 locale folder, invalid `meta.json`, folder/tag case mismatch,
  or a fixture-looking folder name (`test`, `fixture`, `mock`, `fake`)
- Literal dotted JSON keys inside catalog objects, or a non-English "translated"
  identifier key (also reported as obsolete, never accepted)
- English source completeness: a literal `t()`/`i18n.t()`/`translate()`/`locale_str()`
  key missing from English catalogs; English settings/setup label or help drift between
  frontend and backend catalogs; a settings key or setup check without English entries
- Placeholder mismatches or malformed `{{...}}` braces in a present translation, or an
  invalid plural category suffix for that locale
- Discord constraints: every `commands.json` value must be 1–100 characters, single-line
  and trimmed; literal `locale_str()` keys must exist in English `commands.json`;
  `discord_locales.json` values must be valid unique Discord locale codes and cover
  every shipped non-`en` backend tag
- Docs suffix drift: a non-English docs suffix must match a locale folder tag
  case-sensitively; `<slug>.en.md` is rejected; two files may not resolve to the same
  `(base slug, language)` pair
- Invalid `review-state.json` shape or version (hash mismatches are warnings only)

### Warnings and report only (never fail CI)

- Missing keys in a non-English catalog (a missing namespace file counts all its keys
  as missing) and empty or whitespace-only translated values (runtime treats them as
  missing and shows English)
- Obsolete keys present in a non-English catalog but absent from English
- Changed English source strings needing review: a translated key whose recorded hash
  in `review-state.json` no longer matches, or a translated key with no hash entry yet
  (`npm run i18n:accept-review <tag>` clears this after review)
- A non-English tag present in only one of `frontend/src/i18n/locales/` and
  `src/usherr/locales/`
- Missing plural categories, missing docs translations or `translations.<tag>.md`,
  stale review-state entries, and unused English keys reported for hygiene

### How to use the report

- **New keys:** English keys with no entry in a locale → reported as *missing*.
- **Changed English source:** hash mismatch → *needs review*; update the translation,
  then run `npm run i18n:accept-review <tag>`.
- **Obsolete/removed keys:** keys in a locale that no longer exist in English → delete
  them; obsolete keys are never auto-deleted in non-English catalogs.

Run `npm run i18n:report` before and after a translation pass or release to see exactly
what needs attention.

### `review-state.json` hashes

Each catalog tree has a sidecar at `frontend/src/i18n/review-state.json` and
`src/usherr/locales/review-state.json` with the shape:

```json
{
  "locales": {
    "de-DE": {
      "common:nav.dashboard": "<sha256 hex>"
    }
  },
  "version": 1
}
```

Keys are namespace-qualified frontend keys (`common:nav.dashboard`) or backend catalog
keys (`bot.invite.dmGreeting`); values are `sha256` of the UTF-8 bytes of the decoded
English source string. `en` has no entries. The files are metadata only: they are never
read at runtime, never stored in catalog values, and never a CI gate. Stale entries are
warnings cleared by the next `--update-hashes`/`--baseline` run for that tag. Sidecars
are updated only by `npm run i18n:accept-review <tag>` (or `--baseline`), scoped to that
one locale; do not edit them by hand or let one locale's PR touch another tag.

## In-app documentation

- Localized docs live beside the English files as `<slug>.<tag>.md`, for example
  `src/usherr/webui/docs/getting-started.de-DE.md`. The suffix tag must match the
  locale folder tag exactly, including case (`de-DE`, not `de` or `de-de`); the backend
  accepts BCP 47 tags such as `de-DE` and `pt-BR`, and `i18n:check` enforces alignment
  with the shipped locale folders. Never add `<slug>.en.md`; English is the unsuffixed
  file.
- Translation is optional per file. Each doc has a base English slug; localized files
  are grouped under that base section in the docs index and shown to users whose active
  UI language matches the tag.
- **Docs-only PR path:** add the `<slug>.<tag>.md` file(s) plus a minimal
  `frontend/src/i18n/locales/<tag>/meta.json` containing `nativeName`, `englishName`
  and `dir`. No namespace JSON is required yet; missing namespace files are warnings
  and English fallback covers the UI. The tag then appears in the language selector and
  docs resolution without code changes.
- **Fallback:** if the active locale has no translation for a doc, the English content
  is shown with a localized notice linking to the Translate page. There is no
  mixed-language sidebar: untranslated entries keep their English titles.
- **Link rules:** write internal doc links using the English base slug, for example
  `/docs/webhooks` or `/docs/webhooks#response-relay-contract`. The docs UI rewrites
  them to the localized slug when that translation exists for the active locale and
  otherwise leaves them on the English slug, preserving `#hash` and query strings.
  Non-docs routes (`/users`, `/account`, `/translate`, ...) are untouched.
- **Language switching:** on a localized doc, changing the language navigates to the
  same base doc in the new locale when available, otherwise to the English base,
  without reloading. A direct link to a localized slug still renders that document.

## Repository policy summary

- Human-written translations; tool-assisted drafts only with personal fluent review
  and ownership; no raw machine-translated dumps or AI-generated language packs.
- Translate values only, never keys or technical identifiers.
- Do not weaken validation or edit `review-state.json` by hand; use `npm run
  i18n:check`, `npm run i18n:report` and `npm run i18n:accept-review <tag>`.
- English source files remain the source of truth for keys and fallback strings.

Thanks for helping make usherr easier for more people!
