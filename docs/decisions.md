# Decisions

Choices that are hard to undo, look odd at first, and had a real alternative. A changed decision gets a new
entry; the old one stays.

## 1. Jobs get no shell (2026-12-28)

A job can read, search and edit files, and nothing else. An agent with a shell would be more useful: it could
run the tests it writes. But it runs unattended, on repositories that may be hostile, with everything your
account can do. A list of allowed commands does not help much, because most build tools run code from the
repository.

So laststand itself will run the repository's test command after each editing job, from 0.2 on, and drop work
that fails. The model never chooses what is executed. 0.1.0 had `--allow-bash`; it was removed before the
first public release.

## 2. Every job is an isolated session (2026-12-28)

Jobs start with `--restricted --strict-mcp-config`, without the hooks, plugins, skills and MCP servers of the
user or the repository. The price is that your own set-up does not help the jobs, and that `CLAUDE.md` is not
loaded, so editing jobs are pointed to it.

Without isolation, a repository could run its own code through a session hook or an MCP server, and every job
paid for loading whatever was installed: 37,500 tokens per start on the machine it was measured on, against
2,500. `--safe-mode` was the alternative. It costs 8,500 and does not confine the file tools.

## 3. The standard library only (2026-12-27)

laststand has no runtime dependencies. A small solver library or a nicer table library would save some lines.
But people run this tool unattended in their repositories, and every dependency is code they have to trust as
well. This is also why Python 3.11 is the oldest supported version: it brings a TOML parser.

## 4. Extensions are data and commands, not Python plugins (2026-12-28)

From 0.2 on, a new kind of job is a few lines of TOML: a prompt, and a command that lists the targets. A plugin
API could do more, but it would freeze the internals of a young tool, and a plugin runs with all rights inside
the process that holds the budget. A job file can be read in a minute before you trust it, and any language can
produce the list of targets.

## 5. The run never adds to the plan (2026-12-28)

Planning again after every job could pick up jobs that were left out at first, and use the budget better. It
used to. But a yes to a list of twenty jobs is not a yes to a twenty-first, which may edit files you wanted left
alone. So jobs for leftover money are on the list from the start, marked as standby, and nothing else can run.

## 6. Jobs work in a copy, never in your checkout (2026-12-28)

At first, jobs edited the checkout itself, on a branch of its own, and laststand put everything back at the end.
That needs a clean repository, and what is clean is harder to know than it looks. `git status` does not show files
that are ignored, marked as unchanged, or hidden by a setting. And what you edit while a job runs looks like the
job's own work. In tests before the first release, each of these cost somebody their changes.

A git worktree makes the promise simple: nothing in your checkout changes. It costs a second copy of your files
on the disk during a run. And a job sees neither uncommitted changes nor ignored files, so it cannot look things
up in installed packages. A plain copy of the folder would have those, but also every secret that git ignores.

## 7. Reports live outside the repository (2026-12-28)

They used to be in a folder `.laststand` in the checkout, hidden from git. But a hostile repository can bring such
a folder along, with links in it that lead somewhere else, and a job could rewrite the report of the job before.
Reports also quote code, and one careless `git add` would have published them. In `~/.laststand` they are harder
to find, so every run ends with the path of its report.

## 8. laststand puts the work of its jobs together itself (2026-12-28)

Jobs that run at the same time end up on a newer commit than the one they started from. Running one job after the
other would avoid that, but then a deadline leaves most of a budget unused: five cents took four minutes instead of
two. `git merge` and `git cherry-pick` would do the work, but they run the merge drivers and hooks that a repository
can name in its settings, with your rights.

So laststand asks git for the three versions of every file that two jobs have changed, merges their lines with
`git merge-file`, and writes the commit. Nothing that the repository names is started. The price is that it is simpler
than a real merge: it does not follow renamed files, and any doubt is a conflict. That costs one job, whose changes
are kept as a patch, and laststand avoids most of it by never giving two jobs the same file.

## 9. laststand runs the tests, and they have to prove themselves first (2026-12-28)

