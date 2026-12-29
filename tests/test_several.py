"""Several repositories in one call: what they share, and what each has for itself."""
import json
import re
import signal
import time

import laststand
import pytest
import test_clean
from laststand import build_tasks, scan

from conftest import sh, write

NO_GIT = "it is not a git repository with at least one commit"
asked = test_clean.asked


def settle(root, **typed):
    """Read the settings for this repository, as a call does before anything else."""
    return laststand.settings({"cmd": "scan", **typed}, root, ask=lambda text: True)


def a_repo(tmp_path, name, **files):
    """A repository with these files, and one source file that is worth a job."""
    root = tmp_path / name
    for path, text in {"src/app.py": "x = 1\n" * 60 + "# TODO: one\n", **files}.items():
        write(root, path, text)
    sh(root, "init", "-q", "-b", "main")
    sh(root, "add", "-A")
    sh(root, "commit", "-q", "-m", "init")
    return root


def test_what_belongs_to_one_repository_can_be_put_aside_and_back(tmp_path):
    vue = a_repo(tmp_path, "vue", **{"laststand.toml": '[settings]\ncode = [".blade"]\n[job.docstrings]\n'
                                                       'prompt = "Write them."\n', "src/view.blade": "x\n" * 60})
    plain = a_repo(tmp_path, "plain", **{"src/view.blade": "x\n" * 60})
    settle(vue)
    of_vue = laststand.tables()
    settle(plain)
    of_plain = laststand.tables()
    assert "docstrings" not in laststand.KINDS and ".blade" not in laststand.CODE_EXT
    assert not any(f.path.endswith(".blade") for f in scan(plain).files)

    laststand.put_back(of_vue)
    assert "docstrings" in laststand.KINDS and ".blade" in laststand.CODE_EXT
    assert any(f.path.endswith(".blade") for f in scan(vue).files)
    assert any(t.kind == "docstrings" for t in build_tasks(scan(vue)))

    laststand.put_back(of_plain)
    assert "docstrings" not in laststand.KINDS and ".blade" not in laststand.CODE_EXT
    assert not any(t.kind == "docstrings" for t in build_tasks(scan(plain)))


def test_what_is_put_aside_does_not_change_with_the_tables(tmp_path):
    settle(a_repo(tmp_path, "one"))
    kept = laststand.tables()
    laststand.KINDS["mine"] = laststand.Kind(prompt="x")
    laststand.MODELS["mine"] = {"price": 1.0, "quality": 1.0}
    laststand.MODES["mine"] = {}
    laststand.CODE_EXT.add(".mine")
    for _ in range(2):  # it can be put back as often as need be
        laststand.put_back(kept)
        assert not any("mine" in str(name) for table in (laststand.KINDS, laststand.MODELS, laststand.MODES,
                                                         laststand.CODE_EXT) for name in table)
        laststand.CODE_EXT.add(".mine")


# ----------------------------------------------------------------- which repositories

def call(capsys, *args):
    """A call as somebody types it: its exit code, and what it has printed."""
    handlers = {sig: signal.getsignal(sig) for sig in laststand.STOP_SIGNALS}
    code = laststand.main([str(arg) for arg in args])
    for sig, handler in handlers.items():  # it leaves them ignored, but each call is a program of its own
        signal.signal(sig, handler)
    said = capsys.readouterr()
    return code, said.out, said.err


def test_a_scan_of_several_repositories_goes_through_them_in_turn(tmp_path, capsys):
    one, two = a_repo(tmp_path, "one"), a_repo(tmp_path, "two", **{"src/more.py": "y = 1\n" * 90})
    code, out, err = call(capsys, "scan", two, one)
    assert (code, err) == (0, "")
    first, second = out.split("repository 2 of 2: ")
    assert first.startswith(f"repository 1 of 2: {two}\nscan: ") and second.startswith(f"{one}\nscan: ")
    assert "src/more.py" in first and "src/more.py" not in second
    alone = call(capsys, "scan", one)[1]  # what it says about each is what it says about one
    assert second == f"{one}\n{alone}"


