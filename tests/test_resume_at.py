"""Smoke tests for factory/bin/resume-at."""

import json
import unittest
from datetime import datetime, timezone

from tests.factory_tree import FactoryTreeTest

NOW = 1763740800  # 2025-11-21T16:00:00Z
HOUR = 60 * 60
NO_SNAPSHOT = "no usable rate-limit snapshot in factory/limits.json; 5 hours from now"
PASSED = "the snapshot's resets have passed; 5 hours from now"


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def win(pct, resets):
    return {"used_percentage": pct, "resets_at": iso(resets)}


def line(when, reason):
    at = datetime.fromtimestamp(when)
    return f"{at.minute} {at.hour} {at.day} {at.month} *\t{at:%Y-%m-%d %H:%M}\t{reason}\n"


class ResumeAtTest(FactoryTreeTest):
    def setUp(self):
        super().setUp()
        self.env["FACTORY_NOW"] = str(NOW)

    def write(self, text):
        (self.factory / "limits.json").write_text(text, encoding="utf-8")

    def snapshot(self, five_hour=None, seven_day=None):
        self.write(json.dumps({"five_hour": five_hour, "seven_day": seven_day, "updated_at": iso(NOW)}))

    def assert_prints(self, expected):
        res = self.run_bin("resume-at")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stderr, "")
        self.assertEqual(res.stdout, expected)

    def test_weekly_full_beats_five_hour(self):
        self.snapshot(win(40.0, NOW + HOUR), win(97.0, NOW + 50 * HOUR))
        self.assert_prints(line(NOW + 50 * HOUR + 180, "7-day window at 97%; its reset"))

    def test_weekly_exactly_95(self):
        self.snapshot(win(40.0, NOW + HOUR), win(95, NOW + 50 * HOUR))
        self.assert_prints(line(NOW + 50 * HOUR + 180, "7-day window at 95%; its reset"))

    def test_weekly_under_95_uses_five_hour(self):
        self.snapshot(win(100.0, NOW + 2 * HOUR), win(94.6, NOW + 50 * HOUR))
        self.assert_prints(line(NOW + 2 * HOUR + 180, "5-hour window at 100%; its reset"))

    def test_only_five_hour(self):
        self.snapshot(win(87.4, NOW + 3 * HOUR), None)
        self.assert_prints(line(NOW + 3 * HOUR + 180, "5-hour window at 87%; its reset"))

    def test_weekly_full_but_reset_passed(self):
        self.snapshot(win(60.0, NOW + HOUR), win(99.0, NOW - HOUR))
        self.assert_prints(line(NOW + HOUR + 180, "5-hour window at 60%; its reset"))

    def test_missing_file(self):
        self.assert_prints(line(NOW + 5 * HOUR, NO_SNAPSHOT))

    def test_invalid_json(self):
        self.write("not json")
        self.assert_prints(line(NOW + 5 * HOUR, NO_SNAPSHOT))

    def test_not_an_object(self):
        self.write("[1, 2]")
        self.assert_prints(line(NOW + 5 * HOUR, NO_SNAPSHOT))

    def test_both_windows_null(self):
        self.snapshot(None, None)
        self.assert_prints(line(NOW + 5 * HOUR, NO_SNAPSHOT))

    def test_both_windows_malformed(self):
        self.snapshot({"used_percentage": True, "resets_at": iso(NOW + HOUR)},
                      {"used_percentage": 97, "resets_at": NOW + 50 * HOUR})
        self.assert_prints(line(NOW + 5 * HOUR, NO_SNAPSHOT))

    def test_resets_passed(self):
        self.snapshot(win(100.0, NOW - HOUR), win(50.0, NOW - 2 * HOUR))
        self.assert_prints(line(NOW + 5 * HOUR, PASSED))

    def test_any_argument(self):
        res = self.run_bin("resume-at", "x")
        self.assertEqual(res.returncode, 1)
        self.assertEqual(res.stdout, "")
        self.assertEqual(res.stderr.strip(), "usage: resume-at")


if __name__ == "__main__":
    unittest.main()
