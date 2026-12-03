"""The launcher, as Claude's desktop app runs it: from the built extension, with Node, talking MCP over stdio.

Fast tests use the uv already on this machine and a shared data folder. The full first-run test downloads uv,
Python and every package into an empty folder; run it with RP_FIRST_RUN=1 (needs the internet, a few minutes).
"""
from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MCPB = ROOT.parents[1] / "church-copy-review" / "copy-review-engine.mcpb"  # the built plugin
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(not NODE or not MCPB.exists(), reason="needs node and a built extension (tools/build.py)")


class Client:
    """A minimal MCP client over stdio, like the desktop app."""

    def __init__(self, ext_dir: Path, data_dir: Path, env: dict | None = None):
        self.proc = subprocess.Popen(
            [NODE, str(ext_dir / "server" / "launch.js")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
            env={**os.environ, "COPY_REVIEW_DATA": str(data_dir), **(env or {})},
        )
        self.lines: queue.Queue = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self.proc.stderr.read, daemon=True).start()
        self.next_id = 0

    def _read(self):
        for line in self.proc.stdout:
            self.lines.put(json.loads(line))

    def request(self, method, params=None, timeout=30):
        self.next_id += 1
        rid = self.next_id
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}}) + "\n")
        self.proc.stdin.flush()
        end = time.time() + timeout
        while time.time() < end:
            try:
                msg = self.lines.get(timeout=max(0.1, end - time.time()))
            except queue.Empty:
                break
            if msg.get("id") == rid:
                return msg
        raise TimeoutError(f"{method} got no answer in {timeout}s")

    def notify(self, method):
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method}) + "\n")
        self.proc.stdin.flush()

    def call(self, tool, args, timeout=60):
        msg = self.request("tools/call", {"name": tool, "arguments": args}, timeout=timeout)
        result = msg["result"]
        data = result.get("structuredContent")
        if data is None:
            data = json.loads(result["content"][0]["text"])
        return data.get("result", data) if isinstance(data, dict) and set(data) == {"result"} else data

    def close(self):
        self.proc.stdin.close()
        return self.proc.wait(timeout=15)


@pytest.fixture(scope="module")
def ext(tmp_path_factory):
    d = tmp_path_factory.mktemp("ext")
    with zipfile.ZipFile(MCPB) as z:
        z.extractall(d)
    return d


def handshake(c: Client) -> float:
    t = time.time()
    init = c.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                    "clientInfo": {"name": "test", "version": "1"}}, timeout=5)
    c.notify("notifications/initialized")
    assert init["result"]["serverInfo"]["name"] == "copy-review-engine"
    return time.time() - t


def test_extension_manifest_matches_the_engine(ext):
    manifest = json.loads((ext / "manifest.json").read_text())
    tools = json.loads((ext / "server" / "tools.json").read_text())
    assert manifest["server"]["type"] == "node"
    assert {t["name"] for t in manifest["tools"]} == {t["name"] for t in tools["tools"]}
    assert "setup_check" in {t["name"] for t in tools["tools"]}
    assert (ext / "engine" / "server.py.lock").exists()


@pytest.mark.skipif(not shutil.which("uv"), reason="needs uv for the fast path")
def test_answers_at_once_then_runs_tools(ext, tmp_path):
    data = Path(tempfile.gettempdir()) / "copy-review-launcher-test-data"  # shared so packages download once
    c = Client(ext, data, env={"COPY_REVIEW_UV": shutil.which("uv")})
    try:
        assert handshake(c) < 2, "the handshake must not wait for the engine"
        tools = c.request("tools/list", timeout=5)["result"]["tools"]
        assert len(tools) >= 7
        out = c.call("setup_check", {"workspace": str(tmp_path / "Comms Review")}, timeout=600)
        assert out["status"] == "ok", out
        assert (tmp_path / "Comms Review" / "Submissions").is_dir()
        assert c.call("pending_submissions", {"workspace": str(tmp_path / "Comms Review")})["pending"] == []
    finally:
        assert c.close() == 0


@pytest.mark.skipif(os.environ.get("RP_FIRST_RUN") != "1", reason="set RP_FIRST_RUN=1 to test a real first run")
def test_first_run_on_an_empty_computer(ext, tmp_path):
    data = tmp_path / "data"
    c = Client(ext, data)
    try:
        assert handshake(c) < 2
        start = time.time()
        out = c.call("setup_check", {"workspace": str(tmp_path / "Comms Review")}, timeout=900)
        print(f"first run took {time.time() - start:.0f}s")
        assert out["status"] == "ok", out
        assert any((data / "uv").rglob("uv*"))
    finally:
        c.close()
    # The second start is quick and needs no internet.
    c = Client(ext, data, env={"HTTPS_PROXY": "http://127.0.0.1:9", "https_proxy": "http://127.0.0.1:9"})
    try:
        handshake(c)
        start = time.time()
        out = c.call("pending_submissions", {"workspace": str(tmp_path / "Comms Review")}, timeout=120)
        assert out["pending"] == [] and time.time() - start < 30
    finally:
        c.close()


def test_windows_download_unpacks_without_tools(ext, tmp_path):
    """The launcher reads the Windows zip itself (no unzip on the computer)."""
    pins = json.loads((ROOT / "launcher" / "pins.json").read_text())
    asset = pins["uv_assets"]["win32-x64"]
    script = tmp_path / "t.js"
    script.write_text(
        "const m = require('module'); const fs = require('fs'); const path = require('path');\n"
        f"const src = fs.readFileSync({json.dumps(str(ext / 'server' / 'launch.js'))}, 'utf8')\n"
        "  .replace(/startEngine\\(\\);\\s*$/, '').replace(/readline\\.createInterface\\(\\{ input: process\\.stdin \\}\\)[^;]*;/, '');\n"
        "const mod = new m(); mod.paths = module.paths; mod.filename = path.join("
        f"{json.dumps(str(ext / 'server'))}, 'x.js');\n"
        "mod._compile(src + '\\nmodule.exports = { get, fromZip, fromTarGz };', mod.filename);\n"
        "const crypto = require('crypto');\n"
        f"mod.exports.get('https://github.com/astral-sh/uv/releases/download/{pins['uv_version']}/{asset['file']}')\n"
        "  .then(buf => { const sum = crypto.createHash('sha256').update(buf).digest('hex');\n"
        "    const exe = mod.exports.fromZip(buf, 'uv.exe');\n"
        "    console.log(JSON.stringify({ sum, size: exe.length, mz: exe.subarray(0, 2).toString('latin1') })); process.exit(0); })\n"
        "  .catch(e => { console.error(e.message); process.exit(1); });\n")
    out = subprocess.run([NODE, str(script)], capture_output=True, text=True, timeout=300,
                         env={**os.environ, "COPY_REVIEW_DATA": str(tmp_path / "d")})
    if out.returncode != 0:
        pytest.skip(f"no download access here: {out.stderr.strip()[-200:]}")
    res = json.loads(out.stdout.strip().splitlines()[-1])
    assert res["sum"] == asset["sha256"]
    assert res["mz"] == "MZ" and res["size"] > 5_000_000
