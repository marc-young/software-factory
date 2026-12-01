"""Tests for factory/bin/update and factory/manifest.txt, with local git repos only."""

import ast
import importlib.util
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


def import_factory_changelog():
    spec = importlib.util.spec_from_file_location("factory_changelog",
                                                  REPO / "factory" / "bin" / "factory_changelog.py")
    module = importlib.util.module_from_spec(spec)
    saved, sys.dont_write_bytecode = sys.dont_write_bytecode, True  # no __pycache__ in factory/bin/
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = saved
    return module


factory_changelog = import_factory_changelog()
LINES = "".join(f"line {i}\n" for i in range(1, 11))
SECRET_URL = "https://user:s3cret@example.invalid/sf.git"
MANIFEST = ("factory/manifest.txt\nfactory/bin/update\nfactory/bin/factory_config.py\n"
            "factory/bin/factory_changelog.py\nfactory/config.json\n")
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
REAL_CHANGELOG = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
UPDATE_ALLOW, HEALTH_ALLOW = "Bash(factory/bin/update:*)", "Bash(factory/bin/health:*)"
HEALTH_IGNORE = "/factory/health/"
APPLIED_LINES = [
    f"applied step #34: added `{UPDATE_ALLOW}` to permissions.allow in .claude/settings.json",
    f"applied step #62: added `{HEALTH_ALLOW}` to permissions.allow in .claude/settings.json",
    f"applied step #63: added `{HEALTH_IGNORE}` to .gitignore"]
SETTINGS = '{\n  "permissions": {\n    "allow": [\n      "Bash(git:*)"\n    ]\n  },\n  "model": "x"\n}\n'
BAD_STEP = "## #4: Fourth\n\n### Applied steps\n\n- allow `Bash(x:*)` and more\n\n"


