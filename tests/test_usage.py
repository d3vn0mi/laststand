"""How much of the plan is used, what fits that, and until when a run may go on. All numbers in here are invented."""
import json
import os
import re
import signal
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

import laststand
from conftest import KEY_LOGIN, NORMAL, PLAN_LOGIN, REAL_CLAUDE_CLI, answer_auth, gone, records, until, writer_stub

NOW = datetime(2026, 5, 6, 12, 0)  # a Wednesday, by the clock of whoever runs the tests
PLAN = "your Claude max plan"


@pytest.fixture(autouse=True)
def noon(monkeypatch):
    """No deadline is built in here, unlike in the other tests. And it is a moment after noon."""
    monkeypatch.delitem(laststand.BUILT_IN["mode"]["burn"], "deadline")
    began, real = time.time(), time.time
    monkeypatch.setattr(laststand.time, "time", lambda: NOW.timestamp() + 1 + real() - began)


def window(kind="session", percent=10.0, hours=2.0, **more):
    """A row of the report, as Claude Code 2.1.358 writes it. It is so many hours until the reset."""
    return {"kind": kind, "group": "session" if kind == "session" else "weekly", "percent": percent,
            "resets_at": (NOW + timedelta(hours=hours)).astimezone().isoformat(), "scope": None, "severity": "normal",
            "is_active": False, **more}


def about(model, percent=10.0, hours=50.0):
    return window("weekly_scoped", percent, hours, scope={"model": {"display_name": model}, "surface": None})


def report(*rows, paid=False, **more):
    """What `claude -p /usage` prints: the report is a part of one of its lines."""
    limits = {"limits": list(rows), "extra_usage": {"is_enabled": paid, "monthly_limit": 2000, "currency": "USD"}}
    return "\n".join(json.dumps(line) for line in (
        {"type": "system", "subtype": "init"},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "Current session: ..."}]},
         "usage_report": {"session": {"total_cost_usd": 0}, "rate_limits": limits, **more}},
        {"type": "result", "subtype": "success", "total_cost_usd": 0})) + "\n"


@pytest.fixture
def used(monkeypatch):
    """Call it with the rows of the report."""
    return lambda *rows, **more: answer_auth(monkeypatch, PLAN_LOGIN, usage=report(*rows, **more))


@pytest.fixture
def sessions(monkeypatch):
    """The models that jobs have run on."""
    ran = []

    def stub(prompt, cwd, model, *args, **options):
        ran.append(model)
        return writer_stub(prompt, cwd, model, *args, **options)
    monkeypatch.setattr(laststand, "run_claude", stub)
    return ran


def said(capsys, *args):
    """What laststand has printed, and its exit code."""
    code = laststand.main([str(arg) for arg in args])
    out, err = capsys.readouterr()
    return code, out, err


# ----------------------------------------------------------------- laststand without a command

def test_it_shows_every_window_of_the_plan(used, capsys):
    """Under the names of Claude Code's own screen."""
    used(window(percent=39, hours=4 / 3), window("weekly_all", 62, 103), about("Fable", 71, 103))
    code, out, _ = said(capsys)
    assert code == 0 and out.startswith(
        "paid by: your Claude max plan\n"
        "  Current session: 39% used, resets today at 13:20, in 1 h 20 min. "
        "If it goes on like this, 47% will be lost then\n"
        "  Current week (all models): 62% used, resets on Sunday 10 May at 19:00, in 4 days 7 h. "
        "If it goes on like this, it is used up in about 1 day 15 h\n"
        "  Current week (Fable): 71% used, resets on Sunday 10 May at 19:00, in 4 days 7 h\n\n")
    assert said(capsys, "status")[1] == out


def test_the_readme_shows_what_it_prints(used, capsys):
    used(window(percent=39, hours=4 / 3), window("weekly_all", 81, 21))
    page = Path(laststand.__file__).with_name("README.md").read_text(encoding="utf-8")
    assert f"$ laststand\n{said(capsys)[1]}```\n" in page


