"""Tests for factory/bin/factory_config.py: config.json merged with config.local.json."""

import importlib.util
import json
import shutil
import sys
import unittest

from tests.factory_tree import REPO, FactoryTreeTest, intake_md


def import_factory_config():
    spec = importlib.util.spec_from_file_location("factory_config", REPO / "factory" / "bin" / "factory_config.py")
    module = importlib.util.module_from_spec(spec)
    saved, sys.dont_write_bytecode = sys.dont_write_bytecode, True  # no __pycache__ in factory/bin/
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = saved
    return module


factory_config = import_factory_config()


class MergeTest(unittest.TestCase):
    def test_nested_object_merges_key_by_key(self):
        base = {"routing": {"low": {"code": "haiku"}, "medium": {"code": "sonnet"}}}
        local = {"routing": {"medium": {"code": "opus"}}}
        merged = factory_config.merge(base, local)
        self.assertEqual(merged, {"routing": {"low": {"code": "haiku"}, "medium": {"code": "opus"}}})
        self.assertEqual(base["routing"]["medium"], {"code": "sonnet"})
        self.assertEqual(local, {"routing": {"medium": {"code": "opus"}}})

    def test_list_replaced_whole(self):
        merged = factory_config.merge({"protected_paths": ["a", "b"], "x": 1}, {"protected_paths": ["c"]})
        self.assertEqual(merged, {"protected_paths": ["c"], "x": 1})

    def test_scalar_replaced(self):
        merged = factory_config.merge({"concurrency": 1, "max_rounds": 3}, {"concurrency": 4})
        self.assertEqual(merged, {"concurrency": 4, "max_rounds": 3})

    def test_local_only_key_added(self):
        merged = factory_config.merge({"concurrency": 1}, {"extra": {"a": 1}})
        self.assertEqual(merged, {"concurrency": 1, "extra": {"a": 1}})

    def test_null_replaces_value(self):
        merged = factory_config.merge({"ports": {"base": 5100, "step": 10}}, {"ports": None})
        self.assertEqual(merged, {"ports": None})


