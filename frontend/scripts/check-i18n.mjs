#!/usr/bin/env node
import path from "node:path";
import { fileURLToPath } from "node:url";

import {
  acceptReviewHashes,
  analyze,
  appendStepSummary,
  formatMarkdownReport,
  parseCliArgs,
} from "./lib/i18n.mjs";

const defaultRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");

try {
  const args = parseCliArgs(process.argv.slice(2));
  if (args.updateHashes === true || args.baseline === true) {
    throw new Error("Missing locale tag for --update-hashes/--baseline");
  }
  const root = path.resolve(args.root ?? defaultRoot);
  const acceptTag = args.updateHashes ?? args.baseline;
  if (acceptTag) {
    acceptReviewHashes(root, acceptTag);
  }
  const report = analyze(root);
  const markdown = formatMarkdownReport(report);
  appendStepSummary(markdown);
  if (args.json) {
    process.stdout.write(`${JSON.stringify(report, null, 2)}\n`);
  } else {
    process.stdout.write(markdown);
  }
  process.exitCode = report.hardErrors.length > 0 ? 1 : 0;
} catch (error) {
  process.stderr.write(`i18n:check failed: ${error instanceof Error ? error.message : String(error)}\n`);
  process.exitCode = 1;
}
