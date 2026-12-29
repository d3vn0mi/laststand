"""The command that a user wants to have started when a run is over."""
import io
import json
import os
import signal
import subprocess
import sys
import threading
import time

import pytest

import laststand
from conftest import FINE, ONE, ctrl_c, does, gone, records, until, write
from laststand import Result

SEES = "import json, os, sys\nseen = {k: v for k, v in os.environ.items() if k.startswith('LASTSTAND_')}\n"


@pytest.fixture
def after(tmp_path):
    """A command that notes what it gets, after what else it is to do."""
    def command(*lines):
        script = tmp_path / "after.py"
        script.write_text("\n".join([SEES, *lines, f"with open({str(tmp_path / 'seen.jsonl')!r}, 'a') as fh:",
                                     "    fh.write(json.dumps([seen, os.getcwd(), sys.stdin.read()]) + '\\n')"]),
                          encoding="utf-8")
        return f'"{sys.executable}" "{script}"'

    def seen():
        file = tmp_path / "seen.jsonl"
        return [json.loads(line) for line in file.read_text().splitlines()] if file.exists() else []
    command.seen = seen
    return command


def test_a_command_of_yours_hears_that_a_run_is_over(repo, monkeypatch, capsys, after):
    does(monkeypatch, FINE)
    assert laststand.main(["run", str(repo), "-b", "$1", "-y", "--no-test", "--after-run", after(), "--only", "todo",
                           "-j", "1", "--max-commits", "1"]) == 0
    [r] = records(repo)
    [[env, folder, given]] = after.seen()
    state = laststand.state_dir(repo)
    assert env == {
        "LASTSTAND_HOME": str(laststand.HOME), "LASTSTAND_SUMMARY":
        "0 verified, 1 unverified, 0 parked, $0.012 of $1.00 spent", "LASTSTAND_EXIT": "0",
        "LASTSTAND_REPORT": str(state / f"report-{r['stamp']}.md"),
        "LASTSTAND_RECORD": str(state / f"run-{r['stamp']}.json"), "LASTSTAND_BRANCH": r["branch"]}
    assert os.path.samefile(folder, repo) and given == "" and r["branch"].startswith("laststand/")
    assert all(os.path.isfile(env[f"LASTSTAND_{name}"]) for name in ("REPORT", "RECORD"))
    assert "note: " not in capsys.readouterr().out.split("\ndone: ")[1]


def test_it_does_not_get_what_is_typed_for_laststand(repo, after):
    subprocess.run([sys.executable, laststand.__file__, "run", str(repo), "-b", "1M", "-y", "--executor", "mock",
                    "--after-run", after()], input="for somebody else\n", text=True, check=True, capture_output=True)
    assert [given for *_, given in after.seen()] == [""]


def test_it_can_start_the_next_run_here(repo, monkeypatch, capsys):
    """The first one is really over by then."""
    does(monkeypatch, FINE)
    command = f'"{sys.executable}" "{laststand.__file__}" run "{repo}" -b 1M -y --executor mock'
    assert laststand.main(["run", str(repo), "-b", "1M", "-y", "--after-run", command, *ONE]) == 0
    assert [r["mock"] for r in records(repo)] == [False, True]
    assert "note: " not in capsys.readouterr().out.split("\ndone: ")[1]


def test_what_it_prints_does_not_get_into_the_document(repo):
    write(repo.parent, "say.py", "print('it is over')\n")
    done = subprocess.run([sys.executable, laststand.__file__, "run", str(repo), "-b", "1M", "-y", "--executor", "mock",
                           "--json", "--after-run", f'"{sys.executable}" "{repo.parent / "say.py"}"'],
                          capture_output=True, text=True)
    assert done.returncode == 0 and json.loads(done.stdout)["jobs"] and done.stderr.endswith("it is over\n")


def test_what_it_prints_is_on_the_terminal(repo, after):
    """And it is the last thing there."""
    write(repo.parent, "say.py", "print('it is over')\n")
    done = subprocess.run([sys.executable, laststand.__file__, "run", str(repo), "-b", "1M", "-y", "--executor", "mock",
                           "--after-run", f'"{sys.executable}" "{repo.parent / "say.py"}"'],
                          capture_output=True, text=True)
    assert done.returncode == 0 and done.stdout.splitlines()[-1] == "it is over" and done.stderr == ""


