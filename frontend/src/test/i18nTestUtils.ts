import arFixture from "./fixtures/i18n/ar.json";
import deDEFixture from "./fixtures/i18n/de-DE.json";
import enFixture from "./fixtures/i18n/en.json";
import resolveMatrix from "./fixtures/i18n/resolve-matrix.json";
import { registerFixtureLocale } from "../i18n";

export interface FixtureFile {
  meta: {
    nativeName: string;
    englishName: string;
    dir: string;
  };
  namespaces: Record<string, unknown>;
}

export interface ResolveMatrixCase {
  name: string;
  preferred: string[];
  supported: string[];
  expected: string;
}

const en = enFixture as unknown as FixtureFile;
const deDE = deDEFixture as unknown as FixtureFile;
const ar = arFixture as unknown as FixtureFile;

export const resolveMatrixCases = (resolveMatrix as unknown as { cases: ResolveMatrixCase[] })
  .cases;

/**
 * Register the test-only English baseline fixture so fallback tests have an
 * English source string to fall back to (production en catalogs are empty in
 * Phase 0A and grow in Phase 1).
 */
export function registerEnglishFixture(): void {
  registerFixtureLocale("en", en.meta, en.namespaces);
}

export function registerGermanFixture(): void {
  registerFixtureLocale("de-DE", deDE.meta, deDE.namespaces);
}

export function registerArabicFixture(): void {
  registerFixtureLocale("ar", ar.meta, ar.namespaces);
}

export {
  getActiveLocale,
  getSupportedLocales,
  i18n,
  registerFixtureLocale,
  resetI18n,
  resolveLocale,
  setActiveLocale,
} from "../i18n";
