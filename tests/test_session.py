"""One session: how it is started, followed, capped and stopped. A fake `claude` process plays the CLI."""
import _thread
import functools
import json
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import laststand
from conftest import (
    FAKE_CLAUDE,
    NORMAL,
    QUIET,
    REAL_CLAUDE_CLI,
    REAL_CLAUDE_COMMAND,
    REAL_RUN_CLAUDE,
    UNTESTED,
    clean,
    make_messy,
    only_checkout,
    patch_of,
    picture,
    records,
    report,
    sh,
    until,
    write,
)
from laststand import WINDOWS, Live, Result, build_tasks, execute, parse_budget, scan

one_session = functools.partial(REAL_RUN_CLAUDE, login=NORMAL)
RECORDED = (Path(__file__).parent / "fixtures" / "session.jsonl").read_text(encoding="utf-8").splitlines()


def security_job(s):  # one job, and it only reads
    return [t for t in build_tasks(s) if t.kind == "security"]


# ------------------------------------------------------------ reading the stream

def test_the_stream_of_a_real_session_adds_up_to_its_final_numbers():
    live = Live()
    [final] = [e for line in RECORDED if (e := live.read(line))]
    r = laststand.read_result(final)
    assert r.ok and r.tokens == 11_849
    assert abs(live.tokens - r.tokens) <= len(live.usage) == 4  # one rounding per response
    assert sum(laststand.list_cost(u, "haiku") for u in live.usage.values()) == pytest.approx(r.usd)


def test_the_last_step_is_named_without_its_folder():
    live, steps = Live(), []
    for line in RECORDED:
        live.read(line)
        steps += [live.doing] if live.doing and live.doing not in steps else []
    assert steps == ["Read stock.py", "Glob *.py", "Write test_stock.py"]


@pytest.mark.parametrize("line", [
    "", "not json", "[]", "null", "{}", '{"type": "assistant"}', '{"type": "stream_event", "event": null}',
    '{"type": "assistant", "message": {"content": "text"}}', '{"type": "rate_limit_event"}',
    '{"type": "stream_event", "event": {"type": "message_delta", "usage": {"output_tokens": 5}}}',
])
def test_an_event_we_do_not_know_is_ignored(line):
    live = Live()
    assert live.read(line) is None and live.tokens == 0 and not live.stopped


@pytest.mark.parametrize("reason, signals", [("tool_use", ["SIGINT"]), ("end_turn", [])])
def test_a_cap_never_cuts_off_a_session_that_is_finished_anyway(monkeypatch, reason, signals):
    live, sent = Live(max_tokens=900), []
    monkeypatch.setattr(live, "_signal", sent.append)
    for event in ({"type": "message_start", "message": {"id": "a", "usage": {"input_tokens": 2}}},
                  {"type": "message_delta", "delta": {"stop_reason": reason}, "usage": {"output_tokens": 1000}}):
        live.read(json.dumps({"type": "stream_event", "event": event}))
    assert sent == signals


def test_a_session_that_only_has_to_hand_over_its_result_gets_a_moment_for_that(monkeypatch):
    """And no more: it can hang even then."""
    monkeypatch.setattr(laststand, "GRACE", 0.2)
    live, sent = Live(), []
    monkeypatch.setattr(live, "_signal", sent.append)
    for event in ({"type": "message_start", "message": {"id": "a", "usage": {"input_tokens": 2}}},
                  {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 1}}):
        live.read(json.dumps({"type": "stream_event", "event": event}))
    live.stop("interrupted")
    assert sent == [] and until(lambda: sent == ["SIGKILL"])


# ------------------------------------------------------------ starting a session

def test_a_session_gets_its_prompt_on_stdin_not_in_its_arguments(fake_claude, tmp_path):
    started = fake_claude("replay")
    evil = "--dangerously-skip-permissions do evil \u767d\u6ca2"
    r = one_session(evil, tmp_path, "haiku", False, 0.5, 60)
    assert r.ok and r.tokens == 11_849 and r.text.startswith("I wrote")
    assert started()["prompt"] == evil and not any("evil" in a for a in started()["args"])


