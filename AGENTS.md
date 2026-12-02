# AGENTS.md

This repo is software-factory: a Claude Code skill, its agents
(`.claude/agents/`) and a few Python scripts (`factory/bin/`) that turn GitHub
issues into reviewed, merged pull requests. Projects install it by copying the
files in `factory/manifest.txt`; this file is not one of them. Read
[`DESIGN.md`](DESIGN.md) for how it works and why, [`README.md`](README.md) for
the overview, and [`INSTALL.md`](INSTALL.md) for what the installing agent does.

## Commands

- Checks: `bash factory/checks.sh`. It compiles the `factory/bin` scripts,
  validates `factory/config.json`, parses the shell scripts, checks the skill
  and agent frontmatter, and runs the unit tests in `tests/`
  (`python3 -m unittest discover -s tests -t .`).
- Next action: `factory/bin/job next <job> [<name> [--limit]]` makes a job's
  deterministic moves and prints what the orchestrator does next. Its tests
  are in `tests/test_next.py`.

## Reviewer evals

`evals/reviewers/<case>/` holds one reviewer test case: `case.json`,
`diff.patch` and `spec.md`. `case.json` has `source` (the job the case comes
from), `base` (the full sha the patch applies to), `risk` and `surfaces` (for
routing the model), `reviewers` (the reviewers it is for), `expect` (`PASS` or
`CHANGES`) and, for `CHANGES`, `findings`: each a `file` and the `keywords` one
finding must name, at least one of them.

A case is one of three kinds:

- A real miss: a reviewed round that a reviewer passed although it had a bug.
- A planted bug: the diff of a job that merged clean, plus one hidden defect,
  with `expect: CHANGES` and one finding for the defect.
- A control: the same job's diff unchanged, with `expect: PASS` and
  `findings: []`. A `CHANGES` on it is a false alarm.

To add a real miss, make the folder, write `case.json`, run
`git diff --binary <base> <head> > evals/reviewers/<case>/diff.patch`, and copy
the job's `spec.md` from `factory/jobs/<job-id>/` in the main checkout.

To add a planted bug and its control, take the job's PR merge commit
`<merge>` on `main`. The base of both is `<merge>^1`. The control's patch is
`git diff --binary <merge>^1 <merge>`. For the planted case, check out
`<merge>` in a temporary worktree outside the repo, plant the defect, write
`git diff --binary <merge>^1` to its `diff.patch`, and remove the worktree.
Both copy the job's `spec.md` unchanged. Nothing in a planted patch or spec may
hint at the defect: no comment, name, string or wording. Only the folder name
(`<job-number>-<defect>`, and `<job-number>-control` for the control) may
describe it.

- `evals/bin/prepare <case> [<reviewer>]` builds a fake main checkout and a
  detached worktree for the case under `<temp>/factory-evals/` and prints the
  `Job:` header to give the reviewer. `evals/bin/prepare --clean` removes them.
- `evals/bin/grade` reads the saved reviews and prints caught, missed, false
  alarms and cost per reviewer and model. It calls no model. When
  `evals/reviewers/baseline.md` exists, it compares each summary row with it.
  `evals/bin/grade --save` also writes that baseline from the run.
- `FACTORY_EVALS_DIR` replaces `<temp>/factory-evals` (the tests use it).

`/factory eval reviewers [<reviewer>]` runs the whole loop. `evals/` isn't
shipped: never add it to `factory/manifest.txt`, and no reviewer definition in
`.claude/agents/` may mention it, so reviewers can't tell an eval from a job.

## Serve the dashboard on a given port

`factory/dashboard.html` reads `jobs/` relative to the page, so serve a copy of
it from a temp folder with fixture jobs next to it. In Git Bash, with `<port>`
your port:

```bash
tmp=$(mktemp -d)
cp factory/dashboard.html "$tmp/"
cp -r examples/jobs "$tmp/jobs"
python3 -m http.server <port> --directory "$tmp" &
```

Open <http://localhost:<port>/dashboard.html>. When you're done, stop the
server by its PID: on macOS/Linux, `kill $(lsof -tiTCP:<port> -sTCP:LISTEN)`;
on Windows (Git Bash), find it with
`netstat -ano | grep LISTENING | grep ':<port> '` (the last column) and run
`taskkill //PID <pid> //T //F`. Never kill by process name.

To show a state the examples don't have, edit or add a job under
`$tmp/jobs/<id>/`: a `job.json` shaped like the example jobs' `job.json`, plus
the files and `round-<N>/` folders it refers to. Reload the page to see it.

Fixtures go only in the temp folder, never in the `factory/jobs/` of the main
checkout or a worktree.

`cd factory && python3 -m http.server` (from `README.md`) serves the real
`factory/jobs/` of the checkout it runs in, on port 8000.
