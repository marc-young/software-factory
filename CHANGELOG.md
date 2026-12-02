# Changelog

The changes to software-factory that a project needs to know about, newest
first. Each entry is headed `## #<PR number>: <title>`. When an update must add
an entry to `permissions.allow` in `.claude/settings.json` or a line to
`.gitignore`, the entry lists it under `### Applied steps`. When a project must
do something else by hand after updating, the entry lists it under
`### Manual steps`. This file is not shipped: `factory/bin/update` reads it from
the upstream commits it fetches; for every entry that is new since the
project's `factory/UPSTREAM`, it applies the applied steps in its commit and
prints the manual steps. See "Writing a changelog entry" in INSTALL.md.

## #PRNUM: List the queue's open issues from the REST issues endpoint

`job queue` now lists the open `factory` issues from
`gh api repos/{owner}/{repo}/issues`, paginated and without pull requests,
because `gh issue list` returned stale results: it missed open issues and
listed closed ones. The existing `Bash(factory/bin/job:*)` permission already
covers it.

## #128: Add job next, which picks the orchestrator's next action

The orchestrator now follows `factory/bin/job next <id> [<name> [--limit]]`. It
makes every deterministic move of a job (route, advance, gate, merge, sync) and
prints what to do next: `SPAWN`, `RESUME`, `WAIT`, `DONE` or `STOP`. The
last-round rule, the missing-file rule and waiting for every reviewer moved
from `SKILL.md` into the script. `job.json` gets a `next` object that records
the running agents, the resumes used and why the current round began. The
existing `Bash(factory/bin/job:*)` permission already allows it.

## #127: Publish the branch in advance build→gate

`factory/bin/job advance <id> gate` from `build` now publishes the branch: it
checks that the worktree is on the job branch with a clean tree, pushes the
branch, opens the draft PR `Closes #<issue>` if the branch has none, and
replaces `#PRNUM` in the `## #PRNUM:` changelog headings the branch adds. The
builder only commits; it no longer pushes, opens the PR or numbers changelog
headings.

## #124: Let a project's checks.sh choose its mode at the gate

A new optional key in `factory/config.local.json`, `gate_checks_mode`, sets how
the gate and the merge gate run `factory/checks.sh`. The default, `"full"`,
keeps today's behaviour: `FACTORY_CHECKS=full`. With `"auto"`, the gate removes
`FACTORY_CHECKS`, so the project's `checks.sh` picks its own mode. Reruns still
get `full` and the builder's hook `fast`. Any other value makes the gate exit 2.

## #119: Escalate paid-API, build-settings and decision-record changes

The approver now escalates a change to prompts sent to a paid API or to how
often such an API is called, a change to build settings (toolchain or version
pins, compiler, analyzer or warning settings, linter rules), and an edit to an
existing decision record. A clean factory update is exempt from these triggers.

## #118: Catch fixes that game the measure in code review

The code reviewer now checks that a change which makes a method, its parameter
list, its nesting or its branch count smaller removed the cause, not just the
number. It asks for changes on helpers that mean nothing on their own,
conditions merged only to cut branches, parameter types named after the method,
behaviour changes or weakened tests in the name of a cleanup, and new
suppressions or loosened linter config. It also judges any reason `build.md`
gives for leaving a finding unfixed.

## #117: Let the builder run a fast mode of checks.sh

`factory/checks.sh` now gets `FACTORY_CHECKS`: `fast` when the builder and its
Stop hook run it, and `full` when the gate, the merge gate and the reruns run
it. In fast mode a script may skip its slowest checks; the gate still runs the
full suite. Supporting it is optional: a `checks.sh` that ignores the variable
runs everything, as before.

## #115: Never make a check pass by silencing it

The builder no longer makes a check pass by adding an inline suppression or by
loosening a linter, analyzer, type checker or formatter config. It fixes the
cause, or writes a BLOCKED build.md naming the check and the finding, so the
job goes to a human.

## #110: Apply changelog steps in update and let the gate accept them

