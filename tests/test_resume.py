"""Smoke tests for the automatic restart: arming in factory/bin/statusline and factory/bin/resume.

A fake `claude` goes first on PATH, so no test ever launches the real one.
"""

import json
import os
import signal
import time
from datetime import datetime, timezone
from pathlib import Path

from tests.factory_tree import FactoryTreeTest
from tests.test_statusline import BOTH

WAIT = 30
WAITING_STAGES = ("needs-human", "merged", "needs-info", "rejected")


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def full(five_resets, week_resets=None, week_pct=50):
    return json.dumps({"rate_limits": {
        "five_hour": {"used_percentage": 100, "resets_at": five_resets},
        "seven_day": {"used_percentage": week_pct, "resets_at": week_resets or five_resets + 86400},
    }})


class ResumeTest(FactoryTreeTest):
    def setUp(self):
        super().setUp()
        fake = self.factory.parent / "fakebin"
        fake.mkdir()
        if os.name == "nt":
            (fake / "claude.cmd").write_text(
                "@echo fake-claude args: %*\r\n@echo fake-claude cwd: %CD%\r\n"
                "@if defined CLAUDECODE (echo fake-claude nested) else (echo fake-claude fresh)\r\n")
        else:
            script = fake / "claude"
            script.write_text('#!/bin/sh\necho "fake-claude args: $*"\necho "fake-claude cwd: $(pwd -P)"\n'
                              'if [ -n "$CLAUDECODE" ]; then echo "fake-claude nested"; else echo "fake-claude fresh"; fi\n')
            script.chmod(0o755)
        self.env["PATH"] = str(fake) + os.pathsep + self.env.get("PATH", "")
        self.env["CLAUDECODE"] = "1"
        self.claim = self.factory / "resume.json"
        self.log = self.factory / "resume.log"

    def statusline(self, stdin):
        res = self.run_bin("statusline", input=stdin)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stderr, "")
        return res

    def wait_for_run(self):
        """Wait for the timer to finish its claude run and remove its claim."""
        deadline = time.time() + WAIT
        while time.time() < deadline:
            if not self.claim.exists() and self.log.exists() and "exit code" in self.log.read_text(encoding="utf-8"):
                return self.log.read_text(encoding="utf-8")
            time.sleep(0.2)
        self.fail(f"timer didn't finish in {WAIT}s")

    def assert_fake_ran(self, text):
        self.assertIn("fake-claude args: -p", text)
        self.assertIn("/factory run", text)
        cwd = text.split("fake-claude cwd: ")[1].splitlines()[0].strip()
        self.assertTrue(os.path.samefile(cwd, self.factory.parent), cwd)
        self.assertIn("fake-claude fresh", text)
        self.assertEqual(text.count("fake-claude args"), 1)

    def test_below_limit_with_running_job(self):
        self.make_job("1-a", stage="build")
        res = self.statusline(BOTH)
        self.assertEqual(res.stdout, "5h 42% · wk 18%\n")
        self.assertEqual(sorted(p.name for p in self.factory.iterdir()), ["bin", "config.json", "jobs", "limits.json"])

    def test_arms_and_fires_once(self):
        self.make_job("1-a", stage="build")
        res = self.statusline(full(int(time.time()) - 300))
        self.assertTrue(res.stdout.startswith("5h 100% · wk "), res.stdout)
        text = self.wait_for_run()
        self.assert_fake_ran(text)
        self.assertRegex(text, r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\ntimer started")

    def test_no_running_job_no_arm(self):
        for i, stage in enumerate(WAITING_STAGES, 1):
            self.make_job(f"{i}-a", stage=stage)
        self.statusline(full(int(time.time()) - 300))
        self.assertFalse(self.claim.exists())
        self.assertFalse(self.log.exists())

    def test_no_jobs_no_arm(self):
        self.statusline(full(int(time.time()) - 300))
        self.assertFalse(self.claim.exists())
        self.assertFalse(self.log.exists())

    def test_off_switch_stops_arming(self):
        self.make_job("1-a", stage="build")
        (self.factory / "resume.off").touch()
        self.statusline(full(int(time.time()) - 300))
        self.assertFalse(self.claim.exists())
        self.assertFalse(self.log.exists())

    def test_pending_timer_blocks_second(self):
        self.make_job("1-a", stage="build")
        before = json.dumps({"fires_at": iso(time.time() + 3600), "pid": 999999}) + "\n"
        self.claim.write_text(before, encoding="utf-8")
        self.statusline(full(int(time.time()) - 300))
        self.assertEqual(self.claim.read_text(encoding="utf-8"), before)
        self.assertFalse(self.log.exists())

    def test_stale_claim_is_replaced(self):
        self.make_job("1-a", stage="build")
        self.claim.write_text(json.dumps({"fires_at": iso(time.time() - 25 * 3600), "pid": 999999}), encoding="utf-8")
        self.statusline(full(int(time.time()) - 300))
        self.assert_fake_ran(self.wait_for_run())

    def test_fires_at_later_full_window(self):
        self.make_job("1-a", stage="build")
        five, week = int(time.time()) + 3600, int(time.time()) + 7200
        self.statusline(full(five, week, week_pct=100))
        claim = json.loads(self.claim.read_text(encoding="utf-8"))
        try:
            self.assertEqual(claim["fires_at"], iso(week + 300))
            self.assertIsInstance(claim["pid"], int)
            self.assertGreater(claim["pid"], 0)
        finally:
            os.kill(claim["pid"], signal.SIGTERM)
            time.sleep(0.5)
            self.claim.unlink()

    def test_arming_failure_is_silent(self):
        self.make_job("1-a", stage="build")
        self.claim.mkdir()
        res = self.statusline(full(int(time.time()) - 300))
        self.assertTrue(res.stdout.startswith("5h 100% · wk 50%"), res.stdout)
        self.assertFalse(self.log.exists())

    def test_resume_skips_without_running_job(self):
        self.make_job("1-a", stage="needs-human")
        res = self.run_bin("resume", str(int(time.time())))
        self.assertEqual(res.returncode, 0, res.stderr)
        text = self.log.read_text(encoding="utf-8")
        self.assertIn("skipped: no job in a running stage", text)
        self.assertNotIn("fake-claude", text)

    def test_resume_skips_when_off(self):
        self.make_job("1-a", stage="build")
        (self.factory / "resume.off").touch()
        res = self.run_bin("resume", str(int(time.time())))
        self.assertEqual(res.returncode, 0, res.stderr)
        text = self.log.read_text(encoding="utf-8")
        self.assertIn("skipped: factory/resume.off exists", text)
        self.assertNotIn("fake-claude", text)

    def test_resume_usage(self):
        res = self.run_bin("resume", "--help")
        self.assertEqual(res.returncode, 0)
        self.assertIn("Usage:", res.stdout)
        res = self.run_bin("resume")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("Usage:", res.stderr)
        self.assertFalse(self.log.exists())

    def test_settings_allowlist(self):
        path = Path(__file__).resolve().parents[1] / ".claude" / "settings.json"
        settings = json.loads(path.read_text(encoding="utf-8"))
        allow = settings["permissions"]["allow"]
        self.assertIsInstance(allow, list)
        gh = sorted(rule for rule in allow if rule.startswith("Bash(gh"))
        self.assertEqual(gh, ["Bash(gh issue:*)", "Bash(gh label:*)", "Bash(gh pr:*)"])
        text = path.read_text(encoding="utf-8")
        for bad in ("bypassPermissions", "dangerously", "defaultMode", '"Bash"', "Bash(*)", "statusLine"):
            self.assertNotIn(bad, text)
