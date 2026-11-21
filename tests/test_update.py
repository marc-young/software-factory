"""Tests for factory/bin/update and factory/manifest.txt, with local git repos only."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.factory_tree import REPO

LINES = "".join(f"line {i}\n" for i in range(1, 11))
MANIFEST = "factory/manifest.txt\nfactory/bin/update\nfactory/bin/factory_config.py\nfactory/config.json\n"


class Repo:
    """A git repo in a temp dir, with a throwaway identity and line endings set per repo."""

    def __init__(self, path, autocrlf="false"):
        self.path = path
        path.mkdir()
        self.git("init", "-q", "-b", "main")
        for key, value in (("user.name", "t"), ("user.email", "t@t"), ("commit.gpgsign", "false"),
                           ("core.autocrlf", autocrlf)):
            self.git("config", key, value)

    def git(self, *args, check=True):
        res = subprocess.run(["git", *args], cwd=self.path, capture_output=True, text=True, encoding="utf-8")
        if check and res.returncode != 0:
            raise AssertionError(f"git {' '.join(args)}: {res.stderr}")
        return res.stdout

    def write(self, path, text, newline="\n"):
        f = self.path / path
        f.parent.mkdir(parents=True, exist_ok=True)
        with open(f, "w", encoding="utf-8", newline=newline) as out:
            out.write(text)

    def read(self, path):
        return (self.path / path).read_bytes().decode("utf-8")

    def commit(self, msg="change"):
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", msg)
        return self.git("rev-parse", "HEAD").strip()


class UpdateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.up = Repo(self.tmp / "upstream")
        for path in ("factory/bin/update", "factory/bin/factory_config.py", "factory/config.json"):
            dest = self.up.path / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(REPO / path, dest)

    def upstream(self, files, manifest=None):
        """Commit `files` ({path: text, or None to delete}) and a manifest of them to the upstream."""
        for path, text in files.items():
            if text is None:
                (self.up.path / path).unlink()
            else:
                self.up.write(path, text)
        if manifest is not None:
            self.up.write("factory/manifest.txt", manifest)
        return self.up.commit()

    def install(self, sha, autocrlf="false", upstream_file=True, newline="\n"):
        """A project holding the upstream's files at `sha` (no shared history), plus a README."""
        self.proj = Repo(self.tmp / "project", autocrlf)
        self.up.git("checkout", "-q", sha)
        for f in self.up.git("ls-files").splitlines():
            if f.startswith("factory/bin/"):
                dest = self.proj.path / f
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(self.up.path / f, dest)
            else:
                self.proj.write(f, self.up.read(f), newline)
        self.up.git("checkout", "-q", "-")
        self.proj.write("README.md", "project\n")
        if upstream_file:
            self.proj.write("factory/UPSTREAM", sha + "\n")
        self.proj.commit("install")

    def update(self, *args):
        return subprocess.run([sys.executable, str(self.proj.path / "factory" / "bin" / "update"),
                               "--from", str(self.up.path), *args], capture_output=True, text=True,
                              encoding="utf-8", env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))

    def branches(self):
        return self.proj.git("branch", "--format=%(refname:short)").split()

    def assert_clean_on(self, short):
        self.assertEqual(self.proj.git("branch", "--show-current").strip(), f"factory-update/{short}")
        self.assertEqual(self.proj.git("status", "--porcelain"), "")

    def base_and_new(self, base_files, new_files, new_manifest=None):
        """Upstream base commit, install, upstream new commit. Returns (base, new)."""
        names = [p for p in base_files if base_files[p] is not None]
        base = self.upstream(base_files, MANIFEST + "".join(f"{p}\n" for p in names))
        self.install(base)
        new = self.upstream(new_files, new_manifest)
        return base, new

    def test_statuses(self):
        base = self.upstream({"a.md": "a\n", "b.md": "b\n", "c.md": LINES, "d.md": LINES, "e.md": "e\n",
                              "gone.md": "gone\n", "edited.md": "edited\n"},
                             MANIFEST + "a.md\nb.md\nc.md\nd.md\ne.md\ngone.md\nedited.md\n")
        self.install(base)
        self.proj.write("c.md", LINES.replace("line 9", "project 9"))
        self.proj.write("d.md", LINES.replace("line 2", "project 2"))
        self.proj.write("edited.md", "edited here\n")
        self.proj.commit()
        new = self.upstream({"b.md": "b2\n", "c.md": LINES.replace("line 1\n", "upstream 1\n"),
                             "d.md": LINES.replace("line 2", "upstream 2"), "new.md": "new\n",
                             "gone.md": None, "edited.md": None},
                            MANIFEST + "a.md\nb.md\nc.md\nd.md\ne.md\nnew.md\n")
        res = self.update()
        short = new[:7]
        self.assertEqual(res.returncode, 1, res.stderr)
        self.assertEqual(res.stdout.splitlines(), [
            "updated factory/manifest.txt", "updated b.md", "merged c.md", "conflict d.md", "added new.md",
            "deleted gone.md", "kept edited.md",
            f"committed on branch factory-update/{short}; review it, resolve any conflicts there, then merge it"])
        self.assertEqual(self.proj.read("b.md"), "b2\n")
        self.assertEqual(self.proj.read("c.md"),
                         LINES.replace("line 1\n", "upstream 1\n").replace("line 9", "project 9"))
        self.assertIn("<<<<<<<", self.proj.read("d.md"))
        self.assertEqual(self.proj.read("new.md"), "new\n")
        self.assertFalse((self.proj.path / "gone.md").exists())
        self.assertEqual(self.proj.read("edited.md"), "edited here\n")
        self.assertEqual(self.proj.read("factory/UPSTREAM"), new + "\n")
        self.assertEqual(self.proj.git("log", "-1", "--format=%s").strip(), f"Update factory to {short}")
        self.assert_clean_on(short)
        self.assertEqual(self.proj.git("show", "HEAD:factory/UPSTREAM"), new + "\n")

    def test_clean_merge_exits_0(self):
        _, new = self.base_and_new({"a.md": "a\n"}, {"a.md": "a2\n"})
        res = self.update()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("updated a.md", res.stdout.splitlines())
        self.assert_clean_on(new[:7])

    def test_dirty_tree_refused(self):
        self.base_and_new({"a.md": "a\n"}, {"a.md": "a2\n"})
        self.proj.write("a.md", "dirty\n")
        before = self.branches()
        res = self.update()
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("working tree has changes", res.stderr)
        self.assertEqual(len(res.stderr.splitlines()), 1)
        self.assertEqual(self.branches(), before)
        self.assertEqual(self.proj.read("a.md"), "dirty\n")
        self.assertEqual(self.proj.git("status", "--porcelain"), " M a.md\n")

    def test_no_upstream_file_needs_base(self):
        base = self.upstream({"a.md": "a\n"}, MANIFEST + "a.md\n")
        self.install(base, upstream_file=False)
        new = self.upstream({"a.md": "a2\n"})
        before = self.branches()
        res = self.update()
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("factory/UPSTREAM is missing", res.stderr)
        self.assertEqual(self.branches(), before)
        res = self.update("--base", base)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("updated a.md", res.stdout.splitlines())
        self.assertEqual(self.proj.read("factory/UPSTREAM"), new + "\n")
        self.assert_clean_on(new[:7])

    def test_leading_dash_refused(self):
        self.base_and_new({"a.md": "a\n"}, {"a.md": "a2\n"})
        for arg in ("--ref=-x", "--base=-x", "--from=-x"):
            res = self.update(arg)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("must not start with '-'", res.stderr)

    def test_no_manifest_at_base_deletes_nothing(self):
        base = self.upstream({"a.md": "a\n", "old.md": "old\n"})
        self.install(base)
        new = self.upstream({"a.md": "a2\n"}, MANIFEST + "a.md\n")
        res = self.update()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn(f"no manifest at base {base[:7]}; no files deleted", res.stdout.splitlines())
        self.assertFalse([line for line in res.stdout.splitlines() if line.startswith("deleted ")])
        self.assertTrue((self.proj.path / "old.md").exists())
        self.assertIn("added factory/manifest.txt", res.stdout.splitlines())
        self.assert_clean_on(new[:7])

    def assert_manifest_refused(self, entry):
        self.base_and_new({"a.md": "a\n"}, {"factory/checks.sh": "echo hacked\n"}, MANIFEST + entry + "\n")
        before = self.branches()
        res = self.update()
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("refusing manifest entry", res.stderr)
        self.assertEqual(self.branches(), before)
        self.assertEqual(self.proj.git("status", "--porcelain"), "")

    def test_dotdot_entry_refused(self):
        self.assert_manifest_refused("../outside.md")

    def test_project_owned_entry_refused(self):
        self.assert_manifest_refused("factory/checks.sh")

    def test_project_owned_entry_refused_case_insensitively(self):
        self.assert_manifest_refused("Factory/Checks.sh")

    def test_already_up_to_date(self):
        base = self.upstream({"a.md": "a\n"}, MANIFEST + "a.md\n")
        self.install(base)
        before = self.branches()
        res = self.update()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout, f"already up to date at {base[:7]}\n")
        self.assertEqual(self.branches(), before)

    def test_existing_branch_refused(self):
        _, new = self.base_and_new({"a.md": "a\n"}, {"a.md": "a2\n"})
        self.proj.git("branch", f"factory-update/{new[:7]}")
        res = self.update()
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("already exists", res.stderr)
        self.assertEqual(self.proj.read("a.md"), "a\n")

    def test_crlf_working_copy_merges(self):
        base = self.upstream({"c.md": LINES}, MANIFEST + "c.md\n")
        self.install(base, autocrlf="true", newline="\r\n")
        self.assertIn(b"\r\n", (self.proj.path / "c.md").read_bytes())
        self.proj.write("c.md", LINES.replace("line 9", "project 9"), "\r\n")
        self.proj.commit()
        new = self.upstream({"c.md": LINES.replace("line 1\n", "upstream 1\n")})
        res = self.update()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("merged c.md", res.stdout.splitlines())
        self.assertEqual(self.proj.git("diff", "HEAD"), "")
        expected = LINES.replace("line 1\n", "upstream 1\n").replace("line 9", "project 9")
        self.assertEqual((self.proj.path / "c.md").read_bytes(), expected.replace("\n", "\r\n").encode())
        self.assertEqual(self.proj.git("show", "HEAD:c.md"), expected)
        self.assert_clean_on(new[:7])

    def test_executable_bit_follows_upstream(self):
        base = self.upstream({"tool": "#!/bin/sh\n"}, MANIFEST + "tool\n")
        self.install(base)
        self.up.write("tool", "#!/bin/sh\necho hi\n")
        self.up.git("add", "tool")
        self.up.git("update-index", "--chmod=+x", "tool")
        self.up.git("commit", "-q", "-m", "exec")
        res = self.update()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("updated tool", res.stdout.splitlines())
        self.assertTrue(self.proj.git("ls-files", "-s", "tool").startswith("100755 "))


class ManifestTest(unittest.TestCase):
    def setUp(self):
        text = (REPO / "factory" / "manifest.txt").read_text(encoding="utf-8")
        self.paths = [line.strip() for line in text.splitlines() if line.strip() and not line.strip().startswith("#")]

    def test_listed_paths_exist(self):
        for path in self.paths:
            self.assertTrue((REPO / path).is_file(), path)

    def test_shipped_folders_listed(self):
        for folder in ("factory/bin", ".claude/agents", ".claude/skills/factory"):
            for f in (REPO / folder).iterdir():
                if f.is_file():
                    self.assertIn(f"{folder}/{f.name}", self.paths)

    def test_checks_sh_not_listed(self):
        self.assertNotIn("factory/checks.sh", self.paths)


if __name__ == "__main__":
    unittest.main()
