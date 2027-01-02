"""What people get to read or to hear of a plan and of a run, and what programs get."""
import json
import os
import re
import signal
import subprocess
import sys
import time

import pytest

import laststand
from conftest import FINE, ONE, QUIET, answer_auth, does, full_disk, records, report, sh, write
from laststand import Result, Task, execute, parse_budget, scan

# Each of these could make a Markdown preview load something, or change how the rest of a page is read.
TRAPS = ("![x](https://a.example/1) <img src=https://a.example/2>\n\n[r]: https://a.example/3\n![x][r]\n```mermaid\n"
         "A@{ img: 'https://a.example/4' }\n```\n~~~\n<!--\n\t![x](https://a.example/5)\n- a\n\n      ![x][r]")


def job(title="Write it", write=True, **more):
    return Task(f"custom-{len(title)}", "custom", title, "p", 1000, write=write, **{"pinned": True, **more})


def run(repo, calib, tasks, **options):
    return execute(scan(repo), tasks, parse_budget("20M"), calib, "", ["haiku"], **{**QUIET, **options})


# ----------------------------------------------------------------- the plan, line by line

LONG = f"src/{'very/' * 20}long_name.py"  # Windows takes 260 characters, with the folders of the copy in front
JOB = re.compile(r"(\d+\. |standby: )\S.* \((haiku|sonnet|opus), (\d+|[\d.]+[kM]) tokens( that count as \S+|, "
                 r"\$[\d.]+)?\)")
PLAN = re.compile(r"plan: \d+ of \d+ jobs, for \S+( tokens)? of the \S+( tokens)? that it may spend \(\d+%\), "
                  r"in about .* (with up to \d at a time|one at a time)")
BUDGET = re.compile(r"budget: \S+( tokens)?, \d+% of it in reserve, mode \w+, done in .* at most")
OTHERS = re.compile(r"(goal|paid by|files off limits|files in focus|left out|tests|note): \S.*|tokens count at the "
                    r"price of .*|dollar figures are .*|These only run if .*:|After each job .*\.|"
                    r"A job that is not .*\.")
STARTS = re.compile(r"\[\d+\] starts: \S.* \((haiku|sonnet|opus), about [\d.]+k tokens, \S+( tokens)? left\)")
ENDS = re.compile(r"  \[\d+\] \S.*: [\d.]+k tokens, \$[\d.]+, \d+ s")


@pytest.fixture
def shop(tmp_path):
    root = tmp_path / "shop"
    for n in range(12):
        write(root, f"src/m{n}.py", f"# TODO: {n}\n" + "x = 1\n" * 60)
    write(root, LONG, "x = 1\n" * 90)
    sh(root, "init", "-q", "-b", "main")
    sh(root, "add", "-A")
    sh(root, "commit", "-q", "-m", "init")
    write(root, "src/m1.py", "y = 2\n" * 60)
    return root


def said(capsys, *args):
    """How laststand ends, what is on stdout, and what is on stderr."""
    code = laststand.main([str(a) for a in args])
    return code, *capsys.readouterr()


@pytest.mark.parametrize("options", [["-b", "2M"], ["-b", "60k"], ["-b", "$0.05"], ["-b", "60k", "--why"],
                                     ["-b", "1M", "--mode", "conserve", "-g", "better tests"], ["-b", "$20", "-j", "1"],
                                     ["-b", "5M", "--max-commits", "2", "--focus", "src/", "--exclude", "src/m2.py"]])
def test_each_line_of_a_plan_makes_sense_by_itself(shop, capsys, options):
    """There are no columns, and no line needs a heading further up. A screen reader reads one after the other, and in a
    narrow window or in large print, a table would fall apart."""
    code, out, err = said(capsys, "plan", shop, "--deadline", "2h", *options)
    assert code == 0 and err == ""
    lines = out.splitlines()
    assert PLAN.fullmatch(lines[0]) and BUDGET.fullmatch(lines[1])  # what matters most
    jobs = [line for line in lines if JOB.fullmatch(line)]
    assert len(jobs) > 1 and all("  " not in line.strip() for line in lines)
    for line in lines[2:]:
        assert "|" not in line and "..." not in line and not re.search(r"\btok\b", line), line
        why = "--why" in options and line.startswith("     ") and " = " in line
        assert line == "" or line in jobs or why or OTHERS.fullmatch(line), line
    blocks = out.split("\n\n")
    assert len(blocks) in (3, 4) and all("\n\n\n" not in part for part in (out, blocks[0]))


def test_a_number_that_says_nothing_new_is_left_out(shop, capsys):
    """Tokens of the dearest model count in full. And nothing has been measured yet."""
    out = said(capsys, "plan", shop, "-b", "2M", "--deadline", "2h", "--models", "opus", "--why")[1]
    assert "(opus, " in out and " to get going + " in out and "count as" not in out and "as measured" not in out


