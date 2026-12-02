"""Smoke tests for factory/bin/job's offline commands."""

import json
import os
import re
import subprocess
import time
import unittest
from datetime import datetime, timezone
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


class ReviewTest(FactoryTreeTest):
    """`job review` saves a routed reviewer's review for the current round, or refuses."""

    REVIEW = "VERDICT: PASS\n\n## Summary\n- x\n"
    AGENTS = {"reviewers": {"code": "sonnet", "security": "opus"}}

    def setUp(self):
        super().setUp()
        self.make_job("001-fixture", stage="review", round=1)
        self.set_job(agents=self.AGENTS)
        self.round = self.jobs / "001-fixture" / "round-1"

    def set_job(self, **fields):
        path = self.jobs / "001-fixture" / "job.json"
        job = json.loads(path.read_text(encoding="utf-8"))
        job.update(fields)
        path.write_text(json.dumps(job, indent=2) + "\n", encoding="utf-8")

    def review(self, reviewer, text):
        return self.run_bin("job", "review", "001-fixture", reviewer, input=text)

    def assert_refused(self, res):
        self.assertNotEqual(res.returncode, 0)
        self.assertTrue(res.stderr.startswith("job:"), res.stderr)
        self.assertEqual(res.stdout, "")

    def test_save_writes_review_and_prints_path_and_verdict(self):
        job_json = self.jobs / "001-fixture" / "job.json"
        before = job_json.read_text(encoding="utf-8")
        res = self.review("code", self.REVIEW)
        self.assertEqual(res.returncode, 0, res.stderr)
        path = self.round / "review-code.md"
        self.assertEqual(res.stdout, f"{path.resolve().as_posix()}: VERDICT: PASS\n")
        self.assertEqual(path.read_text(encoding="utf-8"), self.REVIEW)
        self.assertEqual(job_json.read_text(encoding="utf-8"), before)

    def test_refusals_write_nothing(self):
        cases = [
            ("stage", {"stage": "build"}, "code", self.REVIEW, "build"),
            ("unrouted", {}, "ux", self.REVIEW, "code, security"),
            ("path-like", {}, "../code", self.REVIEW, "code, security"),
            ("no agents", {"agents": None}, "code", self.REVIEW, "none"),
            ("first line", {}, "code", "Verdict: pass\n\n## Summary\n- x\n", "VERDICT: PASS"),
            ("empty", {}, "code", "", "VERDICT: PASS"),
        ]
        for name, fields, reviewer, text, reason in cases:
            with self.subTest(name):
                self.set_job(**{"stage": "review", "agents": self.AGENTS, **fields})
                res = self.review(reviewer, text)
                self.assert_refused(res)
                self.assertIn(reason, res.stderr)
                self.assertEqual(list(self.factory.parent.rglob("review-*")), [])

    def test_second_save_replaces_first(self):
        first = "VERDICT: CHANGES\n\n## Findings\n1. fix it\n"
        self.assertEqual(self.review("code", first).returncode, 0)
        res = self.review("code", self.REVIEW)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual((self.round / "review-code.md").read_text(encoding="utf-8"), self.REVIEW)

    def test_sync_records_saved_review(self):
        self.assertEqual(self.review("code", self.REVIEW).returncode, 0)
        res = self.run_bin("job", "sync", "001-fixture")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("code:PASS", res.stdout)
        self.assertEqual(self.read_job("001-fixture")["reviews"], {"code": "PASS", "security": "pending"})

    def test_refused_save_leaves_existing_review(self):
        self.assertEqual(self.review("code", self.REVIEW).returncode, 0)
        self.assert_refused(self.review("code", "Verdict: pass\n"))
        self.assertEqual((self.round / "review-code.md").read_text(encoding="utf-8"), self.REVIEW)


EXAMPLE_METRICS = {"groups": [
    {"name": "Habit hooks",
     "metrics": {"caught": 7, "cleared": 7, "genuine": [5, 6], "runs": 3},
     "card": ["cleared", "genuine"],
     "breakdown": {"S3776": 3, "S138": 2}},
]}


def group(**fields):
    return {"name": "g", "metrics": {"a": 1}, **fields}