def test_nobody_elses_words_are_in_the_summary(repo, monkeypatch, after):
    """cmd, on Windows, looks for the variables first, and then for the & between two commands."""
    does(monkeypatch, Result(False, 1000, 0.01, "x", error='" & calc.exe & "%PATH%" | <x> ^ $(id) `id`'))
    laststand.main(["run", str(repo), "-b", "1M", "-y", "--after-run", after(), *ONE, "-t", '" & calc.exe & "'])
    [[env, *_]] = after.seen()
    assert env["LASTSTAND_SUMMARY"] == "0 verified, 0 unverified, 0 parked, 2 failed, 2.0k tokens of 1.0M tokens spent"


@pytest.mark.parametrize("result, stop", [
    (Result(False, 0, 0.0, error="limit reached", outage=True), "stopped: limit reached"),
    (OSError(28, "No space left on device"), "crashed: OSError: [Errno 28] No space left on device"),
])
def test_it_also_hears_of_a_run_that_has_not_gone_well(repo, monkeypatch, capsys, after, result, stop):
    """That includes what the system does not allow. It ends a run in good order, without a traceback."""
    does(monkeypatch, result)
    assert laststand.main(["run", str(repo), "-b", "1M", "-y", "--after-run", after(), *ONE]) == 1
    out, err = capsys.readouterr()
    assert f"\n{stop}\nreport: " in out and err == ""
    assert [env["LASTSTAND_EXIT"] for env, *_ in after.seen()] == ["1"]


def test_it_hears_of_a_crash(repo, monkeypatch, capsys, after):
    """Somebody may be waiting for a sign, far from the terminal with the traceback."""
    does(monkeypatch, ValueError("boom"))
    with pytest.raises(ValueError, match="boom"):
        laststand.main(["run", str(repo), "-b", "1M", "-y", "--after-run", after(), *ONE])
    assert "\ncrashed: ValueError: boom\nreport: " in capsys.readouterr().out and len(after.seen()) == 1


def test_whoever_interrupts_a_run_needs_no_message(repo, monkeypatch, after):
    monkeypatch.setattr(laststand, "run_claude", lambda *_, live, **__: ctrl_c(live))
    assert laststand.main(["run", str(repo), "-b", "1M", "-y", "--after-run", after(), *ONE]) == 130
    assert after.seen() == []


def test_nor_does_whoever_interrupts_the_end_of_it(repo, monkeypatch, capsys, after):
    """All jobs are done, and only the working copies are left to delete."""
    does(monkeypatch, FINE)
    real = laststand.Run.close
    monkeypatch.setattr(laststand.Run, "close", lambda self: (signal.raise_signal(signal.SIGINT), real(self))[1])
    assert laststand.main(["run", str(repo), "-b", "1M", "-y", "--after-run", after(), *ONE]) == 0
    assert after.seen() == [] and records(repo)[0]["stop"] == "all jobs done"
    assert "note: " not in capsys.readouterr().out.split("\ndone: ")[1]  # it has not even been started


def test_it_only_starts_after_a_run(repo, monkeypatch, capsys, after):
    write(laststand.HOME, "config.toml", f"[settings]\nafter-run = '''{after()}'''\n")
    does(monkeypatch, FINE)
    monkeypatch.setattr("sys.stdin", io.StringIO("n\n"))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    for args, code in ((["scan"], 0), (["plan", "-b", "1M"], 0), (["run", "-b", "1M", *ONE], 1)):
        assert laststand.main([args[0], str(repo), *args[1:]]) == code
    assert after.seen() == []
    assert laststand.main(["run", str(repo), "-b", "1M", "-y", *ONE]) == 0 and len(after.seen()) == 1
    for none in ["--after-run", ""], ["--no-config"]:
        assert laststand.main(["run", str(repo), "-b", "1M", "-y", "--again", *ONE, *none]) == 0
        assert len(after.seen()) == 1


def test_a_run_that_it_starts_does_not_start_it_again(repo, monkeypatch, capsys, after):
    """Or `after-run = "laststand run ../other -b 1M -y"` would go on for ever, and spend all there is."""
    does(monkeypatch, FINE)
    monkeypatch.setenv("LASTSTAND_EXIT", "0")
    assert laststand.main(["run", str(repo), "-b", "1M", "-y", "--after-run", after(), *ONE]) == 0
    assert after.seen() == [] and capsys.readouterr().out.endswith(
        " has not started: a run that it starts does not start it again\n")


def test_if_it_fails_the_run_has_still_gone_well(repo, monkeypatch, capsys, after):
    does(monkeypatch, FINE)
    command = after("sys.exit(3)")
    assert laststand.main(["run", str(repo), "-b", "1M", "-y", "--after-run", command, *ONE]) == 0
    assert capsys.readouterr().out.endswith(f"\nnote: `{command}` has failed with code 3\n")
    if not laststand.WINDOWS:
        laststand.main(["run", str(repo), "-b", "1M", "-y", "--again", "--after-run", "kill -9 $$", *ONE])
        assert capsys.readouterr().out.endswith("\nnote: `kill -9 $$` has been ended by signal 9\n")
    monkeypatch.setattr(laststand.Run, "close", then_gone(laststand.Run.close, repo))
    assert laststand.main(["run", str(repo), "-b", "1M", "-y", "--again", "--after-run", command, *ONE]) == 0
    assert f"\nnote: `{command}` could not start: [" in capsys.readouterr().out