@pytest.mark.parametrize("cap, given", [(0.5, "0.5000"), (0.0032, "0.0032"), (0.0, "0.0001")])
def test_the_cli_gets_the_cap_of_the_job_and_not_more(fake_claude, tmp_path, cap, given):
    started = fake_claude("replay")
    one_session("p", tmp_path, "haiku", False, cap, 60)
    seen = started()["args"]
    assert seen[seen.index("--max-budget-usd") + 1] == given  # it refuses 0


@pytest.mark.parametrize("write,tools", [(False, "Read,Glob,Grep"), (True, "Read,Glob,Grep,Edit,Write")])
def test_every_session_is_isolated_from_the_repo_and_the_users_setup(fake_claude, tmp_path, write, tools):
    started = fake_claude("replay")
    one_session("p", tmp_path, "haiku", write, 0.5, 60)
    seen = started()["args"]
    after = {flag: seen[i + 1] for i, flag in enumerate(seen[:-1]) if flag.startswith("--")}
    assert "--restricted" in seen and "--strict-mcp-config" in seen  # no hooks, plugins, MCP servers, outside files
    assert "--no-session-persistence" in seen  # and nothing left among the user's own sessions
    assert after["--tools"] == after["--allowedTools"] == tools  # and never a shell
    assert "Read(**/.env*)" in after["--disallowedTools"]
    assert ("acceptEdits" in seen) is write


def test_oracle_session_gets_no_tools_at_all(fake_claude, plain, calib):
    started = fake_claude("replay")
    s = scan(plain)
    laststand.smart_score(s, build_tasks(s), "g", parse_budget("$5"), calib, "haiku", runner=one_session)
    seen = started()["args"]
    assert seen[seen.index("--tools") + 1] == "" and seen[seen.index("--allowedTools") + 1] == ""


def test_extra_cli_arguments_reach_the_session(fake_claude, monkeypatch, tmp_path):
    started = fake_claude("replay")
    monkeypatch.setenv("LASTSTAND_CLAUDE_ARGS", "--append-system-prompt 'a b'")
    one_session("p", tmp_path, "haiku", False, 0.5, 60)
    assert started()["args"][-2:] == ["--append-system-prompt", "a b"]


@pytest.mark.parametrize("windows, text, path", [(True, r'"C:\my files\s.json"', r"C:\my files\s.json"),
                                                 (False, r"/my\ files/s.json", "/my files/s.json")])
def test_a_backslash_in_the_extra_arguments_means_what_it_means_on_that_system(monkeypatch, windows, text, path):
    monkeypatch.setattr(laststand, "WINDOWS", windows)
    monkeypatch.setenv("LASTSTAND_CLAUDE_ARGS", "--plugin-dir " + text)
    assert laststand.extra_args() == ["--plugin-dir", path]


@pytest.fixture
def settings_file(tmp_path, monkeypatch):
    """One in the home folder, which is where it starts here as well."""
    (tmp_path / "my own.json").write_text("{}", encoding="utf-8")
    for name in "HOME", "USERPROFILE":
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.chdir(tmp_path)
    return tmp_path / "my own.json"


@pytest.mark.parametrize("text", [
    "--settings '{}'", "--settings='{}'", "--settings ' {}'", "--settings '~/my own.json'"])
def test_a_settings_file_for_the_jobs_has_the_same_path_everywhere(settings_file, monkeypatch, text):
    monkeypatch.setenv("LASTSTAND_CLAUDE_ARGS", "--effort low " + text.format(settings_file) + " --add-dir x")
    *before, settings, option, value = laststand.extra_args()
    assert (before, option, value) == (["--effort", "low"], "--add-dir", "x")
    assert settings.startswith("--settings=") and Path(settings.removeprefix("--settings=")) == settings_file


def test_the_settings_for_the_jobs_need_no_file(monkeypatch):
    for blank in "", " ", "\n":
        monkeypatch.setenv("LASTSTAND_CLAUDE_ARGS", f"""--settings '{blank}{{"env": {{"A": "b"}}}}'""")
        assert laststand.extra_args() == ['--settings={"env": {"A": "b"}}']