class MetricsTest(FactoryTreeTest):
    """`job sync` runs an optional factory/metrics.sh and stores its validated output."""

    def setUp(self):
        super().setUp()
        self.make_job("001-fixture", stage="spec")
        (self.jobs / "001-fixture" / "spec.md").write_text("# Spec\n", encoding="utf-8")
        self.script = self.factory / "metrics.sh"

    def stub(self, body):
        self.script.write_text(body, encoding="utf-8", newline="\n")

    def stub_output(self, data):
        self.stub(f"cat <<'EOF'\n{json.dumps(data)}\nEOF\n")

    def sync(self):
        res = self.run_bin("job", "sync", "001-fixture")
        self.assertEqual(res.returncode, 0, res.stderr)
        return self.read_job("001-fixture")

    def assert_fails(self, needle=""):
        job = self.sync()
        self.assertIsNone(job["metrics"])
        error = job["metrics_error"]
        self.assertTrue(error, job)
        self.assertNotIn("\n", error)
        self.assertLessEqual(len(error), 200)
        self.assertIn(needle, error)
        return error

    def assert_advance_succeeds(self):
        res = self.run_bin("job", "advance", "001-fixture", "build")
        self.assertEqual(res.returncode, 0, res.stderr)
        job = self.read_job("001-fixture")
        self.assertEqual(job["stage"], "build")
        self.assertIsNone(job["metrics"])
        self.assertTrue(job["metrics_error"])

    def test_valid_output_is_stored(self):
        self.stub_output(EXAMPLE_METRICS)
        job = self.sync()
        self.assertEqual(job["metrics"], EXAMPLE_METRICS)
        self.assertIsNone(job["metrics_error"])

    def test_script_gets_absolute_job_folder_and_runs_in_main_checkout(self):
        # pwd -W: Git Bash's Windows form of the working directory, so Python can compare it.
        self.stub('printf \'%s\' "$1" > "$1/arg.txt"\n'
                  '(pwd -W 2>/dev/null || pwd) > "$1/cwd.txt"\n'
                  'printf \'{"groups": []}\'\n')
        job = self.sync()
        self.assertEqual(job["metrics"], {"groups": []})
        folder = self.jobs / "001-fixture"
        arg = (folder / "arg.txt").read_text(encoding="utf-8")
        self.assertTrue(Path(arg).is_absolute(), arg)
        self.assertEqual(Path(arg).resolve(), folder.resolve())
        cwd = (folder / "cwd.txt").read_text(encoding="utf-8").strip()
        self.assertEqual(Path(cwd).resolve(), self.factory.parent.resolve())

    def test_no_script_gives_no_metrics_and_no_error(self):
        job = self.sync()
        self.assertIsNone(job["metrics"])
        self.assertIsNone(job["metrics_error"])

    def test_nonzero_exit(self):
        self.stub("exit 3\n")
        self.assertIn("3", self.assert_fails("exited"))
        self.assert_advance_succeeds()

    def test_timeout_kills_script_and_its_children(self):
        self.env["FACTORY_METRICS_TIMEOUT"] = "1"
        self.stub("sleep 30 &\nsleep 30\n")
        start = time.monotonic()
        self.assert_fails("within")
        self.assert_advance_succeeds()
        self.assertLess(time.monotonic() - start, 15)

    def test_output_that_isnt_json(self):
        self.stub("echo not json\n")
        self.assert_fails("JSON")
        self.assert_advance_succeeds()

    def test_over_limit_output(self):
        self.stub_output({"groups": [group(metrics={f"m{i}": i for i in range(13)})]})
        self.assert_fails("groups[0].metrics has 13 entries (max 12)")
        self.assert_advance_succeeds()

    def test_refusals(self):
        cases = {
            "6 groups": {"groups": [group(name=f"g{i}") for i in range(6)]},
            "13 metrics": {"groups": [group(metrics={f"m{i}": 1 for i in range(13)})]},
            "21 breakdown entries": {"groups": [group(breakdown={f"b{i}": 1 for i in range(21)})]},
            "41-character name": {"groups": [group(name="x" * 41)]},
            "empty key": {"groups": [group(metrics={"": 1})]},
            "num > den": {"groups": [group(metrics={"r": [3, 2]})]},
            "negative count": {"groups": [group(metrics={"a": -1})]},
            "card key missing": {"groups": [group(card=["b"])]},
            "boolean value": {"groups": [group(metrics={"a": True})]},
            "float value": {"groups": [group(metrics={"a": 1.5})]},
            "unknown top-level key": {"groups": [], "extra": 1},
            "unknown group key": {"groups": [group(colour="red")]},
            "duplicate group name": {"groups": [group(), group()]},
        }
        for why, data in cases.items():
            with self.subTest(why):
                self.stub_output(data)
                self.assert_fails("refused")

    def test_nan_is_refused(self):
        self.stub('echo \'{"groups": [{"name": "g", "metrics": {"a": NaN}}]}\'\n')
        self.assert_fails("refused")

    def test_limits_are_inclusive(self):
        data = {"groups": [group(name=f"{i}" * 40, metrics={f"m{j}": [0, 0] for j in range(12)},
                                 breakdown={f"b{j}": 0 for j in range(20)}, card=["m0", "m11"])
                           for i in range(5)]}
        self.stub_output(data)
        job = self.sync()
        self.assertIsNone(job["metrics_error"])
        self.assertEqual(job["metrics"], data)

    def test_success_clears_earlier_error(self):
        self.stub("exit 1\n")
        self.assert_fails()
        self.stub_output(EXAMPLE_METRICS)
        job = self.sync()
        self.assertEqual(job["metrics"], EXAMPLE_METRICS)
        self.assertIsNone(job["metrics_error"])


T0 = datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp()


