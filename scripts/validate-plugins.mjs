#!/usr/bin/env node
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const args = process.argv.slice(2);
if (args.length > 0 && (args.length !== 2 || args[0] !== "--mirror" || !args[1] || args[1].startsWith("--"))) {
  console.error("Usage: npm run validate -- [--mirror <installed-rewind-plugin-directory>]");
  process.exit(2);
}

function run(file, flags = []) {
  const script = fileURLToPath(new URL(file, import.meta.url));
  const result = spawnSync(process.execPath, [script, ...flags], { stdio: "inherit" });
  if (result.error || result.signal || result.status === null) {
    console.error(result.error?.message ?? `Plugin validation interrupted: ${result.signal ?? "no exit status"}`);
    return 1;
  }
  return result.status;
}

const rewind = run("./verify-public-plugin.mjs", args);
process.exitCode = rewind || run("./verify-church-copy-review.mjs");
