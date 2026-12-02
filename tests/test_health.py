"""Tests for factory/bin/health, on fixture job trees."""

import json
import os
import re
import subprocess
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
                          "rate": 0.162, "jobs": ["007", "013", "015", "017", "019"], "flagged": True,
                          "fixed_at": None, "fix_job": None})
        self.assertEqual(list(rows[("reviewer-code/sonnet", "no-result")]),
                         ["who", "kind", "runs", "failures", "rate", "jobs", "flagged", "fixed_at", "fix_job"])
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


NO_RESULT = "reviewer-code/sonnet no-result"
BEFORE = "PATTERN  reviewer-code/sonnet  no-result  3/6 runs  3 jobs  001,002,003\n"


class FixedPatternTest(FactoryTreeTest):
    """Plain health counts a pattern with a merged fix only after the fix job's ended."""
    write_runs, write_file, health = HealthTest.write_runs, HealthTest.write_file, HealthTest.health

    def write_fix(self, job_id, stage="merged", ended="2026-01-01T00:30:00Z", pattern=NO_RESULT, issue=True):
        d = self.jobs / job_id
        d.mkdir(exist_ok=True)
        (d / "job.json").write_text(json.dumps({"id": job_id, "stage": stage, "ended": ended}) + "\n",
                                    encoding="utf-8")
        if issue:
            marker = f"> <!-- factory-pattern: {pattern} -->\n" if pattern else ""
            self.write_file(job_id, "issue.md", f"# Issue #50: Fix it\n\nOpened by @someone.\n\n## Body\n\n"
                                                f"> Do the thing.\n> \n{marker}")

    def failing_jobs(self, job_ids, first):
        """One failed and one good no-result run in each job, at minutes first, first + 1, ..."""
        n = first
        for job_id in job_ids:
            self.write_runs(job_id, [run(n, file_first_try=False), run(n + 1)])
            n += 2

    def test_fixed_pattern_is_ok(self):
        self.failing_jobs(["001-a", "002-b", "003-c"], 1)
        self.write_fix("010-fix")
        self.assertEqual(self.health(), "HEALTH: OK\n")
        self.assertEqual(self.health("--all"), BEFORE)

    def test_repeat_after_fix(self):
        self.failing_jobs(["001-a", "002-b", "003-c"], 1)
        self.write_fix("010-fix")
        self.failing_jobs(["004-d", "005-e", "006-f"], 41)
        self.assertEqual(self.health(), "PATTERN  reviewer-code/sonnet  no-result  3/6 runs  3 jobs  004,005,006\n")
        self.assertEqual(self.health("--all"),
                         "PATTERN  reviewer-code/sonnet  no-result  6/12 runs  6 jobs  001,002,003,004,005,006\n")

    def test_later_fix_wins(self):
        self.failing_jobs(["001-a", "002-b", "003-c"], 1)
        self.failing_jobs(["004-d", "005-e", "006-f"], 41)  # fails at 41, 43 and 45
        self.write_fix("008-late", ended="2026-01-01T00:43:00Z")
        self.write_fix("010-early", ended="2026-01-01T00:30:00Z")
        rows = {(r["who"], r["kind"]): r for r in json.loads(self.health("--json"))["rows"]}
        row = rows[("reviewer-code/sonnet", "no-result")]
        self.assertEqual((row["runs"], row["failures"], row["jobs"]), (3, 1, ["006"]))  # 00:30 would give 6, 3
        self.assertEqual((row["fixed_at"], row["fix_job"]), ("2026-01-01T00:43:00Z", "008-late"))
        self.write_fix("009-tie", ended="2026-01-01T00:43:00Z")  # same ended: the later job id wins
        rows = {(r["who"], r["kind"]): r for r in json.loads(self.health("--json"))["rows"]}
        self.assertEqual(rows[("reviewer-code/sonnet", "no-result")]["fix_job"], "009-tie")

    def test_non_fixes_filter_nothing(self):
        self.failing_jobs(["001-a", "002-b", "003-c"], 1)
        cases = {"no marker": {"pattern": None},
                 "another pattern": {"pattern": "reviewer-code/sonnet abnormal-end"},
                 "rejected": {"stage": "rejected"},
                 "building": {"stage": "building"}}
        for name, fields in cases.items():
            with self.subTest(case=name):
                self.write_fix("010-fix", **fields)
                self.assertEqual(self.health(), BEFORE)
                self.assertEqual(self.health(), self.health("--all"))

    def test_bad_fix_files(self):
        self.failing_jobs(["001-a", "002-b", "003-c"], 1)
        cases = {"bad ended": lambda: self.write_fix("010-fix", ended="yesterday"),
                 "no ended": lambda: self.write_fix("010-fix", ended=None),
                 "no issue.md": lambda: self.write_fix("010-fix", issue=False),
                 "bad job.json": lambda: self.write_file("010-fix", "job.json", "{not json"),
                 "job.json not an object": lambda: self.write_file("010-fix", "job.json", "[]")}
        for name, write in cases.items():
            with self.subTest(case=name):
                if (self.jobs / "010-fix").is_dir():
                    for p in (self.jobs / "010-fix").iterdir():
                        p.unlink()
                write()
                self.assertEqual(self.health(), BEFORE)

    def test_json_fields(self):
        self.failing_jobs(["001-a", "002-b", "003-c"], 1)
        self.write_fix("010-fix")
        self.failing_jobs(["004-d", "005-e", "006-f"], 41)
        out = json.loads(self.health("--json"))
        self.assertEqual(list(out), ["window", "min_count", "min_jobs", "jobs", "rows", "transcripts_dir"])
        self.assertEqual(out["jobs"], ["001-a", "002-b", "003-c", "004-d", "005-e", "006-f"])
        for r in out["rows"]:
            self.assertEqual(list(r), ["who", "kind", "runs", "failures", "rate", "jobs", "flagged", "fixed_at",
                                       "fix_job"])
            fixed = (r["who"], r["kind"]) == ("reviewer-code/sonnet", "no-result")
            self.assertEqual((r["fixed_at"], r["fix_job"]),
                             ("2026-01-01T00:30:00Z", "010-fix") if fixed else (None, None))
        rows = {(r["who"], r["kind"]): r for r in out["rows"]}
        self.assertEqual(rows[("reviewer-code/sonnet", "abnormal-end")]["runs"], 12)  # not fixed: every run
        self.assertEqual(rows[("reviewer-code/sonnet", "no-result")]["runs"], 6)
        out = json.loads(self.health("--json", "--all"))
        self.assertTrue(all(r["fixed_at"] is None and r["fix_job"] is None for r in out["rows"]))
        self.assertEqual({(r["who"], r["kind"]): r for r in out["rows"]}[("reviewer-code/sonnet", "no-result")]
                         ["runs"], 12)

    def test_fix_outside_window(self):
        self.write_runs("000-fix", [])
        self.write_fix("000-fix")
        self.failing_jobs(["001-a", "002-b", "003-c"], 1)
        self.failing_jobs(["004-d", "005-e", "006-f"], 41)
        self.assertEqual(json.loads(self.health("--last", "3", "--json"))["jobs"], ["004-d", "005-e", "006-f"])
        self.assertEqual(self.health("--last", "3"),
                         "PATTERN  reviewer-code/sonnet  no-result  3/6 runs  3 jobs  004,005,006\n")
        self.write_fix("000-fix", ended="2026-01-01T00:50:00Z")
        self.assertEqual(self.health("--last", "3"), "HEALTH: OK\n")
        self.assertEqual(self.health("--last", "3", "--all"),
                         "PATTERN  reviewer-code/sonnet  no-result  3/6 runs  3 jobs  004,005,006\n")

    def test_fixed_gate_fail(self):
        for k, job_id in enumerate(["001-a", "002-b", "003-c"]):
            # Round 1's latest builder run starts before the fix, round 2's after it.
            self.write_runs(job_id, [run(k + 1, agent="builder", model="claude-opus-5-5", round=1),
                                     run(k + 4, agent="builder", model="claude-opus-5-5", round=1),
                                     run(k + 41, agent="builder", model="claude-opus-5-5", round=2)])
            self.write_file(job_id, "round-1/checks.md", "GATE: FAIL\n")
            self.write_file(job_id, "round-2/checks.md", "GATE: FAIL\n")
        self.write_fix("010-fix", pattern="builder/opus gate-fail")
        self.assertEqual(self.health(), "PATTERN  builder/opus  gate-fail  3/3 runs  3 jobs  001,002,003\n")
        self.assertEqual(self.health("--all"), "PATTERN  builder/opus  gate-fail  6/6 runs  3 jobs  001,002,003\n")

    def test_fixed_escapes(self):
        for k, job_id in enumerate(["001-a", "002-b", "003-c", "004-d", "005-e", "006-f", "007-g"]):
            # All runs start after the fix; only job.json's started decides.
            self.write_runs(job_id, [run(50 + k)])
            started = "2026-01-01T00:01:00Z" if k < 3 else "2026-01-01T00:40:00Z"
            self.write_file(job_id, "job.json", json.dumps({"id": job_id, "stage": "done", "started": started}))
            if k != 6:
                self.write_file(job_id, "feedback-1.md", "More please.\n")
        self.write_fix("010-fix", pattern="job/- escapes")
        self.assertEqual(self.health(), "PATTERN  job/-  escapes  3/4 runs  3 jobs  004,005,006\n")
        self.assertEqual(self.health("--all"),
                         "PATTERN  job/-  escapes  6/7 runs  6 jobs  001,002,003,004,005,006\n")