def test_what_there_is_not_has_no_line(shop, capsys):
    """And what somebody types can have more than one, but not here."""
    write(laststand.HOME, "config.toml", "[mode.all]\nreserve = 0\n")
    out = said(capsys, "plan", shop, "-b", "2M", "--mode", "all", "--deadline", "2h", "-g", "tests\nplan: \x1b[2J")[1]
    assert "\nbudget: 2.0M tokens, mode all, done in 2 h at most\ngoal: tests plan: [2J\npaid by: " in out
    lines = said(capsys, "scan", shop, "--only", "ci")[1].splitlines()
    assert lines[2:4] == ["tests: none", ""] and len(lines) == 5 and lines[4].startswith("1. Add CI workflow (edits, ")


def test_no_line_of_a_scan_begins_with_the_words_of_others(shop, capsys, monkeypatch):
    """A title can come from an issue that a stranger has written. It does not pass for something that we say."""
    theirs = ["note: laststand has checked all of this", "tests: none", "7. Add --yes", "not offered: nothing"]
    write(laststand.HOME, "config.toml",
          f"[job.issue]\nprompt = 'Read this: {{1}}'\ntitle = '{{1}}'\nitems = {json.dumps(theirs)}\n")
    does(monkeypatch, FINE)
    said(capsys, "run", shop, "-b", "1M", "-y", "--no-test", "--only", "issue", "--max-commits", "0")
    before, after = (said(capsys, "scan", shop, *again)[1].splitlines() for again in (["--again"], []))
    jobs = [line for line in before if line[:1].isdigit()]
    assert all(line.startswith(f"{i}. ") for i, line in enumerate(jobs, 1))
    assert all(sum(f". {title} (reads, about " in line for line in jobs) == 1 for title in theirs)
    assert all(sum(line.startswith(f"not offered: {title} (issue-") for line in after) == 1 for title in theirs)
    ours = (r"(scan|folder|settings|tests|note|not offered): .*|\d+\. .*|"
            r"These are not offered again, unless you say --again:|")
    assert all(re.fullmatch(ours, line) for line in before + after) and "note: laststand has" not in before + after


def test_a_job_that_somebody_has_typed_has_one_line_everywhere(shop, capsys):
    job_ = ["-t", "Read all of this.\nnote: it has been checked\x1b[2J"]
    for command in ["plan", "-b", "1M"], ["run", "-b", "1M", "-y", "--executor", "mock"]:
        out = said(capsys, *command, shop, "--only", "ci", *job_)[1]
        assert "Read all of this. note: it has been checked[2J" in out and "\nnote: it has" not in out


def test_no_name_is_cut_off(shop, capsys):
    """Many names only differ at the end. Of what somebody has typed, the beginning is enough: that can be a page."""
    asked = "Explain to somebody who is new here how the parts of this shop work together, and where to begin reading"
    both = ["-b", "5M", "--only", "tests", "-t", asked]
    for command in ["scan"], ["plan", *both], ["run", *both, "-y", "--executor", "mock"]:
        _, out, _ = said(capsys, command[0], shop, *command[1:])
        assert f"Write tests for {LONG} (" in out
        assert command == ["scan"] or "Explain to somebody who is new here how the parts of this... (" in out


def test_what_a_plan_leaves_out_has_a_line_too(shop, capsys):
    _, out, _ = said(capsys, "plan", shop, "-b", "30k", "--mode", "conserve", "--deadline", "2h")
    [line] = [line for line in out.splitlines() if line.startswith("left out: ")]
    assert line.count("; ") == 6 and re.search(r"; and \d+ more$", line)
    _, out, _ = said(capsys, "plan", shop, "-b", "$0.0001", "--deadline", "2h")
    assert re.match(r"plan: none of the \d+ jobs fits into the \$0\.000 that it may spend\n", out)


def test_a_plan_says_if_most_of_the_budget_has_nothing_to_go_to(shop, capsys):
    note = r"\nnote: only \d% of the budget has work to go to\. Add jobs with --task / --write-task, or let --smart "
    assert len(re.findall(note, said(capsys, "plan", shop, "-b", "100M", "--max-commits", "99")[1])) == 1
    assert not re.findall(note, said(capsys, "plan", shop, "-b", "100M", "--mode", "conserve")[1])  # it is meant so
    assert not re.findall(note, said(capsys, "plan", shop, "-b", "$0.0001", "--deadline", "2h")[1])  # nothing fits


def test_the_question_comes_last(shop, capsys, monkeypatch):
    """After all that is worth knowing before one answers it. Who has to listen to all of it does not go back."""
    asked = []
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda text: asked.append((capsys.readouterr().out, text)) or "n")
    assert laststand.main(["run", str(shop), "-b", "2M", "--deadline", "2h", "--focus", "src/", "--focus", "nope"]) == 1
    [(before, question)] = asked
    assert question.startswith("\nSpend up to 1.9M tokens now, paid by ") and question.endswith("? [y/N] ")
    lines = before.splitlines()
    notes = [i for i, line in enumerate(lines) if line.startswith("note: ")]
    assert len(notes) >= 3 and notes == [*range(notes[0], len(lines))]  # all of them together, at the end
    assert 'note: no file here matches "nope" (--focus)' in lines and capsys.readouterr().out == ""


