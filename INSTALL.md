# Install the software factory

You are a coding agent installing this factory into the user's project. Copy
what's generic, adapt what's repo-specific, verify it, and report. Work in the
project's root. Don't clone this repository.

The source is `https://github.com/marc-young/software-factory`. Read files from
`https://raw.githubusercontent.com/marc-young/software-factory/<sha>/<path>`,
at the one commit SHA you resolve in step 1.

## 0. Check the project

Stop and tell the user if any of these fail:

- It's a git repo with an `origin` on GitHub, and `gh auth status` shows a user
  who can push to it and manage its labels.
- Its default branch (`gh repo view --json defaultBranchRef`) exists on
  `origin`.
- `claude --version` is 2.1.257 or later.
- `python3 --version` is 3.10 or later. The scripts use only the standard
  library.
- None of the files step 1 writes already exist: the paths in the
  source's `factory/manifest.txt`, plus `factory/checks.sh` and
  `factory/UPSTREAM`. If one does, show the user the clash and ask before
  overwriting. For `.claude/settings.json`, merge the
  `permissions.allow` entries into the existing file instead.

## 1. Copy

`factory/manifest.txt` lists the shipped files, one path per line (skip blank
lines and lines starting with `#`). Copy them all from one commit, to the same
paths in the project, unchanged, plus `factory/checks.sh`, the project-owned
script that step 2 rewrites (the copy holds software-factory's own checks). Then record that commit in
`factory/UPSTREAM`. The loop stops, and writes no `factory/UPSTREAM`, on a
manifest path outside `.claude/` and `factory/` or with an unsafe component
(empty, `.`, `..`, a `:`, a backslash or an 8.3 short name like `CONFIG~1.JSO`):

```bash
SHA=$(git ls-remote https://github.com/marc-young/software-factory.git refs/heads/main | cut -f1)
SRC=https://raw.githubusercontent.com/marc-young/software-factory/$SHA
mkdir -p factory && curl -fsSL "$SRC/factory/manifest.txt" -o factory/manifest.txt
grep -v '^[[:space:]]*\(#\|$\)' factory/manifest.txt | (while read -r f; do
  case "$f" in .claude/*|factory/*) ;; *) echo "refusing manifest entry: $f" >&2; exit 1 ;; esac
  case "/$f/" in *:*|*\\*|*//*|*/./*|*/../*|*~[0-9]*) echo "refusing manifest entry: $f" >&2; exit 1 ;; esac
  mkdir -p "$(dirname "$f")" && curl -fsSL "$SRC/$f" -o "$f" || exit 1
done) && curl -fsSL "$SRC/factory/checks.sh" -o factory/checks.sh && echo "$SHA" > factory/UPSTREAM
chmod +x factory/checks.sh factory/bin/*
```

`factory/UPSTREAM` must hold the full 40-character SHA and a newline.

If the project already has `.claude/settings.json`, don't overwrite it: add
the entries of this one's `permissions.allow` list to its `permissions.allow`.

Don't copy `README.md`, `DESIGN.md`, `INSTALL.md`, `LICENSE`, `examples/` or
`tests/`. They describe the reference, not the user's project.

## 2. Adapt

Adapt the factory only through files the project owns. Never edit a shipped
file: an update overwrites them.

- **Shipped** (overwritten on update): the skill in `.claude/skills/factory/`,
  the agents in `.claude/agents/`, `factory/config.json`, `factory/bin/*`,
  `factory/dashboard.html` and `factory/manifest.txt`, the list of them.
- **Project-owned** (an update never touches them): `factory/checks.sh`,
  `factory/metrics.sh` (optional), `factory/rerun.sh` (optional), `factory/local/`,
  `factory/config.local.json` and `factory/UPSTREAM`.
  `factory/UPSTREAM` records the software-factory commit the shipped files came
  from. Never edit it by hand: `factory/bin/update` writes it.
- `.claude/settings.json` stays one file, because Claude Code reads only that
  file. The project adds its own allowlist entries there, so a human merges
  upstream's changes to it by hand (see `manual` below).

**Updating.** From a clean tree, run
`factory/bin/update [--ref REF] [--from URL] [--base SHA]`. It fetches `REF`
(default `main`) and makes a `factory-update/<short-sha>` branch to review and
merge: shipped files the project never changed are replaced, the rest are
three-way merged. Conflicts are committed with their markers; resolve them on
that branch before merging it. `--base <sha>` updates an install that predates
`factory/UPSTREAM`: pass the commit it was copied from. An `upstream_url` key in
`factory/config.local.json` overrides the default upstream, and `--from`
overrides both. `--pr` also pushes the branch to `origin` and opens a PR from it
to the branch you ran it on, through `gh`. The PR body lists the upstream
commits, the `manual` files, the applied steps, the manual steps and any
conflicts; a conflicted update still opens the PR, for you to resolve there.

Some changes need a step in the project that no file merge can make.
software-factory's `CHANGELOG.md` lists those. It stays upstream: `update`
reads it from the fetched commit, and acts on the entries that are new since
`factory/UPSTREAM`. Their applied steps (an entry in `permissions.allow` in
`.claude/settings.json`, or a line in `.gitignore`) it makes itself, in its
`Update factory to <short>` commit: it adds only what is missing, oldest entry
first, and leaves every other entry, key and line as it is. It prints one
`applied step #<PR>: added ...` line for each one it added and one
`applied step #<PR>: ... already in ...` line for each one the project already
had, before the `committed on branch` line. `factory/bin/gate` lets the update
branch make these `.claude/settings.json` additions (see "Automatic updates").
After the commit, `update` prints one `manual step #<PR>: <text>` line for each
manual step. Do each one by hand, in a direct PR to the base branch when it
touches a gate-protected file.

After those, for each `<!-- factory-rule: <id> -->` marker in
`factory/local/<agent>.md` of an agent whose `.claude/agents/<agent>.md`
upstream changed, `update` prints a `local rule <id> in
factory/local/<agent>.md: ...` line. It is only a reminder to check that the
rule still applies to the new shipped text; `update` never changes the file.

`factory/bin/gate` fails any branch that changes `.claude/settings.json` or
`factory/config.json`, so `update` never writes or deletes them. For each one
upstream changed, it prints `manual <path>` instead, and leaves the project's
copy alone. `factory/UPSTREAM` still moves to the new commit, so the next update
won't show that change again. Apply each `manual` file by hand:

1. Fetch upstream: `git fetch <upstream url> main`.
2. See upstream's change: `git diff <old UPSTREAM> <new> -- <path>`, where the
   old SHA is `factory/UPSTREAM` before the update and the new one after it.
3. Apply that change in a small PR straight to the base branch. For
   `.claude/settings.json`, merge the project's own allowlist entries with
   upstream's by hand.

**Automatic updates.** `factory/bin/update --check` only fetches upstream and
compares it with `factory/UPSTREAM` as committed on `origin/<base_branch>`, not
the working tree's copy, so a stale local checkout can't file an update that
already merged. It changes no files and makes no branch. When upstream is
newer, it files one "Update the factory from software-factory" issue labelled
`factory`, unless one is already open or a closed one was already filed for the
same upstream commit. The issue lists the new
upstream commits, any `manual` files, the changelog's applied steps under
`## Applied steps` and its manual steps under `## Manual steps`.
`/factory run` runs the check once at the start, so the
factory picks the issue up and builds it like any job: the builder runs
`factory/bin/update`, resolves the conflicts and opens a PR. The gate normally
fails a branch that changes `.claude/settings.json`, but it lets an update
branch append `permissions.allow` entries that upstream's own `CHANGELOG.md`
lists as applied steps. It works them out itself: it fetches `main` from
`upstream_url` (else `update`'s default), checks that the branch's new
`factory/UPSTREAM` is on it, and reads the changelog from the old and new
upstream commits, never from the branch. Any other change to the file still
fails the gate. When the update
has a `manual` file or a manual step, the approver escalates the PR to you with
the files to apply and the steps to do. An update with no conflict, no `manual`
file and no manual step is approved and merged with no human step, applied
steps or not. Create an
empty `factory/update.off` to turn automatic updates off; delete it to turn
them back on. Commit it to turn them off for everyone. `update --check` itself
honours it: it prints one line and exits without fetching anything.
`update --check --force` runs the check anyway. Plain `factory/bin/update` and
`--pr` ignore `update.off`, but refuse to start (exit 2) when `HEAD` is missing
commits from `origin/<base_branch>`: pull first.

**Writing a changelog entry.** This is for software-factory contributors. When
a change needs a step in projects, add an entry at the top of `CHANGELOG.md`,
below the preamble:

```markdown
## #<PR>: <title>

What changed, in a sentence or two.

### Applied steps

- allow `Bash(factory/bin/example:*)`
- gitignore `/factory/example/`

### Manual steps

- Move the project's example settings into `factory/config.local.json`, in a
  direct PR to the base branch.
```

Use `### Applied steps` when the step only adds an entry to `permissions.allow`
in `.claude/settings.json` or a line to `.gitignore`: `update` makes those
itself. Each bullet is exactly one line in one of two forms:

- ``- allow `<entry>` `` adds `<entry>` to `permissions.allow`.
- ``- gitignore `<line>` `` adds `<line>` as a line of `.gitignore`.

The value between the backticks must be non-empty, with no backtick, no leading
or trailing whitespace and no control character. Any other non-blank line in
the section, a continuation line included, is malformed: `update` exits 2 on it
(before it makes a branch or files an issue) while the entry is new since the
project's base. A step is applied only when the value is missing, so it is safe
to list a value a project may already have.

Use `### Manual steps` for everything else: removals, moves, settings outside
`permissions.allow`, anything a human must judge. Each bullet is one action and
says what to do and where. A bullet may go on over more lines indented by two
spaces. A step on a gate-protected file (`.claude/settings.json`,
`factory/config.json`) is done in a direct PR to the base branch. While the PR
doesn't exist yet, write the heading `## #PRNUM: <title>`, and replace `#PRNUM`
with the PR number once the PR is open: `update` only reads headings of the
form `## #<number>:`. In the factory `factory/bin/job` does this when the job
moves to the gate, right after it opens the PR, and a `## #PRNUM:` heading left
in fails the checks.

**`factory/checks.sh`.** Replace the copied script, which checks
software-factory itself, with the project's real checks: install dependencies if a fresh worktree needs them, then lint,
typecheck, tests and build, whichever the project has. Find them in
`AGENTS.md`, `CLAUDE.md`, `package.json` scripts, `Makefile`, `pyproject.toml`
and CI config. The script runs with a job's worktree as its working directory.
It must be non-interactive, must not rewrite files (no `--fix`, no
`--update-snapshots`), and must exit non-zero on any failure. Keep
`set -euo pipefail`.

- `FACTORY_CHECKS` is `fast` or `full`. The builder and its Stop hook run
  `checks.sh` with `fast`; the gate, the merge gate and the reruns always use
  `full`. The variable is unset outside the factory, so with `set -u` read it as
  `${FACTORY_CHECKS:-full}`.
- A project can set `gate_checks_mode` to `"auto"` in `config.local.json` so
  the gate and the merge gate leave the mode to `checks.sh`: the variable is
  then unset there, and the script decides with its own rule (for example,
  skipping an end-to-end suite when the branch changes no file it covers).
  Reruns stay `full` and the hook `fast`. The project owns the risk of that
  skip rule: if it misses a path, a branch can skip tests that would have
  failed, and the gate passes it.
- Supporting `fast` is optional: a script that ignores the variable runs
  everything, which is always correct. In fast mode, skip only the slowest
  checks (an end-to-end suite, for example), and keep lint, build and the bulk
  of the tests.

**`factory/rerun.sh`** (optional). Reruns failing tests before the gate fails a
round, so one flaky test doesn't cost a build round. Without the file, the gate
never reruns anything.

- The gate gives `factory/checks.sh` the path of an empty file in
  `FACTORY_FAILED_TESTS`. The variable is unset outside the gate, so with
  `set -u` read it as `${FACTORY_FAILED_TESTS:-}`. Save the path in a local
  variable and `unset FACTORY_FAILED_TESTS` before running project code, so
  the branch's tests can't write to it.
- `checks.sh` writes the names of its failing tests there, one per line, and
  still exits non-zero. It names tests only when every other step it runs
  (lint, build, the rest of the suite) ran and passed: the gate trusts a
  non-empty list to mean "only these tests failed".
- When `checks.sh` fails, no protected path changed and it named 1 to 20 tests,
  the gate runs `bash factory/rerun.sh <test>...` in the job's worktree, from
  the main checkout, with each name as its own argument. More than 20 names
  aren't rerun.
- `rerun.sh` gets its own empty `FACTORY_FAILED_TESTS` file. It writes the
  tests that still fail there and exits non-zero; exit 0 with nothing written
  means all passed. A failing exit that names none of its tests counts as all
  of them still failing.
- The gate tries at most 2 times, each time with only the tests still failing.
  When every test passes on a rerun, the gate passes: `checks.md` keeps
  `GATE: PASS` on line 1 and adds `FLAKY: ["<test>", ...]` (a JSON array) on
  line 3. Whenever it reran, or skipped for too many names, `checks.md` gets a
  `## Reruns` section with each test's first failure and outcome, and
  `checks.log` gets each rerun's output.
- The gate protects `factory/rerun.sh`, so add it in a direct PR to the base
  branch.

**`factory/metrics.sh`** (optional). Per-job metrics for the dashboard, for
example how often a tool the checks run caught something. Without the file, jobs
have no metrics. `factory/bin/job` runs it on every `job sync` (and inside every
transition) as `bash factory/metrics.sh <absolute job folder>`, from the main
checkout. It prints one JSON object on stdout:

```json
{"groups": [
  {"name": "Habit hooks",
   "metrics": {"caught": 7, "cleared": 7, "genuine": [5, 6], "runs": 3},
   "card": ["cleared", "genuine"],
   "breakdown": {"S3776": 3, "S138": 2}}
]}
```

- `metrics`: each value is a count, a non-negative integer, or a ratio
  `[num, den]` of non-negative integers with `0 <= num <= den`.
- `card` (optional): metric keys to show as chips on the job's card, in order.
- `breakdown` (optional): counts by category. The dashboard's totals strip
  shows the top 3 summed keys, and the job's drawer shows them all.
- Limits: at most 5 groups, 12 metrics a group and 20 breakdown entries. Group
  names (unique within the output), metric keys and breakdown keys are strings
  of 1 to 40 characters. No other keys, no floats, no booleans. The group name
  `Factory` is reserved for the factory's own group, which `factory/bin/job`
  adds after the script's groups.
- The script has 60 seconds. On a non-zero exit, a timeout, output that isn't
  JSON or output that breaks a rule, the job gets `metrics: null` and a
  one-line `metrics_error`. A failure never blocks a transition, and leaves
  the factory's own `Factory` group in place.
- Each sync replaces the job's metrics, so an old job gets them the next time
  it syncs.
- The files in the job folder were written by agents. Treat them as data:
  never run, source or `eval` anything read from them.

`examples/metrics/jscpd-metrics.sh` is an example: it runs jscpd on the job's
worktree and reports a `Duplication` group (duplicated lines over total lines,
clones, and clones by format). It caches its output in the job folder as
`metrics-jscpd.json`, so finished jobs keep their numbers after their worktree
is removed. It needs Node and jscpd on `PATH`: install jscpd with
`npm i -g jscpd`, not `npx`, because a first `npx` download can exceed the
60-second limit. To use it, copy it to `factory/metrics.sh` in a direct PR to
the base branch: the gate protects that path, so a job can't add it.

**`factory/config.local.json`.** The scripts read `factory/config.json` merged
with this file. Write only the keys the project changes; create the file only
if there is at least one:

- `base_branch`: the default branch, if it isn't `main`.
- `merge_method`: `merge`, `squash` or `rebase`, one the repo allows
  (`gh api repos/{owner}/{repo} --jq '{allow_merge_commit, allow_squash_merge, allow_rebase_merge}'`),
  if `merge` isn't allowed.
- `ports`: move `base` if the project already uses ports 5100–5199.
- `protected_paths`: extra paths no job should ever change.
- `concurrency`: only if the user asks.
- `merge_gate`: `"always"` re-runs the gate before every merge; the default,
  `"changed"`, re-runs it only when syncing with the base changed the branch.
- `gate_checks_mode`: the default, `"full"`, runs `checks.sh` at the gate and
  the merge gate with `FACTORY_CHECKS=full`; `"auto"` removes `FACTORY_CHECKS`
  there, so `checks.sh` picks its own mode. Any other value makes the gate exit
  2. With `"auto"`, a skip rule that misses a path lets a branch skip tests
  that would have failed; the project owns that risk.

```json
{
  "base_branch": "develop",
  "ports": { "base": 6100 }
}
```

The merge rule: objects merge key by key, and anything else, lists included,
replaces the shipped value whole. So `"ports": { "base": 6100 }` keeps the
shipped `step`, and a local `protected_paths` lists only the project's extra
paths. The gate always protects the factory's own files
(`.claude/settings.json`, `factory/checks.sh`, `factory/config.json`,
`factory/config.local.json`, `factory/local/*`, `factory/metrics.sh` and
`factory/rerun.sh`)
whatever the list says, and
fails a job that even adds one, because `factory/config.local.json` and
`factory/local/` change the factory just by existing. Only a human creates or
edits them, committed straight to the base branch.
Don't add the project's tests. Features legitimately change existing tests (a
new required field changes every fixture), and a protected test blocks the job
with no way through. The code reviewer catches weakened or special-cased tests
instead. They are fnmatch patterns, so `*` also matches `/`. Leave
`max_rounds`, `routing`, `surface_reviewers` and `prices_usd_per_mtok` out
unless the user asks.

**`factory/local/<agent>.md`.** The agents' checklists are general on purpose.
Each agent reads `factory/local/<agent>.md` if it exists, so write the
project's additions there instead of editing the agent. Write only the files
that have something to say:

- `reviewer-security.md`: this project's hot spots (its auth, its data access
  rules, its payment and webhook code, where user input meets queries or HTML).
- `reviewer-ui.md`: where the design tokens, theme and shared components live.
- `reviewer-ux.md`: the kinds of users the app has.
- `approver.md`: what a human must always see in this project, added to the
  ESCALATE list. It can only add to the list.
- `intake.md`: what the project is for, so intake can tell what belongs.
- `spec-writer.md`, `builder.md`, `reviewer-code.md`: project conventions for
  that agent's work that `AGENTS.md` doesn't already cover.

Later, `/factory diagnose` may find a failure whose cause is in the project
and write a `SCOPE: project` diagnosis. `factory/bin/health apply <diagnosis>`
appends its diagnosed rule to `factory/local/<agent>.md` or merges its keys
into `factory/config.local.json`, after showing the diff and asking, and
commits on the current branch. Run it on the base branch, or open a direct PR
from the branch you run it on. A diagnosis with no fenced block under
`## Local change` (a `checks.sh` fix, for example) is reported as a fix to make
by hand, as `factory/bin/health mode` decides: make the change its `## Fix`
describes yourself. Later, `factory/bin/health rules` shows whether
each applied rule met its diagnosis's prediction since its commit.

A `SCOPE: factory` diagnosis fixes files shipped from software-factory. In an
install, the `factory:proposed` issue that `health propose` files opens with a
note that the fix belongs upstream; don't build it in the project. To file it
upstream, run `factory/bin/health propose --upstream <diagnosis>` yourself: it
shows the issue it will file in software-factory's repo (the title and the
`## Root cause`, `## Fix` and `## Prediction` sections only) and asks before it
files.

