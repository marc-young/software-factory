"""Tests for the step 1 copy snippet in INSTALL.md, run with stub `git` and `curl` shell functions."""

import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.factory_tree import REPO

BASH = shutil.which("bash")
SHA = "0123456789abcdef0123456789abcdef01234567"
STUBS = r"""
git() { printf '%s\trefs/heads/main\n' "$STUB_SHA"; }
curl() {
  local out= url=
  while [ $# -gt 0 ]; do
    case "$1" in -o) out=$2; shift ;; -*) ;; *) url=$1 ;; esac
    shift
  done
  case "$url" in */factory/manifest.txt) printf '%s\n' "$STUB_MANIFEST" > "$out" ;; *) echo placeholder > "$out" ;; esac
}
"""


def snippet():
    text = (REPO / "INSTALL.md").read_text(encoding="utf-8")
    section = text.split("\n## 1. Copy\n", 1)[1].split("\n## ", 1)[0]
    return re.search(r"```bash\n(.*?)```", section, re.S).group(1)


@unittest.skipIf(BASH is None, "bash not found")
class InstallSnippetTest(unittest.TestCase):
    def run_snippet(self, manifest):
        """Run the snippet in a fresh <tmp>/project. Returns (result, project dir)."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        project = Path(tmp.name) / "project"
        project.mkdir()
        script = f"STUB_SHA={SHA}\nSTUB_MANIFEST='{manifest}'\n{STUBS}\n{snippet()}"
        res = subprocess.run([BASH, "-s"], input=script, cwd=project, capture_output=True, text=True,
                             encoding="utf-8")
        return res, project

    def files(self, root):
        return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())

    def test_copies_manifest_paths_with_spaces(self):
        res, project = self.run_snippet("factory/bin/update\nfactory/a b.md\n.claude/agents/x.md")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.files(project), [".claude/agents/x.md", "factory/UPSTREAM", "factory/a b.md",
                                               "factory/bin/update", "factory/checks.sh", "factory/manifest.txt"])
        self.assertEqual((project / "factory" / "UPSTREAM").read_text(encoding="utf-8"), SHA + "\n")

    def test_stops_on_unsafe_paths(self):
        for bad in ("../evil.md", "README.md", "/abs.md", "factory/CONFIG~1.JSO"):
            with self.subTest(path=bad):
                res, project = self.run_snippet(f"factory/bin/update\n{bad}\nfactory/after.md")
                self.assertNotEqual(res.returncode, 0)
                self.assertIn(f"refusing manifest entry: {bad}", res.stderr)
                self.assertEqual(self.files(project.parent), ["project/factory/bin/update",
                                                              "project/factory/manifest.txt"])


if __name__ == "__main__":
    unittest.main()
