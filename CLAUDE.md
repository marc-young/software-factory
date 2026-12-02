# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

@AGENTS.md

## Running tests

- All checks (what the factory's gate runs): `bash factory/checks.sh`
- All unit tests: `python3 -m unittest discover -s tests -t .`
- One module: `python3 -m unittest tests.test_job`
- One test: `python3 -m unittest tests.test_job.<Class>.<test_method>`

The scripts in `factory/bin/` are Python files with no `.py` extension, and the
tests run them as subprocesses. `tests/factory_tree.py` copies `factory/bin/` and
`factory/config.json` into a temp `factory/` folder and points
`CLAUDE_CONFIG_DIR` at a temp dir. That way, tests never touch the real
`factory/jobs/`, the real transcripts or GitHub. New script tests should
subclass `FactoryTreeTest`.

## Architecture

The whole system is split into four layers, and it relies on each layer doing
only its own job:

- **The orchestrator** (`.claude/skills/factory/SKILL.md`) is the session that
  runs `/factory`. It spawns agents and calls scripts, and writes nothing
  itself. It reads only the first line of each agent's file, to save context.
  For a job, it only carries out what `factory/bin/job next` prints.
- **The agents** (`.claude/agents/*.md`) each read files, write exactly one file
  into `factory/jobs/<job-id>/`, and reply with one line. Reviewers save their
  file through `factory/bin/job review`, never directly.
- **The scripts** (`factory/bin/`) do every deterministic step.
  `factory/bin/job` is the only writer of `job.json`. Its `TRANSITIONS` table
  lists the legal stage moves, and its `advance`, `review` and `merge` refuse
  illegal ones. `job next` makes every deterministic move of a job (route,
  advance, gate, merge, sync) and prints the orchestrator's next action:
  `SPAWN`, `RESUME`, `WAIT`, `DONE` or `STOP`. It keeps the agents it is
  waiting on in `job.json`'s `next` object.
  `gate` runs `factory/checks.sh` in a job's worktree. `route`
  picks the reviewers and their models from the job's risk and surfaces.
- **State** is in `factory/jobs/<job-id>/` (gitignored) and in the job's
  worktree under `.worktrees/<job-id>/` on branch `factory/<job-id>`.

Config is `factory/config.json`, shipped and overwritten on update, merged
under `factory/config.local.json`, which belongs to the project.
`factory/bin/factory_config.py` does the merge: objects merge key by key, and
any other value replaces the shipped one whole. Read config through it, never
by opening `config.json` alone.

The factory measures itself from Claude Code transcripts. `job sync` and
`agent_runs` find each agent's runs by the `Job folder: <path>/` string in its
prompt and write `agent-runs.json`. `factory/bin/health` adds those rows up
into `PATTERN` lines, and the `diagnostician` agent turns a pattern into a
`factory:proposed` issue.

## Constraints when changing the factory

- **Shipped files:** `factory/manifest.txt` lists the files that installs copy
  and `factory/bin/update` overwrites. A new shipped file must be added there,
  and so must a manual step in `CHANGELOG.md` if installs need one.
  `evals/`, `tests/`, `AGENTS.md` and this file are not shipped.
- **Changes the approver always escalates:** the approver always sends to a
  human a change to how the factory judges or measures itself. That covers
  `reviewer-*.md`, `approver.md`, `SKILL.md`, `gate`, `route`, `health`,
  `evals/`, and in `factory/bin/job` the transition and refusal logic, `job
  next`'s decision code (the `Next` class and `unlock`) and the
  transcript-reading helpers (`read_run`, `agent_runs`, `sync_agent_runs` and
  others). The full list is in `.claude/agents/approver.md`.
- **Protected paths:** `protected_paths` in `config.json` lists
  `.claude/settings.json`, `factory/checks.sh` and `factory/config.json`.
- **Frontmatter:** `checks.sh` allows only `name`, `description`, `tools`,
  `model` and `hooks` in agent frontmatter, and only `name` and `description` in
  skill frontmatter. The agent's `name` must equal its file name.
- **No bytecode:** `checks.sh` must not write to the worktree. It compiles in
  memory and runs the tests with `PYTHONDONTWRITEBYTECODE=1`.
- **Why it is built this way:** `DESIGN.md`, under "Decisions", gives the
  reasons behind most of the factory's rules. Read it before changing one.