A changelog entry can now list `### Applied steps`: ``- allow `<entry>` `` adds
an entry to `permissions.allow` in `.claude/settings.json`, and
``- gitignore `<line>` `` adds a line to `.gitignore`. `factory/bin/update`
applies them in its `Update factory to <short>` commit, adding only what is
missing, and prints an `applied step #<PR>:` line for each. The update issue
and PR bodies get an `## Applied steps` section. `factory/bin/gate` lets an
update branch add exactly those `permissions.allow` entries: it works them out
from upstream's own CHANGELOG.md after checking the branch's new
`factory/UPSTREAM` against upstream's `main`. The approver still counts such an
update as clean. The steps of #34, #62 and #63 are now applied steps.

### Manual steps

- Check by hand that `permissions.allow` in `.claude/settings.json` has
  `Bash(factory/bin/update:*)` and `Bash(factory/bin/health:*)`, and that
  `.gitignore` has `/factory/health/`, and add any that is missing in a direct
  PR to the base branch: the `update` that runs this update predates applied
  steps, so it skips those of #34, #62 and #63.

## #109: Check update issues for overlap with project mechanisms

On an update issue, the spec-writer now compares the features in upstream's
new `CHANGELOG.md` entries with the project's own files and lists any
duplicate under `## Overlaps` in the spec. The approver counts an update as
clean only when that section holds only its `None:` line, and otherwise
escalates so a human picks one mechanism.

## #108: Run the factory unattended on a schedule

New `factory/bin/unattended` runs one headless `claude -p "/factory run"` for
an OS scheduler to start: it takes a lock so only one unattended run goes at a
time, fast-forwards the base branch, and logs the run to `factory/logs/`.

### Manual steps

- Add `/factory/logs/` to `.gitignore`.
- Optional: schedule the script, as "Running unattended on a schedule" in
  INSTALL.md shows.

## #107: Rerun failing tests in the gate before failing a round

The gate now gives `factory/checks.sh` a file in `FACTORY_FAILED_TESTS` for the
names of its failing tests. With the optional, project-owned
`factory/rerun.sh`, it reruns those tests up to 2 times and passes the round
when they all pass, marking `checks.md` with a `FLAKY:` header; the Factory
metrics group counts `flaky passes`. Without `rerun.sh`, nothing changes.

## #106: Make update --check read the base from origin and honour update.off

`factory/bin/update --check` now reads `factory/UPSTREAM` from
`origin/<base_branch>`, skips a commit a closed update issue was already filed
for, and skips itself while `factory/update.off` exists (`--force` overrides
it). Plain `update` and `--pr` refuse to start when `HEAD` is behind
`origin/<base_branch>`.

## #105: Keep the newest limit figures when several sessions are open

`factory/bin/statusline` now merges each session's figures into
`factory/limits.json` instead of overwriting it, keeping the newest figure for
each window, so an idle session's old figures no longer replace current ones
on the dashboard and in `resume-at`.

## #104: Make health skip runs from before a merged fix

Plain `factory/bin/health` (and `--json`) now counts a pattern that has a
merged fix, a job whose `issue.md` holds its `factory-pattern:` marker, only
from the runs after that fix job ended, so fixed patterns stop being flagged;
`health --all` gives the raw counts.

## #97: Approve clean factory updates without a human

The approver now approves a clean update (no conflict, no builder commit, no
`manual` file, no manual step), even though the update changes how the factory
judges itself, so it merges with no human step.

## #91: Start reviewer servers with run_in_background, not `&`

reviewer-ui and reviewer-ux now start every server with the Bash tool's
`run_in_background: true` and check the port in a separate Bash call, instead
of backgrounding the server with `&`.

## #89: Check for the optional local file with Glob in every agent

Every agent now checks for its optional `factory/local/<agent>.md` with the
Glob tool and reads it only when Glob finds it, rather than probing for it in
Bash. A missing file no longer shows up as a Bash tool error in
`factory/bin/health`.

## #83: Check local rules against their predictions with health rules

The new `factory/bin/health rules` checks each `factory-rule` marker in
`factory/local/` against its diagnosis: it compares the prediction with the
pattern's rate since the commit that added the rule and prints a `RULE` line
with `ok`, `missed` or `too-few-runs`. `/factory run` prints it when a marker
exists. A diagnosis's `## Prediction` must now start with one line,
`` `<who> <kind>`: <failures>/<runs> (<rate>) now, target <rate>, over <n> runs ``.
Diagnoses written before this have no such line and print `no-prediction`.