def test_the_document_of_several_scans(tmp_path, capsys):
    one, two = a_repo(tmp_path, "one"), a_repo(tmp_path, "two")
    code, out, _ = call(capsys, "scan", one, tmp_path, two, "--json")
    found = json.loads(out)
    assert code == 0 and list(found) == ["version", "repositories", "left_out"]
    assert found["repositories"] == [json.loads(call(capsys, "scan", root, "--json")[1]) for root in (one, two)]
    assert found["left_out"] == [{"repo": str(tmp_path), "why": NO_GIT}]


def test_options_can_stand_between_the_repositories(tmp_path, capsys):
    one, two, three = (a_repo(tmp_path, name) for name in ("one", "two", "three"))
    code, out, _ = call(capsys, "scan", one, "--only", "tests", two, "--json", three)
    assert code == 0 and [r["repo"] for r in json.loads(out)["repositories"]] == [str(one), str(two), str(three)]
    with pytest.raises(SystemExit) as end:  # what is no folder is still a mistake
        call(capsys, "scan", one, "--nonsense", two)
    assert end.value.code == 2 and "unrecognized arguments: --nonsense" in capsys.readouterr().err


@pytest.mark.parametrize("command", [["scan"], ["plan", "-b", "2M"], ["run", "-b", "2M"], ["clean"]])
def test_a_folder_that_is_not_there_ends_it_before_it_begins(tmp_path, capsys, command):
    one = a_repo(tmp_path, "one")
    code, out, err = call(capsys, *command, one, tmp_path / "twoo")
    assert (code, out, err) == (2, "", f"error: {tmp_path / 'twoo'} is not a directory\n")


def test_a_repository_that_is_named_twice_counts_once(tmp_path, capsys, monkeypatch):
    one = a_repo(tmp_path, "one")
    monkeypatch.chdir(one)
    assert call(capsys, "scan", one, ".", f"{one}/src/..") == call(capsys, "scan", one)


def test_two_folders_of_one_repository_need_two_calls(tmp_path, capsys):
    """Or the same jobs would be there twice, and be paid for twice."""
    one = a_repo(tmp_path, "one")
    sh(one, "worktree", "add", "-q", str(tmp_path / "copy"))
    code, out, _ = call(capsys, "scan", one, one / "src", tmp_path / "copy")
    assert code == 0 and "repository 1 of 1: " in out
    why = f"it belongs to the same repository as {one}, and needs a call of its own"
    for folder in (one / "src", tmp_path / "copy"):
        assert f"\nnote: without {folder}: {why}\n" in out


def test_what_is_wrong_with_one_repository_does_not_stop_the_others(tmp_path, capsys):
    good, bad = a_repo(tmp_path, "good"), a_repo(tmp_path, "bad", **{"laststand.toml": "[settings]\nnonsense = 1\n"})
    empty = tmp_path / "empty"
    empty.mkdir()
    sh(empty, "init", "-q")
    code, out, err = call(capsys, "scan", bad, empty, good)
    assert (code, err) == (0, "") and f"repository 1 of 1: {good}\n" in out
    assert f"note: without {bad}: laststand.toml: nonsense: there is no such setting. " in out
    assert f"note: without {empty}: {NO_GIT}\n" in out


def test_what_is_wrong_with_all_of_them_is_said_once(tmp_path, capsys):
    one, two = a_repo(tmp_path, "one"), a_repo(tmp_path, "two")
    code, out, err = call(capsys, "scan", one, two, "--only", "nonsense")
    assert (code, out) == (2, "") and err.count("error: ") == 1 and err.count("nonsense") == 1
    code, out, err = call(capsys, "plan", one, two)
    assert (code, out) == (2, "") and err.startswith("error: how much may this cost? ") and err.count("\n") == 1


def test_if_none_can_be_used_there_is_a_reason_for_each(tmp_path, capsys):
    bad = a_repo(tmp_path, "bad", **{"laststand.toml": "[settings]\nnonsense = 1\n"})
    code, out, err = call(capsys, "scan", bad, tmp_path)
    assert (code, out) == (2, "") and err.startswith("error: none of these repositories can be used\n")
    assert f"without {bad}: laststand.toml: " in err and f"without {tmp_path}: {NO_GIT}" in err


