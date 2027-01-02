# How it works

This page explains the model behind the plan, with its numbers.

## What a token is here

A *billable* token is an input token, an output token or a token written to the prompt cache. A token read
from the cache counts as a tenth. Sessions of Claude Code are mostly cache reads, so counting them in full
would make every job look several times bigger than it is.

A **token budget** is measured in tokens of the strongest model you allow. A token of another model takes less
from it, in proportion to the list price: next to Opus, a Sonnet token counts half and a Haiku token a fortieth.
Dearer models use up the limits of a plan faster. Anthropic does not publish how much faster, so the price has to
stand in for it. A plan for a token budget shows both numbers, the tokens of a job and what they count as.

This way the optimiser weighs price against quality in both kinds of budget: a big budget buys Opus for
everything, a small one keeps it for the jobs where it matters most.

## What is left of your plan

`laststand` alone and the question before a run show the limits of your Claude plan, as the `/usage` screen of Claude
Code does. For that, laststand asks the installed `claude` for a report. It costs nothing, but takes a few seconds, so
`scan` and `plan` do without. Only Claude Code 2.1.273 and later give one, and they call it experimental. Without it,
laststand says that it does not know, and goes on.

What it says about the end is arithmetic. If 39% of a session are used after 3 h 40 min of its 5 hours, it will be 53%
after all of them, and 47% are lost. The same goes for the 7 days of a week. In the first tenth of either, it is too
early to say. Other limits have no forecast, because nobody says how long they are.

`laststand` proposes a command that fits. It is one in burn mode only if some of the week would be lost. What a session
leaves over can still be used later in the week, so that alone is no reason. Its deadline is the next reset, or 2 hours
if that is further away. It never goes beyond the end of the week.

| Before a run | What happens |
|---|---|
| A limit of all models is reached | No run starts, exit code 2 |
| A limit of one model is reached | The run goes without that model. If there is no other, it does not start |
| In burn mode, a limit resets before the deadline | A note says so: what runs after that uses up the next one |

Nobody says how many tokens a percent is. So laststand cannot tell what share of your limit a budget will take. A small
run shows it: look at the numbers again afterwards.

## Jobs

The scan reads the repository without a model, up to 20,000 source files. Inside git it goes by your last
commit, because that is what jobs work on. Ignored files, and files that you have changed since, never become
targets. Each finding turns into a job:

