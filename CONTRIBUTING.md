# Contributing to laststand

Thank you for your interest. This guide covers how to set up a clone, how to test a change without spending
a token, and how a change gets in. Everyone who takes part follows the [Code of Conduct](CODE_OF_CONDUCT.md).
A security problem goes to [SECURITY.md](SECURITY.md), never to an issue or a pull request.

You do not have to write code. A clear bug report, a job idea, or a note on how laststand behaves with your
screen reader, your shell or your language is just as useful.

## Set-up

You need Python 3.11 or later and git. You do not need Claude Code: no test starts it.

```sh
git clone https://github.com/d3vn0mi/laststand.git
cd laststand
python3 -m venv .venv
. .venv/bin/activate              # Windows: .venv\Scripts\activate
python -m pip install --upgrade pip
python -m pip install -e . --group dev
```

The two checks that CI runs, on Linux, macOS and Windows:

```sh
ruff check .
python -m pytest -n auto          # a minute or two
```

## Try a change without spending

- `laststand scan` and `laststand plan` spend nothing (`plan --smart` does).
- `laststand run -b 1M --executor mock -y` goes through a whole run with invented results.
- `LASTSTAND_HOME=/tmp/ls` keeps your experiments out of your real history.
- In the tests, `run_claude` is replaced by a stub, or `tests/fake_claude.py` plays the program. A test that would
  start the real `claude` fails.

If your change needs a real run, use a throwaway repository, `--models haiku` and a small budget such as
`-b '$0.05'`, and say in the pull request what it cost.

## Where things are

`laststand.py` is one module, read from top to bottom: git, scan, build jobs, learn from history, price and
optimise, start Claude Code, work in a copy, run the tests, run the plan, settings, clean up, command line.
[How it works](docs/how-it-works.md) explains the model behind it, and [Decisions](docs/decisions.md) the choices that
are easy to question.

## Share a kind of job

A kind of job is a few lines of TOML, so this is a good first contribution:

1. Write it in your own `~/.laststand/config.toml`, until `laststand scan` shows the jobs that you want. See
   [Your own kinds of jobs](docs/jobs.md).
2. Put it into a file of its own in [examples](examples), with a comment that says what it does and what it needs.
3. Add it to `EXAMPLES` in `tests/test_jobs.py`, with what its command would print and the jobs that come of that. The
   tests do not need the real program, they have a stand-in.
4. Add a line to the table in `docs/jobs.md`.

If you only have the idea, use the *Job request* form. That is also the place for a kind that everybody should get
without asking for it. Those are rare: each needs a table in `CATALOG`, and a rule in `build_tasks` that finds its
targets.

## Changes

1. **Open an issue first** for anything larger than a small fix, so that no work is wasted.
2. **Keep it to one concern**, and start with a test that fails.
3. **No runtime dependencies.** The standard library is enough, and it keeps an unattended tool easy to trust.
4. **Say it in the docs.** README, `docs/` and [CHANGELOG.md](CHANGELOG.md) change together with the code.
5. **Give the pull request a [Conventional Commit](https://www.conventionalcommits.org/en/v1.0.0/) title**,
   such as `fix: count a timed-out job once`. It becomes the commit.

Changes that let a job do more than read, search and edit files in its repository need a discussion first.

You are the author of what you send, whatever tools you used: read it, test it, and be ready to explain it.
Please leave tool and assistant credits out of commits, code and docs.

The maintainer reviews and merges every change. Pull requests are squash-merged, and you stay the author.

## Releases

For the maintainer: set `VERSION` in `laststand.py`, move the *Unreleased* notes in `CHANGELOG.md` under the
new version and date, update `CITATION.cff`, and push a tag such as `v0.2.0`. The release workflow runs the full
CI, checks that the tag, the code and the changelog agree, and publishes the package on PyPI, then the GitHub
release.

## Licence

By contributing, you agree that your contribution is released under the [MIT licence](LICENSE), and you
confirm that you have the right to submit it.
