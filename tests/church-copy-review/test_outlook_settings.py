import json
import os
from pathlib import Path
import tempfile
import unittest

from copyreview.outlook_settings import load_connection


class OutlookSettings(unittest.TestCase):
    def test_no_config_is_not_connected(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(load_connection(Path(tmp)), {})

    def test_local_configuration_and_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "outlook-connection.json"
            connection = {"version": 1, "workspace": str(root),
                          "mailbox_id": "12345678-1234-1234-1234-123456789012",
                          "mailbox_address": "review@example.org",
                          "received_after": "2026-12-01T00:00:00Z",
                          "token_helper": str(root / "token-helper")}
            path.touch(mode=0o600)
            path.write_text(json.dumps(connection), encoding="utf-8")
            self.assertEqual(load_connection(root), connection)
            for invalid in ({"access_token": "not-a-setting"}, {"workspace": "relative"},
                            {"received_after": "2026-12-01T00:00:00"}, {"version": True}):
                path.write_text(json.dumps(connection | invalid), encoding="utf-8")
                with self.assertRaises(ValueError):
                    load_connection(root)
            if os.name == "posix":
                path.chmod(0o644)
                with self.assertRaisesRegex(ValueError, "0600"):
                    load_connection(root)
                path.unlink()
                other = root / "another-file"
                other.touch(mode=0o600)
                path.symlink_to(other)
                with self.assertRaisesRegex(ValueError, "symlink"):
                    load_connection(root)
