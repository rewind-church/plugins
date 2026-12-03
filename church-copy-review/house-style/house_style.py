#!/usr/bin/env python3
"""Initialize and validate the standalone Church Copy Review House Style folder."""

import argparse
from collections import Counter
import json
from pathlib import Path, PurePosixPath
import stat
import sys
import zipfile

HERE = Path(__file__).resolve().parent
SCHEMA = HERE / "house-style.v1.schema.json"
ARCHIVE = HERE / "house-style-starter.zip"
HOUSE_STYLE = "House Style"
MAX_FILE_BYTES = 1024 * 1024
MAX_ARCHIVE_BYTES = 8 * MAX_FILE_BYTES


def entries(archive, prefix):
    """Read a trusted package's profile without extracting arbitrary archive paths."""
    files = {}
    total = 0
    for entry in archive.infolist():
        if not entry.filename.startswith(prefix) or entry.is_dir():
            continue
        relative = entry.filename[len(prefix):]
        parts = relative.split("/")
        if (any(not part or part in {".", ".."} or ":" in part for part in parts)
                or "\\" in relative or relative in files
                or any(name.casefold() == relative.casefold() for name in files)
                or stat.S_IFMT(entry.external_attr >> 16) not in (0, stat.S_IFREG)):
            raise ValueError(f"Unsafe starter entry: {relative!r}")
        total += entry.file_size
        if entry.file_size > MAX_FILE_BYTES or total > MAX_ARCHIVE_BYTES:
            raise ValueError("Starter exceeds expected size")
        files[relative] = archive.read(entry)
    if not {"profile.yaml", "rules.yaml", "rubric.yaml"} <= files.keys():
        raise ValueError("Starter is missing required documents")
    return files


def init(workspace):
    target = workspace / HOUSE_STYLE
    with zipfile.ZipFile(ARCHIVE) as z:
        files = entries(z, f"{HOUSE_STYLE}/")
    target.mkdir()  # Existing folder, symlink, or file: never merge or overwrite it.
    for relative, data in files.items():
        path = target.joinpath(*PurePosixPath(relative).parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as file:
            file.write(data)
    return target


def yaml_loader(yaml):
    class Loader(yaml.SafeLoader):
        # Match the engine's YAML types, without aliases or duplicate keys.
        def compose_node(self, parent, index):
            if self.check_event(yaml.AliasEvent):
                raise ValueError("YAML aliases are not supported")
            return super().compose_node(parent, index)

        def construct_mapping(self, node, deep=False):
            result = {}
            for key, value in node.value:
                field = self.construct_object(key, deep=deep)
                if not isinstance(field, str):
                    raise ValueError(f"Expected a string key at line {key.start_mark.line + 1}")
                if field in result:
                    raise ValueError(f"Duplicate YAML key {field!r} at line {key.start_mark.line + 1}")
                result[field] = self.construct_object(value, deep=deep)
            return result

    return Loader


def validate(profile):
    try:
        import yaml
        from jsonschema import Draft202012Validator
    except ImportError as exc:
        raise ValueError("Install PyYAML and jsonschema to validate; see the README.") from exc

    if not profile.is_dir():
        return ["House Style path is not a directory"]
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    loader = yaml_loader(yaml)
    documents = {}
    problems = []

    def read(path):
        with path.open("rb") as file:
            data = file.read(MAX_FILE_BYTES + 1)
        if len(data) > MAX_FILE_BYTES:
            raise ValueError(f"File exceeds {MAX_FILE_BYTES} bytes")
        return yaml.load(data.decode("utf-8"), Loader=loader)

    for name in schema["properties"].keys() - {"cases"}:
        path = profile / name
        if path.is_symlink():
            problems.append(f"{name}: symbolic links are not supported")
        elif path.is_file():
            try:
                documents[name] = read(path)
            except (ValueError, yaml.YAMLError, RecursionError) as exc:
                problems.append(f"{name}: {exc}")
    case_dir = profile / "cases"
    if case_dir.is_symlink() or (case_dir.exists() and not case_dir.is_dir()):
        problems.append("cases: expected a directory, not a symlink or file")
    else:
        documents["cases"] = {}
        for path in sorted(case_dir.glob("*.yaml")):
            if path.is_symlink() or not path.is_file():
                problems.append(f"cases/{path.name}: expected a regular YAML file")
                continue
            try:
                documents["cases"][path.name] = read(path)
            except (ValueError, yaml.YAMLError, RecursionError) as exc:
                problems.append(f"cases/{path.name}: {exc}")

    for problem in Draft202012Validator(schema).iter_errors(documents):
        where = "/".join(map(str, problem.absolute_path)) or "House Style"
        problems.append(f"{where}: {problem.message}")
    if problems:
        return sorted(problems)

    rules = Counter(rule["id"] for rule in documents["rules.yaml"]["rules"])
    for rule, count in sorted(rules.items()):
        if count > 1:
            problems.append(f"rules.yaml: duplicate rule ID {rule}")
    dimensions = documents["rubric.yaml"]["dimensions"]
    for dimension, count in sorted(Counter(d["id"] for d in dimensions).items()):
        if count > 1:
            problems.append(f"rubric.yaml: duplicate dimension ID {dimension}")
    entries = Counter(rule for dimension in dimensions for rule in dimension["rules"])
    for rule in sorted(rules.keys() | entries.keys()):
        if rule not in rules:
            problems.append(f"rubric.yaml: unknown rule {rule}")
        elif entries[rule] != 1:
            problems.append(f"rubric.yaml: assign {rule} to exactly one dimension")
    for name, case_doc in documents["cases"].items():
        if case_doc["rule"] not in rules:
            problems.append(f"cases/{name}: unknown rule {case_doc['rule']}")
    return problems


def build(bundle, destination):
    with zipfile.ZipFile(bundle) as z:
        files = entries(z, "profiles/starter/")
    # Stable timestamps/order/permissions and no release-environment metadata.
    with zipfile.ZipFile(destination, "x") as z:
        for relative, content in sorted(files.items()):
            info = zipfile.ZipInfo(f"{HOUSE_STYLE}/{relative}")
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            z.writestr(info, content, zipfile.ZIP_DEFLATED)


def check_bundle(bundle):
    with zipfile.ZipFile(bundle) as z:
        canonical = entries(z, "profiles/starter/")
    with zipfile.ZipFile(ARCHIVE) as z:
        downloadable = entries(z, f"{HOUSE_STYLE}/")
    mismatch = sorted(k for k in canonical.keys() | downloadable.keys() if canonical.get(k) != downloadable.get(k))
    if mismatch:
        raise ValueError("The download differs from the bundled starter: " + ", ".join(mismatch))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="verb", required=True)
    sub.add_parser("init", help="Copy the starter into a selected review folder without overwrite").add_argument(
        "workspace", type=Path)
    sub.add_parser("validate", help="Check the House Style folder locally").add_argument("profile", type=Path)
    sub.add_parser("check-bundle", help="Check that the download matches the MCPB").add_argument("bundle", type=Path)
    build_sub = sub.add_parser("build-starter", help="Create a starter ZIP from the MCPB without overwrite")
    build_sub.add_argument("bundle", type=Path)
    build_sub.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        if args.verb == "init":
            print(f"Created: {init(args.workspace)}")
        elif args.verb == "validate":
            problems = validate(args.profile)
            if problems:
                print("\n".join(problems), file=sys.stderr)
                return 1
            print("House Style is valid.")
        elif args.verb == "check-bundle":
            check_bundle(args.bundle)
            print("The download matches the bundled starter.")
        else:
            build(args.bundle, args.destination)
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
