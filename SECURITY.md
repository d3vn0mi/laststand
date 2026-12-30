# Security policy

laststand lets a language model work on a repository while nobody watches. What a job can reach is therefore
part of the design. This page says how to report a problem, and what counts as one.

## Supported versions

laststand is 0.x. Fixes go into the latest release, and the default branch is always open to reports.

## Reporting a vulnerability

**Please do not report a security problem in a public issue, discussion or pull request.**

Use GitHub's private reporting: open the repository's **Security** tab and choose **Report a vulnerability**,
or go straight to
[github.com/d3vn0mi/laststand/security/advisories/new](https://github.com/d3vn0mi/laststand/security/advisories/new).

Please include what you found and what it allows, the output of `laststand --version` and `claude --version`,
your system, and a way to reproduce it in a throwaway repository. Never send private code, credentials or
account details.

The maintainer aims to answer within 7 days. You then agree on a fix and a disclosure date, and the advisory
credits you unless you prefer not to be named.

## What laststand assumes

- **The repository is not trusted.** Its files, file names, history and settings may be hostile.
- **What a model writes is not trusted.** That covers a job's edits, its report, and the jobs that `--smart`
  proposes.
- **You are trusted, and so is your machine**: your account, your git and Claude Code installations, and your
  own git configuration.
- **You know what it means to run your tests.** They run code from the repository, and code that a model has written
  just before, with your rights. With `--no-test`, neither ever runs.
- **You know what the commands do that you give to laststand**, in your own settings or by agreeing to those of a
  repository. Many tools start code that they find there.
- **You would run `git status` in that repository.** laststand does, and git then runs the filters that a
  repository can have in its settings: see [below](#what-does-not).

## What it does about it

- Every job is an isolated Claude Code session: no shell, only file tools confined to its working folder, and
  none of the hooks, plugins, skills or MCP servers of the user or the repository. The options are in
  `run_claude` in [laststand.py](laststand.py).
- That folder is a git worktree outside your checkout, with committed files only. A link in the repository leads
  neither a job nor the clean-up after it out of there. Reports, patches and records are kept outside the
  repository too, where neither a repository nor a job can plant or change them.
- Files that usually hold secrets are denied to those tools and left out of the diff that a review job gets: `.env*`,
  `*.pem`, `*.key`, `*.p12`, `*.pfx`, `*.jks`, `*.keystore`, `*.kdbx`, `*.ppk`, `id_rsa*`, `id_dsa*`, `id_ecdsa*`,
  `id_ed25519*`, `.ssh`, `.aws`, `.netrc`, `_netrc`, `.npmrc`, `.pypirc`, `.pgpass`, `.htpasswd`, `.git-credentials`,
  `*.tfstate*`, `*.tfvars*`.
- Prompts go to Claude Code on standard input, never as arguments.
- The command that runs the tests is the one that you name, with `--test` or in your own settings, or that of a
  repository once you have agreed to it, or one of a fixed list, chosen by the files in the repository. None of the
  repository's text gets into the last kind, except the name of a folder. What the repository says about it is shown
  with a mark in front of each line. The command only runs after the question that names it. With `--yes`, which skips
  that question, only one that you have named yourself or agreed to before runs. Beware: with a `test` in your
  `config.toml`, you have named it for every repository, also for a stranger's. `scan`, `plan` and a mock run never
  start it, and no model does. It works in a copy of the repository, with copies of the installed dependencies, and
  without a terminal. That copy shares the `.git` folder with your checkout, as every worktree does, and Python uses
  your own virtual environment. Environment variables that look like secrets, by their name or by a password in their
  value, are kept from it, and so are all that begin with `ANTHROPIC` or `CLAUDE`. When it has ended, or taken too
  long, what it has started is ended too. Containers and programs that have made themselves independent go on, and on
  Windows all others do as well. All of this limits accidents. **It is not a sandbox**: see [How it
  works](docs/how-it-works.md#tested) for a command that uses a container.
- By itself, the `laststand.toml` of a repository can only say which files are off limits, which of the jobs that you
  want are welcome, which file types count as source, and that a run may make fewer commits. It can never name a model,
  a budget or a login. The plan says what it has set, and with `--no-config` it is not read. In a run over several
  repositories, that of each counts for this one alone, and so do its goal, its tests and its jobs.
- If you have [several logins](docs/settings.md#several-logins), your own `config.toml` says which one a repository goes
  through. No other one ever takes its place: the repository is left out if that one cannot pay, if it is not clear
  which one it is, or if Claude Code says that it uses another folder or an API account. laststand gives Claude Code the
  name of the folder and reads nothing in there. It asks who is logged in once, before the first job. If that login ends
  later, the jobs fail: the sign-ins for API accounts that Claude Code has saved in another folder are out of its reach.
- For a goal, a command that runs the tests, and [jobs of its own](docs/jobs.md), it needs your yes. laststand shows
  you all of them in full, each line with a mark in front, and the commands last. What is longer than your window comes
  in parts. Your answer goes for exactly this text, in this folder, as long as the repository comes from the same
  address. If it has no remote, laststand cannot tell another one in the same folder from it. Without a terminal nobody
  is asked: these parts do not count then, and `run --yes` ends.
- Commands that [list what there is to do](docs/jobs.md#commands) run in the same kind of copy as the tests, also for
  `scan` and `plan`, and get no secrets either. A program of the repository does not take the place of yours there, and
  from Python 3.11 on neither does a module. Beware: one in your `config.toml` runs in every repository, also in a
  stranger's, and many tools start code that they find there.
- laststand's own git commands start no hook, sign nothing, fetch nothing, and ignore the settings of a repository
  that name a program to run: `core.fsmonitor`, external diff tools, `textconv` and others. laststand takes no program
  from the current directory, where Windows would look first. The command that runs your tests can, as it could in
  your terminal.
- Control characters and characters that nobody can see are removed from the names of files and folders and from model
  output, before they reach a prompt or a terminal.
- What others have written is never shown as a page, and no line of a scan or a plan begins with it. Answers of a model
  are plain text files. In the report they are indented, and titles, messages and names stand between backticks.
  Markdown leaves all of that alone. So no picture in there can carry off what a job has read.
- Only you can name the command that starts when a run is over (`after-run`). What laststand tells it comes neither from
  the repository nor from a model. Only the paths have the name of the repository's folder in them, without any special
  characters.
- Only jobs shown in the plan you approved can run. Jobs that a model proposed are shown with their full
  prompt, each line marked as theirs. None of them edits files if that model has read lines of a command for jobs that
  only read: an issue tracker, for example, lists what strangers have written.
- Edits land on a separate branch. Nothing is merged or pushed.
- `laststand clean` only removes branches of the repository, and files in its folder in `~/.laststand`, with names that
  runs give. It follows no link. Once you have agreed, it looks at everything again, and what is not the same any more
  stays. Only a change in the very moment in which a branch goes can escape it.

## What counts as a vulnerability

- Code from a repository, or written by a model, that runs on your machine during `scan`, `plan` or `run`, other than
  through a command that you have named or agreed to. Code that a model has written may only run through the tests.
- A command, a goal or a job of a repository that counts before you have agreed, or that is not what you were shown.
- A run that changes your files, index, stash, hooks, settings or an existing branch.
- A `laststand clean` that removes what its list did not name, or work that is nowhere else without saying so.
- A job that reads or writes outside its working folder, or reads a file that is denied by name.
- A job that runs although the plan did not show it, or whose prompt differs from the one shown.
- Work that lands although it has changed a file that is off limits (`exclude`).
- Text that makes the plan or the prompt show something else than what will happen.
- A session for a repository that goes through another login than the one that you have named for it.
- Your account details or credentials in laststand's output, reports or history.

## What does not

- A wrong, useless or harmful change on the work branch. That is why you review it before you merge,
  above all changes to CI workflows, build scripts and dependencies.
- Text in a repository that talks a model into a bad report or a bad edit within these limits.
- What the code of the repository, or of a model, does once your tests run it. That includes making the
  tests pass: *verified* means that they did, and that they look at it, but not that the work is right or harmless.
- What else a command starts that you have named or agreed to, such as a script in the repository. That can change
  without a new question.
- A `laststand.toml` that keeps a run from looking at some files. The plan says so.
- A secret in a file whose name does not give it away, or in an environment variable that looks like any other.
- What you pass to Claude Code yourself through `LASTSTAND_CLAUDE_ARGS`.
- A repository that you have not named for a login. It goes through the normal one. That can be a second clone of one
  that you have named, or a folder that a link or a mount in a named one leads to, if you go there another way.
- The code of a folder that has moved out of a repository, if you no longer name its old place there. The last commits
  still have it, and a review shows those.
- A copy that git does not know as one: made by hand or by another tool, or in another repository while its own has
  moved away. Its files are like all others in the folder that they are in.
- A copy of a repository that keeps its git folder somewhere else, and also says that it is bare, though it has files.
  Nobody can tell that from one without files, so the copy goes by the place of the git folder. Name that as well.
- What takes the place of your normal login if that ends during a run. If you have saved a sign-in for an API account,
  such as that of `ant auth login`, Claude Code may go on with it. That cannot happen to a login with a name.
- A filter (`filter.*`) in the `.git/config` of a repository that somebody handed you as a folder or an archive.
  git runs it for every `git status` as well, and laststand cannot tell it from Git LFS. With git 2.54, the same goes
  for a hook that is defined there (`hook.*`): only later versions can turn those off. A clone never brings such
  settings along, so clone what you do not trust.
- A flaw in Claude Code or git: please report it to them, and tell us if laststand makes it reachable.