BURN = "In the folder of a project, this uses some of what would be lost. It shows you the plan first, and asks:"
CALM = "In the folder of a project, this spends little, on what is worth most. It shows you the plan first, and asks:"
SHORT = CALM.replace("In the", "There is nothing to spare before the current session resets. In the")
SHORT_WEEK = SHORT.replace("session resets", "week resets")
FULL = "Until that resets, laststand starts no job. It is free to see what a budget buys:"


@pytest.mark.parametrize("session, week, what, how", [
    ((39, 4 / 3), (62, 60), BURN, "run -b 2M --mode burn --deadline 79m"),
    ((3, 4.9), (62, 60), BURN, "run -b 2M --mode burn --deadline 2h"),  # too early to say for the session
    ((20, 0.2), (62, 60), BURN, "run -b 2M --mode burn --deadline 2h"),  # a new session begins in a moment
    # Never beyond the end of the week, or the run would use up the next one.
    ((10, 4), (60, 0.5), BURN, "run -b 2M --mode burn --deadline 29m"),
    ((20, 0.1), (60, 1), BURN, "run -b 2M --mode burn --deadline 59m"),
    ((10, 4), (60, 0.2), CALM, "run -b 500k --mode conserve"),  # too late to do anything about it
    # What a session leaves over can still be used later in the week. So the week has to have something to spare.
    ((39, 4 / 3), (3, 165), CALM, "run -b 500k --mode conserve"),  # it is too early to say that
    ((39, 4 / 3), (62, 103), SHORT_WEEK, "run -b 500k --mode conserve"),
    ((3, 4.9), (1, 167), CALM, "run -b 500k --mode conserve"),
    ((90, 3), (10, 60), SHORT, "run -b 500k --mode conserve"),
    ((60, 3), (50, 1), SHORT, "run -b 500k --mode conserve"),  # half of the week is lost, and nothing helps
    ((50, 2.5), (10, 60), SHORT, "run -b 500k --mode conserve"),  # just enough
    ((90, 3), (62, 103), SHORT_WEEK, "run -b 500k --mode conserve"),
    ((100, 2), (10, 60), FULL, "plan -b 2M --no-smart"),
    ((10, 2), (100, 60), FULL, "plan -b 2M --no-smart"),
])
def test_it_says_what_fits(used, capsys, session, week, what, how):
    used(window("session", *session), window("weekly_all", *week))
    out = said(capsys, "status")[1]
    assert f"\n\n{what}\n\n  laststand {how}\n\n" in out
    assert out.endswith("Claude does not say how many tokens you have left. So begin small, and look here again "
                        "afterwards.\n")


def advised(capsys):
    """The command that laststand proposes, without its name."""
    return said(capsys, "status")[1].split("\n  laststand ")[1].split("\n")[0].split()


@pytest.mark.parametrize("percent, hours, mode", [(39, 4 / 3, "burn"), (90, 3, "conserve")])
def test_what_it_advises_is_a_command_that_runs(used, capsys, repo, sessions, monkeypatch, percent, hours, mode):
    monkeypatch.chdir(repo)
    used(window("session", percent, hours))
    assert said(capsys, *advised(capsys), "-y")[0] == 0
    [run] = records(repo)
    assert run["mode"] == mode and len(sessions) == len(run["jobs"]) > 0


def test_what_it_calls_free_is_free(used, capsys, repo, sessions, monkeypatch):
    """Whatever stands in the settings: the limit is reached, and what goes beyond it can cost money."""
    monkeypatch.chdir(repo)
    laststand.HOME.mkdir()
    (laststand.HOME / "config.toml").write_text("[settings]\nsmart = true\n")
    used(window(percent=100), paid=True)
    code, out, _ = said(capsys, *advised(capsys))
    assert code == 0 and "\nplan: " in f"\n{out}" and not sessions


