# Use cases

Six situations that laststand is for. For each of them, this page says what to type, what a real run then brought, and
what it got wrong.

| Your situation | The option for it | What it brought here | Cost |
|---|---|---|---|
| [The limit resets soon, and a lot is left](#the-limit-resets-soon-and-a-lot-is-left) | `--deadline 30m` | 42 more tests, 4 of 7 bugs fixed, a README, a CI workflow, an audit | $0.34 |
| [You know what to do, but not tonight](#you-know-what-to-do-but-not-tonight) | `--mode night -w "..."` | 2 of 3 wishes done, the third one as a patch | $0.29 |
| [Little is left, and a release is coming](#little-is-left-and-a-release-is-coming) | `--mode conserve -g "..."` | 38 more tests, 4 of 7 bugs fixed, 96% of the budget kept | $0.03 |
| [You have taken over a project without tests](#you-have-taken-over-a-project-without-tests) | `--only tests`, then all the rest | 106 tests, 7 of 7 bugs fixed, a README, a CI workflow | $0.07 |
| [The same chore waits in many files](#the-same-chore-waits-in-many-files) | a kind of job of your own | 43 type errors gone | $0.03 |
| [Nobody may touch the code yet](#nobody-may-touch-the-code-yet) | `--max-commits 0 -t "..."` | 4 reports, which need checking | $0.10 |

The sample projects are small, and we planted the bugs, to be able to count how many are found. One more run was on
[a real project](#and-in-a-real-project). [How these runs were made](#how-these-runs-were-made) says more. Costs are
at API list prices. A Claude plan is not billed for them: they [count towards its limit](../README.md#who-pays).

## The limit resets soon, and a lot is left

What you do not use by then is lost. Say how much may go, and until when:

```sh
laststand run -b '$0.40' --deadline 30m
```

The project sells tickets for a small theatre: 220 lines of JavaScript, six tests, seven bugs. laststand planned 14
jobs, gave the two bug hunts to Opus and the rest to Haiku, and was done after 2 minutes and 14 seconds.

| | Before | After |
|---|---|---|
| Tests | 6 | 48, and all pass |
| Planted bugs | 7 | 3 |
| TODOs | 2 | none |
| README and CI workflow | none | both |

One of the bugs gave people all of their money back when they cancelled an hour before the show, instead of half:

```diff
-  const hours = (new Date(order.begins) - now) / 3600;
+  const hours = (new Date(order.begins) - now) / 3600000;
```

**What it got wrong.** Three bugs were still there. The security audit names two of them. The third is a discount that
a comment promises from ten tickets on, while the code gives it from eleven. The review noticed that the two disagree,
but took the comment for the mistake. One job of the 14, a review of older commits, reached its cost cap and brought
nothing.

**Read the review of the run first.** It is the last job, and looks for what the others got wrong. Here, it warned
that some of the new tests only pass until 15 January 2027, because they order tickets for a show on that day. We set
the clock to February, and 11 of the 48 tests failed. laststand had called them verified: they do pass today.

## You know what to do, but not tonight

The reports of that first run had named the three bugs that were left. So each of them became a job of the next one:

```sh
laststand run -b '$0.50' --mode night \
  -w "parseSeats in src/seats.js returns nothing for a reversed range such as A5-A1. Refuse it, and say why" \
  -w "The comment in src/pricing.js promises the group discount from 10 tickets on, but the code gives it from 11. Follow the comment, in the README too" \
  -w "Escape the cells of the CSV export in src/export.js as RFC 4180 says, and test it" \
  --after-run 'notify-send laststand "$LASTSTAND_SUMMARY"'
```

Night mode has seven hours. But this run had no more to do after 110 seconds, and the notification said
`2 verified, 0 unverified, 1 parked, 2 reports, $0.294 of $0.500 spent`:

- **The export** escapes its cells now, and has five tests. The review adds that RFC 4180 wants other line ends, too.
- **The discount** is right as well. The review still says to look at it: ten front seats now cost 432 euros and not
  480, and whoever decides on the prices should know that.
- **The reversed range** is parked. The change is right, but one test failed with it. That test was from the run
  before, and took for granted that `A3-A1` is an order without seats. The review of that run had warned about it.
  Nothing was lost: the change is a patch next to the report. We applied it, corrected that one line of the test, and
  all passed.

`--after-run` can also [tell your phone, or say it aloud](scripts.md#when-a-run-is-over).

## Little is left, and a release is coming

```sh
laststand run -b 60k --mode conserve -g "release on Friday"
```

This run got the theatre project as it was before the first one. In conserve mode, laststand only buys what is good
value. It took 7 of the 14 jobs, and gave all of them to Haiku. They used 105k tokens, but only 2.6k of the 60k, since
[a Haiku token counts as a fortieth](../README.md#who-pays) of an Opus token. The rest is still there on Friday.

There were 44 tests afterwards, and the same four bugs were fixed as in the first run, which had cost twelve times as
much. In 220 lines, there is little that only a large model sees. So try `--models haiku` first, and pay for more
where that is not enough.

**What it got wrong.** One of the new tests says that ten tickets get no discount, though a comment in the code
promises them one. laststand had marked that commit to be looked at, since it changes a file that decides what the
tests say. And the audit complains about a bug that another job of the same run had just fixed.

## You have taken over a project without tests

This one books meeting rooms: 230 lines of Python, no tests, no README, seven bugs. Begin with nothing but tests. From
then on, they can judge what other jobs do:

```sh
laststand run -b '$0.10' --models haiku --only tests --deadline 6m
```

65 seconds and three cents later, there were 106 tests. They pass, and reach every line. To write them, the jobs
compared the code with its comments, and all seven bugs were fixed on the way.

**Read this first run line by line.** There were no tests to judge it, so all of its six commits count as unverified,
and `--only tests` leaves out the review as well. Then merge what is good, and let the other kinds of jobs follow:

```sh
laststand run -b '$0.10' --models haiku --deadline 10m
```

That took 91 seconds and four cents. It brought a CI workflow, five reports and a README. We ran the ten examples in
the README, and each does what it says.

**What it got wrong.** The README says that two of the files build on others, which they do not. The review of the run
found that.

## The same chore waits in many files

In the same project, `mypy --strict` had 43 complaints about six files. Whatever a command can list can become jobs.
This is for `~/.laststand/config.toml`:

```toml
[job.type-hints]
each = "mypy --strict roomkeeper | grep error: | cut -d: -f1 | sort -u"
title = "Add type hints to {1}"
prompt = """
Add type hints to `{1}`, until `mypy --strict` has nothing left to say about it. Do not change what the code does, and
do not silence mypy with `Any`, a cast or a comment.
"""
write = true
```

```sh
laststand run -b '$0.10' --models haiku --only type-hints --deadline 10m
```

Six jobs, one for each file, took 47 seconds and three cents. mypy has nothing left to say, all 106 tests pass, and
there is no `Any`, cast or comment to silence it.

**What it got wrong.** Jobs that run at the same time do not see each other's work. So two files now declare the same
`Booking` type, and some hints say `List` where others say `list`. Three of the six jobs changed some code as well,
such as a bare `except` that is now a check for `None`. It still does the same: we tried both versions.

[Your own kinds of jobs](jobs.md) has more examples to copy. What a tool can fix by itself, let it fix first:
`ruff check --fix` costs no tokens.

## Nobody may touch the code yet

With `--max-commits 0`, there are only reports, and no branch. We asked about laststand itself, which is one file of
4,600 lines:

```sh
laststand run -b '$0.20' --models haiku --max-commits 0 --deadline 15m \
  -t "What would it take to support another command line agent next to Claude Code? Name the functions that would have to change, and what each of them takes for granted today"
```

It brought the answer and three more reports, in 2 minutes and 13 seconds. Then we checked what they say:

- **The answer** gives a line for 23 functions and constants, and 21 of them are there. It is a good list to begin
  with.
- **The review** of the last ten commits has nine findings. Six are right, but three of these describe what is meant
  to be so. One is only a question. Two are wrong, and one of these was at the top: Ctrl-C would leave a program
  running. We pressed Ctrl-C, and it does not.
- **The security audit** has eight. The best one is that our list of files that no model may read was too short: it
  did not have `.netrc` and `id_rsa`. That was fixed right after 0.2.0. Two more are right and were known, and the
  other five do not hold, or only in part.
- **The dependency audit** begins with a linter that is "likely outdated". It was the newest version. Jobs have no
  network, so it could only guess.

So take a report for a list of places to look at, not for a list of mistakes.

## And in a real project?

The projects above are small, and we planted their bugs. So we also ran laststand on one that nobody had made for this
page: a generator of event logs, for people who train to find attacks in them. It has 17,000 lines of Python, half of
them tests, and a CI workflow. It is not public, so you have to take our word for the numbers.

```sh
laststand run -b '$1' --deadline 30m
```

That took 8 minutes and 59 cents, for 17 jobs. There were 778 tests before and 1,040 after. All of them pass, and so
do the other steps of the project's own CI. Only its Docker image we did not build.

**The new tests are worth having.** They are for five modules without a test file of that name. We broke 102 places in
these modules, one at a time. The old tests notice 55 of them. The new ones alone notice 96.

**Two bugs are gone, and half of a third.** We tried each of them before and after:

- One command printed the same data in another order each time, although it got the same `--seed`.
- A trial run ended in a traceback if it was for a phase that does not exist.
- Detection rules for new processes left out one of the two kinds of events that tell about them. They see it now. But
  this kind has another name for the path of a program, so rules that ask for the path still miss it. The new test did
  not notice, because it uses an event that does not exist like that.

**There is more in the reports.** The review of the latest commits calls three of its findings serious. We tried all
three, and all three are true.

**What it got wrong.**

- More than half of the money, 31 cents, went to a job of which nothing landed: a bug hunt by Opus, which reached its
  cost cap. Its work is a patch next to the report. We applied it, and all tests pass. Since 0.6, such work lands by
  itself, marked as unfinished, if your tests look at it. Twelve of its new tests fail without its changes. One shows
  that a rule took `notmshta.exe` for `mshta.exe`.
- The new README corrects an example that had no effect. But it also leaves out a table of all event IDs, and the
  badge with the author's name. It counts as unverified, since no test looks at it.
- "Review last 10 commits" only saw two of them, because one is so long that the rest did not fit into the prompt.
  laststand did not tell the model. It noticed by itself, and says so in its report.

**The last job noticed the README.** It is the review of the run, and has a verdict on each of the ten commits: keep
eight, look at one, and drop the README, since it "silently removes content". It also wants a warning about a bug
back. But that bug is fixed, so there the README was right.

## Taking over the work

A run never merges anything. It names its branch at the end, and the rest is ordinary git:

```sh
git diff HEAD...laststand/20261229-061613    # what has changed
git merge laststand/20261229-061613          # take all of it
git cherry-pick 2e52c84 5392cd7              # or only these commits
git branch -D laststand/20261229-061613      # or nothing
```

laststand [learns from what you take](how-it-works.md#learning): those kinds of jobs are worth more next time. And
[`laststand clean`](how-it-works.md#cleaning-up) removes what is left of the runs that you are done with.

## When something else fits better

- **You want to think along while it is made.** Then talk to Claude Code itself.
- **The work needs a browser, a database or the network.** Jobs can only read and edit files.
- **You would not run the code of this repository on your machine.** Its tests do that:
  [read this first](../README.md#safety).
- **Nothing is about to expire, and nothing needs to be done.** Then keep your tokens.

## How these runs were made

On 29 December 2026, with laststand 0.2.0, Claude Code 2.1.358 and a Claude plan. All jobs went to Haiku 5.5, but for
five that went to Opus 5.6 in the first two cases.

The theatre and the rooms were written for this page, with seven bugs in each. All of them can be found by reading the
code and its comments, but laststand was not told that there are any. We counted what was found, ran the tests, the
examples and mypy ourselves, and read what the jobs had changed.

There were nine runs with 57 jobs on these samples and on laststand itself, for $0.88 in all. This page shows seven of
them. The other two were a first try at the type hints with a longer command, in which one job was parked because
another one had changed the same file, and a second start that finished it.

The run on the real project was one more, with laststand 0.2.1. It worked on a copy. One job went to Opus 5.6, and 16
went to Haiku 5.5.

Your project is probably larger than the samples, and nobody has planted anything in it. `laststand scan` says what
there is to do in it, for nothing. Then begin with five cents, and [see what they bring](../README.md#quick-start). If
you then have a case of your own, [tell us about it](https://github.com/d3vn0mi/laststand/discussions), above all if
it went wrong.
