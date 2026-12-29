"""What `laststand clean` lists, what it removes, and above all what it leaves alone."""
import itertools
import json
import re
import signal
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

import laststand
import test_memory
from conftest import records, sh, write
from laststand import Past, Result, Task, Trial, scan
from test_memory import commit, do, offered, run
from test_parallel import Team
from test_repository import ROOT

shop = test_memory.shop


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    """Runs begin a minute apart, and as many days ago as this says. In real life, no two begin in the same second."""
    clock, start = SimpleNamespace(days=8, step=60), time.time() - 3600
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
    return run(root, calib, [Task("custom-1234567", "custom", "read it", "read it", 1000)])


# ------------------------------------------------------------ what is there

def test_where_nothing_ever_ran_nothing_is_left(shop, capsys):
    code, out, err = clean(capsys, shop)
    assert (code, out, err) == (0, ["clean: earlier runs have left nothing here"], "")
    assert not laststand.HOME.exists()  # nor does it leave anything itself


def test_a_repository_can_be_quite_new(tmp_path, capsys):
    sh(tmp_path, "init", "-q")
    assert clean(capsys, tmp_path) == (0, ["clean: earlier runs have left nothing here"], "")


def test_work_that_waits_for_review_stays(shop, calib, monkeypatch, capsys):
    r = do(shop, calib, monkeypatch, "bughunt")
    before = left(shop)
    code, out, err = clean(capsys, shop, "-y")
    assert (code, err) == (0, "") and left(shop) == before and before[0] == [r["branch"]]
    assert out == ["clean: nothing can go",
                   f"keep: {r['branch']} and 4 files: 3 commits are in no other branch",
                   "note: --all would remove this as well"]


UNREAD = "less than a week old, and perhaps still unread"


def test_what_was_written_in_the_last_week_stays(shop, calib, monkeypatch, capsys, clock):
    stamps = []
    for clock.days in 7.1, 6.9:
        stamps.append(reads(shop, calib, monkeypatch)["stamp"])
    old, new = stamps
    code, out, _ = clean(capsys, shop, "-y")
    assert code == 0 and {re.sub(r".*(\d{8}-\d{6}).*", r"\1", name) for name in left(shop)[1]} == {new}
    assert out == ["clean: 2 files can go", f"keep: 2 files of run {new}: {UNREAD}",
                   "note: --all would remove this as well", f"remove: 2 files of run {old}: it has made no commits",
                   "removed: 2 files"]


@pytest.mark.parametrize("how", ["merge", "throw away"])
def test_whoever_has_decided_about_a_branch_may_not_have_read_the_rest(shop, calib, monkeypatch, capsys, clock, how):
    """There can be answers to other questions, and patches of what has not landed."""
    clock.days = 1
    r = do(shop, calib, monkeypatch, "bughunt")
    if how == "merge":
        take(shop, r["branch"], how)
    else:
        sh(shop, "branch", "-D", r["branch"])
    files = left(shop)[1]
    code, out, _ = clean(capsys, shop, "-y")
    assert (code, left(shop)) == (0, ([], files)) and f"keep: 4 files of run {r['stamp']}: {UNREAD}" in out
    assert (f"remove: {r['branch']}: all of its work is in other branches" in out) == (how == "merge")
    code, out, _ = clean(capsys, shop, "-y", "--all")
    assert (code, left(shop)) == (0, ([], [])) and f"remove: 4 files of run {r['stamp']}: its branch is gone" in out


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
    elif how == "brought up to date":  # as a button for pull requests does it, then squashed
        sh(root, "switch", "-q", branch)
        sh(root, "merge", "-q", "--no-edit", "main")
        sh(root, "switch", "-q", "main")
        write(root, "notes.md", "later\n")
        commit(root, "later")
        sh(root, "merge", "-q", "--squash", branch)
        sh(root, "commit", "-q", "-m", "all of it")
    elif how == "on a server":  # somebody has merged it there, and the user has only fetched that
        sh(root, "update-ref", "refs/remotes/origin/main", branch)
    elif how == "corrected":
        sh(root, "switch", "-q", branch)
        write(root, "src/a.py", "x = 1\n")
        commit(root, "better")
        sh(root, "switch", "-q", "main")
        sh(root, "merge", "-q", "--squash", branch)
        sh(root, "commit", "-q", "-m", "all of it, corrected")


@pytest.fixture
def at(monkeypatch):
    """From here on, the user commits so many hours from now. What a rebase copies was still written when it was."""
    def at(hours):
        for name in "GIT_AUTHOR_DATE", "GIT_COMMITTER_DATE":
            monkeypatch.setenv(name, f"@{time.time() + hours * 3600:.0f} +0000")
        if not hours:
            monkeypatch.delenv("GIT_AUTHOR_DATE")
            monkeypatch.delenv("GIT_COMMITTER_DATE")
    return at


@pytest.mark.parametrize("how", ["fast-forward", "merge", "squash", "cherry-pick", "rebase", "brought up to date",
                                 "on a server"])
def test_what_was_taken_over_can_go(shop, calib, monkeypatch, capsys, how):
    r = do(shop, calib, monkeypatch, "bughunt")
    take(shop, r["branch"], how)
    knew, record = learned(shop), records(shop)
    code, out, err = clean(capsys, shop, "-y")
    assert (code, err, left(shop)) == (0, "", ([], []))
    back = f"note: to bring it back, as long as git still has it: git branch {r['branch']} {r['tip'][:12]}"
    assert [line for line in out if not line.startswith("note: to bring")] == [
        "clean: 1 branch and 4 files can go",
        f"remove: {r['branch']} and 4 files: all of its work is in other branches", "removed: 1 branch and 4 files"]
    assert (back in out) == (how in ("squash", "cherry-pick", "rebase"))  # others have its files, not its commits
    assert any("git branch" in line for line in out) == (how not in ("fast-forward", "merge", "on a server"))
    assert learned(shop) == knew and records(shop) == record  # the next run buys nothing twice
    sh(shop, "reflog", "expire", "--expire=now", "--all")
    sh(shop, "gc", "-q", "--prune=now")  # nor does it once git has forgotten the branch
    assert learned(shop) == knew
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