@pytest.mark.parametrize("hours, told", [
    (0.001, "resets today at 12:00, in 1 min"), (0.2, "resets today at 12:12, in 12 min"),
    (2, "resets today at 14:00, in 2 h"), (11.9999, "resets tomorrow at 00:00, in 12 h"),
    (13.5, "resets tomorrow at 01:30, in 13 h 30 min"), (24, "resets tomorrow at 12:00, in 1 day"),
    (37, "resets on Friday 8 May at 01:00, in 1 day 13 h"),
    (167.5, "resets on Wednesday 13 May at 11:30, in 6 days 23 h"),
])
def test_a_reset_is_told_by_the_clock_and_as_a_time_to_wait(used, capsys, hours, told):
    used(window("weekly_all", 1, hours))
    assert f"  Current week (all models): 1% used, {told}\n" in said(capsys)[1].replace(". If", "\n")


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="Python cannot change the time zone here")
def test_a_reset_is_told_in_the_time_zone_of_the_user(used, capsys, monkeypatch):
    monkeypatch.setenv("TZ", "Etc/GMT-5")  # five hours before UTC, with this sign
    time.tzset()
    try:
        now = datetime.fromisoformat("2026-05-06T10:00:00+00:00").timestamp()
        monkeypatch.setattr(laststand.time, "time", lambda: now)
        used(window(resets_at="2026-05-06T12:30:00.123456+00:00"),
             window("weekly_all", resets_at="2026-05-06T19:30:00Z"))
        out = said(capsys)[1]
        assert "resets today at 17:30, in 2 h 31 min" in out and "resets tomorrow at 00:30, in 9 h 30 min" in out
    finally:
        monkeypatch.undo()
        time.tzset()


@pytest.mark.parametrize("percent, hours, told", [
    (6, 4.4, ". If it goes on like this, 50% will be lost then"), (6, 4.6, ""),  # it takes a tenth of the window
    (50, 2.5, ""), (49, 2.5, ". If it goes on like this, 2% will be lost then"),  # neither more nor less than all of it
    (51, 2.5, ". If it goes on like this, it is used up in about 2 h"),
    (80, 3, ". If it goes on like this, it is used up in about 30 min"),
    (48, 2.65, ". If it goes on like this, it is used up in about 2 h"),  # not in 3 h, that is after the reset
    (49.75, 2.5, ""), (50.25, 2.5, ""),
    (99.9, 4, ". If it goes on like this, it is used up in about 1 min"), (100, 4, ""),
    (0, 1, ". If it goes on like this, 100% will be lost then"),
])
def test_it_tells_where_this_leads(used, capsys, percent, hours, told):
    used(window(percent=percent, hours=hours))
    line = said(capsys)[1].split("\n")[1]
    assert re.fullmatch(rf"  Current session: {int(percent)}% used, resets today at [\d:]+, in [^.]+"  # not all of it
                        + re.escape(told), line), line


@pytest.mark.parametrize("login, told", [
    (KEY_LOGIN, "paid by: an API account, billed per token (key from ANTHROPIC_API_KEY). Your Claude plan is not used; "
                "to use it, unset the key\n\n"),
    (PLAN_LOGIN, f"paid by: {PLAN}\n  Claude Code does not say how much of it is used. Before version 2.1.273 it "
                 "cannot\n\n"),
])
def test_nothing_is_made_up_if_nobody_says_it(monkeypatch, capsys, login, told):
    answer_auth(monkeypatch, login, usage="Unknown command: /usage\n")
    code, out, _ = said(capsys)
    assert (code, out) == (0, f"{told}{CALM}\n\n  laststand run -b 500k --mode conserve\n\n")


@pytest.mark.parametrize("command", [[], ["status"]])
def test_without_an_account_it_says_what_is_missing(monkeypatch, capsys, command):
    answer_auth(monkeypatch, {"loggedIn": False})
    code, out, err = said(capsys, *command)
    assert code == 2 and out == "" and err.startswith("error: ") and "log" in err


