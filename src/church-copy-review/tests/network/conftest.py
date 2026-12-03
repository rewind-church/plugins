"""The Outlook transport and the link checker, run for real against fake sockets and a fake Graph API."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "engine"))

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def no_real_web():
    """These tests exercise the real link checker against fake sockets, so leave it in place."""
    yield