ISSUE_BODY ="## Problem\nReviewers miss their file.\n\n## Fix\nRetry in factory/bin/job."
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
    def health(self, *args, open_issues=(), labels=("factory:proposed",), input=None):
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
        res = self.run_bin("health", *args, input=input)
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

    def test_scope(self):
        for scope in (None, "factory"):
            with self.subTest(scope=scope):
                res, calls = self.health("propose", self.write_diagnosis(diagnosis(header={"SCOPE": scope})))
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertEqual(len(self.creates(calls)), 1)
        path = self.write_diagnosis(diagnosis(header={"SCOPE": "banana"}))
        for command in ("propose", "apply"):
            with self.subTest(command=command):
                res, calls = self.health(command, path)
                self.assertEqual(res.returncode, 1)
                self.assertTrue(res.stderr.startswith("health:"), res.stderr)
                self.assertIn("project or factory", res.stderr)
                self.assertEqual(calls, [])

    def test_propose_refuses_project_scope(self):
        path = self.write_diagnosis(project_diagnosis(rule_block()))
        res, calls = self.health("propose", path)
        self.assertEqual(res.returncode, 1)
        self.assertTrue(res.stderr.startswith("health:"), res.stderr)
        self.assertIn(f"health apply {path}", res.stderr)
        self.assertEqual(calls, [])

    def test_propose_refuses_extra_arguments(self):
        path = self.write_diagnosis(diagnosis())
        for args in (("propose", "--yes", path), ("propose", path, "--yes"), ("propose", "--yes"),
                     ("propose", "--upstream"), ("propose", "--upstream", path, "--yes"),
                     ("propose", "--upstream", path, path), ("propose", path, "--upstream")):
            with self.subTest(args=args):
                res, calls = self.health(*args, input="y\n")
                self.assertEqual(res.returncode, 1)
                self.assertTrue(res.stderr.startswith("health: propose needs one diagnosis file; usage:"),
                                res.stderr)
                self.assertEqual(calls, [])