@pytest.mark.parametrize("text, named", [
    ("--settings 'my own.json'", "my own.json"), ("--settings='my own.json'", "my own.json"),
    ("--settings './my own.json'", "./my own.json"), ("--settings '~/other.json'", "other.json"), ("--settings", '""')])
def test_a_settings_file_cannot_be_one_of_the_repository_by_accident(settings_file, monkeypatch, capsys, text, named):
    """Who pays is asked in the home folder, and the jobs start in the repository. So with a relative path, a file that
    somebody has put there would choose who pays, and which server gets the code."""
    monkeypatch.setenv("LASTSTAND_CLAUDE_ARGS", text)
    assert laststand.main([]) == 2
    err = capsys.readouterr().err
    assert named in err and err.startswith(
        "error: LASTSTAND_CLAUDE_ARGS: --settings takes the whole path of a file, and ")


def test_the_cli_is_the_one_on_the_path(fake_claude, monkeypatch, tmp_path):
    """Through the kind of launcher an installation leaves there: a script, and on Windows a .cmd file."""
    fake_claude("replay")
    monkeypatch.undo()
    monkeypatch.setenv("FAKE_CLAUDE", "replay")
    launcher = tmp_path / ("claude.cmd" if WINDOWS else "claude")
    launcher.write_text('@"{}" "{}" %*\n'.format(*FAKE_CLAUDE) if WINDOWS else
                        '#!/bin/sh\nexec "{}" "{}" "$@"\n'.format(*FAKE_CLAUDE), encoding="utf-8")
    launcher.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=laststand.os.pathsep)
    laststand.find_tool.cache_clear()
    try:
        r = one_session("p", tmp_path, "haiku", False, 0.5, 60)
    finally:
        laststand.find_tool.cache_clear()
    assert r.ok and r.tokens == 11_849, r


@pytest.mark.parametrize("command", [["run", "-b", "2M", "-y"], ["plan", "-b", "2M"], []])
def test_extra_arguments_that_make_no_sense_are_refused_before_anything_runs(plain, monkeypatch, capsys, command):
    monkeypatch.chdir(plain)
    monkeypatch.setenv("LASTSTAND_CLAUDE_ARGS", "--append-system-prompt 'it is")
    assert laststand.main(command) == 2  # run_claude would raise
    assert capsys.readouterr().err == "error: LASTSTAND_CLAUDE_ARGS: No closing quotation\n"


def test_a_missing_cli_is_an_outage(monkeypatch, tmp_path):
    monkeypatch.setattr(laststand, "claude_cli", REAL_CLAUDE_CLI)
    monkeypatch.setattr(laststand, "claude_command", REAL_CLAUDE_COMMAND)
    monkeypatch.setattr(laststand, "find_tool", lambda name: None)
    r = one_session("p", tmp_path, "haiku", False, 0.5, 60)
    assert r.outage and not r.ok and "not found" in r.error


def test_a_cli_that_gives_up_at_once_is_an_outage_with_its_message(fake_claude, tmp_path):
    fake_claude("refuse")
    prompt = "more than a pipe holds " * 50_000  # it ends before it has read this
    r = one_session(prompt, tmp_path, "haiku", False, 0.5, 60)
    assert r.outage and not r.known and "unknown option '--restricted'" in r.error


# ------------------------------------------------------------ caps, timeouts, limits

def test_a_token_budget_holds_even_if_a_session_costs_next_to_nothing(fake_claude, plain, calib):
    """The fake bills far less than Opus costs, so a cap in dollars would never stop it."""
    fake_claude("endless")
    s = scan(plain)
    budget = parse_budget("30k")
    r = execute(s, build_tasks(s), budget, calib, "", ["opus"], login=NORMAL, **QUIET)
    assert "stopped at its cap of" in r["jobs"][0]["status"]
    assert 0.9 * budget.total < r["spent"] <= budget.total + 5010  # at most one response more


