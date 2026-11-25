"""Tests for factory/bin/health, on fixture job trees."""

import json
import re
import unittest
from pathlib import Path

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
        self.assertEqual(list(out), ["window", "min_count", "min_jobs", "jobs", "rows", "transcripts_dir"])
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


ISSUE_BODY = "## Problem\nReviewers miss their file.\n\n## Fix\nRetry in factory/bin/job."
SECTIONS = {
    "Summary": "- Reviewers miss their file.",
    "Evidence": "- `x/subagents/agent-a001.jsonl`: \"no file\"",
    "Root cause": "The prompt is too long.",
    "Category": "handoff between agents",
    "Fix": "Script level: retry in factory/bin/job.",
    "Prediction": "reviewer-code/sonnet no-result: 0.162 now, 0.05 target, over 30 runs.",
    "Issue": f"### Retry reviewers that miss their file\n\n{ISSUE_BODY}",
}


def diagnosis(header=None, sections=None):
    header = {"PATTERN": "reviewer-code/sonnet no-result", "JOBS": "007, 013", "FIX": "yes",
              **(header or {})}
    sections = {**SECTIONS, **(sections or {})}
    head = "".join(f"{k}: {v}\n" for k, v in header.items() if v is not None)
    return head + "".join(f"\n## {k}\n{v}\n" for k, v in sections.items() if v is not None)


