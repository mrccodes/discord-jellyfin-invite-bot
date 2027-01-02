import { spawnSync } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { afterEach, describe, expect, it } from "vitest";

const frontendDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const repoRoot = path.resolve(frontendDir, "..");
const checkScript = path.join(frontendDir, "scripts", "check-i18n.mjs");
const reportScript = path.join(frontendDir, "scripts", "i18n-report.mjs");
const extractScript = path.join(frontendDir, "scripts", "extract-i18n.mjs");
const parserConfigPath = path.join(frontendDir, "i18next-parser.config.mjs");

const tempRoots: string[] = [];

afterEach(() => {
  for (const root of tempRoots.splice(0)) {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

function sortDeep(value: unknown): unknown {
  if (Array.isArray(value)) return value.map((item) => sortDeep(item));
  if (value && typeof value === "object") {
    const out: Record<string, unknown> = {};
    for (const key of Object.keys(value as Record<string, unknown>).sort()) {
      out[key] = sortDeep((value as Record<string, unknown>)[key]);
    }
    return out;
  }
  return value;
}

function serializeJson(value: unknown): string {
  return `${JSON.stringify(sortDeep(value), null, 2)}\n`;
}

function sha256(value: string): string {
  return crypto.createHash("sha256").update(value, "utf8").digest("hex");
}

interface Workspace {
  root: string;
  write: (rel: string, content: string) => void;
  writeJson: (rel: string, value: unknown, options?: { raw?: boolean }) => void;
  remove: (rel: string) => void;
  read: (rel: string) => string;
  readJson: (rel: string) => unknown;
}

function createWorkspace({ backend = false }: { backend?: boolean } = {}): Workspace {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "usherr-i18n-"));
  tempRoots.push(root);

  const write = (rel: string, content: string) => {
    const full = path.join(root, rel);
    fs.mkdirSync(path.dirname(full), { recursive: true });
    fs.writeFileSync(full, content, "utf8");
  };
  const writeJson = (rel: string, value: unknown, options: { raw?: boolean } = {}) => {
    write(rel, options.raw ? JSON.stringify(value) : serializeJson(value));
  };
  const remove = (rel: string) => {
    fs.rmSync(path.join(root, rel), { recursive: true, force: true });
  };
  const read = (rel: string) => fs.readFileSync(path.join(root, rel), "utf8");
  const readJson = (rel: string) => JSON.parse(read(rel)) as unknown;

  writeJson("frontend/src/i18n/locales/en/meta.json", {
    nativeName: "English",
    englishName: "English",
    dir: "ltr",
  });
  for (const ns of [
    "common",
    "setup",
    "settings",
    "dashboard",
    "advanced",
    "users",
    "webhooks",
    "docs",
  ]) {
    writeJson(`frontend/src/i18n/locales/en/${ns}.json`, {});
  }
  writeJson("frontend/src/i18n/review-state.json", { version: 1, locales: {} });
  write("src/usherr/webui/docs/getting-started.md", "# Getting Started\n");

  if (backend) {
    for (const ns of ["commands", "cogs", "bot", "api", "cli"]) {
      writeJson(`src/usherr/locales/en/${ns}.json`, {});
    }
    writeJson("src/usherr/locales/discord_locales.json", {});
    writeJson("src/usherr/locales/review-state.json", { version: 1, locales: {} });
  }

  return { root, write, writeJson, remove, read, readJson };
}

function writeFrontendLocale(
  ws: Workspace,
  tag: string,
  namespaces: Record<string, unknown>,
  meta: Record<string, unknown> = { nativeName: tag, englishName: tag, dir: "ltr" },
) {
  ws.writeJson(`frontend/src/i18n/locales/${tag}/meta.json`, meta);
  for (const [ns, data] of Object.entries(namespaces)) {
    ws.writeJson(`frontend/src/i18n/locales/${tag}/${ns}.json`, data);
  }
}

function writeBackendLocale(ws: Workspace, tag: string, namespaces: Record<string, unknown>) {
  for (const [ns, data] of Object.entries(namespaces)) {
    ws.writeJson(`src/usherr/locales/${tag}/${ns}.json`, data);
  }
}

const baseEnv = { ...process.env };
for (const key of Object.keys(baseEnv)) {
  if (key.startsWith("GITHUB_")) delete baseEnv[key];
}

function runScript(
  scriptPath: string,
  args: string[],
  options: { env?: Record<string, string> } = {},
) {
  const result = spawnSync(process.execPath, [scriptPath, ...args], {
    cwd: frontendDir,
    encoding: "utf8",
    env: { ...baseEnv, ...(options.env ?? {}) },
  });
  return {
    status: result.status ?? 1,
    stdout: result.stdout ?? "",
    stderr: result.stderr ?? "",
  };
}

function check(root: string, extra: string[] = [], env: Record<string, string> = {}) {
  return runScript(checkScript, ["--root", root, ...extra], { env });
}

function report(root: string, extra: string[] = [], env: Record<string, string> = {}) {
  return runScript(reportScript, ["--root", root, ...extra], { env });
}

function checkJson(root: string, extra: string[] = [], env: Record<string, string> = {}) {
  const result = check(root, [...extra, "--json"], env);
  let parsed: any = null;
  try {
    parsed = JSON.parse(result.stdout);
  } catch {
    parsed = null;
  }
  return { result, report: parsed };
}

function expectHardError(root: string, code: string) {
  const { result, report: parsed } = checkJson(root);
  expect(result.status).not.toBe(0);
  expect(parsed).not.toBeNull();
  expect(parsed.hardErrors.map((error: { code: string }) => error.code)).toContain(code);
  return parsed;
}

function listFiles(root: string): string[] {
  const out: string[] = [];
  const walk = (dir: string) => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) walk(full);
      else out.push(path.relative(root, full).split(path.sep).join("/"));
    }
  };
  walk(root);
  return out.sort();
}