A job that says it is done can still have broken something. In a real run, 1 of 81 tests failed on the branch, although
every job was reported as ok. Nothing judges such work better than the tests that a repository already has. But they run
what a model has just written, and decision 1 keeps exactly that away from the jobs.

So the tests are run by laststand and not by the job, after each job, with a command that you have named and agreed
to. The price: a job does not see that it has failed, and cannot repair it. That costs some jobs. An agent that can
start the tests whenever it likes can also try things out until something gives way.

Tests that never fail would be worse than none, because the report would call everything verified. This is easy to get
without noticing, for example if they import an installed copy of the project. So before the first job, laststand
breaks the source files in a copy, and does not go on if the tests still pass. It takes one more run of the tests.

The same goes for each job. Most repositories have code that no test looks at, and there the tests pass with any
change. So once they have passed, laststand breaks the code that the job has changed, and runs them again. Only if they
fail now, the work is called verified. This can double the time that the tests take. We think that it is worth it: that
one word decides how closely somebody looks at a change before they merge it.

They run on one job after the other, on top of all that has landed before. Testing several at once would be faster, but
the result would be about a state that never lands. And there is no sandbox: one for Linux, macOS and Windows would be a
project of its own, and a container that your command starts does it better.

## 10. laststand finds the test command, but does not start it unasked (2026-12-28)

A check that has to be asked for is one that most runs go without. So laststand looks for the command by itself. It
goes by a short list of files that common tools need, and never starts anything of the repository to find out. A model
could read the README and find more. But then a text in the repository would decide what is run on your machine.

What it finds is part of the plan, and of the question before a run. `--yes` skips that question. It was made for one
that is about money, and nobody who has it in a script has agreed to run code that a model has written. So with `--yes`
a run in a repository with tests ends with exit code 2, until `--test` or `--no-test` says what to do. That stops
scripts which worked with 0.1. We prefer that to starting the tests, and also to going on without them in silence.

## 11. A run makes at most 15 commits, and reviews them itself (2026-12-28)

laststand is made to use up a budget, so it seems odd that it stops editing before the budget is gone. But tokens are
not what is scarce the next morning. Somebody has to read each commit, and a branch with 80 of them is one that nobody
merges. Then all of it was wasted. Fifteen is what we would still read ourselves, not a measured number, and
`--max-commits` changes it. The money goes to better models and to reports, which nobody has to read before a merge.

The last job reads all commits together, because the jobs could not: each one saw only its own. In a real run one job
wrote a test that took a bug for granted, and another one fixed that bug. In the next one the new README listed three
bugs as open that other jobs had just fixed, and a job that should only write tests had changed prices. The review found
all of that. It took about a sixth of what the run has cost. A review after each commit would need a session each
time, and could not see what does not fit together.

It has no power. If it could take commits back, a model would decide what you get to see, for reasons that you
would have to check anyway.

## 12. git says what has become of the work (2026-12-28)

To buy more of what is of use, laststand has to know what was. It could ask, but nobody grades fifteen commits. So it
looks for them in your branches. That costs nobody any time, and it goes by what you have done and not by what you say.

It looks for the commits themselves, and for files that are exactly as the run has left them, because a squash or a
rebase makes new commits. If your own changes have gone into the same files, it cannot tell, and does not guess. A mark
in the commit message would be more reliable. But it would put the name of a tool into your history, and most people
edit the message of a squash anyway.

Work that nobody has judged counts neither for nor against its kind. It is tempting to count at least the jobs that have
found nothing to change as bad ones. But in a repository without tests, all other results wait for you. There would only
be bad news, and laststand would stop editing one kind after the other.

A job comes back once a tenth of the lines it looks at has changed. Time would be simpler, but an audit of code that
nobody has touched does not get any better by waiting a month.

## 13. A repository says what to do, but not how much to spend (2026-12-28)

What is worth doing is a matter of the repository: generated files stay as they are, and this team wants no jobs about
CI. That belongs in a file that everybody shares. What it may cost is a matter of the person who pays. So there are
two files, and the one in the repository cannot set a budget, a mode or a model. A stranger's repository could otherwise
switch your plan to the dearest model, or say that Opus costs next to nothing, and all sums would still add up.