def stamp(n):
    """The transcript timestamp n seconds after T0."""
    return datetime.fromtimestamp(T0 + n, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def user(n, content):
    return {"type": "user", "timestamp": stamp(n), "message": {"role": "user", "content": content}}


def assistant(n, *blocks, model="claude-sonnet-5-5", **extra):
    return {"type": "assistant", "timestamp": stamp(n), **extra,
            "message": {"id": f"msg-{n}", "model": model, "role": "assistant", "content": list(blocks)}}


def tool(id, name, **input):
    return {"type": "tool_use", "id": id, "name": name, "input": input}


def result(n, id, is_error=False, content="ok"):
    return user(n, [{"type": "tool_result", "tool_use_id": id, "is_error": is_error, "content": content}])


def handback(n, id, message="done"):
    return assistant(n, tool(id, "SubagentHandback", message=message))


class AgentRunsTest(FactoryTreeTest):
    """`job sync` records each subagent's run in agent-runs.json and adds the Factory metrics group."""

    def setUp(self):
        super().setUp()
        self.make_job("001-fixture", stage="spec")
        self.dir = self.jobs / "001-fixture"
        (self.dir / "spec.md").write_text("# Spec\n", encoding="utf-8")
        root = str(self.factory.parent.resolve())
        self.subagents = (Path(self.env["CLAUDE_CONFIG_DIR"]) / "projects" / re.sub(r"[^A-Za-z0-9]", "-", root)
                          / "session" / "subagents")
        self.subagents.mkdir(parents=True)

    def prompt(self, text=""):
        return user(0, f"Job: 001-fixture. Job folder: {self.dir.resolve().as_posix()}/. Issue: #1. {text}")

    def transcript(self, agent_id, agent, entries, finished=True):
        path = self.subagents / f"agent-{agent_id}.jsonl"
        path.write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")
        meta = {"agentType": agent, "model": "sonnet", "finished": finished}
        (self.subagents / f"agent-{agent_id}.meta.json").write_text(json.dumps(meta), encoding="utf-8")
        return path

    def write_file(self, rel, text, at):
        path = self.dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        os.utime(path, (T0 + at, T0 + at))

    def spec_writer(self):
        spec = (self.dir / "spec.md").resolve()
        return self.transcript("a1", "spec-writer", [
            self.prompt(),
            assistant(1, tool("t1", "Read", file_path=str(spec))),
            result(2, "t1"),
            assistant(3, tool("t2", "Write", file_path=str(spec).replace("/", "\\"), content="# Spec\n")),
            result(4, "t2"),
            handback(5, "h1"),
        ])

    def sync(self):
        res = self.run_bin("job", "sync", "001-fixture")
        self.assertEqual(res.returncode, 0, res.stderr)
        return self.read_job("001-fixture")

    def runs(self):
        return json.loads((self.dir / "agent-runs.json").read_text(encoding="utf-8"))["runs"]

    def factory_group(self, job):
        group = job["metrics"]["groups"][-1]
        self.assertEqual(group["name"], "Factory")
        self.assertEqual(group["card"], ["no-result"])
        return group

    def reviewer_code(self, *entries):
        return self.transcript("r1", "reviewer-code", [self.prompt("Review round 1."), *entries])

    def test_no_transcripts_writes_no_run_log(self):
        job = self.sync()
        self.assertIsNone(job["metrics"])
        self.assertIsNone(job["metrics_error"])
        self.assertFalse((self.dir / "agent-runs.json").exists())

    def test_clean_run(self):
        self.spec_writer()
        job = self.sync()
        self.assertIsNone(job["metrics_error"])
        self.assertEqual(self.runs(), [{
            "id": "a1", "agent": "spec-writer", "model": "claude-sonnet-5-5", "round": None,
            "started": stamp(0), "ended": stamp(5), "tool_calls": 2, "resumes": 0, "file": "spec.md",
            "file_first_try": True, "recovered": None, "end": "handback", "verdict": None,
            "tool_errors": 0, "denials": 0, "looked_at": None,
        }])
        self.assertEqual(self.factory_group(job), {"name": "Factory", "metrics": {
            "no-result": [0, 1], "recovered": [0, 0], "abnormal ends": 0,
            "changes asked": [0, 0], "verdict mismatch": 0, "denials": 0, "tool errors": 0,
            "looked at nothing": 0, "gate fails": [0, 0], "flaky passes": 0, "escapes": 0,
        }, "card": ["no-result"]})

    def test_reviewer_saves_review_after_resume(self):
        self.reviewer_code(
            handback(2, "h1", "I reviewed it."),
            user(3, "The coordinator sent a message while you were working:\nJob: 001-fixture. Save your review."),
            assistant(4, tool("t1", "Bash", command="factory/bin/job review 001-fixture code <<'EOF'")),
            result(5, "t1"),
            handback(6, "h2", "VERDICT: PASS"),
        )
        self.write_file("round-1/review-code.md", "VERDICT: PASS\n", at=5)
        group = self.factory_group(self.sync())
        self.assertEqual(group["metrics"]["no-result"], [1, 1])
        self.assertEqual(group["metrics"]["recovered"], [1, 1])
        self.assertEqual(group["breakdown"], {"no-result reviewer-code/sonnet": 1})
        [row] = self.runs()
        self.assertEqual((row["resumes"], row["file"], row["end"], row["verdict"], row["round"]),
                         (1, "round-1/review-code.md", "handback", "PASS", 1))

    def test_file_already_complete_is_not_a_no_result(self):
        self.write_file("build.md", "STATUS: READY (round 1)\n", at=1)
        self.transcript("b1", "builder", [
            self.prompt("Build round 1."),
            handback(5, "h1"),
            user(6, "Job: 001-fixture. You handed back early; finish."),
            handback(7, "h2"),
        ])
        group = self.factory_group(self.sync())
        [row] = self.runs()
        self.assertIs(row["file_first_try"], True)
        self.assertEqual(row["resumes"], 1)
        self.assertEqual(group["metrics"]["no-result"], [0, 1])

    def test_usage_limit_end(self):
        self.transcript("b1", "builder", [
            self.prompt("Build round 1."),
            assistant(1, {"type": "text", "text": "Working."}),
            assistant(2, {"type": "text", "text": "You've hit your limit."}, model="<synthetic>",
                      isApiErrorMessage=True, apiError="usage_limit_reached", error="rate_limit"),
        ], finished=False)
        group = self.factory_group(self.sync())
        [row] = self.runs()
        self.assertEqual((row["end"], row["model"], row["file_first_try"]), ("limit", "claude-sonnet-5-5", None))
        self.assertEqual(group["metrics"]["abnormal ends"], 1)
        self.assertEqual(group["breakdown"], {"end limit": 1})

    def test_verdict_mismatch(self):
        self.reviewer_code(
            assistant(1, tool("t1", "Bash", command="factory/bin/job review 1 code <<'EOF'")),
            result(2, "t1"),
            handback(3, "h1", "VERDICT: PASS\n\nAll good."),
        )
        self.write_file("round-1/review-code.md", "VERDICT: CHANGES\n", at=2)
        group = self.factory_group(self.sync())
        self.assertEqual(group["metrics"]["verdict mismatch"], 1)
        self.assertEqual(group["metrics"]["changes asked"], [1, 1])
        self.assertEqual(group["metrics"]["no-result"], [0, 1])
        self.assertEqual(group["breakdown"], {"changes code": 1})

    def test_denials_and_tool_errors(self):
        self.transcript("u1", "reviewer-ui", [
            self.prompt("Review round 1."),
            assistant(1, tool("t1", "Bash", command="npm run dev")),
            result(2, "t1", True, "Permission for this action was denied by the Claude Code auto mode classifier."),
            assistant(3, tool("t2", "Bash", command="rm -rf .git")),
            result(4, "t2", True, [{"type": "text", "text": "Permission for this command was"},
                                   {"type": "text", "text": "denied by a built-in Claude Code safety check"}]),
            assistant(5, tool("t3", "Read", file_path="missing.md")),
            result(6, "t3", True, "File does not exist."),
            assistant(7, tool("t4", "Read", file_path="spec.md")),
            result(8, "t4", False, "Real denials say: denied by the Claude Code auto mode classifier"),
            handback(9, "h1", "VERDICT: PASS"),
        ])
        group = self.factory_group(self.sync())
        [row] = self.runs()
        self.assertEqual((row["tool_errors"], row["denials"], row["looked_at"]), (3, 2, None))
        self.assertEqual((group["metrics"]["denials"], group["metrics"]["tool errors"]), (2, 3))
        self.assertEqual(group["breakdown"]["denials reviewer-ui/sonnet"], 2)
        self.assertEqual(group["breakdown"]["tool errors reviewer-ui/sonnet"], 3)

    def test_denial_phrase_after_the_first_line_is_no_denial(self):
        self.transcript("u1", "reviewer-ui", [
            self.prompt("Review round 1."),
            assistant(1, tool("t1", "Bash", command="git diff")),
            result(2, "t1", True, "Exit code 1\ndiff --git a/DESIGN.md b/DESIGN.md\n"
                                  "+ ... denied by the Claude Code auto mode classifier ..."),
            handback(3, "h1", "VERDICT: PASS"),
        ])
        self.sync()
        [row] = self.runs()
        self.assertEqual((row["tool_errors"], row["denials"]), (1, 0))

    def test_denial_with_and_without_error_prefix(self):
        reason = "Permission for this action was denied by the Claude Code auto mode classifier. Reason: no.\nMore."
        for text in (reason, "Error: " + reason):
            with self.subTest(text=text[:10]):
                self.transcript("u1", "reviewer-ui", [
                    self.prompt("Review round 1."),
                    assistant(1, tool("t1", "Bash", command="npm run dev")),
                    result(2, "t1", True, text),
                    handback(3, "h1", "VERDICT: PASS"),
                ])
                self.sync()
                [row] = self.runs()
                self.assertEqual((row["tool_errors"], row["denials"]), (1, 1))

    def test_list_denial_counts_only_on_the_first_line(self):
        cases = [([{"type": "text", "text": "Permission for this command was denied by a built-in"},
                   {"type": "text", "text": "Claude Code safety check"}], 1),
                 ([{"type": "text", "text": "Exit code 1\n+ quoted"},
                   {"type": "text", "text": "denied by a built-in Claude Code safety check"}], 0)]
        for content, denials in cases:
            with self.subTest(denials=denials):
                self.transcript("u1", "reviewer-ui", [
                    self.prompt("Review round 1."),
                    assistant(1, tool("t1", "Bash", command="git diff")),
                    result(2, "t1", True, content),
                    handback(3, "h1", "VERDICT: PASS"),
                ])
                self.sync()
                [row] = self.runs()
                self.assertEqual((row["tool_errors"], row["denials"]), (1, denials))

    def test_successful_result_quoting_a_denial_counts_nothing(self):
        self.spec_writer()
        path = self.subagents / "agent-a1.jsonl"
        path.write_text(path.read_text(encoding="utf-8").replace(
            '"content": "ok"', '"content": "denied by the Claude Code auto mode classifier"'), encoding="utf-8")
        group = self.factory_group(self.sync())
        [row] = self.runs()
        self.assertEqual((row["tool_errors"], row["denials"]), (0, 0))
        self.assertEqual((group["metrics"]["denials"], group["metrics"]["tool errors"]), (0, 0))
        self.assertNotIn("breakdown", group)

    def test_looked_at(self):
        self.spec_writer()
        self.transcript("x1", "reviewer-ux", [self.prompt("Review round 1."), handback(1, "h1", "VERDICT: PASS")])
        self.transcript("y1", "reviewer-ui", [self.prompt("Review round 1."), handback(2, "h2", "VERDICT: PASS")])
        self.write_file("round-1/review-ux.md", "VERDICT: PASS\nLOOKED AT: nothing (no dev server)\n\nNo page.\n", at=1)
        self.write_file("round-1/review-ui.md", "VERDICT: PASS\nLOOKED AT: /dashboard.html, /jobs  \n\nFine.\n", at=2)
        group = self.factory_group(self.sync())
        looked = {r["agent"]: r["looked_at"] for r in self.runs()}
        self.assertEqual(looked, {"spec-writer": None, "reviewer-ux": "nothing (no dev server)",
                                  "reviewer-ui": "/dashboard.html, /jobs"})
        self.assertEqual(group["metrics"]["looked at nothing"], 1)
        self.assertEqual(group["breakdown"], {"looked at nothing reviewer-ux/sonnet": 1})

    def test_gate_fails_and_escapes(self):
        self.spec_writer()
        self.write_file("feedback-1.md", "Fix it.\n", at=1)
        self.write_file("round-1/checks.md", "GATE: FAIL\n\nboom\n", at=1)
        self.write_file("round-2/checks.md", "GATE: PASS\n", at=2)
        self.write_file("round-2/merge-checks.md", "GATE: FAIL\n", at=3)
        group = self.factory_group(self.sync())
        self.assertEqual(group["metrics"]["gate fails"], [1, 2])
        self.assertEqual(group["metrics"]["escapes"], 1)

    def test_flaky_passes(self):
        self.spec_writer()
        self.write_file("round-1/checks.md", 'GATE: PASS\nCOMMIT: x\nFLAKY: ["T1", "T2"]\n', at=1)
        self.write_file("round-1/merge-checks.md", 'GATE: PASS\nCOMMIT: x\nFLAKY: ["T1"]\n', at=2)
        job = self.sync()
        self.assertIsNone(job["metrics_error"])
        group = self.factory_group(job)
        self.assertEqual(group["metrics"]["flaky passes"], 2)
        self.assertEqual(group["breakdown"]["flaky T1"], 2)
        self.assertEqual(group["breakdown"]["flaky T2"], 1)

    def test_malformed_flaky_is_ignored(self):
        self.spec_writer()
        self.write_file("round-1/checks.md", "GATE: PASS\nCOMMIT: x\nFLAKY: not json\n", at=1)
        self.write_file("round-2/checks.md", 'GATE: PASS\nCOMMIT: x\nFLAKY: [1, "T1"]\n', at=2)
        self.write_file("round-2/merge-checks.md", 'GATE: PASS\nCOMMIT: x\nFLAKY: {"T1": 1}\n', at=3)
        job = self.sync()
        self.assertIsNone(job["metrics_error"])
        group = self.factory_group(job)
        self.assertEqual(group["metrics"]["flaky passes"], 0)
        self.assertNotIn("breakdown", group)

    def test_old_rows_without_new_fields(self):
        old = {"id": "a0", "agent": "builder", "model": "claude-opus-5-5", "round": 1, "started": stamp(0),
               "ended": stamp(5), "tool_calls": 2, "resumes": 0, "file": "build.md", "file_first_try": True,
               "recovered": None, "end": "handback", "verdict": None}
        (self.dir / "agent-runs.json").write_text(json.dumps({"runs": [old]}), encoding="utf-8")
        job = self.sync()
        self.assertIsNone(job["metrics_error"])
        self.assertEqual(self.runs(), [old])
        metrics = self.factory_group(job)["metrics"]
        self.assertEqual((metrics["denials"], metrics["tool errors"], metrics["looked at nothing"]), (0, 0, 0))

    def test_rows_outlive_their_transcript(self):
        path = self.spec_writer()
        self.sync()
        before = self.runs()
        path.unlink()
        job = self.sync()
        self.assertEqual(self.runs(), before)
        self.assertEqual(self.factory_group(job)["metrics"]["no-result"], [0, 1])

    def test_success_is_sticky(self):
        self.spec_writer()
        self.sync()
        # A Write that now failed would make the run a no-result, but the stored row already succeeded.
        path = self.subagents / "agent-a1.jsonl"
        path.write_text(path.read_text(encoding="utf-8").replace('"is_error": false', '"is_error": true'),
                        encoding="utf-8")
        os.utime(self.dir / "spec.md", (T0 + 100, T0 + 100))
        self.sync()
        self.assertIs(self.runs()[0]["file_first_try"], True)

    def test_unreadable_run_log_is_left_alone_and_reported(self):
        self.spec_writer()
        (self.dir / "agent-runs.json").write_text("not json", encoding="utf-8")
        job = self.sync()
        self.assertIsNone(job["metrics"])
        self.assertTrue(job["metrics_error"].startswith("agent runs: "), job["metrics_error"])
        self.assertEqual((self.dir / "agent-runs.json").read_text(encoding="utf-8"), "not json")

    def test_project_group_named_factory_is_refused(self):
        (self.factory / "metrics.sh").write_text(
            f"cat <<'EOF'\n{json.dumps({'groups': [group(name='Factory')]})}\nEOF\n", encoding="utf-8", newline="\n")
        self.spec_writer()
        job = self.sync()
        self.assertIn("refused", job["metrics_error"])
        self.assertIn("Factory", job["metrics_error"])
        self.assertEqual([g["name"] for g in job["metrics"]["groups"]], ["Factory"])
        res = self.run_bin("job", "advance", "001-fixture", "build")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.read_job("001-fixture")["stage"], "build")

    def test_factory_group_follows_project_groups(self):
        (self.factory / "metrics.sh").write_text(
            f"cat <<'EOF'\n{json.dumps(EXAMPLE_METRICS)}\nEOF\n", encoding="utf-8", newline="\n")
        self.spec_writer()
        job = self.sync()
        self.assertIsNone(job["metrics_error"])
        self.assertEqual(job["metrics"]["groups"][:-1], EXAMPLE_METRICS["groups"])
        self.assertEqual(len(job["metrics"]["groups"]), 2)
        self.factory_group(job)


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