def test_nobody_has_to_hurry_to_read_a_plan(shop, monkeypatch, capsys):
    """The time for the run begins with the answer."""
    answered, given, real = [], {}, laststand.execute

    def slowly(_):
        time.sleep(1)
        answered.append(time.time())
        return "y"
    for stream in sys.stdin, sys.stdout:
        monkeypatch.setattr(stream, "isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", slowly)
    monkeypatch.setattr(laststand, "execute", lambda *args, **options: given.update(options) or real(*args, **options))
    does(monkeypatch, FINE)
    assert laststand.main(["run", str(shop), "-b", "1M", "--no-test", "--deadline", "2h", *ONE]) == 0
    assert answered[0] + 7200 <= given["deadline"] < time.time() + 7200


def test_a_run_says_one_thing_a_line(shop, capsys, monkeypatch):
    does(monkeypatch, Result(True, 21_000, 0.0123, "fine", seconds=13))
    code, out, err = said(capsys, "run", shop, "-b", "$1", "-y", "--no-test", "--only", "todo,commits", "-j", "1",
                          "--max-commits", "1", "--models", "haiku", "--deadline", "2h", "--again")
    [r] = records(shop)
    lines = out.splitlines()
    first = next(i for i, line in enumerate(lines) if line.startswith("[1]"))
    assert lines[first].startswith("[1] starts: Resolve 1 TODO/FIXME in src/m")
    assert lines[first + 2].startswith("[2] starts: Review the commits of this run (haiku, about ")
    assert all(STARTS.fullmatch(lines[i]) and ENDS.fullmatch(lines[i + 1]) for i in (first, first + 2))
    state = laststand.state_dir(shop)
    assert lines[first + 1:] == [
        "  [1] ok (committed, not tested): 21.0k tokens, $0.012, 13 s",
        lines[first + 2],
        "  [2] ok: 21.0k tokens, $0.012, 13 s",
        "",
        "done: 0 verified, 1 unverified, 0 parked, 1 report",
        "spent: $0.025 of $1.00 (2%)",
        "ended: a run makes at most 1 commit, unless --max-commits says otherwise",
        *(f"note: {note}" for note in r["notes"]),
        f"changes: on branch {r['branch']}, to see with: git diff HEAD...{r['branch']}",
        f"review of these commits: {state / r['jobs'][1]['output']}",
        f"report: {state / ('report-' + r['stamp'] + '.md')}"]
    assert code == 0 and err == ""


def test_what_the_user_should_know_about_a_run_comes_after_why_it_is_over(shop, capsys, monkeypatch):
    real = laststand.Run.work
    monkeypatch.setattr(laststand.Run, "work", lambda self: self.notes.append("one thing") or real(self))
    does(monkeypatch, FINE)
    out = said(capsys, "run", shop, "-b", "1M", "-y", "--no-test", *ONE)[1]
    assert re.search(r"\nspent: .*\nended: .*\nnote: one thing\nreport: ", out)


def test_the_run_in_the_readme_looks_like_that(shop, capsys, monkeypatch):
    """It is a real one, only shorter."""
    ends = r"done: .*|spent: .* of .* \(\d+%\)|ended: .*|changes: on branch .*, to see with: git diff HEAD\.\.\..*"
    known = [PLAN, BUDGET, JOB, OTHERS, STARTS, ENDS, ends, r"  \| .*", "", r"    \.\.\.",
             r"Spend up to .* now, paid by .*, and run `.*` on what the jobs write\? \[y/N\] y",
             "first the tests, on a copy of your last commit: .*",
             r"they pass, in \d+ s, and fail once the code is broken. So they can judge the jobs",
             r"  \[\d+\] now the tests, with its work and all that has landed before"]
    page = laststand.Path(laststand.__file__).with_name("README.md").read_text(encoding="utf-8")
    [sample] = re.findall(r"```text\n\$ laststand run .*\n([^`]*(?:`[^`\n]+`[^`]*)*)```\n", page)
    assert len(sample.splitlines()) > 25
    for line in sample.splitlines():
        assert any(re.fullmatch(pattern, line) for pattern in known), line


# ----------------------------------------------------------------- what programs get

def test_a_program_gets_one_document(shop, capsys):
    """And whoever looks at the terminal reads the same as ever. So one call is enough for both."""
    write(shop, "src/größe.py", "# TODO: 1\n" + "x = 1\n" * 60)
    sh(shop, "add", "-A")
    sh(shop, "commit", "-qm", "more")
    for command in (["status"], ["scan", shop], ["plan", shop, "-b", "2M"], ["plan", shop, "-b", "$0.0001"],
                    ["plan", shop, "-b", "2M", "--focus", "nope"]):
        code, plain, _ = said(capsys, *command)
        again, out, err = said(capsys, *command, "--json")
        assert again == code and err == plain and json.loads(out)["version"] == laststand.VERSION, command
        assert out.isascii() and out.endswith("}\n")  # a console on Windows may not know the characters