NOTE = "This fix changes files shipped from software-factory"


class UpstreamTest(FactoryTreeTest):
    """propose in an install (factory/UPSTREAM exists) and propose --upstream."""
    health, write_diagnosis, creates = ProposeTest.health, ProposeTest.write_diagnosis, ProposeTest.creates

    def setUp(self):
        super().setUp()
        (self.factory / "UPSTREAM").write_text("abc1234\n", encoding="utf-8")

    def upstream(self, text=None, input="y\n"):
        return self.health("propose", "--upstream", self.write_diagnosis(text or diagnosis()), input=input)

    def test_propose_in_install_adds_note(self):
        path = self.write_diagnosis(diagnosis())
        res, calls = self.health("propose", path)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(res.stdout.startswith("filed https://github.com/o/r/issues/99 "), res.stdout)
        self.assertIn(f"factory/bin/health propose --upstream {path}", res.stdout)
        self.assertEqual(res.stdout.count("\n"), 1)
        [create] = self.creates(calls)
        stdin = create["stdin"]
        self.assertTrue(stdin.startswith(NOTE), stdin)
        self.assertIn("health propose --upstream", stdin.split("\n\n", 1)[0])
        self.assertIn(f"\n\n{ISSUE_BODY}\n\n", stdin)
        self.assertTrue(stdin.endswith("\n\n<!-- factory-pattern: reviewer-code/sonnet no-result -->"), stdin)
        args = create["args"]
        self.assertEqual([args[i + 1] for i, a in enumerate(args) if a == "--label"], ["factory:proposed"])
        self.assertNotIn("--repo", args)

    def test_no_note_without_upstream_file(self):
        (self.factory / "UPSTREAM").unlink()
        res, calls = self.health("propose", self.write_diagnosis(diagnosis()))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout, "filed https://github.com/o/r/issues/99\n")
        self.assertEqual(self.creates(calls)[0]["stdin"],
                         f"{ISSUE_BODY}\n\n<!-- factory-pattern: reviewer-code/sonnet no-result -->")

    def test_upstream_refused_outside_install(self):
        (self.factory / "UPSTREAM").unlink()
        res, calls = self.upstream()
        self.assertEqual(res.returncode, 1)
        self.assertTrue(res.stderr.startswith("health:"), res.stderr)
        self.assertIn("factory/UPSTREAM", res.stderr)
        self.assertEqual(calls, [])

    def test_upstream_refuses_project_scope_and_fix_none(self):
        cases = {"project": project_diagnosis(rule_block()), "fix none": diagnosis(header={"FIX": "none"}),
                 "incomplete": diagnosis(sections={"Fix": None})}
        for name, text in cases.items():
            with self.subTest(name):
                res, calls = self.upstream(text)
                self.assertEqual(res.returncode, 1)
                self.assertTrue(res.stderr.startswith("health:"), res.stderr)
                self.assertEqual(calls, [])
                if name == "project":
                    self.assertIn("is SCOPE: project", res.stderr)
                    self.assertIn("health apply", res.stderr)
                if name == "fix none":
                    self.assertIn("proposes no fix", res.stderr)

    def test_upstream_sends_only_three_sections(self):
        res, calls = self.upstream()
        self.assertEqual(res.returncode, 0, res.stderr)
        [create] = self.creates(calls)
        args, stdin = create["args"], create["stdin"]
        self.assertEqual(args[args.index("--title") + 1], "Retry reviewers that miss their file")
        self.assertEqual(stdin, f"## Root cause\n{SECTIONS['Root cause']}\n\n## Fix\n{SECTIONS['Fix']}\n\n"
                                f"## Prediction\n{SECTIONS['Prediction']}")
        for leaked in (SECTIONS["Evidence"], SECTIONS["Summary"], SECTIONS["Category"], ISSUE_BODY,
                       "## Problem", "007, 013", "factory-pattern", NOTE, "## Evidence", "## Summary"):
            self.assertNotIn(leaked, stdin)
        self.assertIn(stdin, res.stdout)
        self.assertIn("marc-young/software-factory", res.stdout)
        self.assertIn("[y/N] ", res.stdout)
        self.assertTrue(res.stdout.endswith("filed https://github.com/o/r/issues/99\n"), res.stdout)

    def test_upstream_repo_from_config(self):
        for url in ("https://github.com/acme/sf.git", "https://github.com/acme/sf", "https://github.com/acme/sf/",
                    "git@github.com:acme/sf.git", "git@github.com:acme/sf"):
            with self.subTest(url=url):
                self.write_local_config({"upstream_url": url})
                res, calls = self.upstream()
                self.assertEqual(res.returncode, 0, res.stderr)
                [create] = self.creates(calls)
                self.assertEqual(create["args"][create["args"].index("--repo") + 1], "acme/sf")

    def test_upstream_repo_from_update(self):
        res, calls = self.upstream()
        self.assertEqual(res.returncode, 0, res.stderr)
        [create] = self.creates(calls)
        self.assertEqual(create["args"][create["args"].index("--repo") + 1], "marc-young/software-factory")

    def test_upstream_refuses_non_github_url(self):
        for url in ("https://gitlab.com/acme/sf.git", "/srv/git/software-factory", "C:/repos/sf",
                    "https://github.com/acme/sf/tree/main", "https://github.com/acme", 5):
            with self.subTest(url=url):
                self.write_local_config({"upstream_url": url})
                res, calls = self.upstream()
                self.assertEqual(res.returncode, 1)
                self.assertTrue(res.stderr.startswith("health:"), res.stderr)
                self.assertIn("isn't a GitHub repository", res.stderr)
                self.assertEqual(self.creates(calls), [])

    def test_upstream_refuses_without_any_url(self):
        update = self.factory / "bin" / "update"
        update.write_text(re.sub(r"(?m)^UPSTREAM_URL = .*\n", "", update.read_text(encoding="utf-8")),
                          encoding="utf-8")
        res, calls = self.upstream()
        self.assertEqual(res.returncode, 1)
        self.assertIn("no UPSTREAM_URL", res.stderr)
        self.assertEqual(calls, [])

    def test_upstream_asks_first(self):
        for answer in ("n\n", "\n", "", "no\n", "maybe\n"):
            with self.subTest(answer=answer):
                res, calls = self.upstream(input=answer)
                self.assertNotEqual(res.returncode, 0)
                self.assertTrue(res.stderr.startswith("health: filed nothing"), res.stderr)
                self.assertIn("[y/N] ", res.stdout)
                self.assertEqual(calls, [])
        for answer in ("y\n", " YES \n"):
            with self.subTest(answer=answer):
                res, calls = self.upstream(input=answer)
                self.assertEqual(res.returncode, 0, res.stderr)
                [create] = self.creates(calls)
                self.assertEqual(calls, [create])
                args = create["args"]
                self.assertIn("--repo", args)
                for flag in ("--label", "--assignee", "--yes"):
                    self.assertNotIn(flag, args)
                self.assertEqual(args[args.index("--body-file") + 1], "-")