**`AGENTS.md`** (or `CLAUDE.md`, whichever the project uses; create `AGENTS.md`
if neither exists). Every agent reads it. Make sure it says:

- how to set up a fresh checkout (install dependencies, env files to copy);
- how to start the dev server on a given port, if the project has one;
- the validation commands, matching `factory/checks.sh`.

Then add a short section:

```markdown
## Software factory

`/factory run` builds every open GitHub issue labeled `factory` through
intake → spec → build → gate → review → approve, one PR per issue. State is in
`factory/jobs/` (gitignored); `factory/bin/job` is its only writer. Checks:
`factory/checks.sh`. Dashboard: `cd factory && python3 -m http.server`, then
open http://localhost:8000/dashboard.html.

Each job works in its own git worktree, a full checkout of the repo at
`.worktrees/<job-id>` (gitignored). A tool run from the repo root that doesn't
read `.gitignore` sees those copies too; exclude `.worktrees/` in its config.
```

**`.gitignore`.** Append these six lines:

```gitignore
/factory/jobs/
/.worktrees/
/factory/limits.json
/factory/resume.off
/factory/health/
/factory/logs/
```

`factory/jobs/` is runtime state (job metadata, specs, reviews, check logs)
local to the machine running the factory. Each job's worktree is a full
checkout in `.worktrees/<job-id>`. `factory/limits.json` is the latest limit
usage that `factory/bin/statusline` saves for the dashboard and
`factory/bin/resume-at`. `factory/resume.off` is the off switch for the
automatic restart (step 4). `factory/health/` holds the diagnoses that
`/factory diagnose` writes, which quote transcripts and tool output.
`factory/logs/` holds the logs and the lock of the unattended runner,
`factory/bin/unattended` (step 4). None of them belongs in the repo.
Everything you copied in step 1 does: the skill in `.claude/skills/factory/`,
the agents in `.claude/agents/`, `.claude/settings.json` and the rest of
`factory/` are part of the project and get committed, so ignore only these six
paths, never `.claude/` or `factory/`.