describe("check-i18n baseline", () => {
  it("passes on an English-only tree with frontend and backend catalogs", () => {
    const ws = createWorkspace({ backend: true });
    const result = check(ws.root);
    expect(result.status).toBe(0);
    expect(result.stdout).toContain("## Translation status");
    expect(result.stdout).toContain("No hard errors.");
    expect(result.stdout).toContain("No warnings.");

    const { result: jsonResult, report: parsed } = checkJson(ws.root);
    expect(jsonResult.status).toBe(0);
    expect(parsed.backendCatalogsEnabled).toBe(true);
    expect(parsed.hardErrors).toEqual([]);
    expect(parsed.warnings).toEqual([]);
    expect(parsed.languages.map((language: { tag: string }) => language.tag)).toEqual(["en"]);

    const reportResult = report(ws.root);
    expect(reportResult.status).toBe(0);
    expect(reportResult.stdout).toContain("## Translation status");
  });

  it("ignores test-only fixture trees under frontend/src/test/** and tolerates missing backend catalogs", () => {
    const ws = createWorkspace();
    ws.write("frontend/src/test/fixtures/i18n/de-DE.json", "{ not valid json");
    ws.write("frontend/src/test/fixtures/i18n/test/mock.json", "{ also not valid");
    const result = check(ws.root);
    expect(result.status).toBe(0);
  });

  it("accepts a uniform CRLF JSON checkout and rejects mixed line endings", () => {
    const ws = createWorkspace({ backend: true });
    ws.writeJson("frontend/src/i18n/locales/en/common.json", { greeting: "Hello" });
    const convertToCrlf = (dir: string) => {
      for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
        const full = path.join(dir, entry.name);
        if (entry.isDirectory()) {
          convertToCrlf(full);
        } else if (entry.name.endsWith(".json")) {
          const lf = fs.readFileSync(full, "utf8").replace(/\r\n/g, "\n");
          fs.writeFileSync(full, lf.replace(/\n/g, "\r\n"), "utf8");
        }
      }
    };
    convertToCrlf(ws.root);

    const result = check(ws.root);
    expect(result.status).toBe(0);
    expect(result.stdout).toContain("No hard errors.");

    const commonPath = path.join(ws.root, "frontend/src/i18n/locales/en/common.json");
    fs.writeFileSync(commonPath, '{\r\n  "greeting": "Hello"\n}\r\n', "utf8");
    const { result: mixedResult, report: parsed } = checkJson(ws.root);
    expect(mixedResult.status).not.toBe(0);
    expect(parsed.hardErrors.map((error: { code: string }) => error.code)).toContain(
      "json-house-style",
    );
  });

  it("allows empty nested objects in partial contributor catalogs", () => {
    const ws = createWorkspace();
    ws.writeJson("frontend/src/i18n/locales/en/common.json", { greeting: "Hello" });
    writeFrontendLocale(ws, "de-DE", { common: { fields: {} } });
    const { result, report: parsed } = checkJson(ws.root);
    expect(result.status).toBe(0);
    expect(parsed.hardErrors).toEqual([]);
  });

  it("accepts literal keys that exist in English and ignores dynamic calls", () => {
    const ws = createWorkspace();
    ws.writeJson("frontend/src/i18n/locales/en/common.json", { known: "Known" });
    ws.write(
      "frontend/src/example.tsx",
      [
        "export function example(t: (key: string, opts?: Record<string, unknown>) => string, dynamicKey: string) {",
        '  return `${t("known")} ${t(dynamicKey)} ${t(`dyn${dynamicKey}`)}`;',
        "}",
      ].join("\n"),
    );
    const result = check(ws.root);
    expect(result.status).toBe(0);
  });
});

