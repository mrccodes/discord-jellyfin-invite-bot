#!/usr/bin/env node
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

import { PARSER_INPUT, parserConfigForCli } from "../i18next-parser.config.mjs";

const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const defaultRoot = path.resolve(scriptDir, "../..");
const cliPath = path.resolve(scriptDir, "../node_modules/i18next-parser/bin/cli.js");

function sortValueDeep(value) {
  if (Array.isArray(value)) return value.map((item) => sortValueDeep(item));
  if (value && typeof value === "object") {
    const out = {};
    for (const key of Object.keys(value).sort()) {
      out[key] = sortValueDeep(value[key]);
    }
    return out;
  }
  return value;
}

function normalizeEnglishCatalogs(frontendRoot) {
  const enDir = path.join(frontendRoot, "src", "i18n", "locales", "en");
  if (!fs.existsSync(enDir)) return;
  for (const entry of fs.readdirSync(enDir, { withFileTypes: true })) {
    if (!entry.isFile() || !entry.name.endsWith(".json") || entry.name === "meta.json") continue;
    const filePath = path.join(enDir, entry.name);
    const raw = fs.readFileSync(filePath, "utf8");
    const parsed = JSON.parse(raw);
    const serialized = `${JSON.stringify(sortValueDeep(parsed), null, 2)}\n`;
    if (raw !== serialized) {
      fs.writeFileSync(filePath, serialized, "utf8");
    }
  }
}

function parseRoot(argv) {
  for (let index = 0; index < argv.length; index += 1) {
    const arg = argv[index];
    if (arg === "--root") return path.resolve(argv[index + 1] ?? "");
    if (arg.startsWith("--root=")) return path.resolve(arg.slice("--root=".length));
  }
  return defaultRoot;
}

const root = parseRoot(process.argv.slice(2));
const frontendRoot = path.join(root, "frontend");
const configPath = path.resolve(scriptDir, "../i18next-parser.config.mjs");

// Validate config resolution eagerly so a broken config fails clearly.
const resolvedConfig = parserConfigForCli();
if (
  !Array.isArray(resolvedConfig.locales) ||
  resolvedConfig.locales.length !== 1 ||
  resolvedConfig.locales[0] !== "en"
) {
  process.stderr.write("i18n:extract failed: extractor must only write the en locale\n");
  process.exit(1);
}

const tempConfigPath = path.join(
  os.tmpdir(),
  `usherr-i18next-parser-${process.pid}-${Date.now()}.mjs`,
);
const tempConfigSource = `import { parserConfigForCli } from ${JSON.stringify(pathToFileURL(configPath).href)};\nexport default parserConfigForCli();\n`;
fs.writeFileSync(tempConfigPath, tempConfigSource, "utf8");

try {
  const result = spawnSync(
    process.execPath,
    [cliPath, "-c", tempConfigPath, ...PARSER_INPUT],
    {
      cwd: frontendRoot,
      stdio: "inherit",
    },
  );
  if (result.error) throw result.error;
  if (result.status === 0) {
    normalizeEnglishCatalogs(frontendRoot);
  }
  process.exitCode = result.status ?? 1;
} finally {
  try {
    fs.rmSync(tempConfigPath, { force: true });
  } catch {
    // Temporary config cleanup is best-effort.
  }
}
