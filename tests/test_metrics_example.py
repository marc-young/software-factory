"""examples/metrics/jscpd-metrics.sh, installed as factory/metrics.sh and run through `job sync`."""

import json
import os
import shutil
import subprocess
import unittest

from tests.factory_tree import REPO, FactoryTreeTest

EXAMPLE = REPO / "examples" / "metrics" / "jscpd-metrics.sh"
HAS_JSCPD = shutil.which("jscpd") is not None

CACHED = {"groups": [
    {"name": "Duplication", "metrics": {"duplicated lines": [16, 34], "clones": 1},
     "card": ["duplicated lines"], "breakdown": {"javascript": 1}},
]}


def duplicated_source(name):
    body = "".join(f"  let x{i} = compute({i} * 2 + {i}, 'value{i}');\n" for i in range(1, 16))
    return f"function {name}() {{\n{body}}}\n"


class JscpdMetricsTest(FactoryTreeTest):
    def setUp(self):
        super().setUp()
        shutil.copy(EXAMPLE, self.factory / "metrics.sh")
        self.make_job("001-fixture", stage="build", round=1)
        self.folder = self.jobs / "001-fixture"
        self.worktree = self.factory.parent / ".worktrees" / "001-fixture"

    def set_worktree(self, value):
        job = self.read_job("001-fixture")
        job["worktree"] = value
        (self.folder / "job.json").write_text(json.dumps(job, indent=2) + "\n", encoding="utf-8")

    def sync(self):
        res = self.run_bin("job", "sync", "001-fixture")
        self.assertEqual(res.returncode, 0, res.stderr)
        return self.read_job("001-fixture")

    def groups(self, job):
        return [g for g in (job["metrics"] or {"groups": []})["groups"] if g["name"] != "Factory"]

    def make_worktree(self):
        self.worktree.mkdir(parents=True)
        for name in ("a", "b"):
            (self.worktree / f"{name}.js").write_text(duplicated_source(name), encoding="utf-8", newline="\n")

        def git(*args):
            subprocess.run(["git", "-c", "core.autocrlf=false", *args], cwd=self.worktree,
                           capture_output=True, text=True, check=True)
        git("init", "-q")
        git("add", "a.js", "b.js")
        git("-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", "commit", "-q", "-m", "init")

    @unittest.skipUnless(HAS_JSCPD, "jscpd is not installed")
    def test_duplicated_block_gives_duplication_group_and_cache(self):
        self.make_worktree()
        job = self.sync()
        self.assertIsNone(job["metrics_error"])
        [group] = self.groups(job)
        self.assertEqual(group["name"], "Duplication")
        num, den = group["metrics"]["duplicated lines"]
        self.assertGreater(num, 0)
        self.assertLessEqual(num, den)
        self.assertGreaterEqual(group["metrics"]["clones"], 1)
        self.assertEqual(group["card"], ["duplicated lines"])
        self.assertTrue(group["breakdown"])
        cache = json.loads((self.folder / "metrics-jscpd.json").read_text(encoding="utf-8"))
        self.assertEqual(cache, {"groups": [group]})

    @unittest.skipUnless(HAS_JSCPD, "jscpd is not installed")
    def test_run_leaves_worktree_unchanged(self):
        self.make_worktree()
        self.sync()
        res = subprocess.run(["git", "status", "--porcelain", "--ignored"], cwd=self.worktree,
                             capture_output=True, text=True, check=True)
        self.assertEqual(res.stdout, "")

    def test_missing_worktree_replays_cache(self):
        (self.folder / "metrics-jscpd.json").write_text(json.dumps(CACHED) + "\n", encoding="utf-8")
        job = self.sync()
        self.assertIsNone(job["metrics_error"])
        self.assertEqual(job["metrics"]["groups"][0], CACHED["groups"][0])
        self.assertEqual(self.groups(job), CACHED["groups"])

    def test_missing_worktree_without_cache_gives_no_group(self):
        job = self.sync()
        self.assertIsNone(job["metrics_error"])
        self.assertEqual(self.groups(job), [])

    def test_missing_jscpd_is_a_one_line_error(self):
        self.worktree.mkdir(parents=True)
        dirs = [d for d in self.env.get("PATH", "").split(os.pathsep)
                if d and not any(os.path.exists(os.path.join(d, n)) for n in ("jscpd", "jscpd.cmd"))]
        self.env["PATH"] = os.pathsep.join(dirs)
        job = self.sync()
        self.assertIsNone(job["metrics"])
        error = job["metrics_error"]
        self.assertTrue(error, job)
        self.assertNotIn("\n", error)
        self.assertIn("jscpd", error)
        self.assertFalse((self.folder / "metrics-jscpd.json").exists())

    def test_worktree_starting_with_dash_is_an_error_and_runs_nothing(self):
        marker = self.factory.parent / "ran.txt"
        bin_dir = self.factory.parent / "fake-bin"
        bin_dir.mkdir()
        for tool in ("jscpd", "node"):
            (bin_dir / tool).write_text(f"#!/usr/bin/env bash\ntouch '{marker.as_posix()}'\n",
                                        encoding="utf-8", newline="\n")
            (bin_dir / tool).chmod(0o755)
        self.env["PATH"] = str(bin_dir) + os.pathsep + self.env.get("PATH", "")
        self.set_worktree("--version")
        job = self.sync()
        self.assertIsNone(job["metrics"])
        self.assertTrue(job["metrics_error"], job)
        self.assertFalse(marker.exists())
        self.assertFalse((self.folder / "metrics-jscpd.json").exists())


if __name__ == "__main__":
    unittest.main()