def better_readme(root, calib, monkeypatch):
    """A run that makes one commit."""
    return do(root, calib, monkeypatch, "docs", work=lambda folder, *_: write(folder, "README.md", "# Better\n"))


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
    first = do(shop, calib, monkeypatch, "bughunt")
    take(shop, first["branch"], "squash")
    second, third = reads(shop, calib, monkeypatch), better_readme(shop, calib, monkeypatch)
    asked[:] = ["y"]
    code, out, err = clean(capsys, shop, "--all")
    assert asked == ["\nRemove 2 branches and 8 files, and with that the only copy of 1 commit? [y/N] "]
    assert code == 0 and not err and left(shop) == ([], [])
    assert out[0] == "clean: 2 branches and 8 files can go"
    assert f"remove: {first['branch']} and 4 files: all of its work is in other branches" in out
    assert f"remove: {third['branch']} and 2 files: 1 commit is in no other branch" in out
    assert f"remove: 2 files of run {second['stamp']}: it has made no commits" in out
    assert "note: jobs whose work you throw away are worth less here from then on" in out


def test_what_is_thrown_away_can_be_brought_back(shop, calib, monkeypatch, capsys):
    r = do(shop, calib, monkeypatch, "bughunt")
    code, out, _ = clean(capsys, shop, "--all", "-y")
    assert code == 0 and left(shop) == ([], [])
    [command] = [m[1] for line in out if (m := re.fullmatch(
        "note: to bring it back, as long as git still has it: git (.*)", line))]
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


@pytest.mark.parametrize("taken", [False, True])
def test_a_file_that_can_be_started_now_is_a_change_too(shop, calib, monkeypatch, capsys, taken):
    """Its content is the same as before. The user has changed that as well, and has taken it back."""
    if not laststand.fcntl:
        pytest.skip("Windows does not know such files")
    write(shop, "go.sh", "echo\n")
    commit(shop)
    r = do(shop, calib, monkeypatch, "docs", work=lambda folder, *_: (folder / "go.sh").chmod(0o755))
    for text in "echo hello\n", "echo\n":
        write(shop, "go.sh", text)
        if taken:
            (shop / "go.sh").chmod(0o755)
        commit(shop)
    assert left(shop)[0] == [r["branch"]] and clean(capsys, shop, "-y")[0] == 0
    assert left(shop)[0] == [r["branch"]] * (not taken)


@pytest.mark.parametrize("how", ["amend", "rebase", "squash", "bring up to date"])
def test_a_fix_that_takes_back_a_mistake_of_the_user_stays(shop, calib, monkeypatch, capsys, at, how):
    """The file is as it was before that mistake. So whoever looks for changes since then finds none, although nobody
    has taken the fix over. It does not matter what becomes of the commit that the run began from."""
    good = (shop / "src/a.py").read_text()
    at(-24)
    sh(shop, "switch", "-q", "-c", "feature")
    write(shop, "src/a.py", good.replace("x + 1", "x - 1"))
    write(shop, "src/new.py", "import a\n")
    commit(shop, "a feature, with a mistake")
    at(0)

    def fix(folder, prompt, live):
        if "src/a.py" in prompt:
            write(folder, "src/a.py", good)
    r = do(shop, calib, monkeypatch, "bughunt", work=fix)
    assert sum(bool(j["commit"]) for j in r["jobs"]) == 1
    if how == "amend":
        sh(shop, "commit", "-q", "--amend", "-m", "a feature")
    sh(shop, "switch", "-q", "main")
    write(shop, "more.py", "x = 1\n")
    commit(shop, "a colleague")
    if how == "rebase":
        sh(shop, "rebase", "-q", "main", "feature")
    elif how == "squash":
        sh(shop, "merge", "-q", "--squash", "feature")
        commit(shop, "a feature (#1)")
        sh(shop, "branch", "-D", "feature")
    elif how == "bring up to date":
        sh(shop, "switch", "-q", r["branch"])
        sh(shop, "merge", "-q", "--no-edit", "main")
        sh(shop, "switch", "-q", "main")
    before = left(shop)
    code, out, _ = clean(capsys, shop, "-y")
    assert (code, left(shop)) == (0, before), out


def test_what_others_had_before_the_run_is_not_taken_over(shop, calib, monkeypatch, capsys, at):
    """The run goes back to the version before last. A rebase makes new commits for all of them."""
    at(-24)
    for text in "# Better\n", "# Best\n":
        write(shop, "README.md", text)
        commit(shop, text)
    at(0)
    better_readme(shop, calib, monkeypatch)
    sh(shop, "switch", "-q", "-c", "other", "HEAD~2")
    write(shop, "more.py", "x = 1\n")
    commit(shop, "a colleague")
    sh(shop, "rebase", "-q", "other", "main")
    before = left(shop)
    code, out, _ = clean(capsys, shop, "-y")
    assert (code, left(shop)) == (0, before), out


@pytest.mark.parametrize("last", ["on the branch", "on main"])
def test_the_last_word_counts(shop, calib, monkeypatch, capsys, at, last):
    """The user goes on with the branch, and with main as well."""
    r = better_readme(shop, calib, monkeypatch)
    for hours, branch, texts in [(1 if last == "on main" else 2, r["branch"], ["# Best\n"]),
                                 (2 if last == "on main" else 1, "main", ["# Best\n", "# Different\n"])]:
        at(hours)
        sh(shop, "switch", "-q", branch)
        for text in texts:
            write(shop, "README.md", text)
            commit(shop, text)
    before = left(shop)
    code, out, _ = clean(capsys, shop, "-y")
    assert (code, left(shop)) == (0, before if last == "on the branch" else ([], [])), out