| Kind | Edits | One job per | Worth | Cost: tokens per start | plus, per token of the target |
|---|---|---|---|---|---|
| `tests` | yes | source file of 20 lines or more [without a test](#languages) | 60 | 21,000 | 9.5 |
| `todo` | yes | source file with TODO, FIXME, HACK or XXX | 45 | 6,000 | 4.0 |
| `bughunt` | yes | busy source file of 50 lines or more | 70 | 18,000 | 4.2 |
| `refactor` | yes | source file of 300 lines or more | 30 | 6,000 | 7.5 |
| `docs` | yes | repository | 40 | 29,000 | 2.2 |
| `ci` | yes | repository without CI | 35 | 6,000 | 0.15 |
| `security` | no | repository | 65 | 18,000 | 1.1 |
| `deps` | no | repository with a dependency manifest | 30 | 6,000 | 1.0 |
| `review` | no | uncommitted changes, or else up to 10 commits: those since the last review | 55 | 14,000 | 2.2 |
| `commits` | no | run that makes commits: [a review of them](#reviewed) | 80 | 19,000 | 2.2 |
| `arch` | no | repository with 5 source files or more | 35 | 25,000 | 0.7 |
| `custom` | your choice | `--task` or `--write-task` | 80 | 10,000 | 1.0 |

The costs go by 52 real jobs in four repositories, on 2026-12-29 and 2026-12-30, most of them with Haiku 5.5. None of
them has used twice as much. But four were cut off at their caps, and nobody knows what those would have needed. They
are only the starting point: see [Learning](#learning).

[Settings](settings.md) can put files off limits, leave out kinds of jobs, and add file types that count as source.
They can also change the numbers in this table, and describe [kinds of your own](jobs.md).

There are at most five jobs of a kind at first, fewer for `bughunt` and `refactor`. In burn mode the scan
goes further down the list until there is enough work for the whole budget.

## Languages

Whether a file is source goes by its ending. These languages are known, and laststand can do more in some than in
others:

| Language | It finds [the command for the tests](#tested) | Work can be [*verified*](#tested) |
|---|---|---|
| C#, Go, Java, JavaScript, Kotlin, PHP, Python, Ruby, Rust, Scala, Svelte, Swift, TypeScript, Vue | yes | yes |
| C, C++, Dart, Elixir, Lua, Perl, shell | no | yes |
| Astro, Groovy | yes | no |
| Clojure, Erlang, F#, Gleam, Haskell, Julia, MATLAB, Objective-C, OCaml, PowerShell, R, Solidity, Zig | no | no |

Where it does not find the command, name it with `--test`. A `Makefile` with a target called `test` helps as well.
Work that cannot be *verified* still has to pass your tests. But whether they look at it, laststand cannot tell. It
would have to break the file on purpose, and only does that if somebody knows what happens then.

Shell scripts are those for sh, bash, zsh and ksh. `code` in the [settings](settings.md) adds other file types. They
count like the languages in the last row. Two are left out on purpose: GDScript (`.gd`), because Godot projects also
have the add-ons of others in them, and Visual Basic (`.vb`), where many files are written by a form designer.

**Whether a file has a test goes by the names.** `cart_test.exs`, `Cart.Tests.ps1` and `TestCart.java` are about a file
called `cart`, and so is each `cart` in a folder such as `tests` or `spec`. Upper and lower case do not matter, nor what
is between the words: `user-agent.spec.ts` is about `UserAgent.vue`. In Rust, Zig and Erlang a test can also be in the
file itself.

One `test_utils.py` counts for every `utils.py` in the repository, and parts of a name count as well:
`test_api_client.py` is also about `api.py` and `client.py`. So laststand misses some files that nothing tests. That
costs less than to pay for tests that are there already.

No job writes tests for files that only set up tools or declare types, such as `vite.config.ts`, `build.zig` or
`types.d.ts`. Files with the ending `.exs` only count if they are tests. In Elixir all others are scripts, such as
migrations, and no job is about those.

## Done before

A run does not buy what an earlier one has already done. A job is not offered again

- **while its work waits for you**: the branch of that run is still there, and none of yours has the work. No other
  built-in job edits the files that it has changed either, or you could end up with two branches that do not fit
  together.
- **as long as little has changed**: at most a tenth of the lines that the job looks at. For a bug hunt these are the
  lines of one file, and for a security audit those of all source files. A dependency audit comes back as soon as one
  line of a manifest has changed. What the run itself has changed does not count.

The second rule also goes for work that you have thrown away, since it would probably come out the same. What you ask
for with `--task` or `--write-task` is always offered. So are jobs that have failed or were parked. One that never gets
done costs something each time, and can keep others from their turn: then [leave it out](settings.md#which-jobs) by its
id.

A job that is [not finished](#tested) is offered again once you have taken over what it has done, or have thrown it
away. So a `tests` job can come back although some of its tests are there by then. It may not if you have changed those
while taking them over: then they could just as well be yours.

What `--smart` proposes is not compared with earlier runs. The review of recent commits only covers those that have
arrived since the last one, up to ten, and not those of the run itself, which has reviewed them. It leaves out folders
that [another login](settings.md#several-logins) is there for. If their diff has more than 200,000 characters, it only
gets the beginning, with the newest commits, and is asked to say what it has seen. A file with a new name is a new file.

A job of [your own kinds](jobs.md) looks at the file that its line names. If it names none, the job is done for good,
until the line says something else. One without a line is about the whole repository.

`laststand scan` lists what is not offered, with the reason. `plan` and `run` say how much that is. With `--again`, none
of these reasons counts.

laststand knows all this from the records of the last 20 runs, and from git. So it remembers nothing outside of a git
repository. If git cannot tell what has changed, for example because you have rewritten the history, the job is offered.
Each folder of a repository that you name has a memory of its own. Mock runs do not count, and neither do runs of 0.1,
or those in which no job was started or all have failed. To make it forget, delete the `run-*.json` [files](#files).

## What a job is worth

```text
worth = worth of its kind x signal x goal x 0.85^n x quality^difficulty x results
```

- **Signal** comes from the scan, from about 0.6 to 1.6. A file that is long and changes often scores high,
  as do many TODO markers or a missing README.
- **Goal** is 1 if your `--goal` does not match the kind, 2 or 3 if one or more of its keywords do. The
  keywords are English. With `--smart` a model gives each job a score from 0 to 100 instead.
- **n** is the number of better jobs of the same kind already in the plan: the tenth test file is worth less
  than the first. Your own jobs are exempt.
- **Quality** is 1 for Opus, 0.85 for Sonnet and 0.6 for Haiku. **Difficulty** says how much a weaker model
  hurts, from 0.5 for a README to 2 for a bug hunt.
- **Results** say how such jobs have gone in this repository: `(good + 1.5) / (good + bad + 2) / 0.75`, for the last 20
  of the same kind and model, or of the same kind if there is none with this model. That makes 1 as long as nothing is
  known, 1.2 after four good ones and 0.3 after four bad ones.

A job was **good** if its work is *verified*, and **bad** if your tests fail with it, or if it has changed a file that
is off limits. Once you have decided, only that counts: it was good if you have taken the work over, and bad if you have
deleted the branch without that. Everything else says nothing about other jobs: work that nobody has judged yet, that is
not finished, or that was parked for another reason, jobs that have found nothing to change, and reports.

You have taken work over if a branch of yours, or one of a remote, has its commit, or one that leaves a file of it
exactly as the job or the whole run has left it. After a merge that is always so, and mostly after a rebase, a squash or
a cherry-pick. But if you have changed the same files as well, these can leave all of them in a state that the run has
never seen. Then nobody can tell whether the work is in there, and it counts neither way.

The result ranks jobs against each other. It is not money. `laststand plan --why` shows all these numbers for each job.

## Choosing

Each job has one option per allowed model, with a cost and a worth. Choosing at most one option per job, for
the highest total worth within the budget, is a multiple-choice knapsack problem. laststand solves it with
dynamic programming over 2,000 steps of the budget. Costs are rounded up to a step, so the plan never passes
the budget.

- **Burn mode** keeps 5% of the budget in reserve and allows every option. Jobs that do not fit go on a
  *standby* list, for the money left over when jobs cost less than planned. Their lines in the plan begin with that
  word. It needs a deadline.
- **Night mode** is burn mode with 10% in reserve, two jobs at a time, and an end after 7 hours.
- **Conserve mode** keeps 20%, has no standby list, and only allows options whose worth per cost is at least
  that of the median job's best option. A job you asked for always keeps its best option.

**At most 15 commits per run**, or as many as `--max-commits` says, because somebody has to review them. If the budget
would buy more, the editing jobs that are worth most stay in the plan. What the others would have cost goes to better
models and to jobs that only read. The others are on standby, because a job that changes nothing, or whose work does not
land, does not count. Jobs from `--write-task` always stay, but they count.

## Running

Your own jobs come first, then the job with the best worth per cost. Up to four run at a time, or as many as
`--jobs` says. After each job its real cost is booked, the estimates are corrected, and the rest is chosen again
for what is left. This can move a job, skip it or change its model. It can never add a job that you did not see.

With a deadline, no job starts that would probably end after it. The time comes from the tokens per second of
earlier jobs, see [Learning](#learning). The clock starts when you say yes to the plan. With `--yes` it starts at once,
so it covers all that comes before the first job as well.

| What happens | What is booked |
|---|---|
| The job ends, well or badly | What Claude Code reports |
| laststand stops it: its cap, `--task-timeout`, the deadline, or you | What it really used |
| It ends without saying what it has used | Its cap, the most it can have cost |
| Paid usage beyond your plan begins | What it really used, and the run stops. A job that was done anyway still counts |
| An outage, a usage limit, a rejected login | What it really used, mostly nothing, and the run stops |

The cap of a job is between two and four times its estimate, or what is left above the reserve if that is less.
All caps of the jobs at work together never exceed what is left above the reserve. So towards the end a job may
have to wait until others have given back what they did not need.

laststand reads the events of the sessions while they run. They carry the exact usage of every response, so a job
passes its cap in a token budget by one response at most. Dollar caps are left to Claude Code, which checks them
after each response too.

To stop a session, laststand interrupts it, which makes Claude Code report its totals and end. If it has not ended
ten seconds later, it is killed. Windows has no way to interrupt another program like that, so there it is killed
at once, and the usage seen so far is booked at list price. A session whose last response is complete is not
interrupted: it is paid for, and gets those ten seconds to hand over its result.

Ctrl-C stops all sessions in this way, keeps what they have done so far, and writes the report. So do `kill` and a
closed terminal. It can take some seconds. If git hangs meanwhile, for example because a filter in your git settings
never answers, it gets ten seconds as well, and less each time you press Ctrl-C again. With a deadline it gets until
then, but at least half a minute. The work that it should have committed is then kept as files.

### In a copy

Jobs never work in your checkout. A run makes a git worktree of your last commit in `~/.laststand`, one for each job
that runs at the same time. Before each job it is reset to the newest commit of the run, without a trace of the job
before. There is one run at a time per repository; a second one is refused.

- What an editing job has changed is committed in there. The branch `laststand/<timestamp>` is created with the
  first commit and moves along with each new one.
- What a failed or interrupted job has changed is saved as a patch. `git apply` puts it into your checkout.
- What git does not take is copied to a folder next to the report: files that the repository ignores, files in the
  folder of a submodule, and files that git refuses. The status of the job names them. If even that fails, for example
  because the disk is full, the copy itself stays, the status says where it is, and the next run tries again.
- The review job starts from your commit instead of the run's. If you have uncommitted changes, their diff is part
  of its prompt, including new files.
- A sparse checkout is sparse in the copy as well. In a partial clone git is not allowed to fetch what is missing, so
  the review of recent commits covers less, or is not offered.

At the end the worktrees are removed. If laststand itself is killed, or on Windows the window is closed, it cannot
clean up any more. The sessions it had started go on until they are done, or until Claude Code stops them at their
caps in dollars. Your checkout is still untouched, and finished jobs are on the branch. What the others had changed is
saved by the next run when it starts, as patches, and it says so. At its end it removes the copies that were left. If a
session is still at work in one of them by then, the rest of what that one does is lost. If you have cloned the
repository again meanwhile, git does not know the old copies any more. Then they stay, and the run says where they are.

### Side by side

Two jobs that may edit never work on the same file at the same time. The built-in jobs are about one file each, and
wait until another one on that file has ended. A job that may edit but names no file, such as one that you have typed
or that `--smart` has proposed, could change any of them, so no other editing job runs beside it. While a repository
has no tests in a language, only one job at a time writes some in it, because the first one decides how they are set
up, in `package.json` for example. JavaScript and TypeScript count as one language here, and so do those of the JVM.
After that, only those for files of the same name wait for each other: the tests of `api/utils.py` and `web/utils.py`
could end up in one file. Jobs that only read never have to wait for any of these.

Still, a job can change more than the file it is about. When it is done, laststand puts its changes together with what
others have committed meanwhile, file by file and line by line, as `git merge` would. If two of them have changed the
same lines, the second one is parked: its changes are saved as a patch, and the run goes on. The same happens if both
have changed a file that must not be merged according to `.gitattributes`, such as a lock file.

More jobs at a time are not always faster. Each one is a process of Claude Code that takes about 200 MB of memory,
and together they reach the limits of your plan sooner. With one job at a time, each is planned with the real cost of
the one before, which is why conserve mode does that.

### Tested

laststand runs your tests in a copy of the repository that is only for this. It looks for the command in the folder that
you name and then in those above it, up to the top of the repository. Those above only count for the languages of your
folder. The first one that fits is taken:

| Your last commit has | The command |
|---|---|
| a `Makefile` with a target called `test` | `make test`, and nothing else |
| a `package.json` with a script called `test` | `npm test`, or the same with `pnpm`, `yarn` or `bun`, if there is a lock file of theirs |
| a `composer.json` with a script called `test` | `composer test` |
| tests in Python, such as `test_a.py` or `a_test.py` | `python -m pytest`. If nothing mentions pytest: `python -m unittest`, or `python manage.py test` for Django |
| tests in Go, Rust, Java, Kotlin, Scala, Groovy, Swift, C#, PHP or Ruby, and the file that their usual tool needs | `go test ./...`, `cargo test`, `mvn test`, `gradle test`, `sbt test`, `swift test`, `dotnet test`, `php vendor/bin/phpunit`, `bundle exec rspec` or `bundle exec rake test`. A wrapper such as `./gradlew` comes first |

If several fit, as in a project with two languages, they run one after the other: `npm test && go test ./...`. Python
gets `uv run` in front if there is a `uv.lock` and no virtual environment.

This goes by the files alone. Nothing is started to find out, and none of the repository's text gets into the command,
except the name of a folder. `scan` and `plan` name it. Below that they show what `npm test` or `make test` stands for,
with a `|` in front of each line: that is what the repository says, and not laststand. If there are tests, but nothing
here fits, they say that. With `--yes` nobody sees any of this before the run. So it does not start then, but ends with
exit code 2, until you add `--test` or `--no-test`.

`--test` names the command yourself, such as `make check` or `npm run lint && npm test`. It has to fit on one line.
laststand gives it to `sh`, or to `cmd` on Windows.

**First the tests have to prove themselves**, before any job starts. (With `--smart`, a model has been asked by then.)
They must pass on your last commit, within the time that `--task-timeout` sets. Then laststand breaks the source files
in that copy, and they must fail. If they pass all the same, they cannot tell good work from bad. Often they look at an
installed version of the project, and not at the files next to them. In both cases no job starts: the run ends with exit
code 2, the last lines that the tests have printed, and a hint.

The tests themselves stay whole, and so does what commonly decides how they are run, or is named in your command:
without that, any tests would fail. laststand does not know what a Makefile starts. If a script there hides that the
tests have failed, nobody notices.

For your tests this is as if somebody had made a typing error in every file. Most just fail. A careless script could go
on, and delete `"$folder"/*` although nobody has set `$folder`. So laststand breaks scripts for `sh`, bash, zsh, ksh and
Perl in a way that also ends the script which loads them. Scripts for fish, csh or PowerShell go on whatever stands in
there, so it never breaks those, nor files in [other languages](#languages) where nobody knows that. Work on such files
is only ever *unverified*. `set -eu` at the beginning of your own scripts helps in all the other cases.

**Then each editing job is put to the test**, one after the other: its work on top of all that has landed before. So
the tests always see everything together. Two jobs can each pass them alone, and fail them together.

| The tests | The work |
|---|---|
| pass | lands on the branch, as *verified* or *unverified* (see below) |
| fail | is *parked*: kept as a patch next to the report. The status names the first thing that has failed, and says where to find what the tests have printed |
| take more than three times as long as usual, plus a minute, or print more than 100 MB | is parked too |
| are cut off by the deadline, by Ctrl-C or by a crash | is parked too, without a result |
| cannot be run at all, not even in a new copy, for example because the disk is full | is parked without a result, and no other editing job starts |

Other jobs go on meanwhile, but none on the same file. With a deadline, an editing job only starts if there is time left
for its tests as well.

**Work that is not finished is tested as well.** A job can be stopped at its cap or by your usage limit, and what it
has done by then is paid for. It lands as *unfinished* if it has changed a single file, and your tests show that they
look at that one: they pass with it, and fail once it is broken. In a second file there could be half a change that no
test notices. Only tests may come along, if nothing was taken out of those that you had, and files in which no line has
changed, such as new ones that are empty. All code in a folder such as `tests`, `spec` or `testing` counts as tests.

The status says what has stopped the job, and the title of the commit ends with `(unfinished)`. See whether it makes
sense without the rest, because your tests only notice what they check. Each editing job is told that it can be stopped
at any time: it should begin with what matters most, and finish each change before the next one.

All other work of jobs that were stopped is kept as a patch, and the status says what the tests have found. After the
deadline or Ctrl-C they do not run any more: what they have not looked at by then stays a patch.

**A job can also end by itself before all is done.** Claude Code tells a session what is left of its budget in dollars,
and some stop in time. So each editing job is asked to begin its answer with `UNFINISHED:` in that case, and to say what
is still to do. No change was cut off there, so its work lands by the same rules as finished work. But what would be
*verified* counts as *unfinished*, and if it is *unverified* or parked, the status says both. A job that has changed
nothing by then has failed. laststand knows this only from the job itself: if its answer does not say so, it counts as
finished. A model can also write that line without need. One had finished a README, and only wanted to say that it had
not run the tests. Then the job is offered again once you have taken its work over, and `--skip` with its id leaves it
out.

After two failures in a row laststand also runs the tests without any new work. If they fail then too, it is not the
jobs' fault. Maybe a server is down that they need. No other editing job starts then, because its work could not land.

**Verified means two things: your tests pass with this work, and they fail once the code that it has changed is
broken.** For that, laststand runs them a second time. So at least one of them looks at that code, or at a part of it if
the job has changed several files. All other work that lands is *unverified*, and its status says why:

- The tests pass all the same. They never look at that code. Or the job has only written tests, and nothing runs them.
- laststand cannot tell. The job has changed something else than code, such as a README or a CI workflow, or it has only
  removed code. Or there was no time left for the second run.
- The job has changed what judges it: it has taken lines out of existing tests, or has changed a file that your command
  names, or one that commonly decides how they are run, such as `package.json` or `conftest.py`. There are more such
  files than any list has, so do not rely on this one.

Even *verified* does not say that the work is right: no test checks everything. In a compiled language it says less
than elsewhere, because broken code already fails to compile, whether a test looks at it or not.

**What the copy contains.** Your last commit with the work of the jobs. Of the files that git ignores, only
installed dependencies are copied there: `node_modules` next to a `package.json`, `vendor` next to a `composer.json`,
and `vendor/bundle` and `.bundle` next to a `Gemfile`. What the tests leave behind is removed before the next job,
except for folders in which tools keep their results to save time, such as `target`, `build` or `node_modules`. Those
stay as long as the tests pass. After tests that had to be stopped, the next ones get a new copy. If your tests need
anything else that git ignores, let the command make it: `--test 'cp ~/shop/test.ini . && make test'`.

**What it shares with your checkout.** The copy is a git worktree. So it has the same branches, tags, stashes, settings
and remotes, and a test that changes those with git changes yours.

**Python projects** use the virtual environment in `.venv` or `venv` of your checkout, if there is one and git does not
track it, or else the `python` that your terminal would use. It is the same one and not a copy, so what a test installs
there stays. Python finds the project in the copy first, even if it is installed with `pip install -e`. The same goes
for the other packages of a workspace, as `uv sync` installs them. The command must not install the project itself: that
would lead your own environment to the copy, which is deleted at the end. If it does so anyway, no job starts, and you
have to install your checkout there again. And if the project has a module at the top that is named like one of Python's
own, such as `types.py`, Python looks there last, as it does without laststand.

**Variables.** The command gets your environment, without variables that look like secrets: those with a name such as
`..._TOKEN`, `..._KEY` or `..._PASSWORD`, those with a password in their value, as in
`postgres://me:password@localhost`, and all that begin with `ANTHROPIC`, `CLAUDE` or `LASTSTAND`. If the tests need
one, let the command read it from a file: `--test '. ~/shop/test.env && npm test'`. Do not write it into the command.
That is part of the plan and the report, and each editing job is told about it, so it also goes to Anthropic. `CI=true`
is set, because some test runners wait for more changes otherwise.

**Commands that list jobs** get such a copy, too, and the same variables. Only Python does not look into the copy by
itself: see [Your own kinds of jobs](jobs.md#commands).

**It is not a sandbox.** The tests run what a model has just written, with your rights and your network. If that is too
much for a repository, let the command start a container which gets nothing but the copy:

```sh
laststand run -b 2M --deadline 2h --test 'docker run --rm --init --network none -u "$(id -u):$(id -g)" -v "$PWD":/src -w /src node:22 npm test'
```

`-u` lets laststand delete what the tests leave behind. `--init` lets it stop them. Tests that ignore this go on in
their container until they are done, but nothing uses that copy any more. git does not work in there, because the
history of your repository is not part of the copy. If the program that starts the container is written in Python, as
`podman-compose` is, put `env -u PYTHONPATH` in front: it would load modules from the copy otherwise.

On Windows, links between packages in `node_modules` are not copied, and a program that the tests leave running is not
ended.

### Reviewed

The last job reviews the commits of the run. It starts once all editing is over, and before any other reports that are
left. It gets the title of each commit, what the tests have said about it, and the whole diff, up to 200,000
characters. Of files that may hold secrets, it only gets the names. It says for each commit whether to keep it, to look
at it or to drop it, and why. Of work that is not finished, it also says whether it makes sense without the rest. That
is the best place to start reading. So the report of the run begins with it, and the last lines of the run lead to it,
unless it was cut off.

It only reads. Nothing is taken back because of what it says: it is a model too, and can be wrong in both directions.

It has to be worth its price like any other job, and there has to be something to review: if the budget is too small for
both, it buys the editing job. If the review is in the plan, the others leave it the money that it will probably need,
and the time as well if there is a deadline. How much there really is to review is only known when it starts, so its
price can still change then. If too little is left, it is skipped, and the report says so.

## Several repositories

`scan`, `plan`, `run` and `clean` take the folders of several repositories, such as `~/code/*/` for all in `~/code`.
This is a plan for three small ones (shortened):

```text
$ laststand plan ~/code/shop ~/code/site ~/code/tools ~/code/notes -b 300k --deadline 2h
plan: 26 jobs in 3 repositories, for 284.5k tokens of the 285.0k tokens that it may spend (100%), one repository after the other, in about 6 min
budget: 300.0k tokens, 5% of it in reserve, mode burn, done in 2 h at most
    ...
repository 1 of 3: ~/code/tools
plan: 8 of 9 jobs, for 92.1k tokens of the 95.0k tokens that it may spend (97%), in about 2 min with up to 4 at a time
    ...
repository 2 of 3: ~/code/site
plan: 9 of 10 jobs, for 94.8k tokens of the 96.5k tokens that it may spend (98%), in about 2 min with up to 4 at a time
    ...
repository 3 of 3: ~/code/shop
plan: 9 of 15 jobs, for 97.6k tokens of the 98.1k tokens that it may spend (99%), in about 2 min with up to 4 at a time
    ...
note: a run makes at most 15 commits, 5 of them here, because somebody has to review them. --max-commits changes that
note: without ~/code/notes: it is not a git repository with at least one commit
```

**What they share.** The budget, the time and the commits are for all of them together. They get their turns one after
the other, the smallest first, and each may have what is left, divided by how many are still to come. Here, `tools`
may spend a third of the 285k tokens, and needs 92.1k. Half of the rest is for `site`, and `shop` gets what is left
then. So what one does not need goes on, and most of it to the biggest, which has the most to do. In the run, the real
costs count instead of the estimates. What a repository gets on top only buys jobs that the plan has shown for it. If
there are more repositories than commits, the bigger ones get them.

**First, the tests of all of them run**, right after your yes. That costs no tokens. Where they [cannot judge the
jobs](#tested), no job starts, and that part of the budget is for the others. If that came out later, nobody might be
left to use it.

**What you type is for all of them**, `--test` and `--task` as well. What differs belongs in the
[`laststand.toml`](settings.md) of each, such as its command for the tests. What stands in there says nothing about
the others. Only what its jobs have really cost does: estimates go by [all jobs on this machine](#learning), wherever
they have run.

**What is wrong with one only leaves out that one**, and a note says why: it is no git repository, another run is
using it, there is a mistake in its settings, or nothing to do. Of two folders that belong to the same repository,
only the first one counts. A folder that does not exist is probably a typing mistake: then nothing begins at all.

**A limit or an outage is for all that the same login pays for.** Mostly that is all of them, and the run ends. If you
have [several logins](settings.md#several-logins), the repositories of the others still get their turns, with what is
left. Ctrl-C ends all of it, and so does the end of the time or of the budget. Those whose turn has not come are named
in the end. Until all is over, no other run can begin in any of these repositories.

Each has a branch, a report and a record of its own, as if you had started it there alone. `clean` asks for each.

## Sessions

Every job is a new session of Claude Code, started with `--restricted --strict-mcp-config` and only the file
tools it needs. No hooks, plugins, skills or MCP servers are loaded. That is safer, and cheaper: on a machine
with many plugins a normal session start wrote 37,500 tokens to the cache, an isolated one 2,500. Your own settings of
Claude Code do not count either. So laststand asks [who pays](../README.md#who-pays) with `--restricted` as well.

Isolated sessions do not load `CLAUDE.md` either, so editing jobs are told to follow the repository's
`CLAUDE.md`, `AGENTS.md` or `CONTRIBUTING.md`, whichever it has.

`LASTSTAND_CLAUDE_ARGS` holds extra options for `claude`, for example `--effort low`. They can also weaken the
isolation, so choose them with care. With `--settings ~/FILE`, all jobs read that file, for example for an
`apiKeyHelper` or the gateway of a company, and the plan names the payer that this leads to. It takes the whole path: a
relative one would lead to a file of the repository, and that could send the code to another server.

## Learning

Each real job adds a line to `~/.laststand/history.jsonl` (`LASTSTAND_HOME` moves it): its kind, its model, the size of
what it was about (or what a model has guessed that it needs), the real tokens, dollars and seconds, and whether it was
finished and was over its estimate. If a settings file has numbers of its own for this kind, they are kept as well. No
names, paths or prompts are. The next plan uses it for:

- **Size.** How many times what was [expected of it](#jobs) a job has really needed: the median of those of the same
  kind and model. It starts as if two had needed what such jobs with other models say, and that in turn with what all
  other kinds say. So a single job that is out of the ordinary changes nothing, and what holds on your machine is known
  after three. It stays between a quarter and four times the starting point. A job that has failed or was not finished
  counts only if it had already used more than its estimate, but then each time that it is tried. And one that the scan
  has found counts only as long as its kind has the same numbers here as it had there and then: a settings file can
  change them. Lines that 0.5 or an older version has written do not count, because they do not have that size.
- **Price.** The median dollars per token for each model. Before the first job it comes from list prices of
  2026-12-27.
- **Time.** The median tokens per second for each model, or for all if there is no job with that one yet. Before the
  first job it is 500, which is cautious: Haiku mostly does two to five times that.

Delete the file to start over. What has become of the work is not in there, but in the records of each repository: see
[Done before](#done-before).

## Files

In your repository, a run leaves one thing: the branch `laststand/<timestamp>`, with a commit for each editing
job. Everything else is in `~/.laststand`, or in the folder that `LASTSTAND_HOME` names:

| Where | What |
|---|---|
| `history.jsonl` | Costs, for the next plan |
| `repos/<name>-<hash>/` | One folder for each repository, with these files: |
| `report-<timestamp>.md` | The report to read, with a section for each job. Written after every job, so a killed run leaves it too |
| `run-<timestamp>.json` | The same [as data](scripts.md#run), and which files the run has changed: this is what [Done before](#done-before) goes by |
| `out/<timestamp>-<job>.txt` | What a job answered |
| `out/<timestamp>-<job>.patch` | What a job had changed that did not land |
| `out/<timestamp>-left-<n>.patch` | What a job had changed in an earlier run that was killed |
| `out/<timestamp>-left-<n>/` | Files of it that git does not take |
| `out/<timestamp>-<job>-tests.txt` | What the tests have printed about it: the last 200,000 characters |
| `out/<timestamp>-<job>/` | Files that a job wrote and git does not take |
| `agreed` | [What you have agreed to](settings.md#what-a-repository-can-only-ask-for), as checksums |
| `work/` | The copies that jobs work in, during a run |
| `bench/` | The copy that your commands run in |

Reports can quote your code. They stay there until you [remove them](#cleaning-up).

On Windows, a path can usually have 260 characters at most, and a copy is some folders deeper than your checkout. If git
says `Filename too long`, let `LASTSTAND_HOME` name a short folder, such as `C:\ls`.

What a model has written is never shown as a page. In a preview, a picture in it could send what the job has read to
somebody's server. So answers are plain text files. The report has the review of the commits, and how the other answers
begin, indented by four spaces. Titles, messages and names stand between backticks. Markdown renders none of that.

## Cleaning up

`laststand clean` lists what earlier runs have left behind in a repository: branches, reports, answers and patches. Then
it asks, and removes what can go. It spends nothing.

```text
$ laststand clean
clean: 2 branches and 19 files can go
keep: 6 files of run 20261227-220104: less than a week old, and perhaps still unread
keep: laststand/20261228-231502 and 14 files (2 patches): 5 commits are in no other branch
note: --all would remove these as well
remove: laststand/20261214-230512 and 12 files (1 patch): all of its work is in other branches
remove: 7 files of run 20261217-101205: its branch is gone
remove: laststand/20261227-220104: all of its work is in other branches

Remove 2 branches and 19 files? [y/N]
```

- **A branch** goes if other branches have all of its work, yours or those of a remote. A pull request that git has
  fetched is no branch: nobody needs to have agreed to that.
- **Reports, answers and patches** stay as long as the branch of their run waits for you, here or on a server. They also
  stay for a week, because nobody can tell whether you have read them.
- **With `--all`**, work that is in no other branch goes too, and the files of the last week. The question then says how
  many commits are nowhere else.
- **Even then, a branch stays** with all files of its run if it is checked out, here or in another worktree, or if you
  have gone on with it: it ends with a commit that is in no other branch, and that no run here has made.

After a merge, other branches have the commits of the run. A squash, a rebase and a cherry-pick make new ones. So
`clean` also looks at the files. For each one that the branch has changed since the run began, there must be a commit in
another branch that leaves it just like that. It has to be newer than the last change on the branch, and written since
the run began. What others had before does not count: a run can take back a mistake, and then the file is as it was
once.

So a branch can stay although you have its work: if you have changed the same files as well, if you have put the work
into an older commit of yours, or if there is no record of the run. The records of version 0.1 do not say enough either.
Then delete it yourself with `git branch -D`, and `clean` takes the rest.

A question can wait for hours. So `clean` looks at everything again once you have answered. What is not the same any
more stays, and the exit code is 2. If git cannot read the repository, nothing goes.

What you throw away with `--all` counts as [not wanted](#what-a-job-is-worth): such jobs are worth less here from then
on. If the commits of a branch are nowhere else, as after a squash, the last lines have a command that brings it back.
Do not wait with that: sooner or later, git deletes what is in no branch.

It never touches

- the records, `run-<timestamp>.json`, or the next run would do the same work once more, and `history.jsonl`
- what you have agreed to
- what a killed run was working on: the next run saves that
- anything on a server
- any file or branch with a name that no run gives.

It is about the whole repository, whichever folder of it you name, and no run can begin there before you have answered.
`--yes` skips the question. [In a script](scripts.md#without-a-question), nothing goes without it.
