#!/usr/bin/env bash
# The repo's checks. Exit 0 only when the branch is fit to review.
#
# The gate runs this script from the main checkout with the job's worktree as
# the working directory. Keep it fast, deterministic and non-interactive: no
# watch modes, no prompts, nothing that rewrites files.
#
# This repo is the factory itself, so the checks cover its scripts, config,
# skill and agent definitions.
set -euo pipefail

PY=$(command -v python3 || command -v python)

echo "== factory/bin scripts compile"
# compile() in memory: py_compile would write __pycache__ into the worktree.
"$PY" - <<'EOF'
import pathlib, sys
bad = 0
for f in sorted(pathlib.Path("factory/bin").iterdir()):
    if f.is_file():
        try:
            compile(f.read_text(encoding="utf-8"), str(f), "exec")
        except SyntaxError as e:
            print(f"{f}: {e}", file=sys.stderr)
            bad += 1
sys.exit(bad)
EOF

echo "== factory/config.json is valid JSON"
"$PY" -m json.tool factory/config.json > /dev/null

echo "== shell scripts parse"
bash -n factory/checks.sh

echo "== skill and agent frontmatter"
# Claude Code ignores unknown frontmatter keys without a warning, so a typo
# silently changes behaviour. Allow only the keys each file type uses.
"$PY" - <<'EOF'
import pathlib, re, sys
AGENT_KEYS = {"name", "description", "tools", "model", "hooks"}
SKILL_KEYS = {"name", "description"}
files = [(p, AGENT_KEYS) for p in sorted(pathlib.Path(".claude/agents").glob("*.md"))]
files += [(p, SKILL_KEYS) for p in sorted(pathlib.Path(".claude/skills").glob("*/SKILL.md"))]
bad = 0
for path, allowed in files:
    text = path.read_text(encoding="utf-8")
    m = re.match(r"---\r?\n(.*?)\r?\n---\r?\n", text, re.S)
    if not m:
        print(f"{path}: no frontmatter", file=sys.stderr); bad += 1; continue
    keys = set(re.findall(r"^([A-Za-z_-]+):", m.group(1), re.M))
    for k in sorted(keys - allowed):
        print(f"{path}: unknown key '{k}'", file=sys.stderr); bad += 1
    for k in sorted({"name", "description"} - keys):
        print(f"{path}: missing key '{k}'", file=sys.stderr); bad += 1
    if "name" in keys and path.parent.name != "agents":
        name = re.search(r"^name:\s*(\S+)", m.group(1), re.M).group(1)
        if name != path.parent.name:
            print(f"{path}: name '{name}' != folder '{path.parent.name}'", file=sys.stderr); bad += 1
    elif "name" in keys:
        name = re.search(r"^name:\s*(\S+)", m.group(1), re.M).group(1)
        if name != path.stem:
            print(f"{path}: name '{name}' != file name '{path.stem}'", file=sys.stderr); bad += 1
sys.exit(bad)
EOF

echo "== tests"
# Any unittest files under tests/ (test_*.py). Bytecode off: nothing written to the worktree.
# FACTORY_CHECKS is unset for the gate and the merge gate, "full" for reruns and "fast" for the
# builder and its Stop hook. Anything but "fast" runs the whole suite.
mode="${FACTORY_CHECKS:-full}"
if [ ! -d tests ]; then
  echo "no tests/ folder, skipped"
elif [ "$mode" = fast ]; then
  # Fast mode: only the test modules for the files this branch changes, so the run stays well
  # under the 180 s cap on a subagent's foreground Bash call. The gate runs everything.
  base=$(git merge-base HEAD origin/main 2>/dev/null || git rev-parse HEAD)
  mods=$( { git diff --name-only "$base"; git ls-files --others --exclude-standard; } | sort -u |
    while read -r f; do
      case "$f" in
        tests/test_*.py) echo "tests.$(basename "$f" .py)" ;;
        tests/*.py) echo ALL ;;                       # a shared helper such as factory_tree.py
        factory/bin/factory_config.py) echo tests.test_config ;;
        factory/bin/job) echo tests.test_job; echo tests.test_next ;;
        factory/bin/*) n=$(basename "$f"); n=${n%.py}; n=${n//-/_}
                       if [ -f "tests/test_$n.py" ]; then echo "tests.test_$n"; fi ;;
      esac
    done | sort -u)
  if printf '%s\n' "$mods" | grep -qx ALL; then
    PYTHONDONTWRITEBYTECODE=1 "$PY" -m unittest discover -s tests -t .
  elif [ -n "$mods" ]; then
    # shellcheck disable=SC2086
    PYTHONDONTWRITEBYTECODE=1 "$PY" -m unittest $mods
  else
    echo "fast mode: no test module covers the changed files, skipped (the gate runs the full suite)"
  fi
else
  PYTHONDONTWRITEBYTECODE=1 "$PY" -m unittest discover -s tests -t .
fi

echo "All checks passed."