@pytest.mark.parametrize("how", ["merge", "rebase"])
def test_what_came_in_from_others_does_not_keep_a_branch(shop, calib, monkeypatch, capsys, at, how):
    """The run began before the user had fetched what a colleague made yesterday."""
    at(-24)
    sh(shop, "switch", "-q", "-c", "theirs")
    write(shop, "more.py", "x = 1\n")
    commit(shop, "a colleague")
    at(0)
    sh(shop, "switch", "-q", "main")
    r = do(shop, calib, monkeypatch, "bughunt")
    sh(shop, "merge", "-q", "--ff-only", "theirs")
    sh(shop, "switch", "-q", r["branch"])
    sh(shop, *(["merge", "-q", "--no-edit", "main"] if how == "merge" else ["rebase", "-q", "main"]))
    sh(shop, "switch", "-q", "main")
    sh(shop, "merge", "-q", "--squash", r["branch"])
    commit(shop, "all of it")
    code, out, _ = clean(capsys, shop, "-y")
    assert (code, left(shop)) == (0, ([], [])), out


def test_any_folder_of_the_repository_will_do(shop, calib, monkeypatch, capsys):
    """It is about all of it, also if the settings say that a log only shows what is in this folder."""
    sh(shop, "config", "diff.relative", "true")
    r = do(shop, calib, monkeypatch, "bughunt")
    take(shop, r["branch"], "squash")
    code, out, _ = clean(capsys, shop / "src", "-y")
    assert (code, left(shop)) == (0, ([], [])), out


def taken_but_for(root, branch, *names):
    """The user has all files of a branch, but for these."""
    sh(root, "switch", "-q", "main")
    sh(root, "checkout", branch, "--", ".")
    sh(root, "rm", "-q", "-f", "--", *names)
    commit(root, "nearly all of it")


def test_what_a_merge_has_changed_itself_is_work_as_well(shop, calib, monkeypatch, capsys):
    """The user has put something right while they brought the branch up to date."""
    r = better_readme(shop, calib, monkeypatch)
    write(shop, "notes.md", "meanwhile\n")
    commit(shop, "meanwhile")
    sh(shop, "switch", "-q", r["branch"])
    sh(shop, "merge", "-q", "--no-commit", "main")
    write(shop, "right.py", "x = 1\n")
    commit(shop, "up to date")
    taken_but_for(shop, r["branch"], "right.py")
    before = left(shop)
    code, out, _ = clean(capsys, shop, "-y")
    assert (code, left(shop)) == (0, before), out


def test_another_history_counts_whatever_the_settings_say(shop, calib, monkeypatch, capsys):
    """Nobody can see its first files in a log if they say so."""
    sh(shop, "config", "log.showRoot", "false")
    r = better_readme(shop, calib, monkeypatch)
    sh(shop, "switch", "-q", "--orphan", "another")
    write(shop, "another.py", "x = 1\n")
    commit(shop, "another history")
    sh(shop, "switch", "-q", r["branch"])
    sh(shop, "merge", "-q", "--no-edit", "--allow-unrelated-histories", "another")
    sh(shop, "branch", "-D", "another")
    taken_but_for(shop, r["branch"], "another.py")
    before = left(shop)
    code, out, _ = clean(capsys, shop, "-y")
    assert (code, left(shop)) == (0, before), out


@pytest.mark.skipif(sys.platform == "win32", reason="Windows forbids control characters in file names")
@pytest.mark.parametrize("name", ["a\1b.py", "a\n:100644 100644 1 1 M", "a\n/1", 'a\t"b".py'])
def test_no_name_is_too_odd_to_be_compared(shop, calib, monkeypatch, capsys, name):
    r = better_readme(shop, calib, monkeypatch)
    sh(shop, "switch", "-q", r["branch"])
    write(shop, name, "x = 1\n")
    commit(shop, "odd")
    taken_but_for(shop, r["branch"], name)
    before = left(shop)
    code, out, _ = clean(capsys, shop, "-y")
    assert (code, left(shop)) == (0, before), out
    sh(shop, "reset", "-q", "--hard", "HEAD~1")
    take(shop, r["branch"], "squash")
    assert clean(capsys, shop, "-y")[0] == 0 and left(shop) == ([], [])


def test_what_the_user_has_taken_out_again_is_not_missed(shop, calib, monkeypatch, capsys):
    """They want the work, but not that of the last job."""
    r = do(shop, calib, monkeypatch, "bughunt")
    sh(shop, "switch", "-q", r["branch"])
    sh(shop, "revert", "--no-edit", r["tip"])
    sh(shop, "switch", "-q", "main")
    take(shop, r["branch"], "squash")
    assert clean(capsys, shop, "-y")[0] == 0 and left(shop) == ([], [])


def test_a_new_version_of_a_submodule_counts_whatever_the_settings_say(shop, calib, monkeypatch, capsys):
    """Nobody can see that one in a diff if the repository says so."""
    old, new = sh(shop, "rev-parse", "HEAD"), "1234567" * 5 + "12345"
    sh(shop, "update-index", "--add", "--cacheinfo", f"160000,{old},lib")
    write(shop, ".gitmodules", '[submodule "lib"]\npath = lib\nurl = ./lib\nignore = all\n')
    sh(shop, "add", ".gitmodules")
    sh(shop, "commit", "-q", "-m", "lib")
    r = do(shop, calib, monkeypatch, "bughunt")
    for branch, what in (r["branch"], "the new lib"), ("main", "all but the new lib"):
        sh(shop, "switch", "-q", branch)
        if branch == "main":
            sh(shop, "checkout", r["tip"], "--", "src")
        else:
            sh(shop, "update-index", "--cacheinfo", f"160000,{new},lib")
        sh(shop, "commit", "-q", "-m", what)
    assert sh(shop, "ls-tree", "--object-only", r["branch"], "lib") == new
    before = left(shop)
    code, out, _ = clean(capsys, shop, "-y")
    assert (code, left(shop)) == (0, before), out


