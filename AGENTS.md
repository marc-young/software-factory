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
