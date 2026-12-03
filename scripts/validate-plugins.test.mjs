import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { cpSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { test } from "node:test";

function fixture(t, rewindStatus = 0) {
  const root = mkdtempSync(path.join(os.tmpdir(), "validate-plugins-test-"));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  mkdirSync(path.join(root, "scripts"));
  cpSync(new URL("../package.json", import.meta.url), path.join(root, "package.json"));
  cpSync(new URL("./validate-plugins.mjs", import.meta.url), path.join(root, "scripts/validate-plugins.mjs"));
  writeFileSync(path.join(root, "scripts/verify-public-plugin.mjs"),
    `console.log("rewind=" + JSON.stringify(process.argv.slice(2))); process.exitCode = ${rewindStatus};\n`);
  writeFileSync(path.join(root, "scripts/verify-church-copy-review.mjs"),
    'console.log("copy=" + JSON.stringify(process.argv.slice(2)));\n');
  // Run npm exactly as the documented command does, without a shell.
  const npm = process.env.npm_execpath;
  assert.ok(npm, "run with npm run test:validation-cli");
  return (...args) => spawnSync(process.execPath, [npm, "run", "--silent", "validate", "--", ...args],
    { cwd: root, encoding: "utf8", timeout: 15_000 });
}

test("passes --mirror only to the Rewind validator", (t) => {
  const result = fixture(t)("--mirror", "an installed mirror");
  assert.equal(result.status, 0, result.stderr);
  assert.deepEqual(result.stdout.trim().split("\n"), ['rewind=["--mirror","an installed mirror"]', "copy=[]"]);
});

test("does not report success or run the second validator after Rewind rejects the mirror", (t) => {
  const result = fixture(t, 1)("--mirror", "not an installed mirror");
  assert.equal(result.status, 1, result.stderr);
  assert.equal(result.stdout.trim(), 'rewind=["--mirror","not an installed mirror"]');
});

test("rejects a missing directory instead of silently skipping the mirror", (t) => {
  const result = fixture(t)("--mirror");
  assert.equal(result.status, 2);
  assert.match(result.stderr, /Usage:/);
  assert.doesNotMatch(result.stdout, /^(rewind|copy)=/m);
});

test("runs the Rewind validator unchanged, on a marketplace that lists only Rewind", (t) => {
  const root = mkdtempSync(path.join(os.tmpdir(), "validate-plugins-view-"));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  mkdirSync(path.join(root, "scripts"));
  mkdirSync(path.join(root, ".claude-plugin"));
  cpSync(new URL("../package.json", import.meta.url), path.join(root, "package.json"));
  cpSync(new URL("./validate-plugins.mjs", import.meta.url), path.join(root, "scripts/validate-plugins.mjs"));
  writeFileSync(path.join(root, ".claude-plugin/marketplace.json"), JSON.stringify({
    plugins: [{ name: "rewind", source: "./rewind" }, { name: "church-copy-review", source: "./church-copy-review" }],
  }));
  writeFileSync(path.join(root, "scripts/verify-public-plugin.mjs"), [
    'import { readFileSync } from "node:fs";',
    'const m = JSON.parse(readFileSync(new URL("../.claude-plugin/marketplace.json", import.meta.url), "utf8"));',
    'console.log("rewind sees=" + m.plugins.map((p) => p.name).join(","));',
  ].join("\n"));
  writeFileSync(path.join(root, "scripts/verify-church-copy-review.mjs"), 'console.log("copy");\n');
  const result = spawnSync(process.execPath, [process.env.npm_execpath, "run", "--silent", "validate"],
    { cwd: root, encoding: "utf8", timeout: 15_000 });
  assert.equal(result.status, 0, result.stderr);
  assert.deepEqual(result.stdout.trim().split("\n"), ["rewind sees=rewind", "copy"]);
});