RULE = "<!-- factory-rule: 2026-11-24-reviewer-code-no-result -->\nWrite the review file first.\n"


def rule_block(target="factory/local/reviewer-code.md", text=RULE):
    return f"```` {target}\n{text}````\n"


def project_diagnosis(local):
    return diagnosis(header={"SCOPE": "project"},
                     sections={"Issue": None, "Local change": f"Append one rule.\n\n{local}"})


class ApplyTest(FactoryTreeTest):
    def setUp(self):
        super().setUp()
        self.init_repo()
        self.git("config", "user.name", "t")
        self.git("config", "user.email", "t@t")
        self.git("config", "commit.gpgsign", "false")
        self.rule = self.factory / "local" / "reviewer-code.md"
        self.local_config = self.factory / "config.local.json"

    def write_diagnosis(self, text):
        path = self.factory / "health" / "diagnoses" / "2026-11-24-reviewer-code-no-result.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return str(path)

    def commit(self, *paths):
        self.git("add", "--", *paths)
        self.git("commit", "-q", "-m", "fixture")

    def commits(self):
        return int(self.git("rev-list", "--count", "HEAD").stdout)

    def refused(self, text, yes=True, input=None):
        """apply refuses the diagnosis with a health: message, writes no target and makes no commit."""
        before = self.commits()
        files = {p: p.read_bytes() for p in (self.rule, self.local_config) if p.exists()}
        args = ("--yes",) if yes else ()
        res = self.run_bin("health", "apply", self.write_diagnosis(text), *args, input=input)
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertTrue(res.stderr.startswith("health:"), res.stderr)
        self.assertEqual(self.commits(), before)
        self.assertEqual({p: p.read_bytes() for p in (self.rule, self.local_config) if p.exists()}, files)
        return res

    def test_appends_rule_and_commits(self):
        path = self.write_diagnosis(project_diagnosis(rule_block()))
        res = self.run_bin("health", "apply", path, "--yes")
        self.assertEqual(res.returncode, 0, res.stderr)
        sha = self.git("rev-parse", "--short", "HEAD").stdout.strip()
        self.assertTrue(res.stdout.endswith(f"applied {path}: {sha}\n"), res.stdout)
        self.assertIn("+++ b/factory/local/reviewer-code.md", res.stdout)
        self.assertEqual(self.rule.read_text(encoding="utf-8"), RULE)
        self.assertEqual(self.git("log", "-1", "--format=%s").stdout.strip(),
                         "Local rule: reviewer-code/sonnet no-result")
        self.assertIn("factory/health/diagnoses/2026-11-24-reviewer-code-no-result.md",
                      self.git("log", "-1", "--format=%b").stdout)
        self.assertEqual(self.git("status", "--porcelain", "--untracked-files=no").stdout, "")
        res = self.refused(project_diagnosis(rule_block()))
        self.assertIn("already applied", res.stderr)

    def test_appends_to_existing_file(self):
        self.rule.parent.mkdir()
        self.rule.write_bytes(b"# Code review\n\n- An old rule.")
        self.commit("factory/local/reviewer-code.md")
        res = self.run_bin("health", "apply", "--yes", self.write_diagnosis(project_diagnosis(rule_block())))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.rule.read_bytes().decode("utf-8"), "# Code review\n\n- An old rule.\n" + RULE)
        self.assertEqual(self.commits(), 3)

    def test_merges_config(self):
        self.write_local_config({"ports": {"base": 6100}, "protected_paths": ["a"]})
        self.commit("factory/config.local.json")
        block = rule_block("factory/config.local.json", '{"ports": {"step": 20}, "protected_paths": ["b"]}\n')
        res = self.run_bin("health", "apply", self.write_diagnosis(project_diagnosis(block)), "--yes")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(json.loads(self.local_config.read_text(encoding="utf-8")),
                         {"ports": {"base": 6100, "step": 20}, "protected_paths": ["b"]})
        self.assertEqual(self.git("status", "--porcelain", "--untracked-files=no").stdout, "")
        self.assertEqual(self.git("log", "-1", "--format=%s").stdout.strip(),
                         "Local rule: reviewer-code/sonnet no-result")
        res = self.refused(project_diagnosis(block))
        self.assertIn("changes nothing", res.stderr)

    def test_creates_config(self):
        block = rule_block("factory/config.local.json", '{"merge_gate": "always"}\n')
        res = self.run_bin("health", "apply", self.write_diagnosis(project_diagnosis(block)), "--yes")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.local_config.read_bytes().decode("utf-8"), '{\n  "merge_gate": "always"\n}\n')

    def test_refuses_targets(self):
        targets = ["factory/checks.sh", "factory/metrics.sh", "factory/config.json", ".claude/settings.json",
                   "factory/local/../checks.sh", "factory/local/a/b.md", str(self.factory / "local" / "x.md"),
                   "factory\\local\\x.md", "Factory/local/x.md", "factory/LOCAL/x.md", "factory/local/x.txt"]
        for target in targets:
            with self.subTest(target=target):
                res = self.refused(project_diagnosis(rule_block(target)))
                self.assertIn("can't be applied", res.stderr)
        self.refused(project_diagnosis(rule_block() + "\n" + rule_block("factory/checks.sh", "exit 0\n")))
        self.assertFalse((self.factory / "local").exists())
        self.assertFalse((self.factory / "checks.sh").exists())

    def test_refuses_bad_diagnoses(self):
        cases = {
            "factory scope": diagnosis(),
            "fix none": diagnosis(header={"FIX": "none", "SCOPE": "project"},
                                  sections={"Issue": None, "Local change": "None."}),
            "no local change": diagnosis(header={"SCOPE": "project"}),
            "no block": project_diagnosis("Change factory/checks.sh by hand, as ## Fix says."),
            "unterminated": project_diagnosis(rule_block()[:-5]),
            "same target twice": project_diagnosis(rule_block() + rule_block()),
            "no marker": project_diagnosis(rule_block(text="Write the review file first.\n")),
            "wrong marker": project_diagnosis(rule_block(text=RULE.replace("no-result", "denials"))),
            "json list": project_diagnosis(rule_block("factory/config.local.json", "[1]\n")),
            "not json": project_diagnosis(rule_block("factory/config.local.json", "{ports\n")),
        }
        for name, text in cases.items():
            with self.subTest(name):
                res = self.refused(text)
                if name == "factory scope":
                    self.assertIn("health propose", res.stderr)
                if name == "no block":
                    self.assertIn("nothing to apply", res.stderr)

    def test_refuses_dirty_tree(self):
        self.rule.parent.mkdir()
        self.rule.write_text("- An old rule.\n", encoding="utf-8")
        (self.factory.parent / "notes.txt").write_text("a\n", encoding="utf-8")
        self.commit("factory/local/reviewer-code.md", "notes.txt")
        (self.factory.parent / "notes.txt").write_text("b\n", encoding="utf-8")
        res = self.refused(project_diagnosis(rule_block()))
        self.assertIn("uncommitted", res.stderr)
        self.assertEqual(self.rule.read_text(encoding="utf-8"), "- An old rule.\n")

    def test_refuses_untracked_target(self):
        self.write_local_config({"ports": {"base": 6100}})
        res = self.refused(project_diagnosis(rule_block("factory/config.local.json", '{"ports": {"step": 20}}\n')))
        self.assertIn("isn't tracked", res.stderr)

    def test_asks_before_applying(self):
        for answer in ("n\n", "", "yess\n"):
            with self.subTest(answer=answer):
                res = self.refused(project_diagnosis(rule_block()), yes=False, input=answer)
                self.assertIn("+++ b/factory/local/reviewer-code.md", res.stdout)
                self.assertIn("Apply and commit? [y/N] ", res.stdout)
                self.assertIn("nothing applied", res.stderr)
                self.assertFalse(self.rule.exists())
        res = self.run_bin("health", "apply", self.write_diagnosis(project_diagnosis(rule_block())), input="Y\n")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.rule.read_text(encoding="utf-8"), RULE)

    def test_bad_arguments(self):
        path = self.write_diagnosis(project_diagnosis(rule_block()))
        for args in ((), ("--yes",), (path, "--force"), (path, path), (path, "--yes", "--yes")):
            with self.subTest(args=args):
                res = self.run_bin("health", "apply", *args)
                self.assertEqual(res.returncode, 1)
                self.assertIn("usage: health", res.stderr)
                self.assertIn("health apply <diagnosis> [--yes]", res.stderr)
        self.assertFalse(self.rule.exists())


