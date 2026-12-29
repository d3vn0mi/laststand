"""What `laststand clean` lists, what it removes, and above all what it leaves alone."""
import itertools
import re
import sys
import time
from types import SimpleNamespace

import pytest

import laststand
import test_memory
from conftest import records, sh, write
from laststand import Past, Task, scan
from test_memory import commit, do, offered, run
from test_parallel import Team

shop = test_memory.shop


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    """Runs begin a minute apart, and as many days ago as this says. In real life, no two begin in the same second."""
    clock, start = SimpleNamespace(days=0, step=60), time.time() - 3600
    count, real = itertools.count(), time.strftime

    def strftime(how, *when):
        return real(how, *(when or [time.localtime(start - clock.days * 86_400 + clock.step * next(count))]))
    monkeypatch.setattr(time, "strftime", strftime)
    return clock


def clean(capsys, root, *options):
    """How it ends, the lines on stdout, and what is on stderr."""
    capsys.readouterr()
    code = laststand.main(["clean", str(root), *options])
    out, err = capsys.readouterr()
    return code, out.splitlines(), err


def left(root):
    """What earlier runs have left behind: branches and files."""
    state = laststand.state_dir(root)
    files = [f.relative_to(state).as_posix() for f in state.rglob("*") if not f.is_dir() and f.name != "lock"]
    branches = [name for name in sh(root, "for-each-ref", "--format=%(refname:short)", "refs/heads").split()
                if name.startswith("laststand")]
    return branches, sorted(f for f in files if not f.startswith("run-"))


def learned(root):
    """What a run would know about the ones before it."""
    s = scan(root)
    return Past(s).fared, offered(root)[0].keys()


def reads(root, calib, monkeypatch):
    """A run that only makes a report."""
    Team(monkeypatch)
    return run(root, calib, [Task("custom-1", "custom", "read it", "read it", 1000)])


# ------------------------------------------------------------ what is there

def test_where_nothing_ever_ran_nothing_is_left(shop, capsys):
    code, out, err = clean(capsys, shop)
    assert (code, out, err) == (0, ["clean: earlier runs have left nothing here"], "")
    assert not laststand.HOME.exists()  # nor does it leave anything itself


def test_work_that_waits_for_review_stays(shop, calib, monkeypatch, capsys):
    r = do(shop, calib, monkeypatch, "bughunt")
    before = left(shop)
    code, out, err = clean(capsys, shop, "-y")
    assert (code, err) == (0, "") and left(shop) == before and before[0] == [r["branch"]]
    assert out == ["clean: nothing can go",
                   f"keep: {r['branch']} and 4 files: 3 commits are in no other branch",
                   "note: --all would remove this as well"]


def test_the_report_of_the_last_days_stays(shop, calib, monkeypatch, capsys):
    """Nobody can tell whether the user has read it."""
    r = reads(shop, calib, monkeypatch)
    before = left(shop)
    code, out, _ = clean(capsys, shop, "-y")
    assert code == 0 and left(shop) == before and len(before[1]) == 2
    assert out[1] == (f"keep: 2 files of run {r['stamp']}: it has made no commits, and nobody can tell whether you "
                      "have read its report")


def test_after_a_week_it_can_go(shop, calib, monkeypatch, capsys, clock):
    stamps = []
    for clock.days in 7.1, 6.9:
        stamps.append(reads(shop, calib, monkeypatch)["stamp"])
    code, out, _ = clean(capsys, shop, "-y")
    assert code == 0 and {re.sub(r".*(\d{8}-\d{6}).*", r"\1", name) for name in left(shop)[1]} == {stamps[1]}
    assert f"remove: 2 files of run {stamps[0]}: it has made no commits" in out and out[-1] == "removed: 2 files"


# ------------------------------------------------------------ what the user has decided about

