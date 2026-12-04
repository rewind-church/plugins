"""Build the Church Copy Review plugin from this source into the marketplace folder.

    uv run tools/build.py           # rebuild church-copy-review/ at the repository root
    uv run tools/build.py --check   # rebuild into a scratch folder and fail if it differs from what's committed

The plugin carries the engine extension (copy-review-engine.mcpb), the skills, the Outlook guide and the
house style kit. It is church-agnostic: only the starter house style ships. A church's own house style lives
in its review folder, never here.

Needs uv (to start the engine once and read its tool list). Bump the version in engine/copyreview/__init__.py
before a release; the plugin, the extension and the launcher all take it from there.
"""
from __future__ import annotations

import argparse
import filecmp
import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import zipfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
REPO = SRC.parents[1]
PLUGIN = REPO / "church-copy-review"
MCPB_NAME = "copy-review-engine.mcpb"
SKIP = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store", ".pytest_cache")

sys.path.insert(0, str(SRC / "tools"))
import pack  # noqa: E402  (fixed member order and timestamps: the same source gives the same bundle)

DESCRIPTION = ("Checks church publications against the church's house style. Gives the comms team annotated review "
               "copies, designer change lists, and draft feedback for human approval.")


def version() -> str:
    text = (SRC / "engine" / "copyreview" / "__init__.py").read_text(encoding="utf-8")
    return re.search(r'__version__ = "([^"]+)"', text).group(1)


def read_tools() -> dict:
    """Start the engine once and ask it for its tools, so the launcher can answer before the engine is up."""
    uv = shutil.which("uv")
    if not uv:
        sys.exit("uv is needed to build. Install it from https://docs.astral.sh/uv/")
    msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "build", "version": "1"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    ]
    # Keep the engine's input open until it answers tools/list: on end of input it may stop before answering.
    proc = subprocess.Popen([uv, "run", "--quiet", "--frozen", "--script", str(SRC / "engine" / "server.py")],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    timer = threading.Timer(600, proc.kill)
    timer.start()
    init, tools = None, None
    try:
        proc.stdin.write("".join(json.dumps(m) + "\n" for m in msgs))
        proc.stdin.flush()
        for line in proc.stdout:
            try:
                m = json.loads(line)
            except json.JSONDecodeError:
                continue
            if m.get("id") == 1:
                init = m["result"]
            elif m.get("id") == 2:
                tools = m["result"]["tools"]
                break
    finally:
        timer.cancel()
        proc.stdin.close()
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()
    if tools is None:
        sys.exit(f"Couldn't read the engine's tools:\n{proc.stderr.read()[-2000:]}")
    return {"instructions": (init or {}).get("instructions", ""), "tools": tools}


def build_engine(ver: str, tools: dict, out: Path):
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp) / "engine-build"
        (stage / "server").mkdir(parents=True)
        for f in ("launch.js", "pins.json"):
            shutil.copy(SRC / "launcher" / f, stage / "server" / f)
        (stage / "server" / "tools.json").write_text(
            json.dumps({"engine_version": ver, **tools}, indent=1, ensure_ascii=False), encoding="utf-8")
        (stage / "engine").mkdir()
        shutil.copy(SRC / "engine" / "server.py", stage / "engine" / "server.py")
        shutil.copy(SRC / "engine" / "server.py.lock", stage / "engine" / "server.py.lock")
        shutil.copytree(SRC / "engine" / "copyreview", stage / "engine" / "copyreview", ignore=SKIP)
        shutil.copytree(SRC / "engine" / "data", stage / "engine" / "data", ignore=SKIP)
        shutil.copytree(SRC / "profiles" / "starter", stage / "profiles" / "starter", ignore=SKIP)
        manifest = {
            "manifest_version": "0.3",
            "name": "copy-review-engine",
            "display_name": "Church Copy Review engine",
            "version": ver,
            "description": "The checking engine for the Church Copy Review plugin. Runs on this computer; "
                           "the first start downloads its free tools once (about two minutes).",
            "author": {"name": "Rewind", "url": "https://rewind.church"},
            "server": {
                "type": "node",
                "entry_point": "server/launch.js",
                "mcp_config": {"command": "node", "args": ["${__dirname}/server/launch.js"], "env": {}},
            },
            "tools": [{"name": t["name"], "description": (t.get("description") or "").split("\n")[0][:300]}
                      for t in tools["tools"]],
            "compatibility": {"platforms": ["darwin", "win32", "linux"], "runtimes": {"node": ">=16.0.0"}},
        }
        (stage / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        pack.pack(stage, out)


def build_plugin(dest: Path) -> int:
    ver = version()
    tools = read_tools()
    (dest / ".claude-plugin").mkdir(parents=True)
    manifest = {
        "name": "church-copy-review",
        "displayName": "Church Copy Review",
        "version": ver,
        "description": DESCRIPTION,
        "author": {"name": "Rewind", "url": "https://rewind.church"},
        "license": "MIT",
        "keywords": ["copy review", "style guide", "church communications"],
        "mcpServers": f"./{MCPB_NAME}",
    }
    (dest / ".claude-plugin" / "plugin.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    shutil.copytree(SRC / "skills", dest / "skills", ignore=SKIP)
    shutil.copytree(SRC / "outlook", dest / "outlook", ignore=SKIP)  # dedicated review mailbox guide
    shutil.copytree(SRC / "house-style-kit", dest / "house-style", ignore=SKIP)  # schema, validator, init
    shutil.copy(SRC / "README.md", dest / "README.md")
    shutil.copy(SRC / "LICENSE", dest / "LICENSE")
    build_engine(ver, tools, dest / MCPB_NAME)
    return len(tools["tools"])


def files(root: Path) -> set[str]:
    """Files git would track (local caches from running the kit's tests don't count)."""
    return {p.relative_to(root).as_posix() for p in root.rglob("*")
            if p.is_file() and not {"__pycache__", ".pytest_cache", ".DS_Store"} & set(p.relative_to(root).parts)}


def zip_members(path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as z:
        return {name: z.read(name) for name in z.namelist()}


def differences(built: Path, committed: Path) -> list[str]:
    """What differs, comparing the engine bundle by its members (zlib versions can compress differently)."""
    found = [f"only in the rebuild: {f}" for f in sorted(files(built) - files(committed))]
    found += [f"not produced by the build: {f}" for f in sorted(files(committed) - files(built))]
    for f in sorted(files(built) & files(committed)):
        a, b = built / f, committed / f
        if f.endswith(".mcpb"):
            ma, mb = zip_members(a), zip_members(b)
            found += [f"{f}: {m} differs" for m in sorted(ma.keys() | mb.keys()) if ma.get(m) != mb.get(m)]
        elif not filecmp.cmp(a, b, shallow=False):
            found.append(f"{f} differs")
    return found


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--check", action="store_true", help="fail if the committed plugin differs from a rebuild")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=REPO) as tmp:
        built = Path(tmp) / "church-copy-review"
        count = build_plugin(built)
        if args.check:
            found = differences(built, PLUGIN)
            if found:
                print("church-copy-review/ doesn't match its source. Run: uv run src/church-copy-review/tools/build.py",
                      *found, sep="\n  ", file=sys.stderr)
                sys.exit(1)
            print(f"church-copy-review/ matches its source ({version()}, {count} engine tools).")
            return
        shutil.rmtree(PLUGIN, ignore_errors=True)
        shutil.move(str(built), PLUGIN)
    print(f"Church Copy Review {version()}: {count} engine tools -> {PLUGIN.relative_to(REPO)}/")


if __name__ == "__main__":
    main()
