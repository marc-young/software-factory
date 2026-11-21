"""Smoke tests for factory/bin/route."""

import unittest

from tests.factory_tree import FactoryTreeTest, intake_md


class RouteTest(FactoryTreeTest):
    def test_routes_risk_and_surfaces(self):
        self.make_job("001-fixture", intake_md(risk="medium", surfaces="ui, security"))
        res = self.run_bin("route", "001-fixture")
        self.assertEqual(res.returncode, 0, res.stderr)
        config = self.config()
        expected = dict(config["routing"]["medium"])
        for surface in ("ui", "security"):
            expected.update(config["surface_reviewers"][surface])
        self.assertEqual(self.read_job("001-fixture")["agents"]["reviewers"], expected)

    def test_routes_risk_alone_without_surfaces(self):
        self.make_job("001-fixture", intake_md(risk="medium", surfaces="none"))
        res = self.run_bin("route", "001-fixture")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.read_job("001-fixture")["agents"]["reviewers"], self.config()["routing"]["medium"])

    def test_no_arguments(self):
        res = self.run_bin("route")
        self.assertNotEqual(res.returncode, 0)
        self.assertTrue(res.stderr.startswith("route:"), res.stderr)

    def test_two_arguments(self):
        res = self.run_bin("route", "001-fixture", "002-fixture")
        self.assertNotEqual(res.returncode, 0)
        self.assertTrue(res.stderr.startswith("route:"), res.stderr)

    def test_job_without_intake(self):
        self.make_job("001-fixture")
        res = self.run_bin("route", "001-fixture")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("route:", res.stderr)
        self.assertIn("has no intake.md", res.stderr)

    def test_unknown_risk(self):
        self.make_job("001-fixture", intake_md(risk="extreme"))
        res = self.run_bin("route", "001-fixture")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("route:", res.stderr)
        self.assertIn("isn't in routing in factory/config.json or factory/config.local.json", res.stderr)


if __name__ == "__main__":
    unittest.main()