describe("check-i18n hard errors", () => {
  it("fails on invalid JSON and unsorted/house-style JSON", () => {
    const ws = createWorkspace();
    writeFrontendLocale(ws, "de-DE", {});
    ws.write("frontend/src/i18n/locales/de-DE/common.json", "{ not json");
    let parsed = expectHardError(ws.root, "invalid-json");
    expect(parsed.hardErrors.length).toBeGreaterThan(0);

    const ws2 = createWorkspace();
    ws2.write(
      "frontend/src/i18n/locales/en/common.json",
      '{"b":"B","a":"A"}\n',
    );
    parsed = expectHardError(ws2.root, "json-house-style");

    const ws3 = createWorkspace({ backend: true });
    ws3.write("src/usherr/locales/review-state.json", '{"version":1,"locales":{}}\n');
    expectHardError(ws3.root, "json-house-style");
    void parsed;
  });

  it("rejects literal dotted JSON keys in catalogs", () => {
    const ws = createWorkspace();
    ws.writeJson("frontend/src/i18n/locales/en/common.json", {
      "discord.token": "translated identifier",
    });
    expectHardError(ws.root, "dotted-json-key");
  });

  it("rejects placeholder mismatch and malformed placeholder braces", () => {
    const ws = createWorkspace();
    ws.writeJson("frontend/src/i18n/locales/en/common.json", {
      greeting: "Hello {{name}}",
      other: "Hi {{value}}",
    });
    writeFrontendLocale(ws, "de-DE", {
      common: { greeting: "Hallo {{naem}}", other: "Hallo {{value" },
    });
    const { result, report: parsed } = checkJson(ws.root);
    expect(result.status).not.toBe(0);
    const codes = parsed.hardErrors.map((error: { code: string }) => error.code);
    expect(codes).toContain("placeholder-mismatch");
    expect(codes).toContain("malformed-placeholder");
  });

  it("rejects plural suffixes that are not valid CLDR categories for the locale", () => {
    const ws = createWorkspace();
    ws.writeJson("frontend/src/i18n/locales/en/common.json", {
      items_one: "{{count}} item",
      items_other: "{{count}} items",
    });
    writeFrontendLocale(ws, "de-DE", {
      common: { items_one: "{{count}} Eintrag", items_few: "{{count}} wenige" },
    });
    expectHardError(ws.root, "invalid-plural-category");
  });

  it("rejects literal t() keys missing from English catalogs", () => {
    const ws = createWorkspace();
    ws.write(
      "frontend/src/example.tsx",
      'export const value = (t: (key: string) => string) => t("missing.key");\n',
    );
    expectHardError(ws.root, "literal-key-missing");
  });

  it("rejects literal translate()/locale_str() keys missing from English backend catalogs", () => {
    const ws = createWorkspace({ backend: true });
    ws.write(
      "src/usherr/services/example.py",
      'def run():\n    return translate("bot.missing.key")\n',
    );
    ws.write(
      "src/usherr/cogs/admin.py",
      'from discord import app_commands\n\nKEY = app_commands.locale_str("commands.kick.description")\n',
    );
    const { result, report: parsed } = checkJson(ws.root);
    expect(result.status).not.toBe(0);
    const missing = parsed.hardErrors.filter(
      (error: { code: string }) => error.code === "literal-key-missing",
    );
    expect(missing.length).toBeGreaterThanOrEqual(2);
    expect(
      missing.some((error: { key?: string }) => error.key === "bot.missing.key"),
    ).toBe(true);
    expect(
      missing.some((error: { key?: string }) => error.key === "commands.kick.description"),
    ).toBe(true);
  });

  it("rejects English settings label/help drift between frontend and backend", () => {
    const ws = createWorkspace({ backend: true });
    ws.write(
      "src/usherr/settings_store.py",
      'SETTING_KEYS: dict[str, tuple[str, object, str]] = {\n    "discord.token": ("secret", "", "discord"),\n}\n',
    );
    ws.writeJson("frontend/src/i18n/locales/en/settings.json", {
      fields: {
        discord: { token: { label: "Discord Bot Token", help: "Bot token from the portal." } },
      },
    });
    ws.writeJson("src/usherr/locales/en/api.json", {
      settings: {
        discord: { token: { label: "Discord Token", help: "Bot token from the portal." } },
      },
    });
    const { result, report: parsed } = checkJson(ws.root);
    expect(result.status).not.toBe(0);
    expect(parsed.hardErrors.map((error: { code: string }) => error.code)).toContain(
      "setting-english-parity",
    );
  });

  it("rejects English setup-check label/detail drift between frontend and backend", () => {
    const ws = createWorkspace({ backend: true });
    ws.writeJson("frontend/src/i18n/locales/en/setup.json", {
      checks: {
        configuration: { label: "Configuration", detail: "Frontend detail" },
        encryption: { label: "Encryption", detail: "Encryption is enabled." },
      },
    });
    ws.writeJson("src/usherr/locales/en/api.json", {
      setup: {
        checks: {
          configuration: { label: "Configuration", detail: "Backend detail" },
          encryption: { label: "Encryption", detail: "Encryption is enabled." },
        },
      },
    });
    const { result, report: parsed } = checkJson(ws.root);
    expect(result.status).not.toBe(0);
    expect(parsed.hardErrors.map((error: { code: string }) => error.code)).toContain(
      "setup-english-parity",
    );
  });

  it("rejects invalid and fixture-looking locale folder names", () => {
    const ws = createWorkspace();
    writeFrontendLocale(ws, "not-a-tag", { common: {} });
    writeFrontendLocale(ws, "test", { common: {} });
    const { result, report: parsed } = checkJson(ws.root);
    expect(result.status).not.toBe(0);
    const codes = parsed.hardErrors.map((error: { code: string }) => error.code);
    expect(codes).toContain("invalid-locale-folder");
    expect(codes).toContain("fixture-locale-folder");
  });

  it("rejects invalid locale meta.json", () => {
    const ws = createWorkspace();
    writeFrontendLocale(ws, "de-DE", {}, { nativeName: "", englishName: "German", dir: "up" });
    expectHardError(ws.root, "invalid-locale-meta");
  });

  it("rejects docs suffix mismatches, .en.md files, and duplicate (base, lang) pairs", () => {
    const ws = createWorkspace();
    ws.write("src/usherr/webui/docs/getting-started.de-DE.md", "# Erste Schritte\n");
    let parsed = expectHardError(ws.root, "docs-suffix-mismatch");
    expect(parsed.hardErrors.map((error: { code: string }) => error.code)).toContain(
      "docs-suffix-mismatch",
    );

    const ws2 = createWorkspace();
    ws2.write("src/usherr/webui/docs/getting-started.en.md", "# Getting Started\n");
    parsed = expectHardError(ws2.root, "docs-english-suffix");
    const codes = parsed.hardErrors.map((error: { code: string }) => error.code);
    expect(codes).toContain("docs-english-suffix");
    expect(codes).toContain("docs-duplicate");
  });

  it("rejects Discord command values over 100 characters, multiline, or untrimmed", () => {
    const ws = createWorkspace({ backend: true });
    ws.writeJson("src/usherr/locales/en/commands.json", {
      kick: { description: "x".repeat(101) },
      suspend: { description: "line one\nline two" },
      unsuspend: { description: " padded " },
    });
    const { result, report: parsed } = checkJson(ws.root);
    expect(result.status).not.toBe(0);
    const constraintErrors = parsed.hardErrors.filter(
      (error: { code: string }) => error.code === "discord-command-constraint",
    );
    expect(constraintErrors.length).toBeGreaterThanOrEqual(3);
  });

  it("rejects invalid, duplicate, unshipped, and missing Discord locale mappings", () => {
    const ws = createWorkspace({ backend: true });
    writeBackendLocale(ws, "de-DE", { commands: {} });
    ws.writeJson("src/usherr/locales/discord_locales.json", {});
    let parsed = expectHardError(ws.root, "discord-mapping");
    expect(
      parsed.hardErrors.some(
        (error: { message: string }) => error.message.includes('missing Discord locale mapping for shipped locale "de-DE"'),
      ),
    ).toBe(true);

    ws.writeJson("src/usherr/locales/discord_locales.json", {
      "de-DE": "not-a-locale",
    });
    parsed = expectHardError(ws.root, "discord-mapping");
    expect(
      parsed.hardErrors.some((error: { message: string }) => error.message.includes("not a valid Discord locale code")),
    ).toBe(true);

    ws.writeJson("src/usherr/locales/discord_locales.json", {
      "de-DE": "de",
      "fr-FR": "de",
    });
    parsed = expectHardError(ws.root, "discord-mapping");
    const messages = parsed.hardErrors.map((error: { message: string }) => error.message);
    expect(messages.some((message: string) => message.includes('not a shipped backend locale tag'))).toBe(true);
    expect(messages.some((message: string) => message.includes("mapped more than once"))).toBe(true);
  });

  it("rejects invalid review-state sidecar shape/version", () => {
    const ws = createWorkspace();
    ws.writeJson("frontend/src/i18n/review-state.json", { version: 2, locales: {} });
    expectHardError(ws.root, "invalid-review-state");
  });

  it("rejects unknown settings.fields keys and unknown setup checks", () => {
    const ws = createWorkspace({ backend: true });
    ws.write(
      "src/usherr/settings_store.py",
      'SETTING_KEYS: dict[str, tuple[str, object, str]] = {\n    "discord.token": ("secret", "", "discord"),\n}\n',
    );
    ws.writeJson("frontend/src/i18n/locales/en/settings.json", {
      fields: {
        discord: { token: { label: "Discord Bot Token", help: "Help" }, token_extra: { label: "X" } },
      },
    });
    ws.writeJson("src/usherr/locales/en/api.json", {
      settings: {
        discord: { token: { label: "Discord Bot Token", help: "Help" } },
      },
      setup: {
        checks: {
          configuration: { label: "Configuration", detail: "Detail" },
          encryption: { label: "Encryption", detail: "Detail" },
          unknown_check: { label: "Unknown", detail: "Detail" },
        },
      },
    });
    ws.writeJson("frontend/src/i18n/locales/en/setup.json", {
      checks: {
        configuration: { label: "Configuration", detail: "Detail" },
        encryption: { label: "Encryption", detail: "Detail" },
      },
    });
    const { result, report: parsed } = checkJson(ws.root);
    expect(result.status).not.toBe(0);
    const codes = parsed.hardErrors.map((error: { code: string }) => error.code);
    expect(codes).toContain("unknown-setting-field");
    expect(codes).toContain("unknown-setup-check");
  });
});

