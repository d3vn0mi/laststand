# Changelog

All notable changes to laststand are recorded in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and laststand follows
[Semantic Versioning](https://semver.org/spec/v2.0.0.html). It stays at 0.x until the job specification is
settled.

## [Unreleased]

### Added

- Budget amounts can end with a dollar sign, as in `'5$'` or `'2.5 $'` (#3).

## [0.1.1] - 2026-12-28

The first public release. laststand scans a repository, plans the most valuable jobs that a token or dollar
budget can buy, and runs them through Claude Code, one after the other.

```sh
pipx install git+https://github.com/d3vn0mi/laststand@v0.1.1
```

- **Plan.** `scan` lists what could be done, from missing tests to a security audit. `plan` prices each job for
  Haiku, Sonnet and Opus, and picks the set and the models that are worth the most for your budget and your goal.
  Your own jobs come first. Both commands are free (only `plan --smart` asks a model).
- **Budget.** In tokens or dollars, to use up (`--mode burn`) or to stretch (`--mode conserve`), with a deadline
  if you like. Jobs are followed response by response and stopped at their cap. After each job the rest is planned
  again with the real spend, and the next run learns from it.
- **Payer.** You see who pays before you say yes: your Claude plan, an API account or a cloud account. A usage limit,
  an outage, or paid usage beyond your plan stops the run.
- **Your files.** Jobs work in a git worktree outside your checkout. You get a branch with one commit per job, a
  report, and a patch of whatever failed. Nothing is merged or pushed.
- **Isolation.** Jobs have no shell, no hooks, plugins or MCP servers, and no way to read `.env`, `*.pem` or `*.key`
  files. The git hooks and diff tools of a repository are not run either.
- **Systems.** Linux, macOS and Windows, with Python 3.11 or later and Claude Code 2.1.248 or later.

What it cannot do yet is in the [README](https://github.com/d3vn0mi/laststand#limits-today), and what comes next in
the [roadmap](https://github.com/d3vn0mi/laststand/blob/main/ROADMAP.md).

0.1.0 was never published. Its options `--allow-bash`, `--unsafe-writes` and `--lean` are gone, without a deprecation
period.
