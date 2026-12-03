# Software Factory for Claude Code

A software factory that works through your GitHub issues. Label an issue
`factory`, run `/factory run`, and agents decide whether it's worth building,
write a spec, build it, test it with your own checks, review it, and open a
pull request that closes the issue. The approver merges what it's sure of and
hands you the rest.

Since 21 November 2026 the factory has built most of its own features. By
2 December 2026, 62 of the 72 pull requests merged into this repository came
from factory jobs.

## Credits

This project is built on the **software factory v2 by
[ZazenCodes](https://github.com/zazencodes)**, from
[`zazencodes-season-3/src/software-factory-claude-code-v2`](https://github.com/zazencodes/zazencodes-season-3/tree/main/src/software-factory-claude-code-v2),
released under GPLv3. The base design and functionality are theirs: the
intake → spec → build → gate → review → approve pipeline, the eight original
agents, the `/factory` orchestrator skill, the first versions of the `job`,
`gate` and `route` scripts, the dashboard and the example jobs. The first 16
commits in this repository's history (21 October to 3 November 2026) are that
work.

Everything from 21 November 2026 onwards is my work. It is described in
[What I added](#what-i-added).

## What I added

The base was about 900 lines of Python in three scripts, with no tests. It
ran on macOS and Linux and had to be reinstalled by hand to pick up a change.
I turned it into a factory that builds, measures, diagnoses and updates
itself:

| | Base (3 Nov 2026) | 2 Dec 2026 |
|---|---|---|
| Commits | 16 | 278 |
| Merged pull requests | none | 72, of which the factory built 62 |
| Python in `factory/bin/` | ~900 lines, 3 scripts | ~4,100 lines, 8 scripts and 2 modules |
| Unit tests | none | 371, run by the gate on every job |
| Agents | 8 | 9 (adds the diagnostician) |
| Platforms | macOS, Linux | macOS, Linux, Windows (Git Bash) |

The main additions, by area:

- **The factory builds itself.** I ported the scripts to Windows (UTF-8 mode,
  `msvcrt` locks, scripts started through `sys.executable`, LF line endings)
  and set the factory up to build features in this repository, with a real
  `factory/checks.sh` and a `unittest` suite. From then on most changes were
  filed as issues and built, reviewed and merged by the factory.
- **Deterministic orchestration.** `factory/bin/job next` makes every
  deterministic move of a job (route, advance, gate, merge, sync) and prints
  the orchestrator's next action: `SPAWN`, `RESUME`, `WAIT`, `DONE` or
  `STOP`. Rules that were prose in the skill, such as the last-round rule,
  waiting for every reviewer and resuming an agent that returned without its
  file, are now unit-tested code. The script, not an agent, pushes the branch
  and opens the draft PR.
- **A stronger gate.** Failing tests are rerun to tell flaky tests from real
  failures. Fast and full check modes keep the builder's own check fast
  while the gate runs everything. A no-op merge gate is skipped. The gate
  always protects the factory's own files (with case-insensitive path
  matching and symlink protection), so a branch can't change how it is judged.
- **Escalation rules.** The approver sends to a human any change to how the
  factory judges or measures itself, and any change to paid APIs, build
  settings or decision records.
- **Self-measurement.** `job sync` reads Claude Code's subagent transcripts
  and keeps one row per agent run in `agent-runs.json`: model, tool calls,
  tool errors, permission denials, resumes, how it ended and whether it wrote
  its required file. The dashboard has a "Factory" metrics group, project
  metrics from an optional `factory/metrics.sh`, a weekly Trends view and a
  usage-limits panel.
- **Self-diagnosis.** `factory/bin/health` flags agent failures that repeat
  across jobs. The new `diagnostician` agent finds the root cause of a flagged
  pattern and proposes one fix with a prediction that a script can check.
  For a fix to a project's local rules, `health rules` later checks whether
  it met its prediction. Proposals
  are labelled `factory:proposed` and never `factory`, so only a human can put
  them in the queue.
- **Reviewer evals.** `evals/reviewers/` holds real misses, planted bugs and
  clean controls. `/factory eval reviewers` runs the real reviewer agents on
  them unchanged, and `evals/bin/grade` scores catches, misses, false alarms
  and cost against a saved baseline, without calling a model.
- **Install, tailoring and self-update.** Projects tailor the factory in
  `factory/local/<agent>.md` and `factory/config.local.json`, which updates
  never touch. `factory/bin/update` merges a new upstream version from a
  manifest at a pinned SHA. It applies the data-only steps listed in the
  upstream `CHANGELOG.md` and leaves gate-protected files to a human.
  `/factory run` checks for updates and files an issue that the factory builds
  like any other job. The approver merges a clean update without a human.
- **Unattended runs.** A status line script records 5-hour and weekly usage.
  When a run hits a limit, it books its own restart for just after the reset.
  `factory/bin/unattended` runs one locked, headless `/factory run` for an OS
  scheduler.

The [feature history](https://claude.ai/artifact/Esvjv7EacpH74rt5wjRzek) shows
every feature on a timeline, sorted by area, with the pull request that added
it and whether the factory built it.
[`CHANGELOG.md`](CHANGELOG.md) has an entry for each of these changes, and
[`DESIGN.md`](DESIGN.md) gives the reasons behind them.

## Install

Open Claude Code in your project and paste:

```text
Install this software factory in this project from the reference repository:

https://github.com/marc-young/software-factory
```

Your agent reads [`INSTALL.md`](INSTALL.md), copies the skill, agents, scripts
and dashboard, fills `factory/checks.sh` with your project's real test, lint,
typecheck and build commands, writes your project's additions for the agents to
`factory/local/` and your config changes to `factory/config.local.json`, creates
the GitHub labels, and checks that `checks.sh` passes on `main`.

You need Claude Code 2.1.257 or later, Python 3.10 or later as `python3`, and
an authenticated [`gh`](https://cli.github.com/) that can push to the repo.

## The loop

```
issues labeled `factory`
        │
        ▼
intake (opus) ─── NEEDS-INFO → asks the author on the issue, waits for a reply
        │         REJECT     → says why on the issue, removes the label
        ▼ ACCEPT, maybe rescoped; rates risk + surfaces
route (script)    picks reviewers and models from config.json + config.local.json
        ▼
spec-writer (opus) → spec.md
        ▼
builder (opus) → commits; job advance pushes, opens a draft PR "Closes #n"
        ▼            ▲
gate (script) ─FAIL──┤  factory/checks.sh; no reviewer runs on a failing build
        ▼ PASS       │
reviewers ─CHANGES───┘  code (haiku | sonnet), + ux & ui on UI changes, + security
        ▼ all PASS
approver (opus) ── APPROVE  → sync with main, gate again if that changed it, gh pr merge
                └─ ESCALATE → PR ready for you, issue labeled factory:needs-human
```

One Claude Code session orchestrates every job, `concurrency` at a time
(default 1). Each job gets its own git worktree and branch. All state lives in
`factory/jobs/`, so if the session dies, `/factory run` picks every job back up.

## Commands

```
/factory run          drain the queue: every open `factory` issue, `concurrency` at a time; also resumes
/factory run <n>      one issue now
/factory <anything>   talk to the factory: ask about jobs, give feedback, file a feature
/factory eval reviewers [<reviewer>]  run the reviewers on the cases in evals/reviewers/ and grade them
/factory diagnose     diagnose the agent failures health flags; file each fix as a factory:proposed issue
```

A proposal from `/factory diagnose` is labelled `factory:proposed` only: add
`factory` to it yourself if you want it built.

You approve by merging the PR on GitHub. To change an escalated PR, tell the
factory what you want with `/factory`. To drop a job that waits on you or on
its author, tell the factory to reject it.

## What's in here

```
.claude/
  skills/factory/SKILL.md     the orchestrator: queue, concurrency, carries out what job next prints
  agents/
    intake.md                 opus     worth building? at what scope? risk + surfaces
    spec-writer.md            opus     spec.md
    builder.md                opus     code, commits, build.md
    reviewer-code.md          routed   correctness, simplicity, tests
    reviewer-security.md      opus     only when intake flags `security`
    reviewer-ux.md            sonnet   only when intake flags `ui`
    reviewer-ui.md            haiku    only when intake flags `ui`
    approver.md               opus     APPROVE or ESCALATE
    diagnostician.md          opus     one health pattern → diagnosis and proposed issue
  settings.json               the permission allowlist the factory runs under
factory/
  config.json                 concurrency, rounds, labels, routing, protected paths, prices
  config.local.json           your changes to config.json (only the keys you change)
  local/                      your project's additions for each agent (<agent>.md)
  checks.sh                   your repo's checks (the installer fills it in; here, the factory's own)
  bin/job                     the only writer of job.json; refuses illegal moves; job next picks the next action; merges; saves reviews (job review)
  bin/gate                    runs checks.sh in a job's worktree, reruns failing tests → round-N/checks.md
  bin/route                   risk + surfaces → the job's reviewers and models
  bin/statusline              Claude Code status line; saves limit usage → limits.json
  bin/resume-at               limits.json → when to resume after a limit (cron time)
  bin/unattended              one scheduled, headless /factory run under a lock; logs → logs/
  bin/update                  merges a new software-factory version on a branch; --check files an update issue; --pr opens a PR
  bin/health                  agent-runs.json across jobs → agent failures that repeat; propose files a fix; mode says whether apply can make a local fix or a human must; rules checks each local rule against its prediction
  bin/factory_config.py       loads config.json merged with config.local.json
  bin/factory_changelog.py    parses CHANGELOG.md's applied and manual steps (update and gate)
  dashboard.html              the board
  manifest.txt                the shipped files
evals/                        reviewer eval cases and their scripts (not shipped)
examples/jobs/                finished jobs from a real run
examples/metrics/             example factory/metrics.sh scripts
tests/                        unit tests for the scripts (not shipped)
AGENTS.md                     how to work on this repo (commands, evals, dev server)
CHANGELOG.md                  every change a project needs to know about, with its applied and manual steps
INSTALL.md                    instructions for the installing agent
DESIGN.md                     how it works and why
```

Run every check the gate runs with `bash factory/checks.sh`, or only the unit
tests with `python3 -m unittest discover -s tests -t .`.

## Dashboard

```bash
cd factory && python3 -m http.server
```

Open <http://localhost:8000/dashboard.html>. Each job is a card with its issue
and PR, a row of gate and review chips per round, its risk, cost and
time. Click a card to read every file the job wrote; each one opens with a
short summary of what happened in that step. The header shows the GitHub
repo, read from the jobs' issue URLs. To see the example jobs, copy
`examples/jobs/` to `factory/jobs/` first.

Above the board, a limits panel shows your 5-hour and weekly usage, when each
resets, and whether you're blocked. It reads `factory/limits.json`, which
`factory/bin/statusline` writes when you set it as Claude Code's `statusLine`
(see the hand-over step in [`INSTALL.md`](INSTALL.md)). The figures are as
fresh as your last active Claude Code session. With several sessions open, the
newest figures win, so an idle session can't overwrite them with old ones.

A project's optional `factory/metrics.sh` adds metric chips to cards, a totals
strip under the limits panel and a Metrics section in the drawer (see
[`INSTALL.md`](INSTALL.md)). The factory adds its own "Factory" group from its
agents' transcripts: no-result, recovered, abnormal ends, changes asked,
verdict mismatch, denials, tool errors, looked at nothing, gate fails, flaky
passes and escapes. The header's Trends link (`#trends`) shows the metric
groups of merged and rejected jobs by week, with cost per week. Under them,
"Mitigations" lists the merged fixes of `health propose` issues, with the
pattern each one fixes.

Cost is the API-equivalent price of each job's agents, read from Claude Code's
transcripts. On a subscription plan it shows where the spend goes, not what
you're billed.

## The example jobs

They come from a test run on a small private calculator repo, with
`concurrency: 2` and every agent on Haiku to keep it cheap.

- **001-add-a-subtract-function**: low risk, no UI, so only the code reviewer
  ran. Approved and merged through its PR.
- **002-show-a-history-of**: a UI change, so the UX and UI reviewers ran too.
  Merged.
- **003-add-multiply-divide-power**: intake cut an oversized "scientific
  calculator" issue down to three functions. The gate failed round 1 because
  the builder edited a protected test file, and the job went to a human after
  three rounds.
- **005-add-a-crypto-miner**: rejected at intake.
- **006-make-reviewer-code-save**: a merged fix from a `health propose` issue,
  so it shows up under Mitigations in the Trends view.

## Cost and safety

- It opens and merges real PRs and runs on your Claude plan. Start with
  `concurrency: 1` and read every PR until you trust it.
- Only issues labeled `factory` run, and only people with triage or write
  access can add labels. Issue text reaches the agents as quoted data, never
  as their instructions.
- The factory pushes only `factory/*` branches, merges only through
  `gh pr merge`, and never deploys.
- It updates itself: `/factory run` checks software-factory once at the start
  and files an update issue when there is a newer version, which the factory
  builds like any job. Files the gate always protects (`.claude/settings.json`,
  `factory/config.json`) come out as `manual` and go to a human, who applies
  them in a direct PR. The applied steps that upstream's `CHANGELOG.md` lists
  for the new changes (a `permissions.allow` entry, a `.gitignore` line) the
  update makes itself, and the gate checks them against upstream; only the
  manual steps go to a human. `CHANGELOG.md` stays upstream: the update reads
  it from the fetched commit. Create `factory/update.off` to turn
  automatic updates off: `factory/bin/update --check` itself skips while it
  exists, and `--check --force` runs it anyway. The check reads the base from
  `origin/<base_branch>`, so a stale local checkout can't file a duplicate
  issue, and plain `update` refuses to start until `HEAD` has every commit of
  `origin/<base_branch>`.

## License

[GPLv3](LICENSE), the license of the ZazenCodes original this is built on. You
can use, modify and share this code, and any version you distribute must also
be released under GPLv3.
