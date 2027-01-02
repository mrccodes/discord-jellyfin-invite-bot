/// <reference types="vite/client" />
import i18next, { type i18n as I18nInstance, type InitOptions } from "i18next";
import { initReactI18next } from "react-i18next";

export const STORAGE_KEY = "usherr-locale";
export const DEFAULT_LOCALE = "en";
export const FALLBACK_LOCALE = "en";
export const DEFAULT_NS = "common";
export const TITLE_KEY = "common:document.title";
const FALLBACK_TITLE = "usherr — Setup & Web UI";

export type LocaleDirection = "ltr" | "rtl";

export interface LocaleMeta {
  nativeName: string;
  englishName: string;
  dir: LocaleDirection;
}

export interface LocaleMetaInput {
  nativeName?: unknown;
  englishName?: unknown;
  dir?: unknown;
}

export interface SupportedLocale extends LocaleMeta {
  code: string;
}

const LOCALE_PATH_RE = /^\.\/locales\/([^/]+)\/([^/]+)\.json$/;

type ModuleLike = unknown;

function unwrapJsonModule(mod: ModuleLike): unknown {
  if (mod && typeof mod === "object" && "default" in (mod as Record<string, unknown>)) {
    return (mod as Record<string, unknown>).default;
  }
  return mod;
}

function cloneJsonValue<T>(value: T): T {
  if (value === null || typeof value !== "object") return value;
  if (Array.isArray(value)) return value.map((item) => cloneJsonValue(item)) as unknown as T;
  const out: Record<string, unknown> = {};
  for (const [key, item] of Object.entries(value as Record<string, unknown>)) {
    out[key] = cloneJsonValue(item);
  }
  return out as T;
}

/**
 * Empty and whitespace-only translated values must behave like missing keys so
 * i18next falls back to English (`returnEmptyString: false`, D1). i18next only
 * treats the exact empty string as empty, so normalize whitespace-only values
 * to "" while loading resources.
 */
function normalizeResourceValue(value: unknown): unknown {
  if (typeof value === "string") {
    return value.trim() === "" ? "" : value;
  }
  if (Array.isArray(value)) {
    return value.map((item) => normalizeResourceValue(item));
  }
  if (value && typeof value === "object") {
    const out: Record<string, unknown> = {};
    for (const [key, item] of Object.entries(value as Record<string, unknown>)) {
      out[key] = normalizeResourceValue(item);
    }
    return out;
  }
  return value;
}

function normalizeLocaleMeta(code: string, raw: unknown): LocaleMeta {
  const source =
    raw && typeof raw === "object" ? (raw as Record<string, unknown>) : ({} as Record<string, unknown>);
  const nativeName =
    typeof source.nativeName === "string" && source.nativeName.trim()
      ? source.nativeName
      : code;
  const englishName =
    typeof source.englishName === "string" && source.englishName.trim()
      ? source.englishName
      : nativeName;
  const dir: LocaleDirection = source.dir === "rtl" ? "rtl" : "ltr";
  return { nativeName, englishName, dir };
}

function baseLanguage(tag: string): string {
  return tag.split(/[-_]/)[0].toLowerCase();
}

export type SupportedLocaleInput = string | { code: string };

function normalizeSupportedList(supportedLocales: readonly SupportedLocaleInput[]): string[] {
  const out: string[] = [];
  if (!Array.isArray(supportedLocales)) return out;
  for (const item of supportedLocales) {
    const code = typeof item === "string" ? item : item && typeof item.code === "string" ? item.code : "";
    if (code) out.push(code);
  }
  return out;
}

function matchLocaleTag(tag: string, supportedLocales: readonly string[]): string | null {
  const trimmed = typeof tag === "string" ? tag.trim() : "";
  if (!trimmed) return null;
  const lowered = trimmed.toLowerCase();
  for (const candidate of supportedLocales) {
    if (typeof candidate === "string" && candidate.toLowerCase() === lowered) {
      return candidate;
    }
  }
  const base = baseLanguage(trimmed);
  if (!base) return null;
  const sameBase = supportedLocales.filter(
    (candidate) => typeof candidate === "string" && baseLanguage(candidate) === base,
  );
  if (sameBase.length === 1) return sameBase[0];
  return null;
}

/**
 * Resolve an ordered list of preferred BCP 47 tags against the supported
 * locales using D9 semantics: exact case-insensitive tag first, then a unique
 * base-language match, never guessing when a base language is ambiguous, and
 * finally English.
 */
export function resolveLocale(
  preferredTags: readonly string[] | string | null | undefined,
  supportedLocales: readonly SupportedLocaleInput[],
): string {
  const supported = normalizeSupportedList(supportedLocales);
  const preferred =
    typeof preferredTags === "string"
      ? [preferredTags]
      : Array.isArray(preferredTags)
        ? preferredTags
        : [];
  for (const tag of preferred) {
    if (typeof tag !== "string") continue;
    const matched = matchLocaleTag(tag, supported);
    if (matched) return matched;
  }
  return DEFAULT_LOCALE;
}

