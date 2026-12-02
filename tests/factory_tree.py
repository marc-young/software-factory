"""A throwaway copy of factory/bin/ and factory/config.json for the smoke tests.

Both scripts find their files relative to their own path, so the copies use
<tmp>/factory/jobs/ and never touch the real repo, its jobs or GitHub.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


class FactoryTreeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        config_dir = tempfile.TemporaryDirectory()
        self.addCleanup(config_dir.cleanup)
        self.factory = Path(tmp.name) / "factory"
        shutil.copytree(REPO / "factory" / "bin", self.factory / "bin")
        shutil.copy(REPO / "factory" / "config.json", self.factory / "config.json")
        self.jobs = self.factory / "jobs"
        self.jobs.mkdir()
        self.env = dict(os.environ, CLAUDE_CONFIG_DIR=config_dir.name)

    def config(self):
        return json.loads((self.factory / "config.json").read_text(encoding="utf-8"))

    def write_local_config(self, text):
        """Write <tmp>/factory/config.local.json. `text` is a dict (dumped as JSON) or raw text."""
        if not isinstance(text, str):
            text = json.dumps(text)
        (self.factory / "config.local.json").write_text(text, encoding="utf-8")

    def make_job(self, job_id, intake=None, stage="intake", round=0):
        """A fresh job, as `job create` writes it, with an optional intake.md, stage and round."""
        d = self.jobs / job_id
        d.mkdir()
        job = {
            "id": job_id, "issue": int(job_id.split("-")[0]), "title": "Fixture job",
            "issue_url": None, "pr": None, "pr_url": None, "branch": f"factory/{job_id}",
            "worktree": str(self.factory.parent / ".worktrees" / job_id),
            "stage": stage, "round": round, "round_limit": 3, "intake": None, "agents": None,
            "gate": None, "reviews": {}, "cost_usd": 0.0, "metrics": None, "metrics_error": None,
            "started": "2026-01-01T00:00:00Z", "ended": None,
        }
        (d / "job.json").write_text(json.dumps(job, indent=2) + "\n", encoding="utf-8")
        if intake is not None:
            (d / "intake.md").write_text(intake, encoding="utf-8")

    def git(self, *args):
        """git in <tmp>, the copied scripts' REPO."""
        return subprocess.run(["git", *args], cwd=self.factory.parent, capture_output=True, text=True, check=True)

    def init_repo(self):
        """Make <tmp> a git repo with one commit."""
        self.git("init", "-q")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
                 "commit", "-q", "--allow-empty", "-m", "init")

    def fake_gh(self, open_issues, pages=None):
        """A stand-in `gh` through FACTORY_GH: every PR is merged; `api repos/{owner}/{repo}/issues`
        prints open_issues, or each of pages back to back as `--paginate` does. Each call's args
        go as one JSON line to gh-calls.jsonl next to the factory folder."""
        script = self.factory.parent / "gh.py"
        calls = self.factory.parent / "gh-calls.jsonl"
        script.write_text(
            "import json, sys\n"
            "args = sys.argv[1:]\n"
            f"with open({calls.as_posix()!r}, 'a', encoding='utf-8') as f:\n"
            "    f.write(json.dumps(args) + '\\n')\n"
            "if args[:2] == ['pr', 'view']:\n"
            "    print(json.dumps({'state': 'MERGED'}))\n"
            "elif args[:2] == ['api', 'repos/{owner}/{repo}/issues']:\n"
            f"    print(''.join(json.dumps(p) for p in {pages or [open_issues]!r}))\n"
            "else:\n"
            "    sys.exit(f'fake gh: unexpected {args}')\n", encoding="utf-8")
        self.env["FACTORY_GH"] = str(script)

    def read_job(self, job_id):
        return json.loads((self.jobs / job_id / "job.json").read_text(encoding="utf-8"))

    def run_bin(self, script, *args, input=None):
        return subprocess.run([sys.executable, str(self.factory / "bin" / script), *args], input=input,
                              capture_output=True, text=True, encoding="utf-8", env=self.env)


def intake_md(decision="ACCEPT", risk="medium", surfaces="ui, security", rescoped="no"):
    return (f"DECISION: {decision}\nRISK: {risk}\nSURFACES: {surfaces}\nRESCOPED: {rescoped}\n\n"
            "## Summary\n- Fixture intake.\n")
