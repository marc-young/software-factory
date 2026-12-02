# Design

How the v2 factory works, and why it's built this way. The source is small
enough to read in one sitting: one skill, eight agents, six scripts and a
config file.

## The idea

A software factory turns a queue of requests into merged code with a fixed
pipeline. Scripts handle the deterministic stages, such as running the tests,
moving state and merging. Agents do the judgment in between: whether a request
is worth building, what exactly to build, the code itself, and whether it's
good. Each stage leaves a file behind, so you can see what happened and why.
Every step's file opens with a `## Summary` of three to five bullets, so a human can
skim a job on the dashboard and read the detail only where it matters.

## Pieces

| Piece | File | Job |
|---|---|---|
| Queue | GitHub issues labeled `factory` | What to build. Anyone can file an issue; only people with triage or write access can label it. |
| Orchestrator | `.claude/skills/factory/SKILL.md` | The session that runs `/factory`. Starts jobs and spawns what `job next` prints. Writes nothing itself. |
| Agents | `.claude/agents/*.md` | One file per role. Each reads files, writes exactly one file, and replies with one line. Reviewers save their one file through `factory/bin/job review`. |
| State | `factory/jobs/<job-id>/` | `job.json` plus every agent's file. Gitignored, local to the machine running the factory. |
| Spine | `factory/bin/job`, `gate`, `route` | Deterministic. `job` is the only writer of `job.json` and refuses illegal moves. `job next` makes a job's moves and prints the orchestrator's next action. |
| Status line | `factory/bin/statusline` | Saves the 5-hour and weekly limit usage to `limits.json`, for the dashboard and `resume-at`. |
| Resume time | `factory/bin/resume-at` | Reads `limits.json` and prints when to resume. The orchestrator books a one-shot `/factory run` in its own session at that time. |
| Unattended runner | `factory/bin/unattended` | Started by the OS scheduler, if you set one up. Takes the lock `factory/logs/unattended.lock`, fast-forwards the base branch and runs one `claude -p "/factory run"`, logging to `factory/logs/`. A start while a live run holds the lock exits at once. |
| Update | `factory/bin/update` | Merges a new software-factory version into the project on a `factory-update/<short-sha>` branch, using the files in `factory/manifest.txt` and the base commit in `factory/UPSTREAM`. Gate-protected files it prints as `manual` and leaves alone. For the new entries in upstream's `CHANGELOG.md`, which stays upstream and is read from the fetched commit, it applies the `### Applied steps` (`permissions.allow` entries, `.gitignore` lines) in its commit, adding only what is missing, and prints the manual steps. `--check` reads the base from `origin/<base_branch>` and files an update issue when upstream is newer and no open or matching closed one exists; it skips itself while `factory/update.off` exists, unless `--force`. Plain runs and `--pr` refuse to start when `HEAD` is behind `origin/<base_branch>`; `--pr` pushes the branch and opens a PR for it. |
| Health | `factory/bin/health` | Adds up agent failures from each job's `agent-runs.json` and files across the last jobs, and flags the agent/model/failure-kind rows that repeat across jobs. A pattern with a merged fix (a merged job whose `issue.md` holds the pattern's `factory-pattern:` marker) counts only the runs after the fix job's `ended`; `--all` counts everything. The orchestrator prints it at the end of `/factory run`. Plain `health` is read-only; `propose` files a diagnosis's issue (in an install, with a note that the fix belongs upstream), `propose --upstream`, run only by a human, files a trimmed copy in software-factory, and `apply`, run only by a human, commits a diagnosis's local fix. |
| Reviewer evals | `evals/` | Test cases from past reviewer misses, planted bugs and clean controls, plus `prepare` and `grade`, for measuring the reviewers. Run with `/factory eval reviewers`. Only in software-factory; not shipped. |
| Checks | `factory/checks.sh` | The repo's test, lint, typecheck and build commands. The only repo-specific script. |
| Exit | the PR | Every job ends as a PR that closes its issue. Merging it is the approval. |

## Pipeline

