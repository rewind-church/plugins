"""Tests run against the starter house style, the one the plugin ships. Set COPY_REVIEW_PROFILE to run them
against another House Style folder. A review folder's own House Style still wins, as it would for a church."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("COPY_REVIEW_PROFILE", str(ROOT / "profiles" / "starter"))

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def no_real_web(monkeypatch):
    """Reviews check public links and QR codes over the network. Tests never touch the network: every link
    answers unless a test says otherwise (tests/network tests the real checker against fake sockets)."""
    import sys

    sys.path.insert(0, str(ROOT / "engine"))
    from copyreview import public_links

    monkeypatch.setattr(public_links, "probe",
                        lambda url, deadline: {"status": "reachable", "http_status": 200, "final_url": url})