`max-commits` and `only` are a bit of both. A repository that takes no more than five commits a day has a point. One
that wants four hundred, or that empties the list of jobs which you had set for all repositories, spends your money and
your evening. So it can only ask for less than there would be without it.

`exclude` could have been one more sentence in the prompt. But a prompt is a request. In a long session a model
overlooks one now and then, and nobody reads fifteen commits to see whether a lock file is among them. So laststand
looks at the files that a commit has changed before it lands. The price is that good work gets parked with the bad if
it has touched one such file on the way. You have it as a patch then.

git matches the patterns, in an empty repository of its own. The rules of a `.gitignore` are older and stranger than
they look, and each program that copies them gets some of them wrong. Here that would mean to change a file that
somebody has put off limits. Even to rewrite a pattern from a folder further down for the top of the repository went
wrong when we tried. So each one stands in the `.gitignore` of its own folder there.

The files are TOML, because Python can read that without another package, and because it has comments. A mistake in one
of them stops laststand. Most programs warn and go on, which is right for a colour. Here it could be the line that keeps
a job away from something.

## 14. A repository can bring jobs, but they wait for a yes (2026-12-28)

A team should be able to share its jobs, and the file for that is the one it shares already. But a job is a prompt that
spends your budget, and often a command that runs on your computer. If `laststand scan` in a fresh clone just ran it,
looking at a repository would be as dangerous as installing it.

So laststand asks, and shows everything: a summary could leave out the one word that matters. It remembers a checksum of
what you have seen, not the name of the repository. `git pull` could bring another command tomorrow. The price is a
question after each change to these parts, and people get used to saying yes to questions. That is why nothing else in
the file asks one.

It stays a promise about the text, not about what the text does. `make lint` runs whatever the `Makefile` says that day.
To look into every file that a command could start is not possible, so the question says that instead.

There is no switch that agrees unseen, not even for CI. It would end up in every script. Whoever runs a machine on which
nobody can answer can make the file their own there, and has decided the same with open eyes.

A command prints a list, and laststand does the rest. It could print prompts, prices or whole jobs instead. But then
each such program would have to know how laststand works, and nobody could tell from the file what will be asked of the
model. With a list, any tool that can name a file will do, and most of them exist already.

## 15. A run that spends all it can needs a deadline (2026-12-29)

Burn mode is for what would expire anyway. But nothing kept anybody from starting it in the middle of the week, and then
it used up what they needed until the reset. The numbers alone cannot rule that out. They say how much is used, not what
you still have to do. So you say until when: that is the reset, or the moment when you want to work yourself again.

laststand could take the next reset by itself, or ask. But there is one of the session and one of the week, which are
days apart, and a script cannot answer. A wrong guess costs a week. So without a deadline no run starts, and the message
names one that fits. Those who always want the same set it once in their `config.toml`. The price: commands that worked
with 0.1 end with exit code 2.

A share of the limit would be a better budget than a number of tokens. But Claude Code only says how many percent are
used, and nobody says how many tokens one is.

## 16. Lines instead of a table, and one document for programs (2026-12-29)

A table is quick to read for those who see it. A screen reader goes through it cell by cell, large print breaks its
columns, and each column takes room away from the title. But the plan is what you agree to, so everybody has to be able
to read it. That is why each job has a line that makes sense by itself, and no meaning is in a colour or a position.
Names are not cut off either: it is often the end that tells two files apart. The price is that the numbers do not stand
below each other.

There is no switch for a second look. Whoever needs the plain one would have to find it first, and it would be the one
that nobody tries out before a release.

For programs there is `--json`, and all that is written for people can change at any time. It is one document at the
end, not a line for each event: a script wants to know what has come of a run, and what happens meanwhile is on stderr
for whoever watches.

## 17. Only what is safe goes by itself (2026-12-29)