class QueueOpenIssuesTest(FactoryTreeTest):
    """`job queue` lists open queue issues from the paginated REST issues endpoint, without PRs."""

    def setUp(self):
        super().setUp()
        self.write_local_config({"concurrency": 4})  # so every issue gets a `new` row, not `hold`

    def queue_rows(self):
        res = self.run_bin("job", "queue")
        self.assertEqual(res.returncode, 0, res.stderr)
        return [line.split("\t") for line in res.stdout.splitlines()]

    def test_new_row_for_each_issue(self):
        self.fake_gh([{"number": 4, "title": "Four"}, {"number": 7, "title": "Seven"}])
        rows = self.queue_rows()
        new = [(r[1], r[-1]) for r in rows if r[0] == "new"]
        self.assertIn(("4", "Four"), new, rows)
        self.assertIn(("7", "Seven"), new, rows)

    def test_pull_request_gives_no_row(self):
        self.fake_gh([{"number": 4, "title": "Four"},
                      {"number": 9, "title": "A PR", "pull_request": {"url": "x"}}])
        rows = self.queue_rows()
        self.assertIn("4", [r[1] for r in rows], rows)
        self.assertNotIn("9", [r[1] for r in rows], rows)

    def test_issues_from_both_pages(self):
        self.fake_gh(None, pages=[[{"number": 4, "title": "Four"}], [{"number": 120, "title": "Later"}]])
        rows = self.queue_rows()
        new = [r[1] for r in rows if r[0] == "new"]
        self.assertIn("4", new, rows)
        self.assertIn("120", new, rows)

    def test_call_filters_by_label_and_state_and_paginates(self):
        self.fake_gh([])
        self.queue_rows()
        calls = (self.factory.parent / "gh-calls.jsonl").read_text(encoding="utf-8").splitlines()
        args = next(a for a in map(json.loads, calls) if a[:2] == ["api", "repos/{owner}/{repo}/issues"])
        self.assertIn(["-f", "labels=factory"], [args[i:i + 2] for i in range(len(args))])
        self.assertIn(["-f", "state=open"], [args[i:i + 2] for i in range(len(args))])
        self.assertIn("--paginate", args)


