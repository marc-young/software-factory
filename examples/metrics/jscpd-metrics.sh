#!/usr/bin/env bash
# An example factory/metrics.sh: code duplication in a job's worktree, by jscpd.
#
# Usage: bash factory/metrics.sh <absolute job folder>
#
# Prints one "Duplication" group: duplicated lines over total lines, clones,
# and clones by format. Each run caches its output in
# <job folder>/metrics-jscpd.json, and once the worktree is gone the script
# prints that cache instead, so finished jobs keep their numbers.
#
# Needs node and jscpd on PATH: npm i -g jscpd. Not npx: a first npx download
# can exceed the 60 seconds factory/bin/job gives this script.
#
# The job folder holds files agents wrote. The script reads job.json as data
# only, and writes nothing inside the worktree.
set -euo pipefail

PY=$(command -v python3 || command -v python)
job=$1
cache="$job/metrics-jscpd.json"

worktree=$("$PY" -c '
import json, os, sys
w = json.load(open(sys.argv[1], encoding="utf-8")).get("worktree")
if not isinstance(w, str) or not w:
    sys.exit("jscpd-metrics.sh: job.json has no worktree path")
if w.startswith("-"):
    sys.exit("jscpd-metrics.sh: job.json worktree starts with -: " + repr(w))
# jscpd finds no files under a path with backslashes, so use the C:/... form on Windows.
sys.stdout.write(w.replace(os.sep, "/"))
' "$job/job.json")

if [ ! -d "$worktree" ]; then
  if [ -f "$cache" ]; then
    cat "$cache"
  else
    printf '{"groups": []}\n'
  fi
  exit 0
fi

for tool in jscpd node; do
  if ! command -v "$tool" > /dev/null; then
    echo "jscpd-metrics.sh: $tool is not on PATH; install Node, then jscpd with: npm i -g jscpd" >&2
    exit 1
  fi
done

tmp=$(mktemp -d)
part=
trap 'rm -rf "$tmp"; if [ -n "$part" ]; then rm -f "$part"; fi' EXIT

if ! jscpd --reporters json --output "$tmp" --silent "$worktree" > /dev/null 2>&1; then
  echo "jscpd-metrics.sh: jscpd failed on the worktree" >&2
  exit 1
fi

out=$("$PY" -c '
import json, os, sys
path = os.path.join(sys.argv[1], "jscpd-report.json")
lines = duplicated = clones = 0
breakdown = {}
if os.path.exists(path):
    stats = json.load(open(path, encoding="utf-8"))["statistics"]
    total = stats["total"]
    lines, duplicated, clones = int(total["lines"]), int(total["duplicatedLines"]), int(total["clones"])
    counts = [(name, int(f["total"]["clones"])) for name, f in stats.get("formats", {}).items()]
    counts = [(n, c) for n, c in counts if c > 0 and 1 <= len(n) <= 40]
    breakdown = dict(sorted(counts, key=lambda nc: -nc[1])[:20])
group = {"name": "Duplication",
         "metrics": {"duplicated lines": [min(duplicated, lines), lines], "clones": clones},
         "card": ["duplicated lines"],
         "breakdown": breakdown}
sys.stdout.write(json.dumps({"groups": [group]}))
' "$tmp")

part=$(mktemp "$cache.XXXXXX")
printf '%s\n' "$out" > "$part"
mv "$part" "$cache"
part=
printf '%s\n' "$out"