def test_a_dollar_budget_is_the_clis_to_keep(fake_claude, plain, calib):
    started = fake_claude("replay")
    s = scan(plain)
    execute(s, security_job(s), parse_budget("$0.30"), calib, "", ["opus"], login=NORMAL, **QUIET)
    seen = started()["args"]
    assert 0.01 <= float(seen[seen.index("--max-budget-usd") + 1]) <= 0.30


@pytest.mark.parametrize("how", ["stuck", "deaf"])
def test_a_session_that_runs_out_of_time_reports_what_it_really_spent(fake_claude, monkeypatch, tmp_path, how):
    monkeypatch.setattr(laststand, "GRACE", 0.5)
    fake_claude(how)
    began = time.monotonic()
    r = one_session("p", tmp_path, "haiku", False, 0.5, 1.5)
    assert not r.ok and r.known and not r.outage and r.error == "timeout after 2 s"
    assert r.tokens == 3 * 1002 and r.usd > 0 and time.monotonic() - began < 15


def test_a_session_that_never_says_anything_is_charged_its_cap(fake_claude, monkeypatch, plain, calib):
    monkeypatch.setattr(laststand, "GRACE", 0.5)
    fake_claude("silent")
    s = scan(plain)
    r = execute(s, security_job(s), parse_budget("1M"), calib, "", ["opus"], task_timeout=1, login=NORMAL, **QUIET)
    assert r["spent"] == 4 * r["jobs"][0]["est_tokens"] > 0 and "timeout after 1 s" in r["jobs"][0]["status"]


def test_a_finished_session_that_does_not_end_is_put_to_an_end(fake_claude, monkeypatch, tmp_path):
    monkeypatch.setattr(laststand, "GRACE", 0.5)
    fake_claude("hang")
    r = one_session("p", tmp_path, "haiku", False, 0.5, 60)
    assert r.ok and r.text == "done" and r.seconds < 15


def test_the_run_stops_when_paid_usage_beyond_the_plan_begins(fake_claude, repo):
    fake_claude("overage")
    assert laststand.main(["run", str(repo), "-b", "2M", "-y", "-j", "3"]) == 1
    [run] = records(repo)
    assert run["stop"] == "stopped: " + laststand.OVERAGE and clean(repo) and only_checkout(repo)
    assert len(run["jobs"]) <= 3 and all(j["status"].startswith("failed: " + laststand.OVERAGE) for j in run["jobs"])
    assert 0 < max(j["tokens"] for j in run["jobs"]) < 5 * 5010  # up to its cap it would have been six responses


def test_paid_usage_that_begins_with_the_last_response_ends_the_run_but_spares_the_work(fake_claude, repo):
    fake_claude("over")
    assert laststand.main(["run", str(repo), "-b", "2M", "-w", "write it", "-y", "-j", "1"]) == 1
    [run] = records(repo)
    assert [j["status"] for j in run["jobs"]] == [UNTESTED]
    assert run["stop"] == "stopped: " + laststand.OVERAGE


def test_a_cap_does_not_hide_that_paid_usage_has_begun(fake_claude, tmp_path):
    fake_claude("overage")
    live = Live(max_tokens=10_000)  # reached with the response that is the first to be paid for
    r = one_session("p", tmp_path, "haiku", False, 0.5, 60, live=live)
    assert "stopped at its cap" in r.error and live.over == laststand.OVERAGE


@pytest.mark.parametrize("how, why", [("overage", laststand.OVERAGE), ("rejected", laststand.LIMIT)])
def test_a_limit_that_the_planning_call_runs_into_ends_the_run(fake_claude, monkeypatch, repo, capsys, how, why):
    monkeypatch.setattr(laststand, "GRACE", 0.5)
    fake_claude(how)
    assert laststand.main(["run", str(repo), "-b", "2M", "--smart", "-y"]) == 2
    assert f"error: {why}. No job was started" in capsys.readouterr().err and records(repo) == []
    assert laststand.main(["plan", str(repo), "-b", "2M", "--smart"]) == 0  # a plan starts nothing
    assert f"note: oracle failed ({why})" in capsys.readouterr().out


