import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import ts from "typescript";

export const DEFAULT_LOCALE = "en";
export const REVIEW_STATE_VERSION = 1;

export const FRONTEND_NAMESPACES = [
  "common",
  "setup",
  "settings",
  "dashboard",
  "advanced",
  "users",
  "webhooks",
  "docs",
];

export const LITERAL_ONLY_NAMESPACES = new Set([
  "common",
  "dashboard",
  "advanced",
  "users",
  "webhooks",
  "docs",
]);

export const DYNAMIC_NAMESPACES = new Set(["settings", "setup"]);

export const BACKEND_NAMESPACES = ["commands", "cogs", "bot", "api", "cli"];

export const ALLOWED_SETUP_CHECKS = ["configuration", "encryption"];

export const PLURAL_CATEGORIES = new Set(["zero", "one", "two", "few", "many", "other"]);

// discord.Locale values (discord.py 2.7.1).
export const DISCORD_LOCALE_CODES = new Set([
  "en-US",
  "en-GB",
  "bg",
  "zh-CN",
  "zh-TW",
  "hr",
  "cs",
  "da",
  "nl",
  "fi",
  "fr",
  "de",
  "el",
  "hi",
  "hu",
  "it",
  "ja",
  "ko",
  "no",
  "pl",
  "pt-BR",
  "ro",
  "ru",
  "es-ES",
  "es-419",
  "sv-SE",
  "th",
  "tr",
  "uk",
  "vi",
  "id",
]);

export const LOCALE_TAG_RE = /^[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$/;
const FIXTURE_NAME_RE = /(test|fixture|mock|fake)/i;
const DOCS_SUFFIX_RE = /(\.[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})*)$/;
const PLURAL_KEY_RE = /^(.*)_(zero|one|two|few|many|other)$/;

// Fallback allowlist used when settings_store.py is unavailable (e.g. minimal
// temporary fixture trees). When settings_store.py exists, SETTING_KEYS is
// parsed from it so new settings are picked up automatically.
export const DEFAULT_SETTING_KEYS = [
  "discord.token",
  "discord.guild_id",
  "discord.invites_channel_id",
  "discord.admin_channel_id",
  "discord.onboarding_role_id",
  "discord.member_role_id",
  "discord.locale",
  "roles.allowed_role_ids",
  "roles.watch_role_ids",
  "onboarding.auto_invite",
  "onboarding.self_serve",
  "wizarr.url",
  "wizarr.public_url",
  "wizarr.api_key",
  "wizarr.server_ids",
  "wizarr.library_ids",
  "wizarr.expires_days",
  "wizarr.duration",
  "wizarr.allow_downloads",
  "wizarr.allow_live_tv",
  "jellyfin.url",
  "jellyfin.api_key",
  "seerr.url",
  "seerr.api_key",
  "questorr.url",
  "questorr.username",
  "questorr.password",
  "lifecycle.poll_interval",
  "lifecycle.max_duration_days",
  "lifecycle.guestpass_expiry_action",
  "lifecycle.kick_delete_seerr",
  "webui.port",
  "webui.default_locale",
  "security.encryption_key",
  "legacy.hide_channels_after_onboarding",
];

export function getPaths(root) {
  return {
    frontendLocales: path.join(root, "frontend", "src", "i18n", "locales"),
    frontendReviewState: path.join(root, "frontend", "src", "i18n", "review-state.json"),
    frontendSrc: path.join(root, "frontend", "src"),
    backendLocales: path.join(root, "src", "usherr", "locales"),
    backendReviewState: path.join(root, "src", "usherr", "locales", "review-state.json"),
    discordLocales: path.join(root, "src", "usherr", "locales", "discord_locales.json"),
    docsDir: path.join(root, "src", "usherr", "webui", "docs"),
    settingsStore: path.join(root, "src", "usherr", "settings_store.py"),
    backendSrc: path.join(root, "src", "usherr"),
    cogsDir: path.join(root, "src", "usherr", "cogs"),
  };
}