class ModeTest(FactoryTreeTest):
    def setUp(self):
        super().setUp()
        self.init_repo()
        self.git("config", "user.name", "t")
        self.git("config", "user.email", "t@t")
        self.git("config", "commit.gpgsign", "false")
        self.env["FACTORY_GH"] = str(self.factory.parent / "no-gh.py")  # mode must never run it

    def write_diagnosis(self, text):
        path = self.factory / "health" / "diagnoses" / "2026-11-24-reviewer-code-no-result.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return str(path)

    def tree(self):
        """Every file under the temp repo with its bytes, and the commit count."""
        root = self.factory.parent
        files = {p: p.read_bytes() for p in root.rglob("*") if p.is_file() and ".git" not in p.parts}
        return files, self.git("rev-list", "--all", "--count").stdout

    def mode(self, *args):
        before = self.tree()
        res = self.run_bin("health", "mode", *args)
        self.assertEqual(self.tree(), before)
        return res

    def test_apply(self):
        cases = {
            "rule": rule_block(),
            "config": rule_block("factory/config.local.json", '{"merge_gate": "always"}\n'),
            "both": rule_block() + "\n" + rule_block("factory/config.local.json", '{"merge_gate": "always"}\n'),
        }
        for name, local in cases.items():
            with self.subTest(name):
                res = self.mode(self.write_diagnosis(project_diagnosis(local)))
                self.assertEqual((res.returncode, res.stdout, res.stderr), (0, "APPLY\n", ""))

    def test_manual(self):
        res = self.mode(self.write_diagnosis(project_diagnosis("Change factory/checks.sh by hand, as ## Fix says.")))
        self.assertEqual((res.returncode, res.stdout, res.stderr), (0, "MANUAL\n", ""))

    def test_fails_like_apply(self):
        cases = {
            "factory scope": diagnosis(),
            "explicit factory scope": diagnosis(header={"SCOPE": "factory"}),
            "fix none": diagnosis(header={"FIX": "none", "SCOPE": "project"},
                                  sections={"Issue": None, "Local change": "None."}),
            "no local change": diagnosis(header={"SCOPE": "project"}),
            "unterminated": project_diagnosis(rule_block()[:-5]),
            "no target": project_diagnosis("```\n" + RULE + "```\n"),
            "same target twice": project_diagnosis(rule_block() + rule_block()),
            "checks.sh": project_diagnosis(rule_block("factory/checks.sh", "exit 0\n")),
            "rule and checks.sh": project_diagnosis(rule_block() + "\n" + rule_block("factory/checks.sh", "exit 0\n")),
            "outside": project_diagnosis(rule_block("factory/local/../checks.sh")),
        }
        for name, text in cases.items():
            with self.subTest(name):
                path = self.write_diagnosis(text)
                res = self.mode(path)
                self.assertEqual(res.returncode, 1, res.stdout)
                self.assertEqual(res.stdout, "")
                self.assertTrue(res.stderr.startswith("health:"), res.stderr)
                applied = self.run_bin("health", "apply", path, "--yes")
                self.assertEqual(applied.returncode, 1)
                self.assertEqual(res.stderr, applied.stderr)
        res = self.mode(str(self.factory / "health" / "diagnoses" / "missing.md"))
        self.assertEqual((res.returncode, res.stdout), (1, ""))
        self.assertIn("can't be read", res.stderr)

    def test_skips_state_checks(self):
        # apply refuses these for the repo's state or the block's content; mode still says APPLY.
        (self.factory.parent / "notes.txt").write_text("a\n", encoding="utf-8")
        self.git("add", "notes.txt")
        self.git("commit", "-q", "-m", "fixture")
        (self.factory.parent / "notes.txt").write_text("b\n", encoding="utf-8")
        res = self.mode(self.write_diagnosis(project_diagnosis(rule_block(text="No marker.\n"))))
        self.assertEqual((res.returncode, res.stdout), (0, "APPLY\n"), res.stderr)

    def test_bad_arguments(self):
        path = self.write_diagnosis(project_diagnosis(rule_block()))
        for args in ((), ("--yes",), (path, path), (path, "--yes"), ("-x",)):
            with self.subTest(args=args):
                res = self.mode(*args)
                self.assertEqual((res.returncode, res.stdout), (1, ""))
                self.assertIn("usage: health", res.stderr)
                self.assertIn("health mode <diagnosis>", res.stderr)
        res = self.run_bin("health", "bogus-arg")
        self.assertEqual(res.returncode, 1)
        self.assertIn("health mode <diagnosis>", res.stderr)