```
intake (opus)      → ACCEPT (scope possibly changed) | NEEDS-INFO | REJECT, posted as an issue comment
route (script)     → reviewers + models from risk/surfaces via config.json merged with config.local.json
worktree           → factory/<job-id> from origin/main
spec-writer (opus) → spec.md
builder            → commits; job advance … gate pushes + opens draft PR "Closes #<n>"
gate (script)      → checks.sh; FAIL → builder gets the log, no reviewers spawned
reviewers (routed) → parallel, WAIT FOR ALL; CHANGES → builder → gate → reviewers (max rounds)
approver (opus)    → APPROVE: sync origin/main, gate if that changed it, gh pr merge
                     ESCALATE: PR ready, decision as PR comment, label factory:needs-human
```

`stage` in `job.json` is one of `intake`, `needs-info`, `spec`, `build`,
`gate`, `review`, `approve`, `merging`, `needs-human`, `merged`, `rejected`.
The legal moves are in `TRANSITIONS` at the top of `factory/bin/job`.

## Decisions

**Issues are the queue; you trigger the run.** `/factory run` drains every open
`factory` issue. Nothing runs in GitHub Actions: the factory runs on your
machine, on your Claude plan, when you start it. There are two exceptions. The
first is the restart after a limit reset: while jobs are unfinished, the
orchestrator keeps one one-shot `/factory run` booked in its own session for
just after the next reset, and it fires only while that session is open. The
second is optional: you can have your OS scheduler start
`factory/bin/unattended`, for example hourly, which runs one headless
`/factory run`. A booking made in that headless run dies with it, so the next
scheduled start is what restarts it after a limit. An issue can't start a
Claude Code session by itself, and keeping it local means your worktrees, dev
servers and dashboard are right there.

**One orchestrator for every job.** The session running `/factory run` starts up
to `concurrency` jobs and spawns every agent as a background subagent. There
are no per-job orchestrators to coordinate. Its context stays small because
agents reply with one line and the scripts print one line; the detail lives in
files the next agent reads. Claude Code allows 20 concurrent subagents per
session by default, which covers three jobs with four reviewers each.

**`job next` decides, the orchestrator spawns.** Every choice that depends only
on files and exit codes is in `factory/bin/job next`: which stage comes next,
the last-round rule, the missing-file rule's one resume, waiting for every
reviewer, the prompts, names and ports. A script can be unit-tested, and its
choices cost the orchestrator no context. The orchestrator runs `job next`
when it starts a job and each time an agent returns, and carries out the
`SPAWN`, `RESUME`, `WAIT`, `DONE` or `STOP` it prints. Spawning and
`SendMessage` stay in the session, because only its subagents write the
transcripts `agent_runs` reads. `job.json`'s `next` object records the agents
running, the ones this session can address, the resumes used and why the
current round began.

**One decision at the door.** Intake decides whether the issue is worth
building, rewrites the scope when the issue is too big or vague, and asks the
author when only they can answer. Its decision goes on the issue as a comment;
the issue body stays as written. Questions go to the author before a spec
exists, so the spec writer never stalls on one.

**Risk routes the work, a script does the routing.** Intake rates risk (`low`,
`medium`, `high`) and surfaces (`ui`, `security`). `factory/bin/route` looks
them up in `config.json` merged with `config.local.json`:

| | code review | ux | ui | security |
|---|---|---|---|---|
| low | Haiku | | | |
| medium | Sonnet | | | |
| high | Sonnet | | | |
| + `ui` surface | | Sonnet | Haiku | |
| + `security` surface | | | | Opus |

The builder always runs on Opus.

A low-risk change with no UI runs one Haiku reviewer. Routing is visible in
one file and changes without touching a prompt.

**Scripts decide whether it works.** The gate runs `checks.sh` before any
reviewer is spawned, and again after syncing with `main` before the merge,
unless the sync changed nothing and the round's gate already passed that
commit (`merge_gate: "always"` re-runs it anyway).
A failing build goes straight back to the builder with the log. The gate runs
the main checkout's copy of `checks.sh`, so a branch can't edit the checks it
is judged by. It fails any branch that modifies or deletes a file under
`protected_paths` (`config.json` merged with `config.local.json`), or adds,
modifies or deletes one of the factory's own files, which the gate always
protects: its checks, its metrics script, its config and `factory/local/`.
One allowance: a branch that moves `factory/UPSTREAM` may append to
`permissions.allow` in `.claude/settings.json` the entries that upstream's own
`CHANGELOG.md` lists as applied steps for the new upstream commits, and nothing
else (see "The factory files and builds its own update" below).
Tests aren't protected, since features have to update them; the code reviewer
fails any test that was weakened, skipped or special-cased to pass. The
builder also has a `SubagentStop` hook that runs the checks before it finishes,
as a nudge; the gate is still what decides. The builder and its hook run
`checks.sh` with `FACTORY_CHECKS=fast`, which may skip the project's slowest
checks, and the gate, the merge gate and the reruns always run it with
`FACTORY_CHECKS=full`. Otherwise a slow suite runs twice a round, once for the
builder and once for the gate, and the builder's long run can trip the agent's
no-progress watchdog. A project can set `gate_checks_mode: "auto"` in
`config.local.json`: the gate and the merge gate then run `checks.sh` with
`FACTORY_CHECKS` unset, so the project's own rule picks the mode (skipping a
slow suite when the branch can't affect it, for example). Reruns stay `full`
and the hook `fast`. `checks.sh` stays a factory file read from the main
checkout, so a branch still can't change how it is judged.

