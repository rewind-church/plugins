#!/usr/bin/env python3
"""Pack an engine build tree into a reproducible MCPB, without running it."""

import argparse
import json
import stat
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOTS = {"manifest.json", "engine", "profiles", "server"}
REQUIRED = {
    "manifest.json",
    "engine/server.py",
    "engine/server.py.lock",
    "profiles/starter/profile.yaml",
    "server/launch.js",
    "server/pins.json",
    "server/tools.json",
}


def verify(members):
    if REQUIRED - members.keys():
        raise ValueError("Engine build is missing required bundle members")
    manifest = json.loads(members["manifest.json"])
    tool_catalog = json.loads(members["server/tools.json"])
    if manifest["server"]["entry_point"] != "server/launch.js":
        raise ValueError("Manifest does not point to the launcher")
    if manifest["version"] != tool_catalog["engine_version"]:
        raise ValueError("Manifest and warm-up catalog versions differ")
    full = tool_catalog["tools"]
    catalog = [x["name"] for x in full]
    advertised = [x["name"] for x in manifest["tools"]]
    if len(set(catalog)) != len(catalog) or catalog != advertised:
        raise ValueError("Manifest and warm-up tools differ")
    if any(not isinstance(x["inputSchema"], dict) for x in full):
        raise ValueError("Each warm-up tool needs an input schema")


def members_from(source):
    if source.is_symlink() or not source.is_dir():
        raise ValueError("Point at a real engine build directory")
    if {p.name for p in source.iterdir()} != ROOTS:
        raise ValueError("Use a clean engine build containing only manifest, engine, profiles and server")
    members = {}
    for path in sorted(source.rglob("*")):
        relative = path.relative_to(source)
        if path.is_symlink() or any(p.startswith(".") or p == "__pycache__" for p in relative.parts):
            raise ValueError(f"Unexpected engine build member: {relative}")
        if path.is_dir():
            continue
        if not stat.S_ISREG(path.stat().st_mode):
            raise ValueError(f"Unexpected engine build member: {relative}")
        members[relative.as_posix()] = path.read_bytes()
    verify(members)
    return members


def pack(source, output):
    members = members_from(source)
    if output.exists() or output.is_symlink():
        raise FileExistsError("Choose a new output filename; this command never replaces an existing file")
    with tempfile.TemporaryDirectory(dir=output.parent) as scratch:
        packed = Path(scratch) / "bundle.mcpb"
        with ZipFile(packed, "x") as archive:
            for name, content in members.items():
                info = ZipInfo(name, (1980, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.external_attr = (stat.S_IFREG | 0o644) << 16
                archive.writestr(info, content, compress_type=ZIP_DEFLATED, compresslevel=9)
        # A hardlink is atomic and does not overwrite an output created concurrently.
        output.hardlink_to(packed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="clean built engine tree")
    parser.add_argument("output", type=Path, help="new .mcpb file")
    args = parser.parse_args()
    try:
        pack(args.source, args.output)
    except (KeyError, ValueError, OSError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