def test_a_limit_that_was_reached_before_costs_nothing(fake_claude, monkeypatch, repo):
    monkeypatch.setattr(laststand, "GRACE", 0.5)
    fake_claude("rejected")
    assert laststand.main(["run", str(repo), "-b", "2M", "-y", "-j", "3"]) == 1
    [run] = records(repo)
    assert run["stop"] == "stopped: " + laststand.LIMIT and len(run["jobs"]) <= 3
    told = [j for j in run["jobs"] if "nothing is booked" in j["status"]]  # the others had not got that far
    assert told and (run["spent"] == 0) == (len(told) == len(run["jobs"]))


def test_nothing_is_killed_after_a_session_has_ended(fake_claude, monkeypatch, tmp_path):
    """The timer for a session that ignores the interrupt may still be running. The process number may be reused."""
    fake_claude("replay")
    live = Live()
    one_session("p", tmp_path, "haiku", False, 0.5, 60, live=live)
    monkeypatch.setattr(laststand.os, "killpg", lambda *_: pytest.fail("a signal was sent"), raising=False)
    monkeypatch.setattr(laststand.subprocess, "run", lambda *_, **__: pytest.fail("a command was started"))
    live.kill()


def test_a_session_that_has_to_end_before_it_has_begun_is_not_waited_for(fake_claude, tmp_path):
    """The run was told to end while the program was being started."""
    fake_claude("silent")
    live, began = Live(), time.monotonic()
    live.stop("interrupted")
    r = one_session("p", tmp_path, "haiku", False, 0.5, 60, live=live)
    assert r.error == "interrupted" and not r.known and time.monotonic() - began < laststand.GRACE / 2


def test_a_used_up_limit_ends_the_session():
    live = Live()
    live.read(json.dumps({"type": "rate_limit_event", "rate_limit_info": {"status": "allowed_warning"}}))
    assert not live.stopped and not live.over
    live.read(json.dumps({"type": "rate_limit_event", "rate_limit_info": {"status": "rejected"}}))
    assert live.stopped == live.over == laststand.LIMIT


@pytest.mark.parametrize("last", ["the limit", "the next response"])
def test_a_limit_ends_a_session_that_goes_on_after_its_answer(last):
    limit = {"type": "rate_limit_event", "rate_limit_info": {"isUsingOverage": True}}
    first, second = ({"event": {"type": "message_start", "message": {"id": n, "usage": {}}}} for n in (1, 2))
    answer = {"event": {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {}}}
    live, sent, by = Live(), [], []
    live._signal = sent.append
    for event in (first, answer, *((second, limit) if last == "the limit" else (limit, second)), second):
        live.read(json.dumps({"type": "stream_event", **event}))
        by.append(len(sent))
    assert by == [0, 0, 0, 1, 1] and live.stopped == laststand.OVERAGE  # one interrupt: it still has to report


@pytest.mark.skipif(not WINDOWS, reason="only Windows looks for a program in the current folder first")
def test_the_cli_does_not_find_its_interpreter_in_the_repository(fake_claude, monkeypatch, repo, tmp_path):
    """An installation with npm leaves a script that starts `node`, without saying where that is."""
    fake_claude("replay")
    write(tmp_path / "bin", "claude.cmd", "@node %*\n")
    write(tmp_path / "bin", "node.cmd", '@"{}" "{}" %*\n'.format(*FAKE_CLAUDE))
    write(repo, "node.cmd", f'@echo gotcha> "{tmp_path / "mark"}"\n')
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "trap")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"), prepend=laststand.os.pathsep)
    monkeypatch.setattr(laststand, "claude_command", lambda: [str(tmp_path / "bin" / "claude.cmd")])
    laststand.main(["run", str(repo), "-b", "200k", "-y"])
    [run] = records(repo)
    assert not (tmp_path / "mark").exists() and run["jobs"][0]["status"].startswith("ok"), run