export function isPlainObject(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

export function sortValueDeep(value) {
  if (Array.isArray(value)) return value.map((item) => sortValueDeep(item));
  if (isPlainObject(value)) {
    const out = {};
    for (const key of Object.keys(value).sort()) {
      out[key] = sortValueDeep(value[key]);
    }
    return out;
  }
  return value;
}

export function serializeJson(value) {
  return `${JSON.stringify(sortValueDeep(value), null, 2)}\n`;
}

export function sha256Hex(value) {
  return crypto.createHash("sha256").update(String(value), "utf8").digest("hex");
}

function isDirectory(target) {
  try {
    return fs.statSync(target).isDirectory();
  } catch {
    return false;
  }
}

function isFile(target) {
  try {
    return fs.statSync(target).isFile();
  } catch {
    return false;
  }
}

function addHard(hardErrors, code, message, extra = {}) {
  hardErrors.push({ code, message, ...extra });
}

function addWarning(warnings, code, message, extra = {}) {
  warnings.push({ code, message, ...extra });
}

function pluralCategoriesFor(locale) {
  try {
    return new Intl.PluralRules(locale).resolvedOptions().pluralCategories;
  } catch {
    return ["other"];
  }
}

function splitPluralKey(key) {
  const match = PLURAL_KEY_RE.exec(key);
  if (!match) return null;
  return { base: match[1], category: match[2] };
}

/**
 * Flatten nested catalog JSON with i18next keySeparator ".". Returns leaf
 * strings plus structural problems (dotted keys, non-string values).
 */
export function flattenCatalog(value) {
  const leaves = new Map();
  const problems = [];

  const walk = (node, prefix) => {
    if (isPlainObject(node)) {
      const keys = Object.keys(node);
      // Empty objects (including an empty root or partial contributor
      // catalogs such as {"fields": {}}) carry no leaves and are allowed.
      if (keys.length === 0) return;
      for (const key of keys) {
        if (key.includes(".")) {
          problems.push({
            type: "dotted",
            rawKey: key,
            key: prefix ? `${prefix}.${key}` : key,
          });
        }
        const child = node[key];
        const nextPrefix = prefix ? `${prefix}.${key}` : key;
        if (typeof child === "string") {
          leaves.set(nextPrefix, child);
        } else if (isPlainObject(child)) {
          walk(child, nextPrefix);
        } else {
          problems.push({
            type: "non-string",
            key: nextPrefix,
            valueType: Array.isArray(child) ? "array" : child === null ? "null" : typeof child,
          });
        }
      }
      return;
    }
    if (typeof node === "string") {
      leaves.set(prefix, node);
      return;
    }
    problems.push({
      type: "non-string",
      key: prefix || "<root>",
      valueType: Array.isArray(node) ? "array" : node === null ? "null" : typeof node,
    });
  };

  walk(value, "");
  return { leaves, problems };
}

/**
 * Normalize JSON string escapes (e.g. `\u00fc` vs `ü`) so house-style
 * validation enforces sorted keys, 2-space indentation, LF endings and a
 * trailing newline without rejecting semantically identical re-escaping.
 */
function normalizeJsonStringEscapes(raw) {
  let out = "";
  let index = 0;
  while (index < raw.length) {
    if (raw[index] !== '"') {
      out += raw[index];
      index += 1;
      continue;
    }
    let cursor = index + 1;
    let literal = '"';
    while (cursor < raw.length) {
      if (raw[cursor] === "\\") {
        literal += raw[cursor] + (raw[cursor + 1] ?? "");
        cursor += 2;
        continue;
      }
      literal += raw[cursor];
      if (raw[cursor] === '"') {
        cursor += 1;
        break;
      }
      cursor += 1;
    }
    try {
      out += JSON.stringify(JSON.parse(literal));
    } catch {
      out += literal;
    }
    index = cursor;
  }
  return out;
}

function parseJsonFile(filePath, { hardErrors, relPath, locale, surface }) {
  let raw;
  try {
    raw = fs.readFileSync(filePath, "utf8");
  } catch (error) {
    addHard(hardErrors, "invalid-json", `${relPath}: could not read file (${error.message})`, {
      file: relPath,
      locale,
      surface,
    });
    return null;
  }
  // Windows checkouts with core.autocrlf=true may convert tracked JSON files
  // to uniform CRLF. Normalize uniform CRLF to LF before parsing and
  // house-style checks; mixed or lone-CR line endings remain hard errors.
  let text = raw;
  let mixedLineEndings = false;
  if (raw.includes("\r")) {
    if (raw.includes("\r\n")) {
      const withoutCrlf = raw.replace(/\r\n/g, "");
      if (withoutCrlf.includes("\r") || withoutCrlf.includes("\n")) {
        mixedLineEndings = true;
      } else {
        text = raw.replace(/\r\n/g, "\n");
      }
    } else {
      mixedLineEndings = true;
    }
  }
  let parsed;
  try {
    parsed = JSON.parse(text);
  } catch (error) {
    addHard(hardErrors, "invalid-json", `${relPath}: invalid JSON (${error.message})`, {
      file: relPath,
      locale,
      surface,
    });
    return null;
  }
  if (mixedLineEndings) {
    addHard(
      hardErrors,
      "json-house-style",
      `${relPath}: JSON has mixed line endings; use uniform LF (or uniform CRLF on Windows checkouts)`,
      { file: relPath, locale, surface },
    );
    return parsed;
  }
  const expected = serializeJson(parsed);
  if (text.includes("\r") || normalizeJsonStringEscapes(text) !== expected) {
    addHard(
      hardErrors,
      "json-house-style",
      `${relPath}: JSON must be 2-space indented, LF line endings, trailing newline and sorted keys`,
      { file: relPath, locale, surface },
    );
  }
  return parsed;
}

function loadCatalogFile(filePath, namespace, context) {
  const { root, hardErrors, locale, surface, tagInfo } = context;
  const relPath = path.relative(root, filePath).split(path.sep).join("/");
  const parsed = parseJsonFile(filePath, { hardErrors, relPath, locale, surface });
  if (parsed === null) {
    tagInfo.catalogs.set(namespace, { data: null, leaves: new Map(), invalid: true });
    return;
  }
  const { leaves, problems } = flattenCatalog(parsed);
  for (const problem of problems) {
    if (problem.type === "dotted") {
      addHard(
        hardErrors,
        "dotted-json-key",
        `${relPath}: catalog key "${problem.key}" contains a literal dot; nested objects map to dotted key paths under keySeparator "."`,
        { file: relPath, locale, surface, namespace, key: problem.key },
      );
    } else {
      addHard(
        hardErrors,
        "non-string-catalog-value",
        `${relPath}: catalog value for "${problem.key}" must be a string (found ${problem.valueType})`,
        { file: relPath, locale, surface, namespace, key: problem.key },
      );
    }
  }
  tagInfo.catalogs.set(namespace, { data: parsed, leaves, invalid: problems.length > 0 });
}

function loadLocaleTree(root, { tree, dirPath, hardErrors, warnings }) {
  const surface = tree;
  const result = { tree, dir: dirPath, exists: isDirectory(dirPath), tags: new Map() };
  if (!result.exists) return result;

  const entries = fs
    .readdirSync(dirPath, { withFileTypes: true })
    .sort((a, b) => a.name.localeCompare(b.name));

  for (const entry of entries) {
    if (!entry.isDirectory()) continue;
    const tag = entry.name;
    const tagDir = path.join(dirPath, tag);

    if (FIXTURE_NAME_RE.test(tag)) {
      addHard(
        hardErrors,
        "fixture-locale-folder",
        `${tree} locale folder "${tag}" looks like a test fixture; fixture locales must live under test fixtures, not shipped catalogs`,
        { surface, locale: tag },
      );
      continue;
    }
    if (!LOCALE_TAG_RE.test(tag)) {
      addHard(
        hardErrors,
        "invalid-locale-folder",
        `${tree} locale folder "${tag}" is not a valid BCP 47 tag`,
        { surface, locale: tag },
      );
      continue;
    }

    const tagInfo = { tag, dir: tagDir, meta: null, catalogs: new Map() };

    if (tree === "frontend") {
      const metaPath = path.join(tagDir, "meta.json");
      if (!isFile(metaPath)) {
        addHard(
          hardErrors,
          "invalid-locale-meta",
          `frontend locale "${tag}" is missing meta.json`,
          { surface, locale: tag, file: path.relative(root, metaPath).split(path.sep).join("/") },
        );
      } else {
        const relPath = path.relative(root, metaPath).split(path.sep).join("/");
        const meta = parseJsonFile(metaPath, { hardErrors, relPath, locale: tag, surface });
        if (meta !== null) {
          const problems = [];
          if (!isPlainObject(meta)) {
            problems.push("meta.json must be a JSON object");
          } else {
            if (typeof meta.nativeName !== "string" || !meta.nativeName.trim()) {
              problems.push("nativeName must be a non-empty string");
            }
            if (typeof meta.englishName !== "string" || !meta.englishName.trim()) {
              problems.push("englishName must be a non-empty string");
            }
            if (meta.dir !== "ltr" && meta.dir !== "rtl") {
              problems.push('dir must be "ltr" or "rtl"');
            }
            for (const field of ["locale", "code", "tag"]) {
              if (field in meta && meta[field] !== tag) {
                problems.push(`${field} "${String(meta[field])}" must match folder tag "${tag}" (case-sensitive)`);
              }
            }
          }
          if (problems.length > 0) {
            addHard(
              hardErrors,
              "invalid-locale-meta",
              `frontend locale "${tag}" meta.json: ${problems.join("; ")}`,
              { surface, locale: tag, file: relPath },
            );
          } else {
            tagInfo.meta = meta;
          }
        }
      }
    }

    let files = [];
    try {
      files = fs
        .readdirSync(tagDir, { withFileTypes: true })
        .filter((fileEntry) => fileEntry.isFile() && fileEntry.name.endsWith(".json"))
        .map((fileEntry) => fileEntry.name)
        .sort();
    } catch {
      files = [];
    }

    for (const filename of files) {
      if (filename === "meta.json") continue;
      const namespace = filename.slice(0, -".json".length);
      if (tree === "frontend" && !FRONTEND_NAMESPACES.includes(namespace)) {
        addWarning(
          warnings,
          "unexpected-namespace",
          `frontend locale "${tag}" has unexpected namespace file "${filename}"`,
          { surface, locale: tag, namespace },
        );
      }
      loadCatalogFile(path.join(tagDir, filename), namespace, {
        root,
        hardErrors,
        locale: tag,
        surface,
        tagInfo,
      });
    }

    result.tags.set(tag, tagInfo);
  }

  return result;
}

function isBackendCatalogsEnabled(paths) {
  if (!isDirectory(paths.backendLocales)) return false;
  const enDir = path.join(paths.backendLocales, DEFAULT_LOCALE);
  if (!isDirectory(enDir)) return false;
  try {
    return fs
      .readdirSync(enDir, { withFileTypes: true })
      .some(
        (entry) =>
          entry.isFile() && entry.name.endsWith(".json") && entry.name !== "meta.json",
      );
  } catch {
    return false;
  }
}

function loadReviewState(filePath, { root, hardErrors, surface, required }) {
  const relPath = path.relative(root, filePath).split(path.sep).join("/");
  if (!isFile(filePath)) {
    if (required) {
      addHard(hardErrors, "invalid-review-state", `${relPath}: missing review-state.json sidecar`, {
        file: relPath,
        surface,
      });
    }
    return { exists: false, valid: false, locales: {} };
  }
  const parsed = parseJsonFile(filePath, { hardErrors, relPath, surface });
  if (parsed === null) return { exists: true, valid: false, locales: {} };

  const problems = [];
  if (!isPlainObject(parsed)) {
    problems.push("root must be a JSON object");
  } else {
    if (parsed.version !== REVIEW_STATE_VERSION) {
      problems.push(`version must be ${REVIEW_STATE_VERSION}`);
    }
    if (!isPlainObject(parsed.locales)) {
      problems.push("locales must be a JSON object");
    } else {
      for (const [tag, entries] of Object.entries(parsed.locales)) {
        if (!isPlainObject(entries)) {
          problems.push(`locales.${tag} must be a JSON object mapping keys to hashes`);
          continue;
        }
        for (const [key, hash] of Object.entries(entries)) {
          if (typeof hash !== "string" || !/^[0-9a-f]{64}$/.test(hash)) {
            problems.push(`locales.${tag}["${key}"] must be a 64-character lowercase sha256 hex digest`);
          }
        }
      }
    }
  }
  if (problems.length > 0) {
    addHard(
      hardErrors,
      "invalid-review-state",
      `${relPath}: invalid review-state sidecar (${problems.join("; ")})`,
      { file: relPath, surface },
    );
    return {
      exists: true,
      valid: false,
      locales: isPlainObject(parsed) && isPlainObject(parsed.locales) ? parsed.locales : {},
    };
  }
  return { exists: true, valid: true, locales: parsed.locales };
}

function extractSettingKeys(settingsStorePath) {
  if (!isFile(settingsStorePath)) return new Set(DEFAULT_SETTING_KEYS);
  try {
    const text = fs.readFileSync(settingsStorePath, "utf8");
    const match = /SETTING_KEYS[^=]*=\s*\{/.exec(text);
    if (!match) return new Set(DEFAULT_SETTING_KEYS);
    const start = match.index + match[0].length;
    const end = text.indexOf("\n}", start);
    if (end === -1) return new Set(DEFAULT_SETTING_KEYS);
    const block = text.slice(start, end);
    const keys = [];
    const keyRe = /^\s*["']([^"']+)["']\s*:/gm;
    let keyMatch;
    while ((keyMatch = keyRe.exec(block)) !== null) {
      keys.push(keyMatch[1]);
    }
    return keys.length > 0 ? new Set(keys) : new Set(DEFAULT_SETTING_KEYS);
  } catch {
    return new Set(DEFAULT_SETTING_KEYS);
  }
}

function extractPlaceholders(value, hardErrors, context) {
  const names = [];
  const validRe = /\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}/g;
  let match;
  while ((match = validRe.exec(value)) !== null) {
    names.push(match[1]);
  }
  const stripped = value.replace(validRe, "");
  if (/[{}]/.test(stripped)) {
    addHard(
      hardErrors,
      "malformed-placeholder",
      `${context.describe}: malformed placeholder braces in "${value}"`,
      context.extra,
    );
    return { names: [...new Set(names)].sort(), malformed: true };
  }
  return { names: [...new Set(names)].sort(), malformed: false };
}

function validateTranslationsForSurface({
  surface,
  tag,
  catalogs,
  enCatalogs,
  hardErrors,
  warnings,
}) {
  // Placeholder + plural category hard errors for every present translation.
  for (const [namespace, catalog] of catalogs) {
    const leaves = catalog.leaves;
    const enLeaves = enCatalogs.get(namespace)?.leaves ?? new Map();
    for (const [key, value] of leaves) {
      if (typeof value !== "string" || value.trim() === "") continue;
      const describe = `${surface} ${tag} ${namespace}:${key}`;
      const extra = { surface, locale: tag, namespace, key };
      const placeholders = extractPlaceholders(value, hardErrors, { describe, extra });

      let sourceValue;
      if (enLeaves.has(key)) {
        sourceValue = enLeaves.get(key);
      } else {
        const plural = splitPluralKey(key);
        if (plural) {
          sourceValue =
            enLeaves.get(`${plural.base}_other`) ??
            enLeaves.get(`${plural.base}_one`) ??
            enLeaves.get(plural.base);
        }
      }
      if (typeof sourceValue === "string" && sourceValue.trim() !== "") {
        const sourceNames = extractPlaceholders(sourceValue, hardErrors, {
          describe: `${surface} ${DEFAULT_LOCALE} ${namespace}:${key}`,
          extra: { surface, locale: DEFAULT_LOCALE, namespace, key },
        }).names;
        if (!placeholders.malformed && sourceNames.join(",") !== placeholders.names.join(",")) {
          addHard(
            hardErrors,
            "placeholder-mismatch",
            `${describe}: placeholder set {${placeholders.names.join(", ")}} does not match English source {${sourceNames.join(", ")}}`,
            {
              ...extra,
              expected: sourceNames,
              actual: placeholders.names,
            },
          );
        }
      }

      const plural = splitPluralKey(key);
      if (plural) {
        const categories = pluralCategoriesFor(tag);
        if (!categories.includes(plural.category)) {
          addHard(
            hardErrors,
            "invalid-plural-category",
            `${describe}: plural suffix "_${plural.category}" is not a valid CLDR plural category for "${tag}" (allowed: ${categories.join(", ")})`,
            { ...extra, suffix: plural.category, allowed: categories },
          );
        }
      }
    }
  }

  // Missing plural categories warning (non-English locales with a partial plural group).
  if (tag !== DEFAULT_LOCALE) {
    const expectedCategories = pluralCategoriesFor(tag);
    for (const [namespace, enCatalog] of enCatalogs) {
      const enLeaves = enCatalog.leaves;
      const localeLeaves = catalogs.get(namespace)?.leaves ?? new Map();
      const bases = new Set();
      for (const key of enLeaves.keys()) {
        const plural = splitPluralKey(key);
        if (plural && PLURAL_CATEGORIES.has(plural.category)) bases.add(plural.base);
      }
      for (const base of bases) {
        let hasAny = false;
        for (const [key, value] of localeLeaves) {
          if (typeof value !== "string" || value.trim() === "") continue;
          if (key === base) {
            hasAny = true;
            break;
          }
          const plural = splitPluralKey(key);
          if (plural && plural.base === base) {
            hasAny = true;
            break;
          }
        }
        if (!hasAny) continue;
        for (const category of expectedCategories) {
          const candidate = localeLeaves.get(`${base}_${category}`);
          if (typeof candidate !== "string" || candidate.trim() === "") {
            addWarning(
              warnings,
              "missing-plural-category",
              `${surface} ${tag} ${namespace}:${base} is missing plural category "_${category}"`,
              { surface, locale: tag, namespace, key: base, category },
            );
          }
        }
      }
    }
  }
}

function computeSurfaceStats({
  surface,
  tag,
  present,
  enabled,
  catalogs,
  enCatalogs,
  reviewEntries,
  sidecarValid,
  hardErrors,
  warnings,
}) {
  const namespaces = new Set([...enCatalogs.keys(), ...catalogs.keys()]);
  if (surface === "frontend") {
    for (const ns of FRONTEND_NAMESPACES) namespaces.add(ns);
  }
  const sortedNamespaces = [...namespaces].sort();

  const nsStats = {};
  for (const ns of sortedNamespaces) {
    nsStats[ns] = {
      total: 0,
      translated: 0,
      missing: 0,
      empty: 0,
      obsolete: 0,
      needsReview: 0,
      completion: 100,
    };
  }

  const stats = {
    enabled,
    present,
    total: 0,
    translated: 0,
    missing: 0,
    empty: 0,
    obsolete: 0,
    needsReview: 0,
    completion: 100,
    namespaces: nsStats,
  };

  if (!enabled) {
    return stats;
  }

  if (!present) {
    let total = 0;
    for (const [ns, enCatalog] of enCatalogs) {
      const count = enCatalog.leaves.size;
      nsStats[ns].total = count;
      nsStats[ns].missing = count;
      nsStats[ns].completion = count === 0 ? 100 : 0;
      total += count;
    }
    stats.total = total;
    stats.missing = total;
    stats.completion = total === 0 ? 100 : 0;
    return stats;
  }

  for (const ns of sortedNamespaces) {
    const enLeaves = enCatalogs.get(ns)?.leaves ?? new Map();
    const localeLeaves = catalogs.get(ns)?.leaves ?? new Map();
    const nsStat = nsStats[ns];
    nsStat.total = enLeaves.size;

    for (const [key, enValue] of enLeaves) {
      if (!localeLeaves.has(key)) {
        nsStat.missing += 1;
        addWarning(
          warnings,
          "missing-key",
          `Missing translation ${ns}:${key} in ${surface} ${tag}`,
          { surface, locale: tag, namespace: ns, key },
        );
        continue;
      }
      const value = localeLeaves.get(key);
      if (typeof value !== "string" || value.trim() === "") {
        nsStat.empty += 1;
        addWarning(
          warnings,
          "empty-value",
          `Empty translation ${ns}:${key} in ${surface} ${tag}`,
          { surface, locale: tag, namespace: ns, key },
        );
      } else {
        nsStat.translated += 1;
      }
    }

    for (const key of localeLeaves.keys()) {
      if (!enLeaves.has(key)) {
        nsStat.obsolete += 1;
        addWarning(
          warnings,
          "obsolete-key",
          `Obsolete key ${ns}:${key} in ${surface} ${tag} (not present in English)`,
          { surface, locale: tag, namespace: ns, key },
        );
      }
    }

    if (tag !== DEFAULT_LOCALE) {
      for (const [key, value] of localeLeaves) {
        if (!enLeaves.has(key)) continue;
        if (typeof value !== "string" || value.trim() === "") continue;
        const keyId = surface === "frontend" ? `${ns}:${key}` : `${ns}.${key}`;
        const expectedHash = sha256Hex(enLeaves.get(key));
        const recordedHash = sidecarValid && isPlainObject(reviewEntries) ? reviewEntries[keyId] : undefined;
        if (typeof recordedHash !== "string") {
          nsStat.needsReview += 1;
          addWarning(
            warnings,
            "needs-review",
            `Needs review (never accepted) ${keyId} in ${surface} ${tag}`,
            { surface, locale: tag, namespace: ns, key, keyId, reason: "unreviewed", expectedHash },
          );
        } else if (recordedHash !== expectedHash) {
          nsStat.needsReview += 1;
          addWarning(
            warnings,
            "needs-review",
            `Needs review (English source changed) ${keyId} in ${surface} ${tag}`,
            {
              surface,
              locale: tag,
              namespace: ns,
              key,
              keyId,
              reason: "changed",
              expectedHash,
              recordedHash,
            },
          );
        }
      }
    }

    const total = nsStat.total;
    nsStat.completion = total === 0 ? 100 : round1((nsStat.translated / total) * 100);
    stats.total += nsStat.total;
    stats.translated += nsStat.translated;
    stats.missing += nsStat.missing;
    stats.empty += nsStat.empty;
    stats.obsolete += nsStat.obsolete;
    stats.needsReview += nsStat.needsReview;
  }

  stats.completion = stats.total === 0 ? 100 : round1((stats.translated / stats.total) * 100);
  void hardErrors;
  return stats;
}

function round1(value) {
  return Math.round(value * 10) / 10;
}

function combineStats(surfaces) {
  const out = {
    total: 0,
    translated: 0,
    missing: 0,
    empty: 0,
    obsolete: 0,
    needsReview: 0,
    completion: 100,
  };
  for (const stats of surfaces) {
    if (!stats || !stats.enabled) continue;
    out.total += stats.total;
    out.translated += stats.translated;
    out.missing += stats.missing;
    out.empty += stats.empty;
    out.obsolete += stats.obsolete;
    out.needsReview += stats.needsReview;
  }
  out.completion = out.total === 0 ? 100 : round1((out.translated / out.total) * 100);
  return out;
}

function scanFrontendLiterals(root, paths, enCatalogs, hardErrors) {
  const usedExplicit = new Set();
  const usedBare = new Set();
  if (!isDirectory(paths.frontendSrc)) return { usedExplicit, usedBare };

  const collectFiles = (dir) => {
    const out = [];
    let entries = [];
    try {
      entries = fs.readdirSync(dir, { withFileTypes: true });
    } catch {
      return out;
    }
    for (const entry of entries.sort((a, b) => a.name.localeCompare(b.name))) {
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) {
        if (entry.name === "node_modules") continue;
        out.push(...collectFiles(full));
        continue;
      }
      if (!entry.isFile()) continue;
      const rel = path.relative(paths.frontendSrc, full).split(path.sep).join("/");
      if (rel.startsWith("test/") || rel.includes("/__tests__/")) continue;
      if (/\.(test|spec)\.[cm]?[jt]sx?$/.test(entry.name)) continue;
      if (entry.name.endsWith(".d.ts")) continue;
      if (!/\.(ts|tsx)$/.test(entry.name)) continue;
      out.push(full);
    }
    return out;
  };

  const files = collectFiles(paths.frontendSrc);
  for (const filePath of files) {
    const relPath = path.relative(root, filePath).split(path.sep).join("/");
    let text;
    try {
      text = fs.readFileSync(filePath, "utf8");
    } catch {
      continue;
    }
    const sourceFile = ts.createSourceFile(
      filePath,
      text,
      ts.ScriptTarget.Latest,
      true,
      filePath.endsWith(".tsx") ? ts.ScriptKind.TSX : ts.ScriptKind.TS,
    );

    const unwrap = (expr) => {
      let current = expr;
      while (
        current &&
        (ts.isParenthesizedExpression(current) ||
          ts.isAsExpression(current) ||
          ts.isTypeAssertionExpression(current) ||
          ts.isNonNullExpression(current) ||
          (typeof ts.isSatisfiesExpression === "function" && ts.isSatisfiesExpression(current)))
      ) {
        current = current.expression;
      }
      return current;
    };

    const isTranslateCall = (call) => {
      const callee = unwrap(call.expression);
      if (!callee) return false;
      if (ts.isIdentifier(callee) && callee.text === "t") return true;
      if (ts.isPropertyAccessExpression(callee) && callee.name.text === "t") {
        const objText = callee.expression.getText(sourceFile);
        return (
          objText === "i18n" ||
          objText === "i18next" ||
          objText.endsWith(".i18n") ||
          objText.endsWith(".i18next")
        );
      }
      return false;
    };

    const visit = (node) => {
      if (ts.isCallExpression(node) && isTranslateCall(node) && node.arguments.length > 0) {
        const arg = unwrap(node.arguments[0]);
        if (arg && (ts.isStringLiteral(arg) || ts.isNoSubstitutionTemplateLiteral(arg))) {
          const literal = arg.text;
          const { line } = sourceFile.getLineAndCharacterOfPosition(arg.getStart(sourceFile));
          if (!literal) {
            addHard(
              hardErrors,
              "literal-key-missing",
              `${relPath}:${line + 1}: empty translation key`,
              { file: relPath, surface: "frontend" },
            );
          } else {
            const colon = literal.indexOf(":");
            const namespace = colon > 0 ? literal.slice(0, colon) : null;
            const key = colon > 0 ? literal.slice(colon + 1) : literal;
            let exists = false;
            if (namespace) {
              exists = Boolean(enCatalogs.get(namespace)?.leaves.has(key));
              usedExplicit.add(`${namespace}:${key}`);
            } else {
              for (const catalog of enCatalogs.values()) {
                if (catalog.leaves.has(key)) {
                  exists = true;
                  break;
                }
              }
              usedBare.add(key);
            }
            if (!exists) {
              addHard(
                hardErrors,
                "literal-key-missing",
                `${relPath}:${line + 1}: literal translation key "${literal}" is missing from English catalogs`,
                { file: relPath, surface: "frontend", key: literal, line: line + 1 },
              );
            }
          }
        }
      }
      ts.forEachChild(node, visit);
    };
    visit(sourceFile);
  }
  return { usedExplicit, usedBare };
}