# ----------------------------------------------------------------- clean

@pytest.fixture
def used(tmp_path, capsys):
    """Three repositories. There was a run in the first two of them, which has left an answer and a report."""
    roots = [a_repo(tmp_path, name) for name in ("one", "two", "three")]
    for root in roots[:2]:
        assert call(capsys, "run", root, "-b", "1M", "--executor", "mock", "-y", "--only", "bughunt")[0] == 0
        assert len(test_clean.left(root)[1]) == 2
    return roots


def test_clean_goes_through_several_repositories_in_turn(used, capsys):
    one, two, three = used
    code, out, err = call(capsys, "clean", one, three, "--all", "--yes", two)
    lines = out.splitlines()
    assert (code, err) == (0, "")
    assert lines[0] == f"repository 1 of 3: {one}: 2 files can go" and lines[1].startswith("remove: 2 files of run ")
    assert lines[2:4] == ["removed: 2 files", f"repository 2 of 3: {three}: earlier runs have left nothing here"]
    assert lines[4] == f"repository 3 of 3: {two}: 2 files can go" and lines[6:] == ["removed: 2 files"]
    assert [test_clean.left(root) for root in used] == [([], [])] * 3


def test_each_repository_has_a_question_of_its_own(used, capsys, asked):
    one, two, _ = used
    asked[:] = ["n", "y"]
    code, out, err = call(capsys, "clean", "--all", *used)
    assert (code, err) == (1, "") and asked == ["\nRemove 2 files? [y/N] "] * 2
    assert len(test_clean.left(one)[1]) == 2 and test_clean.left(two) == ([], [])


def test_a_repository_that_cannot_be_cleaned_does_not_stop_the_others(used, capsys):
    one, two, _ = used
    with laststand.run_lock(one):
        code, out, err = call(capsys, "clean", "--all", "--yes", *used)
    assert code == 2 and test_clean.left(two) == ([], []) and len(test_clean.left(one)[1]) == 2
    assert out.startswith(f"repository 1 of 3: {one}: another laststand run is using this repository")
    assert err.startswith("error: another laststand run is using this repository")
    ours = laststand.Rest.remove
    with pytest.MonkeyPatch.context() as patch, laststand.run_lock(two):
        patch.setattr(laststand.Rest, "remove", lambda self, root: ["it is in use", *ours(self, root)][:1])
        code, out, err = call(capsys, "clean", "--all", "--yes", *used)
    assert (code, err) == (2, "error: not all of it could be removed\n") and "note: it is in use" in out


def test_if_nobody_is_there_to_agree_all_is_listed_and_nothing_goes(used, capsys):
    before = [test_clean.left(root) for root in used]
    code, out, err = call(capsys, "clean", "--all", *used)
    assert code == 2 and [test_clean.left(root) for root in used] == before and out.count("\nremove: ") == 2
    assert err == "error: nobody is here to agree to that. With --yes, it goes without a question\n"


def test_a_repository_is_cleaned_once(used, capsys):
    """It is about all of a repository, whatever folder of it is named."""
    code, out, _ = call(capsys, "clean", "--all", "--yes", used[0], used[0] / "src")
    assert code == 0 and out.splitlines()[-1] == (
        f"repository 2 of 2: {used[0] / 'src'}: it belongs to the same repository as {used[0]}")


@pytest.mark.skipif(laststand.WINDOWS, reason="there is no way to send Ctrl-C to one program there")
def test_whoever_interrupts_a_later_question_keeps_that_repository(used, capsys, asked):
    """What was removed before that is gone. While it goes, a signal is only noted: that has to end with it."""
    one, two, _ = used

    def interrupt():
        signal.raise_signal(signal.SIGINT)
        return "y"
    asked[:] = ["y", interrupt]
    code, out, err = call(capsys, "clean", "--all", *used)
    assert (code, err) == (130, "") and out.endswith("\ninterrupted, nothing more was removed\n")
    assert test_clean.left(one) == ([], []) and len(test_clean.left(two)[1]) == 2 and "three" not in out