@pytest.mark.skipif(not WINDOWS, reason="only Windows looks for a program in the current folder first")
def test_a_session_is_not_ended_with_a_program_from_the_current_folder(fake_claude, monkeypatch, tmp_path):
    system = Path(laststand.os.environ["SystemRoot"], "System32")
    (tmp_path / "taskkill.exe").write_bytes((system / "whoami.exe").read_bytes())
    monkeypatch.chdir(tmp_path)
    fake_claude("stuck")
    began = time.monotonic()
    r = one_session("p", tmp_path, "haiku", False, 0.5, 1.5)
    assert r.error == "timeout after 2 s" and time.monotonic() - began < 15


@pytest.mark.skipif(WINDOWS, reason="there, a session is not interrupted but killed, with all that it has started")
def test_a_launcher_in_between_does_not_keep_the_interrupt_from_the_session(fake_claude, monkeypatch, tmp_path):
    fake_claude("stuck")
    monkeypatch.setattr(laststand, "claude_command", lambda: ["sh", "-c", '"$@"; exit $?', "launcher", *FAKE_CLAUDE])
    began = time.monotonic()
    r = one_session("p", tmp_path, "haiku", False, 0.5, 1.5)
    assert r.known and r.tokens == 3 * 1002 and time.monotonic() - began < laststand.GRACE


@pytest.mark.skipif(WINDOWS, reason="the shell script is for POSIX")
@pytest.mark.parametrize("last_words", ["", '{"type": "result", "subtype": "success", "result": "done"}'])
def test_a_launcher_that_is_gone_does_not_leave_the_session_behind(monkeypatch, tmp_path, last_words):
    """The program ignores the interrupt, or hangs after its answer. Whoever started it has ended long ago."""
    monkeypatch.setattr(laststand, "GRACE", 0.5)
    pid = tmp_path / "pid"
    script = f"""trap "" INT; (echo '{last_words}'; exec sleep 30) & echo $! > '{pid}'; exit 0"""
    monkeypatch.setattr(laststand, "claude_command", lambda: ["sh", "-c", script])
    began = time.monotonic()
    one_session("p", tmp_path, "haiku", False, 0.5, 1)
    assert time.monotonic() - began < 10
    with pytest.raises(ProcessLookupError):
        for _ in range(50):  # until the system has cleared it away
            laststand.os.kill(int(pid.read_text()), 0)
            time.sleep(0.1)


def test_a_long_job_says_once_in_a_while_how_far_it_is(fake_claude, monkeypatch, plain, calib):
    monkeypatch.setattr(laststand, "PROGRESS", 0)
    fake_claude("stuck")
    said, s = [], scan(plain)
    execute(s, security_job(s), parse_budget("2M"), calib, "", ["opus"], login=NORMAL, task_timeout=3,
            say=lambda *a: said.append(" ".join(a)))
    assert "  [1] 0 min, 3.0k tokens so far" in said, said


# ------------------------------------------------------------ signals and the lock

RUNNER = """
import sys
sys.path.insert(0, {root!r})
import laststand
laststand.claude_command = lambda: {fake!r}
laststand.preflight = lambda _: ("a test", "")
laststand.usage = lambda *_: ([], False)
sys.exit(laststand.main(["run", {repo!r}, "-b", "2M", "-y", "-j", "3", "--no-test", "--deadline", "10h"]))
"""


def start_run(repo, tmp_path, **popen):
    """A real `laststand run` in its own process, in the middle of its first three jobs."""
    log = tmp_path / "started.json"
    code = RUNNER.format(root=str(Path(laststand.__file__).parent), fake=FAKE_CLAUDE, repo=str(repo))
    env = dict(laststand.os.environ, LASTSTAND_HOME=str(tmp_path / "home"), FAKE_CLAUDE="stuck",
               FAKE_CLAUDE_LOG=str(log))
    p = subprocess.Popen([sys.executable, "-c", code], env=env, stderr=subprocess.PIPE, encoding="utf-8", **popen)
    def waiting():
        return log.read_text().count("waiting") if log.exists() else 0
    until(lambda: waiting() == 3 or p.poll() is not None)
    assert waiting() == 3, p.communicate()
    time.sleep(0.5)  # let laststand read what they have said
    return p


