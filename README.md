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
- **You approve a priced plan.** Each job is listed with its model, its expected cost and what it
  should be worth. A job that is not listed never runs.
- **It picks the best set, not the first one.** An optimiser chooses which jobs to run, and on which
  model, so that the budget buys as much as it can. It plans again after every job, with the real spend.
- **Your files stay as they are.** Jobs work on a copy of your last commit, and their edits become commits
  on a branch of their own. They have no shell, and nothing is merged or pushed.

**Status:** 0.1. It works on one repository at a time and runs one job after the other. Nothing checks
the work yet, so read it before you merge. The next release brings parallel jobs, and a gate that lets
only tested work through: see the [roadmap](https://github.com/d3vn0mi/laststand/blob/main/ROADMAP.md).

[![CI](https://github.com/d3vn0mi/laststand/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/d3vn0mi/laststand/actions/workflows/ci.yml)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-blue.svg)](https://github.com/d3vn0mi/laststand/blob/main/LICENSE)
[![Python: 3.11 or later](https://img.shields.io/badge/python-%3E%3D3.11-3776AB.svg)](https://github.com/d3vn0mi/laststand/blob/main/pyproject.toml)

[Install](#install) ·
[Quick start](#quick-start) ·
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
pipx install git+https://github.com/d3vn0mi/laststand@v0.1.1
# or
uv tool install git+https://github.com/d3vn0mi/laststand@v0.1.1
```

## Quick start

```sh
cd your-repository
laststand scan                                                 # free: what could be done here
laststand plan -b 2M -g "tests and bug fixes"                  # free: what 2M tokens would buy
laststand run  -b 2M -g "tests and bug fixes" --deadline 45m   # shows the plan, asks, then spends
```

This is a real run with a budget of five cents, on a small demo project with a few bugs planted in it
(shortened):

```text
$ laststand run -b '$0.05' -g "tests and bug fixes" --models haiku --deadline 6m
budget $0.050 | mode burn | reserve 5% | goal: tests and bug fixes
paid by: your Claude plan
dollar figures are estimates at API list prices; a Claude plan is not billed per token

 #  job                                            model    est tok   est $  value     value/$
 1  Bug hunt in bookshop/orders.py                 haiku       7.7k   0.002    121     63000.0
 2  Write tests for bookshop/orders.py             haiku      11.8k   0.003    115     39050.8
 3  Write tests for bookshop/stock.py              haiku      11.4k   0.003     94     32868.9
    ...
Spend up to $0.048 now, paid by your Claude plan? [y/N] y

> [1] Bug hunt in bookshop/orders.py  (haiku, est 7.7k tok, $0.050 left)
  ok (committed): 12.1k tok, $0.002, 12s
> [2] Write tests for bookshop/orders.py  (haiku, est 18.5k tok, $0.048 left)
  ok (committed): 21.7k tok, $0.006, 29s
    ...
done: 11/11 jobs ok | spent $0.045 of $0.050 (90%) | nothing left that fits the remaining budget
changes on branch laststand/20261228-020637  (git diff HEAD...laststand/20261228-020637)
```

Four minutes later the branch held eight commits: 95 tests, all passing, fixes for every planted bug, a
README and a CI workflow. Two more jobs wrote a security audit and a code review.

| You want to | Run |
|---|---|
| Use up what is about to expire | `laststand run -b 2M --deadline 2h` |
| Make the last of a budget count | `laststand run -b 300k --mode conserve -g "release on Friday"` |
| Get a question answered | `laststand run -b 300k -t "Compare three ways to rate limit our API"` |
| Get your own change made | `laststand run -b 500k -w "Port the config loader to TOML"` |
| Try everything without spending | `laststand run -b 2M --executor mock -y` |

## Options

| Option | Meaning |
|---|---|
| `-b`, `--budget` | `2M` or `500k` are tokens. For dollars use `'$5'`, `'5$'` or `5usd`. Quote amounts containing `$` or spaces. |
| `-g`, `--goal` | What a good outcome looks like, in a few English words. Jobs that match are worth up to 3 times more. |
| `--mode burn` | The default, for a budget that expires: use all but 5% of it. |
| `--mode conserve` | For a budget that runs low: keep 20%, and buy only the jobs and models with above-median value for their cost. |
| `-t`, `--task` | One more job that writes a report. Repeatable. |
| `-w`, `--write-task` | One more job that may edit the repository. Repeatable. |
| `--models` | The models it may choose from. Default: `haiku,sonnet,opus`. |
| `--smart` | A cheap model scores every job against your goal and may propose more. Costs at most 3% of the budget (or $0.05 if that is more), and never more than a quarter of it. |
| `--deadline` | Be done after this long (`45m`, `2h`). No job starts that would probably need longer, and one that still runs is stopped. |
| `--task-timeout` | Stop a single job after this long. Default: `15m`. |
| `--executor mock` | Go through the whole run with invented results. Spends nothing, and changes nothing in the repository. |
| `-y`, `--yes` | Do not ask before spending. |

Exit codes: `0` the run delivered something, `1` it delivered nothing or an outage, a limit or a crash
stopped it, `2` it did not start, `130` you interrupted it.

## How it decides

1. **Scan.** It reads the repository on your machine, without a model: file sizes, how often files
   change, TODO markers, source files without tests, a missing README or CI, dependency manifests.
2. **Build jobs.** Write tests, resolve TODOs, hunt bugs, simplify, write the README or a CI workflow,
   audit security and dependencies, review recent changes, map the architecture, and your own jobs.
3. **Price them.** The cost of a job comes from the size of what it works on. What it is worth comes from
   its kind, from what the scan found, and from your goal. A weaker model is cheaper and worth less.
4. **Optimise.** It solves a knapsack problem: at most one model per job, the highest total worth, a
   total cost that fits the budget.
5. **Run and plan again.** The best value for its cost goes first. After each job it corrects its
   estimates with the real spend, and optimises again for what is left.
6. **Learn.** Real costs are kept in `~/.laststand/history.jsonl` and correct the next plan.

[How it works](https://github.com/d3vn0mi/laststand/blob/main/docs/how-it-works.md) has the numbers
and formulas, and [Decisions](https://github.com/d3vn0mi/laststand/blob/main/docs/decisions.md)
says why it is built this way.

## Safety

Jobs run unattended, so what they can reach is limited:

- **No shell.** A job can read and search files, and an editing job can change them. It cannot run
  commands, so it cannot run your tests either.
- **Nothing outside its copy of the repository.** Reads and writes elsewhere are refused, and so are
  changes to `.git` and `.claude`.
- **No secret files.** `.env*`, `*.pem` and `*.key` are never read, nor included in the diff that a review
  job gets. This goes by name: a password in `settings.py` is as readable as the rest of that file.
- **Nothing of the repository's own runs.** Its Claude Code hooks, plugins and MCP servers are not
  started, and neither are its git hooks and the diff tools that its git settings name.

Your own work is out of reach:

- **Your checkout is never touched.** Jobs work in a git worktree in `~/.laststand`, made from your last
  commit. Your files, index, stash and branch stay exactly as they are, so you can go on working during a run.
- **All edits are commits on `laststand/<timestamp>`.** They skip your git hooks and commit signing, so run
  your own checks before you merge.
- **Failed work is set aside, not lost.** What a failed or interrupted job changed is saved as a patch next
  to the report, and files that git does not take are copied there. Ctrl-C ends a run just as cleanly, and so
  does closing the terminal on Linux and macOS.
- **Without git, nothing is edited.** Outside a repository, or before its first commit, only jobs that write
  reports run.

And your budget has a limit that holds:

- **The question names the most a run can spend.** Each job is capped at four times its estimate, and at what
  is left. If nobody can say what a job has cost, its whole cap is booked. Only the response during which a
  cap is reached can go beyond it.
- **An outage, a usage limit or a rejected login stops the run**, and so does paid usage beyond your plan.
- **What a model proposes, you read first.** Jobs that `--smart` adds are shown with their full prompt.

What it does not do: it cannot tell you that a change is right. Read the branch before you merge it, and
before you push it. A CI workflow that a job has changed may run as soon as it is on GitHub, with the
rights of your repository.

[SECURITY.md](https://github.com/d3vn0mi/laststand/blob/main/SECURITY.md) lists what counts as a
vulnerability, and how to report one.

## Who pays

The plan and the question name who pays, because it may not be what you expect: with
`ANTHROPIC_API_KEY` set, Claude Code bills that API account, and the plan that is about to expire stays
untouched. `unset ANTHROPIC_API_KEY` to use your plan.

**Turn off paid usage beyond your plan first**, if you never want to pay for any. laststand stops the run as
soon as Claude Code reports that it has begun, but the response that crosses the line is paid for by then. How
much of your plan's limit is left, laststand cannot tell yet.

Dollar figures are estimates that Claude Code makes from API list prices. A plan is not billed per token.
Token budgets count input, output and cache writes in full, and cache reads at 10%. They are measured in tokens
of the strongest model you allow. A token of a cheaper model takes less, in proportion to its list price: Sonnet
half as much as Opus, Haiku a fortieth.

## Limits today

- Jobs run one after the other, so a short deadline leaves budget unused.
- Jobs see your last commit, and nothing else: no uncommitted changes, no submodules, and no files that git
  ignores, such as installed packages. Only the review job is shown what you have not committed yet.
- It does not see how much of your plan's limit is left. See [Who pays](#who-pays).
- Nothing runs your tests on the result.
- What a job is worth is a rough score to rank jobs, not a measurement.
- The plan is a wide table, which is hard to use with a screen reader or a narrow terminal. See
  [Accessibility](https://github.com/d3vn0mi/laststand/blob/main/docs/accessibility.md).

Each of these has a place on the [roadmap](https://github.com/d3vn0mi/laststand/blob/main/ROADMAP.md).

## Neighbours

- **[sleepytoken](https://github.com/erkamyaman/sleepytoken)** reads your notes and past sessions, picks
  ideas you never got to, and has your agents build them overnight. laststand starts from the other end:
  one repository, a budget you set, and a priced plan you approve before anything is spent.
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

**What leaves my machine?** Jobs are Claude Code sessions, so what they read goes where Claude Code sends
it. laststand makes no network calls of its own and collects nothing.

**How do I undo a run?** Delete its branch: `git branch -D laststand/<timestamp>`. Nothing else in your
repository has changed. Reports are in `~/.laststand/repos/`.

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
