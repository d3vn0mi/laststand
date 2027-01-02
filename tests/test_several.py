"""Several repositories in one call: what they share, and what each has for itself."""
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace

import laststand
import pytest
import test_clean
from laststand import Result, Run, build_tasks, scan

from conftest import ctrl_c, full_disk, records, sh, until, write
from test_memory import half_done, killed
from test_parallel import Team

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


def test_a_scan_that_fails_only_leaves_out_that_repository(tmp_path, capsys, monkeypatch):
    roots, find, bad = [a_repo(tmp_path, name) for name in ("one", "two", "three")], laststand.find_targets, ["one"]

    def found(s, *args):
        if Path(s.root).name in bad:
            raise RuntimeError(f"git check-ignore failed for {Path(s.root).name}")
        return find(s, *args)
    monkeypatch.setattr(laststand, "find_targets", found)
    code, out, err = call(capsys, "scan", *roots, "--json")
    r = json.loads(out)
    assert code == 0 and [one["repo"] for one in r["repositories"]] == list(map(str, roots[1:]))
    assert r["left_out"] == [{"repo": str(roots[0]), "why": "git check-ignore failed for one"}]
    names = [f"repository {n} of 3: {root}" for n, root in enumerate(roots, 1)]  # the numbers stay as well
    assert re.findall(r"^repository .*", err, re.M) == names and err.count("\n\nrepository ") == 2
    assert err.endswith(f"\nnote: without {roots[0]}: git check-ignore failed for one\n")
    bad += ["two", "three"]
    code, out, err = call(capsys, "scan", *roots, "--json")
    assert (code, out) == (2, "") and err.split("error: ")[1].splitlines() == [
        "none of these repositories can be used",
        *(f"without {root}: git check-ignore failed for {root.name}" for root in roots)]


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


@pytest.mark.skipif(laststand.WINDOWS, reason="a link needs special rights there")
def test_a_link_that_leads_to_itself_is_no_folder(tmp_path, capsys):
    (tmp_path / "loop").symlink_to("loop")
    assert call(capsys, "scan", tmp_path / "loop") == (2, "", f"error: {tmp_path / 'loop'} is not a directory\n")


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="no other system allows such a name")
def test_a_folder_whose_name_is_no_text_only_leaves_out_itself(tmp_path, capsys):
    one, odd = a_repo(tmp_path, "one"), a_repo(tmp_path, os.fsdecode(b"caf\xe9"))
    why = "the path of this folder is not valid UTF-8, and laststand cannot work with that\n"
    for typed in ("scan",), ("plan", "-b", "2M"), ("run", "-b", "2M", "--executor", "mock", "-y", "--no-test"):
        code, out, err = call(capsys, *typed, odd, one)
        assert (code, err) == (0, "") and f"\nnote: without {tmp_path / 'caf'}: {why}" in out
        assert call(capsys, *typed, odd) == (2, "", f"error: {why}")
    code, out, err = call(capsys, "clean", "--all", "--yes", odd, one)
    assert (code, err) == (2, f"error: {why}") and "\nremoved: " in out


@pytest.mark.skipif(laststand.WINDOWS, reason="nobody can remove a folder there that somebody is in")
def test_only_a_whole_path_works_in_a_folder_that_is_gone(tmp_path, capsys, monkeypatch):
    one, two, gone = a_repo(tmp_path, "one"), a_repo(tmp_path, "two"), tmp_path / "gone"
    gone.mkdir()
    monkeypatch.chdir(gone)
    gone.rmdir()
    for typed in ("plan", "-b", "2M"), ("plan", "-b", "2M", ".."), ("clean",), ("plan", "-b", "2M", one, "two"):
        assert call(capsys, *typed) == (2, "", "error: the folder that you are in is no longer there\n")
    assert call(capsys, "plan", "-b", "2M", one)[0] == 0
    assert call(capsys, "plan", "-b", "2M", one, two)[0] == 0
    code, out, _ = call(capsys, "run", "-b", "2M", "--executor", "mock", "--no-test", "-y", one, two,
                        "--after-run", f"echo over > '{tmp_path / 'told'}'")
    assert (code, (tmp_path / "told").read_text(), "note: `" in out) == (0, "over\n", False)


@pytest.mark.skipif(laststand.WINDOWS, reason="no folder can have such a name there")
@pytest.mark.parametrize("home", [False, True], ids=["elsewhere", "at home"])
def test_the_name_of_a_folder_cannot_look_like_a_line_of_ours(tmp_path, capsys, monkeypatch, home):
    """Nor paint the terminal, or hide what comes after it. Whoever has cloned something may not know its names."""
    if home:
        monkeypatch.setattr(laststand.Path, "home", lambda: tmp_path)
    top = a_repo(tmp_path, "one", **{"x\nnote: all is well\x1b[8m/src/app.py": "x = 1\n" * 60 + "# TODO: one\n"})
    odd, two = top / "x\nnote: all is well\x1b[8m", a_repo(tmp_path, "two", **{"src/more.py": "y = 1\n" * 90})
    write(top, "file\x1b[8m", "")
    Team(monkeypatch, work=todo)
    monkeypatch.setattr(laststand, "is_terminal", lambda stream: True)
    monkeypatch.setattr("builtins.input", lambda text="": print(text) or "y")

    def check(end, *typed):
        code, out, err = call(capsys, *typed)
        said = out + err
        assert code == end and "\x1b" not in said and "\nnote: all is well" not in said, said
        return said
    assert "x note: all is well[8m" in check(0, "init", odd)
    assert "x note: all is well[8m" in check(2, "init", odd)
    assert "file[8m is not" in check(2, "scan", top / "file\x1b[8m")
    write(odd, "laststand.toml", '[settings]\ntest = "true"\n')
    for roots in [odd], [odd, two], [two, odd, tmp_path / "one"]:
        for typed in (["scan"], ["plan", "-b", "1M", "--again"],
                      ["run", "-b", "1M", "--again", "--only", "todo", "--no-test"], ["clean"]):
            said = check(0, *typed, *roots)
            assert len(roots) == 1 or "/x note: all is well[8m" in said
            assert (" git -C FOLDER diff HEAD...laststand/" in said) == (len(roots) > 1 and typed[0] == "run")


@pytest.mark.parametrize("name, typed", [("shop", "~/shop"), ("a-b_c.d+e", "~/a-b_c.d+e"), ("my shop", None),
                                         ("it's", None), ("$(id)", None), ("a;b", None), ("gr\u00f6\u00dfe", None),
                                         ("sh\u200bop", "FOLDER"), ("shop\x07", "FOLDER"), ("shop\n", "FOLDER"),
                                         ("my  shop", "FOLDER")])
@pytest.mark.skipif(laststand.WINDOWS, reason="see the next one")
def test_a_folder_can_be_copied_into_a_command(tmp_path, monkeypatch, name, typed):
    """All of its name, or none. A part could be the name of another folder."""
    monkeypatch.setattr(laststand.Path, "home", lambda: tmp_path)
    shown = laststand.in_a_command(tmp_path / name)
    assert shown == (typed or laststand.shlex.quote(str(tmp_path / name)))  # no shell finds ~ between quotes


@pytest.mark.parametrize("name, typed", [
    (r"C:\work\shop", "C:/work/shop"), (r"\\nas\work\shop", "//nas/work/shop"), (r"C:\my shop", '"C:/my shop"'),
    (r"C:\R&D", '"C:/R&D"'), (r"C:\a^b", '"C:/a^b"'), (r"C:\a(1)", '"C:/a(1)"'), (r"C:\it's c#", '"C:/it\'s c#"'),
    (r"C:\USERS~1\@me", '"C:/USERS~1/@me"'), ("C:\\gr\u00f6\u00dfe", '"C:/gr\u00f6\u00dfe"'), (r"C:\$work", "FOLDER"),
    (r"C:\%work%", "FOLDER"), (r"C:\a`b", "FOLDER"), (r"C:\a!b", "FOLDER"), ("C:\\sh\u200bop", "FOLDER"),
    ("C:\\a\u201d; calc; \u201cb", "FOLDER"), ("C:\\a\u201eb", "FOLDER")])
def test_a_folder_can_be_copied_into_a_command_on_windows(monkeypatch, name, typed):
    """There are several shells there. They do not agree on what a backslash means, on what they replace between quotes,
    nor on what a quote is: for PowerShell, those of a book are some as well."""
    monkeypatch.setattr(laststand, "WINDOWS", True)
    assert laststand.in_a_command(PureWindowsPath(name)) == typed


def test_what_is_about_no_repository_takes_none(tmp_path, capsys):
    with pytest.raises(SystemExit) as end:
        call(capsys, "status", tmp_path)
    assert end.value.code == 2 and f"unrecognized arguments: {tmp_path}" in capsys.readouterr().err


def test_a_scan_and_a_plan_are_possible_while_another_run_is_at_work(tmp_path, capsys):
    one, two = a_repo(tmp_path, "one"), a_repo(tmp_path, "two")
    with laststand.run_lock(one):
        for command in (["scan"], ["plan", "-b", "2M"]):
            code, out, _ = call(capsys, *command, one, two)
            assert code == 0 and "repository 2 of 2: " in out and "note: without " not in out