**Metrics are the project's, shown without meaning.** A project can add an
optional `factory/metrics.sh` that reports numbers per job, such as how often a
tool its checks run caught something. `job sync` runs it and stores the
validated output in `job.json` `metrics`. A failing, slow or malformed script
only sets `metrics: null` and a `metrics_error`; it never blocks a transition.
The gate always protects the script, additions included, so a branch can't
change how its own job is measured. The dashboard renders the counts, ratios
and breakdowns as chips, totals and a drawer entry without knowing what they
mean.

**Agents judge what scripts can't.** Reviewers don't re-run the test suite;
they read the diff for correctness, scope, security, UX and visual fit.

**A PR per issue, merged through GitHub.** v1 merged locally, which broke when
the main checkout was dirty or busy. v2 merges with `gh pr merge`, so branch
protection, required checks and the PR history all apply, and your main
checkout is never touched. Before merging, the branch is synced with `main` and
gated again, because another job may have merged since it was tested. When the
sync changes nothing and the round's gate passed that exact commit, the gate is
skipped and `merge-checks.md` says so; `merge_gate: "always"` restores the re-run.
`advance build → gate` pushes the branch, opens the draft PR and numbers the
`#PRNUM` changelog headings, because these are deterministic steps on a branch
the script has just checked, and doing them in the script means no agent pushes.

**You approve by merging.** The approver merges what it would merge itself and
escalates the rest with a specific question. An escalated PR is ready for
review and its issue is labeled `factory:needs-human`. Merge it to approve, or
tell the factory what to change with `/factory <anything>`: your words go to
the builder as `feedback-<k>.md` and the job runs another round. To drop a
job that waits on you or on its author, tell the factory to reject it: the
reason goes on the issue, its PR closes, and the job moves to Done.

**The factory files and builds its own update, except what the gate guards.**
`/factory run` runs `factory/bin/update --check` once at the start, unless
`factory/update.off` exists; the script checks `update.off` too, so a run from
anywhere else honours it (`--force` overrides it). The check reads the base
from `origin/<base_branch>`, not the working tree, and skips a commit a closed
update issue was already filed for, so a stale checkout can't file a duplicate;
plain `update` refuses to start from a `HEAD` behind `origin/<base_branch>`.
When upstream is newer, it files an update issue
labelled `factory`, and the factory builds it like any other job: the builder
runs `factory/bin/update` and resolves its conflicts. The gate fails any branch
that changes `.claude/settings.json` or `factory/config.json`, and an update
can't be an exception without giving branches a way around the gate. So
`update` never writes them: each one upstream changed prints `manual <path>`,
and a human applies it in a direct PR to the base branch. The approver
escalates any update that lists a `manual` file, naming the files to apply.
Some changes need a step no file merge can make. Upstream's `CHANGELOG.md`
lists those. It is never shipped: `update` reads it from the fetched commit and
acts on the entries that are new since the base. Their applied steps, a new
`permissions.allow` entry or `.gitignore` line, are pure data, so `update`
makes them in its own commit, adding only what is missing, and prints an
`applied step` line for each. Every other step is a manual step: `update`
prints it and the approver escalates on it.