def take(root, branch, how):
    """Take over what a run has made, in one of the ways that people do."""
    if how != "fast-forward":
        write(root, "notes.md", "meanwhile\n")
        commit(root, "meanwhile")
    if how in ("fast-forward", "merge"):
        sh(root, "merge", "-q", "--no-edit", branch)
    elif how == "squash":
        sh(root, "merge", "-q", "--squash", branch)
        sh(root, "commit", "-q", "-m", "all of it")
    elif how == "cherry-pick":
        sh(root, "cherry-pick", f"main..{branch}")
    elif how == "rebase":
        sh(root, "switch", "-q", "-c", "mine", branch)
        sh(root, "rebase", "-q", "main")
        sh(root, "switch", "-q", "main")
    elif how == "on a server":  # somebody has merged it there, and the user has only fetched that
        sh(root, "update-ref", "refs/remotes/origin/main", branch)
    elif how == "corrected":
        sh(root, "switch", "-q", branch)
        write(root, "src/a.py", "x = 1\n")
        commit(root, "better")
        sh(root, "switch", "-q", "main")
        sh(root, "merge", "-q", "--squash", branch)
        sh(root, "commit", "-q", "-m", "all of it, corrected")


WAYS = ["fast-forward", "merge", "squash", "cherry-pick", "rebase", "on a server"]


@pytest.mark.parametrize("how", WAYS)
def test_what_was_taken_over_can_go(shop, calib, monkeypatch, capsys, how):
    r = do(shop, calib, monkeypatch, "bughunt")
    take(shop, r["branch"], how)
    knew, record = learned(shop), records(shop)
    code, out, err = clean(capsys, shop, "-y")
    assert (code, err, left(shop)) == (0, "", ([], []))
    assert out == ["clean: 1 branch and 4 files can go",
                   f"remove: {r['branch']} and 4 files: all of its work is in other branches",
                   "removed: 1 branch and 4 files"]
    assert learned(shop) == knew and records(shop) == record  # the next run buys nothing twice
    assert clean(capsys, shop)[1] == ["clean: earlier runs have left nothing here"]


# ------------------------------------------------------------ the question

@pytest.fixture
def asked(monkeypatch):
    """Somebody sits there, and answers with what is in here. Afterwards it has the questions."""
    answers = []

    def answer(question):
        reply = answers.pop(0)
        answers.append(question)
        if isinstance(reply, type):
            raise reply
        return reply() if callable(reply) else reply
    for stream in sys.stdin, sys.stdout:
        monkeypatch.setattr(stream, "isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", answer)
    return answers


def two_runs(shop, calib, monkeypatch):
    """One whose work was taken over, and one whose work waits."""
    first, second = (do(shop, calib, monkeypatch, kind) for kind in ("bughunt", "security"))
    take(shop, first["branch"], "squash")
    again = do(shop, calib, monkeypatch, "docs", work=lambda folder, *_: write(folder, "README.md", "# Better\n"))
    return first, second, again


def test_without_a_yes_nothing_goes(shop, calib, monkeypatch, capsys, asked):
    take(shop, do(shop, calib, monkeypatch, "bughunt")["branch"], "merge")
    before = left(shop)
    for reply in ("", "n", "what?", EOFError):  # the last one is Ctrl-D
        asked[:] = [reply]
        assert clean(capsys, shop)[0] == 1 and asked == ["\nRemove 1 branch and 4 files? [y/N] "]
        assert left(shop) == before
    asked[:] = ["y"]
    code, out, _ = clean(capsys, shop)
    assert (code, out[-1], left(shop)) == (0, "removed: 1 branch and 4 files", ([], []))


def test_whoever_interrupts_it_hears_that_nothing_is_gone(shop, calib, monkeypatch, capsys, asked):
    take(shop, do(shop, calib, monkeypatch, "bughunt")["branch"], "merge")
    before = left(shop)
    asked[:] = [KeyboardInterrupt]
    code, out, err = clean(capsys, shop)
    assert (code, out[-1], err, left(shop)) == (130, "interrupted, nothing was removed", "", before)


def test_if_nobody_is_there_to_answer_nothing_goes(shop, calib, monkeypatch, capsys):
    take(shop, do(shop, calib, monkeypatch, "bughunt")["branch"], "merge")
    before = left(shop)
    code, out, err = clean(capsys, shop)
    assert code == 2 and left(shop) == before
    assert out[-1].startswith("remove: ") and err == "error: nobody is here to agree to that. With --yes, it goes "\
                                                     "without a question\n"