@pytest.mark.parametrize("name, where", [("refs/heads/review", "heads"), ("refs/remotes/origin/HEAD", "heads"),
                                         ("refs/remotes/origin/HEAD", "remotes/origin")])
def test_a_second_name_for_a_branch_is_no_other_branch(shop, calib, monkeypatch, capsys, asked, name, where):
    r = do(shop, calib, monkeypatch, "bughunt")
    if where != "heads":  # a run's branch can be the default one of a server
        sh(shop, "update-ref", f"refs/{where}/{r['branch']}", r["branch"])
    sh(shop, "symbolic-ref", name, f"refs/{where}/{r['branch']}")
    before = left(shop)
    code, out, _ = clean(capsys, shop, "-y")
    assert (code, left(shop)) == (0, before), out
    sh(shop, "update-ref", "--no-deref", "-d", f"refs/remotes/origin/{r['branch']}")
    asked[:] = ["n"]
    clean(capsys, shop, "--all")
    assert asked == ["\nRemove 1 branch and 4 files, and with that the only copy of 3 commits? [y/N] "]


@pytest.mark.parametrize("name", ["pr/7", "pull/7/head", "merge-requests/7/head"])
def test_a_pull_request_that_git_has_fetched_is_no_other_branch(shop, calib, monkeypatch, capsys, name):
    """Nobody needs to have agreed to that."""
    r = do(shop, calib, monkeypatch, "bughunt")
    sh(shop, "update-ref", f"refs/remotes/origin/{name}", r["branch"])
    before = left(shop)
    code, out, _ = clean(capsys, shop, "-y")
    assert (code, left(shop)) == (0, before), out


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


def test_one_branch_of_a_run_that_is_the_users_keeps_the_others(shop, calib, monkeypatch, capsys, clock):
    clock.step = 0
    first, second = better_readme(shop, calib, monkeypatch), do(shop, calib, monkeypatch, "bughunt")
    sh(shop, "switch", "-q", first["branch"])
    write(shop, "idea.py", "x = 1\n")
    commit(shop, "an idea")
    sh(shop, "switch", "-q", "main")
    before = left(shop)
    code, out, _ = clean(capsys, shop, "-y", "--all")
    assert (code, left(shop)) == (0, before) and out[1:] == [
        f"keep: {first['branch']} and {second['branch']} and 6 files: 5 commits are in no other branch, "
        "and the last one is not from a run here"]


def test_a_record_can_be_none(shop, calib, monkeypatch, capsys):
    """The disk was full, or it is from another program. Or from version 0.1, which did not name the commits."""
    r = do(shop, calib, monkeypatch, "bughunt")
    [record] = laststand.state_dir(shop).glob("run-*.json")
    before = left(shop)
    old = json.dumps({"stamp": r["stamp"], "branch": r["branch"], "jobs": [{"id": "a", "status": "ok (committed)"}]})
    for text in "", "[1]", '{"jobs": [1]}', old:
        record.write_text(text)
        code, out, _ = clean(capsys, shop, "-y", "--all")
        assert (code, left(shop)) == (0, before) and "is not from a run here" in out[1]
    sh(shop, "merge", "-q", r["branch"])
    assert clean(capsys, shop, "-y")[0] == 0 and left(shop) == ([], [])


def test_a_record_cannot_give_git_orders(shop, calib, monkeypatch, capsys, tmp_path):
    """What it calls the commit that the run began from goes to git."""
    do(shop, calib, monkeypatch, "bughunt")
    [record] = laststand.state_dir(shop).glob("run-*.json")
    record.write_text(json.dumps(json.loads(record.read_text()) | {"base": f"--output={tmp_path / 'oops'}"}))
    before = left(shop)
    code, out, _ = clean(capsys, shop, "-y")
    assert (code, left(shop)) == (0, before) and not (tmp_path / "oops").exists(), out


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
    sh(shop, "tag", "kept", r["branch"])
    sh(shop, "branch", "-D", r["branch"])
    assert clean(capsys, shop)[1][1] == f"remove: 4 files of run {r['stamp']}: nobody knows any more what it has made"
    sh(shop, "branch", r["branch"], "kept")
    take(shop, r["branch"], "squash")  # nobody knows where the work began, so nobody can compare it
    assert clean(capsys, shop, "-y")[0] == 0 and left(shop) == before
    sh(shop, "merge", "-q", "--no-edit", r["branch"])
    assert clean(capsys, shop, "-y")[0] == 0 and left(shop) == ([], [])


def test_a_file_with_a_new_name_is_seen_as_well(shop, calib, monkeypatch, capsys):
    def work(folder, *_):
        (folder / "src/a.py").rename(folder / "src/z.py")
    r = do(shop, calib, monkeypatch, "docs", work=work)
    before = left(shop)
    assert clean(capsys, shop, "-y")[0] == 0 and left(shop) == before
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


@pytest.mark.parametrize("where", ["refs/remotes/origin/{}", "refs/tags/kept"])
def test_what_is_somewhere_else_as_well_is_not_the_only_copy(shop, calib, monkeypatch, capsys, asked, where):
    r = do(shop, calib, monkeypatch, "bughunt")
    sh(shop, "update-ref", where.format(r["branch"]), r["branch"])
    asked[:] = ["y"]
    code, out, _ = clean(capsys, shop, "--all")
    assert asked == ["\nRemove 1 branch and 4 files? [y/N] "] and not any("bring it back" in line for line in out)
    worse = "note: jobs whose work you throw away are worth less here from then on"
    assert (worse in out) == (False in [good for *_, good in learned(shop)[0]]) == ("tags" in where)


