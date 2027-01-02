# In scripts, and when a run is over

laststand can run without a question, tell a program what it has found, and start a command of yours when a run is over.

## Without a question

```sh
laststand run -b 2M --deadline 2h --test "npm test" --yes
```

`--yes` agrees to the plan before there is one. So it does not cover what only the plan would have shown you: a
repository with tests needs `--test` or `--no-test` as well, and what a `laststand.toml`
[asks for](settings.md#what-a-repository-can-only-ask-for) needs your yes in a terminal once, before that.

| Exit code | Meaning |
|---|---|
| `0` | The run has delivered something. For the other commands: there is something to show |
| `1` | It has delivered nothing, or an outage, a limit or a crash has stopped it, or its report could not be completed. Or the plan had no job in it, or somebody has said no |
| `2` | Something has kept all jobs from starting. The last line of stderr that begins with `error: ` says what: a mistake in an option or in a settings file, tests that fail already or that take until the deadline, a limit that is reached, another run in the same repository, a full disk |
| `130` | Somebody has interrupted it |

With [several repositories](how-it-works.md#several-repositories), it is `0` if each one in the plan has delivered
something, `1` if one has not, or has not had its turn, and `2` if no job has started in any of them. Those that the
plan leaves out do not count.

`laststand clean --yes` [tidies up after old runs](how-it-works.md#cleaning-up). Work that is in no other branch stays,
unless you add `--all`. It ends with `0` if all that can go is gone, or if there was nothing, and with `2` if it could
not remove something, or if git cannot read the repository: a line says what, and why. Without `--yes`, it lists in a
script what could go, removes nothing, and ends with `2` as well.

## For programs: `--json`

`status`, `scan`, `plan` and `run` take `--json`. Then there is one JSON document on stdout when all is done, and
nothing else. What is for people goes to stderr: the plan, the question, how far the jobs are. So the same call works in
a script and in a terminal.

```sh
laststand plan -b 2M --json 2>/dev/null | jq -r '.jobs[] | [.model, .tokens, .title] | @tsv'
laststand status --json 2>/dev/null | jq '.windows[] | {name, used}'
```

If there is nothing to tell, because of a mistake or because a run has not begun, stdout stays empty, and the exit code
is not `0`. A document that could not be written, because the disk is full, also ends with exit code `2`, however the
run went. If your tests fail already, there is one, with what they have printed in the report.

**The names in it can change until 1.0.** `version` says which laststand has written them. Tokens, dollars and seconds
are numbers without a unit, points in time are seconds since 1970, and what does not apply is `null`, or empty.

### `scan` and `plan`

| Name | Meaning |
|---|---|
| `version` | Of laststand |
| `repo` | The folder |
| `settings` | Which settings files have a say, and in what |
| `off_limits` | How many files no job may change |
| `in_focus` | How many files the jobs are to be about, or `null` without `--focus` |
| `test` | The command for the tests |
| `notes` | What else there is to know, a sentence each |

`scan` adds:

| Name | Meaning |
|---|---|
| `git` | Whether this is a git repository with a commit. Without one, nothing can be edited |
| `source_files`, `test_files`, `tokens` | How big it is |
| `uncommitted` | How many files have changes that are not committed |
| `jobs` | What could be done: [jobs](#jobs), without a model and a price |
| `not_offered` | What is done or waits for your review: `id`, `title` and `why` |

`plan` adds:

| Name | Meaning |
|---|---|
| `mode`, `goal`, `deadline`, `at_a_time` | How it would run |
| `unit` | `tokens` or `usd`. This is what `budget`, `may_spend`, `planned` and the `cost` of a job are counted in |
| `budget`, `reserve` | What you have named, and the part of it that is kept back |
| `may_spend`, `planned` | What is left for jobs, and what the plan needs of it |
| `seconds` | How long it will probably take |
| `paid_by` | Who pays |
| `problem` | Why a run could not start: a login or a deadline that is missing, nothing to do here, or too small a budget. Empty if it could. Whether a limit is reached, only `status` finds out |
| `jobs`, `standby` | The [jobs](#jobs) in the order of the plan, and those that only run if there is money left |
| `left_out` | All others: `id` and `title` |

### `run`

This is the record that each run leaves in `~/.laststand`, and where its report is.

| Name | Meaning |
|---|---|
| `version`, `repo`, `mode`, `goal`, `unit`, `budget`, `test`, `notes` | As above |
| `exit` | The exit code |
| `stop` | Why it is over |
| `spent` | What it has really cost, in the unit of the budget |
| `paid_by` | Who has paid for it |
| `counting` | How tokens of different models count, if there are several |
| `branch` | Where the commits are. Empty if there are none |
| `report` | The file to read |
| `jobs` | What has run, in the order in which it began: [jobs](#jobs) |
| `skipped` | The titles of all others |
| `value` | What the jobs were worth that went well, by the score of the plan. Unfinished ones count in full |
| `stamp`, `began` | Its name, and when it began |
| `mock` | `true` for `--executor mock` |
| `base`, `tip`, `folder`, `left` | For laststand itself: [Done before](how-it-works.md#done-before) goes by these |

### Jobs

| Name | Meaning |
|---|---|
| `id`, `kind`, `title` | The first two also work with `--only` and `--skip` |
| `file` | The file that it is about. Empty if there is no single one |
| `write` | Whether it may edit files |
| `model` | Which model does it |
| `tokens`, `usd`, `seconds` | An estimate in a plan, the real numbers after a run |
| `cost` | In a plan: the same in the unit of the budget. Tokens of a cheaper model [count less](../README.md#who-pays) |
| `est_tokens` | After a run: what the estimate was |
| `value` | What it should be worth: a score to rank jobs |

After a run, there is also:

| Name | Meaning |
|---|---|
| `verdict` | `verified`, `unfinished`, `unverified`, `parked`, `failed`, `unchanged`, or `report` for a job that only reads |
| `status` | The same in more words, with the reason, and with the place where the changes are if they have not landed |
| `finished` | `false` if a part of it is missing: its session was stopped, or an editing job [says so itself](how-it-works.md#tested) |
| `rejected` | `true` if its work was not good enough: it has failed your tests, or has touched what is off limits |
| `commit`, `files` | What it has changed, with a checksum of each file |
| `summary` | How its answer begins, or all of it if it is the review of the commits |
| `output` | Where all of it is: a file next to the report |

What `title`, `status` and `summary` say can come from a model or from a stranger's repository. Treat it as text, and
never as a command.

### Several repositories

If you name several, there is one document about all of them, even if only one is left:

| Name | Meaning |
|---|---|
| `version` | Of laststand |
| `repositories` | A list with a document for each, as described above, in the order of their turns. If the turn of one has not come, its `jobs` are empty, and `stop` says why |
| `left_out` | Those without one: `repo`, and `why` |

`plan` adds `mode`, `unit`, `budget`, `reserve`, `may_spend`, `planned`, `deadline`, `seconds`, `paid_by`, `problem`
and `notes`. `run` adds `paid_by`, `unit`, `budget`, `spent`, `stop` and `exit`. There, they are about all of them
together, and `paid_by` has all that have paid for something. In the document of a single one, `budget` is its part.

### `status`

| Name | Meaning |
|---|---|
| `version`, `paid_by`, `problem` | As above |
| `paid_usage` | `true` if Claude Code says that you pay for more once the plan is used up |
| `windows` | The limits of your plan: `name`, `kind`, `model` if it is only for one, `used` in percent, and `resets` |
| `next` | The command that fits. Empty if there is a `problem` |
| `logins` | The same about each [login with a name](settings.md#several-logins), with its `name` and its `repos` |

## When a run is over

laststand rings the terminal bell. It can also start a command of yours. Either name it for one run:

```sh
laststand run -b 2M --deadline 2h --after-run 'spd-say "$LASTSTAND_SUMMARY"'
```

or for all of them, in your own `~/.laststand/config.toml`:

```toml
[settings]
after-run = 'notify-send laststand "$LASTSTAND_SUMMARY"'
```

To try it out for nothing, add `--executor mock -y` to a run.

| On | To read | To hear |
|---|---|---|
| Linux | `notify-send laststand "$LASTSTAND_SUMMARY"` | `spd-say "$LASTSTAND_SUMMARY"` |
| macOS | `osascript -e "display notification \"$LASTSTAND_SUMMARY\" with title \"laststand\""` | `say "$LASTSTAND_SUMMARY"` |
| Windows | `powershell -c "(New-Object -ComObject WScript.Shell).Popup($env:LASTSTAND_SUMMARY, 240, 'laststand')"` | `powershell -c "Add-Type -AssemblyName System.Speech; (New-Object System.Speech.Synthesis.SpeechSynthesizer).Speak($env:LASTSTAND_SUMMARY)"` |
| your phone | `curl -d "$LASTSTAND_SUMMARY" https://ntfy.sh/a-name-that-nobody-guesses` | |

The last one goes to a [public service](https://docs.ntfy.sh), and everybody who knows the name can read it.

| Variable | Holds |
|---|---|
| `LASTSTAND_SUMMARY` | What the run has brought, such as `4 verified, 2 unverified, 0 parked, 4 reports, $0.039 of $0.050 spent`. No word in it comes from the repository or from a model |
| `LASTSTAND_EXIT` | The exit code |
| `LASTSTAND_REPORT` | The report. If the disk is full, it can be that there is none |
| `LASTSTAND_RECORD` | The record, as [described above](#run) |
| `LASTSTAND_BRANCH` | The branch, or nothing |

- It starts in the folder of the repository, in `sh`, or in `cmd` on Windows, with your rights and all your variables.
- It starts after each run that has begun, however that went, but not if you have interrupted it. All is done by then:
  the next run can start here.
- With [several repositories](how-it-works.md#several-repositories), it starts once, after the last one, in the folder
  in which you have started laststand. `LASTSTAND_REPORT`, `LASTSTAND_RECORD` and `LASTSTAND_BRANCH` then have a line
  for each repository with a report. In the last one, a line is empty if there is no branch.
- It has five minutes. If it fails, a line says so, and the exit code of the run stays what it is.
- With `--json`, what it prints goes to stderr.
- It gets nothing to read on stdin.
- If it starts laststand again, that run does not start it once more, and says so.
- The `laststand.toml` of a repository cannot name one.
