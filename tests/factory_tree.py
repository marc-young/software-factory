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

    def make_job(self, job_id, intake=None, stage="intake", round=0):
        """A fresh job, as `job create` writes it, with an optional intake.md, stage and round."""
        d = self.jobs / job_id
        d.mkdir()
        job = {
            "id": job_id, "issue": int(job_id.split("-")[0]), "title": "Fixture job",
            "issue_url": None, "pr": None, "pr_url": None, "branch": f"factory/{job_id}",
            "worktree": str(self.factory.parent / ".worktrees" / job_id),
            "stage": stage, "round": round, "round_limit": 3, "intake": None, "agents": None,
            "gate": None, "reviews": {}, "cost_usd": 0.0, "started": "2026-01-01T00:00:00Z", "ended": None,
        }
        (d / "job.json").write_text(json.dumps(job, indent=2) + "\n", encoding="utf-8")
        if intake is not None:
            (d / "intake.md").write_text(intake, encoding="utf-8")

    def read_job(self, job_id):
        return json.loads((self.jobs / job_id / "job.json").read_text(encoding="utf-8"))

    def run_bin(self, script, *args, input=None):
        return subprocess.run([sys.executable, str(self.factory / "bin" / script), *args], input=input,
                              capture_output=True, text=True, encoding="utf-8", env=self.env)


def intake_md(decision="ACCEPT", risk="medium", surfaces="ui, security", rescoped="no"):
    return (f"DECISION: {decision}\nRISK: {risk}\nSURFACES: {surfaces}\nRESCOPED: {rescoped}\n\n"
            "## Summary\n- Fixture intake.\n")