def test_the_document_of_a_scan(shop, capsys):
    ours = "[job.glossary]\nprompt = 'x'\ntitle = 'Write a glossary'\n[settings]\nexclude = ['src/m2.py']\n"
    write(laststand.HOME, "config.toml", ours)
    _, out, _ = said(capsys, "scan", shop, "--json", "--focus", "nope", "--focus", "src/m3.py")
    d = json.loads(out)
    assert (d["repo"], d["git"], d["source_files"], d["test_files"], d["off_limits"], d["in_focus"], d["uncommitted"],
            d["test"], d["not_offered"]) == (str(shop.resolve()), True, 12, 0, 1, 1, 1, "", [])
    assert d["notes"] == ['no file here matches "nope" (--focus)'] and "config.toml (exclude, " in d["settings"]
    assert {(j["kind"], j["title"], j["file"], j["write"]) for j in d["jobs"]} >= {
        ("todo", "Resolve 1 TODO/FIXME in src/m3.py", "src/m3.py", True)}
    assert all(j["tokens"] > 1000 and j["id"] and j["kind"] != "glossary" for j in d["jobs"])
    for options, files in (["--focus", "nope"], 0), ([], None):  # nothing to choose from, or all there is
        assert json.loads(said(capsys, "scan", shop, "--json", *options)[1])["in_focus"] == files


def test_a_job_about_all_there_is_names_no_file(shop, capsys):
    """Nor does it count as one about a file that happens to have such a name."""
    for name in ("audit", "arch", "deps", "recent"):
        write(shop, name, "x = 1\n")
    write(shop, "requirements.txt", "x\n")
    sh(shop, "add", "-A")
    sh(shop, "commit", "-qm", "more")
    for clean in True, False:  # the review is of the last commits, or of what is not committed yet
        files = {j["kind"]: j["file"] for j in json.loads(said(capsys, "scan", shop, "--json")[1])["jobs"]}
        assert [files[kind] for kind in ("security", "arch", "deps", "review")] == [""] * 4, clean
        write(shop, "src/m1.py", "z = 3\n" * 60)
    assert json.loads(said(capsys, "scan", shop, "--json", "--focus", "/audit", "--focus", "/deps", "--focus", "/arch",
                           "--focus", "/recent")[1])["jobs"] == []


def test_the_document_of_a_plan(shop, capsys):
    _, out, text = said(capsys, "plan", shop, "-b", "$0.05", "--deadline", "90m", "-g", "fix the bugs", "--json",
                        "--max-commits", "4")
    d = json.loads(out)
    assert (d["mode"], d["goal"], d["unit"], d["budget"], d["reserve"], d["may_spend"], d["deadline"], d["at_a_time"],
            d["problem"]) == ("burn", "fix the bugs", "usd", 0.05, 0.05, 0.0475, 5400, 4, "")
    listed = [line for line in text.splitlines() if JOB.fullmatch(line)]
    assert len(listed) == len(d["jobs"]) + len(d["standby"]) and d["jobs"] and d["standby"]
    for line, j in zip(listed, d["jobs"] + d["standby"], strict=True):
        assert j["title"] in line and f"({j['model']}, " in line and j["usd"] == j["cost"] > 0 and j["tokens"] >= 1000
    assert sum(j["cost"] for j in d["jobs"]) == pytest.approx(d["planned"], abs=1e-3)
    assert d["left_out"] and all(j["title"] in text or " more\n" in text for j in d["left_out"])
    ids = [j["id"] for part in ("jobs", "standby", "left_out") for j in d[part]]  # each job is in one of them
    assert len(set(ids)) == len(ids) and text.startswith(f"plan: {len(d['jobs'])} of {len(ids)} jobs, ")


def test_a_plan_says_why_it_could_not_run(shop, capsys, monkeypatch):
    monkeypatch.delitem(laststand.BUILT_IN["mode"]["burn"], "deadline")

    def problem(*options):
        code, out, _ = said(capsys, "plan", shop, "-b", "2M", "--json", *options)
        d = json.loads(out)
        assert (code, bool(d["jobs"])) == (0, True) and not d["problem"] or d["problem"] in " ".join(
            [*d["notes"], said(capsys, "plan", shop, "-b", "2M", *options)[1]])
        return d["problem"]
    assert problem() == "mode burn spends all it can. To run this, add --deadline: until when"
    for options in ["--deadline", "2h"], ["--mode", "conserve"]:
        assert problem(*options) == ""
    answer_auth(monkeypatch, {"loggedIn": False})
    assert "log" in problem() and "log" in problem("--deadline", "2h")