// Production discovery: locale metadata and resources are bundled eagerly so
// initialization is synchronous and the first render is in the resolved locale.
const metaModules = import.meta.glob("./locales/*/meta.json", { eager: true }) as Record<
  string,
  unknown
>;
const resourceModules = import.meta.glob("./locales/*/*.json", { eager: true }) as Record<
  string,
  unknown
>;

const productionLocales = new Map<string, SupportedLocale>();
const productionResources: Record<string, Record<string, unknown>> = {};

for (const [modulePath, mod] of Object.entries(metaModules)) {
  const match = LOCALE_PATH_RE.exec(modulePath);
  if (!match || match[2] !== "meta") continue;
  const code = match[1];
  productionLocales.set(code, {
    code,
    ...normalizeLocaleMeta(code, unwrapJsonModule(mod)),
  });
}

for (const [modulePath, mod] of Object.entries(resourceModules)) {
  const match = LOCALE_PATH_RE.exec(modulePath);
  if (!match || match[2] === "meta") continue;
  const code = match[1];
  const namespace = match[2];
  if (!productionLocales.has(code)) continue;
  if (!productionResources[code]) productionResources[code] = {};
  productionResources[code][namespace] = normalizeResourceValue(unwrapJsonModule(mod)) as Record<
    string,
    unknown
  >;
}

function sortLocaleCodes(codes: Iterable<string>): string[] {
  return [...codes].sort((a, b) => {
    if (a === DEFAULT_LOCALE) return -1;
    if (b === DEFAULT_LOCALE) return 1;
    return a.localeCompare(b);
  });
}

const productionCodes = sortLocaleCodes(productionLocales.keys());

const registry = new Map<string, SupportedLocale>();
function resetRegistryToProduction(): void {
  registry.clear();
  for (const [code, meta] of productionLocales) {
    registry.set(code, { ...meta });
  }
}
resetRegistryToProduction();

function cloneProductionResources(): Record<string, Record<string, unknown>> {
  const out: Record<string, Record<string, unknown>> = {};
  for (const [code, namespaces] of Object.entries(productionResources)) {
    out[code] = {};
    for (const [namespace, resources] of Object.entries(namespaces)) {
      out[code][namespace] = cloneJsonValue(resources);
    }
  }
  return out;
}

function collectNamespaces(resources: Record<string, Record<string, unknown>>): string[] {
  const namespaces = new Set<string>([DEFAULT_NS]);
  for (const perLocale of Object.values(resources)) {
    for (const namespace of Object.keys(perLocale)) namespaces.add(namespace);
  }
  return [...namespaces].sort();
}

function getSupportedCodes(): string[] {
  return sortLocaleCodes(registry.keys());
}

function getBrowserPreferredTags(): string[] {
  if (typeof navigator === "undefined") return [];
  const nav = navigator as Navigator & { languages?: readonly string[] };
  if (Array.isArray(nav.languages) && nav.languages.length > 0) {
    return nav.languages.filter((tag): tag is string => typeof tag === "string");
  }
  return typeof nav.language === "string" && nav.language ? [nav.language] : [];
}

function readStoredLocale(): string | null {
  try {
    if (typeof window === "undefined" || !window.localStorage) return null;
    return window.localStorage.getItem(STORAGE_KEY);
  } catch {
    return null;
  }
}

function writeStoredLocale(code: string): void {
  try {
    if (typeof window === "undefined" || !window.localStorage) return;
    window.localStorage.setItem(STORAGE_KEY, code);
  } catch {
    // Private mode or unavailable storage: persistence is best-effort.
  }
}

function detectInitialLocale(): string {
  const supported = getSupportedCodes();
  const stored = readStoredLocale();
  if (stored) {
    const matched = matchLocaleTag(stored, supported);
    if (matched) return matched;
  }
  return resolveLocale(getBrowserPreferredTags(), supported);
}

const i18n: I18nInstance = i18next;

let activeLocale = DEFAULT_LOCALE;

function translateRaw(
  key: string,
  options: Record<string, unknown> = {},
): string {
  const rawT = i18n.t.bind(i18n) as unknown as (
    translationKey: string,
    translationOptions?: Record<string, unknown>,
  ) => unknown;
  const result = rawT(key, options);
  return typeof result === "string" ? result : String(result ?? "");
}