def changelog_before(number):
    """The repo's CHANGELOG.md with every entry from #<number> upward (and every #PRNUM one) removed."""
    lines = REAL_CHANGELOG.splitlines(keepends=True)
    first = next(i for i, line in enumerate(lines) if line.startswith("## "))
    numbers = [re.match(r"## #(\d+):", line) for line in lines]
    keep = next(i for i, m in enumerate(numbers) if m and int(m.group(1)) < number)
    return "".join(lines[:first] + lines[keep:])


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
        for path in ("factory/bin/update", "factory/bin/factory_config.py", "factory/bin/factory_changelog.py",
                     "factory/config.json"):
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
        """A project holding the upstream's files at `sha` (no shared history), plus a README.

        Its `main` is pushed to a local bare repo, its origin."""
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
        self.bare = self.tmp / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", str(self.bare)], check=True, capture_output=True)
        self.proj.git("remote", "add", "origin", str(self.bare))
        self.proj.git("push", "-q", "origin", "main")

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
        base = self.upstream({"factory/a.md": "a\n", "factory/b.md": "b\n", "factory/c.md": LINES,
                              "factory/d.md": LINES, "factory/e.md": "e\n", "factory/gone.md": "gone\n",
                              "factory/edited.md": "edited\n"},
                             MANIFEST + "".join(f"factory/{name}.md\n" for name in "a b c d e gone edited".split()))
        self.install(base)
        self.proj.write("factory/c.md", LINES.replace("line 9", "project 9"))
        self.proj.write("factory/d.md", LINES.replace("line 2", "project 2"))
        self.proj.write("factory/edited.md", "edited here\n")
        self.proj.commit()
        new = self.upstream({"factory/b.md": "b2\n", "factory/c.md": LINES.replace("line 1\n", "upstream 1\n"),
                             "factory/d.md": LINES.replace("line 2", "upstream 2"), "factory/new.md": "new\n",
                             "factory/gone.md": None, "factory/edited.md": None},
                            MANIFEST + "".join(f"factory/{name}.md\n" for name in "a b c d e new".split()))
        res = self.update()
        short = new[:7]
        self.assertEqual(res.returncode, 1, res.stderr)
        self.assertEqual(res.stdout.splitlines(), [
            "updated factory/manifest.txt", "updated factory/b.md", "merged factory/c.md", "conflict factory/d.md",
            "added factory/new.md", "deleted factory/gone.md", "kept factory/edited.md",
            f"committed on branch factory-update/{short}; review it, resolve any conflicts there, then merge it"])
        self.assertEqual(self.proj.read("factory/b.md"), "b2\n")
        self.assertEqual(self.proj.read("factory/c.md"),
                         LINES.replace("line 1\n", "upstream 1\n").replace("line 9", "project 9"))
        self.assertIn("<<<<<<<", self.proj.read("factory/d.md"))
        self.assertEqual(self.proj.read("factory/new.md"), "new\n")
        self.assertFalse((self.proj.path / "factory/gone.md").exists())
        self.assertEqual(self.proj.read("factory/edited.md"), "edited here\n")
        self.assertEqual(self.proj.read("factory/UPSTREAM"), new + "\n")
        self.assertEqual(self.proj.git("log", "-1", "--format=%s").strip(), f"Update factory to {short}")
        self.assert_clean_on(short)
        self.assertEqual(self.proj.git("show", "HEAD:factory/UPSTREAM"), new + "\n")

    def test_clean_merge_exits_0(self):
        _, new = self.base_and_new({"factory/a.md": "a\n"}, {"factory/a.md": "a2\n"})
        res = self.update()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("updated factory/a.md", res.stdout.splitlines())
        self.assert_clean_on(new[:7])

    def test_dirty_tree_refused(self):
        self.base_and_new({"factory/a.md": "a\n"}, {"factory/a.md": "a2\n"})
        self.proj.write("factory/a.md", "dirty\n")
        before = self.branches()
        res = self.update()
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("working tree has changes", res.stderr)
        self.assertEqual(len(res.stderr.splitlines()), 1)
        self.assertEqual(self.branches(), before)
        self.assertEqual(self.proj.read("factory/a.md"), "dirty\n")
        self.assertEqual(self.proj.git("status", "--porcelain"), " M factory/a.md\n")

    def test_no_upstream_file_needs_base(self):
        base = self.upstream({"factory/a.md": "a\n"}, MANIFEST + "factory/a.md\n")
        self.install(base, upstream_file=False)
        new = self.upstream({"factory/a.md": "a2\n"})
        before = self.branches()
        res = self.update()
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("factory/UPSTREAM is missing", res.stderr)
        self.assertEqual(self.branches(), before)
        res = self.update("--base", base)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("updated factory/a.md", res.stdout.splitlines())
        self.assertEqual(self.proj.read("factory/UPSTREAM"), new + "\n")
        self.assert_clean_on(new[:7])

    def test_leading_dash_refused(self):
        self.base_and_new({"factory/a.md": "a\n"}, {"factory/a.md": "a2\n"})
        for arg in ("--ref=-x", "--base=-x", "--from=-x"):
            res = self.update(arg)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("must not start with '-'", res.stderr)

    def test_no_manifest_at_base_deletes_nothing(self):
        base = self.upstream({"factory/a.md": "a\n", "factory/old.md": "old\n"})
        self.install(base)
        new = self.upstream({"factory/a.md": "a2\n"}, MANIFEST + "factory/a.md\n")
        res = self.update()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn(f"no manifest at base {base[:7]}; no files deleted", res.stdout.splitlines())
        self.assertFalse([line for line in res.stdout.splitlines() if line.startswith("deleted ")])
        self.assertTrue((self.proj.path / "factory/old.md").exists())
        self.assertIn("added factory/manifest.txt", res.stdout.splitlines())
        self.assert_clean_on(new[:7])

    def assert_manifest_refused(self, entry):
        self.base_and_new({"factory/a.md": "a\n"}, {"factory/checks.sh": "echo hacked\n"}, MANIFEST + entry + "\n")
        before = self.branches()
        res = self.update()
        self.assertEqual(res.returncode, 2, res.stderr)
        self.assertIn(f"refusing manifest entry {entry!r}", res.stderr)
        self.assertEqual(self.branches(), before)
        self.assertEqual(self.proj.git("status", "--porcelain"), "")

    def test_dotdot_entry_refused(self):
        self.assert_manifest_refused("../outside.md")

    def test_project_owned_entry_refused(self):
        self.assert_manifest_refused("factory/checks.sh")

    def test_project_owned_entry_refused_case_insensitively(self):
        self.assert_manifest_refused("Factory/Checks.sh")

    def test_short_name_entry_refused(self):
        self.assert_manifest_refused("factory/CONFIG~1.JSO")

    def test_short_name_folder_entry_refused(self):
        self.assert_manifest_refused("factory/x~2/y.md")

    def test_root_level_entry_refused(self):
        self.assert_manifest_refused("README.md")

    def test_entry_outside_factory_and_claude_refused(self):
        self.assert_manifest_refused("docs/x.md")

    def test_root_level_base_entry_skipped(self):
        _, new = self.base_and_new({"factory/a.md": "a\n", "README.md": "upstream\n"}, {"factory/a.md": "a2\n"},
                                   MANIFEST + "factory/a.md\n")
        res = self.update()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("update: skipping base manifest entry 'README.md': it is outside .claude/ and factory/",
                      res.stderr.splitlines())
        self.assertNotIn("deleted README.md", res.stdout.splitlines())
        self.assertEqual(self.proj.read("README.md"), "project\n")
        self.assert_clean_on(new[:7])

    def test_non_hex_base_refused(self):
        self.base_and_new({"factory/a.md": "a\n"}, {"factory/a.md": "a2\n"})
        before = self.branches()
        for value in ("xyz1234", "abc12", "a" * 41):
            res = self.update("--base", value)
            self.assertEqual(res.returncode, 2, res.stderr)
            self.assertEqual(res.stderr.splitlines(), ["update: --base must be a 7 to 40 character hex commit SHA"])
        self.assertEqual(self.branches(), before)
        self.assertFalse((self.proj.path / ".git" / "FETCH_HEAD").exists())

    def test_non_hex_upstream_file_refused(self):
        self.base_and_new({"factory/a.md": "a\n"}, {"factory/a.md": "a2\n"})
        self.proj.write("factory/UPSTREAM", "main\n")
        self.proj.commit()
        before = self.branches()
        res = self.update()
        self.assertEqual(res.returncode, 2, res.stderr)
        self.assertEqual(res.stderr.splitlines(),
                         ["update: factory/UPSTREAM must hold a 7 to 40 character hex commit SHA"])
        self.assertEqual(self.branches(), before)

    def test_already_up_to_date(self):
        base = self.upstream({"factory/a.md": "a\n"}, MANIFEST + "factory/a.md\n")
        self.install(base)
        before = self.branches()
        res = self.update()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout, f"already up to date at {base[:7]}\n")
        self.assertEqual(self.branches(), before)

    def test_existing_branch_refused(self):
        _, new = self.base_and_new({"factory/a.md": "a\n"}, {"factory/a.md": "a2\n"})
        self.proj.git("branch", f"factory-update/{new[:7]}")
        res = self.update()
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("already exists", res.stderr)
        self.assertEqual(self.proj.read("factory/a.md"), "a\n")

    def test_crlf_working_copy_merges(self):
        base = self.upstream({"factory/c.md": LINES}, MANIFEST + "factory/c.md\n")
        self.install(base, autocrlf="true", newline="\r\n")
        self.assertIn(b"\r\n", (self.proj.path / "factory/c.md").read_bytes())
        self.proj.write("factory/c.md", LINES.replace("line 9", "project 9"), "\r\n")
        self.proj.commit()
        new = self.upstream({"factory/c.md": LINES.replace("line 1\n", "upstream 1\n")})
        res = self.update()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("merged factory/c.md", res.stdout.splitlines())
        self.assertEqual(self.proj.git("diff", "HEAD"), "")
        expected = LINES.replace("line 1\n", "upstream 1\n").replace("line 9", "project 9")
        self.assertEqual((self.proj.path / "factory/c.md").read_bytes(), expected.replace("\n", "\r\n").encode())
        self.assertEqual(self.proj.git("show", "HEAD:factory/c.md"), expected)
        self.assert_clean_on(new[:7])

    def test_gate_protected_change_is_manual(self):
        base, new = self.base_and_new({"factory/a.md": "a\n", ".claude/settings.json": "{}\n"},
                                      {"factory/a.md": "a2\n", ".claude/settings.json": '{"new": 1}\n',
                                       "factory/config.json": '{"labels": {"queue": "factory"}}\n',
                                       "factory/bin/job": "job 2\n"},
                                      MANIFEST + "factory/a.md\n.claude/settings.json\nfactory/bin/job\n")
        config = self.proj.read("factory/config.json")
        res = self.update()
        self.assertEqual(res.returncode, 0, res.stderr)
        lines = res.stdout.splitlines()
        for line in ("manual factory/config.json", "manual .claude/settings.json", "updated factory/a.md",
                     "added factory/bin/job"):
            self.assertIn(line, lines)
        self.assertIn("direct PR to the base branch", lines[-1])
        self.assertEqual(self.proj.read("factory/config.json"), config)
        self.assertEqual(self.proj.read(".claude/settings.json"), "{}\n")
        self.assertEqual(self.proj.read("factory/a.md"), "a2\n")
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
        self.base_and_new({"factory/a.md": "a\n", ".claude/settings.json": "{}\n"}, {"factory/a.md": "a2\n"})
        self.proj.write(".claude/settings.json", '{"project": 1}\n')
        self.proj.commit()
        res = self.update()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse([line for line in res.stdout.splitlines() if line.startswith("manual")], res.stdout)
        self.assertNotIn("direct PR", res.stdout)
        self.assertEqual(self.proj.read(".claude/settings.json"), '{"project": 1}\n')

    def test_dropped_gate_protected_file_not_deleted(self):
        _, new = self.base_and_new({"factory/a.md": "a\n", ".claude/settings.json": "{}\n"},
                                   {".claude/settings.json": None}, MANIFEST + "factory/a.md\n")
        res = self.update()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("manual .claude/settings.json", res.stdout.splitlines())
        self.assertNotIn("deleted .claude/settings.json", res.stdout.splitlines())
        self.assertEqual(self.proj.read(".claude/settings.json"), "{}\n")
        self.assert_clean_on(new[:7])

    def test_executable_bit_follows_upstream(self):
        base = self.upstream({"factory/tool": "#!/bin/sh\n"}, MANIFEST + "factory/tool\n")
        self.install(base)
        self.up.write("factory/tool", "#!/bin/sh\necho hi\n")
        self.up.git("add", "factory/tool")
        self.up.git("update-index", "--chmod=+x", "factory/tool")
        self.up.git("commit", "-q", "-m", "exec")
        res = self.update()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("updated factory/tool", res.stdout.splitlines())
        self.assertTrue(self.proj.git("ls-files", "-s", "factory/tool").startswith("100755 "))

    def check(self, open_issues=(), closed_issues=()):
        """Run `update --check` with a FACTORY_GH stub. Returns (result, [{args, stdin}] for each gh call)."""
        return self.with_gh(open_issues, "--check", closed_issues=closed_issues)

    def with_gh(self, open_issues, *args, url=None, closed_issues=()):
        """Run `update *args --from <url, default: the upstream's path>` with a FACTORY_GH stub.

        `issue list --state closed` answers `closed_issues`, any other state `open_issues`.
        Returns (result, [{args, stdin}] for each gh call)."""
        calls = self.tmp / "gh-calls.jsonl"
        script = self.tmp / "gh.py"
        script.write_text(
            "import json, sys\n"
            "args = sys.argv[1:]\n"
            f"with open({str(calls)!r}, 'a', encoding='utf-8') as f:\n"
            "    stdin = sys.stdin.read() if '--body-file' in args else ''\n"
            "    f.write(json.dumps({'args': args, 'stdin': stdin}) + '\\n')\n"
            "if args[:2] == ['issue', 'list'] and args[args.index('--state') + 1] == 'closed':\n"
            f"    print(json.dumps({list(closed_issues)!r}))\n"
            "elif args[:2] == ['issue', 'list']:\n"
            f"    print(json.dumps({list(open_issues)!r}))\n"
            "elif args[:2] == ['issue', 'create']:\n"
            "    print('https://github.com/o/r/issues/99')\n"
            "elif args[:2] == ['pr', 'create']:\n"
            "    print('https://github.com/o/r/pull/98')\n"
            "else:\n"
            "    sys.exit(f'fake gh: unexpected {args}')\n", encoding="utf-8")
        res = subprocess.run([sys.executable, str(self.proj.path / "factory" / "bin" / "update"), *args,
                              "--from", url or str(self.up.path)], capture_output=True, text=True, encoding="utf-8",
                             cwd=self.tmp, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1", FACTORY_GH=str(script)))
        lines = calls.read_text(encoding="utf-8").splitlines() if calls.exists() else []
        return res, [json.loads(line) for line in lines]

    def snapshot(self):
        return (self.proj.git("branch", "--show-current"), self.proj.git("rev-parse", "HEAD"), self.branches(),
                self.proj.git("status", "--porcelain"))

    def test_check_up_to_date(self):
        base = self.upstream({"factory/a.md": "a\n"}, MANIFEST + "factory/a.md\n")
        self.install(base)
        res, calls = self.check()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout, f"already up to date at {base[:7]}\n")
        self.assertEqual(calls, [])

    def test_check_files_issue(self):
        base, _ = self.base_and_new({"factory/a.md": "a\n"}, {"factory/a.md": "a2\n"})
        self.upstream({"factory/config.json": '{"labels": {"queue": "factory"}}\n'})
        self.up.write("factory/b.md", "b\n")
        second = self.up.commit("Add b.md")
        self.proj.write("factory/a.md", "uncommitted\n")
        before = self.snapshot()
        res, calls = self.check([{"number": 3, "title": "Something else"}])
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("https://github.com/o/r/issues/99", res.stdout)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.proj.read("factory/a.md"), "uncommitted\n")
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
        self.assertEqual(len(listing), 2)
        for arg in ("--label", "factory", "--state", "open", "number,title"):
            self.assertIn(arg, listing[0]["args"])
        for arg in ("--label", "factory", "--state", "closed", "number,title,body"):
            self.assertIn(arg, listing[1]["args"])

    def test_check_no_manual_files(self):
        self.base_and_new({"factory/a.md": "a\n"}, {"factory/a.md": "a2\n"})
        res, calls = self.check()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("None: upstream changed no gate-protected file.", calls[-1]["stdin"])

    def test_check_issue_already_open(self):
        self.base_and_new({"factory/a.md": "a\n"}, {"factory/a.md": "a2\n"})
        res, calls = self.check([{"number": 7, "title": "Update the factory from software-factory"}])
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("#7", res.stdout)
        self.assertFalse([c for c in calls if c["args"][:2] == ["issue", "create"]])

    def test_check_commit_text_is_data(self):
        self.base_and_new({"factory/a.md": "a\n"}, {"factory/a.md": "a2\n"})
        subject = '$(touch pwned) "quoted" `x`'
        self.up.write("factory/b.md", "b\n")
        self.up.commit(subject)
        res, calls = self.check()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn(subject, calls[-1]["stdin"])
        for where in (self.tmp, self.proj.path, self.up.path, REPO):
            self.assertFalse((where / "pwned").exists(), where)

    def test_check_fence_longer_than_backtick_run(self):
        self.base_and_new({"factory/a.md": "a\n"}, {"factory/a.md": "a2\n"})
        subject = "Quote ``` and `` in a subject"
        self.up.write("factory/b.md", "b\n")
        self.up.commit(subject)
        res, calls = self.check()
        self.assertEqual(res.returncode, 0, res.stderr)
        lines = calls[-1]["stdin"].splitlines()
        start = lines.index("## Upstream commits") + 2
        fence = lines[start]
        self.assertEqual(fence, "````")
        self.assertIn(fence, lines[start + 1:])
        self.assertEqual(lines[start + 1].split(" ", 1)[1], subject)  # newest commit first

    def test_check_redacts_credentials(self):
        self.base_and_new({"factory/a.md": "a\n"}, {"factory/a.md": "a2\n"})
        self.proj.git("config", f"url.{self.up.path.as_posix()}.insteadOf", SECRET_URL)
        res, calls = self.with_gh((), "--check", url=SECRET_URL)
        self.assertEqual(res.returncode, 0, res.stderr)
        body = calls[-1]["stdin"]
        self.assertIn("https://example.invalid/sf.git", body)
        for text in (res.stdout, res.stderr, body):
            self.assertNotIn("s3cret", text)
            self.assertNotIn("user:", text)

    def test_missing_base_redacts_credentials(self):
        self.base_and_new({"factory/a.md": "a\n"}, {"factory/a.md": "a2\n"})
        self.proj.git("config", f"url.{self.up.path.as_posix()}.insteadOf", SECRET_URL)
        res, _ = self.with_gh((), "--check", "--base", "0" * 40, url=SECRET_URL)
        self.assertEqual(res.returncode, 2, res.stderr)
        self.assertIn(f"base commit {'0' * 40} not found in https://example.invalid/sf.git", res.stderr)
        self.assertNotIn("s3cret", res.stderr)

    def test_git_failure_redacts_credentials(self):
        self.base_and_new({"factory/a.md": "a\n"}, {"factory/a.md": "a2\n"})
        self.proj.git("config", f"url.{(self.tmp / 'missing').as_posix()}.insteadOf", SECRET_URL)
        res, _ = self.with_gh((), "--check", url=SECRET_URL)
        self.assertEqual(res.returncode, 2, res.stderr)
        self.assertIn("`git fetch -q --no-tags https://example.invalid/sf.git main` failed", res.stderr)
        self.assertNotIn("s3cret", res.stderr)

    def test_check_gh_failure_exits_2(self):
        self.base_and_new({"factory/a.md": "a\n"}, {"factory/a.md": "a2\n"})
        script = self.tmp / "gh.py"
        script.write_text("import sys\nsys.exit('boom')\n", encoding="utf-8")
        res = subprocess.run([sys.executable, str(self.proj.path / "factory" / "bin" / "update"), "--check",
                              "--from", str(self.up.path)], capture_output=True, text=True, encoding="utf-8",
                             env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1", FACTORY_GH=str(script)))
        self.assertEqual(res.returncode, 2)
        self.assertTrue(res.stderr.startswith("update: "), res.stderr)

    def changelog_update(self, base_log, new_log):
        """Base with `base_log` as CHANGELOG.md (None: none), install, new with `new_log`. Returns new."""
        base = self.upstream({"factory/a.md": "a\n", **({"CHANGELOG.md": base_log} if base_log else {})},
                             MANIFEST + "factory/a.md\n")
        self.install(base)
        files = {"factory/a.md": "a2\n"}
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

    def local_rule_lines(self, res):
        return [line for line in res.stdout.splitlines() if line.startswith("local rule")]

    def test_local_rules_of_changed_agent(self):
        _, new = self.base_and_new({".claude/agents/x.md": "x\n"}, {".claude/agents/x.md": "x2\n"})
        self.proj.write("factory/local/x.md", "# x\n\n<!-- factory-rule: r1 -->\nrule one\n\n"
                        "  <!-- factory-rule: r2 -->\nrule two\n")
        self.proj.commit()
        res = self.update()
        self.assertEqual(res.returncode, 0, res.stderr)
        lines = res.stdout.splitlines()
        committed = lines.index(f"committed on branch factory-update/{new[:7]}; review it, resolve any conflicts "
                                "there, then merge it")
        self.assertEqual(self.local_rule_lines(res), [
            "local rule r1 in factory/local/x.md: .claude/agents/x.md changed upstream; check it still applies",
            "local rule r2 in factory/local/x.md: .claude/agents/x.md changed upstream; check it still applies"])
        self.assertEqual(lines[committed + 1:], self.local_rule_lines(res))
        self.assert_clean_on(new[:7])

    def test_no_local_rules_for_unchanged_agent(self):
        self.base_and_new({".claude/agents/x.md": "x\n", "factory/a.md": "a\n"}, {"factory/a.md": "a2\n"})
        self.proj.write("factory/local/x.md", "<!-- factory-rule: r1 -->\nrule one\n")
        self.proj.commit()
        res = self.update()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.local_rule_lines(res), [])

    def test_no_local_rules_without_local_file(self):
        self.base_and_new({".claude/agents/x.md": "x\n"}, {".claude/agents/x.md": "x2\n"})
        res = self.update()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("updated .claude/agents/x.md", res.stdout.splitlines())
        self.assertEqual(self.local_rule_lines(res), [])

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
        self.base_and_new({"factory/a.md": "a\n"}, {"factory/a.md": "a2\n"})
        res, calls = self.check()
        self.assertEqual(res.returncode, 0, res.stderr)
        body = calls[-1]["stdin"]
        self.assertLess(body.index("## Manual files"), body.index("## Manual steps"))
        self.assertIn("## Manual steps\n\nNone: the changelog lists no manual steps for these changes.\n", body)

    def applied_update(self, settings=SETTINGS, gitignore="/factory/jobs/\n", newline="\n"):
        """Base with the repo's CHANGELOG.md from before #34, install, project's settings and .gitignore (None:
        none), new with the real CHANGELOG.md. Returns new."""
        new = self.changelog_update(changelog_before(34), REAL_CHANGELOG)
        for path, text in ((".claude/settings.json", settings), (".gitignore", gitignore)):
            if text is not None:
                self.proj.write(path, text, newline)
        self.proj.commit("project files")
        return new

    def head_bytes(self, path):
        return subprocess.run(["git", "show", f"HEAD:{path}"], cwd=self.proj.path, capture_output=True,
                              check=True).stdout

    def applied_lines(self, res):
        return [line for line in res.stdout.splitlines() if line.startswith("applied step")]

    def test_applied_steps_from_before_34(self):
        new = self.applied_update()
        res = self.update()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.applied_lines(res), APPLIED_LINES)
        lines = res.stdout.splitlines()
        committed = lines.index(f"committed on branch factory-update/{new[:7]}; review it, resolve any conflicts "
                                "there, then merge it")
        self.assertEqual(lines[committed - 3:committed], APPLIED_LINES)
        self.assertIn("updated factory/a.md", lines[:committed - 3])
        settings, gitignore = self.proj.read(".claude/settings.json"), self.proj.read(".gitignore")
        for value, text in ((UPDATE_ALLOW, settings), (HEALTH_ALLOW, settings), (HEALTH_IGNORE, gitignore)):
            self.assertEqual(text.count(value), 1, value)
        self.assertEqual(settings, SETTINGS.replace('"Bash(git:*)"', f'"Bash(git:*)",\n      "{UPDATE_ALLOW}",\n'
                                                    f'      "{HEALTH_ALLOW}"'))
        self.assertEqual(gitignore, "/factory/jobs/\n/factory/health/\n")
        self.assertEqual(self.proj.git("log", "-1", "--format=%s").strip(), f"Update factory to {new[:7]}")
        stat = self.proj.git("show", "--stat", "--format=", "HEAD")
        self.assertIn(".claude/settings.json", stat)
        self.assertIn(".gitignore", stat)
        # Only the manual steps of the real entries from #34 upward print; the applied steps don't.
        manual = [int(n) for n, body in re.findall(r"^## #(\d+):(.*?)(?=^## |\Z)", REAL_CHANGELOG, re.M | re.S)
                  if int(n) >= 34 and "### Manual steps" in body]
        self.assertEqual(sorted({int(re.match(r"manual step #(\d+):", line).group(1))
                                 for line in self.step_lines(res)}), sorted(manual))
        self.assert_clean_on(new[:7])

    def test_applied_steps_second_run_is_no_op(self):
        new = self.applied_update()
        self.assertEqual(self.update().returncode, 0)
        self.proj.git("checkout", "-q", "main")
        self.proj.git("merge", "-q", "--ff-only", f"factory-update/{new[:7]}")
        self.proj.git("push", "-q", "origin", "main")
        settings, gitignore = self.head_bytes(".claude/settings.json"), self.head_bytes(".gitignore")
        newer = self.upstream({"factory/a.md": "a3\n"})
        res = self.update()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.applied_lines(res), [])
        self.assertEqual(self.head_bytes(".claude/settings.json"), settings)
        self.assertEqual(self.head_bytes(".gitignore"), gitignore)
        self.assertEqual(self.proj.git("diff", "--name-only", "HEAD~1").split(), ["factory/UPSTREAM", "factory/a.md"])
        self.assert_clean_on(newer[:7])
        self.proj.git("checkout", "-q", "main")
        self.proj.git("merge", "-q", "--ff-only", f"factory-update/{newer[:7]}")
        self.assertEqual(self.update().stdout, f"already up to date at {newer[:7]}\n")

    def test_applied_step_already_present(self):
        settings = SETTINGS.replace('"Bash(git:*)"', f'"{UPDATE_ALLOW}"')
        self.applied_update(settings, "/factory/health/\r\n/x/\n")
        res = self.update()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.applied_lines(res), [
            f"applied step #34: `{UPDATE_ALLOW}` already in permissions.allow in .claude/settings.json",
            APPLIED_LINES[1],
            f"applied step #63: `{HEALTH_IGNORE}` already in .gitignore"])
        self.assertEqual(self.proj.read(".claude/settings.json").count(UPDATE_ALLOW), 1)
        self.assertEqual(self.head_bytes(".gitignore"), b"/factory/health/\r\n/x/\n")
        self.assertNotIn(".gitignore", self.proj.git("diff", "--name-only", "HEAD~1").split())

    def test_applied_steps_keep_crlf(self):
        self.applied_update(gitignore="/factory/jobs/\n/x/", newline="\r\n")
        res = self.update()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.applied_lines(res), APPLIED_LINES)
        self.assertEqual(self.head_bytes(".gitignore"), b"/factory/jobs/\r\n/x/\r\n/factory/health/\r\n")
        settings = SETTINGS.replace('"Bash(git:*)"', f'"Bash(git:*)",\n      "{UPDATE_ALLOW}",\n'
                                    f'      "{HEALTH_ALLOW}"')
        self.assertEqual(self.head_bytes(".claude/settings.json"), settings.replace("\n", "\r\n").encode())

    def test_applied_steps_keep_lf_and_inline_array(self):
        self.applied_update('{"permissions": {"allow": ["Bash(git:*)"]}}', "/x/")
        res = self.update()
        self.assertEqual(res.returncode, 0, res.stderr)
        expected = {"permissions": {"allow": ["Bash(git:*)", UPDATE_ALLOW, HEALTH_ALLOW]}}
        self.assertEqual(self.head_bytes(".claude/settings.json"), json.dumps(expected).encode())
        self.assertEqual(self.head_bytes(".gitignore"), b"/x/\n/factory/health/\n")

    def test_applied_steps_create_missing_files(self):
        self.applied_update(None, None)
        res = self.update()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.applied_lines(res), APPLIED_LINES)
        self.assertEqual(json.loads(self.proj.read(".claude/settings.json")),
                         {"permissions": {"allow": [UPDATE_ALLOW, HEALTH_ALLOW]}})
        self.assertEqual(self.head_bytes(".gitignore"), b"/factory/health/\n")
        self.assertEqual(self.proj.git("ls-files", "-s", ".claude/settings.json")[:6], "100644")

    def test_applied_steps_create_missing_allow(self):
        for settings, expected in (('{"permissions": {"deny": ["Bash(rm:*)"]}, "model": "x"}',
                                    {"permissions": {"deny": ["Bash(rm:*)"], "allow": [UPDATE_ALLOW, HEALTH_ALLOW]},
                                     "model": "x"}),
                                   ('{"model": "x"}', {"model": "x", "permissions": {"allow": [UPDATE_ALLOW,
                                                                                               HEALTH_ALLOW]}}),
                                   ('{"permissions": {"allow": []}}', {"permissions": {"allow": [UPDATE_ALLOW,
                                                                                                 HEALTH_ALLOW]}})):
            with self.subTest(settings=settings):
                self.setUp()
                self.applied_update(settings)
                res = self.update()
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertEqual(self.applied_lines(res), APPLIED_LINES)
                self.assertEqual(json.loads(self.proj.read(".claude/settings.json")), expected)

    def test_malformed_applied_step_exits_2(self):
        self.changelog_update(CHANGELOG_BASE, CHANGELOG_NEW.replace("## #3:", BAD_STEP + "## #3:"))
        before = self.snapshot()
        res = self.update()
        self.assertEqual(res.returncode, 2, res.stderr)
        self.assertIn("#4", res.stderr)
        self.assertIn("- allow `Bash(x:*)` and more", res.stderr)
        self.assertEqual(self.snapshot(), before)
        res, calls = self.check()
        self.assertEqual(res.returncode, 2, res.stderr)
        self.assertIn("#4", res.stderr)
        self.assertEqual(self.creates(calls), [])

    def test_malformed_applied_steps(self):
        for line in ("- allow ``", "- allow ` x`", "- allow `x` ", "- gitignore `a\tb`", "- deny `x`", "  more",
                     "- allow `x`, `y`", "text"):
            with self.subTest(line=line):
                entries = factory_changelog.parse(f"## #5: Five\n\n### Applied steps\n\n- allow `ok`\n{line}\n")
                self.assertEqual(entries[0].applied, [("allow", "ok")])
                with self.assertRaisesRegex(factory_changelog.ChangelogError, "#5"):
                    factory_changelog.applied_steps(entries)

    def test_malformed_applied_step_in_old_entry_ignored(self):
        bad = CHANGELOG_BASE.replace("## #1:", BAD_STEP + "## #1:")
        new = self.changelog_update(bad, CHANGELOG_NEW.replace("## #2:", BAD_STEP + "## #2:"))
        res = self.update()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.applied_lines(res), [])
        self.assert_clean_on(new[:7])

    def test_invalid_settings_exits_2(self):
        for settings in ("{", "[]", '{"permissions": []}', '{"permissions": {"allow": {}}}'):
            with self.subTest(settings=settings):
                self.setUp()
                self.applied_update(settings)
                before = self.snapshot()
                res = self.update()
                self.assertEqual(res.returncode, 2, res.stderr)
                self.assertIn(".claude/settings.json", res.stderr)
                self.assertEqual(self.snapshot(), before)

    def test_manual_file_alongside_applied_steps(self):
        self.applied_update()
        new = self.upstream({"factory/config.json": '{"labels": {"queue": "factory"}}\n'})
        res = self.update()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("manual factory/config.json", res.stdout.splitlines())
        self.assertEqual(self.applied_lines(res), APPLIED_LINES)
        self.assertNotIn("factory/config.json", self.proj.git("diff", "--name-only", "HEAD~1").split())
        self.assert_clean_on(new[:7])

    def test_check_body_lists_applied_steps(self):
        self.applied_update()
        res, calls = self.check()
        self.assertEqual(res.returncode, 0, res.stderr)
        body = calls[-1]["stdin"]
        files, applied, steps = body.index("## Manual files"), body.index("## Applied steps"), \
            body.index("## Manual steps")
        self.assertLess(files, applied)
        self.assertLess(applied, steps)
        self.assertIn("## Applied steps\n\n`factory/bin/update` applies these steps from upstream's CHANGELOG.md in "
                      "its commit, adding only what is missing:\n\n"
                      f"- #34: allow `{UPDATE_ALLOW}` in `.claude/settings.json`\n"
                      f"- #62: allow `{HEALTH_ALLOW}` in `.claude/settings.json`\n"
                      f"- #63: gitignore `{HEALTH_IGNORE}`\n\n## Manual steps", body)

    def test_check_body_no_applied_steps(self):
        self.base_and_new({"factory/a.md": "a\n"}, {"factory/a.md": "a2\n"})
        res, calls = self.check()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("## Applied steps\n\nNone: the changelog lists no applied steps for these changes.\n\n"
                      "## Manual steps", calls[-1]["stdin"])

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
        """The project's origin, the local bare repo `install()` made."""
        return self.bare

    def origin_refs(self, bare):
        return subprocess.run(["git", "for-each-ref", "--format=%(refname) %(objectname)"], cwd=bare,
                              capture_output=True, text=True, check=True).stdout.splitlines()

    def test_pr_pushes_and_opens_pr(self):
        new = self.changelog_update(CHANGELOG_BASE, CHANGELOG_NEW)
        bare = self.origin()
        before = self.origin_refs(bare)
        res, calls = self.with_gh((), "--pr")
        self.assertEqual(res.returncode, 0, res.stderr)
        branch = f"factory-update/{new[:7]}"
        head = self.proj.git("rev-parse", "HEAD").strip()
        self.assertEqual(self.origin_refs(bare), [f"refs/heads/{branch} {head}", *before])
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
        base = self.upstream({"factory/d.md": LINES}, MANIFEST + "factory/d.md\n")
        self.install(base)
        self.proj.write("factory/d.md", LINES.replace("line 2", "project 2"))
        self.proj.commit()
        new = self.upstream({"factory/d.md": LINES.replace("line 2", "upstream 2")})
        bare = self.origin()
        before = self.origin_refs(bare)
        res, calls = self.with_gh((), "--pr")
        self.assertEqual(res.returncode, 1, res.stderr)
        self.assertIn("conflict factory/d.md", res.stdout.splitlines())
        self.assertEqual(len(self.origin_refs(bare)), len(before) + 1)
        self.assertEqual(calls[0]["args"][:2], ["pr", "create"])
        self.assertIn("## Conflicts\n", calls[0]["stdin"])
        self.assertIn("- `factory/d.md`", calls[0]["stdin"])
        self.assertIn("## Manual steps\n\nNone:", calls[0]["stdin"])
        self.assert_clean_on(new[:7])

    def test_pr_with_check_is_usage_error(self):
        self.base_and_new({"factory/a.md": "a\n"}, {"factory/a.md": "a2\n"})
        before = self.snapshot()
        res, calls = self.with_gh((), "--pr", "--check")
        self.assertEqual(res.returncode, 2)
        self.assertIn("not allowed with", res.stderr)
        self.assertEqual(calls, [])
        self.assertEqual(self.snapshot(), before)

    def test_pr_detached_head_refused(self):
        self.base_and_new({"factory/a.md": "a\n"}, {"factory/a.md": "a2\n"})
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
        before = self.origin_refs(bare)
        res, calls = self.with_gh(())
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.origin_refs(bare), before)
        self.assertEqual(calls, [])

    def push_and_drop(self, files):
        """Commit `files` in the project, push it to origin's main, then drop it locally: HEAD is behind origin."""
        for path, text in files.items():
            self.proj.write(path, text)
        self.proj.commit("on origin")
        self.proj.git("push", "-q", "origin", "main")
        self.proj.git("reset", "-q", "--hard", "HEAD~1")

    def creates(self, calls):
        return [c for c in calls if c["args"][:2] == ["issue", "create"]]

    def test_check_stale_local_base_reads_origin(self):
        base, new = self.base_and_new({"factory/a.md": "a\n"}, {"factory/a.md": "a2\n"})
        self.push_and_drop({"factory/UPSTREAM": new + "\n"})
        self.assertEqual(self.proj.read("factory/UPSTREAM"), base + "\n")
        res, calls = self.check()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout, f"already up to date at {new[:7]}\n")
        self.assertEqual(self.creates(calls), [])

    def test_check_ignores_working_tree_upstream(self):
        base, new = self.base_and_new({"factory/a.md": "a\n"}, {"factory/a.md": "a2\n"})
        self.proj.write("factory/UPSTREAM", new + "\n")
        self.proj.commit("local only")
        res, calls = self.check()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertNotIn("already up to date", res.stdout)
        self.assertEqual(len(self.creates(calls)), 1)
        self.assertIn(f"- Base: {base[:7]}\n", calls[-1]["stdin"])

    def test_check_no_upstream_on_origin(self):
        base = self.upstream({"factory/a.md": "a\n"}, MANIFEST + "factory/a.md\n")
        self.install(base, upstream_file=False)
        self.upstream({"factory/a.md": "a2\n"})
        self.proj.write("factory/UPSTREAM", base + "\n")
        res, calls = self.check()
        self.assertEqual(res.returncode, 2, res.stderr)
        self.assertIn("factory/UPSTREAM is missing or empty on origin/main; pass --base", res.stderr)
        self.assertEqual(calls, [])

    def test_check_update_off_skips(self):
        self.base_and_new({"factory/a.md": "a\n"}, {"factory/a.md": "a2\n"})
        self.proj.write("factory/update.off", "")
        res, calls = self.check()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(len(res.stdout.splitlines()), 1)
        self.assertIn("factory/update.off", res.stdout)
        self.assertEqual(calls, [])
        self.assertFalse((self.proj.path / ".git" / "FETCH_HEAD").exists())

    def test_check_force_overrides_update_off(self):
        self.base_and_new({"factory/a.md": "a\n"}, {"factory/a.md": "a2\n"})
        self.proj.write("factory/update.off", "")
        res, calls = self.with_gh((), "--check", "--force")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(len(self.creates(calls)), 1)
        self.assertIn("https://github.com/o/r/issues/99", res.stdout)

    def test_force_without_check_refused(self):
        self.base_and_new({"factory/a.md": "a\n"}, {"factory/a.md": "a2\n"})
        before = self.snapshot()
        res, calls = self.with_gh((), "--force")
        self.assertEqual(res.returncode, 2, res.stderr)
        self.assertEqual(res.stderr.splitlines(), ["update: --force only applies to --check"])
        self.assertEqual(calls, [])
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.proj.path / ".git" / "FETCH_HEAD").exists())

    def test_check_closed_issue_for_same_commit(self):
        base, new = self.base_and_new({"factory/a.md": "a\n"}, {"factory/a.md": "a2\n"})
        body = f"intro\n\n- Base: {base[:7]}\n- New: {new[:7]}\n"
        res, calls = self.check(closed_issues=[{"number": 5, "title": "Update the factory from software-factory",
                                                "body": body}])
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.splitlines(), [
            f"upstream {new[:7]} is newer than {base[:7]}; closed issue #5 was already filed for it"])
        self.assertEqual(self.creates(calls), [])
        closed = [c for c in calls if c["args"][:2] == ["issue", "list"] and "closed" in c["args"]]
        self.assertEqual(len(closed), 1)
        self.assertIn("number,title,body", closed[0]["args"])

    def test_check_closed_issue_for_other_commit_files(self):
        self.base_and_new({"factory/a.md": "a\n"}, {"factory/a.md": "a2\n"})
        res, calls = self.check(closed_issues=[{"number": 5, "title": "Update the factory from software-factory",
                                                "body": "- New: 0000000\n"}])
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(len(self.creates(calls)), 1)

    def test_behind_origin_refused(self):
        self.base_and_new({"factory/a.md": "a\n"}, {"factory/a.md": "a2\n"})
        self.push_and_drop({"README.md": "newer\n"})
        before = self.snapshot()
        res = self.update()
        self.assertEqual(res.returncode, 2, res.stderr)
        self.assertEqual(res.stderr.splitlines(), ["update: HEAD is missing commits from origin/main; pull it first"])
        self.assertFalse([b for b in self.branches() if b.startswith("factory-update/")])
        self.assertEqual(self.snapshot(), before)

    def test_ahead_of_origin_proceeds(self):
        _, new = self.base_and_new({"factory/a.md": "a\n"}, {"factory/a.md": "a2\n"})
        self.proj.write("README.md", "ahead\n")
        self.proj.commit("local")
        res = self.update()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("updated factory/a.md", res.stdout.splitlines())
        self.assert_clean_on(new[:7])

    def test_no_origin_refused(self):
        self.base_and_new({"factory/a.md": "a\n"}, {"factory/a.md": "a2\n"})
        self.proj.git("remote", "remove", "origin")
        before = self.branches()
        res = self.update()
        self.assertEqual(res.returncode, 2, res.stderr)
        self.assertIn("`git fetch -q --no-tags origin main` failed", res.stderr)
        self.assertEqual(self.branches(), before)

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

    def test_metrics_sh_not_listed(self):
        self.assertNotIn("factory/metrics.sh", self.paths)


class ChangelogTest(unittest.TestCase):
    def test_no_prnum_placeholder_heading(self):
        left = [line for line in REAL_CHANGELOG.splitlines() if line.startswith("## #PRNUM:")]
        self.assertEqual(left, [], "CHANGELOG.md still has #PRNUM headings: " + "; ".join(left))


if __name__ == "__main__":
    unittest.main()
