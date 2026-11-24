"""Tests for factory/bin/update and factory/manifest.txt, with local git repos only."""

import ast
import json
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
CHANGELOG_BASE = """# Changelog

## #1: First

Line one.

### Manual steps

- do the first thing
"""
CHANGELOG_NEW = """# Changelog

## #3: Third

Line one.

### Manual steps

- add `X` to `.claude/settings.json`
  in a direct PR to the base branch

- delete `factory/bin/old`

### Notes

- not a step

## #2: Second

### Manual steps
- move edits into `factory/local/`

## Other heading

### Manual steps

- outside any entry
""" + CHANGELOG_BASE.split("\n", 2)[2]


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

    def test_gate_protected_change_is_manual(self):
        base, new = self.base_and_new({"a.md": "a\n", ".claude/settings.json": "{}\n"},
                                      {"a.md": "a2\n", ".claude/settings.json": '{"new": 1}\n',
                                       "factory/config.json": '{"labels": {"queue": "factory"}}\n',
                                       "factory/bin/job": "job 2\n"},
                                      MANIFEST + "a.md\n.claude/settings.json\nfactory/bin/job\n")
        config = self.proj.read("factory/config.json")
        res = self.update()
        self.assertEqual(res.returncode, 0, res.stderr)
        lines = res.stdout.splitlines()
        for line in ("manual factory/config.json", "manual .claude/settings.json", "updated a.md",
                     "added factory/bin/job"):
            self.assertIn(line, lines)
        self.assertIn("direct PR to the base branch", lines[-1])
        self.assertEqual(self.proj.read("factory/config.json"), config)
        self.assertEqual(self.proj.read(".claude/settings.json"), "{}\n")
        self.assertEqual(self.proj.read("a.md"), "a2\n")
        self.assertEqual(self.proj.read("factory/UPSTREAM"), new + "\n")
        changed = self.proj.git("diff", "HEAD~1", "--name-only").split()
        self.assertNotIn("factory/config.json", changed)
        self.assertNotIn(".claude/settings.json", changed)
        self.assert_clean_on(new[:7])

    def test_gate_protected_updated_file_is_manual(self):
        base = self.upstream({"factory/bin/job": "job 1\n"}, MANIFEST + "factory/bin/job\n")
        self.install(base)
        new = self.upstream({"factory/bin/job": "job 2\n",
                             "factory/config.json": '{"labels": {"queue": "factory"}}\n'})
        res = self.update()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("manual factory/config.json", res.stdout.splitlines())
        self.assertIn("updated factory/bin/job", res.stdout.splitlines())
        self.assertNotIn("factory/config.json", self.proj.git("diff", "HEAD~1", "--stat"))
        self.assertEqual(self.proj.read("factory/UPSTREAM"), new + "\n")

    def test_unchanged_gate_protected_file_not_manual(self):
        self.base_and_new({"a.md": "a\n", ".claude/settings.json": "{}\n"}, {"a.md": "a2\n"})
        self.proj.write(".claude/settings.json", '{"project": 1}\n')
        self.proj.commit()
        res = self.update()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse([line for line in res.stdout.splitlines() if line.startswith("manual")], res.stdout)
        self.assertNotIn("direct PR", res.stdout)
        self.assertEqual(self.proj.read(".claude/settings.json"), '{"project": 1}\n')

    def test_dropped_gate_protected_file_not_deleted(self):
        _, new = self.base_and_new({"a.md": "a\n", ".claude/settings.json": "{}\n"},
                                   {".claude/settings.json": None}, MANIFEST + "a.md\n")
        res = self.update()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("manual .claude/settings.json", res.stdout.splitlines())
        self.assertNotIn("deleted .claude/settings.json", res.stdout.splitlines())
        self.assertEqual(self.proj.read(".claude/settings.json"), "{}\n")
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

    def check(self, open_issues=()):
        """Run `update --check` with a FACTORY_GH stub. Returns (result, [{args, stdin}] for each gh call)."""
        return self.with_gh(open_issues, "--check")

    def with_gh(self, open_issues, *args):
        """Run `update *args` with a FACTORY_GH stub. Returns (result, [{args, stdin}] for each gh call)."""
        calls = self.tmp / "gh-calls.jsonl"
        script = self.tmp / "gh.py"
        script.write_text(
            "import json, sys\n"
            "args = sys.argv[1:]\n"
            f"with open({str(calls)!r}, 'a', encoding='utf-8') as f:\n"
            "    stdin = sys.stdin.read() if '--body-file' in args else ''\n"
            "    f.write(json.dumps({'args': args, 'stdin': stdin}) + '\\n')\n"
            "if args[:2] == ['issue', 'list']:\n"
            f"    print(json.dumps({list(open_issues)!r}))\n"
            "elif args[:2] == ['issue', 'create']:\n"
            "    print('https://github.com/o/r/issues/99')\n"
            "elif args[:2] == ['pr', 'create']:\n"
            "    print('https://github.com/o/r/pull/98')\n"
            "else:\n"
            "    sys.exit(f'fake gh: unexpected {args}')\n", encoding="utf-8")
        res = subprocess.run([sys.executable, str(self.proj.path / "factory" / "bin" / "update"), *args,
                              "--from", str(self.up.path)], capture_output=True, text=True, encoding="utf-8",
                             cwd=self.tmp, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1", FACTORY_GH=str(script)))
        lines = calls.read_text(encoding="utf-8").splitlines() if calls.exists() else []
        return res, [json.loads(line) for line in lines]

    def snapshot(self):
        return (self.proj.git("branch", "--show-current"), self.proj.git("rev-parse", "HEAD"), self.branches(),
                self.proj.git("status", "--porcelain"))

    def test_check_up_to_date(self):
        base = self.upstream({"a.md": "a\n"}, MANIFEST + "a.md\n")
        self.install(base)
        res, calls = self.check()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout, f"already up to date at {base[:7]}\n")
        self.assertEqual(calls, [])

    def test_check_files_issue(self):
        base, _ = self.base_and_new({"a.md": "a\n"}, {"a.md": "a2\n"})
        self.upstream({"factory/config.json": '{"labels": {"queue": "factory"}}\n'})
        self.up.write("b.md", "b\n")
        second = self.up.commit("Add b.md")
        self.proj.write("a.md", "uncommitted\n")
        before = self.snapshot()
        res, calls = self.check([{"number": 3, "title": "Something else"}])
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("https://github.com/o/r/issues/99", res.stdout)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.proj.read("a.md"), "uncommitted\n")
        creates = [c for c in calls if c["args"][:2] == ["issue", "create"]]
        self.assertEqual(len(creates), 1)
        self.assertEqual(creates[0]["args"], ["issue", "create", "--title", "Update the factory from software-factory",
                                              "--label", "factory", "--body-file", "-"])
        body = creates[0]["stdin"]
        log = self.up.git("log", "--format=%h %s", f"{base}..{second}").splitlines()
        self.assertEqual(len(log), 3)
        for line in log:
            self.assertIn(line + "\n", body)
        self.assertIn(base[:7], body)
        self.assertIn(second[:7], body)
        self.assertIn(str(self.up.path), body)
        self.assertIn("`factory/config.json`: manual", body)
        self.assertIn("running `factory/bin/update`", body)
        listing = [c for c in calls if c["args"][:2] == ["issue", "list"]]
        self.assertEqual(len(listing), 1)
        for arg in ("--label", "factory", "--state", "open", "number,title"):
            self.assertIn(arg, listing[0]["args"])

    def test_check_no_manual_files(self):
        self.base_and_new({"a.md": "a\n"}, {"a.md": "a2\n"})
        res, calls = self.check()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("None: upstream changed no gate-protected file.", calls[-1]["stdin"])

    def test_check_issue_already_open(self):
        self.base_and_new({"a.md": "a\n"}, {"a.md": "a2\n"})
        res, calls = self.check([{"number": 7, "title": "Update the factory from software-factory"}])
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("#7", res.stdout)
        self.assertFalse([c for c in calls if c["args"][:2] == ["issue", "create"]])

    def test_check_commit_text_is_data(self):
        self.base_and_new({"a.md": "a\n"}, {"a.md": "a2\n"})
        subject = '$(touch pwned) "quoted" `x`'
        self.up.write("b.md", "b\n")
        self.up.commit(subject)
        res, calls = self.check()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn(subject, calls[-1]["stdin"])
        for where in (self.tmp, self.proj.path, self.up.path, REPO):
            self.assertFalse((where / "pwned").exists(), where)

    def test_check_gh_failure_exits_2(self):
        self.base_and_new({"a.md": "a\n"}, {"a.md": "a2\n"})
        script = self.tmp / "gh.py"
        script.write_text("import sys\nsys.exit('boom')\n", encoding="utf-8")
        res = subprocess.run([sys.executable, str(self.proj.path / "factory" / "bin" / "update"), "--check",
                              "--from", str(self.up.path)], capture_output=True, text=True, encoding="utf-8",
                             env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1", FACTORY_GH=str(script)))
        self.assertEqual(res.returncode, 2)
        self.assertTrue(res.stderr.startswith("update: "), res.stderr)

    def changelog_update(self, base_log, new_log):
        """Base with `base_log` as CHANGELOG.md (None: none), install, new with `new_log`. Returns new."""
        base = self.upstream({"a.md": "a\n", **({"CHANGELOG.md": base_log} if base_log else {})},
                             MANIFEST + "a.md\n")
        self.install(base)
        files = {"a.md": "a2\n"}
        if new_log:
            files["CHANGELOG.md"] = new_log
        elif base_log:
            files["CHANGELOG.md"] = None
        return self.upstream(files)

    def step_lines(self, res):
        return [line for line in res.stdout.splitlines() if line.startswith("manual step")]

    def test_changelog_steps_of_new_entries(self):
        new = self.changelog_update(CHANGELOG_BASE, CHANGELOG_NEW)
        res = self.update()
        self.assertEqual(res.returncode, 0, res.stderr)
        lines = res.stdout.splitlines()
        committed = lines.index(f"committed on branch factory-update/{new[:7]}; review it, resolve any conflicts "
                                "there, then merge it")
        self.assertEqual(lines[committed + 1:committed + 4], [
            "manual step #3: add `X` to `.claude/settings.json` in a direct PR to the base branch",
            "manual step #3: delete `factory/bin/old`",
            "manual step #2: move edits into `factory/local/`"])
        self.assertIn("by hand", lines[committed + 4])
        self.assertEqual(len(lines), committed + 5)
        self.assertNotIn("#1", res.stdout)
        self.assertNotIn("outside", res.stdout)
        self.assertNotIn("CHANGELOG.md", self.proj.git("diff", "HEAD~1", "--name-only").split())
        self.assert_clean_on(new[:7])

    def test_changelog_missing_at_base_counts_all(self):
        self.changelog_update(None, CHANGELOG_NEW)
        res = self.update()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual([line.split(":")[0] for line in self.step_lines(res)],
                         ["manual step #3", "manual step #3", "manual step #2", "manual step #1"])

    def test_changelog_no_new_entries(self):
        self.changelog_update(CHANGELOG_NEW, CHANGELOG_NEW.replace("Line one", "Line one changed"))
        res = self.update()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.step_lines(res), [])
        self.assertNotIn("by hand", res.stdout)

    def test_changelog_missing_at_new(self):
        self.changelog_update(CHANGELOG_BASE, None)
        res = self.update()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.step_lines(res), [])

    def test_check_body_lists_manual_steps(self):
        self.changelog_update(CHANGELOG_BASE, CHANGELOG_NEW)
        res, calls = self.check()
        self.assertEqual(res.returncode, 0, res.stderr)
        body = calls[-1]["stdin"]
        files, steps = body.index("## Manual files"), body.index("## Manual steps")
        self.assertLess(files, steps)
        self.assertLess(steps, body.index("running `factory/bin/update`"))
        self.assertIn("- #3: delete `factory/bin/old`\n", body[steps:])
        self.assertIn("- #2: move edits into `factory/local/`\n", body[steps:])
        self.assertNotIn("## Conflicts", body)

    def test_check_body_no_manual_steps(self):
        self.base_and_new({"a.md": "a\n"}, {"a.md": "a2\n"})
        res, calls = self.check()
        self.assertEqual(res.returncode, 0, res.stderr)
        body = calls[-1]["stdin"]
        self.assertLess(body.index("## Manual files"), body.index("## Manual steps"))
        self.assertIn("## Manual steps\n\nNone: the changelog lists no manual steps for these changes.\n", body)

    def test_changelog_not_utf8_exits_2(self):
        self.changelog_update(CHANGELOG_BASE, None)
        (self.up.path / "CHANGELOG.md").write_bytes(b"## #9: bad \xff\n")
        new = self.up.commit()
        before = self.branches()
        res = self.update()
        self.assertEqual(res.returncode, 2)
        self.assertIn(f"CHANGELOG.md at {new[:7]} is not UTF-8", res.stderr)
        self.assertEqual(self.branches(), before)
        self.assertEqual(self.proj.git("status", "--porcelain"), "")
        res, calls = self.check()
        self.assertEqual(res.returncode, 2)
        self.assertFalse([c for c in calls if c["args"][:2] == ["issue", "create"]])

    def origin(self):
        """A local bare repo as the project's origin."""
        bare = self.tmp / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True, capture_output=True)
        self.proj.git("remote", "add", "origin", str(bare))
        return bare

    def origin_refs(self, bare):
        return subprocess.run(["git", "for-each-ref", "--format=%(refname) %(objectname)"], cwd=bare,
                              capture_output=True, text=True, check=True).stdout.splitlines()

    def test_pr_pushes_and_opens_pr(self):
        new = self.changelog_update(CHANGELOG_BASE, CHANGELOG_NEW)
        bare = self.origin()
        res, calls = self.with_gh((), "--pr")
        self.assertEqual(res.returncode, 0, res.stderr)
        branch = f"factory-update/{new[:7]}"
        head = self.proj.git("rev-parse", "HEAD").strip()
        self.assertEqual(self.origin_refs(bare), [f"refs/heads/{branch} {head}"])
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["args"], ["pr", "create", "--base", "main", "--head", branch,
                                            "--title", f"Update factory to {new[:7]}", "--body-file", "-"])
        body = calls[0]["stdin"]
        for section in ("## Upstream commits", "## Manual files", "## Manual steps"):
            self.assertIn(section + "\n", body)
        self.assertIn("`factory/bin/update --pr` merged `main`", body)
        self.assertIn("- #2: move edits into `factory/local/`", body)
        self.assertNotIn("## Conflicts", body)
        self.assertIn("https://github.com/o/r/pull/98", res.stdout.splitlines()[-1])
        self.assert_clean_on(new[:7])

    def test_pr_conflict_still_opens_pr(self):
        base = self.upstream({"d.md": LINES}, MANIFEST + "d.md\n")
        self.install(base)
        self.proj.write("d.md", LINES.replace("line 2", "project 2"))
        self.proj.commit()
        new = self.upstream({"d.md": LINES.replace("line 2", "upstream 2")})
        bare = self.origin()
        res, calls = self.with_gh((), "--pr")
        self.assertEqual(res.returncode, 1, res.stderr)
        self.assertIn("conflict d.md", res.stdout.splitlines())
        self.assertEqual(len(self.origin_refs(bare)), 1)
        self.assertEqual(calls[0]["args"][:2], ["pr", "create"])
        self.assertIn("## Conflicts\n", calls[0]["stdin"])
        self.assertIn("- `d.md`", calls[0]["stdin"])
        self.assertIn("## Manual steps\n\nNone:", calls[0]["stdin"])
        self.assert_clean_on(new[:7])

    def test_pr_with_check_is_usage_error(self):
        self.base_and_new({"a.md": "a\n"}, {"a.md": "a2\n"})
        before = self.snapshot()
        res, calls = self.with_gh((), "--pr", "--check")
        self.assertEqual(res.returncode, 2)
        self.assertIn("not allowed with", res.stderr)
        self.assertEqual(calls, [])
        self.assertEqual(self.snapshot(), before)

    def test_pr_detached_head_refused(self):
        self.base_and_new({"a.md": "a\n"}, {"a.md": "a2\n"})
        self.proj.git("checkout", "-q", "--detach")
        before = self.branches()
        res, calls = self.with_gh((), "--pr")
        self.assertEqual(res.returncode, 2)
        self.assertIn("detached HEAD", res.stderr)
        self.assertEqual(self.branches(), before)
        self.assertEqual(calls, [])

    def test_no_pr_pushes_nothing(self):
        self.changelog_update(CHANGELOG_BASE, CHANGELOG_NEW)
        bare = self.origin()
        res, calls = self.with_gh(())
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.origin_refs(bare), [])
        self.assertEqual(calls, [])

    def test_protected_list_mirrors_gate(self):
        def constant(path, name):
            module = ast.parse((REPO / path).read_text(encoding="utf-8"))
            for node in module.body:
                if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == name for t in node.targets):
                    return ast.literal_eval(node.value)
            self.fail(f"{name} not found in {path}")

        self.assertEqual(constant("factory/bin/update", "GATE_PROTECTED"),
                         constant("factory/bin/gate", "FACTORY_FILES"))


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