def test_runs_that_began_in_the_same_second_go_together_or_not_at_all(shop, calib, monkeypatch, capsys, clock):
    """All files of the second one begin with the time of the first."""
    clock.step = 0
    first = do(shop, calib, monkeypatch, "bughunt")
    take(shop, first["branch"], "merge")
    second = better_readme(shop, calib, monkeypatch)
    assert second["stamp"] == first["stamp"] + "-2"
    before = left(shop)
    code, out, _ = clean(capsys, shop, "-y")
    assert (code, left(shop)) == (0, before)
    assert out[1] == f"keep: {first['branch']} and {second['branch']} and 6 files: 1 commit is in no other branch"
    take(shop, second["branch"], "fast-forward")
    assert clean(capsys, shop, "-y")[0] == 0 and left(shop) == ([], [])


def test_each_run_is_compared_with_where_it_began(shop, calib, monkeypatch, capsys, clock):
    """Even of two that began in the same second. The second one takes back what the user has taken from the first."""
    clock.step = 0
    good = (shop / "README.md").read_text()
    first = do(shop, calib, monkeypatch, "bughunt", work=lambda folder, *_: write(folder, "README.md", "# Better\n"))
    sh(shop, "merge", "-q", "--squash", first["branch"])
    commit(shop, "all of it")

    def back(folder, *_):
        write(folder, "README.md", good)
        write(folder, "new.py", "x = 1\n")
    second = do(shop, calib, monkeypatch, "docs", work=back)
    sh(shop, "checkout", second["branch"], "--", "new.py")
    commit(shop, "only this")
    before = left(shop)
    code, out, _ = clean(capsys, shop, "-y")
    assert (code, left(shop)) == (0, before)
    assert out[1] == f"keep: {first['branch']} and {second['branch']} and 6 files: 1 commit is in no other branch"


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
    assert "removed: 2 branches and 4 files" in clean(capsys, shop, "-y")[1] and left(shop) == ([], [])


# ------------------------------------------------------------ what can go wrong

@pytest.fixture
def then(monkeypatch):
    """Something happens in the last moment, after all has been looked at again."""
    return lambda what: monkeypatch.setattr(laststand, "note_signals", what)


def test_a_branch_that_has_moved_since_then_stays(shop, calib, monkeypatch, capsys, then):
    old, new = do(shop, calib, monkeypatch, "bughunt"), better_readme(shop, calib, monkeypatch)
    before = left(shop)
    then(lambda: sh(shop, "update-ref", f"refs/heads/{old['branch']}", new["tip"]))
    code, out, err = clean(capsys, shop, "-y", "--all")
    branches, files = left(shop)
    assert code == 2 and err == "error: not all of it could be removed\n"
    assert branches == [old["branch"]] and files == [name for name in before[1] if old["stamp"] in name]
    assert f"note: run {old['stamp']} stays: {old['branch']} has changed in the meantime" in out


@pytest.mark.parametrize("what", ["the merge is undone", "the other branch is gone", "the server has lost it",
                                  "the branch is back", "a job is done"])
def test_what_has_changed_since_the_question_stays(shop, calib, monkeypatch, capsys, asked, what):
    """It can wait for hours, and the user goes on with their work. What was right then can be wrong now."""
    r = do(shop, calib, monkeypatch, "bughunt")
    other = better_readme(shop, calib, monkeypatch)
    take(shop, other["branch"], "merge")
    steps = {"the merge is undone": [["merge", "-q", "--no-edit", r["branch"]], ["reset", "-q", "--hard", "HEAD~1"]],
             "the other branch is gone": [["branch", "mine", r["branch"]], ["branch", "-D", "mine"]],
             "the server has lost it": [["update-ref", "refs/remotes/origin/main", r["branch"]],
                                        ["update-ref", "-d", "refs/remotes/origin/main"]],
             "the branch is back": [["branch", "-D", r["branch"]], ["branch", r["branch"], r["tip"]]],
             "a job is done": [["merge", "-q", "--no-edit", r["branch"]], ["status"]]}[what]
    sh(shop, *steps[0])
    before = left(shop)

    def meanwhile():
        sh(shop, *steps[1])
        if what == "a job is done":  # by a run that has another folder for its files, or by hand
            write(laststand.state_dir(shop) / "out", f"{r['stamp']}-todo-1234567.txt")
        return "y"
    asked[:] = [meanwhile]
    code, out, err = clean(capsys, shop)
    assert (code, err) == (2, "error: not all of it could be removed\n")
    assert out[-2:] == ["removed: 1 branch and 2 files",  # of the other run, which is still the same
                        f"note: run {r['stamp']} stays: something about it has changed in the meantime"]
    assert left(shop)[0] == [r["branch"]] and {name for name in before[1] if r["stamp"] in name} <= set(left(shop)[1])


def test_nobody_loses_more_than_they_have_agreed_to(shop, calib, monkeypatch, capsys, asked):
    r = do(shop, calib, monkeypatch, "bughunt")
    sh(shop, "tag", "kept", r["branch"])
    before = left(shop)

    def meanwhile():
        sh(shop, "tag", "-d", "kept")
        return "y"
    asked[:] = [meanwhile]
    code, out, err = clean(capsys, shop, "--all")
    assert asked == ["\nRemove 1 branch and 4 files? [y/N] "] and (code, left(shop)) == (2, before)
    assert err == "error: by now, this would remove the only copy of 3 commits. So nothing was removed\n"


def test_a_branch_that_git_does_not_give_away_stays(shop, calib, monkeypatch, capsys, then, tmp_path):
    """The user has just begun to look at it."""
    r = do(shop, calib, monkeypatch, "bughunt")
    before = left(shop)
    then(lambda: sh(shop, "worktree", "add", "-q", tmp_path / "other", r["branch"]))
    code, out, err = clean(capsys, shop, "-y", "--all")
    assert code == 2 and left(shop) == before and "could be removed" in err
    assert out[-1].startswith(f"note: run {r['stamp']} stays: ") and "other" in out[-1]
    assert not [line for line in out if line.startswith("removed")]