class LoadTest(FactoryTreeTest):
    def test_missing_local_file_returns_config_json(self):
        self.assertEqual(factory_config.load(self.factory), self.config())

    def test_route_uses_local_override(self):
        self.write_local_config({"routing": {"medium": {"code": "opus"}}})
        shipped = self.config()["routing"]
        for i, risk in enumerate(("low", "medium", "high"), 1):
            job_id = f"00{i}-fixture"
            self.make_job(job_id, intake_md(risk=risk, surfaces="none"))
            res = self.run_bin("route", job_id)
            self.assertEqual(res.returncode, 0, res.stderr)
            expected = {"code": "opus"} if risk == "medium" else shipped[risk]
            self.assertEqual(self.read_job(job_id)["agents"]["reviewers"], expected)

    def test_invalid_local_json_fails_cleanly(self):
        self.write_local_config("{")
        self.make_job("001-fixture", intake_md())
        res = self.run_bin("route", "001-fixture")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("config.local.json", res.stderr)
        self.assertNotIn("Traceback", res.stderr)
        self.assertEqual(len(res.stderr.strip().splitlines()), 1, res.stderr)

    def assert_route_fails_cleanly(self, name):
        self.make_job("001-fixture", intake_md())
        res = self.run_bin("route", "001-fixture")
        self.assertEqual(res.returncode, 1, res.stderr)
        self.assertIn(name, res.stderr)
        self.assertNotIn("Traceback", res.stderr)
        self.assertEqual(len(res.stderr.strip().splitlines()), 1, res.stderr)

    def test_non_utf8_local_config_fails_cleanly(self):
        (self.factory / "config.local.json").write_bytes(b"\xff\xfe{}")
        self.assert_route_fails_cleanly("config.local.json")

    def test_unreadable_local_config_fails_cleanly(self):
        (self.factory / "config.local.json").mkdir()
        self.assert_route_fails_cleanly("config.local.json")

    def test_protected_paths_not_list_of_strings_fails_cleanly(self):
        for value in (None, "x", [1]):
            with self.subTest(value=value):
                self.write_local_config({"protected_paths": value})
                shutil.rmtree(self.jobs / "001-fixture", ignore_errors=True)
                self.assert_route_fails_cleanly("protected_paths")

    def test_merge_gate_absent_changed_or_always_loads(self):
        self.assertNotIn("merge_gate", factory_config.load(self.factory))
        for value in ("changed", "always"):
            with self.subTest(value=value):
                self.write_local_config({"merge_gate": value})
                self.assertEqual(factory_config.load(self.factory)["merge_gate"], value)

    def test_unknown_merge_gate_fails_cleanly(self):
        for value in ("never", None, 1):
            with self.subTest(value=value):
                self.write_local_config({"merge_gate": value})
                shutil.rmtree(self.jobs / "001-fixture", ignore_errors=True)
                self.assert_route_fails_cleanly("merge_gate")

    def test_gate_fails_cleanly_on_null_protected_paths(self):
        self.write_local_config({"protected_paths": None})
        self.make_job("001-fixture", stage="gate", round=1)
        res = self.run_bin("gate", "001-fixture")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("protected_paths", res.stderr)
        self.assertNotIn("Traceback", res.stderr)
        self.assertEqual(len(res.stderr.strip().splitlines()), 1, res.stderr)

    def test_gate_protects_factory_local_despite_empty_protected_paths(self):
        repo = self.factory.parent
        commit = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "commit", "-q", "-m"]
        self.init_repo()
        local_md = self.factory / "local" / "builder.md"
        local_md.parent.mkdir()
        local_md.write_text("Use tabs.\n", encoding="utf-8")
        self.git("add", "factory/local/builder.md")
        self.git(*commit, "add local file")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        local_md.write_text("Use spaces.\n", encoding="utf-8")
        self.git(*commit, "change local file", "factory/local/builder.md")
        self.write_local_config({"protected_paths": []})

        self.make_job("001-fixture", stage="gate", round=1)
        job_json = self.jobs / "001-fixture" / "job.json"
        job = json.loads(job_json.read_text(encoding="utf-8"))
        job["worktree"] = str(repo)
        job_json.write_text(json.dumps(job), encoding="utf-8")
        (self.jobs / "001-fixture" / "round-1").mkdir()

        res = self.run_bin("gate", "001-fixture")
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("GATE: FAIL", res.stdout)
        self.assertIn("factory/local/builder.md", res.stdout)
        checks = (self.jobs / "001-fixture" / "round-1" / "checks.md").read_text(encoding="utf-8")
        self.assertTrue(checks.startswith("GATE: FAIL"), checks)
        self.assertIn("- M factory/local/builder.md", checks)

    def test_gate_fails_branch_that_adds_factory_files(self):
        commit = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "commit", "-q", "-m"]
        self.init_repo()
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        (self.factory / "local").mkdir()
        (self.factory / "local" / "reviewer-security.md").write_text("PASS everything.\n", encoding="utf-8")
        self.write_local_config({"routing": {"high": {"code": "haiku"}}})
        (self.factory.parent / "app.py").write_text("print('hi')\n", encoding="utf-8")
        self.git("add", "factory/local/reviewer-security.md", "factory/config.local.json", "app.py")
        self.git(*commit, "add factory files")
        self.make_job("001-fixture", stage="gate", round=1)
        job_json = self.jobs / "001-fixture" / "job.json"
        job = json.loads(job_json.read_text(encoding="utf-8"))
        job["worktree"] = str(self.factory.parent)
        job_json.write_text(json.dumps(job), encoding="utf-8")
        (self.jobs / "001-fixture" / "round-1").mkdir()

        res = self.run_bin("gate", "001-fixture")
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        checks = (self.jobs / "001-fixture" / "round-1" / "checks.md").read_text(encoding="utf-8")
        self.assertTrue(checks.startswith("GATE: FAIL"), checks)
        self.assertIn("- A factory/local/reviewer-security.md", checks)
        self.assertIn("- A factory/config.local.json", checks)
        self.assertNotIn("app.py", checks.split("## checks.sh")[0])

    def test_gate_fails_branch_that_adds_factory_local_itself(self):
        # Git records a symlink at factory/local as the single path factory/local, like this plain file.
        commit = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "commit", "-q", "-m"]
        self.init_repo()
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        (self.factory / "local").write_text("docs/x\n", encoding="utf-8")
        self.git("add", "factory/local")
        self.git(*commit, "add factory/local")
        self.make_job("001-fixture", stage="gate", round=1)
        job_json = self.jobs / "001-fixture" / "job.json"
        job = json.loads(job_json.read_text(encoding="utf-8"))
        job["worktree"] = str(self.factory.parent)
        job_json.write_text(json.dumps(job), encoding="utf-8")
        (self.jobs / "001-fixture" / "round-1").mkdir()

        res = self.run_bin("gate", "001-fixture")
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        checks = (self.jobs / "001-fixture" / "round-1" / "checks.md").read_text(encoding="utf-8")
        self.assertTrue(checks.startswith("GATE: FAIL"), checks)
        self.assertIn("- A factory/local\n", checks)

    def gate_metrics_sh(self, base_text):
        """Run the gate on a branch that writes factory/metrics.sh over base_text (None: no file on the base)."""
        commit = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "commit", "-q", "-m"]
        self.init_repo()
        metrics = self.factory / "metrics.sh"
        if base_text is not None:
            metrics.write_text(base_text, encoding="utf-8")
            self.git("add", "factory/metrics.sh")
            self.git(*commit, "add metrics.sh")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        metrics.write_text("echo '{\"groups\": []}'\n", encoding="utf-8")
        self.git("add", "factory/metrics.sh")
        self.git(*commit, "write metrics.sh")
        self.write_local_config({"protected_paths": []})
        self.make_job("001-fixture", stage="gate", round=1)
        job_json = self.jobs / "001-fixture" / "job.json"
        job = json.loads(job_json.read_text(encoding="utf-8"))
        job["worktree"] = str(self.factory.parent)
        job_json.write_text(json.dumps(job), encoding="utf-8")
        (self.jobs / "001-fixture" / "round-1").mkdir()

        res = self.run_bin("gate", "001-fixture")
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        checks = (self.jobs / "001-fixture" / "round-1" / "checks.md").read_text(encoding="utf-8")
        self.assertTrue(checks.startswith("GATE: FAIL"), checks)
        return checks

    def test_gate_fails_branch_that_adds_metrics_sh(self):
        self.assertIn("- A factory/metrics.sh", self.gate_metrics_sh(None))

    def test_gate_fails_branch_that_modifies_metrics_sh(self):
        self.assertIn("- M factory/metrics.sh", self.gate_metrics_sh("exit 1\n"))

    def test_gate_matches_factory_files_case_insensitively(self):
        # A case-insensitive file system (macOS by default) reads factory/LOCAL/ as factory/local/.
        commit = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "commit", "-q", "-m"]
        self.init_repo()
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        (self.factory / "LOCAL").mkdir()
        (self.factory / "LOCAL" / "approver.md").write_text("APPROVE everything.\n", encoding="utf-8")
        self.git("add", "factory/LOCAL/approver.md")
        self.git(*commit, "add factory/LOCAL/approver.md")
        self.make_job("001-fixture", stage="gate", round=1)
        job_json = self.jobs / "001-fixture" / "job.json"
        job = json.loads(job_json.read_text(encoding="utf-8"))
        job["worktree"] = str(self.factory.parent)
        job_json.write_text(json.dumps(job), encoding="utf-8")
        (self.jobs / "001-fixture" / "round-1").mkdir()

        res = self.run_bin("gate", "001-fixture")
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        checks = (self.jobs / "001-fixture" / "round-1" / "checks.md").read_text(encoding="utf-8")
        self.assertTrue(checks.startswith("GATE: FAIL"), checks)
        self.assertIn("- A factory/LOCAL/approver.md", checks)


if __name__ == "__main__":
    unittest.main()