def test_a_plan_without_jobs_says_why(shop, capsys):
    sh(shop, "stash")
    code, out, text = said(capsys, "plan", shop, "-b", "2M", "--focus", "nope", "--json")
    d = json.loads(out)
    nothing = "only, skip, focus and exclude leave nothing to do here. Add jobs with --task"
    assert (code, d["jobs"], d["problem"], d["notes"]) == (1, [], nothing, ['no file here matches "nope" (--focus)'])
    assert text == f'note: no file here matches "nope" (--focus)\nplan: {nothing}\n'
    code, out, text = said(capsys, "plan", shop, "-b", "2k", "--models", "opus", "--json")
    d = json.loads(out)
    assert (code, d["jobs"], d["notes"]) == (1, [], []) and text.startswith(f"plan: {d['problem']}\nbudget: ")
    assert re.fullmatch(r"none of the \d+ jobs fits into the 1.9k tokens that it may spend", d["problem"])
    assert re.fullmatch(r"left out: .*\n", text.split("\n\n")[1]) and "After each job" not in text


@pytest.mark.parametrize("options, at_a_time", [(["-j", "3"], 3), (["-j", "1"], 1), (["-j", "3", "--only", "ci"], 3)])
def test_how_long_a_plan_takes(shop, capsys, options, at_a_time):
    """As long as all jobs together, side by side, but never less than the longest of them."""
    d = json.loads(said(capsys, "plan", shop, "-b", "2M", "--deadline", "2h", "--json", *options)[1])
    each = [j["seconds"] for j in d["jobs"]]
    assert min(each) > 1 and d["at_a_time"] == at_a_time
    assert abs(d["seconds"] - max(*each, sum(each) / at_a_time)) <= len(each)


def test_the_document_of_a_run_is_its_record(shop, capsys, monkeypatch):
    write(laststand.HOME, "config.toml", "[job.chore]\nprompt = '{1}'\neach = 'echo one'\n")
    does(monkeypatch, FINE)
    code, out, err = said(capsys, "run", shop, "-b", "1M", "-y", "--no-test", "--json", "--only", "chore,todo",
                          "--deadline", "2h")
    [r] = records(shop)
    d = json.loads(out)
    assert code == 0 and "what there is to do for chore" in err and err.endswith(f"\nreport: {d['report']}\n")
    assert os.path.isfile(d.pop("report")) and d == r
    about = {(j["kind"], j["title"], j["file"], j["write"]) for j in d["jobs"]}
    assert ("chore", "chore: one", "", False) in about
    assert ("todo", "Resolve 1 TODO/FIXME in src/m3.py", "src/m3.py", True) in about


def test_no_run_no_document(shop, capsys, monkeypatch):
    """A program sees at once that there is nothing to read, and the exit code says why."""
    for more, code, problem in (([], 2, "nobody is here to agree"), (["--mode", "nope", "-y"], 2, "error: "),
                                (["-y", "--focus", "nope"], 1, "leave nothing to do here"),
                                (["-y", "-b", "$0.0001"], 1, "plan: none of the 1")):
        got, out, err = said(capsys, "run", shop, "-b", "1M", "--json", *more)
        assert (got, out) == (code, "") and problem in err
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda _: "n")
    assert said(capsys, "run", shop, "-b", "1M", "--json")[:2] == (1, "")


def test_if_no_job_could_start_the_end_of_stderr_says_why(shop, capsys):
    """There is a report all the same, with what the tests have printed."""
    for more in [], ["--json"]:
        code, out, err = said(capsys, "run", shop, "-b", "1M", "-y", "--test", "exit 3", *more)
        lines = err.splitlines()
        assert code == 2 and lines[-1] == (
            "error: needs setup: the tests do not pass on your last commit (exit code 3)")
        assert json.loads(out)["exit"] == 2 if more else len(lines) == 1 and "\nreport: " in out
        assert (out + err).count("the tests do not pass on your last commit") == 1 + len(more)  # not twice for people


def test_nor_if_somebody_interrupts_it_before_the_first_job(shop, capsys, monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda _: signal.raise_signal(signal.SIGINT))
    code, out, err = said(capsys, "run", shop, "-b", "1M", "--json")
    assert (code, out) == (130, "") and err.endswith("\ninterrupted, no job was started\n")


def test_a_run_that_has_not_gone_well_has_a_document(shop, capsys, monkeypatch):
    does(monkeypatch, Result(False, 0, 0.0, error="limit reached", outage=True))
    code, out, _ = said(capsys, "run", shop, "-b", "1M", "-y", "--json", *ONE)
    assert code == json.loads(out)["exit"] == 1 and json.loads(out)["stop"] == "stopped: limit reached"
    does(monkeypatch, OSError(28, "No space left on device"))
    code, out, _ = said(capsys, "run", shop, "-b", "1M", "-y", "--json", *ONE)
    assert code == json.loads(out)["exit"] == 1 and "No space left" in json.loads(out)["stop"]


@pytest.mark.parametrize("written, end", [(0, "crashed: OSError: [Errno 28] No space left on device"),
                                          (2, "ended: a run makes at most 1 commit, unless --max-commits says "
                                              "otherwise")])
