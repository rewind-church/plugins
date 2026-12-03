"""Loads the church's house style: its rules, settings, names, brand, voice, examples and Vale style.

The house style is a folder of plain files. The engine looks for it in this order:

1. `<review folder>/House Style/` - the church's own, in OneDrive, which the comms team can edit. Changes
   apply on the next review; no plugin update needed.
2. The folder named by COPY_REVIEW_PROFILE (development and tests).
3. The starter house style that ships with the engine (`profiles/starter`).

Nothing about any one church is in the engine itself.
"""
from __future__ import annotations

import os
from pathlib import Path

import yaml

ENGINE_ROOT = Path(__file__).resolve().parents[2]  # holds engine/ and profiles/ (the extension root)
STARTER = ENGINE_ROOT / "profiles" / "starter"
HOUSE_STYLE = "House Style"
DATA = Path(__file__).resolve().parents[1] / "data"

_active: Path | None = None
_cache: dict[tuple, object] = {}


def candidates(workspace: Path | str | None) -> list[Path]:
    out = []
    if workspace:
        out.append(Path(workspace) / HOUSE_STYLE)
    if os.environ.get("COPY_REVIEW_PROFILE"):
        out.append(Path(os.environ["COPY_REVIEW_PROFILE"]))
    out.append(STARTER)
    return out


def activate(workspace: Path | str | None = None) -> Path:
    """Use the house style for this review folder. Called at the start of every engine operation."""
    global _active
    _active = next((c for c in candidates(workspace) if (c / "profile.yaml").exists()), STARTER)
    return _active


def profile_dir() -> Path:
    return _active or activate(None)


def in_workspace() -> bool:
    """True when the house style is the church's own folder in the review folder (editable by the team)."""
    return profile_dir().name == HOUSE_STYLE


def _stamp(path: Path):
    try:
        return path.stat().st_mtime_ns
    except FileNotFoundError:
        return None


def _yaml(name: str, default=None):
    path = profile_dir() / name
    key = ("yaml", str(path), _stamp(path))
    if key not in _cache:
        if not path.exists():
            return default if default is not None else {}
        with open(path, encoding="utf-8") as f:
            _cache[key] = yaml.safe_load(f) or {}
    return _cache[key]


def profile() -> dict:
    """Who the church is: name, the team that signs emails, website and email domain."""
    p = dict(_yaml("profile.yaml"))
    p.setdefault("name", "Your church")
    p.setdefault("team_name", "The communications team")
    return p


def rules() -> dict[str, dict]:
    return {r["id"]: r for r in _yaml("rules.yaml").get("rules", [])}


def names() -> dict:
    return _yaml("names.yaml")


def brand() -> dict:
    return _yaml("brand.yaml")


def facts() -> dict:
    """The church's facts, as the source of truth: address, phone numbers, email addresses, room names,
    regular service times and the events page. Empty lists mean "not set": those checks are skipped."""
    f = dict(_yaml("facts.yaml"))
    for key in ("phones", "emails", "other_addresses", "rooms", "service_times"):
        f[key] = [str(x) for x in (f.get(key) or [])]
    return f


def gate() -> dict:
    g = dict(_yaml("settings.yaml"))
    g.setdefault("max_rounds", 2)
    g.setdefault("fix_cap", 5)
    g.setdefault("min_decisions", 10)
    g.setdefault("precision_targets", {"auto": 0.9, "assisted": 0.75, "judgment": 0.75, "visual": 0.75})
    g["sender_name"] = profile()["team_name"]
    return g


def rubric() -> dict:
    return _yaml("rubric.yaml")


def voice() -> dict:
    d = profile_dir() / "voice"

    def read(name):
        p = d / name
        return p.read_text(encoding="utf-8") if p.exists() else ""

    return {"profile": read("profile.md"), "exemplars": read("exemplars.md")}


def bible_books() -> dict:
    key = ("bible", str(DATA))
    if key not in _cache:
        with open(DATA / "bible_books.yaml", encoding="utf-8") as f:
            _cache[key] = yaml.safe_load(f)
    return _cache[key]


def cases() -> dict[str, list[dict]]:
    folder = profile_dir() / "cases"
    files = sorted(folder.glob("*.yaml")) if folder.exists() else []
    key = ("cases", str(folder), tuple((p.name, _stamp(p)) for p in files))
    if key not in _cache:
        out: dict[str, list[dict]] = {}
        for path in files:
            with open(path, encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
            if data.get("rule"):
                out.setdefault(data["rule"], []).extend(data.get("cases") or [])
        _cache[key] = out
    return _cache[key]


def styles_path() -> Path:
    """The house style's Vale styles folder: vale/House/*.yml and vale/config/vocabularies/House/accept.txt."""
    return profile_dir() / "vale"