@pytest.mark.skipif(laststand.WINDOWS, reason="there is no way to send Ctrl-C to one program there")
def test_whoever_interrupts_the_removal_keeps_the_other_repositories(used, capsys, monkeypatch):
    unlink = laststand.Path.unlink

    def interrupted(self, *args, **kwargs):
        signal.raise_signal(signal.SIGINT)
        unlink(self, *args, **kwargs)
    monkeypatch.setattr(laststand.Path, "unlink", interrupted)
    code, out, _ = call(capsys, "clean", "--all", "--yes", *used)
    assert code == 130 and out.endswith("\ninterrupted, nothing more was removed\n")
    assert test_clean.left(used[0]) == ([], []) and len(test_clean.left(used[1])[1]) == 2


# ----------------------------------------------------------------- plan

def sized(tmp_path, name, count, **files):
    """A repository with so many more source files, each with something to do in it."""
    more = {f"src/m{n}.py": f"x = {n}\n" * 80 + "# TODO: one\n" for n in range(count)}
    return a_repo(tmp_path, name, **more, **files)


def planned(capsys, *args):
    """What a plan says to a program, and to people."""
    code, out, err = call(capsys, "plan", *args, "--json")
    return code, json.loads(out), err


def edits(plan):
    return sum(job["write"] for job in plan["jobs"])


def test_a_plan_for_several_repositories_shares_one_budget(tmp_path, capsys):
    big, small, middle = sized(tmp_path, "big", 9), sized(tmp_path, "small", 1), sized(tmp_path, "middle", 4)
    code, plan, _ = planned(capsys, big, small, middle, "-b", "2M", "--max-commits", "100")
    each = plan["repositories"]
    assert code == 0 and [r["repo"] for r in each] == [str(small), str(middle), str(big)]  # the smallest first
    assert (plan["unit"], plan["budget"], plan["may_spend"]) == ("tokens", 2e6, 1.9e6)
    assert plan["planned"] == pytest.approx(sum(r["planned"] for r in each)) and plan["planned"] <= plan["may_spend"]
    left = plan["may_spend"]
    for still, r in zip((3, 2, 1), each, strict=True):  # what one does not need goes on to those after it
        assert r["may_spend"] == pytest.approx(left / still) and r["jobs"] and r["planned"] <= r["may_spend"]
        left -= r["planned"]


def test_a_plan_for_several_says_once_what_goes_for_all(tmp_path, capsys):
    roots = [sized(tmp_path, name, count) for name, count in (("one", 2), ("two", 3), ("three", 4))]
    code, out, err = call(capsys, "plan", *roots, "-b", "2M", "--goal", "tests", "--models", "opus,haiku")
    lines = out.splitlines()
    assert (code, err) == (0, "") and re.fullmatch(
        r"plan: \d+ jobs in 3 repositories, for \S+ tokens of the 1\.9M tokens that it may spend \(\d+%\), one "
        r"repository after the other, in about .+", lines[0])
    for start in ("budget: 2.0M tokens, 5% of it in reserve, mode burn", "goal: tests", "paid by: your Claude ",
                  "tokens count at the price of opus: ", "After each job the rest is planned again"):
        assert len([line for line in lines if line.startswith(start)]) == 1, start
    first = lines.index(f"repository 1 of 3: {roots[0]}")
    assert first > lines.index("goal: tests") and lines[first - 1] == ""
    assert re.fullmatch(r"plan: \d+ of \d+ jobs, for \S+ tokens of the 633\.3k tokens that it may spend \(\d+%\), in "
                        r"about .+", lines[first + 1])
    assert [line for line in lines if line.startswith("repository ")] == [
        f"repository {n} of 3: {root}" for n, root in enumerate(roots, 1)]