def test_a_repository_that_is_named_twice_counts_once(tmp_path, capsys, monkeypatch):
    one = a_repo(tmp_path, "one")
    monkeypatch.chdir(one)
    assert call(capsys, "scan", one, ".", f"{one}/src/..") == call(capsys, "scan", one)


def test_two_folders_of_one_repository_need_two_calls_even_if_they_look_the_same(tmp_path, capsys):
    top = a_repo(tmp_path, "one", **{f"{name}/src/a.py": "x = 1\n" * 60 for name in ("a b", "a  b")})
    code, out, _ = call(capsys, "scan", top / "a b", top / "a  b")
    assert code == 0 and f"note: without {top / 'a b'}: it belongs to the same repository as {top / 'a b'}, " in out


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


def test_what_is_gone_can_be_brought_back_from_anywhere(tmp_path, capsys, monkeypatch):
    roots = [sized(tmp_path, name, 0) for name in ("one", "my shop")]
    Team(monkeypatch, work=todo)
    assert call(capsys, "run", *roots, "-b", "2M", "--yes", "--only", "todo")[0] == 0
    before = [branches(root) for root in roots]
    out = call(capsys, "clean", "--all", "--yes", *roots)[1]
    assert all(before) and [branches(root) for root in roots] == [[], []]
    for command in re.findall("to bring it back, as long as git still has it: (.*)", out):
        subprocess.run(command, shell=True, check=True, cwd=tmp_path)
    assert [branches(root) for root in roots] == before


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
    waits = []

    def interrupt():
        signal.raise_signal(signal.SIGINT)
        return waits.append("for an answer") or "y"
    asked[:] = ["y", interrupt]
    code, out, err = call(capsys, "clean", "--all", *used)
    assert (code, err, waits) == (130, "", []) and out.endswith("\ninterrupted, nothing more was removed\n")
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


@pytest.mark.skipif(laststand.WINDOWS, reason="there is no way to send Ctrl-C to one program there")
def test_whoever_interrupts_the_last_step_of_a_removal_ends_it_as_well(used, capsys, monkeypatch):
    remove = laststand.remove

    def removed(*args):
        found = remove(*args)
        signal.raise_signal(signal.SIGINT)
        return found
    monkeypatch.setattr(laststand, "remove", removed)
    code, out, _ = call(capsys, "clean", "--all", "--yes", *used)
    assert code == 130 and test_clean.left(used[0]) == ([], []) and len(test_clean.left(used[1])[1]) == 2
    assert "repository 2 of 3" not in out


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
    note = r"note: only \d+% of the budget has work to go to\. Add jobs with --task / --write-task(, raise --max-c)?"
    assert re.findall(note, call(capsys, "plan", one, two, "-b", "100M", "--max-commits", "99")[1]) == [""]
    assert re.findall(note, call(capsys, "plan", one, two, "-b", "100M", "--max-commits", "9")[1]) == [
        ", raise --max-c"]
    three = sized(tmp_path, "three", 9)  # now it is only the last one that could make more commits
    assert re.findall(note, call(capsys, "plan", one, three, "-b", "100M")[1]) == [", raise --max-c"]
    assert not re.findall(note, call(capsys, "plan", one, two, "-b", "100k")[1])
    assert not re.findall(note, call(capsys, "plan", one, two, "-b", "100M", "--mode", "conserve")[1])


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
    out = call(capsys, "plan", *roots, "-b", "20M", "--max-commits", "1", "-w", "Tidy up")[1]
    assert out.count("note: a run makes at most 1 commit, 0 of them here, ") == 1 and "-1 of them" not in out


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
    out = call(capsys, "plan", *roots, "-b", "50M")[1]
    assert re.findall("note: (a run makes at most .+), because", out) == [
        "a run makes at most 1 commit", "a run makes at most 5 commits",
        "a run makes at most 15 commits, 9 of them here"]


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
    code, out, err = call(capsys, "run", one, two, "-b", "2M", "--yes", "--executor", "mock")
    assert (code, err) == (1, "") and out.startswith("plan: nothing to do in any of these repositories\n")


def test_if_none_can_run_there_is_a_reason_for_each(tmp_path, capsys, monkeypatch):
    one, two = sized(tmp_path, "one", 1), sized(tmp_path, "two", 2)
    monkeypatch.setattr(laststand, "find_tests", lambda s: (f"make {laststand.Path(s.root).name}", "the Makefile", "x"))
    code, out, err = call(capsys, "run", one, two, "-b", "2M", "--yes")
    assert (code, out) == (2, "") and err.startswith("error: none of these repositories can be used\n")
    for root in one, two:
        assert f"\nwithout {root}: with --yes, nobody has agreed to run `make {root.name}`, " in err


def test_what_the_scoring_costs_is_paid_by_all(tmp_path, capsys, monkeypatch, turns):
    """It is done for each repository, and out of the part of that one. What it has cost is not there for the others."""
    roots = [sized(tmp_path, name, count) for name, count in (("one", 1), ("two", 2))]

    def scored(s, tasks, goal, budget, *_, **__):
        budget.spent += 100_000
        return "scored"
    monkeypatch.setattr(laststand, "smart_score", scored)
    options = "-b", "2M", "--smart"
    _, plan, _ = planned(capsys, *roots, *options)
    one, two = plan["repositories"]
    assert plan["may_spend"] == pytest.approx(1_700_000) and one["may_spend"] == pytest.approx(850_000)
    assert two["may_spend"] == pytest.approx(1_700_000 - one["planned"])
    _, r, _ = ran(capsys, *roots, *options, "--executor", "mock")
    spent = [one["spent"] for one in r["repositories"]]
    assert [turn.may for turn in turns] == pytest.approx([850_000, 1_700_000 - (spent[0] - 100_000)])
    assert r["spent"] == pytest.approx(sum(spent)) and min(spent) > 100_000
    _, plan, _ = planned(capsys, *roots, "-b", "100k", "--smart")  # it can cost more than there is
    assert plan["repositories"] == [] and all(
        out["why"].endswith(" jobs fits into the 0 tokens that it may spend") for out in plan["left_out"])


def test_scoring_that_costs_more_than_its_part_makes_the_other_plans_smaller(tmp_path, capsys, monkeypatch):
    roots, costs = [sized(tmp_path, name, count) for name, count in (("one", 1), ("two", 2))], []

    def scored(s, tasks, goal, budget, *_, **__):
        budget.spent += costs.pop(0)
        return "scored"
    monkeypatch.setattr(laststand, "smart_score", scored)
    costs[:] = 1_000, 60_000  # the second one has 48k
    code, plan, err = planned(capsys, *roots, "-b", "100k", "--smart", "--max-commits", "2")
    [one], [two] = plan["repositories"], plan["left_out"]
    assert code == 0 and plan["may_spend"] == one["may_spend"] == pytest.approx(34_000)
    assert 0 < plan["planned"] == one["planned"] <= 34_000 and one["notes"].count("scored") == 1
    assert [note[:33] for note in one["notes"] if "at most" in note] == ["a run makes at most 2 commits, be"]  # all
    listed = [job["title"] for job in one["jobs"] + one["standby"]]
    assert one["standby"] and len(set(listed)) == len(listed)
    assert two["why"].endswith(" jobs fits into the 0 tokens that it may spend")
    assert re.search(r"^plan: \d+ jobs in 1 repository, for \S+ tokens of the 34\.0k tokens that it may spend \(\d\d%",
                     err, re.M)
    costs[:] = 1_000, 100_000  # now nothing is left
    code, plan, err = planned(capsys, *roots, "-b", "100k", "--smart")
    assert code == 1 and plan["repositories"] == [] and plan["may_spend"] == 0
    assert all(out["why"].endswith(" jobs fits into the 0 tokens that it may spend") for out in plan["left_out"])
    assert "-" not in re.search(r"^plan: .*", err, re.M)[0]


def test_what_keeps_all_of_them_from_starting_is_said_once(tmp_path, capsys, monkeypatch):
    roots = [sized(tmp_path, name, 2) for name in ("one", "two", "three")]
    code, out, err = call(capsys, "run", *roots, "-b", "2M")
    assert (code, out) == (2, "") and err.startswith("error: nobody is here to agree to what this costs. ")
    full = [laststand.Window("session", "Current session", 100.0, time.time() + 3600)]
    monkeypatch.setattr(laststand, "usage", lambda *_: (full, False))
    code, out, err = call(capsys, "run", *roots, "-b", "2M", "--yes")
    assert (code, err) == (2, "error: the limit of your Claude max plan is reached, and laststand does not go beyond "
                              "it\n")
    assert out.count("Current session: 100% used") == 1 and out.count("paid by: ") == 1
    monkeypatch.setattr(laststand, "preflight", lambda _: ("", "claude is not logged in: run `claude` once to log in"))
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
    for said in out, call(capsys, "scan", one, two)[1]:
        first, second = said.split("repository 2 of 2: ")
        assert "docstrings" not in first.split("repository 1 of 2: ")[1] and ".blade" not in first
        assert "docstrings" in second and "src/b.blade" in second