def test_the_question_says_what_is_lost(shop, calib, monkeypatch, capsys, asked):
    first, second, third = two_runs(shop, calib, monkeypatch)
    asked[:] = ["y"]
    code, out, err = clean(capsys, shop, "--all")
    assert asked == ["\nRemove 2 branches and 8 files, and with them the only copy of 1 commit? [y/N] "]
    assert code == 0 and not err and left(shop) == ([], [])
    assert out[0] == "clean: 2 branches and 8 files can go"
    assert f"remove: {first['branch']} and 4 files: all of its work is in other branches" in out
    assert f"remove: {third['branch']} and 2 files: 1 commit is in no other branch" in out
    assert f"remove: 2 files of run {second['stamp']}: it has made no commits, and nobody can tell whether you have " \
           "read its report" in out
    assert "note: jobs whose work you throw away are worth less here from then on" in out


def test_what_is_thrown_away_can_be_brought_back(shop, calib, monkeypatch, capsys):
    r = do(shop, calib, monkeypatch, "bughunt")
    code, out, _ = clean(capsys, shop, "--all", "-y")
    assert code == 0 and left(shop) == ([], [])
    [command] = [m[1] for line in out if (m := re.fullmatch(
        "note: as long as git still has these commits, this brings them back: git (.*)", line))]
    assert command.split()[:2] == ["branch", r["branch"]]
    sh(shop, *command.split())
    assert sh(shop, "rev-parse", r["branch"]) == r["tip"]


# ------------------------------------------------------------ what nobody may lose

def test_work_that_was_taken_over_in_part_stays(shop, calib, monkeypatch, capsys):
    """Its files are in other branches, but not all of them."""
    r = do(shop, calib, monkeypatch, "bughunt")
    sh(shop, "checkout", "-q", r["branch"], "--", "src/a.py", "src/b.py")
    commit(shop)
    before = left(shop)
    code, out, _ = clean(capsys, shop, "-y")
    assert code == 0 and out[0] == "clean: nothing can go" and left(shop) == before


def test_work_that_the_user_has_corrected_first_can_go(shop, calib, monkeypatch, capsys):
    r = do(shop, calib, monkeypatch, "bughunt")
    take(shop, r["branch"], "corrected")
    code, out, _ = clean(capsys, shop, "-y")
    assert (code, left(shop)) == (0, ([], [])) and out[0] == "clean: 1 branch and 4 files can go"
    assert not any(good is False for _, _, good in learned(shop)[0])  # nobody has thrown it away


@pytest.mark.parametrize("options", [[], ["--all"]])
def test_a_branch_that_the_user_has_gone_on_with_is_theirs(shop, calib, monkeypatch, capsys, options):
    r = do(shop, calib, monkeypatch, "bughunt")
    sh(shop, "switch", "-q", r["branch"])
    write(shop, "idea.py", "x = 1\n")
    commit(shop, "an idea")
    sh(shop, "switch", "-q", "main")
    before = left(shop)
    code, out, _ = clean(capsys, shop, "-y", *options)
    assert (code, left(shop)) == (0, before) and out == [
        "clean: nothing can go",
        f"keep: {r['branch']} and 4 files: 4 commits are in no other branch, and the last one is not from a run here"]
    sh(shop, "merge", "-q", r["branch"])
    assert clean(capsys, shop, "-y", *options)[0] == 0 and left(shop) == ([], [])


@pytest.mark.parametrize("where", ["here", "in another folder"])
def test_a_branch_that_is_checked_out_stays(shop, calib, monkeypatch, capsys, tmp_path, where):
    r = do(shop, calib, monkeypatch, "bughunt")
    if where == "here":
        sh(shop, "switch", "-q", r["branch"])
        place = shop
    else:
        sh(shop, "worktree", "add", "-q", tmp_path / "other place", r["branch"])
        place = tmp_path / "other place"
    before = left(shop)
    code, out, _ = clean(capsys, shop, "-y", "--all")
    assert (code, left(shop)) == (0, before)
    assert out == ["clean: nothing can go",
                   f"keep: {r['branch']} and 4 files: it is checked out in {place.as_posix()}"]


def test_what_nobody_has_a_record_of_goes_only_if_nothing_is_lost(shop, calib, monkeypatch, capsys):
    """The branch can come from another computer, or somebody has deleted the records."""
    r = do(shop, calib, monkeypatch, "bughunt")
    [record] = laststand.state_dir(shop).glob("run-*.json")
    record.unlink()
    before = left(shop)
    for options in [], ["--all"]:
        code, out, _ = clean(capsys, shop, "-y", *options)
        assert (code, out[0], left(shop)) == (0, "clean: nothing can go", before)
        assert out[1].endswith(": 3 commits are in no other branch, and the last one is not from a run here")
    take(shop, r["branch"], "squash")
    assert clean(capsys, shop, "-y")[0] == 0 and left(shop) == ([], [])


