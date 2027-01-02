# Roadmap

What comes next, what waits, and what is not planned. Dates are not promised. An item is done when the
sentence after it is true. What is done already is in the [changelog](CHANGELOG.md).

## After 0.6

- **Several logins for one repository.** When one of your plans is used up, the run goes on with the next one that you
  have named. Only if Anthropic's rules allow that, which is
  [an open question](https://github.com/d3vn0mi/laststand/issues/10).

What gets built after that depends on what people miss, so
[say so](https://github.com/d3vn0mi/laststand/issues/new/choose).

## Noted for later

- **`--allow-bash` and `--unsafe-writes`.** 0.1.0, which was never published, had both, and 0.1.1 dropped
  them without a deprecation period. They were for editing next to uncommitted work, which works since then,
  and for running the tests, which laststand itself does now. If a real need remains after 0.6, for example a job
  that must run one specific command, it should come back as a list of allowed commands per kind of job, not as a
  switch that hands an unattended agent a shell.
- **Other agents.** One function starts Claude Code. An adapter for another command line agent can sit next
  to it, once someone needs it and can test it.
- **A share of the limit as a budget**, such as `-b 20%`. Claude Code says how many percent are used, but not how
  many tokens one is. laststand would have to measure that during the run, and plan again each time.

## Not planned

- **A Python plugin API.** A prompt and a command cover the same ground, and stay readable.
- **Merging, pushing or opening pull requests.** A person decides what lands.
- **Waiting for the next usage window.** That would spend what you have not lost.
- **Telemetry**, accounts, or a hosted service.
- **A dashboard.** The report is a Markdown file, and the run record is JSON.