def test_paid_usage_beyond_the_plan_is_named(used, capsys, repo, sessions):
    line = "\n  Paid usage beyond the plan is on. A run stops where that begins\n"
    used(window(), paid=True)
    assert line in said(capsys)[1] and line in said(capsys, "run", repo, "-b", "1M", "-y", "--mode", "conserve")[1]
    used(window())
    assert "Paid usage" not in said(capsys)[1]


# ----------------------------------------------------------------- the report, whatever becomes of it

ROW = window()


@pytest.mark.parametrize("text, names", [
    ("", []), ("Not logged in\n", []), ("[]\n3\nnull\n", []), ('{"type": "assistant"', []),
    (json.dumps({"usage_report": None}), []), (json.dumps({"usage_report": []}), []),
    (json.dumps({"usage_report": {"session": {}}}), []), (report(rate_limits=None), []),
    (report(rate_limits={"limits": []}), []), (report(rate_limits={"limits": None}), []),
    (report(rate_limits={"limits": 3}), []), (report(rate_limits={"limits": [ROW]}), ["Current session"]),
    (report(rate_limits={"limits": [ROW], "extra_usage": None}), ["Current session"]),
    (report(ROW, rate_limits={"extra_usage": True, "limits": [ROW]}), ["Current session"]),
    # One row that nobody can read does not take the others away.
    (report({}, None, 7, window(percent=None), window(resets_at="9999-12-31T23:59:59+00:00"), ROW),
     ["Current session"]),
    (report(*(window(percent=float(n)) for n in ("nan", "inf", "-inf")), ROW), ["Current session"]),
    # Other programs can end a line at more places than JSON does.
    (json.dumps({"text": "\u2028\x85\x0b", **json.loads(report(ROW).split("\n")[1])}, ensure_ascii=False),
     ["Current session"]),
    (report(ROW, window("weekly_all")) + report(ROW), ["Current session"]),  # the last one counts
    # What is new gets the name that the server has for it.
    (report(window("daily_all", group="daily"), window("weekly_spare", scope={}), window("fresh", group=None)),
     ["Limit (daily all)", "Current week (weekly spare)", "Limit (fresh)"]),
    (report(about("Fable"), window("weekly_scoped", scope={"model": None, "surface": {"display_name": "Cowork"}}),
            window("weekly_scoped", scope={"model": {"id": "x"}}), window("weekly_all")),
     ["Current week (Fable)", "Current week (Cowork)", "Current week (weekly scoped)", "Current week (all models)"]),
    (report(about("Fable\x1b\nerror: none")), ["Current week (Fable error: none)"]),
])
def test_what_cannot_be_read_is_left_out(monkeypatch, text, names):
    """They say that its shape may change. No run may fail for that."""
    answer_auth(monkeypatch, PLAN_LOGIN, usage=text)
    windows, paid = laststand.usage(PLAN, NORMAL)
    assert [w.name for w in windows] == names and paid is False


@pytest.mark.parametrize("rows", [
    [window("weekly_all", 62, 60)],  # there is not always one of the session, for example before the first question
    [about("Fable", 100), window(percent=39, hours=4 / 3)], [about("Fable", 5, 30), window(percent=39, hours=4 / 3)],
])
def test_only_what_all_models_share_decides_what_fits(used, capsys, rows):
    used(*rows)
    assert f"\n\n{BURN}\n\n  laststand run -b 2M --mode burn --deadline " in said(capsys)[1]


@pytest.mark.parametrize("when", [None, "soon", 7, [], "0001-01-01T00:00:00+00:00", "2026-05-04T06:00:00+00:00"])
def test_a_window_without_a_reset(used, capsys, repo, sessions, when):
    """Or with one that makes no sense, for example because the clock of this computer is wrong. What is used of it
    still counts."""
    used(window(resets_at=when), window("weekly_all", 100, resets_at=when))
    assert "\n  Current session: 10% used\n  Current week (all models): 100% used\n\n" in said(capsys)[1]
    assert "the limit of your Claude max plan is reached" in refused(capsys, repo, sessions, "--deadline", "2h")