class ProposeTest(FactoryTreeTest):
    def health(self, *args, open_issues=(), labels=("factory:proposed",)):
        """Run health with a recording FACTORY_GH stub. Returns (result, [{args, stdin}] for each gh call)."""
        calls = self.factory.parent / "gh-calls.jsonl"
        calls.unlink(missing_ok=True)
        script = self.factory.parent / "gh.py"
        script.write_text(
            "import json, sys\n"
            "args = sys.argv[1:]\n"
            f"with open({str(calls)!r}, 'a', encoding='utf-8') as f:\n"
            "    stdin = sys.stdin.read() if '--body-file' in args else ''\n"
            "    f.write(json.dumps({'args': args, 'stdin': stdin}) + '\\n')\n"
            "if args[:2] == ['issue', 'list']:\n"
            f"    print(json.dumps({list(open_issues)!r}))\n"
            "elif args[:2] == ['label', 'list']:\n"
            f"    print(json.dumps({[{'name': n} for n in labels]!r}))\n"
            "elif args[:2] == ['label', 'create']:\n"
            "    pass\n"
            "elif args[:2] == ['issue', 'create']:\n"
            "    print('https://github.com/o/r/issues/99')\n"
            "else:\n"
            "    sys.exit(f'fake gh: unexpected {args}')\n", encoding="utf-8")
        self.env["FACTORY_GH"] = str(script)
        res = self.run_bin("health", *args)
        lines = calls.read_text(encoding="utf-8").splitlines() if calls.exists() else []
        return res, [json.loads(line) for line in lines]

    def write_diagnosis(self, text):
        path = self.factory / "health" / "diagnoses" / "2026-11-24-reviewer-code-no-result.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return str(path)

    def creates(self, calls):
        return [c for c in calls if c["args"][:2] == ["issue", "create"]]

    def test_files_with_one_label(self):
        res, calls = self.health("propose", self.write_diagnosis(diagnosis()))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout, "filed https://github.com/o/r/issues/99\n")
        [create] = self.creates(calls)
        args = create["args"]
        self.assertEqual([args[i + 1] for i, a in enumerate(args) if a == "--label"], ["factory:proposed"])
        self.assertNotIn("factory", args)
        self.assertNotIn("--assignee", args)
        self.assertEqual(args[args.index("--title") + 1], "Retry reviewers that miss their file")
        self.assertEqual(args[args.index("--body-file") + 1], "-")
        self.assertIn(ISSUE_BODY, create["stdin"])
        self.assertTrue(create["stdin"].endswith("\n\n<!-- factory-pattern: reviewer-code/sonnet no-result -->"),
                        create["stdin"])
        self.assertNotIn("### Retry", create["stdin"])

    def test_creates_missing_label(self):
        res, calls = self.health("propose", self.write_diagnosis(diagnosis()), labels=("bug", "factory"))
        self.assertEqual(res.returncode, 0, res.stderr)
        creates = [c["args"] for c in calls if c["args"][:2] == ["label", "create"]]
        self.assertEqual(len(creates), 1)
        self.assertEqual(creates[0][2], "factory:proposed")
        self.assertEqual(len(self.creates(calls)), 1)
        res, calls = self.health("propose", self.write_diagnosis(diagnosis()))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse([c for c in calls if c["args"][:2] == ["label", "create"]])

    def test_open_proposal_limit(self):
        open_issues = [{"number": 5, "body": "x"}, {"number": 6, "body": "y"}]
        path = self.write_diagnosis(diagnosis())
        res, calls = self.health("propose", path, open_issues=open_issues)
        self.assertNotEqual(res.returncode, 0)
        self.assertTrue(res.stderr.startswith("health:"), res.stderr)
        self.assertEqual(self.creates(calls), [])
        self.write_local_config({"health": {"max_open_proposals": 3}})
        res, calls = self.health("propose", path, open_issues=open_issues)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(len(self.creates(calls)), 1)

    def test_rejects_incomplete_diagnoses(self):
        cases = {
            "missing section": diagnosis(sections={"Root cause": None}),
            "empty section": diagnosis(sections={"Prediction": "\n  \n"}),
            "missing header": diagnosis(header={"JOBS": None}),
            "bad pattern": diagnosis(header={"PATTERN": "reviewer-code/sonnet slow"}),
            "bad who": diagnosis(header={"PATTERN": "Reviewer Code no-result"}),
            "fix none": diagnosis(header={"FIX": "none"}),
            "update title": diagnosis(
                sections={"Issue": f"### Update the factory from software-factory\n\n{ISSUE_BODY}"}),
            "no title": diagnosis(sections={"Issue": ISSUE_BODY}),
            "no body": diagnosis(sections={"Issue": "### A title"}),
        }
        for name, text in cases.items():
            with self.subTest(name):
                res, calls = self.health("propose", self.write_diagnosis(text))
                self.assertNotEqual(res.returncode, 0)
                self.assertTrue(res.stderr.startswith("health:"), res.stderr)
                self.assertEqual(self.creates(calls), [])
                if name == "fix none":
                    self.assertIn("proposes no fix", res.stderr)
        res, calls = self.health("propose", str(self.factory / "missing.md"))
        self.assertNotEqual(res.returncode, 0)
        self.assertTrue(res.stderr.startswith("health:"), res.stderr)
        self.assertEqual(calls, [])

    def test_issue_body_may_have_level_two_headings(self):
        res, calls = self.health("propose", self.write_diagnosis(diagnosis()))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("## Problem\nReviewers miss their file.\n\n## Fix\n", self.creates(calls)[0]["stdin"])

    def test_proposals(self):
        open_issues = [{"number": 7, "body": "Fix it.\n\n<!-- factory-pattern: builder/opus gate-fail -->"},
                       {"number": 8, "body": "Hand-written, no marker."}]
        res, calls = self.health("proposals", open_issues=open_issues)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout, "PROPOSAL  #7  builder/opus  gate-fail\nPROPOSAL  #8  ?  ?\nSLOTS  0/2\n")
        self.assertEqual([c["args"] for c in calls],
                         [["issue", "list", "--label", "factory:proposed", "--state", "open",
                           "--json", "number,body", "--limit", "1000"]])
        self.write_local_config({"health": {"max_open_proposals": 5}})
        res, _ = self.health("proposals", open_issues=open_issues[:1])
        self.assertEqual(res.stdout, "PROPOSAL  #7  builder/opus  gate-fail\nSLOTS  4/5\n")

    def test_plain_health_stays_offline(self):
        (self.jobs / "001-a").mkdir()
        (self.jobs / "001-a" / "agent-runs.json").write_text(json.dumps({"runs": [run(1)]}), encoding="utf-8")
        for args in ((), ("--json",)):
            with self.subTest(args=args):
                res, calls = self.health(*args)
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertEqual(calls, [])
        out = json.loads(self.health("--json")[0].stdout)
        mangled = re.sub(r"[^A-Za-z0-9]", "-", str(self.factory.parent.resolve()))
        self.assertEqual(out["transcripts_dir"],
                         (Path(self.env["CLAUDE_CONFIG_DIR"]) / "projects" / mangled).as_posix())

    def test_bad_max_open_proposals(self):
        for value in (0, "2", -1, True):
            with self.subTest(value=value):
                self.write_local_config({"health": {"max_open_proposals": value}})
                res, calls = self.health("proposals")
                self.assertNotEqual(res.returncode, 0)
                self.assertTrue(res.stderr.startswith(
                    "health: health.max_open_proposals must be a positive integer"), res.stderr)
                self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
