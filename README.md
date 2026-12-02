# Software Factory for Claude Code (v2)

A software factory that works through your GitHub issues. Label an issue
`factory`, run `/factory run`, and agents decide whether it's worth building,
write a spec, build it, test it with your own checks, review it, and open a
pull request that closes the issue. The approver merges what it's sure of and
hands you the rest.

## Install

Open Claude Code in your project and paste:

```text
Install this software factory in this project from the reference repository:

https://github.com/zazencodes/zazencodes-season-3/tree/main/src/software-factory-claude-code-v2
```

Your agent reads [`INSTALL.md`](INSTALL.md), copies the skill, agents, scripts
and dashboard, fills `factory/checks.sh` with your project's real test, lint,
typecheck and build commands, writes your project's additions for the agents to
`factory/local/` and your config changes to `factory/config.local.json`, creates
the GitHub labels, and checks that `checks.sh` passes on `main`.

You need Claude Code 2.1.257 or later, `python3`, and an authenticated
[`gh`](https://cli.github.com/) that can push to the repo.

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
(default 3). Each job gets its own git worktree and branch. All state lives in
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

## The guide

This folder is the companion to **A Developer's Guide to Software Factories**,
a short PDF on how factories like this one work and how to run yours. I'll send
you a copy when you [sign up to my newsletter](https://zazencodes.com/newsletter?utm_source=github&utm_medium=referral&utm_campaign=software-factory-claude-code-v2).

<p align="center">
  <a href="https://zazencodes.com/newsletter?utm_source=github&utm_medium=referral&utm_campaign=software-factory-claude-code-v2">
    <img
      src="docs/assets/software-factories-guide-promo.png"
      alt="Software Factories — a developer's guide to issue-driven pipelines for coding agents"
      width="100%"
    >
  </a>
  <br>
  <a href="https://zazencodes.com/newsletter?utm_source=github&utm_medium=referral&utm_campaign=software-factory-claude-code-v2">Get the free PDF</a>
</p>

## What's in here

```
.claude/
  skills/factory/SKILL.md     the orchestrator: queue, concurrency, the pipeline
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
factory/
  config.json                 concurrency, rounds, labels, routing, protected paths, prices
  config.local.json           your changes to config.json (only the keys you change)
  local/                      your project's additions for each agent (<agent>.md)
  checks.sh                   your repo's checks (the installer fills it in)
  bin/job                     the only writer of job.json; refuses illegal moves; merges; saves reviews (job review)
  bin/gate                    runs checks.sh in a job's worktree → round-N/checks.md
  bin/route                   risk + surfaces → the job's reviewers and models
  bin/statusline              Claude Code status line; saves limit usage → limits.json
  bin/resume-at               limits.json → when to resume after a limit (cron time)
  bin/unattended              one scheduled, headless /factory run under a lock; logs → logs/
  bin/update                  merges a new software-factory version on a branch; --check files an update issue; --pr opens a PR
  bin/health                  agent-runs.json across jobs → agent failures that repeat, counting a pattern with a merged fix only after the fix (--all counts everything); proposals lists, propose files a fix, propose --upstream files it upstream, mode says whether apply can apply a local fix or a human makes it by hand, rules checks each local rule against its prediction
  bin/factory_config.py       loads config.json merged with config.local.json
  dashboard.html              the board
  manifest.txt                the shipped files
evals/                        reviewer eval cases and their scripts (not shipped)
examples/jobs/                finished jobs from a real run
examples/metrics/             example factory/metrics.sh scripts
AGENTS.md                     how to work on this repo (dev server, fixtures)
INSTALL.md                    instructions for the installing agent
DESIGN.md                     how it works and why
```

[`DESIGN.md`](DESIGN.md) explains each decision and lists what changed from
[v1](../software-factory-claude-code).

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
verdict mismatch, denials, tool errors, looked at nothing, gate fails and
escapes. The header's Trends link (`#trends`) shows the metric groups of
merged and rejected jobs by week, with cost per week. Under them,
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

## More from ZazenCodes

- **Agentic Coding Fundamentals**, the full course:
  <https://zazencodes.com/courses/agentic-coding-fundamentals>
- **Newsletter**, one email a week: <https://zazencodes.com/newsletter>
- **YouTube**: <https://youtube.com/@ZazenCodes>

## License

[GPLv3](LICENSE). You can use, modify and share this code, and any version you
distribute must also be released under GPLv3.

Want to use this in closed-source or commercial software? Get in touch for a commercial license.

<p align="center">
  <a href="https://zazencodes.com/?utm_source=github&utm_medium=referral&utm_campaign=software-factory-claude-code-v2">
    <img
      src="docs/assets/zazencodes-banner.png"
      alt="ZazenCodes — Engineering for the Agentic Era"
      width="100%"
    >
  </a>
  <br>
  Created by <a href="https://zazencodes.com/">ZazenCodes</a>
</p>