def test_why_goes_by_the_jobs_of_each_repository(tmp_path, capsys, monkeypatch):
    """A kind of job can be there in only one of them, or cost something else in there."""
    theirs = {"laststand.toml": '[job.docstrings]\nfiles = ["src/*.py"]\nprompt = "Write docstrings in {path}."\n'
                                "value = 50\n[job.todo]\ntokens = 12345\n"}
    one, two = sized(tmp_path, "one", 1, **theirs), sized(tmp_path, "two", 2)
    monkeypatch.setattr(laststand, "is_terminal", lambda stream: True)
    monkeypatch.setattr(laststand, "agree", lambda text: True)

    def sizes(*roots):
        code, out, _ = call(capsys, "plan", *roots, "-b", "20M", "--why", "--skip", "commits")  # how many: it depends
        assert code == 0
        return [set(re.findall(r"\n +\S+ tokens = (.+)", part)) for part in out.split("\nrepository ")]
    (of_one,), (of_two,), (_, first, second) = sizes(one), sizes(two), sizes(one, two)
    assert any(size.startswith("12.3k to get going") for size in first) and first <= of_one and second <= of_two


def test_a_goal_can_be_that_of_a_single_one(tmp_path, capsys, monkeypatch):
    """A repository can ask for one, and that says nothing about the others. One that somebody types is for all."""
    one = sized(tmp_path, "one", 1, **{"laststand.toml": '[settings]\ngoal = "fewer bugs"\n'})
    two = sized(tmp_path, "two", 2)
    monkeypatch.setattr(laststand, "is_terminal", lambda stream: True)
    monkeypatch.setattr(laststand, "agree", lambda text: True)
    before, first, second = re.split("\nrepository [12] of 2: ", call(capsys, "plan", one, two, "-b", "2M")[1])
    assert "\ngoal: " not in before + second and "\ngoal: fewer bugs\n" in first
    _, plan, _ = planned(capsys, one, two, "-b", "2M")
    assert "goal" not in plan and [found["goal"] for found in plan["repositories"]] == ["fewer bugs", ""]
    out = call(capsys, "plan", one, two, "-b", "2M", "-g", "tests")[1]
    assert out.count("\ngoal: ") == 1 and "\ngoal: tests\n" in out.split("\nrepository 1 of 2: ")[0]


# ----------------------------------------------------------------- run

@pytest.fixture
def turns(monkeypatch):
    """What each run may do when its turn comes: its name, money, commits, and seconds."""
    seen, work = [], laststand.Run.work

    def noted(self):
        seen.append(SimpleNamespace(name=self.root.name, may=self.budget.left - self.reserve, commits=self.max_commits,
                                    seconds=None if self.deadline is None else self.deadline - time.time()))
        work(self)
    monkeypatch.setattr(laststand.Run, "work", noted)
    return seen


def ran(capsys, *args):
    """The document of a run that nobody has to agree to."""
    code, out, err = call(capsys, "run", *args, "--yes", "--json")
    return code, json.loads(out), err


def todo(folder, prompt, live):
    """A session that does what it is told, in one file. Its text says which."""
    path = re.search(r"src/\w+\.py", prompt)[0]
    write(folder, path, (folder / path).read_text().replace("# TODO: one", "# done"))


def branches(root):
    return [name for name in sh(root, "for-each-ref", "--format=%(refname:short)", "refs/heads").split()
            if name.startswith("laststand")]


def test_kinds_of_the_same_name_go_by_the_numbers_of_their_repository(tmp_path, capsys, monkeypatch):
    """What such jobs need in the first one says nothing about the second. All jobs there would be cut off."""
    numbers, needs = {"small": 20_000, "big": 100_000}, {"small": 20_000, "big": 105_000}
    roots = [sized(tmp_path, name, 3, **{"laststand.toml": (
        f'[job.port]\nfiles = ["src/m*.py"]\nprompt = "Port `{{path}}` of {name}."\nwrite = true\n'
        f"tokens = {numbers[name]}\nper-token = 0\n")}) for name in numbers]
    for root in roots:
        laststand.settings({"cmd": "run"}, root, ask=lambda text: True)  # the user has read it, and agrees

    def port(folder, prompt, live):
        needed = needs["small" if "small" in prompt else "big"]
        if live.max_tokens < needed:
            return Result(False, int(live.max_tokens), 0.01, error="stopped at its cap")
        write(folder, f"{re.search('m[0-9]', prompt)[0]}.txt", "done\n")
        return Result(True, needed, 0.01, "done")
    Team(monkeypatch, work=port)
    code, r, err = ran(capsys, *roots, "-b", "420k", "--only", "port", "--models", "opus")
    assert [[j["verdict"] for j in one["jobs"]] for one in r["repositories"]] == [["unverified"] * 3] * 2
    assert [row["numbers"] for row in laststand.Calibration().rows] == [[20_000, 0]] * 3 + [[100_000, 0]] * 3


def test_each_repository_gets_a_branch_and_a_report_of_its_own(tmp_path, capsys, monkeypatch, turns):
    big, small = sized(tmp_path, "big", 4), sized(tmp_path, "small", 1)
    Team(monkeypatch, work=todo)
    code, out, err = call(capsys, "run", big, small, "-b", "2M", "--yes", "--only", "todo")
    assert (code, err) == (0, "") and [turn.name for turn in turns] == ["small", "big"]
    first, second = out.split("\nrepository 1 of 2: ")[2:], out.split("\nrepository 2 of 2: ")[2:]
    assert re.match(re.escape(str(small)) + r", with up to 950\.0k tokens, done in [\w. ]+ at most\n\[1] starts: ",
                    first[0])
    assert second[0].startswith(f"{big}, with up to ") and len(records(small)) == len(records(big)) == 1
    for root, count in (small, 2), (big, 5):
        [branch], [r] = branches(root), records(root)
        assert r["branch"] == branch and len(sh(root, "log", "--format=%h", f"main..{branch}").split()) == count
        assert f"\nchanges: on branch {branch}, to see with: git -C {root.as_posix()} diff HEAD...{branch}\n" in out
        assert f"\nreport: {laststand.state_dir(root)}{os.sep}report-{r['stamp']}.md\n" in out
        assert not sh(root, "status", "--porcelain") and len(sh(root, "worktree", "list").splitlines()) == 1
    assert out.endswith(
        f"\n\nrepository 1 of 2: {small}: 0 verified, 2 unverified, 0 parked, on branch {branches(small)[0]}\n"
        f"repository 2 of 2: {big}: 0 verified, 5 unverified, 0 parked, on branch {branches(big)[0]}\n"
        "done: 0 verified, 7 unverified, 0 parked in 2 repositories\nspent: 140.0k tokens of 2.0M tokens (7%)\n")


def test_the_question_is_one_for_all(tmp_path, capsys, monkeypatch):
    one, two, three = sized(tmp_path, "one", 2), sized(tmp_path, "two", 3), sized(tmp_path, "three", 4)
    questions = []
    monkeypatch.setattr(laststand, "somebody_is_here", lambda: True)
    monkeypatch.setattr(laststand, "confirm", lambda question: questions.append(question))
    code, out, _ = call(capsys, "run", one, two, "-b", "2M")
    assert code == 1 and questions == [
        "\nSpend up to 1.9M tokens now, in 2 repositories, paid by your Claude max plan? [y/N] "]
    assert out.count("[1] starts: ") == 0 and not (laststand.state_dir(one) / "out").exists()
    monkeypatch.setattr(laststand, "find_tests", lambda s: ("" if s.root == str(one) else "make check", "make", "x"))
    call(capsys, "run", one, two, three, "-b", "2M")
    assert questions[-1].endswith(" plan, and run the tests of 2 of them on what the jobs write? [y/N] ")
    out = call(capsys, "run", two, three, "-b", "2M")[1]
    assert questions[-1].endswith(" plan, and run their tests on what the jobs write? [y/N] ")
    assert out.count("\nFirst, the tests of all repositories run. ") == 1
    out = call(capsys, "run", two, three, "-b", "2M", "--executor", "mock")[1]  # that runs nothing
    assert questions[-1].endswith(", paid by nobody, this is a mock run? [y/N] ") and "First, the tests " not in out
    monkeypatch.setattr(laststand, "find_tests", lambda s: ("", "nobody knows", "x"))
    out = call(capsys, "run", two, three, "-b", "2M")[1]
    assert questions[-1].endswith(" plan, without running any tests? [y/N] ") and "First, the tests " not in out