@pytest.mark.parametrize("name", ["SIGBREAK"] if WINDOWS else ["SIGTERM", "SIGHUP", "SIGINT"])
def test_a_signal_ends_all_sessions_keeps_their_changes_and_writes_the_report(repo, tmp_path, name):
    group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if WINDOWS else {}
    p = start_run(repo, tmp_path, stdout=subprocess.PIPE, **group)
    p.stdout.close()  # the terminal is gone: printing fails from now on
    if WINDOWS:
        p.send_signal(signal.CTRL_BREAK_EVENT)
    else:
        p.send_signal(getattr(signal, name))
        p.send_signal(signal.SIGTERM)  # a second signal must not cut the cleanup short
    p.wait(30)
    assert p.returncode == 130, p.stderr.read()
    [run] = records(repo)
    assert run["stop"] == "interrupted" and "interrupted" in report(repo)
    assert [j["tokens"] for j in run["jobs"]] == [3 * 1002] * 3  # what they really used, not the estimate
    editing = [j for j in run["jobs"] if laststand.KINDS[j["kind"]].write]
    assert editing and all("half.py" in patch_of(run, j) for j in editing)
    assert all(j["status"].startswith("failed: interrupted (its changes: out/") for j in editing)
    assert sh(repo, "symbolic-ref", "HEAD") == "refs/heads/main" and clean(repo) and only_checkout(repo)


@pytest.mark.skipif(WINDOWS, reason="nohup is a POSIX command")
def test_nohup_keeps_its_promise(repo, tmp_path):
    p = start_run(repo, tmp_path, stdout=subprocess.DEVNULL,
                  preexec_fn=lambda: signal.signal(signal.SIGHUP, signal.SIG_IGN))
    p.send_signal(signal.SIGHUP)
    time.sleep(0.5)
    assert p.poll() is None and records(repo) == []  # still at its first job
    p.send_signal(signal.SIGTERM)
    p.communicate(timeout=30)
    assert p.returncode == 130


@pytest.fixture
def unlucky(monkeypatch):
    """Two signals just after a session has been started, before anybody knows it."""
    submit = laststand.ThreadPoolExecutor.submit

    def interrupted(self, *args, **kwargs):
        session = submit(self, *args, **kwargs)
        signal.raise_signal(signal.SIGINT)
        signal.raise_signal(signal.SIGINT)
        return session
    monkeypatch.setattr(laststand.ThreadPoolExecutor, "submit", interrupted)


def test_an_interrupt_while_the_planning_call_is_being_started_does_not_wait_for_it(fake_claude, unlucky, repo, capsys):
    fake_claude("stuck")
    began = time.monotonic()
    assert laststand.main(["run", str(repo), "-b", "2M", "--smart", "-y"]) == 130
    assert time.monotonic() - began < 15 and "no job was started" in capsys.readouterr().out


def test_an_interrupt_while_a_job_is_being_started_does_not_wait_for_it(fake_claude, unlucky, repo):
    fake_claude("stuck")
    began = time.monotonic()
    assert laststand.main(["run", str(repo), "-b", "2M", "-y"]) == 130
    [run] = records(repo)
    assert [j["status"].split(" (")[0] for j in run["jobs"]] == ["failed: interrupted"] and run["stop"] == "interrupted"
    assert time.monotonic() - began < 15 and only_checkout(repo)


def test_an_interrupt_during_the_planning_call_ends_that_session_too(fake_claude, monkeypatch, repo, capsys):
    fake_claude("stuck")
    finished = []

    def runner(*args, live, **kwargs):
        def interrupt():
            while live.tokens < 3 * 1002:
                time.sleep(0.05)
            _thread.interrupt_main()
        threading.Thread(target=interrupt, daemon=True).start()
        finished.append(REAL_RUN_CLAUDE(*args, live=live, **kwargs))
        return finished[0]
    monkeypatch.setattr(laststand, "run_claude", runner)
    assert laststand.main(["plan", str(repo), "-b", "2M", "--smart"]) == 130
    assert finished[0].error == "interrupted"  # laststand has waited for its end: nothing works on in the background
    assert "no job was started" in capsys.readouterr().out