def test_a_file_that_is_in_use_does_not_keep_the_others(shop, calib, monkeypatch, capsys):
    """Windows does not delete what a program has open."""
    r = do(shop, calib, monkeypatch, "bughunt")
    take(shop, r["branch"], "merge")
    unlink = laststand.Path.unlink

    def in_use(self, *args, **kwargs):
        if self.name.startswith("report"):
            raise PermissionError(13, "It is open in another program", str(self))
        unlink(self, *args, **kwargs)
    monkeypatch.setattr(laststand.Path, "unlink", in_use)
    code, out, err = clean(capsys, shop, "-y")
    assert code == 2 and left(shop) == ([], [f"report-{r['stamp']}.md"])
    assert out[-2:] == ["removed: 1 branch and 3 files",
                        f"note: {laststand.state_dir(shop) / left(shop)[1][0]} stays: It is open in another program"]
    monkeypatch.undo()


def test_what_somebody_else_has_deleted_is_gone(shop, calib, monkeypatch, capsys, then):
    r = do(shop, calib, monkeypatch, "bughunt")
    take(shop, r["branch"], "merge")
    then((laststand.state_dir(shop) / f"report-{r['stamp']}.md").unlink)
    assert clean(capsys, shop, "-y")[0] == 0 and left(shop) == ([], [])


def test_while_a_run_is_going_on_nothing_goes(shop, calib, monkeypatch, capsys, asked):
    take(shop, do(shop, calib, monkeypatch, "bughunt")["branch"], "merge")
    before = left(shop)
    with laststand.run_lock(shop):
        code, _, err = clean(capsys, shop, "-y")
    assert code == 2 and "another laststand run" in err and left(shop) == before

    def meanwhile():  # nor can one begin while the question waits
        with pytest.raises(RuntimeError, match="another laststand run"), laststand.run_lock(shop):
            pass
        return "n"
    asked[:] = [meanwhile]
    assert clean(capsys, shop)[0] == 1 and len(asked) == 1


@pytest.fixture
def impatient(monkeypatch):
    """Somebody presses Ctrl-C as soon as the first file goes."""
    unlink = laststand.Path.unlink

    def interrupted(self, *args, **kwargs):
        signal.raise_signal(signal.SIGINT)
        unlink(self, *args, **kwargs)
    return lambda: monkeypatch.setattr(laststand.Path, "unlink", interrupted)


def test_whoever_interrupts_it_when_all_is_gone_is_too_late(shop, calib, monkeypatch, capsys, impatient):
    do(shop, calib, monkeypatch, "bughunt")
    impatient()
    assert clean(capsys, shop, "-y", "--all")[0] == 0 and left(shop) == ([], [])


def test_whoever_interrupts_it_later_keeps_the_rest(shop, calib, monkeypatch, capsys, impatient):
    """No run is ever left half removed: with its files, but without its branch, for example."""
    first, second = do(shop, calib, monkeypatch, "bughunt"), better_readme(shop, calib, monkeypatch)
    impatient()
    code, out, _ = clean(capsys, shop, "-y", "--all")
    assert code == 130 and out[-3:] == [
        "removed: 1 branch and 4 files",
        f"note: to bring it back, as long as git still has it: git branch {first['branch']} {first['tip'][:12]}",
        "interrupted, the rest stays"]
    branches, files = left(shop)
    assert branches == [second["branch"]] and len(files) == 2 and all(second["stamp"] in name for name in files)


@pytest.mark.parametrize("question, code", [("for-each-ref", 2), ("worktree", 2), ("rev-list", 2),
                                            ("diff-tree", 0), ("log", 0)])
def test_if_git_does_not_answer_nothing_goes(shop, calib, monkeypatch, capsys, question, code):
    """In some copies of a repository, git does not have all that it needs to compare files. That goes for one branch,
    and the others can still go."""
    take(shop, do(shop, calib, monkeypatch, "bughunt")["branch"], "squash")
    before, real = left(shop), laststand._git

    def fails(root, *args, **kwargs):
        if question in args[:3]:
            return subprocess.CompletedProcess(args, 128, "", "fatal: no such thing")
        return real(root, *args, **kwargs)
    monkeypatch.setattr(laststand, "_git", fails)
    ended, out, err = clean(capsys, shop, "-y")
    assert left(shop) == before and (ended, out[-1:], err) == (
        (2, [], f"error: git {question} failed: fatal: no such thing\n") if code else
        (0, ["note: --all would remove this as well"], ""))


@pytest.mark.parametrize("why", ["not the user's", "settings", "no git", "a broken branch"])
def test_if_git_cannot_look_nobody_says_that_nothing_is_left(shop, calib, monkeypatch, capsys, why):
    """Without git, there are only the files. But here is a repository."""
    r = do(shop, calib, monkeypatch, "bughunt")
    files = [laststand.state_dir(shop) / name for name in left(shop)[1]]
    laststand.start_over()
    if why == "not the user's":
        monkeypatch.setenv("GIT_TEST_ASSUME_DIFFERENT_OWNER", "1")
        monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")  # there, a server for tests can trust every folder
    elif why == "settings":
        write(shop, ".git/config", "[core\n")
    elif why == "no git":
        monkeypatch.setattr(laststand, "find_tool", lambda name: None)
    else:  # the power has failed while git was writing it
        write(shop, f".git/refs/heads/{r['branch']}", "")
    for place in shop, shop / "src":
        code, out, err = clean(capsys, place, "-y", "--all")
        assert (code, out) == (2, []) and err.startswith("error: git ") and err.count("\n") == 1, err
    assert len(files) == 4 and all(file.exists() for file in files)