Then run `git check-ignore --no-index factory/bin/job`. If it prints nothing, you're done:
add nothing more. If it prints the path, an existing rule in the project (for
example `bin/` or Visual Studio's `[Bb]in/`) hides the factory scripts. Add
these two lines below the six factory lines:

```gitignore
# keep the factory scripts: an earlier rule ignores bin/
!/factory/bin/
```

This negation is the one exception to "only these six paths": it un-ignores
`factory/bin/` rather than ignoring anything. Run the check again; it must
print nothing.

**Labels.** Create them on GitHub:

```bash
gh label create factory --color 5319E7 --description "Build this with the software factory"
gh label create factory:needs-info --color FBCA04 --description "The factory asked the author a question"
gh label create factory:needs-human --color D93F0B --description "The factory needs a human decision on the PR"
```

## 3. Verify

1. In the project root, on the current branch, `bash factory/checks.sh` exits 0.
   If it fails there, the factory can never pass a job: fix the
   script (not the project) or tell the user what's broken.
2. `factory/bin/job queue` runs without an error.
3. Each file in `.claude/agents/` has only these frontmatter keys: `name`,
   `description`, `tools`, `model`, and `hooks` on the builder. Claude Code
   ignores unknown keys without a warning, so a typo silently changes behaviour.
4. `python3 -m json.tool factory/config.json` succeeds, and so does
   `python3 -m json.tool factory/config.local.json` if that file exists.
5. No file in `.claude/agents/` differs from the source: project additions
   belong in `factory/local/`.
6. `git check-ignore factory/jobs/x .worktrees/x factory/limits.json factory/resume.off factory/health/x factory/logs/x`
   prints all six paths, `git check-ignore --no-index factory/bin/job` prints nothing, and
   `git status --porcelain --untracked-files=all` lists every file in
   `factory/manifest.txt`, plus `factory/checks.sh` and `factory/UPSTREAM`, as
   committable.
7. `factory/UPSTREAM` holds a 40-character hex SHA (`grep -Ex '[0-9a-f]{40}' factory/UPSTREAM`).

## 4. Hand over

Stay on the branch the user is on: don't create or check out another branch.
Commit the install there with a one-line message and show the user the diff.
Ask before pushing: the factory branches every job from `origin/<base_branch>`,
so the install must be on that branch there before the first run.

Then tell the user, in a few lines:

- Label one or two small issues `factory`, then run `/factory run` in Claude
  Code from the project root.
- Every job ends as a PR. The approver merges what it approves; the rest wait
  labeled `factory:needs-human`. Approve one by merging it on GitHub, or tell
  the factory what to change with `/factory <anything>`.
- To start carefully, set `concurrency` to 1 in `factory/config.local.json` and read
  every PR until they trust it.
- The status line shows their 5-hour and weekly limit usage on the dashboard,
  and it makes the automatic restart below wake at the right time. Without it
  the restart falls back to 5 hours after the last step. Tell them how to set it
  up; don't edit their Claude Code settings yourself. They
  add this to `~/.claude/settings.json` or the project's
  `.claude/settings.local.json`, with the project's absolute path (on Windows
  the command is `python` instead of `python3`):

  ```json
  "statusLine": {"type": "command", "command": "python3 /absolute/path/to/project/factory/bin/statusline", "refreshInterval": 60}
  ```

  This replaces any status line they already have. `"refreshInterval": 60`
  re-runs it every minute, which keeps `factory/limits.json` fresh while the
  orchestrator waits on subagents. The figures are only as fresh as their last
  open Claude Code session. Each session reports the figures from its own last
  request, so an idle session sends old ones; the script keeps the newest
  figure for each window, and an idle session can't overwrite a newer one.