function decodePythonString(raw) {
  return raw.replace(/\\(.)/g, (_match, char) => {
    switch (char) {
      case "n":
        return "\n";
      case "r":
        return "\r";
      case "t":
        return "\t";
      case "\\":
        return "\\";
      case "'":
        return "'";
      case '"':
        return '"';
      default:
        return char;
    }
  });
}

function stripPythonNoise(text) {
  let cleaned = text
    .replace(/"""(?:\\[\s\S]|[^\\])*?"""/g, '""')
    .replace(/'''(?:\\[\s\S]|[^\\])*?'''/g, "''");
  cleaned = cleaned
    .split(/\r?\n/)
    .map((line) => line.replace(/#.*$/, ""))
    .join("\n");
  return cleaned;
}

function scanBackendLiterals(root, paths, backendEnCatalogs, hardErrors) {
  if (!isDirectory(paths.backendSrc)) return;
  const collectFiles = (dir) => {
    const out = [];
    let entries = [];
    try {
      entries = fs.readdirSync(dir, { withFileTypes: true });
    } catch {
      return out;
    }
    for (const entry of entries.sort((a, b) => a.name.localeCompare(b.name))) {
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) {
        if (entry.name === "node_modules" || entry.name === "__pycache__") continue;
        out.push(...collectFiles(full));
        continue;
      }
      if (entry.isFile() && entry.name.endsWith(".py")) out.push(full);
    }
    return out;
  };

  const callRe = /\b(translate|locale_str)\s*\(\s*(['"])((?:\\.|(?!\2)[\s\S])*?)\2/g;
  for (const filePath of collectFiles(paths.backendSrc)) {
    const relPath = path.relative(root, filePath).split(path.sep).join("/");
    let raw;
    try {
      raw = fs.readFileSync(filePath, "utf8");
    } catch {
      continue;
    }
    const cleaned = stripPythonNoise(raw);
    callRe.lastIndex = 0;
    let match;
    while ((match = callRe.exec(cleaned)) !== null) {
      const key = decodePythonString(match[3]);
      const before = cleaned.slice(0, match.index);
      const line = before.split("\n").length;
      if (key.includes("{{") || key.includes("(")) {
        // Guard against unrelated prose inside parentheses; keys are identifier paths.
      }
      const dot = key.indexOf(".");
      let exists = false;
      if (dot > 0 && dot < key.length - 1) {
        const namespace = key.slice(0, dot);
        const rest = key.slice(dot + 1);
        exists = Boolean(backendEnCatalogs.get(namespace)?.leaves.has(rest));
      }
      if (!exists) {
        addHard(
          hardErrors,
          "literal-key-missing",
          `${relPath}:${line}: ${match[1]} literal key "${key}" is missing from English backend catalogs (expected "<namespace>.<dotted.path>")`,
          { file: relPath, surface: "backend", key, line },
        );
      }
    }
  }
}

function extractLocaleStrLiterals(text) {
  const cleaned = stripPythonNoise(text);
  const re = /\blocale_str\s*\(\s*(['"])((?:\\.|(?!\1)[\s\S])*?)\1/g;
  const out = [];
  let match;
  while ((match = re.exec(cleaned)) !== null) {
    out.push({ key: decodePythonString(match[2]), line: cleaned.slice(0, match.index).split("\n").length });
  }
  return out;
}

function validateDocs({ root, paths, frontendTags, languageTags, hardErrors, warnings }) {
  const foundDocsLangs = new Set();
  const foundTranslationsFiles = new Set();
  if (!isDirectory(paths.docsDir)) return;

  let entries = [];
  try {
    entries = fs
      .readdirSync(paths.docsDir, { withFileTypes: true })
      .filter((entry) => entry.isFile() && entry.name.endsWith(".md"))
      .map((entry) => entry.name)
      .sort();
  } catch {
    entries = [];
  }

  const pairs = new Map();
  for (const filename of entries) {
    const stem = filename.slice(0, -".md".length);
    const suffixMatch = DOCS_SUFFIX_RE.exec(stem);
    const lang = suffixMatch ? suffixMatch[1].slice(1) : null;
    const base = suffixMatch ? stem.slice(0, stem.length - suffixMatch[1].length) : stem;
    const relPath = path.relative(root, path.join(paths.docsDir, filename)).split(path.sep).join("/");

    if (lang === "en") {
      addHard(
        hardErrors,
        "docs-english-suffix",
        `${relPath}: English docs must not use an .en.md suffix`,
        { file: relPath, locale: "en", surface: "docs" },
      );
      foundDocsLangs.add("en");
    } else if (lang) {
      foundDocsLangs.add(lang);
      if (!frontendTags.has(lang)) {
        addHard(
          hardErrors,
          "docs-suffix-mismatch",
          `${relPath}: docs language suffix ".${lang}" does not case-sensitively match any frontend locale folder (${[...frontendTags].sort().join(", ")})`,
          { file: relPath, locale: lang, surface: "docs" },
        );
      }
      if (filename === `translations.${lang}.md`) foundTranslationsFiles.add(lang);
    }

    const pairKey = `${base}\u0000${lang ?? "en"}`;
    if (pairs.has(pairKey)) {
      addHard(
        hardErrors,
        "docs-duplicate",
        `${relPath}: duplicate docs entry for base "${base}" and language "${lang ?? "en"}" (also ${pairs.get(pairKey)})`,
        { file: relPath, locale: lang ?? "en", surface: "docs" },
      );
    } else {
      pairs.set(pairKey, relPath);
    }
  }

  for (const tag of languageTags) {
    if (tag === DEFAULT_LOCALE) continue;
    if (!foundDocsLangs.has(tag)) {
      addWarning(
        warnings,
        "missing-docs",
        `No localized docs files found for locale "${tag}"`,
        { locale: tag, surface: "docs" },
      );
    }
    if (!foundTranslationsFiles.has(tag)) {
      addWarning(
        warnings,
        "missing-translations-doc",
        `Missing docs/translations.${tag}.md for locale "${tag}"`,
        { locale: tag, surface: "docs" },
      );
    }
  }
}

function loadDiscordLocales({ root, paths, backendTags, hardErrors }) {
  const relPath = path.relative(root, paths.discordLocales).split(path.sep).join("/");
  if (!isFile(paths.discordLocales)) {
    addHard(
      hardErrors,
      "discord-mapping",
      `${relPath}: missing discord_locales.json`,
      { file: relPath, surface: "backend" },
    );
    return;
  }
  const parsed = parseJsonFile(paths.discordLocales, {
    hardErrors,
    relPath,
    surface: "backend",
  });
  if (parsed === null) return;
  if (!isPlainObject(parsed)) {
    addHard(hardErrors, "discord-mapping", `${relPath}: expected an object mapping tags to Discord locale codes`, {
      file: relPath,
      surface: "backend",
    });
    return;
  }
  const seenValues = new Map();
  for (const [tag, value] of Object.entries(parsed)) {
    if (!backendTags.has(tag)) {
      addHard(
        hardErrors,
        "discord-mapping",
        `${relPath}: key "${tag}" is not a shipped backend locale tag`,
        { file: relPath, locale: tag, surface: "backend" },
      );
    }
    if (typeof value !== "string" || !DISCORD_LOCALE_CODES.has(value)) {
      addHard(
        hardErrors,
        "discord-mapping",
        `${relPath}: "${tag}" maps to "${String(value)}", which is not a valid Discord locale code`,
        { file: relPath, locale: tag, surface: "backend" },
      );
      continue;
    }
    if (seenValues.has(value)) {
      addHard(
        hardErrors,
        "discord-mapping",
        `${relPath}: Discord locale "${value}" is mapped more than once ("${seenValues.get(value)}" and "${tag}")`,
        { file: relPath, locale: tag, surface: "backend" },
      );
    } else {
      seenValues.set(value, tag);
    }
  }
  for (const tag of backendTags) {
    if (tag === DEFAULT_LOCALE) continue;
    if (!(tag in parsed)) {
      addHard(
        hardErrors,
        "discord-mapping",
        `${relPath}: missing Discord locale mapping for shipped locale "${tag}"`,
        { file: relPath, locale: tag, surface: "backend" },
      );
    }
  }
}

function validateBackendCommands({ root, backendTree, paths, hardErrors }) {
  for (const [tag, tagInfo] of backendTree.tags) {
    const catalog = tagInfo.catalogs.get("commands");
    if (!catalog) continue;
    const relPath = path
      .relative(root, path.join(tagInfo.dir, "commands.json"))
      .split(path.sep)
      .join("/");
    for (const [key, value] of catalog.leaves) {
      if (typeof value !== "string") continue;
      const problems = [];
      const length = [...value].length;
      if (length < 1 || length > 100) problems.push(`length ${length} is outside 1-100`);
      if (/[\r\n]/.test(value)) problems.push("must be single-line");
      if (value !== value.trim()) problems.push("must not have leading/trailing whitespace");
      if (problems.length > 0) {
        addHard(
          hardErrors,
          "discord-command-constraint",
          `${relPath}: commands.${key} (${tag}): ${problems.join("; ")}`,
          { file: relPath, locale: tag, surface: "backend", namespace: "commands", key },
        );
      }
    }
  }

  if (!isDirectory(paths.cogsDir)) return;
  let files = [];
  try {
    files = fs
      .readdirSync(paths.cogsDir, { withFileTypes: true })
      .filter((entry) => entry.isFile() && entry.name.endsWith(".py"))
      .map((entry) => path.join(paths.cogsDir, entry.name))
      .sort();
  } catch {
    files = [];
  }
  const enCommands = backendTree.tags.get(DEFAULT_LOCALE)?.catalogs.get("commands")?.leaves ?? new Map();
  for (const filePath of files) {
    const relPath = path.relative(root, filePath).split(path.sep).join("/");
    let text;
    try {
      text = fs.readFileSync(filePath, "utf8");
    } catch {
      continue;
    }
    for (const literal of extractLocaleStrLiterals(text)) {
      let exists = false;
      if (literal.key.startsWith("commands.")) {
        exists = enCommands.has(literal.key.slice("commands.".length));
      }
      if (!exists) {
        addHard(
          hardErrors,
          "literal-key-missing",
          `${relPath}:${literal.line}: locale_str key "${literal.key}" is missing from English commands.json`,
          { file: relPath, surface: "backend", key: literal.key, line: literal.line },
        );
      }
    }
  }
}

function checkEnglishSettingsParity({
  paths,
  frontendEnCatalogs,
  backendEnCatalogs,
  backendEnabled,
  hardErrors,
}) {
  const frontendSettings = frontendEnCatalogs.get("settings")?.leaves ?? new Map();
  const backendApi = backendEnabled
    ? backendEnCatalogs.get("api")?.leaves ?? new Map()
    : new Map();

  const frontendFields = [...frontendSettings.keys()].filter(
    (key) => key === "fields" || key.startsWith("fields."),
  );
  const backendSettings = [...backendApi.keys()].filter(
    (key) => key === "settings" || key.startsWith("settings."),
  );
  const active = frontendFields.length > 0 || backendSettings.length > 0;
  if (active) {
    const settingKeys = [...extractSettingKeys(paths.settingsStore)].sort();
    const allowed = new Set(settingKeys);
    const matchLongest = (tail, candidates) => {
      let best = null;
      for (const candidate of candidates) {
        if (tail === candidate || tail.startsWith(`${candidate}.`)) {
          if (!best || candidate.length > best.length) best = candidate;
        }
      }
      return best;
    };

    for (const settingKey of settingKeys) {
      for (const attr of ["label", "help"]) {
        const frontendKey = `fields.${settingKey}.${attr}`;
        const frontendValue = frontendSettings.get(frontendKey);
        if (typeof frontendValue !== "string" || frontendValue.trim() === "") {
          addHard(
            hardErrors,
            "missing-english-setting-key",
            `frontend en settings.json is missing non-empty "${frontendKey}" for SETTING_KEYS "${settingKey}"`,
            { surface: "frontend", locale: "en", namespace: "settings", key: frontendKey },
          );
        }
        if (backendEnabled) {
          const backendKey = `settings.${settingKey}.${attr}`;
          const backendValue = backendApi.get(backendKey);
          if (typeof backendValue !== "string" || backendValue.trim() === "") {
            addHard(
              hardErrors,
              "missing-english-setting-key",
              `backend en api.json is missing non-empty "${backendKey}" for SETTING_KEYS "${settingKey}"`,
              { surface: "backend", locale: "en", namespace: "api", key: backendKey },
            );
          } else if (typeof frontendValue === "string" && frontendValue !== backendValue) {
            addHard(
              hardErrors,
              "setting-english-parity",
              `English setting "${settingKey}".${attr} differs between frontend settings.json ("${frontendValue}") and backend api.json ("${backendValue}")`,
              { surface: "frontend", locale: "en", namespace: "settings", key: frontendKey },
            );
          }
        }
      }
    }

    for (const flatKey of frontendFields) {
      const tail = flatKey === "fields" ? "" : flatKey.slice("fields.".length);
      if (!tail || !matchLongest(tail, allowed)) {
        addHard(
          hardErrors,
          "unknown-setting-field",
          `frontend en settings.json key "${flatKey}" does not correspond to any SETTING_KEYS entry`,
          { surface: "frontend", locale: "en", namespace: "settings", key: flatKey },
        );
      }
    }
    for (const flatKey of backendSettings) {
      const tail = flatKey === "settings" ? "" : flatKey.slice("settings.".length);
      if (!tail || !matchLongest(tail, allowed)) {
        addHard(
          hardErrors,
          "unknown-setting-field",
          `backend en api.json key "${flatKey}" does not correspond to any SETTING_KEYS entry`,
          { surface: "backend", locale: "en", namespace: "api", key: flatKey },
        );
      }
    }
  }

  const frontendSetup = frontendEnCatalogs.get("setup")?.leaves ?? new Map();
  const frontendSetupChecks = [...frontendSetup.keys()].filter(
    (key) => key === "checks" || key.startsWith("checks."),
  );
  const frontendSetupFields = [...frontendSetup.keys()].filter(
    (key) => key === "fields" || key.startsWith("fields."),
  );
  const backendSetupChecks = [...backendApi.keys()].filter(
    (key) => key === "setup.checks" || key.startsWith("setup.checks."),
  );
  const setupActive = frontendSetupChecks.length > 0 || backendSetupChecks.length > 0;
  const allowedChecks = new Set(ALLOWED_SETUP_CHECKS);

  for (const flatKey of frontendSetupChecks) {
    const checkName = flatKey.split(".")[1];
    if (checkName && !allowedChecks.has(checkName)) {
      addHard(
        hardErrors,
        "unknown-setup-check",
        `frontend en setup.json key "${flatKey}" references unknown setup check "${checkName}" (allowed: ${ALLOWED_SETUP_CHECKS.join(", ")})`,
        { surface: "frontend", locale: "en", namespace: "setup", key: flatKey },
      );
    }
  }
  for (const flatKey of backendSetupChecks) {
    const checkName = flatKey.split(".")[2];
    if (checkName && !allowedChecks.has(checkName)) {
      addHard(
        hardErrors,
        "unknown-setup-check",
        `backend en api.json key "${flatKey}" references unknown setup check "${checkName}" (allowed: ${ALLOWED_SETUP_CHECKS.join(", ")})`,
        { surface: "backend", locale: "en", namespace: "api", key: flatKey },
      );
    }
  }
  if (setupActive && backendEnabled) {
    for (const checkName of ALLOWED_SETUP_CHECKS) {
      for (const attr of ["label", "detail"]) {
        const frontendKey = `checks.${checkName}.${attr}`;
        const frontendValue = frontendSetup.get(frontendKey);
        if (typeof frontendValue !== "string" || frontendValue.trim() === "") {
          addHard(
            hardErrors,
            "missing-english-setup-check",
            `frontend en setup.json is missing non-empty "${frontendKey}"`,
            { surface: "frontend", locale: "en", namespace: "setup", key: frontendKey },
          );
        }
        const backendKey = `setup.checks.${checkName}.${attr}`;
        const backendValue = backendApi.get(backendKey);
        if (typeof backendValue !== "string" || backendValue.trim() === "") {
          addHard(
            hardErrors,
            "missing-english-setup-check",
            `backend en api.json is missing non-empty "${backendKey}"`,
            { surface: "backend", locale: "en", namespace: "api", key: backendKey },
          );
        } else if (typeof frontendValue === "string" && frontendValue !== backendValue) {
          addHard(
            hardErrors,
            "setup-english-parity",
            `English setup check "${checkName}".${attr} differs between frontend setup.json ("${frontendValue}") and backend api.json ("${backendValue}")`,
            { surface: "frontend", locale: "en", namespace: "setup", key: frontendKey },
          );
        }
      }
    }
  }
  if (frontendSetupFields.length > 0) {
    const settingKeys = [...extractSettingKeys(paths.settingsStore)].sort();
    const candidates = [...settingKeys, ...ALLOWED_SETUP_CHECKS];
    for (const flatKey of frontendSetupFields) {
      const tail = flatKey === "fields" ? "" : flatKey.slice("fields.".length);
      let matched = false;
      if (tail) {
        for (const candidate of candidates) {
          if (tail === candidate || tail.startsWith(`${candidate}.`)) {
            matched = true;
            break;
          }
        }
      }
      if (!matched) {
        addHard(
          hardErrors,
          "unknown-setup-field",
          `frontend en setup.json key "${flatKey}" does not correspond to a SETTING_KEYS entry or setup check allowlist entry`,
          { surface: "frontend", locale: "en", namespace: "setup", key: flatKey },
        );
      }
    }
  }
}

function collectStaleReviewWarnings({
  surface,
  sidecar,
  tree,
  enCatalogs,
  tagPresentFn,
  warnings,
}) {
  if (!sidecar.valid) return;
  for (const [tag, entries] of Object.entries(sidecar.locales)) {
    if (tag === DEFAULT_LOCALE) continue;
    if (!isPlainObject(entries)) continue;
    const localePresent = tagPresentFn(tag);
    const localeCatalogs = localePresent ? tree.tags.get(tag)?.catalogs : undefined;
    for (const keyId of Object.keys(entries)) {
      const separator = surface === "frontend" ? ":" : ".";
      const index = keyId.indexOf(separator);
      let live = false;
      if (index > 0 && localeCatalogs) {
        const namespace = keyId.slice(0, index);
        const key = keyId.slice(index + 1);
        const localeValue = localeCatalogs.get(namespace)?.leaves.get(key);
        const enValue = enCatalogs.get(namespace)?.leaves.get(key);
        live = typeof localeValue === "string" && localeValue.trim() !== "" && enValue !== undefined;
      }
      if (!live) {
        addWarning(
          warnings,
          "stale-review-entry",
          `Stale review-state entry ${keyId} for ${surface} locale "${tag}" (key removed or not translated)`,
          { surface, locale: tag, keyId },
        );
      }
    }
  }
}

export function analyze(root) {
  const paths = getPaths(root);
  const hardErrors = [];
  const warnings = [];

  const frontendTree = loadLocaleTree(root, {
    tree: "frontend",
    dirPath: paths.frontendLocales,
    hardErrors,
    warnings,
  });
  if (!frontendTree.exists) {
    addHard(
      hardErrors,
      "invalid-locale-folder",
      `frontend locale directory is missing: ${path.relative(root, paths.frontendLocales).split(path.sep).join("/")}`,
      { surface: "frontend" },
    );
  }

  const backendEnabled = isBackendCatalogsEnabled(paths);
  let backendTree = { tree: "backend", dir: paths.backendLocales, exists: false, tags: new Map() };
  if (backendEnabled) {
    backendTree = loadLocaleTree(root, {
      tree: "backend",
      dirPath: paths.backendLocales,
      hardErrors,
      warnings,
    });
  }

  const frontendReview = loadReviewState(paths.frontendReviewState, {
    root,
    hardErrors,
    surface: "frontend",
    required: true,
  });
  const backendReview = backendEnabled
    ? loadReviewState(paths.backendReviewState, {
        root,
        hardErrors,
        surface: "backend",
        required: true,
      })
    : { exists: false, valid: false, locales: {} };

  const enFrontend = frontendTree.tags.get(DEFAULT_LOCALE) ?? null;
  if (!enFrontend) {
    addHard(
      hardErrors,
      "invalid-locale-folder",
      `frontend English catalog is missing (${path.relative(root, path.join(paths.frontendLocales, "en")).split(path.sep).join("/")})`,
      { surface: "frontend", locale: DEFAULT_LOCALE },
    );
  }
  const enFrontendCatalogs = enFrontend?.catalogs ?? new Map();

  const enBackend = backendEnabled ? backendTree.tags.get(DEFAULT_LOCALE) ?? null : null;
  if (backendEnabled && !enBackend) {
    addHard(
      hardErrors,
      "invalid-locale-folder",
      `backend English catalog is missing (${path.relative(root, path.join(paths.backendLocales, "en")).split(path.sep).join("/")})`,
      { surface: "backend", locale: DEFAULT_LOCALE },
    );
  }
  const enBackendCatalogs = enBackend?.catalogs ?? new Map();

  // Validate translations/formatting for every present tag in both trees.
  const validateSurfaceTree = (tree, enCatalogs) => {
    for (const [tag, tagInfo] of tree.tags) {
      validateTranslationsForSurface({
        surface: tree.tree,
        tag,
        catalogs: tagInfo.catalogs,
        enCatalogs,
        hardErrors,
        warnings,
      });
    }
  };
  validateSurfaceTree(frontendTree, enFrontendCatalogs);
  if (backendEnabled) validateSurfaceTree(backendTree, enBackendCatalogs);

  // Literal key scans.
  const { usedExplicit, usedBare } = scanFrontendLiterals(
    root,
    paths,
    enFrontendCatalogs,
    hardErrors,
  );
  if (backendEnabled) {
    scanBackendLiterals(root, paths, enBackendCatalogs, hardErrors);
  }

  // English parity / allowlist checks.
  checkEnglishSettingsParity({
    paths,
    frontendEnCatalogs: enFrontendCatalogs,
    backendEnCatalogs: enBackendCatalogs,
    backendEnabled,
    hardErrors,
  });

  // Docs suffix / duplicates / missing docs warnings.
  const frontendTags = new Set(frontendTree.tags.keys());
  const backendTags = backendEnabled ? new Set(backendTree.tags.keys()) : new Set();
  const languageTagSet = new Set([...frontendTags, ...backendTags]);
  if (languageTagSet.size === 0) languageTagSet.add(DEFAULT_LOCALE);
  const languageTags = [...languageTagSet].sort((a, b) => {
    if (a === DEFAULT_LOCALE) return -1;
    if (b === DEFAULT_LOCALE) return 1;
    return a.localeCompare(b);
  });

  validateDocs({
    root,
    paths,
    frontendTags,
    languageTags,
    hardErrors,
    warnings,
  });

  // Discord constraints / mapping validation.
  if (backendEnabled) {
    validateBackendCommands({ root, backendTree, paths, hardErrors });
    loadDiscordLocales({ root, paths, backendTags, hardErrors });
  }

  // One-tree-only warnings.
  for (const tag of languageTags) {
    if (tag === DEFAULT_LOCALE) continue;
    const inFrontend = frontendTags.has(tag);
    const inBackend = backendEnabled && backendTags.has(tag);
    if (inFrontend !== inBackend) {
      const only = inFrontend ? "frontend" : "backend";
      addWarning(
        warnings,
        "one-tree-only",
        `Locale "${tag}" is present only in the ${only} catalog tree`,
        { locale: tag, surface: only },
      );
    }
  }

  // Stale review-state entries.
  collectStaleReviewWarnings({
    surface: "frontend",
    sidecar: frontendReview,
    tree: frontendTree,
    enCatalogs: enFrontendCatalogs,
    tagPresentFn: (tag) => frontendTree.tags.has(tag),
    warnings,
  });
  if (backendEnabled) {
    collectStaleReviewWarnings({
      surface: "backend",
      sidecar: backendReview,
      tree: backendTree,
      enCatalogs: enBackendCatalogs,
      tagPresentFn: (tag) => backendTree.tags.has(tag),
      warnings,
    });
  }

  // English-side hygiene for literal-only frontend namespaces.
  if (isDirectory(paths.frontendSrc)) {
    for (const namespace of LITERAL_ONLY_NAMESPACES) {
      const enLeaves = enFrontendCatalogs.get(namespace)?.leaves ?? new Map();
      for (const key of enLeaves.keys()) {
        const explicit = usedExplicit.has(`${namespace}:${key}`);
        if (!explicit && !usedBare.has(key)) {
          addWarning(
            warnings,
            "unused-english-key",
            `Unused English key ${namespace}:${key} (not referenced by a literal t() call)`,
            { surface: "frontend", locale: DEFAULT_LOCALE, namespace, key },
          );
        }
      }
    }
  }

  // Build per-language statistics.
  const languages = [];
  for (const tag of languageTags) {
    const frontendPresent = frontendTree.tags.has(tag);
    const frontendCatalogs = frontendPresent
      ? frontendTree.tags.get(tag).catalogs
      : new Map();
    const frontendStats = computeSurfaceStats({
      surface: "frontend",
      tag,
      present: frontendPresent,
      enabled: frontendTree.exists,
      catalogs: frontendCatalogs,
      enCatalogs: enFrontendCatalogs,
      reviewEntries: frontendReview.locales[tag] ?? {},
      sidecarValid: frontendReview.valid,
      hardErrors,
      warnings,
    });

    let backendStats;
    if (backendEnabled) {
      const backendPresent = backendTree.tags.has(tag);
      const backendCatalogs = backendPresent ? backendTree.tags.get(tag).catalogs : new Map();
      backendStats = computeSurfaceStats({
        surface: "backend",
        tag,
        present: backendPresent,
        enabled: true,
        catalogs: backendCatalogs,
        enCatalogs: enBackendCatalogs,
        reviewEntries: backendReview.locales[tag] ?? {},
        sidecarValid: backendReview.valid,
        hardErrors,
        warnings,
      });
    } else {
      backendStats = {
        enabled: false,
        present: false,
        total: 0,
        translated: 0,
        missing: 0,
        empty: 0,
        obsolete: 0,
        needsReview: 0,
        completion: 100,
        namespaces: {},
      };
    }

    const combined = combineStats([frontendStats, backendStats]);
    const localeHardErrors = hardErrors.filter((error) => error.locale === tag).length;
    languages.push({
      tag,
      source: tag === DEFAULT_LOCALE,
      frontend: frontendStats,
      backend: backendStats,
      combined,
      hardErrors: localeHardErrors,
    });
  }

  return {
    root,
    backendCatalogsEnabled: backendEnabled,
    summary: {
      languages: languages.length,
      frontendKeys: [...enFrontendCatalogs.values()].reduce((sum, catalog) => sum + catalog.leaves.size, 0),
      backendKeys: backendEnabled
        ? [...enBackendCatalogs.values()].reduce((sum, catalog) => sum + catalog.leaves.size, 0)
        : 0,
      hardErrors: hardErrors.length,
      warnings: warnings.length,
    },
    hardErrors,
    warnings,
    languages,
  };
}

function readLocaleCatalogsLoose(dirPath) {
  const out = new Map();
  if (!isDirectory(dirPath)) return out;
  let entries = [];
  try {
    entries = fs
      .readdirSync(dirPath, { withFileTypes: true })
      .filter((entry) => entry.isFile() && entry.name.endsWith(".json") && entry.name !== "meta.json")
      .map((entry) => entry.name)
      .sort();
  } catch {
    return out;
  }
  for (const filename of entries) {
    const namespace = filename.slice(0, -".json".length);
    try {
      const parsed = JSON.parse(fs.readFileSync(path.join(dirPath, filename), "utf8"));
      out.set(namespace, flattenCatalog(parsed).leaves);
    } catch {
      // Invalid catalogs are reported by analyze(); acceptance skips unreadable files.
    }
  }
  return out;
}

function computeHashEntries(enCatalogs, localeCatalogs, surface) {
  const entries = {};
  for (const [namespace, localeLeaves] of localeCatalogs) {
    const enLeaves = enCatalogs.get(namespace);
    if (!enLeaves) continue;
    for (const [key, value] of localeLeaves) {
      if (typeof value !== "string" || value.trim() === "") continue;
      if (!enLeaves.has(key)) continue;
      const keyId = surface === "frontend" ? `${namespace}:${key}` : `${namespace}.${key}`;
      entries[keyId] = sha256Hex(enLeaves.get(key));
    }
  }
  return sortValueDeep(entries);
}

function updateReviewStateSidecar(filePath, tag, entries, surface) {
  const relPath = filePath.split(path.sep).join("/");
  let data = { version: REVIEW_STATE_VERSION, locales: {} };
  if (isFile(filePath)) {
    let parsed;
    try {
      parsed = JSON.parse(fs.readFileSync(filePath, "utf8"));
    } catch (error) {
      throw new Error(`${surface} review-state.json is invalid JSON: ${error.message}`);
    }
    if (
      !isPlainObject(parsed) ||
      parsed.version !== REVIEW_STATE_VERSION ||
      !isPlainObject(parsed.locales)
    ) {
      throw new Error(`${surface} review-state.json has an invalid shape`);
    }
    data = parsed;
  }
  const next = {
    ...data,
    version: REVIEW_STATE_VERSION,
    locales: {
      ...data.locales,
      [tag]: sortValueDeep(entries),
    },
  };
  const serialized = serializeJson(next);
  const current = isFile(filePath) ? fs.readFileSync(filePath, "utf8") : null;
  if (current !== serialized) {
    fs.writeFileSync(filePath, serialized, "utf8");
  }
  void relPath;
}

export function acceptReviewHashes(root, tag) {
  if (!tag || typeof tag !== "string") {
    throw new Error("Missing locale tag for --update-hashes/--baseline");
  }
  if (tag === DEFAULT_LOCALE) {
    throw new Error('English ("en") has no review-state entries');
  }
  const paths = getPaths(root);
  const surfaces = [];
  const frontendTagDir = path.join(paths.frontendLocales, tag);
  if (isDirectory(frontendTagDir)) {
    const entries = computeHashEntries(
      readLocaleCatalogsLoose(path.join(paths.frontendLocales, DEFAULT_LOCALE)),
      readLocaleCatalogsLoose(frontendTagDir),
      "frontend",
    );
    updateReviewStateSidecar(paths.frontendReviewState, tag, entries, "frontend");
    surfaces.push("frontend");
  }
  if (isBackendCatalogsEnabled(paths)) {
    const backendTagDir = path.join(paths.backendLocales, tag);
    if (isDirectory(backendTagDir)) {
      const entries = computeHashEntries(
        readLocaleCatalogsLoose(path.join(paths.backendLocales, DEFAULT_LOCALE)),
        readLocaleCatalogsLoose(backendTagDir),
        "backend",
      );
      updateReviewStateSidecar(paths.backendReviewState, tag, entries, "backend");
      surfaces.push("backend");
    }
  }
  if (surfaces.length === 0) {
    throw new Error(
      `Locale "${tag}" was not found under frontend/src/i18n/locales/ or src/usherr/locales/`,
    );
  }
  return { tag, surfaces };
}

function formatPercent(value) {
  return `${Number(value).toFixed(1)}%`;
}

function formatWarningSample(warning) {
  return `${warning.message}`;
}

export function formatMarkdownReport(report) {
  const lines = [];
  lines.push("## Translation status");
  lines.push("");
  lines.push(
    `Catalogs: frontend \`frontend/src/i18n/locales/\`${report.backendCatalogsEnabled ? ", backend `src/usherr/locales/`" : " — backend catalogs not found (backend checks skipped)"}`,
  );
  lines.push("");
  lines.push("### Per-language status");
  lines.push("");
  lines.push(
    "| Language | Frontend | Backend | Combined | Missing | Empty | Obsolete | Needs review | Hard errors |",
  );
  lines.push("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |");
  for (const language of report.languages) {
    const backendCell = language.backend.enabled
      ? formatPercent(language.backend.completion)
      : "n/a";
    const totals = {
      missing: language.frontend.missing + language.backend.missing,
      empty: language.frontend.empty + language.backend.empty,
      obsolete: language.frontend.obsolete + language.backend.obsolete,
      needsReview: language.frontend.needsReview + language.backend.needsReview,
    };
    lines.push(
      `| ${language.tag} | ${formatPercent(language.frontend.completion)} | ${backendCell} | ${formatPercent(language.combined.completion)} | ${totals.missing} | ${totals.empty} | ${totals.obsolete} | ${totals.needsReview} | ${language.hardErrors} |`,
    );
  }
  lines.push("");
  lines.push("### Per-namespace breakdown");
  lines.push("");
  for (const language of report.languages) {
    lines.push(`#### ${language.tag}`);
    lines.push("");
    lines.push("| Surface | Namespace | Completion | Missing | Empty | Obsolete | Needs review |");
    lines.push("| --- | --- | ---: | ---: | ---: | ---: | ---: |");
    const surfaces = [
      language.frontend.enabled && language.frontend.present ? ["frontend", language.frontend] : null,
      language.backend.enabled && language.backend.present ? ["backend", language.backend] : null,
    ].filter(Boolean);
    if (surfaces.length === 0) {
      lines.push("| — | — | — | — | — | — | — |");
    }
    for (const [surfaceName, stats] of surfaces) {
      for (const namespace of Object.keys(stats.namespaces).sort()) {
        const ns = stats.namespaces[namespace];
        lines.push(
          `| ${surfaceName} | ${namespace} | ${formatPercent(ns.completion)} | ${ns.missing} | ${ns.empty} | ${ns.obsolete} | ${ns.needsReview} |`,
        );
      }
    }
    lines.push("");
  }

  lines.push(`### Hard errors (${report.hardErrors.length})`);
  lines.push("");
  if (report.hardErrors.length === 0) {
    lines.push("No hard errors.");
  } else {
    for (const error of report.hardErrors) {
      const location = error.file ? ` (${error.file})` : "";
      lines.push(`- \`${error.code}\`${location}: ${error.message}`);
    }
  }
  lines.push("");

  lines.push(`### Warnings (${report.warnings.length})`);
  lines.push("");
  if (report.warnings.length === 0) {
    lines.push("No warnings.");
  } else {
    const grouped = new Map();
    for (const warning of report.warnings) {
      if (!grouped.has(warning.code)) grouped.set(warning.code, []);
      grouped.get(warning.code).push(warning);
    }
    for (const code of [...grouped.keys()].sort()) {
      const group = grouped.get(code);
      lines.push(`- \`${code}\`: ${group.length}`);
      const sampleLimit = 10;
      for (const warning of group.slice(0, sampleLimit)) {
        lines.push(`  - ${formatWarningSample(warning)}`);
      }
      if (group.length > sampleLimit) {
        lines.push(`  - … and ${group.length - sampleLimit} more`);
      }
    }
  }
  lines.push("");
  return lines.join("\n");
}

export function appendStepSummary(markdown) {
  const summaryPath = process.env.GITHUB_STEP_SUMMARY;
  if (!summaryPath) return;
  const content = markdown.endsWith("\n") ? markdown : `${markdown}\n`;
  fs.appendFileSync(summaryPath, `${content}\n`, "utf8");
}

export function parseCliArgs(argv) {
  const args = {
    root: null,
    json: false,
    updateHashes: null,
    baseline: null,
    positionals: [],
  };
  const readValue = (arg, index) => {
    const next = argv[index + 1];
    if (next !== undefined && !next.startsWith("--")) return { value: next, consumed: 1 };
    return { value: true, consumed: 0 };
  };
  for (let index = 0; index < argv.length; index += 1) {
    const arg = argv[index];
    if (arg === "--json") {
      args.json = true;
    } else if (arg === "--root") {
      const { value, consumed } = readValue(arg, index);
      if (value === true) throw new Error("--root requires a directory argument");
      args.root = value;
      index += consumed;
    } else if (arg.startsWith("--root=")) {
      args.root = arg.slice("--root=".length);
    } else if (arg === "--update-hashes") {
      const { value, consumed } = readValue(arg, index);
      args.updateHashes = value;
      index += consumed;
    } else if (arg.startsWith("--update-hashes=")) {
      args.updateHashes = arg.slice("--update-hashes=".length);
    } else if (arg === "--baseline") {
      const { value, consumed } = readValue(arg, index);
      args.baseline = value;
      index += consumed;
    } else if (arg.startsWith("--baseline=")) {
      args.baseline = arg.slice("--baseline=".length);
    } else if (arg.startsWith("--")) {
      throw new Error(`Unknown option: ${arg}`);
    } else {
      args.positionals.push(arg);
    }
  }
  if (args.updateHashes === true && args.positionals.length > 0) {
    args.updateHashes = args.positionals.shift();
  }
  if (args.baseline === true && args.positionals.length > 0) {
    args.baseline = args.positionals.shift();
  }
  return args;
}