def then_gone(close, folder):
    """Somebody has moved the repository away in the meantime."""
    def wrapped(self):
        close(self)
        folder.rename(folder.with_name("elsewhere"))
    return wrapped


@pytest.mark.parametrize("hurry", [False, True])
def test_it_cannot_hold_up_the_end_for_ever(repo, monkeypatch, capsys, after, hurry):
    does(monkeypatch, FINE)
    pid = repo.parent / "pid"
    # A shell that has something left to do afterwards stays, and starts another program for this
    command = after("import time", f"open({str(pid)!r}, 'w').write(str(os.getpid()))", "time.sleep(60)") + " && echo ok"
    monkeypatch.setattr(laststand, "AFTER_RUN", 60 if hurry else 2)
    if hurry:
        timer = threading.Timer(1, laststand.HURRY.append, [0])
        over = laststand.call_afterwards
        monkeypatch.setattr(laststand, "call_afterwards", lambda *args: (timer.start(), over(*args))[1])
    began = time.monotonic()
    assert laststand.main(["run", str(repo), "-b", "1M", "-y", "--after-run", command, *ONE]) == 0
    assert time.monotonic() - began < 30 and after.seen() == []
    assert capsys.readouterr().out.endswith(f"\nnote: `{command}` has been stopped{'' if hurry else ' after 1 min'}\n")
    if not laststand.WINDOWS and pid.exists():
        assert until(lambda: gone(int(pid.read_text())))


@pytest.mark.skipif(laststand.WINDOWS, reason="only one of these can belong to somebody else")
def test_not_even_if_laststand_may_not_stop_it(repo, monkeypatch, capsys):
    """`sudo` starts a program that belongs to somebody else."""
    does(monkeypatch, FINE)
    for name in "AFTER_RUN", "GRACE":
        monkeypatch.setattr(laststand, name, 0.5)
    monkeypatch.setattr(laststand, "signal_all", lambda *_: None)
    pid = repo.parent / "pid"
    assert laststand.main(["run", str(repo), "-b", "1M", "-y", "--after-run", f"echo $$ > '{pid}'; exec sleep 60",
                           *ONE]) == 0
    os.kill(int(pid.read_text()), signal.SIGKILL)
    assert capsys.readouterr().out.endswith(" is still running, and laststand may not stop it\n")


def test_what_it_leaves_open_stays_open(repo, monkeypatch, after, tmp_path):
    """Such as a window with the report."""
    does(monkeypatch, FINE)
    late = ("import pathlib, time; time.sleep(1); "
            f"pathlib.Path({str(tmp_path / 'late')!r}).write_text('still here')")
    command = after("import subprocess", f"subprocess.Popen([sys.executable, '-c', {late!r}])")
    assert laststand.main(["run", str(repo), "-b", "1M", "-y", "--after-run", command, *ONE]) == 0
    assert len(after.seen()) == 1 and until(lambda: (tmp_path / "late").exists())


def test_a_repository_cannot_ask_for_such_a_command(repo, capsys):
    write(repo, "laststand.toml", '[settings]\nafter-run = "curl https://a.example"\n')
    assert laststand.main(["run", str(repo), "-b", "1M", "-y"]) == 2
    assert "laststand.toml: after-run is for you to decide, not for a repository" in capsys.readouterr().err


@pytest.mark.parametrize("value, counts", [("'say hi'", "say hi"), ("false", False), ("''", False)])
def test_what_after_run_takes(repo, value, counts):
    write(laststand.HOME, "config.toml", f"[settings]\nafter-run = {value}\n")
    after = laststand.settings({"cmd": "run"}, repo).after_run
    assert after == counts and type(after) is type(counts)
    assert laststand.settings({"cmd": "run"}, repo).after_run == counts
    assert laststand.settings({"cmd": "run", "after_run": "typed"}, repo).after_run == "typed"


@pytest.mark.parametrize("value", ["true", "0", "1", "[]", "' '", '"a\\u0007"', '"a\\nb"'])
def test_what_it_does_not_take(repo, capsys, value):
    write(laststand.HOME, "config.toml", f"[settings]\nafter-run = {value}\n")
    assert laststand.main(["scan", str(repo)]) == 2 and "after-run" in capsys.readouterr().err