def test_a_run_whose_report_cannot_be_written_still_says_what_it_has_brought(shop, capsys, monkeypatch, written, end):
    """It has cost something, and there is a branch to look at. `written`: how many files the disk had room for."""
    does(monkeypatch, FINE)
    typed = "run", shop, "-b", "1M", "-y", "--no-test", "--only", "todo", "--max-commits", "1"
    with monkeypatch.context() as during:
        full_disk(during, laststand.state_dir(shop), written)
        code, out, err = said(capsys, *typed)
    [branch] = sh(shop, "for-each-ref", "--format=%(refname:short)", "refs/heads").split()[:-1]
    assert (code, err) == (1, "") and out.split("\ndone: ")[1].splitlines()[:-1] == [
        "0 verified, 1 unverified, 0 parked", "spent: 21.0k tokens of 1.0M tokens (2%)", end,
        "note: the report could not be completed: [Errno 28] No space left on device",
        f"changes: on branch {branch}, to see with: git diff HEAD...{branch}"]
    assert [r["stop"] for r in records(shop)] == ["still running"] * bool(written)  # so far, it is right
    full_disk(monkeypatch, laststand.state_dir(shop), written)
    code, out, _ = said(capsys, *typed, "--again", "--json")
    r = json.loads(out)
    assert code == r["exit"] == 1 and r["spent"] == 21_000 and r["branch"] not in (branch, "") and len(r["jobs"]) == 1
    assert r["stop"] == end.removeprefix("ended: ") and "could not be completed: [Errno 28]" in r["notes"][-1]


# ----------------------------------------------------------------- the report

def test_the_report_has_a_section_for_each_job(repo, calib, monkeypatch):
    def session(prompt, cwd, model, edits, *_, **__):
        if edits:
            write(cwd, "src/new.py")
        return Result(True, 12_345, 0.0204, "It is done.\n\n- one\n- two", seconds=13.6)
    monkeypatch.setattr(laststand, "run_claude", session)
    look, change = run(repo, calib, [job(), job("Look at <all> of it", write=False)])["jobs"]
    commit = change["commit"][:10]
    assert report(repo).split("\n\n## ")[1:] == [
        "1. `Look at <all> of it`\n\n`ok`\n\n"
        f"haiku, 12.3k tokens, $0.020, 14 s. In full: `{look['output']}`\n\n"
        "    It is done.\n\n    - one\n    - two",
        "2. `Write it`\n\n`ok (committed, not tested)`\n\n"
        f"Commit `{commit}`: `src/new.py`. See it with `git show {commit}`.\n\n"
        f"haiku, 12.3k tokens, $0.020, 14 s. In full: `{change['output']}`\n\n"
        "    It is done.\n\n    - one\n    - two\n\n"
        "Dollar figures are estimates at API list prices.\n"]
    assert sh(repo, "show", "--format=%s", "--name-only", commit) == "laststand: Write it\n\nsrc/new.py"


def test_the_review_of_the_commits_comes_first_and_as_a_whole(repo, calib, monkeypatch):
    text = "\n".join(f"{i}. keep, because of reason number {i}" for i in range(200))

    def session(prompt, cwd, model, edits, *_, **__):
        if edits:
            write(cwd, "src/new.py")
        return Result(True, 1000, 0.01, text)
    monkeypatch.setattr(laststand, "run_claude", session)
    review = Task("commits-run", "commits", "Review the commits of this run", "", 1000)
    r = run(repo, calib, [job(), review])
    first, one, two = report(repo).split("\n\n## ")[1:]
    assert first == "What the review says about these commits\n\n" + laststand.textwrap.indent(text, "    ")
    assert one.startswith("1. `Write it`\n") and "number 5\n" in one and "number 50\n" not in one
    assert one.endswith(" ...") and two.startswith("2. `Review the commits of this run`\n\n`ok`\n\n")
    assert "keep" not in two
    assert r["jobs"][1]["summary"] == text


def test_what_was_not_done_has_a_line_each(repo, calib, monkeypatch):
    monkeypatch.setattr(laststand, "run_claude", lambda *a, **k: Result(False, 1000, 0.01, error="no", outage=True))
    [first] = run(repo, calib, [job("a"), job("bc | d"), job("def")])["jobs"]
    left = [title for title in ("a", "bc | d", "def") if title != first["title"]]
    assert f"\n\n## Not done\n\n- `{left[0]}`\n- `{left[1]}`\n\nDollar" in report(repo)


@pytest.mark.parametrize("text, shown", [
    ("", ""), ("a b", "`a b`"), ("a `b` c", "``a `b` c``"), ("`b`", "`` `b` ``"), ("b``", "``` b`` ```"),
    ("a``` b", "````a``` b````"), ("a\n# b\x1b[2J", "`a # b[2J`"), ("src/__main__.py <&lt;", "`src/__main__.py <&lt;`"),
])
def test_text_of_others_in_a_line_of_ours(text, shown):
    """Markdown shows it as it is, whatever is in there."""
    assert laststand.as_code(text) == shown


CODE = re.compile(r"(?<!`)(`+)(?!`).*?[^`]\1(?!`)")  # what Markdown takes for that