describe("check-i18n warnings and reports", () => {
  it("reports missing, empty, obsolete, plural, docs, hash and unused-key warnings without failing", () => {
    const ws = createWorkspace({ backend: true });
    ws.writeJson("frontend/src/i18n/locales/en/common.json", {
      greeting: "Hello {{name}}",
      emptyKey: "Source",
      items_one: "{{count}} item",
      items_other: "{{count}} items",
      unusedKey: "Unused",
    });
    writeFrontendLocale(ws, "de-DE", {
      common: {
        greeting: "Hallo {{name}}",
        emptyKey: "   ",
        oldKey: "Alt",
        items_one: "{{count}} Eintrag",
      },
    });

    const { result, report: parsed } = checkJson(ws.root);
    expect(result.status).toBe(0);
    expect(parsed.hardErrors).toEqual([]);
    const codes = new Set(parsed.warnings.map((warning: { code: string }) => warning.code));
    for (const expected of [
      "missing-key",
      "empty-value",
      "obsolete-key",
      "needs-review",
      "missing-plural-category",
      "missing-docs",
      "missing-translations-doc",
      "one-tree-only",
      "unused-english-key",
    ]) {
      expect(codes).toContain(expected);
    }
    const de = parsed.languages.find((language: { tag: string }) => language.tag === "de-DE");
    expect(de.frontend.completion).toBeLessThan(100);
    expect(de.frontend.missing).toBeGreaterThan(0);
    expect(de.frontend.empty).toBe(1);
    expect(de.frontend.obsolete).toBe(1);
    expect(de.frontend.needsReview).toBe(2);
    const unreviewed = parsed.warnings.filter(
      (warning: { code: string; reason?: string }) =>
        warning.code === "needs-review" && warning.reason === "unreviewed",
    );
    expect(unreviewed.length).toBeGreaterThan(0);
  });

  it("reports changed English source strings and stale review-state entries", () => {
    const ws = createWorkspace();
    ws.writeJson("frontend/src/i18n/locales/en/common.json", { greeting: "Hello" });
    writeFrontendLocale(ws, "de-DE", { common: { greeting: "Hallo" } });
    ws.writeJson("frontend/src/i18n/review-state.json", {
      version: 1,
      locales: {
        "de-DE": {
          "common:greeting": sha256("Old English"),
          "common:gone": sha256("Gone"),
        },
      },
    });
    const { result, report: parsed } = checkJson(ws.root);
    expect(result.status).toBe(0);
    const changed = parsed.warnings.find(
      (warning: { code: string; reason?: string; keyId?: string }) =>
        warning.code === "needs-review" &&
        warning.reason === "changed" &&
        warning.keyId === "common:greeting",
    );
    expect(changed).toBeDefined();
    const stale = parsed.warnings.find(
      (warning: { code: string; keyId?: string }) =>
        warning.code === "stale-review-entry" && warning.keyId === "common:gone",
    );
    expect(stale).toBeDefined();
    const de = parsed.languages.find((language: { tag: string }) => language.tag === "de-DE");
    expect(de.frontend.needsReview).toBe(1);
  });

  it("writes Markdown to stdout, JSON with --json, and appends to GITHUB_STEP_SUMMARY", () => {
    const ws = createWorkspace();
    ws.writeJson("frontend/src/i18n/locales/en/common.json", { greeting: "Hello", missingKey: "Missing" });
    writeFrontendLocale(ws, "de-DE", { common: { greeting: "Hallo" } });
    const before = listFiles(ws.root);
    const summaryPath = path.join(os.tmpdir(), `usherr-summary-${Date.now()}-${Math.random()}.md`);

    const mdResult = report(ws.root, [], { GITHUB_STEP_SUMMARY: summaryPath });
    expect(mdResult.status).toBe(0);
    expect(mdResult.stdout).toContain("| de-DE |");
    expect(mdResult.stdout).toContain("| frontend | common |");
    expect(mdResult.stdout).toContain("missing-key");
    expect(fs.readFileSync(summaryPath, "utf8")).toContain("## Translation status");
    expect(fs.readFileSync(summaryPath, "utf8")).toContain("de-DE");

    const jsonResult = report(ws.root, ["--json"], { GITHUB_STEP_SUMMARY: summaryPath });
    expect(jsonResult.status).toBe(0);
    const parsed = JSON.parse(jsonResult.stdout);
    expect(parsed.summary.languages).toBe(2);
    expect(Array.isArray(parsed.warnings)).toBe(true);
    expect(fs.readFileSync(summaryPath, "utf8").split("## Translation status").length - 1).toBe(2);

    expect(listFiles(ws.root)).toEqual(before);
    fs.rmSync(summaryPath, { force: true });
  });

  it("does not write a step summary when GITHUB_STEP_SUMMARY is unset", () => {
    const ws = createWorkspace();
    const before = listFiles(ws.root);
    const reportResult = report(ws.root);
    expect(reportResult.status).toBe(0);
    expect(listFiles(ws.root)).toEqual(before);
  });

  it("report exits 0 even when hard errors exist, while check exits non-zero", () => {
    const ws = createWorkspace();
    ws.write("frontend/src/i18n/locales/en/common.json", "{ broken");
    const reportResult = report(ws.root);
    expect(reportResult.status).toBe(0);
    expect(reportResult.stdout).toContain("invalid-json");
    const reportJson = report(ws.root, ["--json"]);
    expect(reportJson.status).toBe(0);
    expect(JSON.parse(reportJson.stdout).hardErrors.length).toBeGreaterThan(0);

    const checkResult = check(ws.root);
    expect(checkResult.status).not.toBe(0);
  });
});

