"""Tests for factory/bin/gate: rerunning the tests checks.sh names in FACTORY_FAILED_TESTS."""

import json
import unittest
from pathlib import Path

from tests.factory_tree import FactoryTreeTest

COMMIT = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "commit", "-q", "-m"]
NAMES_T1 = 'echo checks output; echo "FAIL T1: boom"; echo T1 > "$FACTORY_FAILED_TESTS"; exit 1\n'


class GateRerunTest(FactoryTreeTest):
    def setUp(self):
        super().setUp()
        self.repo = self.factory.parent
        self.init_repo()
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.make_job("001-fixture", stage="gate", round=1)
        job_json = self.jobs / "001-fixture" / "job.json"
        job = json.loads(job_json.read_text(encoding="utf-8"))
        job["worktree"] = str(self.repo)
        job["agents"] = {"reviewers": {"code": "sonnet"}}
        job_json.write_text(json.dumps(job), encoding="utf-8")
        self.round = self.jobs / "001-fixture" / "round-1"
        self.round.mkdir()

    def script(self, name, text):
        # Bytes, so Windows doesn't turn \n into \r\n, which bash would choke on.
        (self.factory / name).write_bytes(text.encode("utf-8"))

    def tmp_path(self, name):
        return (self.repo / name).as_posix()

    def gate(self, *args):
        return self.run_bin("gate", "001-fixture", *args)

    def checks_md(self, name="checks.md"):
        return (self.round / name).read_text(encoding="utf-8")

    def test_flaky_pass(self):
        self.script("checks.sh", NAMES_T1)
        self.script("rerun.sh", 'echo "rerun output $1"; exit 0\n')
        res = self.gate()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertTrue(res.stdout.startswith("GATE: PASS (flaky: T1"), res.stdout)
        self.assertIn("001-fixture round 1, checks.sh exit 1", res.stdout)
        head = self.git("rev-parse", "HEAD").stdout.strip()
        checks = self.checks_md()
        self.assertTrue(checks.startswith(f'GATE: PASS\nCOMMIT: {head}\nFLAKY: ["T1"]\n'), checks)
        reruns = checks.split("## Reruns", 1)[1].split("## checks.sh")[0]
        self.assertIn("`T1`: passed on rerun 1. First failure: FAIL T1: boom", reruns)
        self.assertIn("- Rerun 1: exit 0", reruns)
        log = (self.round / "checks.log").read_text(encoding="utf-8")
        self.assertIn("checks output", log)
        self.assertIn("===== rerun 1: T1 =====\nrerun output T1", log)
        res = self.run_bin("job", "advance", "001-fixture", "review")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        job = self.read_job("001-fixture")
        self.assertEqual((job["stage"], job["round"]), ("review", 1))

    def test_still_failing(self):
        self.script("checks.sh", NAMES_T1)
        self.script("rerun.sh", 'echo T1 > "$FACTORY_FAILED_TESTS"; exit 1\n')
        res = self.gate()
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertTrue(res.stdout.startswith("GATE: FAIL"), res.stdout)
        checks = self.checks_md()
        self.assertTrue(checks.startswith("GATE: FAIL\n"), checks)
        self.assertNotIn("FLAKY:", checks)
        self.assertIn("`T1`: still failing after 2 reruns", checks)
        self.assertIn("- Rerun 2: exit 1", checks)

    def test_rerun_that_fails_naming_nothing_fails(self):
        self.script("checks.sh", NAMES_T1)
        self.script("rerun.sh", "exit 1\n")
        res = self.gate()
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        checks = self.checks_md()
        self.assertTrue(checks.startswith("GATE: FAIL\n"), checks)
        self.assertNotIn("FLAKY:", checks)
        self.assertIn("`T1`: still failing after 2 reruns", checks)

    def test_rerun_naming_other_tests_passes_nothing(self):
        self.script("checks.sh", NAMES_T1)
        self.script("rerun.sh", 'echo T9 > "$FACTORY_FAILED_TESTS"; exit 0\n')
        res = self.gate()
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("`T1`: still failing after 2 reruns", self.checks_md())

    def test_passes_on_second_rerun(self):
        self.script("checks.sh", 'printf "T1\\nT2\\n\\n T1 \\n" > "$FACTORY_FAILED_TESTS"; exit 1\n')
        marker = self.tmp_path("marker")
        # Attempt 1: T2 passes, T1 fails. Attempt 2: T1 passes.
        self.script("rerun.sh", f'echo "args: $*"\nif [ -f "{marker}" ]; then exit 0; fi\n'
                                f'touch "{marker}"; echo T1 > "$FACTORY_FAILED_TESTS"; exit 1\n')
        res = self.gate()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertTrue(res.stdout.startswith("GATE: PASS (flaky: T1, T2;"), res.stdout)
        checks = self.checks_md()
        self.assertIn('FLAKY: ["T1", "T2"]\n', checks)
        self.assertIn("`T1`: passed on rerun 2. First failure: (not in the log)", checks)
        self.assertIn("`T2`: passed on rerun 1", checks)
        self.assertRegex(checks, r"- Rerun 2: exit 0 in \d+s, tests: `T1`\n")
        log = (self.round / "checks.log").read_text(encoding="utf-8")
        self.assertIn("===== rerun 1: T1, T2 =====\nargs: T1 T2", log)
        self.assertIn("===== rerun 2: T1 =====\nargs: T1", log)

    def test_merge_gate_reruns(self):
        self.script("checks.sh", NAMES_T1)
        self.script("rerun.sh", "exit 0\n")
        res = self.gate("--merge")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn('FLAKY: ["T1"]', self.checks_md("merge-checks.md"))
        self.assertIn("===== rerun 1: T1 =====", (self.round / "merge-checks.log").read_text(encoding="utf-8"))
        self.assertFalse((self.round / "checks.md").exists())

    def test_too_many_names_skips_reruns(self):
        self.script("checks.sh", 'for i in $(seq 1 21); do echo "T$i"; done > "$FACTORY_FAILED_TESTS"; exit 1\n')
        marker = self.tmp_path("ran")
        self.script("rerun.sh", f'touch "{marker}"; exit 0\n')
        res = self.gate()
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        checks = self.checks_md()
        self.assertIn("## Reruns\nSkipped the reruns: 21 tests failed", checks)
        self.assertNotIn("FLAKY:", checks)
        self.assertFalse((self.repo / "ran").exists())

    def test_no_hook(self):
        self.script("checks.sh", NAMES_T1)
        before = self.gate()
        self.assertEqual(before.returncode, 1, before.stdout + before.stderr)
        checks = self.checks_md()
        self.assertNotIn("## Reruns", checks)
        self.assertNotIn("FLAKY:", checks)
        self.assertNotIn("rerun", before.stdout)

    def test_no_names_runs_no_hook(self):
        self.script("checks.sh", "exit 1\n")
        marker = self.tmp_path("ran")
        self.script("rerun.sh", f'touch "{marker}"; exit 0\n')
        res = self.gate()
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        checks = self.checks_md()
        self.assertNotIn("## Reruns", checks)
        self.assertNotIn("FLAKY:", checks)
        self.assertFalse((self.repo / "ran").exists())

    def test_passing_checks_with_hook(self):
        self.script("checks.sh", "exit 0\n")
        self.script("rerun.sh", "exit 0\n")
        res = self.gate()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertTrue(res.stdout.startswith("GATE: PASS (001-fixture"), res.stdout)
        checks = self.checks_md()
        self.assertNotIn("## Reruns", checks)
        self.assertNotIn("FLAKY:", checks)

    def branch_writes_rerun_sh(self, base_text):
        """Commit factory/rerun.sh after origin/main, over base_text (None: no file on the base)."""
        rerun = self.factory / "rerun.sh"
        if base_text is not None:
            rerun.write_bytes(base_text.encode("utf-8"))
            self.git("add", "factory/rerun.sh")
            self.git(*COMMIT, "add rerun.sh")
            self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        marker = self.tmp_path("ran")
        rerun.write_bytes(f'touch "{marker}"; exit 0\n'.encode("utf-8"))
        self.git("add", "factory/rerun.sh")
        self.git(*COMMIT, "write rerun.sh")
        self.script("checks.sh", NAMES_T1)
        res = self.gate()
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        checks = self.checks_md()
        self.assertTrue(checks.startswith("GATE: FAIL\n"), checks)
        self.assertNotIn("## Reruns", checks)
        self.assertFalse((self.repo / "ran").exists())
        return checks

    def test_branch_adds_rerun_sh(self):
        self.assertIn("- A factory/rerun.sh", self.branch_writes_rerun_sh(None))

    def test_branch_modifies_rerun_sh(self):
        self.assertIn("- M factory/rerun.sh", self.branch_writes_rerun_sh("exit 1\n"))

    def test_name_reaches_rerun_sh_as_one_argument(self):
        name = "a b;$(x) 'q' \"d\" `y` *"
        self.script("checks.sh", 'cat > "$FACTORY_FAILED_TESTS" <<\'EOF\'\n' + name + "\nEOF\nexit 1\n")
        out = self.tmp_path("arg.txt")
        self.script("rerun.sh", f'printf "%s|%s" "$#" "$1" > "{out}"; exit 0\n')
        res = self.gate()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual((self.repo / "arg.txt").read_text(encoding="utf-8"), f"1|{name}")
        self.assertIn(f"FLAKY: {json.dumps([name])}\n", self.checks_md())

    def test_failed_tests_file_is_fresh_and_removed(self):
        seen = self.tmp_path("seen")
        self.script("checks.sh", f'echo "$FACTORY_FAILED_TESTS" > "{seen}"; test ! -s "$FACTORY_FAILED_TESTS" '
                                 f'&& echo T1 > "$FACTORY_FAILED_TESTS"; exit 1\n')
        self.script("rerun.sh", f'echo "$FACTORY_FAILED_TESTS" >> "{seen}"; exit 0\n')
        res = self.gate()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        first, second = (self.repo / "seen").read_text(encoding="utf-8").split()
        self.assertNotEqual(first, second)
        self.assertNotIn(self.repo.as_posix(), first)
        self.assertFalse(Path(first).exists())
        self.assertFalse(Path(second).exists())


if __name__ == "__main__":
    unittest.main()