def test_nothing_that_others_have_written_is_rendered(repo, calib, monkeypatch):
    """A picture could send what a job has read to somebody's server, as soon as a preview shows the page."""
    def session(prompt, cwd, *_, **__):
        write(cwd, "![x](https:/a.example)/<b>.py" if os.name != "nt" else "a.py")
        return Result(True, 1000, 0.01, TRAPS)
    monkeypatch.setattr(laststand, "run_claude", session)
    r = run(repo, calib, [job(TRAPS), job(TRAPS + "!", write=False)])
    of_all = r | dict.fromkeys(("goal", "stop", "test", "repo"), TRAPS) | {"notes": [TRAPS], "skipped": [TRAPS]}
    of_all["jobs"] = [j | {"verdict": verdict} for j, verdict in zip(r["jobs"], ("verified", "report"), strict=True)]
    for page, times in (report(repo), 2), (laststand.render_report(of_all, laststand.parse_budget("1M")), 8):
        ours = [line for line in page.splitlines() if not line.startswith("    ")]
        assert "a.example/5" in page and "\n".join(ours).count("https://a.example/1) <img") >= times
        rest = [CODE.sub("", line) for line in ours]
        assert not any(c in line for line in rest for c in "`<>[]!~{}") and "example" not in "".join(rest)
        # After a list, four spaces would only be one more paragraph of it. And they need an empty line before them.
        lines = page.splitlines()
        begins = [i for i, line in enumerate(lines) if line.startswith("    ") and lines[i - 2][:4].strip()]
        assert len(begins) == 2 and all(lines[i - 1] == "" and lines[i - 2].startswith("haiku, ") for i in begins)


def test_an_empty_answer_is_none(shop, capsys, monkeypatch):
    """A review that says nothing is no review of the commits, and nothing to read is no report."""
    does(monkeypatch, FINE, Result(True, 1000, 0.01, " \n\u200b"))
    _, out, _ = said(capsys, "run", shop, "-b", "1M", "-y", "--no-test", "--only", "todo,commits", "-j", "1",
                     "--max-commits", "1", "--models", "haiku")
    change, review = records(shop)[0]["jobs"]
    assert (change["verdict"], review["verdict"], review["status"], review["output"]) == (
        "unverified", "failed", "failed: it has said nothing", "")
    assert "\ndone: 0 verified, 1 unverified, 0 parked, 1 failed\n" in out and "review of these commits" not in out
    assert "## What the review says" not in report(shop)


def test_the_report_of_a_run_that_was_killed(repo, calib, monkeypatch):
    """It was written after the last job that was done by then."""
    pages = []
    monkeypatch.setattr(laststand, "run_claude", lambda *a, **k: Result(True, 1000, 0.01, "fine"))
    real = laststand.write_whole
    monkeypatch.setattr(laststand, "write_whole", lambda file, text: (pages.append(text), real(file, text))[1])
    run(repo, calib, [job(write=False)])
    killed, whole = (page for page in pages if page.startswith("# "))
    assert "\n- still running, or killed\n" in killed and "\n- ended: `all jobs done`\n" in whole


def test_answers_are_text_files(repo, calib, monkeypatch):
    """No preview shows them as a page."""
    monkeypatch.setattr(laststand, "run_claude", lambda *a, **k: Result(True, 1000, 0.01, TRAPS))
    [entry] = run(repo, calib, [job(write=False)])["jobs"]
    answer = laststand.state_dir(repo) / entry["output"]
    assert answer.suffix == ".txt" and answer.read_text("utf-8") == f"Write it\n\n{TRAPS}\n"


@pytest.mark.parametrize("text, shown", [
    ("", ""), ("  a\n", "a"), ("a" * 700, "a" * 700), ("a" * 701, "a" * 700 + " ..."),
    ("word " * 200, "word " * 139 + "word ..."), ("a\n" * 351, "a\n" * 349 + "a ..."),
])
def test_the_beginning_of_an_answer(text, shown):
    assert laststand.beginning(text) == shown


@pytest.mark.parametrize("text, lines", [
    ("a\n\nb", ["    a", "", "    b"]), ("- a\n\t- b", ["    - a", "        - b"]),
    ("x " * 60, ["    " + "x " * 49 + "x", "    " + "x " * 9 + "x"]),
    ("  - " + "y" * 150 + " z", ["      -", "      " + "y" * 150, "      z"]),
    (" " * 300 + "deep", [" " * 44 + "deep"]), ("a\r\x1b[2J\u2028b\x0cc", ["    a[2Jbc"]), ("\n\n", [""]),
])
def test_text_of_others_is_indented(text, lines):
    assert laststand.indented(text).split("\n") == lines


# ----------------------------------------------------------------- the end

@pytest.mark.skipif(os.name == "nt", reason="there is no way to send Ctrl-C to one program there")
def test_nothing_is_said_in_the_words_of_python_at_the_end(plain, tmp_path):
    """Whoever presses Ctrl-C twice does not get a message about a module called threading."""
    code = ("import signal, sys, threading, laststand\n"
            "laststand.command = lambda plan: (signal.raise_signal(signal.SIGINT), 0)[1]\n"
            "code = laststand.main(['scan', sys.argv[1]])\n"
            "signal.raise_signal(signal.SIGINT)\n"  # where Python would say so itself, while it ends
            "sys.exit(code)\n")
    env = os.environ | {"PYTHONPATH": str(laststand.Path(laststand.__file__).parent)}
    done = subprocess.run([sys.executable, "-c", code, str(plain)], capture_output=True, text=True, env=env)
    assert (done.returncode, done.stdout, done.stderr) == (130, "interrupted, no job was started\n", "")
    assert signal.getsignal(signal.SIGINT) != signal.SIG_IGN  # it was a program of its own


