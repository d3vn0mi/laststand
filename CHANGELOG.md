# Changelog

All notable changes to laststand are recorded in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and laststand follows
[Semantic Versioning](https://semver.org/spec/v2.0.0.html). It stays at 0.x until the job specification is
settled.

## [Unreleased]

laststand now sees the source files of many more languages.

### Added

- 35 more types of files count as source, without any setting: Vue, Svelte, Astro, Objective-C, MATLAB, F#, Groovy,
  Clojure, Perl, R, Julia, Elixir, Erlang, Gleam, Haskell, OCaml, Zig, Solidity, PowerShell, scripts for bash, zsh and
  ksh, and all endings of JavaScript, TypeScript and C++. Projects in these languages got next to no jobs before.
  [Languages](https://github.com/d3vn0mi/laststand/blob/main/docs/how-it-works.md#languages) says in which of them
  laststand finds the command for your tests, and in which ones work can be *verified*.

### Changed

- If all tests of a repository are in one of these languages, a run with `--yes` now needs `--test` or `--no-test`.
  laststand did not see such tests before, and went without.
- Fewer files get a job to write tests that they have already. Names can be spelled in another way now, as in
  `UserAgent.vue` and `user-agent.spec.ts`. `TestCart.java`, `Cart.Tests.ps1`, `cart.test-d.ts`, `cart.t` and
  `cart.bats` are known as tests, and so are the folders `t` and `tst`, and the tests inside of Zig and Erlang files.
- No job writes tests for files that only set up tools or declare types, such as `vite.config.ts`, `setup.py` at the top
  or `types.d.ts`.
- `renv/` is skipped, as `venv/` is. It has a large script in it that belongs to the tool and not to your project.

## [0.6.1] - 2027-01-02

laststand now notices when a job ends by itself before all is done.

### Added

- `finished` for each job in the record of a run and in `run --json`. It is `false` if a part of the work is missing.

### Fixed

- A job that ends by itself before all is done no longer passes for a finished one. Claude Code tells a session what is
  left of its budget in dollars, and some stop in time. One had documented 7 of 21 functions by then, and counted as
  *verified*. Now each editing job is asked to begin its answer with `UNFINISHED:` in that case. What would be
  *verified* counts as *unfinished* then, and if nothing has changed at all, the job has failed. The status of all
  other work says that something is missing. Such jobs can be offered again, and laststand does not learn from them that
  so few tokens are enough. A model can also write this without need, and then a finished job is offered again.
  [Tested](https://github.com/d3vn0mi/laststand/blob/main/docs/how-it-works.md#tested) has the rules.
- Runs in which all jobs have failed no longer count as some of the last 20 that laststand looks back on. After 20 of
  them in a row, for example without a connection, it had forgotten what was done before, and offered it again.

## [0.6.0] - 2027-01-02

Less of the work that is paid for is lost: what a stopped job has done by then can land, and the first estimates are
closer to what jobs really need.

### Changed

- Work of a job that was stopped, for example at its cap or by your usage limit, now lands if it is in a single file
  that your tests look at: they pass with it, and fail once it is broken. Before, it was only ever kept as a patch. It
  counts as *unfinished*: the status, the report and the title of the commit say so. Once you have taken that work over,
  or have thrown it away, a later run can offer the job again.
  [Tested](https://github.com/d3vn0mi/laststand/blob/main/docs/how-it-works.md#tested) has the rules.
- Programs that read the record of a run or `run --json` can find a new `verdict`, `unfinished`.
- First estimates are closer to what jobs really need: higher ones for `tests`, `bughunt`, `security`, `docs`, `review`,
  `commits` and `arch`. Of 52 real jobs, 11 had used at least twice what they were thought to need before anything is
  learned, and twice as much can be their cap. Now none has. A plan for a small budget can have fewer jobs, or cheaper
  models: what it buys is better known.
- laststand still learns from your jobs how much they really need, but a single one that is out of the ordinary no
  longer moves the estimates of all others. What holds on your machine is known after three.
  [Learning](https://github.com/d3vn0mi/laststand/blob/main/docs/how-it-works.md#learning) has the rule.
- The history keeps the size of what a job was about, and no longer what laststand had thought of it. If you change
  `tokens` or `per-token` of a job in a settings file, what was learned with the old numbers does not correct the new
  ones. What older versions have written there goes on counting for prices and speeds, but not for sizes.

### Fixed

- The first tests in a language are now the work of one job, also if the repository has tests in another one. Before,
  any test was enough to switch this rule off. With a shell script in `tests/`, for example, several jobs could write
  the first tests of a TypeScript project at the same time. Then each adds its own `test` to `package.json`, and only
  one of them can land.
- An estimate that is far too low no longer stays so. A job that was cut off counts for what is learned if it had used
  more than its estimate, as the page has always said. Before, it only did so if it had used more than the number that
  laststand starts from.

## [0.5.0] - 2027-01-02

Your own `config.toml` can now say which login of Claude Code pays for which repositories.

### Added

- `[login.NAME]` in your own `config.toml` says which login of Claude Code pays for which repositories, such as a plan
  for work and one of your own. A run can go over repositories of both, and no session ever goes through another login
  than the one that you have named.
  [Several logins](https://github.com/d3vn0mi/laststand/blob/main/docs/settings.md#several-logins) has the rules.
- Without a command, laststand shows how much of each of these logins is used. The one whose week ends first is at the
  top.
- The report and the record of a run say who has paid for it.

### Changed

- `--no-config`, and laststand without a command, look for logins in your `config.toml`. They end with a message if they
  cannot read it, or if it has a mistake in it and the word `login`.

## [0.4.0] - 2027-01-02

One call now covers several repositories, with one budget and one question for all of them.

### Added

- `scan`, `plan`, `run` and `clean` take several repositories, such as
  `laststand run ~/code/shop ~/code/site -b 3M --deadline 2h`. The budget, the deadline, the limit of commits and the
  question are for all of them together. They get their turns one after the other, and what one does not need goes on to
  the next.
  [Several repositories](https://github.com/d3vn0mi/laststand/blob/main/docs/how-it-works.md#several-repositories) has
  the rules.

### Fixed

- If the report of a run cannot be written, because the disk is full for example, the run now says all the same what it
  has brought, what that has cost, and on which branch it is, and ends with exit code 1. Before, there was only the
  error, and exit code 2, as if no job had started.
- A run could end before its time, with `git worktree failed: fatal: failed to read .git/worktrees/…/commondir`. git
  fails now and then if it has to make two copies of a repository at the same moment, one for a job and one for the
  tests. Now it makes one after the other.
- `scan`, `init` and the message about a folder that is none showed the name of a folder as it is. One with control
  characters in it, such as a cloned repository can bring along, could hide or fake lines in the terminal.
- If no job of a run could start, because the tests took until the deadline for example, the exit code is now 2, and
  the last line says why. It was 1, as if jobs had brought nothing.
- A folder that has been deleted in the meantime, one with a name that is not valid UTF-8, and a link that leads to
  itself now have a message. Before, laststand ended with a traceback.

## [0.3.1] - 2026-12-30

The plan said the wrong thing about who pays if a key, a cloud or a gateway is only named in your own settings of Claude
Code. If that is so for you, please update: a run may have gone through another login than the one that you were shown.

### Fixed

- The plan and the question name the payer that the jobs really have. laststand asked Claude Code in a way that also
  counts the user's own settings, and no job reads those. So with Bedrock or a key named there (`env`, `apiKeyHelper`),
  it said that this would pay, while the jobs went through your Claude plan, or failed if there was none. If nobody is
  logged in without these settings, the run now says so and does not start.
- The same with a settings file that you give to the jobs yourself, with `--settings` in `LASTSTAND_CLAUDE_ARGS`: a key
  or a cloud that it names pays, and now the plan says so. It takes the whole path of that file, or one that begins with
  `~`. The sessions took a relative one for a file of the repository.
- A token that is not in the environment, but in settings or in an Anthropic profile, such as that of `ant auth login`,
  is called that. It was "the token in your environment", and that it is probably billed per token went unsaid.

## [0.3.0] - 2026-12-29

Runs leave branches and files behind. One command now finds those that you no longer need, and removes them once you
agree.

### Added

- `laststand clean` lists the branches, reports, answers and patches that earlier runs have left behind, asks, and
  removes them. Work that is in no other branch stays, and so do the files of the last week. With `--all` they go as
  well, and the question says how many commits are nowhere else.
  [Cleaning up](https://github.com/d3vn0mi/laststand/blob/main/docs/how-it-works.md#cleaning-up) has the rules (#4).

### Fixed

- If git has fetched the pull request with the work of a run, the next run no longer takes that for work that you have
  kept. The jobs wait for your review, as they do without the pull request.
- On Windows, laststand took `NUL` for a terminal with somebody in front of it. A run without `--yes` that is started
  that way, by a script for example, now ends with exit code 2 before `--smart` spends anything, as it does elsewhere.

## [0.2.2] - 2026-12-29

### Changed

- What a job has changed before it was stopped, for example at its cap, is tested as well, and its status says whether
  your tests pass with it. It still does not land, because nobody knows what was still to come.

### Fixed

- The review of recent commits, or of uncommitted changes, knows when their diff was too long for one prompt, and is
  asked to say which part it has seen. Before, its report could look like a review of everything.

## [0.2.1] - 2026-12-29

Please update if a repository of yours has files with secrets in it, such as an SSH key or an `.npmrc`. 0.2.0 only keeps
`.env*`, `*.pem` and `*.key` from the models.

### Added

- [Use cases](https://github.com/d3vn0mi/laststand/blob/main/docs/use-cases.md): six situations, with a real run
  for each, and what it got wrong.
- Scans include Dart source files by default and recognise matching `*_test.dart` files.

### Fixed

- Rust source files with `#[cfg(test)]` inline tests count as tested, and get no new test-writing job (#1).

### Security

- More kinds of [files that usually hold secrets](https://github.com/d3vn0mi/laststand/blob/main/SECURITY.md#what-it-does-about-it)
  are kept from the models: SSH keys, key stores, `.netrc`, `.npmrc`, `.pypirc`, Terraform state and others.

## [0.2.0] - 2026-12-29

A run you can walk away from: several jobs work at a time, only what passes your tests lands, nothing is bought twice,
and a settings file can describe jobs of your own.

Two commands that worked with 0.1 need one more option. Burn mode needs `--deadline`, and `run --yes` needs `--test` or
`--no-test` in a repository with tests. Both are explained under *Changed*.

### Added

- **Your tests decide what lands.** laststand finds the command that runs them, for make, npm, pnpm, Yarn, Bun, pytest,
  unittest, Django, Go, Cargo, Maven, Gradle, sbt, Swift, .NET, Composer, PHPUnit, RSpec and Rake. The plan names it.
  `--test` names another one, and `--no-test` goes without. Before the first job, the tests have to pass on your last
  commit, and to fail once the code is broken on purpose. Then they run on the work of each editing
  job, together with all that has landed before. Work that fails is parked: you get it as a patch, with what the tests
  have printed. Work that passes is called verified only if the tests also notice it when the code that has changed is
  broken. Beware: they run what a model has just written, with your rights. That is
  [not a sandbox](https://github.com/d3vn0mi/laststand/blob/main/docs/how-it-works.md#tested).
- **A run ends with a review of its own commits.** The last job reads all of them, and says which ones to keep, to look
  at or to drop. It cannot change anything itself.
- **Nothing is bought twice.** A job is not offered again while its work waits for your review, nor before the code that
  it was about has changed. `scan` lists such jobs with the reason, and `--again` offers them all.
- **laststand learns what is worth it here.** Kinds of jobs whose work passes your tests, or that you merge, are worth
  more in the next plan. Those whose work fails them, or that you throw away, are worth less.
- **Settings files.** `laststand.toml` in a repository says what is worth doing there, and `~/.laststand/config.toml`
  holds your own defaults. A repository has no say in what you spend, and can only ask for fewer jobs than you do. See
  [Settings](https://github.com/d3vn0mi/laststand/blob/main/docs/settings.md).
- **Files can be off limits.** No job is offered for what `--exclude` names, in the same way as a `.gitignore`. Work
  that has changed such a file all the same does not land.
- `--only` and `--skip` choose the kinds of jobs, or single ones by their ids. `--focus` names the files that jobs
  should be about.
- **Your own kinds of jobs.** `[job.NAME]` in a settings file describes one: a prompt, and a pattern or a command that
  says what there is to do. A linter, `git log` or an issue tracker can supply jobs that way. They are priced, tested
  and reviewed like all others. There are six [examples](https://github.com/d3vn0mi/laststand/tree/main/examples) to
  copy, and [a page on it](https://github.com/d3vn0mi/laststand/blob/main/docs/jobs.md). Beware: the commands run each
  time that laststand looks for jobs, also for `scan` and `plan`.
- **A repository can bring its own jobs, goal and test command.** None of that counts before you have seen all of it and
  agreed. laststand asks again when it changes.
- `laststand init` writes a `laststand.toml` with examples.
- **Your own models and modes.** `[model.NAME]` in your settings adds a model with its price, and `[mode.NAME]` gives a
  name to a set of options. A new release of laststand is not needed for either.
- **`laststand` alone says where you stand:** who pays, how much of your plan's limits is used, when they reset, whether
  some of it will be lost then, and the command that fits. It asks Claude Code for what its `/usage` screen shows, which
  is free. A run shows the same before it asks. It does not begin once a limit is reached, and goes without a model
  whose own limit is.
- `--mode night` is burn mode for when nobody is there. It is done after 7 hours.
- **`--after-run` starts a command of yours when a run is over.** It can show a notification, say aloud what the run has
  brought, or tell your phone. [In scripts](https://github.com/d3vn0mi/laststand/blob/main/docs/scripts.md) has examples
  for Linux, macOS and Windows.
- **`--json`** with `status`, `scan`, `plan` and `run`, for programs. The names in it can still change until 1.0.
- Budget amounts can end with a dollar sign, as in `'5$'` or `'2.5 $'` (#3).
- More file types can count as source: `code = [".vue"]`.
- `laststand plan --why` says what the value and the size of each job come from.
- `--max-commits` says how many commits a run may make. The default is 15, because somebody has to review them. The rest
  of the budget goes to better models and to reports.
- **Several jobs at a time**, up to four in burn mode, or as many as `-j`/`--jobs` says. Never two on the same file, and
  each in a copy of its own. In conserve mode it is still one after the other. A budget of five cents that took four
  minutes on the demo project now takes two.
- The plan says how long the run will probably take.
- The report and the last line of a run begin with what counts: how much of the work is verified, unverified or parked.

### Changed

- **`laststand run --yes` now also needs `--test` or `--no-test` in a repository with tests**, and ends with exit code 2
  without them. Your tests would run what a model has written, and nobody has agreed to that yet.
- **Burn mode needs `--deadline` now**, and ends with exit code 2 without one. In the middle of a week, a run could use
  up all that was left until the reset. `deadline = "2h"` below `[mode.burn]` in your `config.toml` sets it for good.
- A budget of less than 1,000 tokens is an error that asks whether you meant dollars. `-b 5` was one of five tokens.
- With a deadline, laststand now estimates how long each job takes from its size and from the speed of earlier jobs,
  also those of earlier runs.
- With `--yes`, the clock for `--deadline` starts at once, and no longer with the first job. So `--smart` counts as
  well.
- **The plan is no longer a table.** It has a line for each job that says all of it, with nothing cut off. What the plan
  comes to is in the first line, and the question is last. So it can be followed with a screen reader, in a narrow
  window and in large print. What a job should be worth is only shown with `--why`.
- In `scan` and during a run, every line about a job begins with its number. The end of a run has a line for each fact.
- **The report has a section for each job,** and begins with the review of the commits. What a model has written is
  quoted as plain text, and the answers are `.txt` files instead of `.md`: in a preview, a picture in an answer could
  have sent something that the job had read to somebody's server.
- If the system ends a run, for example because the disk is full, the exit code is 1 as after any other crash, and what
  has been done by then is said as usual.
- A job that is there to report something, and says nothing, has failed.
- Work that no tests have looked at is called `ok (committed, not tested)`. Work that is done but cannot land, for
  example because another job has changed the same lines, is `parked` instead of `failed`.
- Ctrl-C lets each job end in good order, whatever laststand is doing at that moment, even while git hangs. So does
  `--deadline`.
- If there is no way to save what a job has changed, its working copy stays, and the next run tries again.
- If laststand is killed, the next run saves what the jobs had changed by then. Before, that was deleted.
- Estimates are corrected for each model by itself, as soon as there are jobs with it.
- A full disk can no longer leave half a report or half a run record.

### Fixed

- The review of uncommitted changes missed a change that was made within a second of the last commit.
- `scan` and `plan` no longer take ten seconds longer if one of the last commits has changed a data file of 60 MB.
- `laststand run > log.txt` waited for an answer to a question that nobody could see. Now it ends at once, and says that
  `--yes` is missing.
- A run survives it if stdin, stdout or stderr are closed.
- The source package has the documents, the examples and all files of the tests, so whoever builds from it can run them.

## [0.1.2] - 2026-12-28

laststand is on [PyPI](https://pypi.org/project/laststand/):

```sh
pipx install laststand
# or
uv tool install laststand
```

Nothing else has changed since 0.1.1. If you installed that from GitHub, add `--force` to the command. Otherwise the old
version stays.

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