An applied `allow` step changes `.claude/settings.json`, which the gate guards,
so the gate makes one narrow exception for it. It can't take the list of
allowed entries from the branch: the builder can write any commit message,
manifest or file there, including a `factory/UPSTREAM` that points at a commit
it made itself. So the gate derives the list on its own. It fetches `main` from
`upstream_url` (from the main checkout's config, which no branch can change),
checks that the branch's new `factory/UPSTREAM` is on it, reads `CHANGELOG.md`
from the old and new upstream commits in the object store, and parses it with
the same `factory_changelog.py` that `update` uses. The branch's settings file
may then differ only by those entries appended to `permissions.allow`, compared
as parsed JSON that rejects duplicate keys. Anything else, or any failure to
fetch or verify, fails the gate as before. Upstream changes to the shipped
`.claude/settings.json` itself are still `manual`.

**A clean update merges with no human.** The owner trusts software-factory
upstream fully: its changes were already built and reviewed by its own
factory, so a clean update is not reviewed again downstream. An update is
clean when it has no conflict, no `manual` file, no manual step and no
overlap, and the branch holds only the script's `Update factory to <short>`
commit, with nothing in it the script didn't report. Applied steps don't make
it unclean: the script made them, and the gate checked them against upstream.
An overlap is a feature the update adds, from upstream's new `CHANGELOG.md`
entries, that duplicates a
mechanism the project already built for itself; the spec-writer lists them in
the update spec. The files don't conflict, but the two mechanisms would
compete, so a human picks one. The approver approves a clean update even
though it changes how the factory judges or measures itself. Conflicts,
builder commits, `manual` files and manual steps still go to a human, because
there the change is no longer exactly what upstream reviewed.

**State is files, so runs resume.** Every fact the orchestrator needs is in
`factory/jobs/`. If the session dies or compacts, a fresh `/factory run` reads
the queue and resumes every job from its stage with a start call,
`factory/bin/job next <id>` without an agent name. It forgets the agents the
old session ran and runs the stage's step again: a new builder told it is
resuming, only the reviewers whose review is missing, the gate or the merge.

**Cost is measured per job.** Claude Code writes each subagent's transcript,
with model and token counts per message, to
`~/.claude/projects/<project>/<session>/subagents/`. Every factory prompt starts
with the job's folder, so `factory/bin/job` sums the transcripts that name it
and prices them with `prices_usd_per_mtok`. The figure is the API-equivalent
cost of the job's agents; on a subscription it shows relative spend, not your
bill. The orchestrator's own tokens aren't attributed to a job. The
transcript format isn't a documented interface, so a Claude Code update could
break this.

**The factory measures its own agents too.** On every `job sync`,
`factory/bin/job` reads the same subagent transcripts, plus the
`agent-<id>.meta.json` file next to each, and keeps one row per agent run in
the job's `agent-runs.json`: its agent type, model, round, tool calls, resumes,
tool errors, denials, how it ended, for a reviewer the verdict it replied with
and, for the ux and ui reviewers, the `LOOKED AT` value of their review. A
denial is an errored tool result whose first line of text, after an optional
leading `Error: `, holds one of the fixed phrases in `DENIAL_PHRASES`, such as
`denied by the Claude Code auto mode classifier`;
every denial is a tool error too. From those rows and the job's review, gate
and feedback files it adds a built-in "Factory" metrics group after the
project's: `no-result`, `recovered`, `abnormal ends`, `changes asked`,
`verdict mismatch`, `denials`, `tool errors`, `looked at nothing` (ux/ui
reviews whose `LOOKED AT` starts with `nothing`), `gate fails` (rounds whose
`checks.md` says `GATE: FAIL`, of all gated rounds), `flaky passes` and
`escapes`. A flaky pass is a gate file (`checks.md` or `merge-checks.md`) with
a `FLAKY:` header: when `checks.sh` names its failing tests in
`FACTORY_FAILED_TESTS`, the gate reruns them up to 2 times through the
project's optional `factory/rerun.sh`, and passes when they all pass on a
rerun; the breakdown names each flaky test. An escape is
a `feedback-*.md` file: the user had to step in after the job escalated.
`factory/bin/health` adds these per-job counts up across the last `window`
jobs, per agent/model and kind, and flags a row with at least `min_count`
failures in at least `min_jobs` jobs. The thresholds come from the optional
`health` config block (`window`, `min_count`, `min_jobs`; defaults 30, 3, 2).
A pattern with a merged fix, a merged job (in the window or not) whose
`issue.md` holds the pattern's `factory-pattern:` marker, counts only the runs,
gate rounds and jobs that started after the latest such fix job's `ended`, so a
fixed pattern is flagged again only when it repeats after the fix; `--json`
names the fix in `fixed_at` and `fix_job`, and `--all` gives the raw counts. The name `Factory` is reserved, so `metrics.sh` can't
print it. The required-file rule decides a no-result: a run that handed back
met it when, before its first hand-back, it made a successful `Write` or
`Edit` of its required file (a reviewer: a successful `factory/bin/job review`
call), or the file already existed with an mtime at or before that hand-back.
A run that missed counts as recovered when the file exists at a later sync.
Both successes are sticky: a later sync never turns them into failures, so a
rewrite of the file can't rewrite history. Transcripts expire (after 30 days by
default) and exist only on the machine that ran the session, so each sync
merges rows by agent id and never drops one whose transcript is gone. As for
cost, the transcript format isn't a documented interface; a read failure only
adds an `agent runs:` note to `metrics_error` and never blocks a transition.