def test_a_program_gets_the_windows_as_well(used, capsys):
    used(window(percent=39, hours=4 / 3), window("weekly_all", 81, 21), {**about("Fable", 71), "resets_at": None},
         paid=True)
    code, out, _ = said(capsys, "status", "--json")
    assert code == 0 and json.loads(out) == {
        "version": laststand.VERSION, "paid_by": PLAN, "problem": "", "paid_usage": True, "logins": [],
        "next": "laststand run -b 2M --mode burn --deadline 79m", "windows": [
            {"name": "Current session", "kind": "session", "model": "", "used": 39, "resets": NOW.timestamp() + 4800},
            {"name": "Current week (all models)", "kind": "weekly_all", "model": "", "used": 81,
             "resets": NOW.timestamp() + 21 * 3600},
            {"name": "Current week (Fable)", "kind": "weekly_scoped", "model": "Fable", "used": 71, "resets": None}]}
    page = Path(laststand.__file__).with_name("docs").joinpath("scripts.md").read_text(encoding="utf-8")
    part = page.split("\n### `status`\n")[1].split("\n## ")[0]
    assert set(re.findall(r"`([a-z_]+)`", part)) - {"true"} == {*json.loads(out), *json.loads(out)["windows"][0],
                                                                "repos"}


@pytest.mark.parametrize("problem", [OSError("no"), laststand.subprocess.TimeoutExpired("claude", 60)])
def test_a_question_that_nobody_answers(monkeypatch, problem):
    def cli(*_, **__):
        raise problem
    monkeypatch.setattr(laststand, "claude_cli", cli)
    assert laststand.usage(PLAN, NORMAL) == ([], False)


def test_the_question_is_as_isolated_as_a_job(monkeypatch):
    """A repository can have a command of that name. It would cost money."""
    asked = []

    def cli(*args, **more):
        asked.append((args, more))
        raise OSError
    monkeypatch.setattr(laststand, "claude_cli", cli)
    assert laststand.usage(PLAN, NORMAL) == ([], False)
    assert laststand.usage("an API account, billed per token (key from x)", NORMAL) == ([], False)
    # Word for word what the real one was asked when it answered with a report, and for nothing
    assert asked == [(([
        "-p", "/usage", "--output-format", "stream-json", "--verbose", "--restricted", "--strict-mcp-config",
        "--no-session-persistence", "--tools", "", "--max-budget-usd", "0.0001"], NORMAL), {"timeout": 60})]


LAUNCHER = """
import subprocess, sys, time
print({said!r}, flush=True)
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
with open({pid!r}, "w") as fh:
    print(child.pid, file=fh)
time.sleep(60)
"""


@pytest.fixture
def launcher(monkeypatch, tmp_path):
    """A `claude` that answers and does not end. Like many a launcher, it has started another program."""
    pid = tmp_path / "pid"
    script = LAUNCHER.format(said=report(window(percent=100)), pid=str(pid))
    monkeypatch.setattr(laststand, "claude_command", lambda: [sys.executable, "-c", script])
    monkeypatch.setattr(laststand, "claude_cli", lambda args, login, timeout: REAL_CLAUDE_CLI(args, login, 3))

    def ended():
        return laststand.WINDOWS or until(lambda: gone(int(pid.read_text())))
    ended.pid = pid
    return ended


def test_an_answer_counts_even_if_the_program_does_not_end(launcher):
    began = time.monotonic()
    [w], _ = laststand.usage(PLAN, NORMAL)
    assert w.used == 100 and time.monotonic() - began < 30 and launcher()


@pytest.mark.skipif(laststand.WINDOWS, reason="a signal to oneself is the end there")
def test_whoever_interrupts_the_question_leaves_nothing_running(launcher, capsys):
    """Ctrl-C goes to laststand alone: what it starts has a group of its own."""
    def ctrl_c():
        until(lambda: launcher.pid.exists() and launcher.pid.read_text())
        os.kill(os.getpid(), signal.SIGINT)
    threading.Thread(target=ctrl_c).start()
    with pytest.raises(KeyboardInterrupt), laststand.stoppable():
        REAL_CLAUDE_CLI(["-p", "/usage"], NORMAL, 60)
    assert launcher()