def test_once_the_branch_is_gone_the_rest_can_go(shop, calib, monkeypatch, capsys):
    r = do(shop, calib, monkeypatch, "bughunt")
    sh(shop, "branch", "-D", r["branch"])
    knew = learned(shop)
    code, out, _ = clean(capsys, shop, "-y")
    assert (code, left(shop), learned(shop)) == (0, ([], []), knew)
    assert out == ["clean: 4 files can go", f"remove: 4 files of run {r['stamp']}: its branch is gone",
                   "removed: 4 files"]


def test_work_that_waits_on_a_server_stays(shop, calib, monkeypatch, capsys):
    """The user has pushed the branch for a pull request, and deleted it here."""
    r = do(shop, calib, monkeypatch, "bughunt")
    there = f"refs/remotes/origin/{r['branch']}"
    sh(shop, "update-ref", there, r["branch"])
    sh(shop, "branch", "-D", r["branch"])
    before = left(shop)
    code, out, _ = clean(capsys, shop, "-y")
    assert (code, left(shop)) == (0, before) and out[1] == (
        f"keep: 4 files of run {r['stamp']}: 3 commits are in no other branch than origin/{r['branch']}")
    code, out, _ = clean(capsys, shop, "-y", "--all")
    assert (code, left(shop)) == (0, ([], [])) and out[-1] == "removed: 4 files"
    assert sh(shop, "rev-parse", there) == r["tip"]  # nobody touches that


def test_what_is_on_a_server_as_well_is_not_the_only_copy(shop, calib, monkeypatch, capsys, asked):
    r = do(shop, calib, monkeypatch, "bughunt")
    sh(shop, "update-ref", f"refs/remotes/origin/{r['branch']}", r["branch"])
    asked[:] = ["y"]
    code, out, _ = clean(capsys, shop, "--all")
    assert asked == ["\nRemove 1 branch and 4 files? [y/N] "] and not [line for line in out if "note" in line]


def test_runs_that_began_in_the_same_second_go_together_or_not_at_all(shop, calib, monkeypatch, capsys, clock):
    """All files of the second one begin with the time of the first."""
    clock.step = 0
    first = do(shop, calib, monkeypatch, "bughunt")
    take(shop, first["branch"], "merge")
    second = do(shop, calib, monkeypatch, "docs", work=lambda folder, *_: write(folder, "README.md", "# Better\n"))
    assert second["stamp"] == first["stamp"] + "-2"
    before = left(shop)
    code, out, _ = clean(capsys, shop, "-y")
    assert (code, left(shop)) == (0, before)
    assert out[1] == f"keep: {first['branch']} and {second['branch']} and 6 files: 1 commit is in no other branch"
    take(shop, second["branch"], "fast-forward")
    assert clean(capsys, shop, "-y")[0] == 0 and left(shop) == ([], [])


def test_a_run_that_had_to_leave_its_first_branch(shop, calib, monkeypatch, capsys):
    """The user has looked at it while the run was going on. The record only names the last one."""
    commits = []

    def work(folder, prompt, live):
        test_memory.works(folder, prompt, live)
        names = left(shop)[0]
        if names and not commits:
            commits.append(sh(shop, "rev-parse", names[0]))
            sh(shop, "switch", "-q", names[0])
    r = do(shop, calib, monkeypatch, "bughunt", work=work, workers=1)
    sh(shop, "switch", "-q", "main")
    second, first = left(shop)[0]
    assert r["branch"] == second and sh(shop, "rev-parse", first) in {j["commit"] for j in r["jobs"]} - {r["tip"]}
    before = left(shop)
    code, out, _ = clean(capsys, shop, "-y")
    assert (code, left(shop)) == (0, before)
    assert out[1:] == [f"keep: {second} and {first} and 4 files: 3 commits are in no other branch",
                       "note: --all would remove this as well"]
    take(shop, second, "squash")
    assert clean(capsys, shop, "-y")[1][-1] == "removed: 2 branches and 4 files" and left(shop) == ([], [])