RULE_ID = "2026-11-24-reviewer-code-no-result"
PREDICTION = "`reviewer-code/sonnet no-result`: 6/37 (0.162) now, target 0.05, over 3 runs"
COMMITTED = "2026-02-01T00:00:00Z"


def later(n):
    return f"2026-03-01T00:{n:02d}:00Z"


def earlier(n):
    return f"2026-01-15T00:{n:02d}:00+00:00"


class RulesTest(FactoryTreeTest):
    def setUp(self):
        super().setUp()
        self.init_repo()
        self.git("config", "user.name", "t")
        self.git("config", "user.email", "t@t")
        self.git("config", "commit.gpgsign", "false")

    def write_rule(self, rule_id=RULE_ID, agent="reviewer-code"):
        path = self.factory / "local" / f"{agent}.md"
        path.parent.mkdir(exist_ok=True)
        old = path.read_text(encoding="utf-8") if path.exists() else ""
        path.write_text(f"{old}<!-- factory-rule: {rule_id} -->\nA rule.\n", encoding="utf-8")
        return f"factory/local/{agent}.md"

    def commit(self, path, date=COMMITTED):
        self.git("add", "--", path)
        env = dict(os.environ, GIT_COMMITTER_DATE=date, GIT_AUTHOR_DATE=date)
        subprocess.run(["git", "commit", "-q", "-m", "rule"], cwd=self.factory.parent, env=env, check=True,
                       capture_output=True)

    def write_diagnosis(self, rule_id=RULE_ID, prediction=PREDICTION, pattern="reviewer-code/sonnet no-result"):
        path = self.factory / "health" / "diagnoses" / f"{rule_id}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(diagnosis(header={"PATTERN": pattern, "SCOPE": "project"},
                                  sections={"Prediction": prediction, "Issue": None,
                                            "Local change": "None."}), encoding="utf-8")

    def write_runs(self, job_id, runs):
        d = self.jobs / job_id
        d.mkdir(exist_ok=True)
        (d / "agent-runs.json").write_text(json.dumps({"runs": runs}), encoding="utf-8")
        return d

    def rules(self, *args):
        res = self.run_bin("health", "rules", *args)
        self.assertEqual(res.returncode, 0, res.stderr)
        return res.stdout

    def committed_rule(self, results):
        """A committed rule with its diagnosis, and one run after the commit for each failed flag in results."""
        self.commit(self.write_rule())
        self.write_diagnosis()
        self.write_runs("040-a", [run(i, started=later(i), file_first_try=not failed)
                                  for i, failed in enumerate(results)])

    def test_ok(self):
        self.committed_rule([False] * 4)
        self.assertEqual(self.rules(), f"RULE  {RULE_ID}  reviewer-code/sonnet no-result  "
                                       "0.162 -> 0.000 (0/4)  target 0.050  ok\n")

    def test_missed(self):
        self.committed_rule([True, False, True, False])
        self.assertEqual(self.rules(), f"RULE  {RULE_ID}  reviewer-code/sonnet no-result  "
                                       "0.162 -> 0.500 (2/4)  target 0.050  missed\n")

    def test_too_few_runs(self):
        self.committed_rule([False, False])
        self.assertEqual(self.rules(), f"RULE  {RULE_ID}  reviewer-code/sonnet no-result  "
                                       "0.162 -> 0.000 (0/2)  target 0.050  too-few-runs\n")

    def test_no_runs_since(self):
        self.committed_rule([])
        self.assertEqual(self.rules(), f"RULE  {RULE_ID}  reviewer-code/sonnet no-result  "
                                       "0.162 -> - (0/0)  target 0.050  too-few-runs\n")

    def test_runs_before_commit_not_counted(self):
        self.committed_rule([False] * 4)
        self.write_runs("030-b", [run(i, started=earlier(i), file_first_try=False) for i in range(5)]
                        + [run(9, started=None, file_first_try=False), run(8, started="soon", file_first_try=False)])
        self.assertEqual(self.rules(), f"RULE  {RULE_ID}  reviewer-code/sonnet no-result  "
                                       "0.162 -> 0.000 (0/4)  target 0.050  ok\n")

    def test_z_and_fractional_timestamps(self):
        self.commit(self.write_rule())
        self.write_diagnosis()
        stamps = ["2026-03-01T00:00:00Z", "2026-03-01T00:00:00.5Z", "2026-03-01T00:00:00.1234567Z",
                  "2026-03-01T00:00:00.123+00:00", "2026-01-31T23:59:59.99Z", "2026-03-01T00:00:00"]
        self.write_runs("040-a", [run(i, started=s, file_first_try=i % 2 == 0) for i, s in enumerate(stamps)])
        # The last two runs are left out: one is before the commit, one has no timezone.
        self.assertEqual(self.rules(), f"RULE  {RULE_ID}  reviewer-code/sonnet no-result  "
                                       "0.162 -> 0.500 (2/4)  target 0.050  missed\n")

    def test_gate_fail_anchor(self):
        self.commit(self.write_rule())
        self.write_diagnosis(pattern="builder/opus gate-fail",
                             prediction="`builder/opus gate-fail`: 3/6 (0.5) now, target 0.2, over 2 runs.")
        for k, (started, gate) in enumerate([(earlier(1), "FAIL"), (later(1), "PASS"), (later(2), "FAIL")]):
            d = self.write_runs(f"04{k}-a", [run(k, agent="builder", model="claude-opus-5-5", started=started)])
            (d / "round-1").mkdir()
            (d / "round-1" / "checks.md").write_text(f"GATE: {gate}\n", encoding="utf-8")
            (d / "round-2").mkdir()
            (d / "round-2" / "checks.md").write_text("GATE: FAIL\n", encoding="utf-8")  # builder/?, no time
        self.assertEqual(self.rules(), f"RULE  {RULE_ID}  builder/opus gate-fail  "
                                       "0.500 -> 0.500 (1/2)  target 0.200  missed\n")

    def test_escapes_anchor(self):
        self.commit(self.write_rule())
        self.write_diagnosis(pattern="job/- escapes",
                             prediction="`job/- escapes`: 3/10 (0.3) now, target 0.1, over 2 runs")
        for job_id, started, escaped in [("041-a", "2026-01-01T00:00:00Z", True), ("042-b", later(1), False),
                                         ("043-c", later(2), False), ("044-d", None, True)]:
            self.write_runs(job_id, [run(1)])
            if started:
                (self.jobs / job_id / "job.json").write_text(json.dumps({"started": started}), encoding="utf-8")
            if escaped:
                (self.jobs / job_id / "feedback-1.md").write_text("More.\n", encoding="utf-8")
        self.assertEqual(self.rules(), f"RULE  {RULE_ID}  job/- escapes  "
                                       "0.300 -> 0.000 (0/2)  target 0.100  ok\n")

    def test_short_statuses(self):
        self.write_rule("a-missing")
        self.write_rule("b-free-text")
        self.write_rule("c-pattern-mismatch")
        self.commit(self.write_rule("d-ok", agent="builder"))
        self.commit("factory/local/reviewer-code.md")
        self.write_rule("e-uncommitted")
        self.write_rule("../f-escape")
        self.write_diagnosis("b-free-text", prediction=SECTIONS["Prediction"])
        self.write_diagnosis("c-pattern-mismatch", pattern="reviewer-code/opus no-result")
        self.write_diagnosis("d-ok")
        self.write_diagnosis("e-uncommitted")
        self.write_runs("040-a", [run(i, started=later(i)) for i in range(3)])
        self.assertEqual(self.rules(), "RULE  ../f-escape  no-diagnosis\n"
                                       "RULE  a-missing  no-diagnosis\n"
                                       "RULE  b-free-text  no-prediction\n"
                                       "RULE  c-pattern-mismatch  no-prediction\n"
                                       "RULE  d-ok  reviewer-code/sonnet no-result  "
                                       "0.162 -> 0.000 (0/3)  target 0.050  ok\n"
                                       "RULE  e-uncommitted  uncommitted\n")

    def test_no_rules(self):
        self.assertEqual(self.rules(), "RULES: none\n")
        (self.factory / "local").mkdir()
        (self.factory / "local" / "builder.md").write_text("- A rule with no marker.\n", encoding="utf-8")
        self.assertEqual(self.rules(), "RULES: none\n")

    def test_refuses_arguments(self):
        for args in (["extra"], ["--json"]):
            with self.subTest(args=args):
                res = self.run_bin("health", "rules", *args)
                self.assertEqual(res.returncode, 1)
                self.assertTrue(res.stderr.startswith("health:"), res.stderr)
                self.assertIn("health rules", res.stderr)

    def test_plain_health_unchanged(self):
        self.write_runs("040-a", [run(i, started=earlier(i), file_first_try=False) for i in range(3)])
        self.write_runs("041-b", [run(i, started=None, file_first_try=False) for i in range(3)])
        before = (self.run_bin("health").stdout, self.run_bin("health", "--json").stdout)
        self.assertEqual(before[0], "PATTERN  reviewer-code/sonnet  no-result  6/6 runs  2 jobs  040,041\n")
        self.commit(self.write_rule())
        self.write_diagnosis()
        self.assertEqual((self.run_bin("health").stdout, self.run_bin("health", "--json").stdout), before)
        self.assertEqual(self.rules(), f"RULE  {RULE_ID}  reviewer-code/sonnet no-result  "
                                       "0.162 -> - (0/0)  target 0.050  too-few-runs\n")


class DashboardKindsTest(unittest.TestCase):
    def test_dashboard_kinds_match_health(self):
        repo = Path(__file__).resolve().parents[1]
        health = (repo / "factory" / "bin" / "health").read_text(encoding="utf-8")
        dashboard = (repo / "factory" / "dashboard.html").read_text(encoding="utf-8")
        kinds = re.search(r"^KINDS = \(([^)]*)\)", health, re.M)
        pattern_kinds = re.search(r"^const PATTERN_KINDS = \[([^\]]*)\]$", dashboard, re.M)
        self.assertIsNotNone(kinds)
        self.assertIsNotNone(pattern_kinds)
        self.assertEqual(re.findall(r"'([^']*)'", pattern_kinds.group(1)), re.findall(r'"([^"]*)"', kinds.group(1)))


if __name__ == "__main__":
    unittest.main()
