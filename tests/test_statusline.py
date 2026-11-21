"""Smoke tests for factory/bin/statusline."""

import json
import re
import unittest

from tests.factory_tree import FactoryTreeTest

BOTH = json.dumps({"rate_limits": {
    "five_hour": {"used_percentage": 42.4, "resets_at": 1763751600},
    "seven_day": {"used_percentage": 18, "resets_at": 1764057600},
}})
NO_DATA = "5h -- · wk --\n"


class StatuslineTest(FactoryTreeTest):
    def limits(self):
        return self.factory / "limits.json"

    def run_ok(self, stdin):
        res = self.run_bin("statusline", input=stdin)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stderr, "")
        return res

    def test_both_windows(self):
        res = self.run_ok(BOTH)
        self.assertEqual(res.stdout, "5h 42% · wk 18%\n")
        snapshot = json.loads(self.limits().read_text(encoding="utf-8"))
        self.assertEqual(list(snapshot), ["five_hour", "seven_day", "updated_at"])
        self.assertEqual(snapshot["five_hour"], {"used_percentage": 42.4, "resets_at": "2025-11-21T19:00:00Z"})
        self.assertEqual(snapshot["seven_day"], {"used_percentage": 18.0, "resets_at": "2025-11-25T08:00:00Z"})
        self.assertRegex(snapshot["updated_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def test_no_rate_limits_keeps_snapshot(self):
        self.run_ok(BOTH)
        before = self.limits().read_bytes()
        res = self.run_ok(json.dumps({"model": {}}))
        self.assertEqual(res.stdout, NO_DATA)
        self.assertEqual(self.limits().read_bytes(), before)

    def test_invalid_json(self):
        res = self.run_ok("not json")
        self.assertEqual(res.stdout, NO_DATA)
        self.assertFalse(self.limits().exists())

    def test_empty_stdin(self):
        res = self.run_ok("")
        self.assertEqual(res.stdout, NO_DATA)
        self.assertFalse(self.limits().exists())

    def test_one_valid_window(self):
        res = self.run_ok(json.dumps({"rate_limits": {
            "five_hour": {"used_percentage": 99.6, "resets_at": 1763751600},
            "seven_day": {"used_percentage": True, "resets_at": 1764057600},
        }}))
        self.assertEqual(res.stdout, "5h 100% · wk --\n")
        snapshot = json.loads(self.limits().read_text(encoding="utf-8"))
        self.assertEqual(snapshot["five_hour"]["resets_at"], "2025-11-21T19:00:00Z")
        self.assertIsNone(snapshot["seven_day"])

    def test_no_temp_files_left(self):
        self.run_ok(BOTH)
        self.run_ok(BOTH)
        names = sorted(p.name for p in self.factory.iterdir())
        self.assertEqual(names, ["bin", "config.json", "jobs", "limits.json"])

    def test_unwritable_folder_still_prints(self):
        self.limits().mkdir()  # os.replace can't put a file over a folder
        res = self.run_ok(BOTH)
        self.assertEqual(res.stdout, "5h 42% · wk 18%\n")
        self.assertFalse([p for p in self.factory.iterdir() if re.match(r"\.limits-", p.name)])


if __name__ == "__main__":
    unittest.main()