class MergeGateTest(FactoryTreeTest):
    """`job merge` skips the merge gate only when syncing with the base changes nothing."""

    def setUp(self):
        super().setUp()
        tmp = self.factory.parent
        self.origin = tmp / "origin.git"
        self.ran = tmp / "checks-ran.txt"
        self.init_repo()
        self.git("branch", "-M", "main")
        self.git("config", "user.name", "t")
        self.git("config", "user.email", "t@t")
        self.git("config", "commit.gpgsign", "false")
        self.git("init", "-q", "--bare", str(self.origin))
        self.git("remote", "add", "origin", str(self.origin))
        self.git("push", "-q", "origin", "main")
        (self.factory / "checks.sh").write_text(f"echo ran >> '{self.ran.as_posix()}'\n", encoding="utf-8")

        self.make_job("001-fixture", stage="merging", round=1)
        job = self.read_job("001-fixture")
        job["pr"] = 5
        (self.jobs / "001-fixture" / "job.json").write_text(json.dumps(job, indent=2) + "\n", encoding="utf-8")
        self.worktree = Path(job["worktree"])
        self.git("worktree", "add", "-q", "-b", "factory/001-fixture", str(self.worktree), "main")
        (self.worktree / "app.py").write_text("print('hi')\n", encoding="utf-8")
        self.wt_git("add", "app.py")
        self.wt_git("commit", "-q", "-m", "add app")
        self.wt_git("push", "-q", "origin", "factory/001-fixture")
        self.head = self.wt_git("rev-parse", "HEAD").stdout.strip()
        self.round = self.jobs / "001-fixture" / "round-1"
        self.round.mkdir()
        self.fake_open_pr()

    def wt_git(self, *args):
        return subprocess.run(["git", *args], cwd=self.worktree, capture_output=True, text=True, check=True)

    def fake_open_pr(self):
        """A stand-in `gh`: PR 5 is an open, non-draft PR until `pr merge` merges it."""
        script = self.factory.parent / "gh.py"
        flag = (self.factory.parent / "pr-merged").as_posix()
        script.write_text(
            "import json, os, sys\n"
            "args = sys.argv[1:]\n"
            "if args[:2] == ['pr', 'view'] and args[-1] == 'state':\n"
            f"    print(json.dumps({{'state': 'MERGED' if os.path.exists({flag!r}) else 'OPEN'}}))\n"
            "elif args[:2] == ['pr', 'view'] and args[-1] == 'isDraft':\n"
            "    print(json.dumps({'isDraft': False}))\n"
            "elif args[:2] == ['pr', 'merge']:\n"
            f"    open({flag!r}, 'w').close()\n"
            "elif args[:2] != ['pr', 'ready']:\n"
            "    sys.exit(f'fake gh: unexpected {args}')\n", encoding="utf-8")
        self.env["FACTORY_GH"] = str(script)

    def write_checks(self, commit, verdict="PASS"):
        (self.round / "checks.md").write_text(f"GATE: {verdict}\nCOMMIT: {commit}\n\n## Summary\n- x\n",
                                              encoding="utf-8")

    def merge(self):
        res = self.run_bin("job", "merge", "001-fixture")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.read_job("001-fixture")["stage"], "merged", res.stdout + res.stderr)
        return res

    def test_noop_merge_with_passing_checks_skips_gate(self):
        self.write_checks(self.head)
        res = self.merge()
        self.assertFalse(self.ran.exists(), "checks.sh ran")
        self.assertFalse((self.round / "merge-checks.log").exists())
        text = (self.round / "merge-checks.md").read_text(encoding="utf-8")
        self.assertTrue(text.startswith(f"GATE: PASS\nCOMMIT: {self.head}\n\n## Summary\n"), text)
        self.assertIn("skipped", text.split("## Summary\n", 1)[1].splitlines()[0])
        self.assertIn("merge gate skipped", res.stdout)

    def test_base_moved_runs_gate(self):
        self.write_checks(self.head)
        self.git("commit", "-q", "--allow-empty", "-m", "base moves")
        self.git("push", "-q", "origin", "main")
        self.merge()
        self.assertTrue(self.ran.exists(), "checks.sh didn't run")
        self.assertTrue((self.round / "merge-checks.log").exists())

    def test_checks_for_older_commit_runs_gate(self):
        self.write_checks(self.wt_git("rev-parse", "HEAD~1").stdout.strip())
        self.merge()
        self.assertTrue(self.ran.exists(), "checks.sh didn't run")

    def test_merge_gate_always_runs_gate(self):
        self.write_local_config({"merge_gate": "always"})
        self.write_checks(self.head)
        self.merge()
        self.assertTrue(self.ran.exists(), "checks.sh didn't run")