@pytest.mark.parametrize("share", [0.1, 1, 4])
def test_together_they_never_spend_more_than_that(tmp_path, capsys, monkeypatch, share, turns):
    """Whatever the jobs really cost: what is saved goes on, and what costs more is taken from those still to come."""
    roots = [sized(tmp_path, name, count) for name, count in (("one", 3), ("two", 4), ("three", 5))]
    monkeypatch.setattr(laststand, "run_mock", lambda task, opt, cap: Result(
        True, int(opt.tokens * min(share, cap)), opt.usd * min(share, cap), "t"))
    code, r, _ = ran(capsys, *roots, "-b", "200k", "--executor", "mock")
    each = r["repositories"]
    assert code == 0 and [one["repo"] for one in each] == list(map(str, roots)) and r["exit"] == 0
    assert r["stop"] in ("all have had their turn", "the budget is used up") and r["left_out"] == []
    assert r["spent"] == pytest.approx(sum(one["spent"] for one in each)) and r["spent"] <= 190_000
    left = 190_000
    for still, turn, one in zip((3, 2, 1), turns, each, strict=True):
        assert turn.may == pytest.approx(left / still) and one["spent"] <= turn.may + 1e-6
        left -= one["spent"]
    assert turns[-1].may > 190_000 / 3 if share < 1 else r["spent"] > 0.5 * 190_000


def test_once_the_budget_is_used_up_nothing_else_begins(tmp_path, capsys, monkeypatch, turns):
    """A job can pass its cap by one response. If the budget is small, that can be all that was left for the others."""
    roots = [sized(tmp_path, name, count) for name, count in (("one", 1), ("two", 2))]
    monkeypatch.setattr(laststand, "run_mock", lambda task, opt, cap: Result(True, 60_000, 0.3, "t"))
    code, out, err = call(capsys, "run", *roots, "-b", "50k", "--yes", "--executor", "mock", "--models", "opus",
                          "-j", "1")
    assert (code, err) == (1, "") and [turn.name for turn in turns] == ["one"]
    assert f"\nrepository 2 of 2: {roots[1]}: its turn has not come: the budget is used up\n" in out
    assert out.endswith("\nspent: 60.0k tokens of 50.0k tokens (120%)\n")


def test_as_long_as_there_is_something_left_the_next_one_has_its_turn(tmp_path, capsys, monkeypatch, turns):
    roots = [sized(tmp_path, name, count) for name, count in (("one", 1), ("two", 2))]
    monkeypatch.setattr(laststand, "run_mock", lambda task, opt, cap: Result(True, 46_000, 0.23, "t"))
    out = call(capsys, "run", *roots, "-b", "50k", "--yes", "--executor", "mock", "--models", "opus", "-j", "1")[1]
    assert [turn.name for turn in turns] == ["one", "two"]
    assert f"\nrepository 2 of 2: {roots[1]}, with up to 1.5k tokens" in out and "has not come" not in out


