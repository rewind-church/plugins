import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

from jsonschema import Draft202012Validator

import house_style as hs


class HouseStyleTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.workspace = Path(tmp.name)
        self.folder = hs.init(self.workspace)

    def test_starter_validates_and_preserves_caps_words(self):
        Draft202012Validator.check_schema(json.loads(hs.SCHEMA.read_text(encoding="utf-8")))
        self.assertEqual(hs.validate(self.folder), [])
        import yaml
        names = yaml.safe_load((self.folder / "names.yaml").read_text(encoding="utf-8"))
        for word in ("YES", "NO"):
            self.assertIn(word, names["caps_words_ok"])

    def test_init_never_overwrites_existing_profile(self):
        profile = self.folder / "profile.yaml"
        profile.write_text("name: Locally edited\n", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            hs.init(self.workspace)
        self.assertEqual(profile.read_text(encoding="utf-8"), "name: Locally edited\n")

    def test_reject_invalid_fields_and_engine_yaml_types(self):
        (self.folder / "settings.yaml").write_text("max_rounds: two\nunrecognized: true\n", encoding="utf-8")
        (self.folder / "names.yaml").write_text("caps_words_ok: [YES, NO]\n", encoding="utf-8")
        problems = "\n".join(hs.validate(self.folder))
        for phrase in ("settings.yaml/max_rounds", "unrecognized", "names.yaml/caps_words_ok/0"):
            self.assertIn(phrase, problems)

    def test_reject_duplicates_and_aliases(self):
        (self.folder / "profile.yaml").write_text("name: First\nname: Other\n", encoding="utf-8")
        (self.folder / "brand.yaml").write_text("font_families: &base []\ntitle_families: *base\n", encoding="utf-8")
        problems = "\n".join(hs.validate(self.folder))
        self.assertIn("Duplicate YAML key 'name'", problems)
        self.assertIn("YAML aliases are not supported", problems)

    def test_reject_unknown_rule_and_accept_taught_case_without_id(self):
        case = self.folder / "cases" / "test-added.yaml"
        case.write_text("rule: DAT-1\ncases: [{polarity: good, text: A valid example.}]\n", encoding="utf-8")
        self.assertEqual(hs.validate(self.folder), [])
        case.write_text("rule: UNKNOWN\ncases: []\n", encoding="utf-8")
        self.assertIn("cases/test-added.yaml: unknown rule UNKNOWN", hs.validate(self.folder))

    def test_reject_duplicate_and_unassigned_rules(self):
        import yaml
        rules = self.folder / "rules.yaml"
        data = yaml.safe_load(rules.read_text(encoding="utf-8"))
        data["rules"].extend([dict(data["rules"][0]), dict(data["rules"][0], id="NEW-RULE")])
        rules.write_text(yaml.safe_dump(data), encoding="utf-8")
        problems = hs.validate(self.folder)
        self.assertIn("rules.yaml: duplicate rule ID TYP-1", problems)
        self.assertIn("rubric.yaml: assign NEW-RULE to exactly one dimension", problems)

    def test_zip_rejects_escape_and_bundle_drift(self):
        bogus = self.workspace / "bogus.zip"
        with zipfile.ZipFile(bogus, "w") as z:
            z.writestr("profiles/starter/../not-profile", "x")
        with self.assertRaisesRegex(ValueError, "Unsafe starter entry"):
            hs.check_bundle(bogus)
        with zipfile.ZipFile(bogus, "w") as z:
            for name in ("profile.yaml", "rules.yaml", "rubric.yaml"):
                z.writestr(f"profiles/starter/{name}", "wrong")
        with self.assertRaisesRegex(ValueError, "differs from the bundled starter"):
            hs.check_bundle(bogus)


if __name__ == "__main__":
    unittest.main()
