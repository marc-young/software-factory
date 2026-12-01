"""Tests for factory/bin/gate: the settings allowance for update branches, rerunning the tests checks.sh names in
FACTORY_FAILED_TESTS, and the FACTORY_CHECKS mode (full for the gate, the merge gate and reruns, fast for --hook)."""

import ast
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.factory_tree import REPO, FactoryTreeTest

COMMIT = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "commit", "-q", "-m"]
OLD_LOG = "# Changelog\n\n## #1: One\n\nText.\n"
NEW_LOG = "# Changelog\n\n## #2: Two\n\n### Applied steps\n\n- allow `Bash(x:*)`\n- gitignore `/x/`\n\n" + OLD_LOG[13:]
SETTINGS = '{\n  "permissions": {\n    "allow": [\n      "Bash(git:*)"\n    ]\n  }\n}\n'
ADDED = SETTINGS.replace('"Bash(git:*)"', '"Bash(git:*)",\n      "Bash(x:*)"')
NAMES_T1 = 'echo checks output; echo "FAIL T1: boom"; echo T1 > "$FACTORY_FAILED_TESTS"; exit 1\n'


class GateAllowanceTest(FactoryTreeTest):
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.up = Path(tmp.name) / "upstream"
        self.up.mkdir()
        self.up_git("init", "-q", "-b", "main")
        self.old = self.up_commit(OLD_LOG)
        self.new = self.up_commit(NEW_LOG)
        self.write_local_config({"upstream_url": str(self.up)})
        (self.factory / "checks.sh").write_text("exit 0\n", encoding="utf-8")
        self.repo = self.factory.parent

    def up_git(self, *args):
        return subprocess.run(["git", *args], cwd=self.up, capture_output=True, text=True, check=True).stdout

    def up_commit(self, changelog):
        (self.up / "CHANGELOG.md").write_text(changelog, encoding="utf-8")
        self.up_git("add", "CHANGELOG.md")
        self.up_git(*COMMIT, "change")
        return self.up_git("rev-parse", "HEAD").strip()

    def write(self, path, text):
        f = self.repo / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
        self.git("add", path)

    def branch(self, settings, upstream=None, base_settings=SETTINGS):
        """A base commit (origin/main) with factory/UPSTREAM at the old upstream commit, then a branch commit that
        writes .claude/settings.json and, if given, factory/UPSTREAM."""
        self.init_repo()
        self.write("factory/UPSTREAM", self.old + "\n")
        if base_settings is not None:
            self.write(".claude/settings.json", base_settings)
        self.git(*COMMIT, "base")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.write(".claude/settings.json", settings)
        if upstream:
            self.write("factory/UPSTREAM", upstream + "\n")
        self.git(*COMMIT, "update")

    def gate(self, *args):
        if not (self.jobs / "001-fixture").exists():
            self.make_job("001-fixture", stage="gate", round=1)
            job_json = self.jobs / "001-fixture" / "job.json"
            job = json.loads(job_json.read_text(encoding="utf-8"))
            job["worktree"] = str(self.repo)
            job_json.write_text(json.dumps(job), encoding="utf-8")
            (self.jobs / "001-fixture" / "round-1").mkdir()
        res = self.run_bin("gate", "001-fixture", *args)
        name = "merge-checks" if args else "checks"
        return res, (self.jobs / "001-fixture" / "round-1" / f"{name}.md").read_text(encoding="utf-8")

    def assert_refused(self, res, checks, reason):
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertTrue(checks.startswith("GATE: FAIL"), checks)
        self.assertIn("- M .claude/settings.json (not only upstream's applied steps: ", checks)
        self.assertIn(reason, checks)
        self.assertNotIn("allowed:", checks)

    def test_upstream_applied_step_passes(self):
        self.branch(ADDED, self.new)
        for args in ((), ("--merge",)):
            with self.subTest(args=args):
                res, checks = self.gate(*args)
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr + checks)
                self.assertTrue(checks.startswith("GATE: PASS"), checks)
                self.assertIn("## Protected paths\n- allowed: .claude/settings.json adds `Bash(x:*)` (applied steps "
                              f"from upstream {self.new[:7]})\n", checks)

    def test_settings_added_with_only_applied_step_passes(self):
        self.branch('{"permissions": {"allow": ["Bash(x:*)"]}}\n', self.new, base_settings=None)
        res, checks = self.gate()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr + checks)
        self.assertIn("- allowed: .claude/settings.json adds `Bash(x:*)`", checks)

    def test_extra_allow_entry_fails(self):
        self.branch(ADDED.replace('"Bash(x:*)"', '"Bash(x:*)",\n      "Bash(evil:*)"'), self.new)
        self.assert_refused(*self.gate(), '"Bash(evil:*)" is not an applied step of upstream')

    def test_other_settings_change_fails(self):
        self.branch(ADDED.replace('"permissions"', '"env": {"A": "1"},\n  "permissions"'), self.new)
        self.assert_refused(*self.gate(), "changes more than permissions.allow")

    def test_reordered_allow_fails(self):
        self.branch(SETTINGS.replace('"Bash(git:*)"', '"Bash(x:*)",\n      "Bash(git:*)"'), self.new)
        self.assert_refused(*self.gate(), "existing permissions.allow entries changed")

    def test_duplicate_key_fails(self):
        self.branch(ADDED.replace('"permissions"', '"permissions": {},\n  "permissions"'), self.new)
        self.assert_refused(*self.gate(), "duplicate key")

    def test_forged_upstream_fails(self):
        # A commit that isn't on upstream's main, with its own CHANGELOG, present in the project's object store.
        self.up_git("checkout", "-q", "-b", "forged", self.old)
        forged = self.up_commit(NEW_LOG.replace("Bash(x:*)", "Bash(evil:*)"))
        self.up_git("checkout", "-q", "main")
        self.branch(SETTINGS.replace('"Bash(git:*)"', '"Bash(git:*)",\n      "Bash(evil:*)"'), forged)
        self.git("fetch", "-q", str(self.up), "forged")
        self.assert_refused(*self.gate(), f"factory/UPSTREAM {forged[:7]} is not on upstream's main")

    def test_unreachable_upstream_fails(self):
        self.branch(ADDED, self.new)
        self.git("fetch", "-q", str(self.up), "main")
        self.write_local_config({"upstream_url": str(self.repo / "missing")})
        self.assert_refused(*self.gate(), "can't fetch main from upstream")

    def test_short_new_upstream_fails(self):
        self.branch(ADDED, self.new[:12])
        self.assert_refused(*self.gate(), "not a full 40 character hex sha")

    def test_settings_change_without_upstream_move_fails_as_before(self):
        self.branch(ADDED)
        res, checks = self.gate()
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertTrue(checks.startswith("GATE: FAIL"), checks)
        self.assertIn("## Protected paths\n- M .claude/settings.json\n\n", checks)
        self.assertFalse((self.repo / ".git" / "FETCH_HEAD").exists())

    def test_upstream_url_mirrors_update(self):
        def constant(path, name):
            module = ast.parse((REPO / path).read_text(encoding="utf-8"))
            for node in module.body:
                if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == name for t in node.targets):
                    return ast.literal_eval(node.value)
            self.fail(f"{name} not found in {path}")

        self.assertEqual(constant("factory/bin/gate", "UPSTREAM_URL"), constant("factory/bin/update", "UPSTREAM_URL"))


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

    # FACTORY_CHECKS: full for the gate, the merge gate and reruns, fast for --hook, whatever the caller set.
    def seen_mode(self):
        return (self.repo / "mode").read_text(encoding="utf-8").split()

    def test_gate_runs_full_checks(self):
        self.env["FACTORY_CHECKS"] = "fast"
        self.script("checks.sh", f'echo "$FACTORY_CHECKS" > "{self.tmp_path("mode")}"; exit 0\n')
        res = self.gate()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.seen_mode(), ["full"])

    def test_merge_gate_runs_full_checks(self):
        self.env["FACTORY_CHECKS"] = "fast"
        self.script("checks.sh", f'echo "$FACTORY_CHECKS" > "{self.tmp_path("mode")}"; exit 0\n')
        res = self.gate("--merge")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.seen_mode(), ["full"])

    def test_rerun_runs_full_checks(self):
        self.env["FACTORY_CHECKS"] = "fast"
        self.script("checks.sh", NAMES_T1)
        self.script("rerun.sh", f'echo "$FACTORY_CHECKS" >> "{self.tmp_path("mode")}"; exit 0\n')
        res = self.gate()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.seen_mode(), ["full"])

    def hook(self, checks):
        self.env["FACTORY_CHECKS"] = "full"
        self.script("checks.sh", f'echo "$FACTORY_CHECKS" > "{self.tmp_path("mode")}"; {checks}\n')
        transcript = self.repo / "transcript.jsonl"
        first = {"message": {"role": "user", "content": "Job: 001-fixture. Job folder: x/."}}
        transcript.write_text(json.dumps(first) + "\n", encoding="utf-8")
        event = {"stop_hook_active": False, "agent_transcript_path": str(transcript)}
        return self.run_bin("gate", "--hook", input=json.dumps(event))

    def test_hook_runs_fast_checks(self):
        res = self.hook("exit 0")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.seen_mode(), ["fast"])

    def test_hook_fast_failure_still_nudges(self):
        res = self.hook("exit 1")
        self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
        self.assertIn("The gate will reject this build.", res.stderr)
        self.assertEqual(self.seen_mode(), ["fast"])

    # gate_checks_mode "auto": the gate and the merge gate remove FACTORY_CHECKS; --hook and reruns keep theirs.
    def unset_mode_checks(self):
        self.env["FACTORY_CHECKS"] = "fast"
        self.script("checks.sh", f'echo "${{FACTORY_CHECKS-unset}}" > "{self.tmp_path("mode")}"; exit 0\n')

    def test_auto_gate_leaves_mode_unset(self):
        self.write_local_config({"gate_checks_mode": "auto"})
        self.unset_mode_checks()
        res = self.gate()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.seen_mode(), ["unset"])

    def test_auto_merge_gate_leaves_mode_unset(self):
        self.write_local_config({"gate_checks_mode": "auto"})
        self.unset_mode_checks()
        res = self.gate("--merge")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.seen_mode(), ["unset"])

    def test_auto_hook_runs_fast_checks(self):
        self.write_local_config({"gate_checks_mode": "auto"})
        res = self.hook("exit 0")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.seen_mode(), ["fast"])

    def test_auto_rerun_runs_full_checks(self):
        self.write_local_config({"gate_checks_mode": "auto"})
        self.env["FACTORY_CHECKS"] = "fast"
        self.script("checks.sh", NAMES_T1)
        self.script("rerun.sh", f'echo "$FACTORY_CHECKS" >> "{self.tmp_path("mode")}"; exit 0\n')
        res = self.gate()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.seen_mode(), ["full"])

    def test_explicit_full_gate_runs_full_checks(self):
        self.write_local_config({"gate_checks_mode": "full"})
        self.unset_mode_checks()
        res = self.gate()
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.seen_mode(), ["full"])

    def assert_bad_mode(self, res):
        self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
        for word in ("gate_checks_mode", "full", "auto"):
            self.assertIn(word, res.stderr)
        self.assertFalse((self.repo / "mode").exists())

    def test_invalid_mode_fails_the_gate(self):
        for value in ("fast", "Auto", 1, None, ["auto"], {"mode": "auto"}):
            with self.subTest(value=value):
                self.write_local_config({"gate_checks_mode": value})
                self.unset_mode_checks()
                self.assert_bad_mode(self.gate())
                self.assert_bad_mode(self.gate("--merge"))

    def test_invalid_mode_fails_the_hook(self):
        for value in ("fast", 1):
            with self.subTest(value=value):
                self.write_local_config({"gate_checks_mode": value})
                self.assert_bad_mode(self.hook("exit 0"))


if __name__ == "__main__":
    unittest.main()