- What the automatic restart does, from the section below.

### Automatic restart after a limit

When a run stops at a usage limit, the factory carries on by itself after the
limit resets, in the same Claude Code session.

- **How it works.** While jobs are queued or running, the orchestrator keeps
  one one-shot scheduled task (`CronCreate`, not recurring) that runs
  `/factory run`. It books it 3 minutes after the reset it has to wait for:
  the weekly reset when that window is at 95% or more, otherwise the 5-hour
  reset, otherwise 5 hours from now. `factory/bin/resume-at` reads
  `factory/limits.json` and prints that time. The orchestrator refreshes the
  booking at each step and cancels it when the queue is empty.
- **Same session.** The task fires in the orchestrator's own session, with the
  same permissions, so there is never a second orchestrator and no cap on how
  long it waits for agents. When it fires while jobs are still running, it
  starts only what isn't already running.
- **Only while the session is open.** The booking lives in that session.
  After you close the terminal or the session, the booking is gone: run
  `/factory run` yourself after the reset, or let a scheduled unattended run
  start it (see "Running unattended on a schedule" below).
- **Stopped agents.** An agent that a limit stopped is run again from its
  job's current step, not counted as a failure.
- **Permissions.** A resumed run happens while nobody is watching, so a
  permission prompt would stall it. `.claude/settings.json` allows the commands
  the factory needs without asking: `git`, `gh issue`, `gh pr` and
  `gh label`, `factory/bin/job`, `gate`, `route`, `resume-at`, `update` and `health`,
  `factory/checks.sh`, `cat`, `head` and `ls`, and the file and agent tools.
  Other `gh` commands, such as `gh api`, `gh secret` and `gh repo delete`, are
  not on it. It never
  skips permissions. A command outside the list still prompts and waits for
  you. If the project's jobs need a dev server or `agent-browser`, add those
  commands to the allowlist yourself.
