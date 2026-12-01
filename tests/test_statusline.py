"""Smoke tests for factory/bin/statusline."""

import json
import re
import time
import unittest

from tests.factory_tree import FactoryTreeTest

BOTH = json.dumps({"rate_limits": {
    "five_hour": {"used_percentage": 42.4, "resets_at": 1763751600},
    "seven_day": {"used_percentage": 18, "resets_at": 1764057600},
}})
NO_DATA = "5h -- · wk --\n"
HOUR = 3600


def session(five=None, week=None):
    """Session JSON; five and week are (used_percentage, seconds from now to the reset)."""
    now = int(time.time())
    win = lambda w: {"used_percentage": w[0], "resets_at": now + w[1]} if w else None
    return json.dumps({"rate_limits": {"five_hour": win(five), "seven_day": win(week)}})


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


class StatuslineMergeTest(FactoryTreeTest):
    """Several sessions write one limits.json, and an idle one sends old figures."""

    def limits(self):
        return self.factory / "limits.json"

    def snapshot(self):
        return json.loads(self.limits().read_text(encoding="utf-8"))

    def run_ok(self, stdin):
        res = self.run_bin("statusline", input=stdin)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stderr, "")
        return res

    def test_lower_use_in_same_window_is_ignored(self):
        self.run_ok(session(five=(36, 2 * HOUR), week=(29, 72 * HOUR)))
        before = self.limits().read_bytes()
        res = self.run_ok(session(week=(18, 72 * HOUR + 60)))
        self.assertEqual(res.stdout, "5h 36% · wk 29%\n")
        self.assertEqual(self.limits().read_bytes(), before)

    def test_higher_use_in_same_window_wins(self):
        self.run_ok(session(five=(36, 2 * HOUR), week=(29, 72 * HOUR)))
        res = self.run_ok(session(five=(40, 2 * HOUR), week=(29, 72 * HOUR)))
        self.assertEqual(res.stdout, "5h 40% · wk 29%\n")
        self.assertEqual(self.snapshot()["five_hour"]["used_percentage"], 40.0)

    def test_window_that_has_reset_is_ignored(self):
        self.run_ok(session(five=(5, 4 * HOUR), week=(29, 72 * HOUR)))
        res = self.run_ok(session(five=(90, -HOUR), week=(29, 72 * HOUR)))
        self.assertEqual(res.stdout, "5h 5% · wk 29%\n")
        self.assertEqual(self.snapshot()["five_hour"]["used_percentage"], 5.0)

    def test_new_window_replaces_one_that_has_reset(self):
        self.run_ok(session(five=(90, 1), week=(29, 72 * HOUR)))
        time.sleep(1.1)
        res = self.run_ok(session(five=(3, 5 * HOUR), week=(29, 72 * HOUR)))
        self.assertEqual(res.stdout, "5h 3% · wk 29%\n")

    def test_later_window_wins_over_higher_use(self):
        self.run_ok(session(five=(90, 2 * HOUR)))
        res = self.run_ok(session(five=(3, 7 * HOUR)))
        self.assertEqual(res.stdout, "5h 3% · wk --\n")

    def test_missing_window_keeps_saved_one(self):
        self.run_ok(session(five=(36, 2 * HOUR), week=(29, 72 * HOUR)))
        res = self.run_ok(session(week=(30, 72 * HOUR)))
        self.assertEqual(res.stdout, "5h 36% · wk 30%\n")
        self.assertEqual(self.snapshot()["five_hour"]["used_percentage"], 36.0)

    def test_missing_window_drops_saved_one_that_has_reset(self):
        self.run_ok(session(five=(36, 1), week=(29, 72 * HOUR)))
        time.sleep(1.1)
        res = self.run_ok(session(week=(30, 72 * HOUR)))
        self.assertEqual(res.stdout, "5h -- · wk 30%\n")
        self.assertIsNone(self.snapshot()["five_hour"])

    def test_bad_saved_file_is_replaced(self):
        for bad in ("not json", "[]", '{"five_hour": {"used_percentage": 50, "resets_at": "soon"}}'):
            with self.subTest(bad=bad):
                self.limits().write_text(bad, encoding="utf-8")
                res = self.run_ok(session(five=(36, 2 * HOUR)))
                self.assertEqual(res.stdout, "5h 36% · wk --\n")
                self.assertEqual(self.snapshot()["five_hour"]["used_percentage"], 36.0)


if __name__ == "__main__":
    unittest.main()