def test_a_name_from_a_server_cannot_drive_the_terminal(shop, calib, monkeypatch, capsys):
    r = do(shop, calib, monkeypatch, "bughunt")
    try:
        sh(shop, "update-ref", f"refs/remotes/origin/x\x9b2K\x9b1A\u202e/{r['branch']}", r["branch"])
    except subprocess.CalledProcessError:
        pytest.skip("this system does not take such a name")
    sh(shop, "branch", "-D", r["branch"])
    code, out, _ = clean(capsys, shop, "-y")
    assert code == 0 and "in no other branch than origin/x" in out[1] and all(line.isprintable() for line in out)


# ------------------------------------------------------------ what is not from a run

def test_nothing_else_goes(shop, calib, monkeypatch, capsys):
    """Neither the memory of laststand, nor what others have put there, nor a branch with nearly such a name."""
    r = do(shop, calib, monkeypatch, "bughunt")
    names = ["laststand/20261229", "laststand/2026-12-29", "laststand/20261299-061613", "laststand/20261229-061613-b",
             "laststand/idea", "laststand-20261229-061613x", "my/laststand/20261229-061613", "20261229-061613",
             "laststand/２０２６1229-061613"]
    for name in names:
        sh(shop, "branch", name)
    sh(shop, "tag", "laststand-20261229-061613")
    state = laststand.state_dir(shop)
    others = ["agreed", "notes.md", "report-mine.md", "report-20261229.md", "report-20261229-061613-mine.md",
              "report-20261229-061613.txt", "20261229-061613-mine.txt", "out/mine.txt", "out/20261229-0616-mine.txt",
              "out/20261229-061613.txt", "out/20261229-061613-notes.txt", "out/20261299-061613-todo-1234567.txt",
              "out/my-20261229-061613-todo-1234567.txt", "out/20261229-061613-todo-1234567-corrected.patch",
              "out/20261229-061613-todo-1234567.txt~", "out/２０２６1229-061613-todo-1234567.txt",
              "work/20261229-061613-a.txt", "bench/20261229-061613-a.txt"]
    for name in others:
        write(state, name)
    before = {path: path.read_bytes() for path in state.rglob("*") if path.is_file() and r["stamp"] not in path.name}
    refs, runs = sh(shop, "for-each-ref"), records(shop)
    code, out, _ = clean(capsys, shop, "-y", "--all")
    assert code == 0 and "removed: 1 branch and 4 files" in out and records(shop) == runs
    assert {path: path.read_bytes() for path in before} == before
    assert sorted(left(shop)[1]) == sorted(others)
    assert sh(shop, "for-each-ref") == "\n".join(line for line in refs.splitlines() if r["branch"] not in line)


@pytest.mark.parametrize("name", [
    "bughunt-0a1b2c3.txt", "bughunt-0a1b2c3.patch", "bughunt-0a1b2c3-tests.txt", "bughunt-0a1b2c3/key.local",
    "2-my-own-kind-0a1b2c3.txt", "proposed-12.txt", "commits-run.txt", "commits-run.patch", "left-3.patch",
    "2-left-1/notes.log", "todo-0a1b2c.md"])  # the last one is from version 0.1
def test_all_names_that_runs_give_are_known(shop, calib, monkeypatch, capsys, name):
    r = reads(shop, calib, monkeypatch)
    write(laststand.state_dir(shop) / "out", f"{r['stamp']}-{name}")
    code, out, _ = clean(capsys, shop, "-y")
    assert (code, out[-1], left(shop)) == (0, "removed: 3 files", ([], []))


def test_a_link_leads_nowhere(shop, calib, monkeypatch, capsys, tmp_path):
    """Neither one in the place of a file, nor one among those that a job has made and git does not take."""
    r = reads(shop, calib, monkeypatch)
    for name in "precious.txt", "another.txt":
        write(tmp_path, f"mine/{name}")
    out = laststand.state_dir(shop) / "out"
    write(out, f"{r['stamp']}-todo-1234567/build/a.txt")
    write(out, f"{r['stamp']}-todo-1234567/build/b.txt")
    try:
        (out / f"{r['stamp']}-todo-1234567" / "link").symlink_to(tmp_path / "mine", target_is_directory=True)
        (out / f"{r['stamp']}-docs-1234567").symlink_to(tmp_path / "mine", target_is_directory=True)
        (out / f"{r['stamp']}-docs-1234567.txt").symlink_to(tmp_path / "nowhere")
    except OSError:
        pytest.skip("only an administrator may make links here")
    code, lines, _ = clean(capsys, shop, "-y", "--all")
    assert code == 0 and not list(out.iterdir()) and (tmp_path / "mine" / "precious.txt").exists()
    assert lines[-1] == "removed: 6 files"  # the report, the answer, two of a job, two links


def test_all_that_a_run_can_leave_goes(repo, calib, monkeypatch, capsys):
    """Answers, what the tests have said, patches, and files that git does not take: whatever a run writes."""
    write(repo, ".gitignore", "*.local\n")
    commit(repo)

    def work(folder, prompt, live):
        write(folder, "w.py", "x = 1\n")
        if "edit 1111111" in prompt:
            write(folder, "deep/er/key.local")
            return Result(False, 20_000, 0.1, error="it has stopped")
    test_memory.judged(repo, calib, monkeypatch, Trial("1 failed", "FAILED test_it"), work=work, tasks=[
        Task(f"custom-{n}", "custom", f"edit {n}", f"edit {n}", 1000, write=True) for n in (1111111, 2222222)])
    state = laststand.state_dir(repo)
    files = left(repo)[1]
    assert {re.sub(r"^(out/)?(report-)?\d{8}-\d{6}", "", name) for name in files} == {
        ".md", "-custom-2222222.txt", "-custom-1111111.patch", "-custom-2222222.patch",
        "-custom-1111111/deep/er/key.local", "-custom-1111111-tests.txt", "-custom-2222222-tests.txt"}
    code, out, _ = clean(capsys, repo, "-y", "--all")
    assert code == 0 and out[1].startswith("remove: 7 files (2 patches) of run ") and out[-1] == "removed: 7 files"
    assert sorted(f.relative_to(state).as_posix() for f in state.rglob("*") if not f.is_dir()) == [
        "lock", f"run-{records(repo)[0]['stamp']}.json"]