- **The allowlist applies to every session.** `.claude/settings.json` is a
  project settings file, so every Claude Code session in this repo, including
  the ones you start yourself, runs these commands and tools without asking.
  The allowlist is not a sandbox: an allowed command such as `git`, or code
  written to a file that `factory/checks.sh` runs, can still do anything you
  can.
- **Turn it off.** Create an empty `factory/resume.off`. The orchestrator
  then books nothing and cancels any booking it holds. Delete the file to turn
  the restart back on.

### Running unattended on a schedule

`factory/bin/unattended` runs the factory once with no session open. It takes
a lock, fast-forwards the base branch with
`git pull --ff-only origin <base_branch>`, and runs `claude -p "/factory run"`
from the project root. A print-mode session waits for the agents it starts, so
the run drains the queue as an interactive one does, then exits. The script
exits with the run's exit code. It needs the main checkout on `base_branch`; it
never switches branches.

- **Schedule it to recur, for example hourly.** A `CronCreate` booking made in
  a `claude -p` run doesn't survive the run's exit, so the in-session restart
  after a limit never fires. The next scheduled start restarts the factory once
  the limit has reset. A start while a run is still going exits at once (see
  the lock below), so an hourly schedule doesn't stack runs.
- **Run it as you.** The task must run as the user whose `claude` login, `gh`
  auth and git credentials the factory uses, with `claude`, `gh` and `git` on
  its `PATH`. Schedulers start tasks with a short `PATH`; set it as the
  examples do.
