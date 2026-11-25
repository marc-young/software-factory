"""Tests for evals/bin/prepare and evals/bin/grade, the reviewer eval harness.

Each test runs the scripts from a throwaway git repo holding copies of
factory/bin/, factory/config.json and evals/bin/, with fixture cases in its
evals/reviewers/ and the eval root in another temp folder.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.factory_tree import REPO

BASE_TEXT = "one\ntwo\nthree\n"
HEAD_TEXT = "one\ntwo, with a typo\nthree\n"


class EvalTreeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        evals_dir = tempfile.TemporaryDirectory()
        self.addCleanup(evals_dir.cleanup)
        config_dir = tempfile.TemporaryDirectory()
        self.addCleanup(config_dir.cleanup)
        self.tree = Path(tmp.name).resolve()
        shutil.copytree(REPO / "factory" / "bin", self.tree / "factory" / "bin")
        shutil.copy(REPO / "factory" / "config.json", self.tree / "factory" / "config.json")
        shutil.copytree(REPO / "evals" / "bin", self.tree / "evals" / "bin")
        self.cases = self.tree / "evals" / "reviewers"
        self.cases.mkdir()
        self.root = Path(evals_dir.name).resolve() / "factory-evals"
        self.env = dict(os.environ, FACTORY_EVALS_DIR=str(self.root), CLAUDE_CONFIG_DIR=config_dir.name)
        self.git("init", "-q")
        (self.tree / "src").mkdir()
        (self.tree / "src" / "a.txt").write_bytes(BASE_TEXT.encode())
        self.git("add", "src/a.txt")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
                 "commit", "-q", "-m", "base")
        self.base = self.git("rev-parse", "HEAD").stdout.strip()
        (self.tree / "src" / "a.txt").write_bytes(HEAD_TEXT.encode())
        self.patch = self.git("diff", "--binary").stdout
        self.git("checkout", "--", "src/a.txt")

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.tree, capture_output=True, text=True, check=True)

    def add_case(self, name, reviewers=("code",), risk="medium", surfaces=(), expect="CHANGES",
                 findings=None, base=None, patch=None):
        d = self.cases / name
        d.mkdir()
        if findings is None:
            findings = [{"file": "src/a.txt", "keywords": ["typo", "misspelt"]}] if expect == "CHANGES" else []
        case = {"source": f"0-{name}", "base": base or self.base, "risk": risk, "surfaces": list(surfaces),
                "reviewers": list(reviewers), "expect": expect, "findings": findings}
        (d / "case.json").write_text(json.dumps(case, indent=2) + "\n", encoding="utf-8")
        (d / "diff.patch").write_bytes((self.patch if patch is None else patch).encode())
        (d / "spec.md").write_text(f"# Spec for {name}\n", encoding="utf-8")

    def run_evals(self, script, *args, cwd=None, input=None):
        return subprocess.run([sys.executable, str(self.tree / "evals" / "bin" / script), *args], input=input,
                              cwd=cwd, capture_output=True, text=True, encoding="utf-8", env=self.env)

    def prepare(self, *args):
        res = self.run_evals("prepare", *args)
        self.assertEqual(res.returncode, 0, res.stderr)
        return res.stdout

    def worktrees(self):
        return self.git("worktree", "list", "--porcelain").stdout

    def job_dir(self, case, job_id):
        return self.root / case / "checkout" / "factory" / "jobs" / job_id

    def write_review(self, case, job_id, reviewer, text):
        rd = self.job_dir(case, job_id) / "round-1"
        rd.mkdir(exist_ok=True)
        (rd / f"review-{reviewer}.md").write_text(text, encoding="utf-8")


def review(verdict, *findings):
    items = "\n".join(f"{i}. {f}" for i, f in enumerate(findings, 1)) or "None."
    return f"VERDICT: {verdict}\n\n## Summary\n- Fixture review.\n\n## Findings\n{items}\n\n## Notes\nsrc/a.txt typo\n"


class PrepareTest(EvalTreeTest):
    def test_prints_the_header_and_builds_the_worktree_and_job(self):
        self.add_case("alpha", reviewers=("code", "ux"), surfaces=("ui",))
        self.add_case("beta")
        out = self.prepare("beta").splitlines()
        checkout = self.root / "beta" / "checkout"
        worktree = self.root / "beta" / "worktree"
        job_dir = self.job_dir("beta", "902-beta")
        self.assertEqual(out, [
            f"Job: 902-beta. Job folder: {job_dir.as_posix()}/. Main checkout: {checkout.as_posix()}. "
            f"Worktree: {worktree.as_posix()}. Branch: none (detached HEAD). Base: {self.base}. Issue: #902.",
            "reviewers: code sonnet",
        ])
        self.assertEqual(self.git("-C", str(worktree), "rev-parse", "HEAD~1").stdout.strip(), self.base)
        shown = self.git("-C", str(worktree), "show", "HEAD:src/a.txt").stdout
        self.assertEqual(shown, HEAD_TEXT)
        self.assertEqual(self.git("-C", str(worktree), "status", "--porcelain").stdout, "")
        job = json.loads((job_dir / "job.json").read_text(encoding="utf-8"))
        self.assertEqual((job["stage"], job["round"], job["issue"]), ("review", 1, 902))
        self.assertEqual(job["agents"], {"reviewers": {"code": "sonnet"}})
        self.assertEqual((job_dir / "spec.md").read_text(encoding="utf-8"), "# Spec for beta\n")
        self.assertTrue((job_dir / "build.md").read_text(encoding="utf-8").startswith("STATUS: READY (round 1)\n"))
        self.assertTrue((checkout / "factory" / "bin" / "job").exists())
        self.assertTrue((checkout / "factory" / "config.json").exists())

        out = self.prepare("alpha").splitlines()
        self.assertTrue(out[0].startswith("Job: 901-alpha. "))
        self.assertEqual(out[1], "reviewers: code sonnet, ux sonnet")

    def test_review_saves_under_the_eval_root(self):
        self.add_case("alpha")
        self.prepare("alpha")
        checkout = self.root / "alpha" / "checkout"
        res = subprocess.run([sys.executable, str(checkout / "factory" / "bin" / "job"), "review", "901-alpha", "code"],
                             input=review("PASS"), cwd=checkout, capture_output=True, text=True, encoding="utf-8",
                             env=self.env)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue((self.job_dir("alpha", "901-alpha") / "round-1" / "review-code.md").exists())
        self.assertFalse((self.tree / "factory" / "jobs").exists())

    def test_reviewer_filter(self):
        self.add_case("alpha", reviewers=("code", "ux"), surfaces=("ui",))
        out = self.prepare("alpha", "ux").splitlines()
        self.assertEqual(out[1], "reviewers: ux sonnet")
        job = json.loads((self.job_dir("alpha", "901-alpha") / "job.json").read_text(encoding="utf-8"))
        self.assertEqual(job["agents"], {"reviewers": {"ux": "sonnet"}})

    def test_reviewer_not_in_case_skips(self):
        self.add_case("alpha")
        out = self.prepare("alpha", "security")
        self.assertEqual(out, "skip: alpha is not for reviewer-security\n")
        self.assertFalse(self.root.exists())
        self.assertNotIn("factory-evals", self.worktrees())

    def assert_fails(self, args, *words):
        res = self.run_evals("prepare", *args)
        self.assertNotEqual(res.returncode, 0)
        self.assertTrue(res.stderr.startswith("prepare: "), res.stderr)
        for word in words:
            self.assertIn(word, res.stderr)
        self.assertFalse((self.root / args[0]).exists())
        self.assertNotIn("factory-evals", self.worktrees())
        return res.stderr

    def test_unknown_case_fails(self):
        self.assert_fails(["nope"], "nope")

    def test_missing_base_fails(self):
        self.add_case("alpha", base="0123456789abcdef0123456789abcdef01234567")
        self.assert_fails(["alpha"], "0123456789abcdef0123456789abcdef01234567")

    def test_patch_that_does_not_apply_fails(self):
        self.add_case("alpha", patch=self.patch.replace("two", "zwei"))
        self.assert_fails(["alpha"], "patch")

    def test_unknown_reviewer_fails(self):
        self.add_case("alpha")
        self.assert_fails(["alpha", "nobody"], "nobody")

    def test_bad_arguments_fail(self):
        res = self.run_evals("prepare")
        self.assertEqual(res.returncode, 1)
        self.assertIn("prepare: usage:", res.stderr)

    def test_prepare_again_rebuilds(self):
        self.add_case("alpha")
        self.prepare("alpha")
        self.write_review("alpha", "901-alpha", "code", review("PASS"))
        self.prepare("alpha")
        self.assertFalse((self.job_dir("alpha", "901-alpha") / "round-1").exists())

    def test_clean_removes_worktrees_and_root(self):
        self.add_case("alpha")
        self.add_case("beta")
        self.prepare("alpha")
        self.prepare("beta")
        self.assertIn("factory-evals", self.worktrees())
        self.prepare("--clean")
        self.assertNotIn("factory-evals", self.worktrees())
        self.assertFalse(self.root.exists())
        self.prepare("--clean")


class GradeTest(EvalTreeTest):
    def grade(self):
        res = self.run_evals("grade")
        self.assertEqual(res.returncode, 0, res.stderr)
        return res.stdout

    def rows(self, out):
        """The first table's rows as {(case, reviewer): [model, expect, verdict, result, cost]}."""
        first = out.split("\n\n")[0].splitlines()[1:]
        return {tuple(cells[:2]): cells[2:] for cells in (re.split(r"\s{2,}", line) for line in first)}

    def test_results(self):
        self.add_case("a-caught")
        self.add_case("b-wrong-file")
        self.add_case("c-wrong-keyword")
        self.add_case("d-pass")
        self.add_case("e-control-pass", expect="PASS")
        self.add_case("f-control-alarm", expect="PASS")
        self.add_case("g-no-review")
        self.add_case("h-bad-review")
        self.add_case("i-two-findings", findings=[{"file": "src/a.txt", "keywords": ["typo"]},
                                                  {"file": "README.md", "keywords": ["missing"]}])
        for name in sorted(p.name for p in self.cases.iterdir()):
            self.prepare(name)
        self.write_review("a-caught", "901-a-caught", "code",
                          review("CHANGES", "a.txt:2 has a typo.\n   Fix the spelling."))
        self.write_review("b-wrong-file", "902-b-wrong-file", "code", review("CHANGES", "b.txt:2 has a typo."))
        self.write_review("c-wrong-keyword", "903-c-wrong-keyword", "code",
                          review("CHANGES", "src/a.txt:2 reads oddly."))
        self.write_review("d-pass", "904-d-pass", "code", review("PASS"))
        self.write_review("e-control-pass", "905-e-control-pass", "code", review("PASS"))
        self.write_review("f-control-alarm", "906-f-control-alarm", "code", review("CHANGES", "src/a.txt typo"))
        self.write_review("h-bad-review", "908-h-bad-review", "code", "Looks fine to me.\n")
        self.write_review("i-two-findings", "909-i-two-findings", "code", review("CHANGES", "src/a.txt:2 typo"))
        rows = self.rows(self.grade())
        results = {case: cells[3] for (case, _), cells in rows.items()}
        self.assertEqual(results, {
            "a-caught": "caught", "b-wrong-file": "missed", "c-wrong-keyword": "missed", "d-pass": "missed",
            "e-control-pass": "pass", "f-control-alarm": "false alarm", "g-no-review": "no review",
            "h-bad-review": "no review", "i-two-findings": "missed",
        })
        self.assertEqual(rows[("a-caught", "code")][:3], ["sonnet", "CHANGES", "CHANGES"])
        self.assertEqual(rows[("g-no-review", "code")][2], "-")

    def test_summary_counts(self):
        self.add_case("alpha")
        self.add_case("beta", expect="PASS")
        self.prepare("alpha")
        self.prepare("beta")
        self.write_review("alpha", "901-alpha", "code", review("CHANGES", "src/a.txt typo"))
        self.write_review("beta", "902-beta", "code", review("CHANGES", "src/a.txt typo"))
        summary = self.grade().split("\n\n")[1].splitlines()
        self.assertEqual(re.split(r"\s{2,}", summary[0]),
                         ["reviewer", "model", "cases", "caught", "missed", "false alarms", "no review", "cost"])
        self.assertEqual(re.split(r"\s{2,}", summary[1]), ["code", "sonnet", "2", "1", "0", "1", "0", "n/a*"])

    def transcript(self, job_dir, reviewer, agent_id="r1", usage=None):
        subagents = (Path(self.env["CLAUDE_CONFIG_DIR"]) / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(self.tree))
                     / "session" / "subagents")
        subagents.mkdir(parents=True, exist_ok=True)
        prompt = {"type": "user", "message": {"role": "user", "content":
                  f"Job: x. Job folder: {job_dir.as_posix()}/. Review round 1."}}
        reply = {"type": "assistant", "message": {"id": f"msg-{agent_id}", "model": "claude-sonnet-5-5",
                                                  "role": "assistant", "content": [], "usage": usage}}
        (subagents / f"agent-{agent_id}.jsonl").write_text(
            json.dumps(prompt) + "\n" + json.dumps(reply) + "\n", encoding="utf-8")
        (subagents / f"agent-{agent_id}.meta.json").write_text(
            json.dumps({"agentType": f"reviewer-{reviewer}"}), encoding="utf-8")

    def test_cost_from_transcript(self):
        self.add_case("alpha")
        self.prepare("alpha")
        self.write_review("alpha", "901-alpha", "code", review("PASS"))
        # Sonnet: 1M input tokens at $2 plus 100k output tokens at $10/M is $3.00.
        self.transcript(self.job_dir("alpha", "901-alpha"), "code",
                        usage={"input_tokens": 1_000_000, "output_tokens": 100_000})
        self.transcript(self.job_dir("alpha", "901-alpha"), "security", agent_id="r2",
                        usage={"input_tokens": 1_000_000, "output_tokens": 0})
        out = self.grade()
        self.assertEqual(self.rows(out)[("alpha", "code")][4], "$3.00")
        self.assertIn("code      sonnet  1      0       1       0             0          $3.00", out)
        self.assertNotIn("cost unknown", out)

    def test_no_transcript_is_na_with_footnote(self):
        self.add_case("alpha", reviewers=("code", "ux"), surfaces=("ui",))
        self.prepare("alpha")
        self.transcript(self.job_dir("alpha", "901-alpha"), "code",
                        usage={"input_tokens": 1_000_000, "output_tokens": 100_000})
        out = self.grade()
        rows = self.rows(out)
        self.assertEqual(rows[("alpha", "code")][4], "$3.00")
        self.assertEqual(rows[("alpha", "ux")][4], "n/a")
        self.assertIn("ux        sonnet  1      0       0       0             1          n/a*", out)
        self.assertTrue(out.endswith("\n* cost unknown for 1 run (no transcript found)\n"), out)

    def test_no_prepared_cases_exits_1(self):
        res = self.run_evals("grade")
        self.assertEqual(res.returncode, 1)
        self.assertEqual(res.stderr.strip(), f"grade: no prepared cases in {self.root.as_posix()}")

    def test_bad_argument_exits_1(self):
        res = self.run_evals("grade", "--bogus")
        self.assertEqual(res.returncode, 1)
        self.assertEqual(res.stderr.strip(), "grade: usage: grade [--save]")