# ----------------------------------------------------------------- until when, and with which models

def refused(capsys, repo, sessions, *options):
    """What laststand says to a run that it does not begin, not even with -y."""
    code, out, err = said(capsys, "run", repo, "-b", "2M", "-y", *options)
    assert code == 2 and not sessions and not records(repo) and out.startswith(f"paid by: {PLAN}\n  Current session")
    return err


def test_a_run_that_spends_all_it_can_needs_a_deadline(used, capsys, repo, sessions):
    used(window(percent=39, hours=4 / 3))
    assert refused(capsys, repo, sessions) == (
        "error: mode burn spends all it can, so it has to know until when. Add --deadline 79m, for example. Or spend "
        "little, on what is worth most: --mode conserve\n")
    used(window(percent=90, hours=3))
    assert "Add --deadline 2h, for example" in refused(capsys, repo, sessions)
    (laststand.HOME / "config.toml").write_text('[mode.gentle]\nreserve = 0.5\n')
    assert "mode gentle spends all it can" in refused(capsys, repo, sessions, "--mode", "gentle")
    (laststand.HOME / "config.toml").write_text("[settings]\nthrifty = false\n")
    assert refused(capsys, repo, sessions, "--mode", "conserve").endswith("Add --deadline 2h, for example\n")


@pytest.mark.parametrize("session, week, example", [
    ((10, 4), (60, 0.5), "29m"), ((90, 3), (62, 103), "2h"), ((20, 0.1), (60, 1), "59m"), ((10, 4), (60, 0.1), "15m"),
])
def test_the_example_of_a_deadline_is_not_after_the_end_of_the_week(used, capsys, repo, sessions, session, week,
                                                                     example):
    used(window("session", *session), window("weekly_all", *week))
    assert f"Add --deadline {example}, for example" in refused(capsys, repo, sessions)


@pytest.mark.parametrize("options, settings", [
    (["--deadline", "2h"], ""), ([], '[settings]\ndeadline = "2h"\n'), ([], '[mode.burn]\ndeadline = "2h"\n'),
    (["--mode", "conserve"], ""), (["--mode", "night"], ""), (["--executor", "mock"], ""),
    (["--mode", "calm"], "[mode.calm]\nthrifty = true\n"),
])
def test_what_is_enough_to_begin(used, capsys, repo, sessions, options, settings):
    used(window())
    laststand.HOME.mkdir()
    (laststand.HOME / "config.toml").write_text(settings)
    assert said(capsys, "run", repo, "-b", "2M", "-y", *options)[0] == 0
    assert len(records(repo)) == 1


def test_a_plan_says_what_is_still_missing(used, capsys, repo, monkeypatch):
    """It does not ask how much is used: that takes a few seconds."""
    monkeypatch.setattr(laststand, "usage", lambda *_: pytest.fail("nobody has to know"))
    note = "note: mode burn spends all it can. To run this, add --deadline: until when\n"
    out = said(capsys, "plan", repo, "-b", "2M")[1]
    assert note in out and f"\npaid by: {PLAN}\ntokens count " in out  # and it does not say that nobody knows
    for options in ["--deadline", "2h"], ["--mode", "conserve"]:
        assert "To run this" not in said(capsys, "plan", repo, "-b", "2M", *options)[1]
    assert said(capsys, "scan", repo)[0] == 0
    code, out, _ = said(capsys, "run", repo, "-b", "2M", "--executor", "mock", "-y")
    assert code == 0 and "\npaid by: nobody, this is a mock run\ntokens count " in out and "To run this" not in out


@pytest.mark.parametrize("options", [[], ["--deadline", "2h"], ["--mode", "conserve"], ["--models", "haiku"]])
def test_no_run_begins_once_a_limit_of_all_models_is_reached(used, capsys, repo, sessions, options):
    for rows in ([window(percent=100), window("weekly_all")], [window(), window("weekly_all", 100.0, 50)]):
        used(*rows)
        assert refused(capsys, repo, sessions, *options) == (
            "error: the limit of your Claude max plan is reached, and laststand does not go beyond it\n")


