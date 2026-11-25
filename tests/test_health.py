"""Tests for factory/bin/health, on fixture job trees."""

import json
import unittest

from tests.factory_tree import FactoryTreeTest

PATTERN_A = "PATTERN  reviewer-code/sonnet  no-result  6/37 runs  5 jobs  007,013,015,017,019\n"


def run(n, agent="reviewer-code", model="claude-sonnet-5-5", round=1, **fields):
    row = {"id": f"a{n:03d}", "agent": agent, "model": model, "round": round,
           "started": f"2026-01-01T00:{n % 60:02d}:00Z", "ended": None, "tool_calls": 1, "resumes": 0,
           "file": None, "file_first_try": True, "recovered": None, "end": "handback", "verdict": None,
           "tool_errors": 0, "denials": 0, "looked_at": None}
    row.update(fields)
    return row


class HealthTest(FactoryTreeTest):
    def write_runs(self, job_id, runs):
        d = self.jobs / job_id
        d.mkdir(exist_ok=True)
        (d / "agent-runs.json").write_text(json.dumps({"runs": runs}, indent=2) + "\n", encoding="utf-8")
        return d

    def write_file(self, job_id, name, text):
        path = self.jobs / job_id / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def pattern_a(self):
        """37 reviewer-code/sonnet runs, 6 of them no-results, in jobs 007, 013, 015, 017 and 019."""
        misses = {"007-a": 2, "013-b": 1, "015-c": 1, "017-d": 1, "019-e": 1}
        n = 0
        for job_id in ["003-z", "007-a", "013-b", "015-c", "017-d", "019-e", "021-f"]:
            runs = []
            for i in range(5 if job_id != "021-f" else 7):
                n += 1
                runs.append(run(n, file_first_try=not i < misses.get(job_id, 0)))
            self.write_runs(job_id, runs)

    def health(self, *args):
        res = self.run_bin("health", *args)
        self.assertEqual(res.returncode, 0, res.stderr)
        return res.stdout

    def test_pattern_across_jobs(self):
        self.pattern_a()
        self.assertEqual(self.health(), PATTERN_A)

    def test_failures_in_one_job_is_ok(self):
        self.write_runs("001-a", [run(1, file_first_try=False), run(2, file_first_try=False), run(3)])
        self.write_runs("002-b", [run(4)])
        self.assertEqual(self.health(), "HEALTH: OK\n")

    def test_last_drops_older_jobs(self):
        self.pattern_a()
        # The last 3 jobs are 017, 019 and 021: two failures, below min_count.
        self.assertEqual(self.health("--last", "3"), "HEALTH: OK\n")
        out = json.loads(self.health("--last", "3", "--json"))
        self.assertEqual(out["jobs"], ["017-d", "019-e", "021-f"])
        self.assertEqual(out["window"], 3)

    def test_local_config_overrides_default(self):
        self.pattern_a()
        self.write_local_config({"health": {"min_count": 7}})
        self.assertEqual(self.health(), "HEALTH: OK\n")
        self.write_local_config({"health": {"min_jobs": 6}})
        self.assertEqual(self.health(), "HEALTH: OK\n")
        self.write_local_config({"health": {"window": 3}})
        self.assertEqual(self.health(), "HEALTH: OK\n")

    def test_bad_config_value(self):
        for value in (0, -1, "3", 2.5, True):
            with self.subTest(value=value):
                self.write_local_config({"health": {"min_count": value}})
                res = self.run_bin("health")
                self.assertNotEqual(res.returncode, 0)
                self.assertTrue(res.stderr.startswith("health:"), res.stderr)
                self.assertEqual(res.stdout, "")

    def test_json(self):
        self.pattern_a()
        first = self.health("--json")
        self.assertEqual(first, self.health("--json"))
        out = json.loads(first)
        self.assertEqual(list(out), ["window", "min_count", "min_jobs", "jobs", "rows"])
        self.assertEqual((out["window"], out["min_count"], out["min_jobs"]), (30, 3, 2))
        self.assertEqual(out["jobs"], ["003-z", "007-a", "013-b", "015-c", "017-d", "019-e", "021-f"])
        rows = {(r["who"], r["kind"]): r for r in out["rows"]}
        self.assertEqual(rows[("reviewer-code/sonnet", "no-result")],
                         {"who": "reviewer-code/sonnet", "kind": "no-result", "runs": 37, "failures": 6,
                          "rate": 0.162, "jobs": ["007", "013", "015", "017", "019"], "flagged": True})
        self.assertEqual(list(rows[("reviewer-code/sonnet", "no-result")]),
                         ["who", "kind", "runs", "failures", "rate", "jobs", "flagged"])
        self.assertFalse(rows[("reviewer-code/sonnet", "abnormal-end")]["flagged"])
        self.assertEqual(rows[("job/-", "escapes")]["runs"], 7)
        self.assertEqual([(r["who"], r["kind"]) for r in out["rows"]],
                         sorted((r["who"], r["kind"]) for r in out["rows"]))
        self.assertNotIn(("reviewer-code/sonnet", "verdict-mismatch"), rows)  # no runs, no row

    def test_invalid_agent_runs(self):
        self.pattern_a()
        (self.jobs / "013-b" / "agent-runs.json").write_text("{not json", encoding="utf-8")
        res = self.run_bin("health")
        self.assertNotEqual(res.returncode, 0)
        self.assertTrue(res.stderr.startswith("health: 013-b:"), res.stderr)
        self.assertEqual(res.stdout, "")
        (self.jobs / "013-b" / "agent-runs.json").write_text('{"runs": {}}', encoding="utf-8")
        res = self.run_bin("health")
        self.assertNotEqual(res.returncode, 0)
        self.assertTrue(res.stderr.startswith("health: 013-b:"), res.stderr)

    def test_no_jobs_folder(self):
        self.jobs.rmdir()
        self.assertEqual(self.health(), "HEALTH: OK\n")

    def test_bad_arguments(self):
        for args in (["--last", "0"], ["--last", "-2"], ["--last", "x"], ["--last"], ["--bogus"]):
            with self.subTest(args=args):
                res = self.run_bin("health", *args)
                self.assertNotEqual(res.returncode, 0)
                self.assertTrue(res.stderr.startswith("health:"), res.stderr)
                self.assertEqual(len(res.stderr.strip().splitlines()), 1, res.stderr)

    def test_gate_fail_and_escapes(self):
        for k, job_id in enumerate(["001-a", "002-b", "003-c"]):
            self.write_runs(job_id, [run(10 * k + 1, agent="builder", model="claude-opus-5-5", round=1),
                                     run(10 * k + 2, agent="builder", model="claude-sonnet-5-5", round=2),
                                     run(10 * k + 3, agent="builder", model="claude-opus-5-5", round=2)])
            self.write_file(job_id, "round-1/checks.md", "GATE: FAIL\n\n## Output\n")
            self.write_file(job_id, "round-2/checks.md", "GATE: PASS\n\n## Output\n")
            self.write_file(job_id, "round-3/checks.md", "GATE: FAIL\n")  # no builder run for round 3
            self.write_file(job_id, "feedback-1.md", "More please.\n")
        self.write_runs("004-d", [run(40)])
        self.assertEqual(self.health(), "PATTERN  builder/?  gate-fail  3/3 runs  3 jobs  001,002,003\n"
                                        "PATTERN  builder/opus  gate-fail  3/6 runs  3 jobs  001,002,003\n"
                                        "PATTERN  job/-  escapes  3/4 runs  3 jobs  001,002,003\n")
        rows = {(r["who"], r["kind"]): r for r in json.loads(self.health("--json"))["rows"]}
        self.assertNotIn(("builder/sonnet", "gate-fail"), rows)  # the later builder run gets round 2

    def test_verdict_mismatch_and_other_kinds(self):
        for k, job_id in enumerate(["001-a", "002-b", "003-c"]):
            self.write_file(job_id, "round-1/review-ux.md", "VERDICT: PASS\n\nLOOKED AT: nothing\n")
            self.write_runs(job_id, [run(10 * k + 1, agent="reviewer-ux", file="round-1/review-ux.md",
                                         verdict="CHANGES", end="interrupted", denials=2, tool_errors=3,
                                         looked_at="nothing, the server didn't start"),
                                     run(10 * k + 2, agent="reviewer-ux", file="round-1/review-missing.md",
                                         verdict="CHANGES")])
        out = self.health()
        for kind in ("abnormal-end", "denials", "tool-errors"):
            self.assertIn(f"PATTERN  reviewer-ux/sonnet  {kind}  3/6 runs  3 jobs  001,002,003\n", out)
        for kind in ("looked-at-nothing", "verdict-mismatch"):  # the second run has no looked_at and no file
            self.assertIn(f"PATTERN  reviewer-ux/sonnet  {kind}  3/3 runs  3 jobs  001,002,003\n", out)


if __name__ == "__main__":
    unittest.main()