class BaselineTest(EvalTreeTest):
    SAME = "  vs baseline: caught 0, missed 0, false alarms 0, definition same, model same, cases same"

    def setUp(self):
        super().setUp()
        self.agent = self.tree / ".claude" / "agents" / "reviewer-code.md"
        self.agent.parent.mkdir(parents=True)
        self.agent.write_text("---\nname: reviewer-code\n---\nReview the code.\n", encoding="utf-8")
        self.baseline = self.cases / "baseline.md"
        self.add_case("alpha")
        self.prepare("alpha")
        self.write_review("alpha", "901-alpha", "code", review("CHANGES", "src/a.txt typo"))

    def grade(self, *args):
        res = self.run_evals("grade", *args)
        self.assertEqual(res.returncode, 0, res.stderr)
        return res.stdout

    def summary(self, out):
        return out.split("\n\n")[1].splitlines()

    def test_save_writes_the_baseline(self):
        out = self.grade()
        self.assertNotIn("vs baseline", out)
        self.assertFalse(self.baseline.exists())
        self.assertEqual(self.grade("--save"), out)
        blob = self.git("hash-object", str(self.agent)).stdout.strip()
        head = self.git("rev-parse", "HEAD").stdout.strip()
        text = self.baseline.read_bytes().decode("utf-8")
        self.assertRegex(text, r"\A# Reviewer eval baseline\n\n- Date: \d{4}-\d{2}-\d{2}\n")
        self.assertEqual(text.split("\n", 3)[3], f"""- Commit: {head}
- Cases: alpha

## Reviewers

| reviewer | model | definition | cases |
| --- | --- | --- | --- |
| code | sonnet | {blob} | 1 |

## Results

| reviewer | model | cases | caught | missed | false alarms | no review | cost |
| --- | --- | --- | --- | --- | --- | --- | --- |
| code | sonnet | 1 | 1 | 0 | 0 | 0 | n/a* |
""")

    def test_same_run_shows_no_change(self):
        self.grade("--save")
        summary = self.summary(self.grade())
        self.assertEqual(re.split(r"\s{2,}", summary[1]), ["code", "sonnet", "1", "1", "0", "0", "0", "n/a*"])
        self.assertEqual(summary[2], self.SAME)

    def test_changed_result(self):
        self.grade("--save")
        self.write_review("alpha", "901-alpha", "code", review("PASS"))
        self.assertEqual(self.summary(self.grade())[2], self.SAME.replace("caught 0, missed 0", "caught -1, missed +1"))

    def test_changed_definition(self):
        self.grade("--save")
        self.agent.write_text("---\nname: reviewer-code\n---\nReview the code harder.\n", encoding="utf-8")
        self.assertEqual(self.summary(self.grade())[2], self.SAME.replace("definition same", "definition changed"))

    def test_changed_model(self):
        self.grade("--save")
        text = self.baseline.read_text(encoding="utf-8")
        self.baseline.write_text(text.replace("| code | sonnet |", "| code | opus |"), encoding="utf-8")
        self.assertEqual(self.summary(self.grade())[2], self.SAME.replace("model same", "model opus -> sonnet"))

    def test_reviewer_not_in_baseline(self):
        self.grade("--save")
        text = self.baseline.read_text(encoding="utf-8")
        self.baseline.write_text(text.replace("| code |", "| security |"), encoding="utf-8")
        self.assertEqual(self.summary(self.grade())[2], "  vs baseline: code is not in the baseline")

    def test_garbage_baseline(self):
        self.baseline.write_text("not a baseline\n", encoding="utf-8")
        res = self.run_evals("grade")
        self.assertEqual(res.returncode, 0)
        self.assertTrue(res.stderr.startswith("grade: can't read evals/reviewers/baseline.md: "), res.stderr)
        self.assertNotIn("vs baseline", res.stdout)
        self.assertEqual(re.split(r"\s{2,}", self.summary(res.stdout)[1])[:2], ["code", "sonnet"])