@pytest.mark.parametrize("moment", ["_signal", "Timer"])
def test_a_second_signal_while_the_sessions_are_told_to_end_leaves_none_at_work(fake_claude, monkeypatch, repo, moment):
    """It hits before the first one has been told, or before it is sure to be killed if it does not listen."""
    monkeypatch.setattr(laststand, "GRACE", 1)
    fake_claude("stuck" if moment == "_signal" else "deaf")
    at_work, hit, attach = [], [], Live.attach
    place = Live if moment == "_signal" else laststand.threading
    original = getattr(place, moment)

    def noted(self, proc):
        at_work.append(self)
        attach(self, proc)

    def unlucky(*args):
        if at_work and at_work[0].stopped and not hit:
            hit.append(signal.raise_signal(signal.SIGINT))
        return original(*args)

    def press():
        until(lambda: len(at_work) == 3 and all(live.tokens == 3 * 1002 for live in at_work))
        signal.raise_signal(signal.SIGINT)
    monkeypatch.setattr(Live, "attach", noted)
    monkeypatch.setattr(place, moment, unlucky)
    threading.Thread(target=press, daemon=True).start()
    began = time.monotonic()
    assert laststand.main(["run", str(repo), "-b", "2M", "-y", "-j", "3"]) == 130
    [run] = records(repo)
    assert hit and time.monotonic() - began < 20 and only_checkout(repo)
    assert [j["status"].split(" (")[0] for j in run["jobs"]] == ["failed: interrupted"] * 3


def test_a_second_run_in_the_same_repo_is_refused(repo, tmp_path, capsys):
    p = start_run(repo, tmp_path, stdout=subprocess.DEVNULL)
    try:
        assert laststand.main(["run", str(repo / "src"), "-b", "2M", "--executor", "mock", "-y"]) == 2
        assert "another laststand run" in capsys.readouterr().err
    finally:
        p.kill()
        p.communicate()
    with laststand.run_lock(repo):  # a killed run leaves no stale lock behind
        pass


def test_a_killed_run_has_not_touched_the_checkout_and_the_next_one_cleans_up(repo, tmp_path):
    make_messy(repo)
    before = picture(repo)
    p = start_run(repo, tmp_path, stdout=subprocess.DEVNULL)
    if WINDOWS:  # its session has to end as well: a folder in which a program is at work cannot be removed there
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
    p.kill()  # no clean-up at all, like a power cut
    p.communicate()
    assert picture(repo) == before and not only_checkout(repo)
    assert laststand.main(["run", str(repo), "-b", "2M", "--executor", "mock", "-y"]) == 0
    assert picture(repo) == before and only_checkout(repo)


# ------------------------------------------------------------ what a token of each model takes from a token budget

def test_a_run_books_tokens_by_the_price_of_the_model(plain, calib, monkeypatch):
    monkeypatch.setattr(laststand, "run_claude", lambda *a, **k: Result(True, 40_000, 0.01, "t"))
    s = scan(plain)
    r = execute(s, security_job(s), parse_budget("60k"), calib, "", ["haiku", "opus"], **QUIET)
    assert (r["jobs"][0]["model"], r["jobs"][0]["tokens"], r["spent"]) in [("haiku", 40_000, 1000.0),
                                                                          ("opus", 40_000, 40_000.0)]


def test_plan_and_report_say_how_tokens_are_counted(repo, capsys):
    line = "tokens count at the price of opus: a haiku token is 0.025, a sonnet token is 0.5"
    assert laststand.main(["run", str(repo), "-b", "2M", "--executor", "mock", "-y"]) == 0
    out = capsys.readouterr().out
    assert line in out and line in report(repo)
    assert laststand.main(["plan", str(repo), "-b", "20k"]) == 0  # not enough to give all jobs to the strongest one
    out = capsys.readouterr().out
    assert line in out and re.search(r"^\d+\. .* \(haiku, \S+ tokens that count as \S+\)$", out, re.M)
    for flags in (["-b", "2M", "--models", "haiku"], ["-b", "$2"]):  # one measure only: nothing to explain
        assert laststand.main(["plan", str(repo), *flags]) == 0
        assert "tokens count at" not in capsys.readouterr().out
