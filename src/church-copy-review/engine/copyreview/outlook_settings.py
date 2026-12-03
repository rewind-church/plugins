"""Non-secret Outlook settings for the dedicated review host."""
from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import re
import stat

LIMIT = 16_384
FIELDS = {"version", "workspace", "mailbox_id", "mailbox_address", "received_after", "token_helper"}
UUID = re.compile(r"[A-Fa-f0-9]{8}(?:-[A-Fa-f0-9]{4}){3}-[A-Fa-f0-9]{12}")
ADDRESS = re.compile(r"[^\s@]+@[^\s@.]+(?:\.[^\s@.]+)+")


def no_duplicates(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("The Outlook connection file repeats a setting.")
        result[key] = value
    return result


def load_connection(local_data: Path) -> dict:
    path = local_data / "outlook-connection.json"
    if path.is_symlink():
        raise ValueError("The local Outlook connection file may not be a symlink.")
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) |
                     getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
    except FileNotFoundError:
        return {}
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > LIMIT:
            raise ValueError("The local Outlook connection file must be a small regular file.")
        if os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o077):
            raise ValueError("Set the Outlook connection file's permissions to 0600 on this computer.")
        raw = file.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("The local Outlook connection file is too large.")
    try:
        data = json.loads(raw, object_pairs_hook=no_duplicates)
    except (UnicodeError, json.JSONDecodeError):
        raise ValueError("The local Outlook connection file is not valid JSON.") from None
    if not isinstance(data, dict) or set(data) != FIELDS or type(data["version"]) is not int or data["version"] != 1:
        raise ValueError("The local Outlook connection file does not match schema version 1.")
    if any(not isinstance(data[k], str) or not data[k] or len(data[k]) > 4096
           or any(ord(c) < 32 for c in data[k]) for k in FIELDS - {"version"}):
        raise ValueError("The Outlook connection settings contain an invalid value.")
    if any(not Path(data[k]).is_absolute() for k in ("workspace", "token_helper")):
        raise ValueError("The Outlook workspace and credential helper must use absolute paths.")
    if not UUID.fullmatch(data["mailbox_id"]) or not ADDRESS.fullmatch(data["mailbox_address"]) or len(data["mailbox_address"]) > 254:
        raise ValueError("The Outlook mailbox must use its object ID and primary SMTP address.")
    try:
        if "T" not in data["received_after"] or not data["received_after"].endswith("Z"):
            raise ValueError()
        datetime.fromisoformat(data["received_after"])
    except ValueError:
        raise ValueError("Use an explicit UTC Outlook cutoff (ISO 8601 ending in Z).") from None
    return data