class PublishTest(FactoryTreeTest):
    """`job advance <job> gate` from build pushes the branch, opens the draft PR and numbers #PRNUM headings."""

    SUMMARY = "- Adds app.py.\n- Prints hi."

    def setUp(self):
        super().setUp()
        tmp = self.factory.parent
        self.origin = tmp / "origin.git"
        self.calls = tmp / "gh-calls.jsonl"
        self.open_prs = tmp / "open-prs.json"
        self.open_prs.write_text("[]", encoding="utf-8")
        self.init_repo()
        self.git("branch", "-M", "main")
        self.git("config", "user.name", "t")
        self.git("config", "user.email", "t@t")
        self.git("config", "commit.gpgsign", "false")
        (tmp / "CHANGELOG.md").write_text("# Changelog\n\n## #3: Old entry\n\n- Old.\n", encoding="utf-8")
        self.git("add", "CHANGELOG.md")
        self.git("commit", "-q", "-m", "add changelog")
        self.git("init", "-q", "--bare", str(self.origin))
        self.git("remote", "add", "origin", str(self.origin))
        self.git("push", "-q", "origin", "main")

        self.make_job("001-fixture", stage="build", round=1)
        d = self.jobs / "001-fixture"
        (d / "round-1").mkdir()
        (d / "spec.md").write_text("# Add the app\n\n## Summary\n- x\n", encoding="utf-8")
        (d / "build.md").write_text(f"STATUS: READY (round 1)\n\n# Build: Add the app\n\n## Summary\n{self.SUMMARY}\n\n"
                                    "## Changes\n- app.py\n", encoding="utf-8")
        self.worktree = Path(self.read_job("001-fixture")["worktree"])
        self.git("worktree", "add", "-q", "-b", "factory/001-fixture", str(self.worktree), "main")
        (self.worktree / "app.py").write_text("print('hi')\n", encoding="utf-8")
        self.wt_git("add", "app.py")
        self.wt_git("commit", "-q", "-m", "add app")
        self.fake_pr_gh()

    def wt_git(self, *args):
        return subprocess.run(["git", *args], cwd=self.worktree, capture_output=True, text=True, check=True)

    def fake_pr_gh(self):
        """A stand-in `gh`: `pr list` prints open-prs.json, `pr create` prints PR 7's url; every call is logged."""
        script = self.factory.parent / "gh.py"
        script.write_text(
            "import json, sys\n"
            "args = sys.argv[1:]\n"
            f"with open({self.calls.as_posix()!r}, 'a', encoding='utf-8') as f:\n"
            "    f.write(json.dumps(args) + '\\n')\n"
            "if args[:2] == ['pr', 'list']:\n"
            f"    print(open({self.open_prs.as_posix()!r}, encoding='utf-8').read())\n"
            "elif args[:2] == ['pr', 'create']:\n"
            "    print('https://github.com/o/r/pull/7')\n"
            "else:\n"
            "    sys.exit(f'fake gh: unexpected {args}')\n", encoding="utf-8")
        self.env["FACTORY_GH"] = str(script)

    def gh_calls(self):
        if not self.calls.exists():
            return []
        return [json.loads(line) for line in self.calls.read_text(encoding="utf-8").splitlines()]

    def origin_head(self):
        res = subprocess.run(["git", "--git-dir", str(self.origin), "rev-parse", "--verify", "-q",
                              "refs/heads/factory/001-fixture"], capture_output=True, text=True)
        return res.stdout.strip() or None

    def head(self):
        return self.wt_git("rev-parse", "HEAD").stdout.strip()

    def set_pr(self, number):
        job = self.read_job("001-fixture")
        job["pr"], job["pr_url"] = number, f"https://github.com/o/r/pull/{number}"
        (self.jobs / "001-fixture" / "job.json").write_text(json.dumps(job, indent=2) + "\n", encoding="utf-8")

    def advance(self):
        return self.run_bin("job", "advance", "001-fixture", "gate")

    def assert_moved(self, res):
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(self.read_job("001-fixture")["stage"], "gate")
        self.assertEqual(self.origin_head(), self.head())

    def assert_refused(self, res, text):
        self.assertNotEqual(res.returncode, 0)
        self.assertTrue(res.stderr.startswith("job:"), res.stderr)
        self.assertIn(text, res.stderr)
        self.assertEqual(self.read_job("001-fixture")["stage"], "build")
        self.assertIsNone(self.origin_head())
        self.assertEqual(self.gh_calls(), [])

    def test_first_round_pushes_and_opens_draft_pr(self):
        res = self.advance()
        self.assert_moved(res)
        creates = [c for c in self.gh_calls() if c[:2] == ["pr", "create"]]
        self.assertEqual(len(creates), 1, self.gh_calls())
        args = creates[0]
        self.assertIn("--draft", args)
        self.assertEqual(args[args.index("--base") + 1], "main")
        self.assertEqual(args[args.index("--head") + 1], "factory/001-fixture")
        self.assertEqual(args[args.index("--title") + 1], "Add the app")
        self.assertEqual(args[args.index("--body") + 1], f"Closes #1\n\n{self.SUMMARY}")
        job = self.read_job("001-fixture")
        self.assertEqual(job["pr"], 7)
        self.assertEqual(job["pr_url"], "https://github.com/o/r/pull/7")

    def test_prnum_heading_gets_the_pr_number(self):
        changelog = self.worktree / "CHANGELOG.md"
        changelog.write_text("# Changelog\n\n## #PRNUM: New entry\n\n- New.\n\n## #3: Old entry\n\n- Old.\n",
                             encoding="utf-8")
        self.wt_git("add", "CHANGELOG.md")
        self.wt_git("commit", "-q", "-m", "add changelog entry")
        builder = self.head()

        self.assert_moved(self.advance())
        text = changelog.read_text(encoding="utf-8")
        self.assertIn("## #7: New entry\n", text)
        self.assertIn("## #3: Old entry\n", text)
        self.assertNotIn("PRNUM", text)
        self.assertEqual(self.wt_git("rev-parse", "HEAD~1").stdout.strip(), builder)
        files = self.wt_git("diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD").stdout.split()
        self.assertEqual(files, ["CHANGELOG.md"])
        self.assertEqual(self.wt_git("status", "--porcelain").stdout, "")

    def test_later_round_with_pr_pushes_without_gh(self):
        self.set_pr(5)
        self.assert_moved(self.advance())
        self.assertEqual(self.gh_calls(), [])
        self.assertEqual(self.read_job("001-fixture")["pr"], 5)

    def test_open_pr_from_branch_is_recorded(self):
        self.open_prs.write_text(json.dumps([{"number": 9, "url": "https://github.com/o/r/pull/9"}]),
                                 encoding="utf-8")
        self.assert_moved(self.advance())
        self.assertEqual([c[:2] for c in self.gh_calls()], [["pr", "list"]])
        job = self.read_job("001-fixture")
        self.assertEqual((job["pr"], job["pr_url"]), (9, "https://github.com/o/r/pull/9"))

    def test_dirty_tree_refuses(self):
        (self.worktree / "app.py").write_text("print('changed')\n", encoding="utf-8")
        self.assert_refused(self.advance(), "uncommitted changes")

    def test_wrong_branch_refuses(self):
        self.wt_git("checkout", "-q", "-b", "other")
        self.assert_refused(self.advance(), "factory/001-fixture")

    def test_no_summary_refuses_before_opening_pr(self):
        (self.jobs / "001-fixture" / "build.md").write_text("STATUS: READY (round 1)\n\n# Build\n", encoding="utf-8")
        res = self.advance()
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("## Summary", res.stderr)
        self.assertEqual(self.read_job("001-fixture")["stage"], "build")
        self.assertEqual([c[:2] for c in self.gh_calls()], [["pr", "list"]])


if __name__ == "__main__":
    unittest.main()