**Reviewer evals replay real misses.** A case in `evals/reviewers/` is a patch
and spec: a real miss that a reviewer once passed although it had a bug, a
planted bug (a clean job's diff plus one hidden defect), or a control (a clean
job's diff unchanged, which expects `PASS`). The controls catch a reviewer that
asks for changes on everything: each `CHANGES` on one is a false alarm.
`/factory eval reviewers` runs the reviewers on them and grades the result.
The orchestrator spawns the reviewers, so they run exactly as they do in a
job. Grading is keyword matching on the
saved review, with no LLM: it is cheap, repeatable, and a judge model would
need its own evals. `evals/bin/prepare` puts each case in the system temp
folder behind a fake main checkout, a copy of `factory/bin/` holding the eval
job, so the reviewers run unchanged, save through their usual
`factory/bin/job review`, and never see `evals/` or a hint that this is a test.
The committed baseline pins the definitions and models it measured, so a later
prompt or routing change can be compared with it.

**The factory doesn't approve changes to its own judges.** The approver
escalates any change to how the factory judges or measures itself: the
reviewer and approver definitions, the factory skill, `factory/bin/gate` and
`factory/bin/route`, the move and agent-measurement code in `factory/bin/job`
and `job next`'s decision code there (the `Next` class and `unlock`),
`factory/bin/health` (the predictions ledger, `health rules`, included) and
`evals/`. This is an escalation and not a gate failure because a gate failure
would stop the factory from ever improving its judges, while escalating keeps
the factory building those changes and puts a human on the merge. The
orchestrator spawns the approver from the main checkout, so Claude Code loads
its definition from the main checkout's `.claude/agents/`, and a branch can't
loosen the rule for its own job; the gate guards the worktree's
`factory/local/approver.md` it also reads.

**The factory diagnoses its own failures, and a human decides on the fix.**
The loop is sense, detect, diagnose, propose, build: job sync records every
agent run in `agent-runs.json`, `factory/bin/health` flags failures that
repeat across jobs, `/factory diagnose` spawns a diagnostician per flagged
pattern, and `health propose` files its fix as an issue. The predictions ledger,
`factory/bin/health rules`, checks that a fix worked, for local rules only for
now: for each `factory-rule` marker in `factory/local/`, it compares the first
line of its diagnosis's `## Prediction` (the rate now, the target and the runs
to judge it over) with the pattern's rate since the commit that added the rule,
and prints `ok`, `missed` or `too-few-runs`. Runs count from their `started`, a
gate-fail round from its latest builder run's `started`, and an escape from its
job's `started`. A prediction that can't be checked is only a guess, so the
diagnostician writes it as one line a script parses. `SCOPE: factory` fixes
aren't checked yet. Proposals are
labelled `factory:proposed` and never `factory`. The diagnostician reads
transcripts, and transcripts hold issue text and tool output, so a proposal
that labelled itself `factory` would let injected text into the queue; the
label stays the trust boundary, and only a human with triage access moves a
proposal into the queue. `health propose` checks the diagnosis, refuses the
update-issue title, sends the issue body on stdin rather than in an argument,
and caps open proposals at `health.max_open_proposals` (default 2), so a bad
run can't flood the tracker. The agent that shows a failure often isn't its
cause (visibility bias): a reviewer that writes no file may have been given a
prompt that was too long by the orchestrator, so the diagnostician must name
the cause and say why it isn't just the agent that showed the failure. Its one
fix goes at the strongest level that works, in this order: script or gate,
tool or interface, config or routing, prompt, because a model can ignore a
prompt but not a gate. It never proposes changing how a failure is measured,
detected or counted so that the failure stops showing up.