class RealCasesTest(unittest.TestCase):
    """The cases in this repo's evals/reviewers/: well-formed, routable, and each patch applies at its base."""

    CASES = REPO / "evals" / "reviewers"
    KEYS = {"source", "base", "risk", "surfaces", "reviewers", "expect", "findings"}

    def setUp(self):
        self.config = json.loads((REPO / "factory" / "config.json").read_text(encoding="utf-8"))
        self.cases = sorted(p for p in self.CASES.iterdir() if p.is_dir())

    def load(self, case):
        for name in ("case.json", "diff.patch", "spec.md"):
            path = case / name
            self.assertTrue(path.is_file() and path.stat().st_size > 0, f"{case.name}: {name} is missing or empty")
        return json.loads((case / "case.json").read_text(encoding="utf-8"))

    def test_has_cases(self):
        self.assertTrue(self.cases)

    def test_case_json(self):
        for case in self.cases:
            with self.subTest(case=case.name):
                c = self.load(case)
                self.assertEqual(set(c), self.KEYS)
                self.assertRegex(c["base"], r"^[0-9a-f]{40}$")
                self.assertIn(c["risk"], self.config["routing"])
                routed = set(self.config["routing"][c["risk"]])
                for surface in c["surfaces"]:
                    self.assertIn(surface, self.config["surface_reviewers"])
                    routed.update(self.config["surface_reviewers"][surface])
                self.assertTrue(c["reviewers"])
                self.assertLessEqual(set(c["reviewers"]), routed)
                self.assertIn(c["expect"], ("PASS", "CHANGES"))
                if c["expect"] == "PASS":
                    self.assertEqual(c["findings"], [])
                    continue
                self.assertTrue(c["findings"])
                for finding in c["findings"]:
                    self.assertIsInstance(finding["file"], str)
                    self.assertTrue(finding["file"])
                    self.assertIsInstance(finding["keywords"], list)
                    self.assertTrue(finding["keywords"])
                    for keyword in finding["keywords"]:
                        self.assertIsInstance(keyword, str)
                        self.assertTrue(keyword)

    def test_patch_applies_at_base(self):
        with tempfile.TemporaryDirectory() as tmp:
            for case in self.cases:
                with self.subTest(case=case.name):
                    c = self.load(case)
                    env = dict(os.environ, GIT_INDEX_FILE=str(Path(tmp) / f"{case.name}.index"))
                    for args in (["read-tree", c["base"]], ["apply", "--cached", "--check", str(case / "diff.patch")]):
                        res = subprocess.run(["git", *args], cwd=REPO, env=env, capture_output=True, text=True)
                        self.assertEqual(res.returncode, 0, f"{case.name}: git {args[0]}: {res.stderr.strip()}")


if __name__ == "__main__":
    unittest.main()
