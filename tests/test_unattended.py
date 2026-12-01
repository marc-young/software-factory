"""Smoke tests for factory/bin/unattended."""

import json
import os
import subprocess
import sys
import tempfile
import unittest

from tests.factory_tree import FactoryTreeTest

MARKER = "stub claude ran"
STARTED = "2026-11-30T10:00:00Z"


class UnattendedTest(FactoryTreeTest):
    def setUp(self):
        super().setUp()
        self.init_repo()
        self.git("branch", "-M", "main")
        origin = tempfile.TemporaryDirectory()
        self.addCleanup(origin.cleanup)
        bare = os.path.join(origin.name, "origin.git")
        subprocess.run(["git", "clone", "-q", "--bare", str(self.factory.parent), bare],
                       capture_output=True, check=True)
        self.git("remote", "add", "origin", bare)
        self.logs = self.factory / "logs"
        self.lock = self.logs / "unattended.lock"
        self.ran = self.factory.parent / "claude-ran"
        self.stub_claude(0)

    def stub_claude(self, code):
        """A stand-in `claude` through FACTORY_CLAUDE: prints MARKER and its args, records it ran, exits `code`."""
        script = self.factory.parent / "claude.py"
        script.write_text(
            "import sys\n"
            f"print({MARKER!r}, sys.argv[1:])\n"
            f"open({str(self.ran)!r}, 'w').close()\n"
            f"sys.exit({code})\n", encoding="utf-8")
        self.env["FACTORY_CLAUDE"] = str(script)

    def write_lock(self, pid):
        self.logs.mkdir()
        self.lock.write_text(json.dumps({"pid": pid, "started": STARTED}), encoding="utf-8")

    def log_files(self):
        return sorted(self.logs.glob("unattended-*.log"))

    def log_text(self):
        files = self.log_files()
        self.assertEqual(len(files), 1)
        return files[0].read_text(encoding="utf-8")

    def test_live_lock_refuses(self):
        self.write_lock(os.getpid())
        before = self.lock.read_text(encoding="utf-8")
        res = self.run_bin("unattended")
        self.assertEqual(res.returncode, 1)
        self.assertIn(f"pid {os.getpid()}", res.stderr)
        self.assertIn(STARTED, res.stderr)
        self.assertFalse(self.ran.exists())
        self.assertEqual(self.lock.read_text(encoding="utf-8"), before)
        self.assertEqual(self.log_files(), [])

    def test_stale_lock_replaced(self):
        dead = subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"],
                              capture_output=True, text=True, check=True)
        pid = int(dead.stdout)
        self.write_lock(pid)
        res = self.run_bin("unattended")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn(f"replaced a stale lock (pid {pid})", res.stdout)
        self.assertIn(f"replaced a stale lock (pid {pid})", self.log_text())
        self.assertTrue(self.ran.exists())
        self.assertFalse(self.lock.exists())

    def test_unreadable_lock_replaced(self):
        self.logs.mkdir()
        self.lock.write_text("not json", encoding="utf-8")
        res = self.run_bin("unattended")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("replaced a stale lock (pid unreadable)", res.stdout)
        self.assertTrue(self.ran.exists())
        self.assertFalse(self.lock.exists())

    def test_successful_run(self):
        res = self.run_bin("unattended")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertTrue(self.ran.exists())
        text = self.log_text()
        self.assertIn(f"{MARKER} ['-p', '/factory run']", text)
        self.assertIn("git pull --ff-only origin main", text)
        self.assertIn("exit 0", text)
        self.assertFalse(self.lock.exists())

    def test_failed_run(self):
        self.stub_claude(3)
        res = self.run_bin("unattended")
        self.assertEqual(res.returncode, 3, res.stdout + res.stderr)
        self.assertTrue(self.ran.exists())
        self.assertIn("exit 3", self.log_text())
        self.assertFalse(self.lock.exists())

    def test_failed_pull(self):
        self.git("remote", "remove", "origin")
        res = self.run_bin("unattended")
        self.assertNotEqual(res.returncode, 0)
        self.assertFalse(self.ran.exists())
        self.assertIn("git pull failed", self.log_text())
        self.assertFalse(self.lock.exists())

    def test_wrong_branch(self):
        self.git("checkout", "-q", "-b", "other")
        res = self.run_bin("unattended")
        self.assertEqual(res.returncode, 1)
        self.assertFalse(self.ran.exists())
        self.assertIn("the main checkout is on 'other', not 'main'; no run", self.log_text())
        self.assertFalse(self.lock.exists())

    def test_off_switch(self):
        (self.factory / "resume.off").touch()
        res = self.run_bin("unattended")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertFalse(self.ran.exists())
        self.assertIn("factory/resume.off is set; no run", self.log_text())
        self.assertFalse(self.lock.exists())

    def test_any_argument(self):
        res = self.run_bin("unattended", "x")
        self.assertEqual(res.returncode, 1)
        self.assertEqual(res.stderr.strip(), "usage: unattended")
        self.assertFalse(self.ran.exists())


if __name__ == "__main__":
    unittest.main()