def test_a_note_that_is_about_all_of_them_is_said_once(tmp_path, capsys, monkeypatch):
    monkeypatch.delitem(laststand.BUILT_IN["mode"]["burn"], "deadline")
    one, two = sized(tmp_path, "one", 2), sized(tmp_path, "two", 3)
    write(two, "src/m0.py", "y = 2\n")  # not committed
    out = call(capsys, "plan", one, two, "-b", "2M")[1]
    assert out.count("note: mode burn spends all it can. To run this, add --deadline") == 1
    assert out.count("They do not see your uncommitted changes in 1 file") == 1
    assert out.index("your uncommitted changes") < out.index("note: mode burn")
    assert "of the budget has work to go to" not in out.split("repository 2 of 2")[0]


def test_only_what_no_repository_can_use_is_left_over(tmp_path, capsys):
    one, two = a_repo(tmp_path, "one"), sized(tmp_path, "two", 3)
    note = r"note: only \d+% of the budget has work to go to\. Add jobs with --task / --write-task"
    assert len(re.findall(note, call(capsys, "plan", one, two, "-b", "100M")[1])) == 1
    assert not re.findall(note, call(capsys, "plan", one, two, "-b", "100k")[1])


def test_the_limit_of_commits_is_for_all_of_them_together(tmp_path, capsys):
    roots = [sized(tmp_path, name, count) for name, count in (("one", 5), ("two", 6), ("three", 7))]
    _, plan, _ = planned(capsys, *roots, "-b", "20M", "--max-commits", "4")
    assert [edits(r) for r in plan["repositories"]] == [1, 1, 2]  # rounded down: the biggest gets the rest
    out = call(capsys, "plan", *roots, "-b", "20M", "--max-commits", "4")[1]
    assert ("note: a run makes at most 4 commits, 1 of them here, because somebody has to review them. --max-commits "
            "changes that") in out
    _, plan, _ = planned(capsys, *roots, "-b", "20M", "--max-commits", "2")
    assert [edits(r) for r in plan["repositories"]] == [0, 1, 1]
    _, plan, _ = planned(capsys, *roots, "-b", "20M", "--max-commits", "2", "-w", "Tidy up")  # these always run
    assert [edits(r) for r in plan["repositories"]] == [1, 1, 1]


def test_what_a_repository_says_about_commits_is_only_about_itself(tmp_path, capsys):
    """Three times five are the fifteen that a run may make. It is not five for all."""
    five = {"laststand.toml": "[settings]\nmax-commits = 5\n"}
    roots = [sized(tmp_path, name, count, **five) for name, count in (("one", 6), ("two", 7), ("three", 8))]
    _, plan, _ = planned(capsys, *roots, "-b", "50M")
    assert [edits(r) for r in plan["repositories"]] == [5, 5, 5]
    roots[2] = sized(tmp_path, "four", 9)  # what the others do not want is for this one
    _, plan, _ = planned(capsys, *roots, "-b", "50M", "--max-commits", "13")
    assert [edits(r) for r in plan["repositories"]] == [4, 4, 5]
    write(tmp_path / "one", "laststand.toml", "[settings]\nmax-commits = 1\n")
    _, plan, _ = planned(capsys, *roots, "-b", "50M", "--max-commits", "13")
    assert [edits(r) for r in plan["repositories"]] == [4, 4, 5]  # what is typed counts more than any file
    _, plan, _ = planned(capsys, *roots, "-b", "50M")
    assert [edits(r) for r in plan["repositories"]] == [1, 5, 9]


def test_commits_that_a_later_repository_does_not_want_are_not_lost(tmp_path, capsys):
    """The biggest one is the last, so nobody after it could take them."""
    one, two = sized(tmp_path, "one", 9), sized(tmp_path, "two", 20)
    write(two, "laststand.toml", "[settings]\nmax-commits = 2\n")
    _, plan, _ = planned(capsys, one, two, "-b", "50M")
    assert [edits(r) for r in plan["repositories"]] == [13, 2]


