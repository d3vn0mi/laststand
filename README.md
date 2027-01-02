<p align="center">
  <img src="https://raw.githubusercontent.com/d3vn0mi/laststand/main/docs/assets/banner.svg" width="820" alt="laststand: spend your expiring AI tokens well. A budget bar is packed with jobs of different sizes. Two jobs that do not fit stay outside.">
</p>

# laststand

**Spend your expiring AI tokens well.**

Your usage limit resets tonight and half of it is still there. laststand scans your repository, works
out which jobs are worth the most for the tokens you have left, shows you a priced plan, and runs it
through [Claude Code](https://code.claude.com/docs/en/overview). You come back to a branch with one
commit per job, and a report.

- **You set the budget**, in tokens or dollars. Every job is capped, and the run stops when the budget
  is used up or your deadline is near.
- **You approve a priced plan.** Each job is listed with its model and its expected cost. A job that is not listed
  never runs.
- **It picks the best set, not the first one.** An optimiser chooses which jobs to run, and on which
  model, so that the budget buys as much as it can. It plans again after every job, with the real spend.
- **It uses the time you have.** Up to four jobs run at a time, never two on the same file, and none starts
  that would probably miss your deadline.
- **Your files stay as they are.** Jobs work on a copy of your last commit, and their edits become commits
  on a branch of their own. They have no shell, and nothing is merged or pushed.
- **Your tests decide what lands.** laststand finds the command that runs them. Work that breaks them is set aside.

**Status:** 0.6. Work that passes your tests can still be wrong, so read it before you merge. The
[roadmap](https://github.com/d3vn0mi/laststand/blob/main/ROADMAP.md) says what comes next. On GitHub, this page
describes the `main` branch, which can be ahead of the last release: see the
[changelog](https://github.com/d3vn0mi/laststand/blob/main/CHANGELOG.md).

[![CI](https://github.com/d3vn0mi/laststand/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/d3vn0mi/laststand/actions/workflows/ci.yml)
[![Version on PyPI](https://img.shields.io/pypi/v/laststand.svg)](https://pypi.org/project/laststand/)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-blue.svg)](https://github.com/d3vn0mi/laststand/blob/main/LICENSE)
[![Python: 3.11 or later](https://img.shields.io/badge/python-%3E%3D3.11-3776AB.svg)](https://github.com/d3vn0mi/laststand/blob/main/pyproject.toml)

[Install](#install) ·
[Quick start](#quick-start) ·
[Use cases](https://github.com/d3vn0mi/laststand/blob/main/docs/use-cases.md) ·
[Options](#options) ·
[How it decides](#how-it-decides) ·
[Safety](#safety) ·
[Who pays](#who-pays) ·
[Limits](#limits-today) ·
[Neighbours](#neighbours) ·
[FAQ](#faq) ·
[Contributing](#contributing)

## Install

You need Python 3.11 or later, git, and [Claude Code](https://code.claude.com/docs/en/setup) 2.1.248 or
later, logged in. laststand has no other dependencies, and runs on Linux, macOS and Windows.

```sh
pipx install laststand
# or
uv tool install laststand
```

## Quick start

```sh
cd your-repository
laststand                                       # free: how much of your Claude plan is used, and what fits that
laststand scan                                  # free: what could be done here
laststand plan -b 2M -g "tests and bug fixes"   # free without --smart: what 2M tokens would buy
laststand run  -b 2M -g "tests and bug fixes" --deadline 2h   # shows the plan, asks, then spends
```

The plan names the command that will run your tests, such as `npm test` or `python -m pytest`. If it is not the right
one, or if laststand has found none, add `--test "make check"`.

This is a real run with a budget of five cents and three minutes, on a small demo project with a few bugs
planted in it (shortened, and without the name of the plan):

```text
$ laststand run -b '$0.05' --models haiku --deadline 3m
plan: 10 of 12 jobs, for $0.047 of the $0.048 that it may spend (98%), in about 2 min with up to 4 at a time
budget: $0.050, 5% of it in reserve, mode burn, done in 3 min at most
paid by: your Claude plan
    ...
1. Add CI workflow (haiku, 6.2k tokens, $0.002)
2. Resolve 1 TODO/FIXME in bookshop/orders.py (haiku, 7.6k tokens, $0.002)
    ...
4. Write tests for bookshop/stock.py (haiku, 24.4k tokens, $0.006)
5. Bug hunt in bookshop/orders.py (haiku, 19.7k tokens, $0.005)
    ...
10. Review the commits of this run (haiku, 36.6k tokens, $0.009)

These only run if the jobs above cost less than planned, or change nothing:
standby: Resolve 1 TODO/FIXME in bookshop/stock.py (haiku, 7.4k tokens, $0.002)
standby: Review last 10 commits (haiku, 17.7k tokens, $0.004)

After each job the rest is planned again with the real spend: jobs can move, be skipped or change model.
A job that is not listed here never runs.
tests: python -m pytest (first on your last commit, then on the work of each job. Only what passes lands), going by
  | tests/test_orders.py

Spend up to $0.048 now, paid by your Claude plan, and run `python -m pytest` on what the jobs write? [y/N] y

first the tests, on a copy of your last commit: python -m pytest
they pass, in 0 s, and fail once the code is broken. So they can judge the jobs
[1] starts: Add CI workflow (haiku, about 6.2k tokens, $0.050 left)
[2] starts: Resolve 1 TODO/FIXME in bookshop/orders.py (haiku, about 7.6k tokens, $0.050 left)
    ...
  [2] now the tests, with its work and all that has landed before
    ...
  [2] ok (committed, tests pass): 13.2k tokens, $0.003, 10 s
    ...
[12] starts: Review the commits of this run (haiku, about 23.4k tokens, $0.013 left)
  [12] ok: 29.1k tokens, $0.008, 38 s

done: 5 verified, 2 unverified, 0 parked, 4 reports, 1 without a change
spent: $0.045 of $0.050 (90%)
ended: all jobs done
changes: on branch laststand/20270102-122133, to see with: git diff HEAD...laststand/20270102-122133
    ...
```

It took 163 seconds. The jobs cost less than planned, so those on standby ran as well. There are seven new commits:
four bugs fixed, 50 new tests, a README and a CI workflow. No test looks at those last two, so they count as unverified.
The review at the end says which commits to look at first. It has noticed, for example, that one job was there to write
tests, but has also changed the code.

**You still have to look yourself.** A comment in the demo promises a discount from 5 copies on, but the code only gives
it from 6. The new tests take the code's word for it, and as they pass, they count as verified. This time the review has
noticed, but it cannot know which of the two is right. In an earlier run, nobody had.

Before there was a check with the tests, not every run ended that well. In one, a job fixed a bug that the new tests of
a second job had taken for granted. Both were reported as ok, and 1 of 81 tests failed on the branch. Now the later of
the two is parked: it stays off the branch, and you get its changes as a patch, with the name of the test that failed.

| You want to | Run |
|---|---|
| See how much is left, and until when | `laststand` |
| Use up what is about to expire | `laststand run -b 2M --deadline 2h` |
| Make the last of a budget count | `laststand run -b 300k --mode conserve -g "release on Friday"` |
| Get a question answered | `laststand run -b 300k --deadline 1h -t "Compare three ways to rate limit our API"` |
| Get your own change made | `laststand run -b 500k --deadline 1h -w "Port the config loader to TOML"` |
| Spread it over several projects | `laststand run ~/code/shop ~/code/site -b 3M --deadline 2h` |
| Try everything without spending | `laststand run -b 2M --executor mock -y` |
| Tidy up after old runs | `laststand clean` |

**[Use cases](https://github.com/d3vn0mi/laststand/blob/main/docs/use-cases.md)** goes through six situations, from a limit
that resets soon to a project without tests, with a real run for each: what it cost, what it brought, and what it got
wrong.

You can run it again whenever there is something left to use up. It does not buy the same twice: what it has done is not
offered again before the code has changed, nor while its work waits for your review. And it learns from you. Kinds of
jobs whose work you merge are worth more next time, and those whose work you throw away are worth less.

**Several repositories in one go.** Name their folders. The budget, the deadline, the limit of commits and the question
are for all of them together, and each gets a branch and a report of its own. They get their turns one after the other,
and what one does not need goes on to the next. `scan`, `plan` and `clean` take several as well.
[Several repositories](https://github.com/d3vn0mi/laststand/blob/main/docs/how-it-works.md#several-repositories) has
the rules.

## Options

| Option | Meaning |
|---|---|
| `-b`, `--budget` | `2M` or `500k` are tokens. For dollars use `'$5'`, `'5$'` or `5usd`. Quote amounts containing `$` or spaces. |
| `-g`, `--goal` | What a good outcome looks like, in a few English words. Jobs that match are worth up to 3 times more. |
| `--mode burn` | The default, for a budget that expires: use all but 5% of it. Needs `--deadline`. |
| `--mode night` | The same while you sleep: keep 10%, run two jobs at a time, and be done after 7 hours. |
| `--mode conserve` | For a budget that runs low: keep 20%, and buy only the jobs and models with above-median value for their cost. |
| `-t`, `--task` | One more job that writes a report. Repeatable. |
| `-w`, `--write-task` | One more job that may edit the repository. Repeatable. |
| `--test` | The command that runs your tests, such as `'npm test'`. Default: laststand looks for it, and the plan says what it has found. It runs in a copy of the repository: first on your last commit, then on the work of each job. Only what passes lands. [Read this first](#safety) if you do not trust the repository. |
| `--no-test` | Go without tests. Nothing checks what the jobs change then. |
| `--max-commits` | How many commits a run may make, because somebody has to review them. Default: 15. With `0` there are only reports. The rest of the budget goes to better models and to reports. Jobs from `--write-task` always run, but they count. |
| `--exclude` | Files that no job may change, such as `'*.lock'`, written as in a `.gitignore`. Work that touches one of them does not land. Repeatable. |
| `--only`, `--skip` | Offer only these kinds of jobs, or all but these: `tests,todo`. A single job goes by the id that `scan` prints. |
| `--focus` | Only offer jobs about these files, such as `'src/api/'`, written as in a `.gitignore`. What the jobs may change is not limited by it: the tests for a file can be somewhere else. Repeatable. |
| `--again` | Offer all jobs, also those that were done before, or whose work waits for your review. |
| `--why` | With `plan`: say what the value and the size of each job come from. |
| `--models` | The models it may choose from. Default: `haiku,sonnet,opus`. |
| `--smart` | A cheap model scores every job against your goal and may propose more. Costs at most 3% of the budget (or $0.05 if that is more), and never more than a quarter of it. `--no-smart` is for those who have it in their settings. |
| `-j`, `--jobs` | How many jobs may run at a time. Default: 4 in burn mode, 1 in conserve mode, where each job is planned with the real cost of the one before. |
| `--deadline` | Be done after this long (`45m`, `2h`). No job starts that would probably need longer, and one that still runs is stopped. Burn mode does not start without one: it [spends all it can](#who-pays), so it has to know until when. |
| `--task-timeout` | Stop a single job after this long, and the first run of your tests as well. Default: `15m`. |
| `--executor mock` | Go through the whole run with invented results. Spends nothing, and changes nothing in the repository. |
| `--after-run` | A command to run when the run is over, such as one that [tells your phone](https://github.com/d3vn0mi/laststand/blob/main/docs/scripts.md#when-a-run-is-over). |
| `--json` | One [JSON document](https://github.com/d3vn0mi/laststand/blob/main/docs/scripts.md#for-programs---json) on stdout, for a program. What is for people goes to stderr. |
| `--no-config` | Go without the two files below. Only [your logins](https://github.com/d3vn0mi/laststand/blob/main/docs/settings.md#several-logins) still count. |
| `-y`, `--yes` | Do not ask before spending. If the repository has tests, this needs `--test` or `--no-test` as well: a command that laststand has found by itself only runs once somebody has seen it. The same goes for what the `laststand.toml` of a repository [asks for](https://github.com/d3vn0mi/laststand/blob/main/docs/settings.md#what-a-repository-can-only-ask-for): agree to that once without `--yes`. |

**You need not type them each time.** `laststand.toml` in a repository says what is worth doing there, for everybody
who works on it:

```toml
[settings]
exclude = ["*.lock", "/docs/api/", "migrations/"]  # no job may change these
skip = ["ci"]
```

`~/.laststand/config.toml` is for you, in all repositories. It can also set what you spend, add models, and give a name
to a set of options: `laststand run --mode friday`. A repository has no say in these.
[Settings](https://github.com/d3vn0mi/laststand/blob/main/docs/settings.md) lists all of them, and `laststand init`
writes a `laststand.toml` to begin with.

**Bring your own kinds of jobs.** All that a pattern or a command can list can be a job. This makes one of each file in
which ruff has found something:

```toml
[job.lint-fix]
each = "ruff check -q --output-format concise . | cut -d: -f1 | sort -u"
title = "Fix lint findings in {1}"
prompt = "Fix every ruff finding in `{1}`. Do not change behaviour."
write = true
```

They are priced, chosen, tested and reviewed like all others. If they come with a repository, laststand shows them to
you, and asks before they count.
[Your own kinds of jobs](https://github.com/d3vn0mi/laststand/blob/main/docs/jobs.md) has all keys, and examples to
copy.

Exit codes: `0` the run delivered something, `1` it delivered nothing or an outage, a limit or a crash
stopped it, `2` it did not start, for example because your tests fail already or a limit is reached, `130` you
interrupted it. [In scripts](https://github.com/d3vn0mi/laststand/blob/main/docs/scripts.md) says more about them, and
about JSON.

## How it decides

1. **Scan.** It reads the repository on your machine, without a model: file sizes, how often files
   change, TODO markers, source files without tests, a missing README or CI, dependency manifests.
   For example, `cart_test.dart` tells the scan that `cart.dart` already has a test. It knows
   [many languages](https://github.com/d3vn0mi/laststand/blob/main/docs/how-it-works.md#languages) by the endings of
   their files, and a setting adds others.
2. **Build jobs.** Write tests, resolve TODOs, hunt bugs, simplify, write the README or a CI workflow,
   audit security and dependencies, review recent changes, map the architecture, and what you have added yourself.
   What earlier runs have done is left out.
3. **Price them.** The cost of a job comes from the size of what it works on. What it is worth comes from
   its kind, from what the scan found, from your goal, and from what has become of such jobs here so far.
   A weaker model is cheaper and worth less.
4. **Optimise.** It solves a knapsack problem: at most one model per job, the highest total worth, a
   total cost that fits the budget.
5. **Run and plan again.** The best value for its cost goes first, and jobs that cannot get in each other's
   way run side by side. After each job it corrects its estimates with the real spend, and optimises again
   for what is left.
6. **Test.** Your tests run on the work of each editing job, together with all that has landed
   before. What passes lands on the branch, and the report says whether your tests look at the code that has
   changed at all. The rest is parked as a patch.
7. **Review.** The last job reads all commits of the run, and says which ones to keep, to look at or to drop.
8. **Learn.** The next plan is corrected by the real costs, and by whether you have kept the work.

[How it works](https://github.com/d3vn0mi/laststand/blob/main/docs/how-it-works.md) has the numbers
and formulas, and [Decisions](https://github.com/d3vn0mi/laststand/blob/main/docs/decisions.md)
says why it is built this way.

## Safety

Jobs run unattended, so what they can reach is limited:

- **No shell.** A job can read and search files, and an editing job can change them. It cannot run
  commands, not even your tests: laststand does that, if you say so.
- **Nothing outside its copy of the repository.** Reads and writes elsewhere are refused, and so are
  changes to `.git` and `.claude`.
- **No secret files.**
  [Files that usually hold secrets](https://github.com/d3vn0mi/laststand/blob/main/SECURITY.md#what-it-does-about-it),
  such as `.env*`, `*.pem`, `id_rsa` and `.npmrc`, are never read, nor included in the diff that a review job gets.
  This goes by name: a password in `settings.py` is as readable as the rest of that file.
- **Nothing of the repository's own runs.** Its Claude Code hooks, plugins and MCP servers are not
  started, and neither are its git hooks and the diff tools that its git settings name.

**Your tests are the exception.** They run the code of the repository and what a model has just written, with your
rights and your network, as if you had tried out a stranger's pull request. So laststand only ever runs the command that
the plan names, and only after you have said yes. It works in a copy, and variables that look like secrets are kept from
it. That helps against accidents. It is no sandbox: code that means harm can read your files and send them away. If you
would not run such a pull request on your machine, use `--no-test`, or a command that
[starts a container](https://github.com/d3vn0mi/laststand/blob/main/docs/how-it-works.md#tested).

The only other commands are those that list the targets of your own kinds of jobs. They run for `scan` and `plan` as
well. One that stands in your `config.toml` runs in every repository, so in a stranger's add `--no-config`.

Your own work is out of reach of the jobs:

- **Your checkout is never touched.** Jobs work in a git worktree in `~/.laststand`, made from your last
  commit. Your files, index, stash and branch stay exactly as they are, so you can go on working during a run.
- **All edits are commits on `laststand/<timestamp>`.** They skip your git hooks and commit signing, so run
  your own checks before you merge.
- **Failed work is set aside, not lost.** What a failed or interrupted job changed is saved as a patch next
  to the report, and files that git does not take are copied there. The same goes for work that fails your tests,
  or that has changed lines which another job has changed meanwhile. Ctrl-C ends a run just as cleanly, and so
  does closing the terminal on Linux and macOS.
- **Work that is not finished is not lost either.** If a job is stopped at its cap or by your usage limit, what it
  has done by then lands all the same if it is in one file and your tests vouch for it. It is marked as unfinished, and
  so is the work of a job that says itself that something is missing.
- **Without git, nothing is edited.** Outside a repository, or before its first commit, only jobs that write
  reports run.

And your budget has a limit that holds:

- **The question names the most a run can spend.** Each job is capped at four times its estimate, and at what
  is left. If nobody can say what a job has cost, its whole cap is booked. Only the response during which a
  cap is reached can go beyond it.
- **An outage, a usage limit or a rejected login stops the run**, and so does paid usage beyond your plan.
- **What a model proposes, you read first.** Jobs that `--smart` adds are shown with their full prompt.

What it does not do: it cannot tell you that a change is right. Tests only notice what they check, and a job can
change those too. Read the branch before you merge it, and before you push it. A CI workflow that a job has changed
may run as soon as it is on GitHub, with the rights of your repository.

[SECURITY.md](https://github.com/d3vn0mi/laststand/blob/main/SECURITY.md) lists what counts as a
vulnerability, and how to report one.

## Who pays

The plan and the question name who pays, because it may not be what you expect: with
`ANTHROPIC_API_KEY` set, Claude Code bills that API account, and the plan that is about to expire stays
untouched. `unset ANTHROPIC_API_KEY` to use your plan.

No job reads your own settings of Claude Code. So a key, a cloud or a gateway that is only named there, with `env` or
`apiKeyHelper`, neither pays nor sees any code. To use it, set the same in the environment, or
[give the jobs a file with it](https://github.com/d3vn0mi/laststand/blob/main/docs/how-it-works.md#sessions).

Without a command, laststand shows how much of your plan is used, when that resets, and what fits:

```text
$ laststand
paid by: your Claude max plan
  Current session: 39% used, resets today at 13:20, in 1 h 20 min. If it goes on like this, 47% will be lost then
  Current week (all models): 81% used, resets tomorrow at 09:00, in 21 h. If it goes on like this, 7% will be lost then

In the folder of a project, this uses some of what would be lost. It shows you the plan first, and asks:

  laststand run -b 2M --mode burn --deadline 79m

Claude does not say how many tokens you have left. So begin small, and look here again afterwards.
```

The numbers are those of the `/usage` screen in Claude Code, and asking for them is free. A run shows them too, before
it asks you. It does not begin once a limit is reached, and goes without a model whose own limit is.

**More than one plan?** `~/.laststand/config.toml` can say which login pays for which repositories, such as one for work
and one of your own. What you have named for one of them never goes through another one. Without a command, laststand
then shows all of them.
[Several logins](https://github.com/d3vn0mi/laststand/blob/main/docs/settings.md#several-logins) has the rules.

**Burn mode needs a deadline**, or it could use up on Tuesday what you need until Sunday. Take the reset, or the time
when you want to work yourself again. To set one for good, see
[Modes](https://github.com/d3vn0mi/laststand/blob/main/docs/settings.md#modes).

**Turn off paid usage beyond your plan first**, if you never want to pay for any. laststand stops the run as
soon as Claude Code reports that it has begun, but the response that crosses the line is paid for by then.

Dollar figures are estimates that Claude Code makes from API list prices. A plan is not billed per token.
Token budgets count input, output and cache writes in full, and cache reads at 10%. They are measured in tokens
of the strongest model you allow. A token of a cheaper model takes less, in proportion to its list price: Sonnet
half as much as Opus, Haiku a fortieth.

## Limits today

- Jobs see your last commit, and nothing else: no uncommitted changes, no submodules, and no files that git
  ignores, such as installed packages. Only the review job is shown what you have not committed yet.
- It sees how many percent of your plan are used, but nobody says how many tokens one is. So it cannot tell what share
  of your limit a budget is.
- It knows how the tests of common tools are run, in the folder that you name or in one above it. In a repository with
  several projects side by side, and in
  [some languages](https://github.com/d3vn0mi/laststand/blob/main/docs/how-it-works.md#languages), name the command
  yourself with `--test`.
- Several repositories take turns, so that takes longer than side by side.
- A repository has one login. Once that is used up, laststand does not go on with another plan of yours. Whether it may
  is [an open question](https://github.com/d3vn0mi/laststand/issues/10).
- What a job is worth is a rough score to rank jobs. Only what has become of earlier jobs is measured, so the first
  plans in a repository are the roughest.
- Messages are only in English. And nobody who uses a screen reader every day has told us yet how laststand sounds. See
  [Accessibility](https://github.com/d3vn0mi/laststand/blob/main/docs/accessibility.md).

## Neighbours

- **[sleepytoken](https://github.com/erkamyaman/sleepytoken)** reads your notes and past sessions, picks
  ideas you never got to, and has your agents build them overnight. laststand starts from the other end:
  your code, a budget you set, and a priced plan you approve before anything is spent.
- **[ccusage](https://github.com/ccusage/ccusage)** shows what you have used. It helps you decide what
  budget to give.
- **[claude-squad](https://github.com/smtg-ai/claude-squad)** lets you steer several agents side by side,
  yourself.
- **[sleepless-agent](https://github.com/context-machine-lab/sleepless-agent)** takes tasks from Slack,
  around the clock.

## FAQ

**May I use my plan for this?** laststand starts the `claude` command you installed, with your own login,
and never sees your credentials. Signed in with a plan, `claude -p`
[draws from that plan's limits](https://support.claude.com/en/articles/17154008-monthly-api-credits-for-max-ultra-and-team-plans).
Anthropic [says](https://code.claude.com/docs/en/legal-and-compliance) that those limits assume ordinary,
individual use, and it can change its rules. Read them, and use laststand for your own work. (Both pages
read on 2026-12-28.)

**May I use one plan for work, and one of my own?** "Useful for running multiple accounts side by side", says
[Claude Code's documentation](https://code.claude.com/docs/en/env-vars) about `CLAUDE_CONFIG_DIR`, and that is what
laststand uses for
[a login for each repository](https://github.com/d3vn0mi/laststand/blob/main/docs/settings.md#several-logins).
But the [Usage Policy](https://www.anthropic.com/legal/aup) does not allow anybody to create several accounts to
"circumvent product guardrails". Nobody has told us whether a usage limit is one of those, so laststand never changes to
another login because one is used up. We have found no page that says in so many words that one person may have two
plans, and none that forbids it. (Read on 2026-12-29.)

**What leaves my machine?** Jobs are Claude Code sessions, so what they read goes where Claude Code sends
it. laststand makes no network calls of its own and collects nothing.

**How do I undo a run?** Delete its branch: `git branch -D laststand/<timestamp>`. Nothing else in your
repository has changed.

**What is left of old runs?** Their branches, and in `~/.laststand/repos/` their reports and patches. `laststand clean`
lists all of that, asks, and removes it. Work that is in no other branch stays, and so do the files of the last week,
unless you add `--all`: see [Cleaning up](https://github.com/d3vn0mi/laststand/blob/main/docs/how-it-works.md#cleaning-up).

**Does it work with other agents?** Not yet. Only one function knows how to start Claude Code, so an adapter
is a welcome contribution: please open an issue first.

**Is there a laststand coin?** No, and there never will be. Tokens here are what language models read and
write.

## Contributing

Bug reports, ideas and pull requests are welcome, and so are new kinds of jobs.
[CONTRIBUTING.md](https://github.com/d3vn0mi/laststand/blob/main/CONTRIBUTING.md) shows how to set up a
clone and how to test a change without spending a token. Questions fit in
[Discussions](https://github.com/d3vn0mi/laststand/discussions). Everyone who takes part follows the
[Code of Conduct](https://github.com/d3vn0mi/laststand/blob/main/CODE_OF_CONDUCT.md).

## Author

laststand is written by **[d3vn0mi](https://github.com/d3vn0mi)** and released under the
[MIT licence](https://github.com/d3vn0mi/laststand/blob/main/LICENSE).

It is an independent project: Anthropic did not make it, and does not endorse or support it.
