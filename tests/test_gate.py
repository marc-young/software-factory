"""Tests for factory/bin/gate's allowance for upstream's applied steps in .claude/settings.json."""

import ast
import json
import subprocess
import tempfile
from pathlib import Path

from tests.factory_tree import REPO, FactoryTreeTest

COMMIT = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "commit", "-q", "-m"]
OLD_LOG = "# Changelog\n\n## #1: One\n\nText.\n"
NEW_LOG = "# Changelog\n\n## #2: Two\n\n### Applied steps\n\n- allow `Bash(x:*)`\n- gitignore `/x/`\n\n" + OLD_LOG[13:]
SETTINGS = '{\n  "permissions": {\n    "allow": [\n      "Bash(git:*)"\n    ]\n  }\n}\n'
ADDED = SETTINGS.replace('"Bash(git:*)"', '"Bash(git:*)",\n      "Bash(x:*)"')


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