`laststand clean` deletes things, so it has to know which. The age of a branch does not say it: work can wait for a
month, and still be wanted. But git knows [what has become of it](#12-git-says-what-has-become-of-the-work-2026-12-28).
Once other branches have all of it, no work is lost with this one. By itself, `clean` only takes such branches. So it
can stand in a script, with `--yes`.

A squash makes a new commit, so there only the files can tell. It is not enough that another branch has had them like
that at some time: a run that takes back a mistake leaves a file as it was before. So only what was written since the
run began counts, and only if it is newer than the branch. Where in doubt, the branch stays.

For reports, answers and patches there is no such trace. Nobody can tell whether you have read a file, not even after
you have merged the branch: a patch in there is work that did not land. If they stayed for good, everybody would get
used to `--all`, and that also takes work that waits. So they stay for a week, and the list says so.

A branch that you have gone on with is yours, and not even `--all` takes it. The price of all this is that some things
stay which you do not need any more: if you have squashed the work and changed the same file, nobody can tell that it is
in there. One `git branch -D` settles that.

## 18. Several repositories take turns, and share by a simple rule (2026-12-29)

Nobody wants to think of ten budgets for ten projects. Two ways to share one were measured on copies of public
packages, with budgets from 300k to 3M tokens: a single plan for the jobs of all repositories, and a plan for each,
where each may have what is left, divided by how many are still to come. What the second one buys is worth about as
much: 98 to 103% of the first in burn mode, 84 to 106% in conserve mode. That is with the smallest first. With the
biggest first, it went down to 90%.

So the simple rule it is. It fits in a sentence, and each repository is planned as if it was the only one. In conserve
mode, the single plan also gave nothing at all to two of six repositories, because it measured what is good value
there against all others. To spend everything in the biggest one is no way either: that brought 26 to 53%, because the
tenth job in one project is worth less than the first one in another.

They do not work side by side. That would be faster, but the tests of several projects would get in each other's way
on one machine, and nobody could follow what is going on.

The tests of all of them run before the first job, although some are only needed much later. In a fresh copy, the
tests of many a project fail, because there is no database, or because git ignores a file that they need. If that came
out when the last and biggest one has its turn, its part of the budget would be lost.

## 19. A repository has one login, and never another one instead (2026-12-29)

People have a plan for work and one of their own, and want to use up both. There are programs that change the login of
Claude Code from one account to another. laststand does not bundle one, and is none. Such a program has to keep the
tokens of all logins, and changes the login of every open session as well. Claude Code can do this by itself: it keeps
one login in each folder that `CLAUDE_CONFIG_DIR` names. So laststand only passes on the name of a folder, for each
session that it starts.

**No login takes the place of another one.** It would be easy to go on with the next plan once one is used up. But who
may see the code is the reason for two logins in the first place: an employer or a client has not agreed to somebody's
own plan. And whether a program may do this at a limit is [not
settled](https://github.com/d3vn0mi/laststand/issues/10). So whatever is not clear leaves the repository out: a login
that is used up, one that nobody is logged in to, two that would fit. Only what no table names goes through the normal
login, because that is what happens without any table.

**All that a session sees counts.** Mostly that is a copy of the whole repository, even if somebody has only named a
folder in it. So no part of that can have another login, wherever git has it: in the last commit, in the index, or as a
new file, which a review gets to see. What a session cannot see does not count, or nobody could have a submodule of a
client in a project of their own.

**All places of the code count.** It would be simpler to look only at where a folder really is. But whoever has put a
link into `~/work`, or has made a copy of a repository in `~/work` somewhere else, expects that both are work as well.
So each link on the way counts, the folder at its end, and the repository that a copy comes from. If they disagree,
nobody pays. The same goes if git cannot answer: that is not the same as a folder without git. A git folder that is
kept apart from its files has all of the code as well. But few people think of that as a place of their code, so it
only counts if no other place does. What nobody has gone through does not count, such as a link that somebody else could
have taken to the same folder. To find those, laststand would have to look through the whole disk.

**A login has one name.** With two, it would go on under the second one once it has come to its limit under the first
one. So two tables cannot have the same folder, and one for the folder of the normal login gives that a name.

**The word of Claude Code counts, not that of laststand.** A script with the name `claude` can choose the folder by
itself, and an API key in the environment comes before each folder. So laststand asks who would pay, and which folder
that is, and compares. That is before the first job. If a login ends later, Claude Code [goes
on](https://code.claude.com/docs/en/authentication) with a sign-in for an API account, if one is saved. Those are in a
folder of their own, which has a variable as well. So laststand sets both to the same folder, and then there is none.

**Only plans have names.** What an API key spends is real money, and needs a budget of its own, in dollars. And credit
that does not run out need not be used up.

It is called a login and not an account, because on a computer an account can also be that of its user.

## 20. Work that is not finished lands if the tests vouch for it (2027-01-02)

Until 0.5 it never did, because nobody knows what was still to come. Then the best job of a real run was stopped at its
cap. All tests passed with its work, but it was only a patch. Most of the fixes that went into that project in the end
came out of it, by hand. A day earlier, the same had happened to the most expensive job of [another
run](use-cases.md#and-in-a-real-project). And it takes no cap: a run in burn mode can go on until the usage limit, and
that stops all jobs which are at work. What they have done by then is paid for.

Only what the tests vouch for lands: they pass with it, and fail once it is broken. If work is done, it is enough that
they look at a part of it. Here any file can be half done, and where no test looks nobody would notice. One more run of
the tests can only vouch for one file, so there must not be a second one, apart from tests for it. To look at several,
one after the other, would take as many runs, and finished work that waits for its own could miss the deadline. It would
hardly ever help either: of 38 jobs in real runs that have changed something, none has changed more than one file of
code. All else stays a patch, and so does what was stopped by the deadline or by Ctrl-C, when nobody waits for the
tests any more. The work of that best job lands with these rules: we have played it again, with the same patch and the
same tests.

It has a verdict of its own. A note next to *verified* would have been less work, and no program would have to learn a
new word. But people and programs go by that one word when they decide how closely to look. It says that a job is done,
and that the tests look at its work. Here, only the second half is true.

The tests can still miss that something is only half done. So each job is told that it can be stopped, and that it
should finish one change before the next. Each has a commit of its own, which can be taken back alone. And the review
at the end is asked whether the work makes sense without the rest.

Two other ways were considered. A job could go on with a higher cap. But Claude Code takes a cap in dollars only when a
session starts, and the money may be meant for other jobs. Or a second session could finish the work. But that would
have to read everything again, and nobody has agreed to pay for it. So the next run offers the job again, once somebody
has decided what to do with the first half.

A job can also end by itself too early. Claude Code tells a session what is left of its budget in dollars. One has
documented 7 of 21 functions, has stopped in time, and counted as verified. Only the job knows that. But nearly every
answer has a part on what was left undone, such as tests that it could not run: of 30 answers to editing jobs that we
have read, two were from jobs that had really ended early. No search for words can tell. So each of these jobs is asked
for one line with a fixed beginning. It can only make work count for less: without it, the tests decide as before. The
work lands by the rules for finished work, because no change was cut off. Jobs that only read are not asked. Who reads
a report sees what it leaves out, and the next one would begin from scratch and cost as much again.

If such a job has changed nothing, it has failed, like one that was stopped before its first change. So later runs offer
it again, unless an earlier one has done it. That has a price: one that never gets done costs something each time, and
can keep others from their turn. But the other way would be worse. A job would count as done that says itself that it is
not, and nobody would hear of it again. This one you can see in each report, and leave out by its id.

Models mostly do as they are asked. In three real runs with Haiku, all three jobs that ended early have written the
line, and six of seven finished ones have left it out. The seventh had written a README. Its line said that nothing was
left to do there, but that it had not run the tests. That is no reason for the line, and the job had been told so. No
pattern can sort this out: a job that is half done can begin with the same words, if nothing is left in one file, but
something in the next. So both count as unfinished, and now and then a finished job is offered again. Of the two
mistakes, this is the cheaper one.