## #82: File SCOPE: factory diagnoses upstream from installed projects

In an install, `factory/bin/health propose` still files a `SCOPE: factory`
diagnosis locally, but the issue body opens with a note that the fix belongs
in software-factory, and the printed line says so. The new
`factory/bin/health propose --upstream <diagnosis>`, run only by a human, files
the diagnosis's title and its `## Root cause`, `## Fix` and `## Prediction`
sections in the upstream repo (`upstream_url`, else `factory/bin/update`'s
default) after showing them and asking. The orchestrator never runs it.

## #79: Report local rules whose agent changed in factory/bin/update

After the commit, `factory/bin/update` prints a `local rule <id> in
factory/local/<agent>.md: ...` line for each `factory-rule` marker in the local
file of an agent upstream changed, as a reminder to check the rule still applies.

## #74: Let diagnoses propose project-owned local rules, applied by `health apply`

A diagnosis now has a `SCOPE: project | factory` header line; one without it
reads as `factory` and files as before. A `SCOPE: project` diagnosis ends with
`## Local change` instead of `## Issue`: fenced blocks, each naming its target,
`factory/local/<agent>.md` (marked text to append) or
`factory/config.local.json` (a JSON object to merge). `health propose` refuses
it, and `/factory diagnose` reports it for you to apply with
`factory/bin/health apply <diagnosis>`, which shows the diff, asks, and commits
on the current branch. The orchestrator never runs `apply`.

## #63: Diagnose flagged health patterns and propose fixes

`/factory diagnose` spawns a new `diagnostician` agent for each pattern that
`factory/bin/health` flags. It writes a diagnosis to `factory/health/diagnoses/`,
and `factory/bin/health propose` files its fix as an issue labelled
`factory:proposed`, never `factory`: add `factory` yourself to build one.
`health.max_open_proposals` (default 2) caps the open proposals.

Diagnoses quote transcripts and tool output, so `factory/health/` stays out of
git.

### Applied steps

- gitignore `/factory/health/`

## #62: Allow factory/bin/health in the unattended-run allowlist

`/factory run` now runs `factory/bin/health` at the end of every run (#61), so
the script must run without a permission prompt.

### Applied steps

- allow `Bash(factory/bin/health:*)`

## #34: Allow factory/bin/update in the unattended-run allowlist

`/factory run` calls `factory/bin/update --check` at the start, so the script
must run without a permission prompt.

### Applied steps

- allow `Bash(factory/bin/update:*)`

## #32: Move project tailoring out of shipped files

Shipped agents and `factory/config.json` are now overwritten on update.
Project-specific additions live in project-owned files that an update never
touches.

### Manual steps

- Move the project's edits of shipped `.claude/agents/<agent>.md` files into
  `factory/local/<agent>.md`, and restore the shipped agent files, in a direct
  PR to the base branch.
- Move project-specific values in `factory/config.json` into
  `factory/config.local.json`, and restore the shipped `factory/config.json`, in
  a direct PR to the base branch.

## #19: Resume after a usage limit

The factory restarts a run by itself after a usage limit resets.
`factory/bin/resume-at` replaces `factory/bin/resume`, and the status line
saves the limits it needs.

### Manual steps

- Point the status line at `factory/bin/statusline` with
  `"refreshInterval": 60`, in `~/.claude/settings.json` or the project's
  `.claude/settings.local.json`, with the project's absolute path (`python`
  instead of `python3` on Windows):
  `"statusLine": {"type": "command", "command": "python3 /absolute/path/to/project/factory/bin/statusline", "refreshInterval": 60}`
- Add `Bash(factory/bin/resume-at:*)` to `permissions.allow` in
  `.claude/settings.json`, in a direct PR to the base branch (it came in #22).
- In `.gitignore`, drop `/factory/resume.json` and `/factory/resume.log`, and
  add `__pycache__/`.
- Delete the old `factory/bin/resume`.
