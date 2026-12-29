# Accessibility

laststand should be usable without seeing the screen, without a mouse, without perfect English, and without
staying at the keyboard. This page says what works, and what does not yet.

## What works

- **Plain lines, in the order in which you need them.** There are no tables and columns, no colours, no animations, and
  nothing is ever printed over. The first line of a plan says what it comes to, then there is a line for each job, and
  the question is last. A run ends with a line for each fact: what it has brought, what it has cost, why it is over, and
  where to look.
- **Each line makes sense by itself.** It begins with what it is about, and no number stands there without a word. Lines
  about a job begin with its number, or with "standby" or "not offered" if it has none.
- **Nothing is cut off to fit.** In a narrow window or in large print, a long line wraps, and that is all.
- **One question, answered by keyboard.** `run` asks once before it spends, and `clean` once before it removes
  anything. `y` or `yes` starts it, anything else does not, and `--yes` skips the question. There is no time limit on
  the answer. A repository that wants to
  [bring its own jobs](settings.md#what-a-repository-can-only-ask-for) needs one more yes, the first time.
- **You can walk away, and hear when it is over.** The terminal bell rings when a run ends. A
  [command of yours](scripts.md#when-a-run-is-over) can say aloud what it has brought, or send it to your phone. Closing
  the terminal ends the run, and what was done so far is kept.
- **No long silences.** While a job runs, a line once a minute says how far it is.
- **Results are files.** The report is Markdown, with a heading for each job to jump to. It begins with the review of
  all commits. What the jobs have answered is plain text.
- **If you have a program that suits you better,** [`--json`](scripts.md#for-programs---json) gives it all that there is
  to know.
- **Any script in file names.** On a terminal that cannot show a character, laststand prints `?` instead of
  stopping.

## What does not work well yet

- **Nobody who uses a screen reader every day has told us how this sounds.** We have only checked that each line can be
  understood by itself. If you try it, [tell us](#tell-us), also if all is well.
- **Quoted text has a `|` in front of each line.** That is how you can tell what a repository or a model says from what
  laststand says, and a screen reader may read it as "vertical bar". It only appears in few places: before the first
  run in a repository with tests of its own, and when a model or a repository has proposed jobs.
- **English only.** Messages, prompts and the keywords that `--goal` understands are English.
- **`$5` has to be quoted** in most shells. You can also write `'5$'` or `'2.5 $'`. `5usd` works everywhere.

## Tell us

Something that gets in your way is a bug: please [open an issue](https://github.com/d3vn0mi/laststand/issues/new/choose)
and say which assistive technology, terminal and system you use. You do not need to propose a solution.