def test_a_repository_without_anything_to_do_leaves_its_part_to_the_others(tmp_path, capsys):
    empty, two, three = a_repo(tmp_path, "empty"), sized(tmp_path, "two", 3), sized(tmp_path, "three", 5)
    write(empty, "laststand.toml", '[settings]\nexclude = ["src/"]\nskip = ["review"]\n')
    code, plan, _ = planned(capsys, empty, two, three, "-b", "2M")
    assert code == 0 and [r["repo"] for r in plan["repositories"]] == [str(two), str(three)]
    assert plan["left_out"] == [{"repo": str(empty), "why": "only, skip, focus and exclude leave nothing to do here. "
                                                            "Add jobs with --task"}]
    assert plan["repositories"][0]["may_spend"] == pytest.approx(1.9e6 / 2)
    out = call(capsys, "plan", empty, two, three, "-b", "2M")[1]
    assert out.startswith("plan: ") and " jobs in 2 repositories, for " in out
    assert f"\nnote: without {empty}: only, " in out


def test_if_there_is_nothing_to_do_anywhere_it_says_why(tmp_path, capsys):
    nothing = {"laststand.toml": '[settings]\nexclude = ["src/"]\nskip = ["review"]\n'}
    one, two = a_repo(tmp_path, "one", **nothing), a_repo(tmp_path, "two", **nothing)
    code, out, err = call(capsys, "plan", one, two, "-b", "2M")
    assert (code, err) == (1, "") and out.startswith("plan: nothing to do in any of these repositories\n")
    assert out.count("note: without ") == 2
    code, plan, _ = planned(capsys, one, two, "-b", "2M")
    assert code == 1 and plan["repositories"] == [] and len(plan["left_out"]) == 2
    assert plan["problem"] == "nothing to do in any of these repositories"


def test_what_keeps_all_of_them_from_starting_is_said_once(tmp_path, capsys, monkeypatch):
    roots = [sized(tmp_path, name, 2) for name in ("one", "two", "three")]
    code, out, err = call(capsys, "run", *roots, "-b", "2M")
    assert (code, out) == (2, "") and err.startswith("error: nobody is here to agree to what this costs. ")
    full = [laststand.Window("session", "Current session", 100.0, time.time() + 3600)]
    monkeypatch.setattr(laststand, "usage", lambda payer: (full, False))
    code, out, err = call(capsys, "run", *roots, "-b", "2M", "--yes")
    assert (code, err) == (2, "error: the limit is reached, and laststand does not go beyond it\n")
    assert out.count("Current session: 100% used") == 1 and out.count("paid by: ") == 1
    monkeypatch.setattr(laststand, "preflight", lambda: ("", "claude is not logged in: run `claude` once to log in"))
    code, out, err = call(capsys, "run", *roots, "-b", "2M", "--yes")
    assert (code, out, err) == (2, "", "error: claude is not logged in: run `claude` once to log in\n")


def test_jobs_that_one_repository_defines_are_only_for_that_one(tmp_path, capsys, monkeypatch):
    job = {"laststand.toml": '[settings]\ncode = [".blade"]\n[job.docstrings]\nfiles = ["src/*.py"]\n'
                             'prompt = "Write docstrings in {path}."\nvalue = 50\n'}
    one, two = sized(tmp_path, "one", 2, **{"src/a.blade": "x\n" * 90}), sized(tmp_path, "two", 3, **job)
    write(two, "src/b.blade", "x\n" * 90)
    sh(two, "add", "-A")
    sh(two, "commit", "-q", "-m", "more")
    shown = []
    monkeypatch.setattr(laststand, "is_terminal", lambda stream: True)
    monkeypatch.setattr(laststand, "agree", lambda text: shown.append(text) or True)
    out = call(capsys, "plan", one, two, "-b", "20M")[1]
    assert len(shown) == 1 and shown[0].startswith(f"repository: {two}\n\nlaststand.toml ")  # whose jobs these are
    first, second = out.split("repository 2 of 2: ")
    assert "docstrings" not in first.split("repository 1 of 2: ")[1] and ".blade" not in first
    assert "docstrings" in second and "src/b.blade" in second