describe("review-state hash acceptance", () => {
  it("--update-hashes writes only the selected tag in both sidecars, preserves other tags, and clears needs-review", () => {
    const ws = createWorkspace({ backend: true });
    ws.writeJson("frontend/src/i18n/locales/en/common.json", { greeting: "Hello" });
    writeFrontendLocale(ws, "de-DE", { common: { greeting: "Hallo" } });
    ws.writeJson("src/usherr/locales/en/bot.json", { invite: { dmGreeting: "Welcome" } });
    writeBackendLocale(ws, "de-DE", { bot: { invite: { dmGreeting: "Willkommen" } } });
    ws.writeJson("src/usherr/locales/discord_locales.json", { "de-DE": "de" });
    const otherHash = sha256("other");
    ws.writeJson("frontend/src/i18n/review-state.json", {
      version: 1,
      locales: { "fr-FR": { "common:keep": otherHash } },
    });
    ws.writeJson("src/usherr/locales/review-state.json", {
      version: 1,
      locales: { "fr-FR": { "bot.keep": otherHash } },
    });

    const catalogPaths = [
      "frontend/src/i18n/locales/en/common.json",
      "frontend/src/i18n/locales/de-DE/common.json",
      "src/usherr/locales/en/bot.json",
      "src/usherr/locales/de-DE/bot.json",
    ];
    const beforeCatalogs = Object.fromEntries(catalogPaths.map((rel) => [rel, ws.read(rel)]));

    const { result, report: parsed } = checkJson(ws.root, ["--update-hashes", "de-DE"]);
    expect(result.status).toBe(0);
    expect(parsed.hardErrors).toEqual([]);
    expect(
      parsed.warnings.some(
        (warning: { code: string; locale?: string; reason?: string }) =>
          warning.code === "needs-review" && warning.locale === "de-DE",
      ),
    ).toBe(false);

    const frontendReviewRaw = ws.read("frontend/src/i18n/review-state.json");
    const frontendReview = JSON.parse(frontendReviewRaw);
    expect(frontendReview.locales["de-DE"]).toEqual({
      "common:greeting": sha256("Hello"),
    });
    expect(frontendReview.locales["fr-FR"]).toEqual({ "common:keep": otherHash });
    expect(frontendReviewRaw).toBe(serializeJson(frontendReview));

    const backendReviewRaw = ws.read("src/usherr/locales/review-state.json");
    const backendReview = JSON.parse(backendReviewRaw);
    expect(backendReview.locales["de-DE"]).toEqual({
      "bot.invite.dmGreeting": sha256("Welcome"),
    });
    expect(backendReview.locales["fr-FR"]).toEqual({ "bot.keep": otherHash });
    expect(backendReviewRaw).toBe(serializeJson(backendReview));

    for (const rel of catalogPaths) {
      expect(ws.read(rel)).toBe(beforeCatalogs[rel]);
    }
  });

  it("hashes the decoded English string regardless of JSON unicode escaping", () => {
    const ws = createWorkspace();
    ws.write(
      "frontend/src/i18n/locales/en/common.json",
      '{\n  "greeting": "Gr\\u00fc\\u00dfe"\n}\n',
    );
    writeFrontendLocale(ws, "de-DE", { common: { greeting: "Grüße" } });
    const result = check(ws.root, ["--baseline", "de-DE", "--json"]);
    expect(result.status).toBe(0);
    const review = JSON.parse(ws.read("frontend/src/i18n/review-state.json"));
    expect(review.locales["de-DE"]["common:greeting"]).toBe(sha256("Grüße"));
  });

  it("--baseline adopts existing translations for one tag only and errors on unknown tags", () => {
    const ws = createWorkspace();
    ws.writeJson("frontend/src/i18n/locales/en/common.json", { greeting: "Hello" });
    writeFrontendLocale(ws, "de-DE", { common: { greeting: "Hallo" } });
    const beforeCatalog = ws.read("frontend/src/i18n/locales/de-DE/common.json");

    const baseline = check(ws.root, ["--baseline", "de-DE"]);
    expect(baseline.status).toBe(0);
    const review = JSON.parse(ws.read("frontend/src/i18n/review-state.json"));
    expect(review.locales["de-DE"]).toEqual({ "common:greeting": sha256("Hello") });
    expect(ws.read("frontend/src/i18n/locales/de-DE/common.json")).toBe(beforeCatalog);

    const unknown = check(ws.root, ["--update-hashes", "xx-XX"]);
    expect(unknown.status).not.toBe(0);
    expect(unknown.stderr).toContain("xx-XX");
  });
});

