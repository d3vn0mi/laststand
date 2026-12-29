"""Several repositories in one call: what they share, and what each has for itself."""
import json

import laststand
import pytest
from laststand import build_tasks, scan

from conftest import sh, write

NO_GIT = "it is not a git repository with at least one commit"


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
    code = laststand.main([str(arg) for arg in args])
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
