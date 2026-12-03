#!/usr/bin/env node
import { spawnSync } from "node:child_process";
import { cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const args = process.argv.slice(2);
if (args.length > 0 && (args.length !== 2 || args[0] !== "--mirror" || !args[1] || args[1].startsWith("--"))) {
  console.error("Usage: npm run validate -- [--mirror <installed-rewind-plugin-directory>]");
  process.exit(2);
}

const root = fileURLToPath(new URL("..", import.meta.url));

function run(script, flags = []) {
  const result = spawnSync(process.execPath, [script, ...flags], { stdio: "inherit" });
  if (result.error || result.signal || result.status === null) {
    console.error(result.error?.message ?? `Plugin validation interrupted: ${result.signal ?? "no exit status"}`);
    return 1;
  }
  return result.status;
}

// verify-public-plugin.mjs is copied unchanged from the Rewind plugin's source and expects a marketplace
// with Rewind as its only plugin. Run it on a copy of the repository whose marketplace lists only Rewind,
// so it never needs editing here and a future sync can't break validation. The full marketplace is
// checked by verify-church-copy-review.mjs.
function rewindView() {
  const view = mkdtempSync(path.join(os.tmpdir(), "rewind-view-"));
  for (const item of ["scripts/verify-public-plugin.mjs", "rewind", "LICENSE", "package.json"]) {
    if (existsSync(path.join(root, item))) cpSync(path.join(root, item), path.join(view, item), { recursive: true });
  }
  if (existsSync(path.join(root, "node_modules"))) {
    symlinkSync(path.join(root, "node_modules"), path.join(view, "node_modules"), process.platform === "win32" ? "junction" : "dir");
  }
  const marketplacePath = path.join(root, ".claude-plugin/marketplace.json");
  if (existsSync(marketplacePath)) {
    const marketplace = JSON.parse(readFileSync(marketplacePath, "utf8"));
    marketplace.plugins = marketplace.plugins.filter((plugin) => plugin.name === "rewind");
    mkdirSync(path.join(view, ".claude-plugin"), { recursive: true });
    writeFileSync(path.join(view, ".claude-plugin/marketplace.json"), `${JSON.stringify(marketplace, null, 2)}\n`);
  }
  return view;
}

const view = rewindView();
let rewind;
try {
  rewind = run(path.join(view, "scripts/verify-public-plugin.mjs"), args);
} finally {
  rmSync(view, { recursive: true, force: true });
}
process.exitCode = rewind || run(path.join(root, "scripts/verify-church-copy-review.mjs"));