def test_a_model_whose_own_limit_is_reached_is_left_out(used, capsys, repo, sessions):
    used(window(), about("Opus", 100), about("Sonnet", 99))
    code, out, _ = said(capsys, "run", repo, "-b", "1M", "-y", "--deadline", "2h")
    assert code == 0 and sessions and "opus" not in sessions
    # The same as with --models haiku,sonnet: the budget is counted in tokens of the strongest one that is left.
    counting = "tokens count at the price of sonnet: a haiku token is 0.05"
    assert "\nnote: without opus: that limit is reached\n" in out and f"\n{counting}\n" in out
    assert records(repo)[0]["counting"] == counting


@pytest.mark.parametrize("limit, model, left", [
    ("Opus", "opus", []), ("Opus 5.6", "opus", []), ("Claude Opus", "claude-opus-5-6", []),
    ("Fable", "claude-fable-5-2[1m]", []), ("Opus 5.6", "sonnet", ["sonnet"]),
    ("Claude Opus 5.6", "claude-sonnet-5-6", ["claude-sonnet-5-6"]), ("5.6", "claude-opus-5-6", ["claude-opus-5-6"]),
])
def test_the_name_of_a_limit_and_that_of_its_model(limit, model, left):
    """Nobody says what names the server has for them."""
    window = laststand.Window("weekly_scoped", "x", 100, 0, limit)
    assert [m for m in [model] if not window.only_for(m)] == left


def test_an_account_that_is_billed_per_token_has_no_windows(capsys, repo, sessions, monkeypatch):
    """It can spend too much in the middle of the week as well."""
    answer_auth(monkeypatch, KEY_LOGIN)
    code, out, err = said(capsys, "run", repo, "-b", "1M", "-y")
    assert code == 2 and "Add --deadline 2h, for example" in err and out.count("\n") == 1
    code, out, _ = said(capsys, "run", repo, "-b", "1M", "-y", "--deadline", "2h")
    assert code == 0 and "to use it, unset the key\ntokens count at the price of opus" in out


def test_a_run_needs_a_model_that_is_left(used, capsys, repo, sessions):
    used(window(), about("Opus", 100))
    assert refused(capsys, repo, sessions, "--models", "opus", "--deadline", "2h") == (
        "error: the limit of opus in your Claude max plan is reached. Name other models with --models\n")


def test_a_limit_of_something_else_stops_nothing(used, capsys, repo, sessions):
    used(window(), about("Fable", 100), window("weekly_scoped", 100, scope={"surface": {"display_name": "Cowork"}}),
         window("fresh", 100, group="monthly"))
    code, out, _ = said(capsys, "run", repo, "-b", "1M", "-y", "--deadline", "2h")
    assert code == 0 and "note: without" not in out and sessions


def test_the_question_comes_with_the_windows(used, capsys, repo, sessions, monkeypatch):
    asked = []
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda q: asked.append(capsys.readouterr().out) or "n")
    used(window(percent=39, hours=4 / 3), window("weekly_all", 62, 103), about("Fable", 10, 1))
    laststand.main(["run", str(repo), "-b", "1M", "--deadline", "2h"])
    assert (f"\npaid by: {PLAN}\n  Current session: 39% used, resets today at 13:20, in 1 h 20 min. If it goes on like "
            "this, 47% will be lost then\n  Current week (all models): 62% used, ") in asked[0]
    note = "\nnote: Current session: that resets before the deadline. What runs after it uses up the next one\n"
    assert note in asked[0] and asked[0].count("that resets before") == 1 and not sessions
    for options in ["--deadline", "1h"], ["--mode", "conserve"], ["--mode", "conserve", "--deadline", "2h"]:
        laststand.main(["run", str(repo), "-b", "1M", *options])
        assert "that resets before" not in asked[-1]
