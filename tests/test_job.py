"""Smoke tests for factory/bin/job's offline commands."""

import json
import unittest
from pathlib import Path

from tests.factory_tree import FactoryTreeTest, intake_md


class JobTest(FactoryTreeTest):
    def test_help_prints_usage(self):
        res = self.run_bin("job", "--help")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("Usage:", res.stdout)

    def test_no_arguments_prints_usage(self):
        res = self.run_bin("job")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("Usage:", res.stdout)

    def test_unknown_command_is_bad_arguments(self):
        res = self.run_bin("job", "bogus")
        self.assertNotEqual(res.returncode, 0)
        self.assertTrue(res.stderr.startswith("job:"), res.stderr)
        self.assertIn("bad arguments", res.stderr)

    def test_sync_without_id_is_bad_arguments(self):
        res = self.run_bin("job", "sync")
        self.assertNotEqual(res.returncode, 0)
        self.assertTrue(res.stderr.startswith("job:"), res.stderr)
        self.assertIn("bad arguments", res.stderr)

    def test_unknown_job_id(self):
        res = self.run_bin("job", "sync", "999-nope")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("no job 999-nope", res.stderr)

    def test_sync_parses_intake_header(self):
        self.make_job("001-fixture", intake_md(surfaces="ui, security"))
        res = self.run_bin("job", "sync", "001-fixture")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.read_job("001-fixture")["intake"],
                         {"decision": "ACCEPT", "rescoped": False, "risk": "medium", "surfaces": ["ui", "security"]})

    def test_sync_drops_surfaces_none(self):
        self.make_job("001-fixture", intake_md(surfaces="none"))
        res = self.run_bin("job", "sync", "001-fixture")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.read_job("001-fixture")["intake"]["surfaces"], [])

    def test_summary_lists_jobs_and_total(self):
        self.make_job("001-fixture")
        res = self.run_bin("job", "summary")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("001-fixture", res.stdout)
        self.assertTrue(any(line.startswith("total $") for line in res.stdout.splitlines()), res.stdout)

    def test_advance_refuses_illegal_transition(self):
        self.make_job("001-fixture", intake_md())
        res = self.run_bin("job", "advance", "001-fixture", "build")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("not a legal transition", res.stderr)
        self.assertEqual(self.read_job("001-fixture")["stage"], "intake")

    def test_advance_to_spec_refuses_without_accept(self):
        self.make_job("001-fixture", intake_md(decision="REJECT"))
        res = self.run_bin("job", "advance", "001-fixture", "spec")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("not ACCEPT", res.stderr)
        self.assertEqual(self.read_job("001-fixture")["stage"], "intake")

    def test_advance_to_gate_refuses_build_md_from_earlier_round(self):
        self.make_job("001-fixture", stage="build", round=2)
        (self.jobs / "001-fixture" / "build.md").write_text("STATUS: READY (round 1)\n", encoding="utf-8")
        res = self.run_bin("job", "advance", "001-fixture", "gate")
        self.assertNotEqual(res.returncode, 0)
        self.assertTrue(res.stderr.startswith("job:"), res.stderr)
        self.assertIn("round 1", res.stderr)
        self.assertIn("round 2", res.stderr)
        self.assertEqual(self.read_job("001-fixture")["stage"], "build")

    def test_advance_to_gate_refuses_build_md_without_round(self):
        self.make_job("001-fixture", stage="build", round=2)
        (self.jobs / "001-fixture" / "build.md").write_text("STATUS: READY\n", encoding="utf-8")
        res = self.run_bin("job", "advance", "001-fixture", "gate")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("names no round", res.stderr)
        self.assertIn("round 2", res.stderr)
        self.assertEqual(self.read_job("001-fixture")["stage"], "build")


class QueueWorktreeCleanupTest(FactoryTreeTest):
    """`job queue` moves a job with a merged PR to merged, then cleans up its worktree best-effort."""

    def setUp(self):
        super().setUp()
        self.init_repo()
        self.make_merged_pr_job("001-fixture")
        self.worktree = Path(self.read_job("001-fixture")["worktree"])

    def make_merged_pr_job(self, job_id):
        self.make_job(job_id, stage="review")
        job = self.read_job(job_id)
        job["pr"] = 5
        (self.jobs / job_id / "job.json").write_text(json.dumps(job, indent=2) + "\n", encoding="utf-8")

    def warnings(self, res):
        return [line for line in res.stderr.splitlines() if "warning" in line]

    def test_unremovable_worktree_doesnt_block_merged_and_is_retried(self):
        self.worktree.mkdir(parents=True)
        (self.worktree / "held.txt").write_text("x", encoding="utf-8")
        self.make_job("002-fixture", stage="build")
        self.fake_gh([{"number": 2, "title": "Two"}, {"number": 3, "title": "Three"}])

        res = self.run_bin("job", "queue")
        self.assertEqual(res.returncode, 0, res.stderr)
        job = self.read_job("001-fixture")
        self.assertEqual(job["stage"], "merged")
        self.assertIsNotNone(job["ended"])
        issues = [line.split("\t")[1] for line in res.stdout.splitlines()]
        self.assertIn("2", issues, res.stdout)
        self.assertIn("3", issues, res.stdout)
        warnings = self.warnings(res)
        self.assertEqual(len(warnings), 1, res.stderr)
        self.assertIn(job["worktree"], warnings[0])
        self.assertTrue((self.worktree / "held.txt").exists())

        (self.worktree / "held.txt").unlink()
        res = self.run_bin("job", "queue")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.warnings(res), [], res.stderr)
        self.assertFalse(self.worktree.exists())

    def test_half_removed_worktree_is_deleted_quietly(self):
        self.worktree.mkdir(parents=True)
        self.fake_gh([])
        res = self.run_bin("job", "queue")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.read_job("001-fixture")["stage"], "merged")
        self.assertNotIn("is not a working tree", res.stderr)
        self.assertEqual(self.warnings(res), [], res.stderr)
        self.assertFalse(self.worktree.exists())

    def test_registered_worktree_and_branch_are_removed(self):
        self.git("worktree", "add", "-q", "-b", "factory/001-fixture", str(self.worktree))
        self.fake_gh([])
        res = self.run_bin("job", "queue")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.read_job("001-fixture")["stage"], "merged")
        self.assertFalse(self.worktree.exists())
        listed = self.git("worktree", "list", "--porcelain").stdout
        self.assertNotIn("001-fixture", listed)
        self.assertEqual(self.git("branch", "--list", "factory/001-fixture").stdout, "")


if __name__ == "__main__":
    unittest.main()
