# Settings

You can set for good what you would otherwise type each time. There are two files, both in
[TOML](https://toml.io), and you need neither.

**`laststand.toml`, in the repository**, for everybody who works on it. It says what is worth doing there:

```toml
[settings]
exclude = ["*.lock", "/docs/api/", "migrations/"]  # no job may change these
skip = ["ci"]                                      # we have that elsewhere
code = [".vue"]                                    # these are source files, too
max-commits = 8                                    # what we get reviewed in a day
```

**`~/.laststand/config.toml`**, for you, in all repositories. It can say how much to spend as well:

```toml
[settings]
models = ["haiku", "opus"]
exclude = ["*.min.js"]

[mode.friday]        # laststand run --mode friday
budget = "2M"
deadline = "3h"
reserve = 0.02
```

Both can also describe [your own kinds of jobs](jobs.md). `laststand init` writes a `laststand.toml` with examples for
you to pick from.

The plan names each file that has a say, and what it sets:

```
settings: laststand.toml (exclude, skip), ~/.laststand/config.toml (models, exclude, [mode.friday])
```

`--no-config` goes without them. Only [your logins](#several-logins) still count then.

## All settings

They go by the names of the options, without the dashes in front.

| Setting | Takes | In a repository | Unless you say otherwise |
|---|---|---|---|
| `budget` | tokens or dollars: `"2M"`, `500_000`, `"$5"` | no | none, a run needs one |
| `deadline` | a duration: `"45m"`, `"2h"` | no | none, and [burn mode](#modes) needs one |
| `mode` | the name of [a mode](#modes) | no | `"burn"` |
| `models` | a list of [models](#models) | no | `["haiku", "sonnet", "opus"]` |
| `jobs` | how many jobs may run at a time | no | what the mode says |
| `reserve` | the part of the budget that is never planned, such as `0.05` | no | what the mode says |
| `thrifty` | `true`: buy only what is good value, as conserve mode does | no | what the mode says |
| `task-timeout` | a duration, for a single job | no | `"15m"` |
| `goal` | a text | if you agree | `""` |
| `test` | the command that runs the tests, or `false` for none | if you agree | laststand looks for it |
| `smart` | `true`: a model scores the jobs against your goal. It costs a little, with `plan` as well | no | `false` |
| `smart-model` | the model for that | no | `"haiku"` |
| `max-commits` | how many commits a run may make | fewer | `15` |
| `only` | a list of [kinds of jobs](#which-jobs) | fewer | all kinds |
| `skip` | a list of kinds of jobs | yes | none |
| `exclude` | a list of [patterns](#off-limits) | yes | none |
| `focus` | a list of [patterns](#in-focus) | no | all files |
| `code` | a list of file types that count as source, besides those that do anyway | yes | none |
| `after-run` | a command that starts [when a run is over](scripts.md#when-a-run-is-over), or `false` for none | no | none |

laststand never breaks files of a type that `code` has added, so work on them is
[only ever *unverified*](how-it-works.md#tested). Perl and the scripts of other shells are the exception.

What you spend is not for a repository to say. If its file sets something that has a "no" here, laststand stops and
tells you. `--yes`, `--again`, `--why`, `--json`, `--executor`, `--task` and `--write-task` can only be typed.

## Which one counts

What you type counts most. Then comes your table for the mode that runs, such as `[mode.burn]`, then the file of the
repository, then your own `[settings]`, and last what is built in.

But a repository can only ask for less. If it wants 40 commits, there are still no more than there would be without it.
Its `only` picks from the kinds in yours, and an empty list changes nothing. If the two have no kind in common,
laststand stops and tells you. If you want another kind of job there, name it with `--only`.

`exclude`, `skip` and `code` add up instead. What one file puts off limits, nothing else can allow again. There is one
exception: with `--only` or `--skip` you have named the jobs yourself, so the lists in both files do not count.

A repository has one file. If you run laststand for a folder further down, the closest `laststand.toml` above it
counts, and the others do not. If you name [several repositories](how-it-works.md#several-repositories), the file of
each only counts there.

If both files have a table for the same kind of job, the one of the repository counts, as a whole. Only for a
[kind that is built in](jobs.md#changing-what-is-built-in), each key counts by itself.

## What a repository can only ask for

A `goal`, a `test` and [kinds of jobs](jobs.md) say what your budget is spent on, and their commands run on your
computer. A repository can have all of that in its file:

```toml
[settings]
test = "make check"

[job.lint-fix]
each = "ruff check -q --output-format concise . | cut -d: -f1 | sort -u"
title = "Fix lint findings in {1}"
prompt = "Fix every ruff finding in `{1}`. Do not change behaviour."
write = true
```

But none of it counts before you have read it and said yes. `scan`, `plan` and `run` all ask:

```text
laststand.toml asks for what only you can decide. It counts once you agree to it.

[job.lint-fix]: jobs that edit files
  | title = "Fix lint findings in {1}"
the prompt:
  | Fix every ruff finding in `{1}`. Do not change behaviour.

Commands. They run with your rights, in a copy of the repository. They can start files of it, and those can change
without a new question.

test
  | make check

each in [job.lint-fix]
  | ruff check -q --output-format concise . | cut -d: -f1 | sort -u

Do you agree to all of this? [y/N]
```

What does not fit into your window comes in several parts, so that nothing can get past you. What you type yourself
takes the place of what the file says, and needs no yes. So there is no question if you type `--goal` and `--test`, and
the file has no jobs. If there is a question, it is about all of these parts, also those that you have typed something
else for: your next call may do without that.

laststand remembers a yes for exactly these parts, for this folder, and for the address that the repository comes from:
the one of `origin`, or those of all remotes if none has that name. When one of these changes, it asks again. It does
not when something else in the file changes, such as `exclude` or a comment. **Nor does it when a file changes that a
command starts**, such as the `Makefile` here. So look at changes to those as you would before you run them yourself.
And if a repository has no remote, laststand only knows it by its folder: a yes also counts for another one that you put
in the same place, if it asks for the same.

If you say no, or if there is no terminal to ask in, laststand goes on without these parts and says so. The rest of the
file counts all the same. Only `run --yes` ends then, with exit code 2, because nobody would notice that something is
missing. So agree once in a terminal before you let a timer start it.

To take a yes back, delete the file `agreed` in the [folder of this repository](how-it-works.md#files). `--no-config`
goes without the file for once.

A machine that nobody sits at, such as a CI server, cannot agree. If you trust what is in the file, and those who can
change it, make it your own there:

```sh
git update-index --skip-worktree laststand.toml
mkdir -p ~/.laststand && mv laststand.toml ~/.laststand/config.toml
```

Without the first line, git takes the second one for a change that nobody has committed, and a job reviews that.

## Several logins

You have one Claude plan for work, and one of your own? Then say in your `config.toml` which one pays for what:

```toml
[login.work]
folder = "~/.claude-work"            # where Claude Code keeps this login
repos = ["~/work", "~/code/client"]  # these repositories, and all that are in these folders
```

Claude Code keeps one login in each folder that `CLAUDE_CONFIG_DIR`
[leads it to](https://code.claude.com/docs/en/env-vars). So log in there once. laststand never sees the login itself:

```sh
CLAUDE_CONFIG_DIR=~/.claude-work claude
```

In PowerShell, that is `$env:CLAUDE_CONFIG_DIR = "$HOME\.claude-work"; claude`, in a window that you close afterwards.

Your normal login pays for all that no table names, as before: the one that Claude Code has in this terminal. Without a
command, laststand shows how much of each is used, with the one at the top whose week ends first. The plan and the
question say who pays, and so do the report and the record.

**A repository has one login, and never another one instead.** If that one has reached its limit, or if nobody is
logged in there, its repositories are left out, and a note says why. In a run over
[several repositories](how-it-works.md#several-repositories), their part of the budget is for the others. So the code
of a client that you have named here never goes through your own plan.

- **What is not named goes through the normal login.** laststand points out a folder that is not there, because it may
  be mistyped. It cannot know about one that you have forgotten, or that a second clone in `~/tmp` has the same code.
- The closest folder counts. If `~/code` is there for one login, and `~/code/client` for another one, the second one
  pays for the client.
- Something of your own is in `~/work`? Then give your normal login a table as well, and name it there. Its `folder` is
  `~/.claude`, or the one that you have set `CLAUDE_CONFIG_DIR` to.
- The names can have letters, digits, `-` and `_`, 31 of them at most. The folders begin with `/`, `~` or a drive
  letter.

The same code can have several places, and all of them count, also if only one is named:

- **A link** in `~/work` belongs to `~/work` if you go through it, and so does the folder that it leads to, also by way
  of other links. But whoever goes straight to that folder never comes across the link, and then laststand does not
  know of it. So name that folder as well.
- **A copy** made with `git worktree` belongs to its own place, and to that of the repository that it comes from. The
  repository does not belong to the place of its copies. If git cannot say where a copy comes from, because the
  repository has moved for example, laststand leaves it out.
- **A git folder** that you keep apart from the files only counts if no login is there for those. It does not say where
  they are. So name the folder that it is in as well if you start laststand there, or if `core.bare` is set for that
  repository. Some programs do that by mistake. Then git says that there are no files, and laststand cannot see that a
  copy comes from them.
- If these places are there for different logins, laststand leaves the repository out, and names both. Then name the
  folder itself, because nothing is closer. For a copy, name the repository as well, for the same login.

Each session sees all of a repository. So all of that needs the same login:

- **A folder in a repository** cannot have another login than the rest. Then laststand leaves the repository out and
  says so, also if you have named that folder in a copy. Another repository in there can have one, such as a submodule,
  and so can a folder that git ignores: no job sees those.
- **If a folder has moved out of a repository**, name its old place as well, as long as the last commits there have its
  code. Only then can a review of them leave that out, and the plan says so. laststand cannot know that it has moved.
- **Without git, or before the first commit, jobs work right in your folder**, and see all that is in there, also other
  repositories.

**Only for plans.** With `ANTHROPIC_API_KEY` set, Claude Code bills that API account, whatever folder it is given. The
same goes for a token in the environment, and for Bedrock, Vertex and Foundry. For your normal login the question says
so, and you decide. With a login from this table no job starts then, because nobody would expect that bill. And once
such a login has ended, no other sign-in that Claude Code has saved takes its place, such as that of `ant auth login`.
This needs Claude Code 2.1.286 or later.

**No option turns this off**, not even `--no-config`: who may see your code is not a matter of convenience. If
laststand cannot read your `config.toml`, or if there is a mistake in it, `scan`, `plan` and `run` do not begin. With
`--no-config`, and without a command, laststand goes on after a mistake, but only if the word `login` is nowhere in the
file. And the `laststand.toml` of a repository cannot have such a table.

This was tried with two real plans on Linux. On macOS and Windows, only the tests have run so far. Whether one
repository may go on with a second plan once the first one is used up is
[an open question](https://github.com/d3vn0mi/laststand/issues/10).

## Off limits

`exclude` is for files that no job may change: generated code, lock files, a part that somebody else looks after. The
patterns mean the same as in a `.gitignore`, because git does the matching:

- `*.lock` and `generated/` match at any depth.
- `/generated/` and `docs/api` begin at the folder of the file that they stand in. In your own file, that is the top
  of each repository, and with `--exclude` it is the folder that you name.
- What begins with a `!` is refused. A list of what is off limits should not get shorter towards the end.

This is what they do:

- No job is about such a file. A job that could do nothing else is left out: there is no job for a README that is off
  limits, and if all tests are, no job writes more of them.
- Each job is told. But a model can overlook that, so laststand checks the work before it lands. Work that has changed,
  added or deleted such a file is parked: you get it as a patch, and it is not on the branch. That goes for your own
  jobs as well.
- A pattern that matches nothing is pointed out, because it may be mistyped. The ones in your own file are not, since
  they are for all repositories.

A submodule counts as the folder that it is. Jobs do not see what is in it, so there is no need to name single files.

Jobs can still *read* these files. To keep something from being read, do not commit it. See
[what a job can read](../SECURITY.md#what-it-does-about-it).

## In focus

`focus` is the other way round: only jobs about these files are offered. The patterns are written in the same way.

```sh
laststand run -b 1M --deadline 1h --focus src/api/ --focus 'src/db/*.py'
```

Jobs about the whole repository, such as a security audit, are left out then, and `--smart` proposes none, since nobody
could tell which files they are about. The review at the end of a run stays, and so does what you type yourself.

It says what the jobs are about, and not what they may change: the tests for `src/api/orders.py` can be somewhere else.
To keep files from being changed, use `exclude`. What you type takes the place of the list in your own file.

## Which jobs

`only` and `skip` take the kinds in [this table](how-it-works.md#jobs), such as `tests` or `security`. Both also take a
single job, by the id that stands last in its line of `laststand scan`:

```sh
laststand run -b 1M --deadline 2h --only tests,todo
laststand run -b 1M --deadline 2h --skip bughunt-4da047c
```

`commits` is the review at the end of a run, and `custom` stands for the jobs that `--smart` proposes. The ones that
you type, with `--task` and `--write-task`, always run.

## Modes

A mode is a set of settings with a name. Three are built in:

| Mode | For | `reserve` | `jobs` | and |
|---|---|---|---|---|
| `burn` | a budget that expires | `0.05` | `4` | |
| `night` | the same, while you sleep | `0.1` | `2` | `deadline = "7h"` |
| `conserve` | a budget that runs low | `0.2` | `1` | `thrifty = true` |

In your own file, `[mode.burn]` changes one of them, and any other name makes a new one. It begins as a copy of the
`burn` in this table, whatever you have changed about that one, and it can have all settings except `mode`.

A run spends all it can unless the mode is `thrifty`. So it needs a deadline, and does not start without one. This one
is for those who do not want to type it each time:

```toml
[mode.burn]
deadline = "2h"
```

## Models

`[model.NAME]` tells laststand about a model, by the name that you would give to `claude --model`:

```toml
[model."claude-fable-5-2[1m]"]
price = 10     # dollars for a million input tokens
quality = 1.3  # 1 is Opus

[model.haiku]  # changes only what it names
quality = 0.7
```

The price is where the first estimates come from. What jobs have really cost corrects them soon, and that comes from
Claude Code. The quality scales what the work of this model is worth: Opus has 1, Sonnet 0.85 and Haiku 0.6. These are
our guesses. A new model needs both numbers, and has to stand in `models` before a plan can choose it. Both can be
anything from 0.001 to 1,000,000. In tokens, a budget is always measured in those of the dearest model there.

## Mistakes

If there is a mistake in a file, laststand does not start (exit code 2). It says where the mistake is, and what may be
meant. It never goes on without a setting that it did not understand, because that could have been what is off limits.
