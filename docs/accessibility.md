# Accessibility

laststand should be usable without seeing the screen, without a mouse, without perfect English, and without
staying at the keyboard. This page says what works in version 0.1, and what does not yet.

## What works

- **No colour, no animation, no cursor tricks.** All output is plain lines of text, printed in reading order
  and never rewritten. Nothing depends on colour or symbols alone.
- **One question, answered by keyboard.** `run` asks once before it spends. `y` or `yes` starts it, anything
  else does not, and `--yes` skips the question. There is no time limit on the answer.
- **You can walk away.** The terminal bell rings when a run ends. Closing the terminal ends the run, and what was
  done so far is kept.
- **No long silences.** While a job runs, a line once a minute says how far it is.
- **Results are files.** The report is Markdown and the run record is JSON, so you can read them with the tools
  you already use.
- **Any script in file names.** On a terminal that cannot show a character, laststand prints `?` instead of
  stopping.

## What does not work well yet

- **The plan is a table 94 columns wide.** Columns are lined up with spaces, which a screen reader reads as
  one long line, and which wraps in a narrow or enlarged terminal. Long job names are cut off.
- **Numbers without words**, such as `value/$ 63000.0`.
- **English only.** Messages, prompts and the keywords that `--goal` understands are English.
- **`$5` has to be quoted** in most shells. You can also write `'5$'` or `'2.5 $'`. `5usd` works everywhere.

The first two are planned for [0.2](../ROADMAP.md): one full line per job with the totals first, and `--json`.

If you read the output with a screen reader, start with `laststand scan`: it prints one line per job. After a
run, the report is easier to follow than the terminal output.

## Tell us

Something that gets in your way is a bug: please [open an issue](https://github.com/d3vn0mi/laststand/issues/new/choose)
and say which assistive technology, terminal and system you use. You do not need to propose a solution.
