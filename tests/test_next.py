"""Tests for `job next`: the orchestrator's next action, after every deterministic move."""

import json
import unittest

from tests.factory_tree import FactoryTreeTest, intake_md

ID = "001-fixture"
AGENTS = {"reviewers": {"code": "sonnet", "security": "opus"}}
PASS = "VERDICT: PASS\n\n## Summary\n- x\n"
CHANGES = "VERDICT: CHANGES\n\n## Findings\n1. fix it\n"


class NextTest(FactoryTreeTest):
    def setUp(self):
        super().setUp()
        self.calls = self.factory.parent / "gh-calls.jsonl"
        script = self.factory.parent / "gh.py"
        script.write_text(
            "import json, sys\n"
            "args = sys.argv[1:]\n"
            f"with open({self.calls.as_posix()!r}, 'a', encoding='utf-8') as f:\n"
            "    f.write(json.dumps(args) + '\\n')\n"
            "if args[:2] == ['pr', 'view']:\n"
            "    print(json.dumps({'isDraft': False, 'state': 'OPEN'}))\n"
            "elif args[:2] == ['api', 'user']:\n"
            "    print('operator')\n", encoding="utf-8")
        self.env["FACTORY_GH"] = str(script)
        self.dir = self.jobs / ID

    def set_job(self, **fields):
        path = self.dir / "job.json"
        job = json.loads(path.read_text(encoding="utf-8"))
        job.update(fields)
        path.write_text(json.dumps(job, indent=2) + "\n", encoding="utf-8")

    def review_job(self, round, reviews, running=None):
        """A review-stage job in `round` of 3 with reviewers code and security and the given review files."""
        self.make_job(ID, stage="review", round=round)
        fields = {"agents": AGENTS, "pr": 5}
        if running is not None:
            fields["next"] = {"running": running, "live": list(running), "resumed": [], "cause": None}
        self.set_job(**fields)
        rd = self.dir / f"round-{round}"
        rd.mkdir()
        for r, text in reviews.items():
            (rd / f"review-{r}.md").write_text(text, encoding="utf-8")

    def next(self, *args):
        res = self.run_bin("job", "next", ID, *args)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        return res.stdout.splitlines()

    def actions(self, lines):
        """(action line, following prompt or message) pairs, after the MOVED lines."""
        lines = [line for line in lines if not line.startswith("MOVED ")]
        return [(lines[i], lines[i + 1]) for i in range(0, len(lines), 2)]

    def header(self):
        tmp = self.factory.parent.resolve().as_posix()
        return f"Job: {ID}. Job folder: {tmp}/factory/jobs/{ID}/. Main checkout: {tmp}. Worktree: "

    def assert_header(self, prompt):
        self.assertTrue(prompt.startswith(self.header()), prompt)

    def test_help_lists_next(self):
        res = self.run_bin("job", "--help")
        self.assertIn("job next <job> [<name> [--limit]]", res.stdout)

    def test_bad_arguments(self):
        self.make_job(ID)
        for args in (["next"], ["next", ID, "--limit"], ["next", ID, "intake-001-fixture", "--bogus"]):
            with self.subTest(args):
                res = self.run_bin("job", *args)
                self.assertNotEqual(res.returncode, 0)
                self.assertIn("bad arguments", res.stderr)

    def test_last_round_changes_go_to_needs_human(self):
        self.review_job(3, {"code": CHANGES, "security": PASS})
        lines = self.next(f"reviewer-code-{ID}-r3")
        self.assertTrue(lines[0].startswith(f"MOVED {ID} #1: "), lines)
        self.assertEqual(lines[1:], ["DONE needs-human"])
        self.assertEqual(self.read_job(ID)["stage"], "needs-human")

    def test_changes_with_rounds_left_go_to_the_builder(self):
        self.review_job(1, {"code": CHANGES, "security": PASS})
        lines = self.next(f"reviewer-code-{ID}-r1")
        self.assertTrue(lines[0].startswith("MOVED "), lines)
        [(action, prompt)] = self.actions(lines)
        self.assertEqual(action, f"SPAWN builder - builder-{ID}")
        self.assert_header(prompt)
        self.assertIn("Build round 2.", prompt)
        self.assertIn("Round 1 reviews are in round-1/", prompt)
        self.assertIn("You are resuming:", prompt)
        job = self.read_job(ID)
        self.assertEqual((job["stage"], job["round"], job["next"]["cause"]), ("build", 2, "review"))

    def test_changes_resume_a_live_builder(self):
        self.review_job(1, {"code": CHANGES, "security": PASS})
        self.set_job(next={"running": [], "live": [f"builder-{ID}"], "resumed": [], "cause": "spec"})
        [(action, message)] = self.actions(self.next(f"reviewer-security-{ID}-r1"))
        self.assertEqual(action, f"RESUME builder-{ID}")
        self.assert_header(message)
        self.assertIn("Build round 2. Port: 5110. Round 1 reviews are in round-1/.", message)
        self.assertEqual(self.read_job(ID)["next"]["running"], [f"builder-{ID}"])

    def test_missing_file_resumes_once_then_stops(self):
        self.make_job(ID, stage="spec")
        [(action, prompt)] = self.actions(self.next())
        self.assertEqual(action, f"SPAWN spec-writer - spec-writer-{ID}")
        self.assertEqual(prompt, self.header() + self.read_job(ID)["worktree"]
                         + f". Branch: factory/{ID}. Base: origin/main. Issue: #1.")

        [(action, message)] = self.actions(self.next(f"spec-writer-{ID}"))
        self.assertEqual(action, f"RESUME spec-writer-{ID}")
        self.assert_header(message)
        self.assertTrue(message.endswith("is missing. It is required: write it, then reply."), message)
        self.assertIn(f"{self.dir.resolve().as_posix()}/spec.md", message)
        self.assertEqual(self.read_job(ID)["next"]["resumed"], ["spec-writer"])

        lines = self.next(f"spec-writer-{ID}")
        self.assertEqual(len(lines), 1, lines)
        self.assertTrue(lines[0].startswith("STOP spec-writer"), lines)
        self.assertEqual(self.read_job(ID)["stage"], "spec")

    def test_missing_file_spawns_resuming_agent_when_not_live(self):
        self.make_job(ID, stage="spec")
        [(action, prompt)] = self.actions(self.next(f"spec-writer-{ID}"))
        self.assertEqual(action, f"SPAWN spec-writer - spec-writer-{ID}")
        self.assert_header(prompt)
        self.assertIn(" You are resuming: Your file ", prompt)
        self.assertTrue(self.next(f"spec-writer-{ID}")[0].startswith("STOP "))

    def test_spec_written_moves_to_build_round_1(self):
        self.make_job(ID, stage="spec")
        (self.dir / "spec.md").write_text("# Spec\n", encoding="utf-8")
        lines = self.next(f"spec-writer-{ID}")
        self.assertEqual(lines[0], f"MOVED {ID} #1: spec → build (round 1)")
        [(action, prompt)] = self.actions(lines)
        self.assertEqual(action, f"SPAWN builder - builder-{ID}")
        self.assertTrue(prompt.endswith(" Build round 1. Port: 5110."), prompt)
        job = self.read_job(ID)
        self.assertEqual((job["stage"], job["round"], job["next"]["cause"]), ("build", 1, "spec"))

    def test_builder_without_status_for_the_round_is_a_miss(self):
        self.make_job(ID, stage="build", round=2)
        (self.dir / "build.md").write_text("STATUS: READY (round 1)\n", encoding="utf-8")
        [(action, prompt)] = self.actions(self.next(f"builder-{ID}"))
        self.assertEqual(action, f"SPAWN builder - builder-{ID}")
        self.assertIn("You are resuming: Build round 2. Port: 5110. build.md has no STATUS line for round 2.", prompt)
        self.assertTrue(self.next(f"builder-{ID}")[0].startswith("STOP builder returned without build.md"))
        self.assertEqual(self.read_job(ID)["stage"], "build")

    def test_wait_for_all_reviewers(self):
        code, security = f"reviewer-code-{ID}-r1", f"reviewer-security-{ID}-r1"
        self.review_job(1, {"code": PASS}, running=[code, security])
        self.assertEqual(self.next(code), ["WAIT"])
        job = self.read_job(ID)
        self.assertEqual(job["stage"], "review")
        self.assertEqual(job["next"]["running"], [security])
        self.assertEqual(job["reviews"], {"code": "PASS", "security": "pending"})

        (self.dir / "round-1" / "review-security.md").write_text(PASS, encoding="utf-8")
        lines = self.next(security)
        self.assertEqual(lines[0], f"MOVED {ID} #1: reviews PASS → approve")
        [(action, prompt)] = self.actions(lines)
        self.assertEqual(action, f"SPAWN approver - approver-{ID}")
        self.assert_header(prompt)
        self.assertIn("PR: #5. Final round: 1. Job files: ", prompt)
        self.assertEqual(self.read_job(ID)["stage"], "approve")

    def test_approver_prompt_lists_job_files_in_order(self):
        self.review_job(2, {"security": PASS, "code": PASS})
        for name in ("issue.md", "spec.md", "build.md", "feedback-1.md", "feedback-2.md", "feedback-10.md",
                     "decision.md", "round-1/checks.md", "round-1/checks.log", "round-1/review-security.md",
                     "round-1/review-code.md", "round-2/merge-checks.md"):
            path = self.dir / name
            path.parent.mkdir(exist_ok=True)
            path.write_text("x\n", encoding="utf-8")
        [(action, prompt)] = self.actions(self.next())
        self.assertEqual(action, f"SPAWN approver - approver-{ID}")
        self.assertTrue(prompt.endswith(
            "PR: #5. Final round: 2. Job files: issue.md, spec.md, build.md, feedback-1.md, feedback-2.md, "
            "feedback-10.md, round-1/checks.md, round-1/review-code.md, round-1/review-security.md, "
            "round-2/review-code.md, round-2/review-security.md."), prompt)
        self.assertNotIn("No feedback files.", prompt)

    def test_approver_prompt_says_when_there_is_no_feedback(self):
        self.review_job(1, {"code": PASS, "security": PASS})
        (self.dir / "spec.md").write_text("x\n", encoding="utf-8")
        [(action, prompt)] = self.actions(self.next())
        self.assertEqual(action, f"SPAWN approver - approver-{ID}")
        self.assertTrue(prompt.endswith(
            "PR: #5. Final round: 1. Job files: spec.md, round-1/review-code.md, round-1/review-security.md. "
            "No feedback files."), prompt)

    def test_reviewer_without_review_is_resumed_while_others_run(self):
        code, security = f"reviewer-code-{ID}-r1", f"reviewer-security-{ID}-r1"
        self.review_job(1, {}, running=[code, security])
        [(action, message)] = self.actions(self.next(code))
        self.assertEqual(action, f"RESUME {code}")
        self.assertTrue(message.endswith("Your review round-1/review-code.md is missing. It is required: save it "
                                         f"with factory/bin/job review {ID} code, then reply."), message)
        self.assertEqual(self.read_job(ID)["next"]["resumed"], ["reviewer-code:r1"])

    def test_limit_is_not_a_miss(self):
        self.make_job(ID, stage="spec")
        self.set_job(next={"running": [f"spec-writer-{ID}"], "live": [f"spec-writer-{ID}"], "resumed": [],
                           "cause": None})
        [(action, prompt)] = self.actions(self.next(f"spec-writer-{ID}", "--limit"))
        self.assertEqual(action, f"SPAWN spec-writer - spec-writer-{ID}")
        self.assert_header(prompt)
        job = self.read_job(ID)
        self.assertEqual(job["next"]["resumed"], [])
        self.assertEqual(job["stage"], "spec")

    def test_start_in_review_spawns_only_missing_reviewers(self):
        self.review_job(2, {"code": PASS})
        self.set_job(agents={"reviewers": {"code": "sonnet", "security": "opus", "ux": "sonnet"}})
        actions = self.actions(self.next())
        self.assertEqual([a for a, _ in actions], [f"SPAWN reviewer-security opus reviewer-security-{ID}-r2",
                                                   f"SPAWN reviewer-ux sonnet reviewer-ux-{ID}-r2"])
        for _, prompt in actions:
            self.assert_header(prompt)
        self.assertTrue(actions[0][1].endswith(" Review round 2."), actions[0][1])
        self.assertTrue(actions[1][1].endswith(" Review round 2. Port: 5111."), actions[1][1])
        self.assertEqual(sorted(self.read_job(ID)["next"]["live"]),
                         [f"reviewer-security-{ID}-r2", f"reviewer-ux-{ID}-r2"])

    def test_start_in_build_spawns_a_resuming_builder(self):
        self.make_job(ID, stage="build", round=1)
        [(action, prompt)] = self.actions(self.next())
        self.assertEqual(action, f"SPAWN builder - builder-{ID}")
        self.assert_header(prompt)
        self.assertIn("Build round 1. Port: 5110. You are resuming: a previous builder may have stopped "
                      "partway through round 1.", prompt)

    def test_start_forgets_running_and_live(self):
        self.make_job(ID, stage="approve", round=1)
        self.set_job(pr=5, next={"running": ["x"], "live": ["x"], "resumed": [], "cause": "spec"})
        self.next()
        self.assertEqual(self.read_job(ID)["next"]["running"], [f"approver-{ID}"])
        self.assertEqual(self.read_job(ID)["next"]["live"], [f"approver-{ID}"])

    def test_job_without_next_key(self):
        self.make_job(ID, stage="needs-human", round=1)
        self.assertNotIn("next", self.read_job(ID))
        self.assertEqual(self.next(), ["DONE needs-human"])

    def test_intake_accept_routes_without_deadlock_and_spawns_spec_writer(self):
        self.init_repo()
        self.git("branch", "-M", "main")
        origin = self.factory.parent / "origin.git"
        self.git("init", "-q", "--bare", str(origin))
        self.git("remote", "add", "origin", str(origin))
        self.git("push", "-q", "origin", "main")
        self.make_job(ID, intake_md(surfaces="security"))
        lines = self.next(f"intake-{ID}")
        self.assertEqual(lines[0], f"MOVED {ID} #1: intake ACCEPT → spec (reviewers: code, security)")
        [(action, prompt)] = self.actions(lines)
        self.assertEqual(action, f"SPAWN spec-writer - spec-writer-{ID}")
        self.assert_header(prompt)
        job = self.read_job(ID)
        self.assertEqual((job["stage"], job["agents"]), ("spec", {"reviewers": {"code": "sonnet", "security": "opus"}}))

    def test_unknown_agent_stops(self):
        self.make_job(ID, stage="spec")
        lines = self.next(f"builder-{ID}")
        self.assertTrue(lines[0].startswith(f"STOP builder-{ID}"), lines)

    def test_build_blocked_goes_to_needs_human(self):
        self.make_job(ID, stage="build", round=1)
        (self.dir / "build.md").write_text("STATUS: BLOCKED (round 1)\n\n## Blocked\n- x\n", encoding="utf-8")
        lines = self.next(f"builder-{ID}")
        self.assertEqual(lines[-1], "DONE needs-human")
        self.assertEqual(self.read_job(ID)["stage"], "needs-human")


if __name__ == "__main__":
    unittest.main()