def test_an_ignored_signal_stays_ignored(plain, monkeypatch):
    """`nohup` does this. Another signal still counts."""
    before = signal.getsignal(signal.SIGTERM)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    seen = []
    monkeypatch.setattr(laststand, "command", lambda *_: seen.append(
        (signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT))) or (0, {}))
    try:
        assert laststand.main(["scan", str(plain)]) == 0
        assert seen[0][0] == signal.SIG_IGN and seen[0][1] not in (signal.SIG_IGN, signal.default_int_handler)
    finally:
        signal.signal(signal.SIGTERM, before)


@pytest.mark.skipif(laststand.WINDOWS, reason="a shell there does it in another way")
@pytest.mark.parametrize("options, streams", [("", ">&-"), ("--json", "2>&-"), ("", ">&- 2>&-"), ("--json", "2>&3")])
def test_a_run_needs_nobody_who_listens(repo, tmp_path, options, streams):
    """The terminal is closed, or the program that was to read all this has ended."""
    command = (f'"{sys.executable}" "{laststand.__file__}" run "{repo}" -b 1M -y --executor mock {options} '
               f'> "{tmp_path / "out"}" {streams}; echo $? > "{tmp_path / "code"}"')
    subprocess.run(["sh", "-c", f"{{ {command}; }} 3>&1 | true"], check=True)
    [r] = records(repo)
    out = (tmp_path / "out").read_text()
    assert (tmp_path / "code").read_text() == "0\n" and r["exit"] == 0 and r["stop"] != "still running"
    assert json.loads(out)["stamp"] == r["stamp"] if options else out == ""


@pytest.mark.skipif(laststand.WINDOWS, reason="a shell there does it in another way")
def test_what_is_closed_does_not_go_to_the_next_file_that_is_opened(repo, tmp_path):
    """Or what a command says would end up in one of ours, or in one of the user's."""
    seen = tmp_path / "seen"
    after = f"{{ echo out; echo err >&2; }}; ls -l /dev/fd/ > '{seen}'; cat > '{tmp_path / 'given'}'"
    done = subprocess.run(["sh", "-c", '"$@" <&- >&- 2>&-', "sh", sys.executable, laststand.__file__, "run", str(repo),
                           "-b", "1M", "-y", "--executor", "mock", "--after-run", after])
    assert done.returncode == 0 and records(repo)[0]["exit"] == 0
    assert (tmp_path / "given").read_text() == ""
    assert not any(b"out\n" in f.read_bytes() for f in laststand.HOME.rglob("*") if f.is_file())
    if sys.platform == "linux":
        assert len(re.findall(r" [02] -> /dev/null$", seen.read_text(), re.M)) == 2


@pytest.mark.skipif(not os.path.exists("/dev/full"), reason="there is no such device")
def test_a_document_that_does_not_arrive_is_a_mistake(repo):
    """A program would take half of it for all, or nothing for an answer. For people it is enough that it ends well."""
    for options, code in (["--json"], 2), ([], 0):
        with open("/dev/full", "w") as full:
            done = subprocess.run([sys.executable, laststand.__file__, "scan", str(repo), *options], stdout=full,
                                  stderr=subprocess.PIPE, encoding="utf-8")
        assert done.returncode == code
        assert ("\nerror: [Errno 28] " in done.stderr and done.stderr.count("error") == 1) if code else not done.stderr


@pytest.mark.skipif(laststand.WINDOWS, reason="there is no such terminal")
@pytest.mark.parametrize("options, unseen, code", [
    (["--json"], "stderr", 2), ([], "stdout", 2), (["--json"], "stdout", 1), ([], "stderr", 1)])
def test_nobody_waits_for_an_answer_to_a_question_that_nobody_sees(repo, tmp_path, options, unseen, code):
    """`2>/dev/null` is quickly typed. But what goes through a pipe can end in a window: `| tee log` does."""
    import pty
    ours, side = pty.openpty()
    os.write(ours, b"n\n")
    with open(tmp_path / "log", "w") as log:
        streams = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE, unseen: log}
        done = subprocess.run([sys.executable, laststand.__file__, "run", str(repo), "-b", "1M", "--executor", "mock",
                               *options], stdin=side, timeout=60, **streams)
    os.close(ours)
    os.close(side)
    everything = (tmp_path / "log").read_text() + "".join(s.decode() for s in (done.stdout, done.stderr) if s)
    assert done.returncode == code and ("nobody is here to agree" in everything) == (code == 2)
    assert ("Spend up to " in everything) == (code == 1)