function applyDocumentLanguage(code: string): void {
  if (typeof document === "undefined" || !document.documentElement) return;
  const meta = registry.get(code) ?? productionLocales.get(code);
  document.documentElement.lang = code;
  document.documentElement.dir = meta?.dir === "rtl" ? "rtl" : "ltr";
  const title = i18n.t("common:document.title", { defaultValue: "" });
  if (typeof title === "string" && title.trim() && title !== TITLE_KEY) {
    document.title = title;
  } else if (!document.title) {
    document.title = FALLBACK_TITLE;
  }
}

function syncSupportedLanguages(): void {
  const codes = getSupportedCodes();
  i18n.options.supportedLngs = [...codes];
  const services = (i18n as unknown as {
    services?: {
      languageUtils?: {
        supportedLngs?: string[];
        resolveHierarchyCache?: Record<string, unknown>;
      };
    };
  }).services;
  const languageUtils = services?.languageUtils;
  if (languageUtils) {
    languageUtils.supportedLngs = [...codes];
    if (languageUtils.resolveHierarchyCache) {
      languageUtils.resolveHierarchyCache = {};
    }
  }
}

// Fixture registration bookkeeping (tests only; production discovery never calls this).
const fixtureNamespaces = new Map<string, Set<string>>();

function initializeI18n(): void {
  const initialResources = cloneProductionResources();
  const initialLocale = detectInitialLocale();

  i18n.use(initReactI18next).init({
    resources: initialResources as unknown as InitOptions["resources"],
    lng: initialLocale,
    fallbackLng: FALLBACK_LOCALE,
    supportedLngs: productionCodes,
    defaultNS: DEFAULT_NS,
    ns: collectNamespaces(initialResources),
    keySeparator: ".",
    nsSeparator: ":",
    returnNull: false,
    returnEmptyString: false,
    interpolation: { escapeValue: false },
    initAsync: false,
    react: { useSuspense: false },
  });

  activeLocale = initialLocale;

  i18n.on("languageChanged", (language: string) => {
    const matched =
      matchLocaleTag(language, getSupportedCodes()) ??
      matchLocaleTag(FALLBACK_LOCALE, getSupportedCodes()) ??
      DEFAULT_LOCALE;
    activeLocale = matched;
    applyDocumentLanguage(matched);
  });

  applyDocumentLanguage(initialLocale);
}

initializeI18n();

export function getActiveLocale(): string {
  return activeLocale;
}

export function getSupportedLocales(): SupportedLocale[] {
  return sortLocaleCodes(registry.keys()).map((code) => {
    const entry = registry.get(code);
    return entry ? { ...entry } : { code, ...normalizeLocaleMeta(code, undefined) };
  });
}

/**
 * Register a test-only locale fixture at runtime. Production discovery never
 * calls this; fixtures are registered per-test and removed by `resetI18n()`.
 */
export function registerFixtureLocale(
  code: string,
  meta: LocaleMetaInput,
  namespaces: Record<string, unknown>,
): void {
  registry.set(code, { code, ...normalizeLocaleMeta(code, meta) });
  if (!fixtureNamespaces.has(code)) fixtureNamespaces.set(code, new Set());
  const recordedNamespaces = fixtureNamespaces.get(code) as Set<string>;
  for (const [namespace, resources] of Object.entries(namespaces ?? {})) {
    const normalized = normalizeResourceValue(resources) as Record<string, unknown>;
    i18n.addResourceBundle(code, namespace, cloneJsonValue(normalized), true, true);
    recordedNamespaces.add(namespace);
  }
  syncSupportedLanguages();
}

export function setActiveLocale(
  code: string,
  options: { persist?: boolean } = {},
): string {
  const supported = getSupportedCodes();
  const matched = matchLocaleTag(code, supported) ?? DEFAULT_LOCALE;
  if (options.persist !== false) {
    writeStoredLocale(matched);
  }
  activeLocale = matched;
  void i18n.changeLanguage(matched);
  applyDocumentLanguage(matched);
  return matched;
}

/**
 * Restore the production locale registry/resources, remove any test fixtures
 * and reset the active locale to English without touching localStorage.
 */
export function resetI18n(): void {
  for (const [code, namespaces] of fixtureNamespaces) {
    for (const namespace of namespaces) {
      i18n.removeResourceBundle(code, namespace);
      const productionBundle = productionResources[code]?.[namespace];
      if (productionBundle !== undefined) {
        i18n.addResourceBundle(
          code,
          namespace,
          cloneJsonValue(normalizeResourceValue(productionBundle)),
          true,
          true,
        );
      }
    }
  }
  fixtureNamespaces.clear();
  resetRegistryToProduction();
  syncSupportedLanguages();
  activeLocale = DEFAULT_LOCALE;
  void i18n.changeLanguage(DEFAULT_LOCALE);
  applyDocumentLanguage(DEFAULT_LOCALE);
}

export { i18n, translateRaw };
export default i18n;