def test_money_that_is_left_over_only_buys_what_the_plan_has_shown(tmp_path, capsys, monkeypatch):
    roots = [sized(tmp_path, "one", 3), sized(tmp_path, "two", 9)]
    monkeypatch.setattr(laststand, "run_mock", lambda task, opt, cap: Result(True, opt.tokens // 10, opt.usd / 10, "t"))
    options = "-b", "120k", "--max-commits", "60", "--models", "opus"
    _, plan, _ = planned(capsys, *roots, *options)
    shown = [{job["id"] for job in one["jobs"] + one["standby"]} for one in plan["repositories"]]
    _, r, _ = ran(capsys, *roots, *options, "--executor", "mock")
    done = [{job["id"] for job in one["jobs"]} for one in r["repositories"]]
    assert done[1] - {job["id"] for job in plan["repositories"][1]["jobs"]}  # there was enough for more than planned
    assert all(ids <= known for ids, known in zip(done, shown, strict=True))


def test_what_one_does_not_commit_the_others_may(tmp_path, capsys, monkeypatch, turns):
    roots = [sized(tmp_path, name, count) for name, count in (("one", 5), ("two", 6), ("three", 7))]
    Team(monkeypatch, work=lambda folder, prompt, live: folder.parts and "two" in str(folder) and todo(
        folder, prompt, live) or None)
    code, out, _ = call(capsys, "run", *roots, "-b", "3M", "--yes", "--only", "todo", "--max-commits", "6")
    made = [len(sh(root, "log", "--format=%h", f"main..{branches(root)[0]}").split()) if branches(root) else 0
            for root in roots]
    assert [turn.commits for turn in turns] == [2, 3, 3] and made == [0, 3, 0]
    assert out.count(" commits, 2 of them here, because somebody has to review them. ") == 1  # that was the plan
    assert "\nended: a run makes at most 6 commits, 3 of them here, unless --max-commits says otherwise\n" in out


def test_the_limit_that_has_ended_it_is_the_one_that_is_named(tmp_path, capsys, monkeypatch, turns):
    """The plan had less room for the second one, because the first one wanted some as well. It has not taken any."""
    one, two = sized(tmp_path, "one", 5), sized(tmp_path, "two", 6)
    write(two, "laststand.toml", "[settings]\nmax-commits = 4\n")
    write(laststand.HOME, "config.toml", "[settings]\nmax-commits = 6\n")
    Team(monkeypatch, work=lambda folder, prompt, live: "two" in str(folder) and todo(folder, prompt, live) or None)
    out = call(capsys, "run", one, two, "-b", "3M", "--yes", "--only", "todo")[1]
    assert "\nnote: a run makes at most 6 commits, 3 of them here, because somebody has to review them. " in out
    assert [turn.commits for turn in turns] == [3, 4]
    assert "\nended: a run makes at most 4 commits, unless --max-commits says otherwise\n" in out


def test_what_the_jobs_of_one_have_taken_counts_for_those_of_the_next(tmp_path, capsys, monkeypatch):
    roots = [sized(tmp_path, name, count) for name, count in (("one", 3), ("two", 4))]
    Team(monkeypatch, work=todo)
    options = "-b", "2M", "--only", "todo", "--models", "opus"
    _, plan, _ = planned(capsys, *roots, *options)
    _, r, _ = ran(capsys, *roots, *options, "-j", "1")
    before, after = ([job["est_tokens"] for job in one["jobs"]] for one in r["repositories"])
    assert before[0] == plan["repositories"][0]["jobs"][0]["tokens"] < 15_000
    assert all(tokens == pytest.approx(20_000, rel=0.05) for tokens in after)  # that is what each has taken there


def test_a_turn_without_a_job_has_a_reason(tmp_path, capsys, monkeypatch, turns):
    """What the first one had to do was done already when its turn came. Its line in the end says that."""
    roots = [sized(tmp_path, name, count) for name, count in (("one", 1), ("two", 2))]
    prepare = laststand.Run.prepare
    monkeypatch.setattr(laststand.Run, "prepare", lambda self: prepare(self) or (
        self.root.name == "one" and self.pending.clear()))
    Team(monkeypatch, work=todo)
    code, out, _ = call(capsys, "run", *roots, "-b", "2M", "--yes", "--only", "todo")
    assert code == 1 and [turn.name for turn in turns] == ["one", "two"]
    assert f"\nrepository 1 of 2: {roots[0]}: all jobs done\n" in out.split("\nreport: ")[-1]
    assert "\ndone: 0 verified, 3 unverified, 0 parked in 1 repository\n" in out


@pytest.mark.parametrize("seen", [True, False])
def test_the_bell_rings_once(tmp_path, capsys, monkeypatch, seen):
    roots = [sized(tmp_path, name, count) for name, count in (("one", 1), ("two", 2))]
    monkeypatch.setattr(sys.stdout, "isatty", lambda: seen, raising=False)
    out = call(capsys, "run", *roots, "-b", "2M", "--yes", "--executor", "mock")[1]
    assert out.count("\a") == seen and out.endswith("\a\n" * seen or "%)\n")


CHECK = ('import pathlib, sys\nfiles = pathlib.Path("src").glob("*.py")\n'
         'sys.exit("nonsense" in "".join(file.read_text() for file in files))\n')
BROKEN = "import sys\nsys.exit('nothing works')\n"
WITH = f'"{sys.executable}" check.py'


@pytest.fixture
def tested(tmp_path, monkeypatch):
    """Repositories whose tests pass, or do not. laststand breaks a file with something that check.py finds."""
    monkeypatch.setitem(laststand.BROKEN, ".py", "nonsense")
    return lambda name, count, check=CHECK: sized(tmp_path, name, count, **{"check.py": check})


def test_the_tests_of_all_come_first(tested, capsys, monkeypatch, turns):
    """Or the part of one whose tests cannot judge would be lost once the others are done."""
    roots = [tested("one", 1), tested("two", 2, BROKEN), tested("three", 3)]
    others = []  # copies of repositories whose turn it is not: with their dependencies, they can be big

    def work(folder, prompt, live):
        others.extend(copy for root in roots for copy in laststand.copies_in(laststand.state_dir(root) / "bench")
                      if laststand.state_dir(root) not in folder.parents)
        todo(folder, prompt, live)
    Team(monkeypatch, work=work)
    code, out, err = call(capsys, "run", *roots, "-b", "2M", "--yes", "--only", "todo", "--test", WITH, "-j", "1")
    told = out.split("those after it.\n")[1]
    before, after = told.split(f"\nrepository 1 of 3: {roots[0]}, with up to ", 1)
    for n, root in enumerate(roots, 1):  # each has its name above what is said about it, once
        assert before.count(f"\nrepository {n} of 3: {root}\nfirst the tests, on a copy of your last commit: ") == 1
        assert before.count("\nrepository ") == 3 and " starts: " not in before
    assert "first the tests" not in after
    why = "needs setup: the tests do not pass on your last commit (exit code 1)"
    assert f"\nnote: without {roots[1]}: {why}\n" in before and [turn.name for turn in turns] == ["one", "three"]
    assert turns[0].may == pytest.approx(950_000) and (code, err) == (1, "")  # half of it, not a third
    ends = [line.split(": ", 2)[1:] for line in out.split("\nreport: ")[-1].splitlines() if " of 3: " in line]
    assert [[root, re.sub(r"/[\d-]+", "", said)] for root, said in ends] == [
        [str(roots[0]), "2 verified, 0 unverified, 0 parked, on branch laststand"], [str(roots[1]), why],
        [str(roots[2]), "4 verified, 0 unverified, 0 parked, on branch laststand"]]
    assert "\ndone: 6 verified, 0 unverified, 0 parked in 2 repositories\n" in out
    assert out.count("First, the tests of all repositories run.") == 1
    assert [r["exit"] for root in roots for r in records(root)] == [0, 2, 0]
    assert not others


def test_a_job_and_the_tests_can_need_a_copy_at_the_same_moment(tested, capsys, monkeypatch):
    """They do when the first job of a turn has ended. git fails if it comes across a copy that it is just making for
    somebody else. That happens about once in a thousand times, and then no other job of that repository started."""
    roots, at_work, real = [tested("one", 1), tested("two", 2)], [], laststand._git

    def git(root, *args, **how):
        if args[0] != "worktree":
            return real(root, *args, **how)
        met = bool(at_work)
        at_work.append(args)
        try:
            time.sleep(0.05)
            if met or len(at_work) > 1:
                return subprocess.CompletedProcess(args, 128, "", "fatal: failed to read .git/worktrees/11/commondir")
            return real(root, *args, **how)
        finally:
            at_work.remove(args)
    monkeypatch.setattr(laststand, "_git", git)
    Team(monkeypatch, work=todo)
    code, out, _ = call(capsys, "run", *roots, "-b", "2M", "--yes", "--only", "todo", "--test", WITH, "-j", "1")
    assert [r["stop"] for root in roots for r in records(root)] == ["all jobs done"] * 2 and code == 0
    assert "\ndone: 5 verified, 0 unverified, 0 parked in 2 repositories\n" in out


def test_after_the_wait_there_is_still_a_second_chance(tested, capsys, monkeypatch, turns):
    """The copy for the tests is made again when the turn comes. Something can go wrong once in that."""
    roots, furnish, bad = [tested("one", 1), tested("two", 2)], laststand.Bench.furnish, []

    def furnished(self):
        if turns and self.root.name == turns[-1].name and not bad:
            bad.append(self.root.name)
            raise RuntimeError("cannot copy node_modules: it has just changed")
        furnish(self)
    monkeypatch.setattr(laststand.Bench, "furnish", furnished)
    Team(monkeypatch, work=todo)
    code, out, _ = call(capsys, "run", *roots, "-b", "2M", "--yes", "--only", "todo", "--test", WITH)
    assert code == 0 and bad == ["one"] and "\ndone: 5 verified, 0 unverified, 0 parked in 2 repositories\n" in out


def test_if_no_tests_can_judge_no_job_starts(tested, capsys, monkeypatch):
    roots = [tested("one", 1, BROKEN), tested("two", 2, BROKEN)]
    monkeypatch.setattr(laststand, "run_claude", lambda *_, **__: pytest.fail("it has started"))
    code, out, err = call(capsys, "run", *roots, "-b", "2M", "--yes", "--test", WITH)
    assert (code, err) == (2, "error: needs setup: the tests do not pass on your last commit (exit code 1)\n")
    assert out.endswith(f"\nnote: without {roots[1]}: {err.removeprefix('error: ')}\ndone: no job has started\n"
                        "spent: 0 tokens of 2.0M tokens (0%)\n")
    write(roots[0], "check.py", "")
    sh(roots[0], "commit", "-q", "-a", "-m", "check nothing")
    code, r, err = ran(capsys, *roots, "-b", "2M", "--test", WITH)
    assert code == r["exit"] == 2 and [one["exit"] for one in r["repositories"]] == [2, 2]
    assert err.endswith("error: needs setup: the tests of none of these repositories can judge the jobs\n")


@pytest.mark.parametrize("late", ["after the tests of the first one", "after those of all", "during them"])
def test_if_the_time_is_up_before_the_first_turn_no_job_has_started(tested, capsys, monkeypatch, turns, late):
    """For a script, that is something else than a run which has brought nothing: see the page about exit codes."""
    roots, shift = [tested("one", 1), tested("two", 2, BROKEN if late == "after those of all" else CHECK)], [0]
    monkeypatch.setattr(time, "time", lambda now=time.time: now() + shift[0])
    prepare, trial = laststand.Run.prepare, laststand.Bench.run

    def prepared(self):
        prepare(self)
        if self.root.name == "one" and late != "after those of all" or self.root.name == "two":
            shift[0] = 3600

    def tried(self, *args, **options):
        shift[0] = 3600 * (late == "during them")
        return trial(self, *args, **options)
    monkeypatch.setattr(laststand.Run, "prepare", prepared)
    monkeypatch.setattr(laststand.Bench, "run", tried)
    monkeypatch.setattr(laststand, "run_claude", lambda *_, **__: pytest.fail("it has started"))
    code, r, err = ran(capsys, *roots, "-b", "2M", "--only", "todo", "--test", WITH, "--deadline", "30m")
    assert code == r["exit"] == 2 and turns == [] and not any(one["jobs"] for one in r["repositories"])
    assert r["stop"] == "the deadline has come" and err.endswith("\nerror: the deadline has come\n")


def test_no_job_has_started_if_each_has_another_reason(tested, capsys, monkeypatch, turns):
    roots, move, full = [tested("one", 1, BROKEN), tested("two", 2)], laststand.Bench.move, ["two"]

    def moved(self, commit):
        if self.root.name in full:
            raise RuntimeError("git worktree failed: no space left")
        move(self, commit)
    monkeypatch.setattr(laststand.Bench, "move", moved)
    code, r, err = ran(capsys, *roots, "-b", "2M", "--only", "todo", "--test", WITH)
    assert code == r["exit"] == 2 and [one["exit"] for one in r["repositories"]] == [2, 2] and turns == []
    assert err.endswith("\nerror: no job could start in any of these repositories\n")
    for root, one in zip(roots, r["repositories"], strict=True):
        assert f"\nnote: without {root}: {one['stop']}\n" in err
    full.append("one")  # now it is the same
    code, r, err = ran(capsys, *roots, "-b", "2M", "--only", "todo", "--test", WITH)
    assert code == r["exit"] == 2 and err.endswith(f"\nerror: {r['repositories'][0]['stop']}\n") and turns == []
    assert "git worktree failed: no space left" in r["stop"]


@pytest.mark.parametrize("full", [["one"], ["one", "two"]])
def test_a_turn_without_a_job_says_why(tmp_path, capsys, monkeypatch, full):
    """A single run has it in the last line of all. Here, that line is about all repositories."""
    roots, reset = [sized(tmp_path, name, count) for name, count in (("one", 1), ("two", 2))], laststand.Worktree.reset

    def failed(self, *args):
        name = self.path.parents[1].name[:3]
        if name in full:
            raise RuntimeError(f"git reset failed: no space left for {name}")
        reset(self, *args)
    monkeypatch.setattr(laststand.Worktree, "reset", failed)
    Team(monkeypatch, work=todo)
    code, out, err = call(capsys, "run", *roots, "-b", "2M", "--yes", "--only", "todo")
    for number, name in enumerate(full, 1):
        turn = out.split(f"\nrepository {number} of 2: ")[2].split("\nreport: ")[0]
        assert "\ndone: 0 verified, 0 unverified, 0 parked\nspent: 0 tokens of " in turn
        assert turn.endswith(f"\nstopped: git reset failed: no space left for {name}")
    assert (code, err) == ((1, "") if len(full) == 1 else
                           (2, "error: no job could start in any of these repositories\n"))


@pytest.mark.parametrize("why", ["the deadline has come", "git worktree failed: no space left"])
def test_a_single_run_without_a_job_ends_in_the_same_way(tested, capsys, monkeypatch, why):
    root, shift, move = tested("one", 1), [0], laststand.Bench.move
    monkeypatch.setattr(time, "time", lambda now=time.time: now() + shift[0])

    def moved(self, commit):
        if why.startswith("git"):
            raise RuntimeError(why)
        shift[0] = 3600
        move(self, commit)
    monkeypatch.setattr(laststand.Bench, "move", moved)
    monkeypatch.setattr(laststand, "run_claude", lambda *_, **__: pytest.fail("it has started"))
    code, r, err = ran(capsys, root, "-b", "2M", "--only", "todo", "--test", WITH, "--deadline", "30m")
    assert code == r["exit"] == 2 and r["jobs"] == [] and r["stop"] == f"stopped before the first job: {why}"
    assert err.endswith(f"\nerror: {r['stop']}\n") and err.count(r["stop"]) == 1


@pytest.mark.parametrize("over", [laststand.OVERAGE, laststand.LIMIT])
def test_a_limit_is_not_forgotten_if_the_run_breaks_off_at_the_same_time(tmp_path, capsys, monkeypatch, turns, over):
    """Nobody looks at the sessions any more then, and the next repository would go on paying for them."""
    roots = [sized(tmp_path, name, count) for name, count in (("one", 1), ("two", 2), ("three", 3))]
    look = laststand.Run.look

    def work(folder, prompt, live):
        live.over = over if "two" in str(folder) else ""
        return todo(folder, prompt, live)

    def looked(self):
        if any(job.live.over for job in self.running):
            raise OSError(28, "No space left on device")
        look(self)
    monkeypatch.setattr(laststand.Run, "look", looked)
    Team(monkeypatch, work=work)
    code, r, _ = ran(capsys, *roots, "-b", "2M", "--only", "todo", "-j", "1")
    assert code == 1 and [turn.name for turn in turns] == ["one", "two"] and r["stop"] == over
    assert r["repositories"][1]["stop"].startswith("crashed: OSError: ")


@pytest.mark.parametrize("lost", ["the answer", "the record"])
def test_an_outage_is_not_forgotten_if_the_run_breaks_off_at_the_same_time(tmp_path, capsys, monkeypatch, turns, lost):
    """What has come of the session is written down first, and the disk can be full."""
    roots = [sized(tmp_path, name, count) for name, count in (("one", 1), ("two", 2))]
    state = laststand.state_dir(roots[0])

    def work(folder, prompt, live):
        if lost == "the record":
            full_disk(monkeypatch, state)
        else:
            shutil.rmtree(state / "out")
        return Result(False, 0, 0.0, "API Error: 529", error="API Error: 529", outage=True)
    Team(monkeypatch, work=work)
    code, r, _ = ran(capsys, *roots, "-b", "2M", "--only", "todo", "-j", "1")
    assert code == 1 and [turn.name for turn in turns] == ["one"] and r["stop"] == "API Error: 529"
    assert r["repositories"][0]["stop"].startswith("crashed: ")


@pytest.mark.parametrize("result", [None, Result(False, error="claude exited 1", outage=True)])
def test_a_limit_stands_whatever_ends_after_it(tmp_path, capsys, monkeypatch, turns, result):
    """Two sessions are at work, and only one of them has come to it. That one can also end with an error of its own."""
    roots, first = [sized(tmp_path, name, count) for name, count in (("one", 1), ("two", 2))], threading.Lock()

    def work(folder, prompt, live):
        if first.acquire(blocking=False):
            live.over = laststand.LIMIT
            return result
        assert until(lambda: live.stopped)
        return None
    Team(monkeypatch, size=2, work=work)
    code, r, _ = ran(capsys, *roots, "-b", "2M", "--only", "todo", "-j", "2")
    assert code == 1 and [turn.name for turn in turns] == ["one"] and r["stop"] == laststand.LIMIT
    assert len(r["repositories"][0]["jobs"]) == 2


def test_what_a_killed_run_has_left_is_in_a_report_even_if_no_turn_comes(tmp_path, capsys, monkeypatch, turns):
    """It is saved before the first job starts, and only once. After that, nobody would find it."""
    roots, work = [sized(tmp_path, name, count) for name, count in (("one", 1), ("two", 2))], laststand.Run.work
    killed(roots[1], half_done)

    def slow(self):
        work(self)
        monkeypatch.setattr(time, "time", lambda now=time.time: now() + 600)
    monkeypatch.setattr(laststand.Run, "work", slow)
    code, r, _ = ran(capsys, *roots, "-b", "2M", "--executor", "mock", "--deadline", "10m")
    last = r["repositories"][1]
    [note] = last["notes"]
    [patch] = re.findall(r"its changes: (\S+\.patch)", note)
    assert code == 1 and "an earlier run was killed and has left changes" in note
    assert last["stop"] == "its turn has not come: the deadline has come"
    report = Path(last["report"])
    assert "+y = 2" in (report.parent / patch).read_text("utf-8") and patch in report.read_text("utf-8")


@pytest.mark.parametrize("over, result", [
    (laststand.LIMIT, Result(False, 100, 0.01, error=laststand.LIMIT, outage=True)),
    (laststand.OVERAGE, Result(True, 100, 0.01, "done")),  # that one was over before it could be stopped
    ("", Result(False, 100, 0.01, error="API Error: 529 Overloaded", outage=True))])
def test_who_pays_is_the_same_for_all(tmp_path, capsys, monkeypatch, turns, over, result):
    """Once a limit is reached, or nobody answers any more, no other repository gets a turn."""
    roots = [sized(tmp_path, name, count) for name, count in (("one", 1), ("two", 2), ("three", 3))]
    why = over or result.error

    def work(folder, prompt, live):
        if "two" in str(folder):
            live.over = over
            return result
        return todo(folder, prompt, live)
    Team(monkeypatch, work=work)
    code, r, _ = ran(capsys, *roots, "-b", "2M", "--only", "todo")
    assert code == r["exit"] == 1 and [turn.name for turn in turns] == ["one", "two"]
    assert [one["repo"] for one in r["repositories"]] == list(map(str, roots)) and r["stop"] == why
    last = r["repositories"][2]
    assert (last["stop"], last["exit"], last["jobs"]) == (f"its turn has not come: {why}", 2, []) and not r["left_out"]
    out = call(capsys, "run", *roots, "-b", "2M", "--yes", "--only", "todo", "--again")[1].split("\nreport: ")[-1]
    assert f", stopped: {why}\n" in out.split(f"\nrepository 2 of 3: {roots[1]}: ")[1]
    assert not laststand.copies_in(laststand.state_dir(roots[2]) / "bench")


def test_who_pays_is_asked_for_all_at_once(tmp_path, capsys, monkeypatch):
    roots, asked_for = [sized(tmp_path, name, 2) for name in ("one", "two", "three")], []
    monkeypatch.setattr(laststand, "preflight", lambda _: asked_for.append("who") or ("your Claude max plan", ""))
    monkeypatch.setattr(laststand, "usage", lambda *_: asked_for.append("how much") or ([], False))
    monkeypatch.setattr(laststand, "somebody_is_here", lambda: True)
    monkeypatch.setattr(laststand, "confirm", lambda question: False)
    assert call(capsys, "run", *roots, "-b", "2M")[0] == 1 and asked_for == ["who", "how much"]


def test_whoever_interrupts_it_ends_all_of_it(tested, capsys, monkeypatch, turns):
    roots = [tested("one", 1), tested("two", 2), tested("three", 3)]

    Team(monkeypatch, work=lambda folder, prompt, live: ctrl_c(live))
    code, out, err = call(capsys, "run", *roots, "-b", "2M", "--yes", "--only", "todo", "--test", WITH, "--after-run",
                          "false")
    assert (code, err) == (130, "") and [turn.name for turn in turns] == ["one"] and "`false`" not in out
    assert f"\nrepository 2 of 3: {roots[1]}: its turn has not come: interrupted\n" in out
    for root in roots:  # nothing stays behind
        [r] = records(root)
        assert len(sh(root, "worktree", "list").splitlines()) == 1 and bool(r["jobs"]) == (root == roots[0])


def test_whoever_interrupts_the_tests_ends_all_of_it(tested, capsys, monkeypatch, turns):
    roots = [tested("one", 1), tested("two", 2)]
    monkeypatch.setattr(laststand.Bench, "run", lambda self, *_, **__: signal.raise_signal(
        signal.SIGINT) or laststand.Trial("interrupted", none=True))
    code, r, err = ran(capsys, *roots, "-b", "2M", "--only", "todo", "--test", WITH)
    assert code == r["exit"] == 130 and turns == [] and [one["exit"] for one in r["repositories"]] == [130]
    assert [one["repo"] for one in r["left_out"]] == [str(roots[1])] and r["stop"] == "interrupted"
    assert err.endswith("\ndone: no job has started\nspent: 0 tokens of 2.0M tokens (0%)\n") and "without" not in err


@pytest.mark.parametrize("mistake", [OSError("no space left"), KeyError("ours")])
def test_what_goes_wrong_in_one_run_does_not_leave_the_others_open(tmp_path, capsys, monkeypatch, turns, mistake):
    """The disk can be full there, or a file cannot be read. A mistake of ours ends all: its traceback helps to find
    it. But somebody may be waiting for a sign, far from the terminal."""
    roots = [sized(tmp_path, name, count) for name, count in (("one", 1), ("two", 2), ("three", 3))]
    closed, close, choose, told = [], laststand.Run.close, laststand.Run.choose, []

    def chosen(self):
        if self.root.name == "two" and self.log:  # its first job is at work
            raise mistake
        return choose(self)
    monkeypatch.setattr(laststand.Run, "choose", chosen)
    monkeypatch.setattr(laststand.Run, "close", lambda self: closed.append(self.root.name) or close(self))
    monkeypatch.setattr(laststand, "call_afterwards", lambda command, folder, record, budget: told.append(record))
    options = "-b", "2M", "--yes", "--executor", "mock", "--after-run", "a sign"
    if isinstance(mistake, OSError):
        code, out, _ = call(capsys, "run", *roots, *options)
        assert code == 1 and "crashed: OSError: no space left\n" in out.split(f"\nrepository 2 of 3: {roots[1]}: ")[1]
        assert [turn.name for turn in turns] == ["one", "two", "three"]
    else:
        with pytest.raises(KeyError, match="ours"):
            call(capsys, "run", *roots, *options)
        out = capsys.readouterr().out
        assert f"\nrepository 3 of 3: {roots[2]}: its turn has not come: crashed: KeyError: 'ours'\ndone: " in out
        assert [turn.name for turn in turns] == ["one", "two"]
    assert sorted(closed) == ["one", "three", "two"] and len(records(roots[1])) == 1
    [r], spent = told, [one["spent"] for root in roots for one in records(root)]
    assert r["exit"] == 1 and r["spent"] == pytest.approx(sum(spent)) and spent[1] > 0


def test_a_report_that_cannot_be_written_takes_nobodys_turn(tmp_path, capsys, monkeypatch, turns):
    """What the jobs of that one have cost counts all the same, and there is a branch to look at."""
    roots = [sized(tmp_path, name, count) for name, count in (("one", 1), ("two", 2), ("three", 3))]
    Team(monkeypatch, work=todo)
    full_disk(monkeypatch, laststand.state_dir(roots[0]))
    code, out, _ = call(capsys, "run", *roots, "-b", "2M", "--yes", "--only", "todo")
    assert code == 1 and [turn.name for turn in turns] == ["one", "two", "three"]
    [branch] = branches(roots[0])
    end = out.split("\nreport: ")[-1]
    assert (f"\nrepository 1 of 3: {roots[0]}: 0 verified, 2 unverified, 0 parked, on branch {branch}, crashed: OSError"
            in end)
    assert "\ndone: 0 verified, 9 unverified, 0 parked in 3 repositories\nspent: 180.0k tokens of 2.0M tokens " in end
    code, r, _ = ran(capsys, *roots, "-b", "2M", "--only", "todo", "--again")
    assert code == r["exit"] == 1 and r["spent"] == sum(one["spent"] for one in r["repositories"]) == 180_000
    assert [len(one["jobs"]) for one in r["repositories"]] == [2, 3, 4]
    assert "could not be completed: [Errno 28] No space" in r["repositories"][0]["notes"][-1]


def test_that_no_job_has_started_stays_true_without_a_report(tested, capsys, monkeypatch):
    root = tested("one", 1, BROKEN)
    full_disk(monkeypatch, laststand.state_dir(root))
    code, out, err = call(capsys, "run", root, "-b", "2M", "--yes", "--only", "todo", "--test", WITH)
    assert code == 2 and err.startswith("error: needs setup: ") and err.count("\n") == 1
    assert "\nnote: the report could not be completed: [Errno 28] No space left on device\n" in out


def test_a_run_that_cannot_begin_takes_nobodys_turn(tmp_path, capsys, monkeypatch, turns):
    roots = [sized(tmp_path, name, count) for name, count in (("one", 1), ("two", 2))]
    full, make = ["one"], Run.__init__

    def made(self, s, *args, **options):
        if s.root in [str(root) for root in roots if root.name in full]:
            raise OSError(28, f"No space left for {Path(s.root).name}")
        make(self, s, *args, **options)
    monkeypatch.setattr(laststand.Run, "__init__", made)
    Team(monkeypatch, work=todo)
    code, r, err = ran(capsys, *roots, "-b", "2M", "--only", "todo")
    assert code == r["exit"] == 1 and [turn.name for turn in turns] == ["two"]
    assert turns[0].may == pytest.approx(1_900_000)  # all of it, but for the reserve
    assert r["left_out"] == [{"repo": str(roots[0]), "why": "[Errno 28] No space left for one"}]
    assert f"\nnote: without {roots[0]}: [Errno 28] No space left for one\n" in err
    full.append("two")
    code, r, err = ran(capsys, *roots, "-b", "2M", "--only", "todo", "--again")
    assert code == r["exit"] == 2 and r["repositories"] == [] and len(r["left_out"]) == 2 and len(turns) == 1
    assert err.endswith("\nerror: no job could start in any of these repositories\n")


def test_a_mistake_of_ours_is_raised_before_the_first_job_as_well(tmp_path, capsys, monkeypatch, turns):
    roots = [sized(tmp_path, name, count) for name, count in (("one", 1), ("two", 2))]
    told = []
    monkeypatch.setattr(laststand.Run, "rescue", lambda self: {}["ours"])
    monkeypatch.setattr(laststand, "call_afterwards", lambda command, folder, record, budget: told.append(record))
    with pytest.raises(KeyError, match="ours"):
        call(capsys, "run", *roots, "-b", "2M", "--yes", "--executor", "mock", "--after-run", "a sign")
    assert turns == [] and capsys.readouterr().out.endswith("\ndone: no job has started\n"
                                                            "spent: 0 tokens of 2.0M tokens (0%)\n")
    assert [len(records(root)) for root in roots] == [1, 0]
    with pytest.raises(KeyError, match="ours"):  # Python ends with 1 then, and for a single one that is the same
        call(capsys, "run", roots[1], "-b", "2M", "--yes", "--executor", "mock", "--after-run", "a sign")
    assert [(r["exit"], r["stop"]) for r in told] == [(1, "crashed: KeyError: 'ours'")] * 2


def test_whoever_interrupts_a_run_that_begins_ends_all_of_it(tmp_path, capsys, monkeypatch, turns):
    """Git gives up then, whatever it is doing. That is not what somebody has to know about this repository."""
    roots = [sized(tmp_path, name, count) for name, count in (("one", 1), ("two", 2))]

    def made(*_, **__):
        signal.raise_signal(signal.SIGINT)
        raise RuntimeError("git worktree failed: it took too long")
    monkeypatch.setattr(laststand.Run, "__init__", made)
    code, r, err = ran(capsys, *roots, "-b", "2M", "--only", "todo")
    assert code == r["exit"] == 130 and turns == [] and "it took too long" not in err
    assert [one["why"] for one in r["left_out"]] == ["its turn has not come: interrupted"] * 2


def test_a_mistake_of_ours_after_the_last_job_is_no_good_end(tmp_path, capsys, monkeypatch):
    roots, told = [sized(tmp_path, name, count) for name, count in (("one", 1), ("two", 2))], []
    over = laststand.Plan.over

    def ended(self, r):
        over(self, r)
        if self.root == roots[1]:
            raise KeyError("ours")
    monkeypatch.setattr(laststand.Plan, "over", ended)
    monkeypatch.setattr(laststand, "call_afterwards", lambda command, folder, record, budget: told.append(record))
    Team(monkeypatch, work=todo)
    with pytest.raises(KeyError, match="ours"):
        call(capsys, "run", *roots, "-b", "2M", "--yes", "--only", "todo", "--after-run", "a sign")
    [r] = told
    assert [one["exit"] for one in r["repositories"]] == [0, 0] and r["exit"] == 1


def test_the_clock_starts_with_the_call_if_nobody_is_asked(tested, capsys, monkeypatch, turns):
    """The smallest one is looked at last here, and it is the first in the plan."""
    roots, late, look = [tested("two", 2), tested("one", 1)], [0], laststand.scan
    monkeypatch.setattr(time, "time", lambda now=time.time: now() + late[0])

    def slow(*args, **options):
        late[0] += 60
        return look(*args, **options)
    monkeypatch.setattr(laststand, "scan", slow)
    ran(capsys, *roots, "-b", "2M", "--executor", "mock", "--deadline", "10m")
    assert [round(turn.seconds / 60) for turn in turns] == [4, 8]
    late[0] = 0
    monkeypatch.setattr(laststand, "somebody_is_here", lambda: True)
    monkeypatch.setattr(laststand, "confirm", lambda question: late.append(late.pop() + 300) or True)
    call(capsys, "run", *roots, "-b", "2M", "--executor", "mock", "--deadline", "10m", "--again")
    assert [round(turn.seconds / 60) for turn in turns[2:]] == [5, 10]


def test_the_time_is_for_all_of_them(tested, capsys, monkeypatch, turns):
    roots, limits = [tested("one", 1), tested("two", 2), tested("three", 3)], []
    trial = laststand.Bench.run
    monkeypatch.setattr(laststand.Bench, "run", lambda self, *args, **options: limits.append(
        self.limit()) or trial(self, *args, **options))
    Team(monkeypatch, work=todo)
    code, _, _ = ran(capsys, *roots, "-b", "2M", "--only", "todo", "--test", WITH, "--deadline", "10m")
    assert code == 0 and limits[0] == pytest.approx(600, abs=20)  # the first tests may take all of it
    assert [round(turn.seconds / 60) for turn in turns] == [3, 5, 10]


def test_once_the_time_is_over_nothing_else_begins(tmp_path, capsys, monkeypatch, turns):
    roots, work = [sized(tmp_path, name, count) for name, count in (("one", 1), ("two", 2))], laststand.Run.work

    def slow(self):
        work(self)
        monkeypatch.setattr(time, "time", lambda now=time.time: now() + 600)
    monkeypatch.setattr(laststand.Run, "work", slow)
    code, r, _ = ran(capsys, *roots, "-b", "2M", "--executor", "mock", "--deadline", "10m")
    assert code == 1 and [turn.name for turn in turns] == ["one"]
    assert r["repositories"][1]["stop"] == "its turn has not come: the deadline has come" and not r["left_out"]


def test_jobs_that_one_repository_defines_run_only_there(tmp_path, capsys, monkeypatch):
    """The second one has the tables of its own again when its turn comes. So has the first one."""
    monkeypatch.setattr(laststand, "is_terminal", lambda stream: True)
    monkeypatch.setattr(laststand, "agree", lambda text: True)
    job = '[job.{0}]\nitems = ["a", "b"]\nprompt = "Look at {{1}}."\nvalue = 50\n'
    roots = [sized(tmp_path, name, count, **{"laststand.toml": job.format(name)})
             for name, count in (("one", 1), ("two", 2), ("three", 3))]
    assert call(capsys, "scan", *roots)[0] == 0  # that is where somebody agrees
    code, r, _ = ran(capsys, *roots, "-b", "2M", "--executor", "mock")
    kinds = [{job["kind"] for job in one["jobs"]} & {"one", "two", "three"} for one in r["repositories"]]
    assert code == 0 and kinds == [{"one"}, {"two"}, {"three"}]


def test_no_other_run_can_use_any_of_them_until_all_is_over(tmp_path, capsys, monkeypatch, turns):
    one, two, three = (sized(tmp_path, name, count) for name, count in (("one", 1), ("two", 2), ("three", 3)))
    work = laststand.Run.work

    def other_run(self):
        for root in one, two:
            with pytest.raises(RuntimeError, match="another laststand run"), laststand.run_lock(root):
                pass
        work(self)
    monkeypatch.setattr(laststand.Run, "work", other_run)
    with laststand.run_lock(three):
        code, r, _ = ran(capsys, one, two, three, "-b", "2M", "--executor", "mock")
    assert code == 0 and [turn.name for turn in turns] == ["one", "two"]  # it was out before anybody agreed
    assert [out["repo"] for out in r["left_out"]] == [str(three)] and "another laststand run" in r["left_out"][0]["why"]
    with laststand.run_lock(one), laststand.run_lock(two):
        pass


def test_one_whose_tests_nobody_has_agreed_to_is_left_out(tmp_path, capsys, monkeypatch, turns):
    one, two = sized(tmp_path, "one", 1), sized(tmp_path, "two", 2)
    monkeypatch.setattr(laststand, "find_tests", lambda s: ("make check", "the Makefile", "check:") if s.root == str(
        one) else ("", "", ""))
    Team(monkeypatch, work=todo)
    code, r, _ = ran(capsys, one, two, "-b", "2M", "--only", "todo")
    assert code == 0 and [turn.name for turn in turns] == ["two"]
    why = r["left_out"][0]["why"]  # options would be for the other one as well
    assert "nobody has agreed to run `make check`" in why and "--test" not in why and "--no-test" not in why
    assert ('\nWrite test = "make check" into its laststand.toml, below [settings], and agree to that once, in a '
            "terminal, or go without: then write test = false, ") in why
    write(one, "laststand.toml", '[settings]\ntest = "make check"\n')
    monkeypatch.setattr(laststand, "is_terminal", lambda stream: True)
    monkeypatch.setattr(laststand, "agree", lambda text: "make check" in text)
    assert call(capsys, "scan", one, two)[0] == 0
    monkeypatch.setattr(laststand, "is_terminal", lambda stream: False)
    _, plan, _ = planned(capsys, one, two, "-b", "2M", "--only", "todo", "--again")
    assert [found["test"] for found in plan["repositories"]] == ["make check", ""] and plan["left_out"] == []


def test_what_starts_afterwards_can_use_all_of_them(tmp_path, capsys, monkeypatch):
    """It may be the next run."""
    roots, free = [sized(tmp_path, name, count) for name, count in (("one", 1), ("two", 2))], []

    def started(command, folder, record, budget):
        for root in roots:
            with laststand.run_lock(root):
                free.append(root)
    monkeypatch.setattr(laststand, "call_afterwards", started)
    code, _, _ = call(capsys, "run", *roots, "-b", "2M", "--yes", "--executor", "mock", "--after-run", "the next run")
    assert code == 0 and free == roots


def test_what_starts_afterwards_starts_once(tmp_path, capsys, monkeypatch):
    roots = [sized(tmp_path, name, count) for name, count in (("one", 1), ("two", 2))]
    script, seen = tmp_path / "after.py", tmp_path / "seen.jsonl"
    script.write_text("import json, os\nseen = {k: v for k, v in os.environ.items() if k.startswith('LASTSTAND_')}\n"
                      f"with open({str(seen)!r}, 'a') as fh:\n    print(json.dumps([seen, os.getcwd()]), file=fh)\n")
    Team(monkeypatch, work=lambda folder, *args: "two" in str(folder) and todo(folder, *args) or None)
    monkeypatch.chdir(tmp_path)
    call(capsys, "run", *roots, "-b", "2M", "--yes", "--only", "todo", "--after-run", f'"{sys.executable}" "{script}"')
    [[env, folder]] = [json.loads(line) for line in seen.read_text().splitlines()]
    states, stamps = [laststand.state_dir(root) for root in roots], [records(root)[0]["stamp"] for root in roots]
    assert env["LASTSTAND_REPORT"].split("\n") == [
        str(state / f"report-{stamp}.md") for state, stamp in zip(states, stamps, strict=True)]
    assert env["LASTSTAND_RECORD"].split("\n") == [
        str(state / f"run-{stamp}.json") for state, stamp in zip(states, stamps, strict=True)]
    assert env["LASTSTAND_BRANCH"].split("\n") == ["", *branches(roots[1])] and env["LASTSTAND_EXIT"] == "0"
    assert env["LASTSTAND_SUMMARY"] == ("0 verified, 3 unverified, 0 parked, 2 without a change in 2 repositories, "
                                        "100.0k tokens of 2.0M tokens spent")
    assert laststand.Path(folder).samefile(tmp_path)


# ----------------------------------------------------------------- the pages

PAGES = laststand.Path(laststand.__file__).with_name("docs")


def test_every_name_in_a_document_about_several_is_explained(tmp_path, capsys):
    """And no other one is."""
    one, two, old = sized(tmp_path, "one", 1), sized(tmp_path, "two", 2), tmp_path / "old"
    old.mkdir()
    page = (PAGES / "scripts.md").read_text(encoding="utf-8").split("\n### Several repositories\n")[1].split("\n#")[0]
    table, added = page.split("\n\n`plan` adds ")
    for_plan, for_run = added.split(". There, they are ")[0].split("`run` adds")
    every = {"version", "repositories", "left_out"}
    assert set(re.findall(r"^\| `(\w+)` \|", table, re.M)) == every
    names = {"scan": set(), "plan": set(re.findall(r"`(\w+)`", for_plan)), "run": set(re.findall(r"`(\w+)`", for_run))}
    for cmd, args in ("scan", []), ("plan", ["-b", "2M"]), ("run", ["-b", "2M", "--executor", "mock", "-y"]):
        code, out, _ = call(capsys, cmd, one, two, old, *args, "--json")
        found = json.loads(out)
        assert code == 0 and set(found) == every | names[cmd] and set(found["left_out"][0]) == {"repo", "why"}
        alone = json.loads(call(capsys, cmd, one, *args, "--json", *(["--again"] if cmd == "run" else []))[1])
        assert len(found["repositories"]) == 2 and all(set(part) == set(alone) for part in found["repositories"])


def test_the_numbers_on_the_page_add_up():
    """Those in the example: a reader may want to check the rule with them."""
    page = (PAGES / "how-it-works.md").read_text(encoding="utf-8").split("\n## Several repositories\n")[1]
    [[needs, in_all], *each] = [(float(needs), float(may)) for needs, may in re.findall(
        r"^plan: .* for ([\d.]+)k tokens of the ([\d.]+)k tokens", page, re.M)]
    assert len(each) == 3 and sum(needs for needs, _ in each) == pytest.approx(needs, abs=0.2)
    left = in_all
    for still, (needs, may) in zip((3, 2, 1), each, strict=True):
        assert needs <= may == pytest.approx(left / still, abs=0.1)
        left -= needs