- **No one answers prompts.** An unattended run can't answer a permission
  prompt, so a command outside the allowlist in `.claude/settings.json` is
  refused, not asked about. The script passes no permission-skipping flag.
  Add the commands the project's jobs need to the allowlist yourself.
- **One unattended run per checkout.** The script holds
  `factory/logs/unattended.lock`, which records its PID and start time, for the
  whole run. A second start while that process is alive prints the PID and
  start time and exits 1. A lock left by a process that is gone, for example
  after a reboot, is stale: the next start replaces it and says so. If the PID
  in a stale lock now belongs to an unrelated process, the lock looks alive;
  delete the file. The lock doesn't cover a `/factory run` you start yourself:
  check `factory/logs/unattended.lock` first, and don't start one while an
  unattended run is going, or two orchestrators would work on the same jobs.
- **Logs.** Each start that takes the lock writes
  `factory/logs/unattended-<YYYYMMDD-HHMMSS>.log` (local time): the lock, the
  pull, the command, the run's full output and its exit code. A start refused
  by the lock writes no log. Nothing deletes old logs.
- **Turn it off.** `factory/resume.off` also stops scheduled starts: the
  script logs that the off switch is set and exits 0 without a run. Remove the
  scheduled task to stop it for good.

Each example starts the script hourly. Replace the path with the project's
absolute path.

Windows Task Scheduler, from a Command Prompt as the user who runs the
factory (by default the task runs only while that user is logged on):

```bat
schtasks /Create /TN "software-factory" /SC HOURLY /TR "python C:\absolute\path\to\project\factory\bin\unattended"
```

cron (`crontab -e`), with a `PATH` that has `claude`, `gh`, `git` and
`python3` on it:

```cron
PATH=/usr/local/bin:/usr/bin:/bin:/home/you/.local/bin
0 * * * * python3 /absolute/path/to/project/factory/bin/unattended
```

launchd on macOS: save this as
`~/Library/LaunchAgents/com.software-factory.unattended.plist`, then run
`launchctl load ~/Library/LaunchAgents/com.software-factory.unattended.plist`:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.software-factory.unattended</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/python3</string>
    <string>/absolute/path/to/project/factory/bin/unattended</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key>
    <string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/Users/you/.local/bin</string>
  </dict>
  <key>StartInterval</key>
  <integer>3600</integer>
</dict>
</plist>
```