**A project-scope fix is applied by a human, not built by a job.** When a
diagnosis finds the cause in the project rather than in the factory
(`SCOPE: project`), its fix belongs in the local layer,
`factory/config.local.json` or `factory/local/<agent>.md`, which `update` never
overwrites. The gate fails any branch that touches that layer, so no job can
build the fix: the diagnosis carries it as fenced blocks under
`## Local change`, `health propose` refuses it, and a human applies it with
`factory/bin/health apply`, which commits it on the current branch. A
diagnosis with no fenced block (a `checks.sh` fix, for example) is reported
as a fix to make by hand, as `health mode` decides with `apply`'s own parsing,
so `/factory diagnose` never points a human at an `apply` that would refuse. The
diagnosis text comes from a model that read transcripts, so `apply` allows only
those two kinds of target and never `checks.sh` (a `checks.sh` fix is described
under `## Fix` for a human to make), refuses a dirty tree and a rule already
applied, and shows the change and asks before it commits. The orchestrator
never runs it.

**In an install, a factory-scope fix belongs upstream.** A `SCOPE: factory`
fix changes files shipped from software-factory, which `update` overwrites, so
a job that builds it in the project loses it on the next update. In an install
(`factory/UPSTREAM` exists) `health propose` still files the issue locally, but
its body opens with a note that the fix belongs upstream, and its printed line
names `factory/bin/health propose --upstream <diagnosis>`. That command files
the diagnosis in the upstream repo (`upstream_url`, else `update`'s
`UPSTREAM_URL`) with only its title and its `## Root cause`, `## Fix` and
`## Prediction` sections: the evidence, summary and issue body quote
transcripts, job ids and project code, which must not leave the project. Even
those three sections come from a model that read transcripts, so it shows the
whole issue and asks a human every time, with no `--yes`, and the orchestrator
never runs it. It adds no label and takes no proposal slot, since upstream
triages its own issues.

## Guardrails

- Only issues labeled `factory` run. Labels need triage or write access, so the
  label is the trust boundary.
- Issue text reaches agents as quoted data in `issue.md`, with comments only
  from the issue's author and the factory's operator. It is never part of a
  prompt. Intake, which reads it first, has no shell.
- Fixes the factory proposes for itself are labelled `factory:proposed` only.
  Only a human adds `factory` to build one.
- No agent pushes: `factory/bin/job` pushes only `factory/*` branches. Only `factory/bin/job merge` merges,
  through `gh pr merge`. The factory never deploys.
- One PR per issue; at most `max_rounds` build rounds per job before a human
  is asked.
- The restart after a limit happens in the orchestrator's own session, with
  its permissions. The only other way the factory starts without you is the
  unattended runner, `factory/bin/unattended`: a script the OS scheduler
  starts, which runs one headless `claude -p "/factory run"` with the same
  `.claude/settings.json` allowlist and no permission skipping, so a command
  outside the allowlist is refused. Its lock, `factory/logs/unattended.lock`,
  keeps it to one unattended orchestrator per checkout; a lock whose process
  is gone is stale and is replaced. The lock doesn't cover a `/factory run`
  you start yourself.

## What changed from v1

| v1 | v2 | Asked for by |
|---|---|---|
| `/factory <feature>`, one job per session | `/factory run` drains the issue queue, `concurrency` jobs at once, one orchestrator | Alex; @spec2k5, @MrHossamsaraya |
| Copy-paste build prompt | One install prompt pointing at this folder | @felipeclavijo1736 |
| Every job gets all four reviewers | Fable intake rates risk and surfaces; a script routes reviewers and models | @mptrista, @Robin-ox2mz |
| Every verdict is an LLM opinion | `checks.sh` gates before review and before merge | @Robin-ox2mz |
| Local `git merge`, needs a clean main checkout | A PR per issue, merged with `gh pr merge` | v1 on-camera merge failures |
| `/factory approve` | Merge the PR on GitHub | v1 |
| The spec writer can stall on questions | Intake asks on the issue and parks the job | @acidrazor |
| Cost invisible | Cost and time per job on the dashboard and in the run summary | the most common comment |
| No license | GPLv3, commercial licensing available | @mapledev9335 |
