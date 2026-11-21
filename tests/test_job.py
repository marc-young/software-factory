"""Smoke tests for factory/bin/job's offline commands."""

import unittest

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


if __name__ == "__main__":
    unittest.main()