# ------------------------------------------------------------ where it works, and how it sounds

def test_what_a_killed_run_was_working_on_is_for_the_next_run(shop, calib, monkeypatch, capsys):
    reads(shop, calib, monkeypatch)
    note = "note: the working copies of an earlier run stay: the next one saves what is in them"
    assert note not in clean(capsys, shop)[1]
    test_memory.killed(shop, test_memory.half_done)
    code, out, _ = clean(capsys, shop, "-y", "--all")
    assert code == 0 and note in out and left(shop)[1] == [
        f"work/1/{name}" for name in sorted(sh(shop, "ls-files").splitlines() + [".git", "notes.log", "src/new.py"])]
    assert clean(capsys, shop, "-y", "--all")[:2] == (0, ["clean: earlier runs have left nothing here", note])
    _, _, kept = test_memory.next_run(shop, calib, monkeypatch)
    assert "S-left-1.patch" in kept


@pytest.mark.parametrize("where", ["a folder in it", "another checkout"])
def test_it_is_about_the_whole_repository(shop, calib, monkeypatch, capsys, tmp_path, where):
    r = do(shop, calib, monkeypatch, "bughunt")
    take(shop, r["branch"], "merge")
    place = shop / "src"
    if where == "another checkout":
        place = tmp_path / "other"
        sh(shop, "worktree", "add", "-q", "--detach", place)
    assert clean(capsys, place, "-y")[1][-1] == "removed: 1 branch and 4 files" and left(shop) == ([], [])


def test_without_git_there_are_only_reports(plain, calib, monkeypatch, capsys):
    reads(plain, calib, monkeypatch)
    code, out, _ = clean(capsys, plain, "-y")
    assert code == 0 and out[-1] == "removed: 2 files"


def test_a_run_that_only_pretended_leaves_no_more_than_a_report(repo, monkeypatch, capsys):
    assert laststand.main(["run", str(repo), "-b", "1M", "--executor", "mock", "-y"]) == 0
    _, out, _ = clean(capsys, repo, "-y")
    assert re.fullmatch(r"remove: \d+ files? of run \S+: it has made no commits", out[1])
    assert left(repo) == ([], [])


def test_each_line_makes_sense_by_itself(shop, calib, monkeypatch, capsys, clock):
    """The first word says what it is about. There are no columns, and a branch or a run is always named."""
    waits = do(shop, calib, monkeypatch, "bughunt")
    write(shop, "notes.md")
    commit(shop)
    taken = better_readme(shop, calib, monkeypatch)
    take(shop, taken["branch"], "merge")
    clock.days = 0
    reads(shop, calib, monkeypatch)
    for options in [], ["--all"], ["-y"], ["-y", "--all"]:
        _, out, err = clean(capsys, shop, *options)
        for line in out + err.splitlines():
            assert re.match(r"(clean|keep|remove|removed|note|error): \S", line) and "  " not in line
            assert line.count("laststand/2") + line.count(" run 2") == line.startswith(("keep", "remove:")) or \
                "git branch" in line
    assert left(shop) == ([], []) and records(shop)[0]["branch"] == waits["branch"]


def test_the_example_on_the_page_is_a_real_one(shop, monkeypatch, capsys, asked):
    """Only the runs are made up."""
    now = time.mktime((2026, 12, 29, 12, 0, 0, 0, 0, -1))
    monkeypatch.setattr(time, "time", lambda: now)
    state = laststand.state_dir(shop)

    def a_run(stamp, commits, answers, patches=0):
        branch, jobs, base = f"laststand/{stamp}", [], sh(shop, "rev-parse", "HEAD")
        sh(shop, "switch", "-q", "-c", branch)
        for n in range(commits):
            write(shop, f"src/{stamp}-{n}.py", f"x = {n}\n")
            commit(shop)
            jobs.append({"commit": sh(shop, "rev-parse", "HEAD")})
        sh(shop, "switch", "-q", "main")
        write(state, f"run-{stamp}.json", json.dumps({"jobs": jobs, "branch": branch, "base": base, "began": 0}))
        write(state, f"report-{stamp}.md")
        for n in range(answers + patches):
            write(state, f"out/{stamp}-todo-{n:07x}.{'txt' if n < answers else 'patch'}")
        return branch
    take(shop, a_run("20261214-230512", 3, 10, 1), "squash")
    sh(shop, "branch", "-D", a_run("20261217-101205", 2, 6))
    take(shop, a_run("20261227-220104", 2, 5), "fast-forward")
    a_run("20261228-231502", 5, 11, 2)
    asked[:] = ["n"]
    _, out, _ = clean(capsys, shop)
    page = (ROOT / "docs" / "how-it-works.md").read_text(encoding="utf-8")
    assert "\n".join([*out, *asked]).rstrip() + "\n" == page.split("$ laststand clean\n")[1].split("```")[0]


def test_as_a_program(shop, calib, monkeypatch):
    """Whoever starts it with cron, for example, has to say --yes."""
    r = do(shop, calib, monkeypatch, "bughunt")
    take(shop, r["branch"], "merge")
    before = left(shop)

    def start(*options):
        done = subprocess.run([sys.executable, laststand.__file__, "clean", *options], cwd=shop, encoding="utf-8",
                              stdin=subprocess.DEVNULL, capture_output=True)
        return done.returncode, done.stdout.splitlines()[-1], done.stderr
    code, last, err = start()
    assert code == 2 and last.startswith(f"remove: {r['branch']}") and "--yes" in err and left(shop) == before
    assert start("--yes") == (0, "removed: 1 branch and 4 files", "") and left(shop) == ([], [])
