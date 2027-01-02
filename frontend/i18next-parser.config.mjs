// i18next-parser config (key extraction into English catalogs only).
//
// The extractor only sees literal `t()` calls. Dynamic keys under
// `settings.fields.<setting.key>.*` and `setup.fields.<setting.key>.*` are
// invisible to it, so pruning via `keepRemoved: false` is scoped to the
// literal-only namespaces. The `settings` and `setup` namespaces are kept
// (`keepRemoved: true`); their dynamic keys are validated against the
// SETTING_KEYS / setup-check allowlists by `scripts/check-i18n.mjs`.
//
// The default export is a config-as-function `(file) => ({...})`. The CLI
// wrapper `scripts/extract-i18n.mjs` resolves it per namespace into the
// `keepRemoved` RegExp-pattern form understood by i18next-parser.

export const LITERAL_ONLY_NAMESPACES = [
  "common",
  "dashboard",
  "advanced",
  "users",
  "webhooks",
  "docs",
];

export const DYNAMIC_KEY_NAMESPACES = ["settings", "setup"];

export const PARSER_INPUT = ["src/**/*.{ts,tsx}"];

const baseConfig = {
  contextSeparator: "_",
  createOldCatalogs: false,
  defaultNamespace: "common",
  defaultValue: "",
  indentation: 2,
  keySeparator: ".",
  lexers: {
    ts: ["JavascriptLexer"],
    tsx: ["JsxLexer"],
    default: ["JavascriptLexer"],
  },
  lineEnding: "lf",
  locales: ["en"],
  namespaceSeparator: ":",
  pluralSeparator: "_",
  output: "src/i18n/locales/en/$NAMESPACE.json",
  sort: false,
  verbose: false,
};

function namespaceForFile(file) {
  const normalized = String(file ?? "").replace(/\\/g, "/");
  const filenameMatch = /([^/]+)\.json$/.exec(normalized);
  if (filenameMatch) return filenameMatch[1];
  const trimmed = normalized.replace(/\/$/, "");
  const lastSegment = trimmed.includes("/") ? trimmed.slice(trimmed.lastIndexOf("/") + 1) : trimmed;
  return lastSegment.replace(/\.json$/, "");
}

/**
 * Config-as-function: returns the i18next-parser options for a file/namespace.
 * Literal-only namespaces use keepRemoved: false (removed English keys are
 * pruned); dynamic-key namespaces keep removed keys so allowlist validation,
 * not the extractor, owns pruning.
 */
export function configForFile(file) {
  const namespace = namespaceForFile(file);
  const isLiteralOnly = LITERAL_ONLY_NAMESPACES.includes(namespace);
  return {
    ...baseConfig,
    keepRemoved: isLiteralOnly ? false : DYNAMIC_KEY_NAMESPACES.includes(namespace),
  };
}

export default function i18nextParserConfig(file) {
  return configForFile(file);
}

/**
 * Translate the config-as-function semantics into the single config object the
 * i18next-parser CLI consumes: keepRemoved accepts RegExp patterns matched
 * against "<namespace>:<key path>". Dynamic namespaces are kept; the rest are
 * pruned (keepRemoved: false).
 */
export function parserConfigForCli() {
  const keptNamespaces = DYNAMIC_KEY_NAMESPACES.filter(
    (namespace) => configForFile(`src/i18n/locales/en/${namespace}.json`).keepRemoved,
  );
  const keepRemoved = keptNamespaces.length
    ? keptNamespaces.map((namespace) => new RegExp(`^${namespace}:`))
    : false;
  return { ...baseConfig, keepRemoved };
}
