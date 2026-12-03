#!/usr/bin/env node
// Static validation of the Church Copy Review plugin. Never starts its engine or a model session.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { cpSync, existsSync, lstatSync, mkdtempSync, readFileSync, readdirSync, rmSync, statSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const pluginName = "church-copy-review";
const pluginRoot = path.join(root, pluginName);
const temp = mkdtempSync(path.join(os.tmpdir(), "copy-review-validation-"));
const env = Object.fromEntries(["PATH", "TMPDIR", "LANG", "LC_ALL", "SYSTEMROOT"].filter((key) => process.env[key]).map((key) => [key, process.env[key]]));
Object.assign(env, {
  HOME: temp,
  CLAUDE_CONFIG_DIR: path.join(temp, "config"),
  DISABLE_AUTOUPDATER: "1",
  CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC: "1",
  DISABLE_TELEMETRY: "1",
  DISABLE_ERROR_REPORTING: "1",
});
const cli = path.join(root, "node_modules/.bin/claude");
const readJson = (file) => JSON.parse(readFileSync(file, "utf8"));
function files(dir, prefix = "") {
  return readdirSync(dir).sort().flatMap((name) => {
    const relative = path.posix.join(prefix, name);
    const full = path.join(dir, name);
    assert.ok(!lstatSync(full).isSymbolicLink(), "installed files cannot be symlinks");
    return statSync(full).isDirectory() ? files(full, relative) : [relative];
  });
}
try {
  assert.ok(existsSync(cli), "Run npm ci first; the validator is a pinned dev dependency");
  const manifest = readJson(path.join(pluginRoot, ".claude-plugin/plugin.json"));
  assert.equal(manifest.name, pluginName);
  assert.equal(manifest.mcpServers, "./copy-review-engine.mcpb", "the engine ships as the bundled extension");
  const mcpb = readFileSync(path.join(pluginRoot, "copy-review-engine.mcpb"));
  assert.equal(mcpb.subarray(0, 2).toString("latin1"), "PK", "the engine extension must be a zip");
  assert.deepEqual(readdirSync(path.join(pluginRoot, "skills")).sort(),
    ["add-case", "change-list", "house-style", "review", "setup", "weekly-summary"]);
  for (const skill of readdirSync(path.join(pluginRoot, "skills"))) {
    assert.match(readFileSync(path.join(pluginRoot, "skills", skill, "SKILL.md"), "utf8"), /^---\nname: /, `${skill}: SKILL.md frontmatter`);
  }
  assert.ok(!existsSync(path.join(pluginRoot, "bin")), "a top-level bin/ stops claude.ai from installing a plugin");
  assert.ok(!files(pluginRoot).some((file) => /house-styles|corpus\//.test(file)), "a church's own house style or corpus never ships");
  assert.equal(readFileSync(path.join(pluginRoot, "LICENSE"), "utf8"), readFileSync(path.join(root, "LICENSE"), "utf8"));
  const marketplace = readJson(path.join(root, ".claude-plugin/marketplace.json"));
  const entry = marketplace.plugins.find((plugin) => plugin.name === pluginName);
  assert.ok(entry, "the marketplace must list Church Copy Review");
  assert.equal(entry.source, `./${pluginName}`);

  const fixtureRoot = path.join(temp, "package");
  cpSync(pluginRoot, path.join(fixtureRoot, pluginName), { recursive: true });
  cpSync(path.join(root, ".claude-plugin"), path.join(fixtureRoot, ".claude-plugin"), { recursive: true });
  for (const target of [".", pluginName, `${pluginName}/skills`]) {
    const result = spawnSync(cli, ["plugin", "validate", path.join(fixtureRoot, target), "--strict", "--json"],
      { cwd: temp, env, encoding: "utf8", timeout: 30_000, maxBuffer: 4 * 1024 * 1024 });
    if (result.error || result.signal || result.status == null) throw result.error ?? new Error(`Validator did not complete: ${result.signal}`);
    const report = JSON.parse(result.stdout);
    assert.equal(report.strict, true, "validator must acknowledge strict mode");
    assert.equal(result.status, 0, `${target}: ${JSON.stringify(report)}`);
    assert.equal(report.success, true, `${target}: validator refused the package`);
  }
  console.log(`✓ Church Copy Review ${manifest.version}: 3 strict package checks passed. Static validation only.`);
} catch (error) {
  console.error(error instanceof Error ? error.message : error);
  process.exitCode = 1;
} finally {
  rmSync(temp, { recursive: true, force: true });
}