describe("i18next-parser extractor config and behavior", () => {
  it("scopes keepRemoved: false to literal-only namespaces and only targets English", async () => {
    const configModule = await import(pathToFileURL(parserConfigPath).href);
    const configFn = configModule.default;
    const literalOnly = configModule.LITERAL_ONLY_NAMESPACES as string[];
    for (const namespace of literalOnly) {
      const options = configFn(`src/i18n/locales/en/${namespace}.json`);
      expect(options.keepRemoved).toBe(false);
      expect(options.locales).toEqual(["en"]);
      expect(options.output).toBe("src/i18n/locales/en/$NAMESPACE.json");
      expect(options.createOldCatalogs).toBe(false);
    }
    for (const namespace of ["settings", "setup"]) {
      expect(configFn(`src/i18n/locales/en/${namespace}.json`).keepRemoved).toBe(true);
      expect(configFn(`src\\i18n\\locales\\en\\${namespace}.json`).keepRemoved).toBe(true);
    }
    const cliConfig = configModule.parserConfigForCli();
    expect(Array.isArray(cliConfig.keepRemoved)).toBe(true);
    expect(cliConfig.keepRemoved.some((pattern: RegExp) => pattern.test("settings:fields.discord.token.label"))).toBe(true);
    expect(cliConfig.keepRemoved.some((pattern: RegExp) => pattern.test("setup:fields.discord.token.placeholder"))).toBe(true);
    expect(cliConfig.keepRemoved.some((pattern: RegExp) => pattern.test("common:nav.dashboard"))).toBe(false);
  });

  it("prunes removed literal-only English keys while preserving dynamic settings/setup keys", () => {
    const ws = createWorkspace();
    ws.writeJson("frontend/src/i18n/locales/en/common.json", {
      greeting: "Hello",
      stale: "Old",
    });
    ws.writeJson("frontend/src/i18n/locales/en/settings.json", {
      fields: { discord: { token: { label: "Bot token" } } },
    });
    ws.writeJson("frontend/src/i18n/locales/en/setup.json", {
      fields: { discord: { token: { placeholder: "Token" } } },
    });
    ws.write(
      "frontend/src/example.tsx",
      [
        "export function example(t: (key: string, options?: Record<string, unknown>) => string) {",
        '  return t("greeting", { defaultValue: "Hello" });',
        "}",
      ].join("\n"),
    );

    const result = runScript(extractScript, ["--root", ws.root]);
    expect(result.status).toBe(0);

    const common = JSON.parse(ws.read("frontend/src/i18n/locales/en/common.json"));
    expect(common).toHaveProperty("greeting");
    expect(common).not.toHaveProperty("stale");
    expect(ws.read("frontend/src/i18n/locales/en/common.json")).toBe(serializeJson(common));

    const settings = JSON.parse(ws.read("frontend/src/i18n/locales/en/settings.json"));
    expect(settings.fields.discord.token.label).toBe("Bot token");
    const setup = JSON.parse(ws.read("frontend/src/i18n/locales/en/setup.json"));
    expect(setup.fields.discord.token.placeholder).toBe("Token");

    const enFiles = fs
      .readdirSync(path.join(ws.root, "frontend/src/i18n/locales/en"))
      .sort();
    expect(enFiles.some((name) => name.includes("_old"))).toBe(false);
    const localeDirs = fs
      .readdirSync(path.join(ws.root, "frontend/src/i18n/locales"))
      .sort();
    expect(localeDirs).toEqual(["en"]);
    expect(repoRoot).toBe(path.resolve(frontendDir, ".."));
  }, 20000);
});
