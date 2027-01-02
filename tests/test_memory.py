"""What a run knows about those before it: nothing is bought twice, and kinds of jobs that go well here count more."""
import json
import math
import re
import shutil
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest

import laststand
from conftest import QUIET, only_checkout, picture, records, sh, write
from laststand import WINDOWS, Past, Result, Task, Trial, best_plan, build_tasks, execute, parse_budget, price, scan
from test_parallel import Team

LONG = "".join(f"def f{n}(x):\n    return x + {n}\n\n\n" for n in range(50))  # 200 lines
MISSING = object()


@pytest.fixture
def shop(tmp_path):
    """Three long files, each without tests and with something to do."""
    root = tmp_path / "shop"
    for name in "abc":
        write(root, f"src/{name}.py", LONG + "# TODO: round\n" * 3)
    write(root, "README.md", "# Shop\n" + "All about it.\n" * 60)
    write(root, "requirements.txt", "".join(f"package{n}==1.0\n" for n in range(20)))
    sh(root, "init", "-q", "-b", "main")
    sh(root, "add", "-A")
    sh(root, "commit", "-q", "-m", "init")
    return root


def offered(root, **options):
    """The jobs that a run would choose from: their ids, and the reasons why others are not offered."""
    s = scan(root)
    past = Past(s)
    tasks = build_tasks(s, past=past, **options)
    return {t.id: t for t in tasks}, {tid: why for tid, (_, why) in past.skipped.items()}


def run(root, calib, tasks, **options):
    s = scan(root)
    return execute(s, tasks, parse_budget("20M"), calib, "", ["opus"], **{**QUIET, **options})


def works(folder, prompt, live):
    """Every editing job changes one line of the file it is about."""
    for name in "abc":
        if f"src/{name}.py" in prompt:
            file = folder / f"src/{name}.py"
            file.write_text(file.read_text().replace("return x + 1\n", f"return x + 1  # {len(prompt)}\n"))
            return


def do(root, calib, monkeypatch, *kinds, work=works, **options):
    """A run with all jobs of these kinds."""
    Team(monkeypatch, work=work)
    tasks = [t for t in offered(root)[0].values() if t.kind in kinds]
    assert tasks
    return run(root, calib, tasks, **options)


def commit(root, message="more"):
    sh(root, "add", "-A")
    sh(root, "commit", "-q", "-m", message)


def change(root, name, lines):
    """The user changes so many lines of a file."""
    file = root / name
    text = file.read_text().splitlines(keepends=True)
    file.write_text("".join([f"# {time.time_ns()} {n}\n" for n in range(lines)] + text[lines:]))
    commit(root)


# ------------------------------------------------------------ what is not offered again

def test_a_second_run_buys_nothing_that_waits_for_review(shop, calib, monkeypatch):
    r = do(shop, calib, monkeypatch, "bughunt", "docs", "security")
    done = {j["id"]: j["verdict"] for j in r["jobs"]}
    jobs, why = offered(shop)
    assert set(done.values()) == {"unverified", "unchanged", "report"}  # nothing was to be done about the README
    assert not set(done) & set(jobs) and set(done) <= set(why)
    assert {why[tid] for tid, verdict in done.items() if verdict == "unverified"} == {
        f"waits for your review on {r['branch']}"}


@pytest.mark.parametrize("how", ["fast-forward", "merge", "squash", "cherry-pick", "rebase", "throw away"])
def test_what_was_done_is_offered_again_once_a_tenth_of_it_has_changed(shop, calib, monkeypatch, how):
    r = do(shop, calib, monkeypatch, "bughunt")
    ids = [j["id"] for j in r["jobs"]]
    if how != "fast-forward":
        write(shop, "notes.md", "meanwhile\n")
        commit(shop, "meanwhile")
    if how in ("fast-forward", "merge"):
        sh(shop, "merge", "-q", "--no-edit", r["branch"])
    elif how == "squash":
        sh(shop, "merge", "-q", "--squash", r["branch"])
        sh(shop, "commit", "-q", "-m", "all of it")
    elif how == "cherry-pick":
        sh(shop, "cherry-pick", f"main..{r['branch']}")
    elif how == "rebase":
        sh(shop, "rebase", "-q", "main", r["branch"])
        sh(shop, "switch", "-q", "main")
        sh(shop, "merge", "-q", "--ff-only", r["branch"])
    sh(shop, "branch", "-D", r["branch"])
    jobs, why = offered(shop)
    assert not set(ids) & set(jobs)
    assert all(why[tid].startswith("done on 20") and "little has changed" in why[tid] for tid in ids)
    change(shop, "src/a.py", 19)
    assert not set(ids) & set(offered(shop)[0])
    change(shop, "src/a.py", 21)
    [again] = set(ids) & set(offered(shop)[0])
    assert offered(shop)[0][again].file == "src/a.py"


def test_more_than_the_last_run_is_remembered_but_not_all(shop, calib, monkeypatch):
    for kind in ("security", "docs", "deps"):
        do(shop, calib, monkeypatch, kind)
    assert not {"security", "docs", "deps"} & {t.kind for t in offered(shop)[0].values()}
    monkeypatch.setattr(laststand, "RUNS", 2)
    assert {"security", "docs", "deps"} & {t.kind for t in offered(shop)[0].values()} == {"security"}


def test_what_is_remembered_is_not_pushed_out_by_runs_that_say_nothing_about_it(shop, calib, monkeypatch):
    write(shop, "web/src/a.py", LONG)
    commit(shop)
    monkeypatch.setattr(laststand, "RUNS", 2)
    do(shop, calib, monkeypatch, "security")
    for _ in range(2):
        too_late = run(shop, calib, build_tasks(scan(shop)), deadline=time.time() - 1)
        assert too_late["jobs"] == []
        in_vain = do(shop, calib, monkeypatch, "bughunt", work=lambda *_: Result(False, 0, 0.0, error="no connection"))
        assert {j["verdict"] for j in in_vain["jobs"]} == {"failed"}
        do(shop / "web", calib, monkeypatch, "bughunt", work=lambda *_: None)
        change(shop, "web/src/a.py", 25)
    assert len(records(shop)) == 7 and "security" not in [t.kind for t in offered(shop)[0].values()]


def test_a_run_counts_if_a_job_has_failed_right_after_its_work_has_landed(shop, calib, monkeypatch):
    """Its branch waits for the user, so nothing else may change these files."""
    r = do(shop, calib, monkeypatch, "todo")
    for j in r["jobs"]:
        j.update(verdict="failed", status="interrupted")
    (laststand.state_dir(shop) / f"run-{r['stamp']}.json").write_text(json.dumps(r), "utf-8")
    jobs, why = offered(shop)
    assert not [t.title for t in jobs.values() if t.write and t.file in {"src/a.py", "src/b.py", "src/c.py"}]
    assert f"{r['branch']} has changed the same file, and waits for your review" in why.values()


def test_all_that_waits_is_listed_even_if_there_is_enough_else_to_do(shop, calib, monkeypatch):
    waiting = {j["id"] for j in do(shop, calib, monkeypatch, "todo")["jobs"]}
    for n in range(6):
        write(shop, f"src/more{n}.py", LONG + "# TODO: x\n" * 9)
    commit(shop)
    jobs, why = offered(shop)
    assert len([t for t in jobs.values() if t.kind == "todo"]) == 5 and waiting <= set(why)


@pytest.mark.parametrize("test", [False, True])
def test_what_the_tests_have_let_pass_waits_for_the_user_as_well(shop, calib, monkeypatch, test):
    r = judged(shop, calib, monkeypatch, Trial()) if test else do(shop, calib, monkeypatch, "todo")
    assert {j["verdict"] for j in r["jobs"]} == {"verified" if test else "unverified"}
    change(shop, "src/a.py", 100)
    _, why = offered(shop)
    assert {why[j["id"]] for j in r["jobs"]} == {f"waits for your review on {r['branch']}"}


def test_lines_that_are_new_count_even_if_none_is_gone(shop, calib, monkeypatch):
    do(shop, calib, monkeypatch, "bughunt", work=lambda *_: None)
    write(shop, "src/a.py", (shop / "src/a.py").read_text() + "# new\n" * 30)
    commit(shop)
    assert [t.file for t in offered(shop)[0].values() if t.kind == "bughunt"] == ["src/a.py"]


def test_an_audit_looks_at_the_tests_as_well(shop, calib, monkeypatch):
    write(shop, "tests/test_a.py", LONG)
    commit(shop)
    do(shop, calib, monkeypatch, "security")
    assert "security" not in [t.kind for t in offered(shop)[0].values()]
    change(shop, "tests/test_a.py", 100)
    assert "security" in [t.kind for t in offered(shop)[0].values()]


@pytest.mark.parametrize("lines, back", [(0, False), (10, False), (30, True)])
def test_what_the_user_changes_in_a_file_that_the_run_has_rewritten(shop, calib, monkeypatch, lines, back):
    """Only that counts, and not what the run has made of it."""
    def rewrite(folder, prompt, live):
        write(folder, "src/a.py", LONG.replace("return", "yield"))
    [t] = [t for t in offered(shop)[0].values() if t.kind == "bughunt" and t.file == "src/a.py"]
    Team(monkeypatch, work=rewrite)
    r = run(shop, calib, [t])
    sh(shop, "merge", "-q", r["branch"])
    if lines:
        change(shop, "src/a.py", lines)
    assert (t.id in offered(shop)[0]) == back


def test_if_git_cannot_tell_what_has_changed_the_job_is_offered(shop, calib, monkeypatch):
    def forget():
        sh(shop, "reflog", "expire", "--expire=now", "--all")
        sh(shop, "gc", "-q", "--prune=now")
    [job] = do(shop, calib, monkeypatch, "security")["jobs"]
    assert job["id"] not in offered(shop)[0]
    sh(shop, "commit", "-q", "--amend", "-m", "nobody can compare this with what was there before")
    forget()
    assert job["id"] in offered(shop)[0]

    def rewrite(folder, prompt, live):
        write(folder, "src/a.py", LONG.replace("return", "yield"))
    r = do(shop, calib, monkeypatch, "bughunt", work=rewrite)
    [mine] = [j["id"] for j in r["jobs"] if j["files"]]
    sh(shop, "merge", "-q", "--squash", r["branch"])
    sh(shop, "commit", "-q", "-m", "all of it")
    sh(shop, "branch", "-D", r["branch"])
    change(shop, "src/a.py", 1)  # after the run has changed all the others
    assert mine not in offered(shop)[0]
    forget()
    assert mine in offered(shop)[0]


def test_lines_that_are_gone_count_as_well(shop, calib, monkeypatch):
    r = do(shop, calib, monkeypatch, "bughunt")
    sh(shop, "merge", "-q", r["branch"])
    text = (shop / "src/a.py").read_text().splitlines(keepends=True)
    write(shop, "src/a.py", "".join(text[30:]))
    commit(shop)
    assert [t.file for t in offered(shop)[0].values() if t.kind == "bughunt"] == ["src/a.py"]


def test_of_a_file_that_git_takes_for_a_picture_any_change_counts(shop, calib, monkeypatch):
    write(shop, ".gitattributes", "src/a.py -diff\n")
    commit(shop)
    do(shop, calib, monkeypatch, "bughunt", work=lambda *_: None)
    change(shop, "src/a.py", 1)
    change(shop, "src/b.py", 1)
    assert [t.file for t in offered(shop)[0].values() if t.kind == "bughunt"] == ["src/a.py"]


def test_a_job_of_the_user_is_never_left_out(shop, calib, monkeypatch):
    Team(monkeypatch, work=lambda folder, *_: write(folder, "src/new.py", "x = 1\n"))
    s = scan(shop)
    tasks = [t for t in build_tasks(s, ["explain it"], ["do it"], past=Past(s)) if t.kind == "custom"]
    run(shop, calib, tasks)
    s = scan(shop)
    again = build_tasks(s, ["explain it"], ["do it"], past=Past(s))
    assert [t.title for t in again if t.kind == "custom"] == ["explain it", "do it"]


@pytest.mark.parametrize("end", ["failed", "parked"])
def test_what_has_not_worked_is_offered_again(shop, calib, monkeypatch, end):
    def job(folder, prompt, live):
        works(folder, prompt, live)
        if end == "failed":
            return Result(False, 1000, 0.01, error="broken")
    if end == "parked":
        monkeypatch.setattr(laststand.Worktree, "commit", lambda *_: (_ for _ in ()).throw(laststand.Misfit("no")))
    r = do(shop, calib, monkeypatch, "todo", work=job)
    assert {j["verdict"] for j in r["jobs"]} == {end}
    assert {j["id"] for j in r["jobs"]} <= set(offered(shop)[0])


def test_the_places_of_what_is_done_go_to_other_files(shop, calib, monkeypatch):
    """Otherwise the five hottest files would keep all others out for ever."""
    for n in range(12):
        write(shop, f"src/more{n:02}.py", LONG + "# TODO: x\n")
    commit(shop)
    first = {tid for tid, t in offered(shop)[0].items() if t.kind == "todo"}
    r = do(shop, calib, monkeypatch, "todo", work=lambda *_: None)
    second = {tid for tid, t in offered(shop)[0].items() if t.kind == "todo"}
    assert len(first) == len(second) == 5 and not first & second and {j["id"] for j in r["jobs"]} == first


def test_nobody_else_edits_a_file_that_waits_for_review(shop, calib, monkeypatch):
    """There would be two branches with changes to it, and a conflict. Reading it is fine."""
    r = do(shop, calib, monkeypatch, "todo")
    assert len(r["jobs"]) == 3
    jobs, why = offered(shop)
    assert not [t for t in jobs.values() if t.file.startswith("src/")] and "security" in [t.kind for t in jobs.values()]
    assert f"{r['branch']} has changed the same file, and waits for your review" in why.values()
    sh(shop, "branch", "-D", r["branch"])
    assert {t.kind for t in offered(shop)[0].values() if t.file == "src/a.py"} == {"tests", "bughunt"}


@pytest.mark.parametrize("files, kinds", [(["README.md"], {"ci", "security"}),
                                          ([".github/workflows/ci.yml"], {"docs", "security"}),
                                          (["audit", "ci", "readme"], {"docs", "ci", "security"})])
def test_the_readme_and_the_workflow_wait_like_any_other_file(shop, calib, monkeypatch, files, kinds):
    def job(folder, prompt, live):
        for name in files:
            write(folder, name, "from a job of the user's\n")
    Team(monkeypatch, work=job)
    run(shop, calib, [t for t in build_tasks(scan(shop), custom_write=["do it"]) if t.kind == "custom"])
    assert {t.kind for t in offered(shop)[0].values()} & {"docs", "ci", "security"} == kinds


def test_a_readme_can_have_another_name(shop, calib, monkeypatch):
    sh(shop, "mv", "README.md", "README.rst")
    commit(shop)
    Team(monkeypatch, work=lambda folder, *_: write(folder, "README.rst", "from a job of the user's\n"))
    run(shop, calib, [t for t in build_tasks(scan(shop), custom_write=["do it"]) if t.kind == "custom"])
    assert "docs" not in {t.kind for t in offered(shop)[0].values()}


def review(root):
    [job] = [t for t in offered(root)[0].values() if t.kind == "review"] or [None]
    return job


def test_only_new_commits_are_reviewed(shop, calib, monkeypatch):
    assert review(shop).title == "Review last 10 commits"
    do(shop, calib, monkeypatch, "review")
    assert review(shop) is None and "little has changed" in str(offered(shop)[1])
    for n in (1, 2):
        write(shop, f"note{n}.txt", "new\n")
        commit(shop, f"note {n}")
        assert review(shop).title == f"Review {n} new commit{'s' * (n > 1)}"
    prompt = review(shop).prompt
    assert "note1.txt" in prompt and "note2.txt" in prompt and "requirements.txt" not in prompt
    for n in range(3, 13):
        write(shop, f"note{n}.txt", "new\n")
        commit(shop, f"note {n}")
    assert review(shop).title == "Review 10 new commits"


def test_new_commits_are_those_that_have_arrived_since_however_old_they_are(shop, calib, monkeypatch):
    sh(shop, "switch", "-q", "-c", "feature")
    write(shop, "feature.txt", "new code\n")
    with monkeypatch.context() as long_ago:
        long_ago.setenv("GIT_COMMITTER_DATE", "2020-01-01T00:00:00Z")
        commit(shop, "feature")
    sh(shop, "switch", "-q", "main")
    for n in range(3):
        write(shop, f"main{n}.txt", "reviewed\n")
        commit(shop)
    do(shop, calib, monkeypatch, "review")
    sh(shop, "merge", "-q", "--no-edit", "feature")
    assert "feature.txt" in review(shop).prompt and "main1.txt" not in review(shop).prompt
    do(shop, calib, monkeypatch, "review")
    assert review(shop) is None


def test_what_a_run_has_made_and_reviewed_itself_is_not_new(shop, calib, monkeypatch):
    r = do(shop, calib, monkeypatch, "todo", "review")
    write(shop, "mine.txt", "new\n")
    commit(shop)
    sh(shop, "merge", "-q", "--no-edit", r["branch"])
    sh(shop, "branch", "-D", r["branch"])
    assert "mine.txt" in review(shop).prompt and "laststand: Resolve" not in review(shop).prompt


def test_new_commits_are_known_even_if_git_has_forgotten_those_of_the_run(shop, calib, monkeypatch):
    r = do(shop, calib, monkeypatch, "todo", "review")
    sh(shop, "branch", "-D", r["branch"])
    sh(shop, "reflog", "expire", "--expire=now", "--all")
    sh(shop, "gc", "-q", "--prune=now")
    write(shop, "mine.txt", "new\n")
    commit(shop)
    assert review(shop).title == "Review 1 new commit"


def test_if_the_history_was_rewritten_the_last_commits_are_reviewed(shop, calib, monkeypatch):
    do(shop, calib, monkeypatch, "review")
    sh(shop, "commit", "-q", "--amend", "-m", "nobody can compare this with what was there before")
    sh(shop, "reflog", "expire", "--expire=now", "--all")
    sh(shop, "gc", "-q", "--prune=now")
    assert "nobody can compare" in review(shop).prompt


def test_uncommitted_changes_are_reviewed_once(shop, calib, monkeypatch):
    def reviews():
        return [t.id for t in offered(shop)[0].values() if t.kind == "review"]
    write(shop, "src/a.py", "x = 1\n")
    first = reviews()
    do(shop, calib, monkeypatch, "review")
    assert len(first) == 1 and reviews() == []
    write(shop, "src/a.py", "x = 2\n")
    assert len(reviews()) == 1 and reviews() != first


def test_jobs_about_all_of_the_code_come_back_once_a_tenth_of_it_has_changed(shop, calib, monkeypatch):
    kinds = ("security", "deps")
    do(shop, calib, monkeypatch, *kinds)

    def back():
        return {t.kind for t in offered(shop)[0].values()} & set(kinds)
    assert back() == set()
    change(shop, "src/a.py", 59)
    assert back() == set()  # of 609 lines
    change(shop, "src/a.py", 63)
    assert back() == {"security"}
    change(shop, "requirements.txt", 3)
    assert back() == {"security", "deps"}


def test_what_a_run_has_changed_itself_does_not_count_even_if_git_has_forgotten_it(shop, calib, monkeypatch):
    """After a squash and two weeks, the commits of the run are gone."""
    def rewrite(folder, prompt, live):
        for name in "abc":
            if f"src/{name}.py" in prompt:
                write(folder, f"src/{name}.py", LONG.replace("return", "yield"))
    r = do(shop, calib, monkeypatch, "bughunt", work=rewrite)
    assert [j["verdict"] for j in r["jobs"]] == ["unverified"] * 3
    sh(shop, "merge", "-q", "--squash", r["branch"])
    sh(shop, "commit", "-q", "-m", "all of it")
    sh(shop, "branch", "-D", r["branch"])
    sh(shop, "reflog", "expire", "--expire=now", "--all")
    sh(shop, "gc", "-q", "--prune=now")
    assert not {j["id"] for j in r["jobs"]} & set(offered(shop)[0])


# ------------------------------------------------------------ which runs count

def test_a_run_that_only_pretended_does_not_count(shop, calib, monkeypatch):
    s = scan(shop)
    r = execute(s, build_tasks(s), parse_budget("20M"), calib, "", ["opus"], executor="mock", **QUIET)
    assert {j["id"] for j in r["jobs"]} >= set(offered(shop)[0]) and not offered(shop)[1]
    [done] = do(shop, calib, monkeypatch, "security")["jobs"]
    execute(s, build_tasks(s), parse_budget("20M"), calib, "", ["opus"], executor="mock", **QUIET)
    monkeypatch.setattr(laststand, "RUNS", 1)
    assert [*offered(shop)[1]] == [done["id"]]


@pytest.mark.parametrize("text", [
    "", "{", "[]", "null", "{}", dict(began="soon"), dict(began=None), dict(jobs=3), dict(jobs=None), dict(jobs=[3]),
    dict(jobs=[{}]), dict(left=None), dict(base=5), dict(base="--output=x"), dict(tip="HEAD"), dict(branch=7),
    dict(branch=MISSING), dict(folder=MISSING), dict(mock=MISSING), dict(began=math.inf), dict(began=10**18),
    dict(branch="laststand/\ud800"), dict(branch="x\ny"), "[" * 100_000,
])
def test_a_record_that_is_not_whole_does_not_matter(shop, calib, monkeypatch, text):
    """It is left out, and the others count."""
    r = do(shop, calib, monkeypatch, "security", "todo")
    folder = laststand.state_dir(shop)
    if isinstance(text, dict):
        text = {**json.loads((folder / f"run-{r['stamp']}.json").read_text("utf-8")), **text}
        text = json.dumps({name: value for name, value in text.items() if value is not MISSING})
    write(folder, "run-20990101-000000.json", text)
    jobs, why = offered(shop)
    assert {j["id"] for j in r["jobs"]} <= set(why) and not {"security", "todo"} & {t.kind for t in jobs.values()}
    assert not (shop / "x").exists()


def test_a_run_whose_commits_or_branch_have_no_proper_name_is_not_believed(shop, calib, monkeypatch):
    """git would take the first one for an option."""
    r = do(shop, calib, monkeypatch, "security")
    [file] = laststand.state_dir(shop).glob("run-*.json")
    for name, value in (("base", "--output=x"), ("tip", "HEAD"), ("branch", "main"), ("branch", "laststand/1 --all")):
        write(file.parent, file.name, json.dumps({**r, name: value}))
        assert r["jobs"][0]["id"] in offered(shop)[0] and not (shop / "x").exists()


def test_records_of_older_versions_are_left_alone(shop, calib, monkeypatch):
    """They do not say from which commit a run has started, nor whether it only pretended."""
    r = do(shop, calib, monkeypatch, "security")
    [file] = laststand.state_dir(shop).glob("run-*.json")
    old = json.loads(file.read_text())
    for name in ("base", "tip", "left", "began", "folder", "mock"):
        del old[name]
    file.write_text(json.dumps(old))
    assert r["jobs"][0]["id"] in offered(shop)[0]


def test_a_run_in_another_folder_of_the_repository_does_not_count(shop, calib, monkeypatch):
    write(shop, "web/src/a.py", LONG + "# TODO: x\n")
    commit(shop)
    do(shop / "web", calib, monkeypatch, "todo")
    assert "src/a.py" in [t.file for t in offered(shop)[0].values() if t.kind == "todo"]
    assert "src/a.py" not in [t.file for t in offered(shop / "web")[0].values()]


def test_a_file_that_waits_for_review_is_not_edited_from_another_folder_either(shop, calib, monkeypatch):
    write(shop, "web/src/a.py", LONG + "# TODO: x\n")
    commit(shop)
    do(shop / "web", calib, monkeypatch, "todo")
    files = {t.file for t in offered(shop)[0].values() if t.write}
    assert "src/a.py" in files and "web/src/a.py" not in files


def test_in_a_subfolder_a_tenth_is_a_tenth_as_well(shop, calib, monkeypatch):
    write(shop, "web/src/a.py", LONG + "# TODO: x\n")
    commit(shop)
    r = do(shop / "web", calib, monkeypatch, "todo", "security")
    ids = {j["id"] for j in r["jobs"]}
    sh(shop, "merge", "-q", r["branch"])
    change(shop, "src/a.py", 200)  # another one with the same name
    assert len(ids) == 2 and not ids & set(offered(shop / "web")[0])
    change(shop, "web/src/a.py", 30)
    write(shop, "web/src/a.py", (shop / "web/src/a.py").read_text() + "# TODO: y\n")
    commit(shop)
    assert ids <= set(offered(shop / "web")[0])


def test_the_newest_run_decides(shop, calib, monkeypatch):
    first = do(shop, calib, monkeypatch, "security")
    change(shop, "src/a.py", 150)
    second = do(shop, calib, monkeypatch, "security")
    assert first["jobs"][0]["id"] == second["jobs"][0]["id"] and "security" not in [
        t.kind for t in offered(shop)[0].values()]


def test_outside_git_there_is_no_memory(plain, calib, monkeypatch):
    s = scan(plain)
    Team(monkeypatch)
    r = execute(s, [t for t in build_tasks(s) if not t.write], parse_budget("2M"), calib, "", ["opus"], **QUIET)
    assert r["jobs"] and {j["id"] for j in r["jobs"]} <= set(offered(plain)[0])


def test_the_memory_does_not_compare_more_than_it_has_to(shop, calib, monkeypatch):
    """In a large repository, each comparison takes a while."""
    write(shop, "dump.json", "[]\n" * 200_000)  # no job looks at that
    commit(shop)
    kinds, asked, real = ("todo", "bughunt", "security", "deps"), [], laststand._git
    for kind in kinds:
        do(shop, calib, monkeypatch, kind, work=lambda *_: None)
    write(shop, "dump.json", "{}\n" * 200_000)
    change(shop, "src/a.py", 1)
    monkeypatch.setattr(laststand, "_git", lambda root, *args, **more: asked.append(args) or real(root, *args, **more))
    assert not set(kinds) & {t.kind for t in offered(shop)[0].values()}
    assert len([args for args in asked if "diff-tree" in args]) <= 1  # all four have begun at the same commit
    assert Past(scan(shop)).since(records(shop)[0]["base"])["dump.json"][0] == math.inf  # not line by line


# ------------------------------------------------------------ what a kind of job is worth here

def past_with(*fared):
    past = Past()
    for kind, model, fate in fared:
        past.note(kind, model, fate)
    return past


@pytest.mark.parametrize("fates, worth", [
    ([], 1.0), (["rejected"], 0.67), (["rejected"] * 4, 0.33), (["verified"] * 4, 1.22), (["kept", "dropped"], 0.83),
    (["unverified", "unchanged", "report", "failed", "parked", "unknown"] * 5, 1.0),
    (["rejected"] * 30 + ["verified"] * 20, 1.3),  # only the last twenty count
])
def test_kinds_of_jobs_that_go_well_here_count_for_more(fates, worth):
    past = past_with(*(("bughunt", "opus", fate) for fate in fates))
    assert past.worth("bughunt", "opus") == pytest.approx(worth, abs=0.01)
    assert past.worth("bughunt", "haiku") == past.worth("bughunt", "opus")  # better than nothing
    assert past.worth("docs", "opus") == 1.0


def test_each_model_is_judged_by_its_own_work():
    past = past_with(*[("bughunt", "haiku", "rejected")] * 4, *[("bughunt", "opus", "verified")] * 4)
    assert past.worth("bughunt", "haiku") < 0.4 and past.worth("bughunt", "opus") > 1.2
    assert past.worth("bughunt", "sonnet") == pytest.approx(0.73, abs=0.01)  # four of eight


def test_what_the_user_has_asked_for_says_nothing_about_the_next_thing_they_ask_for():
    assert past_with(*[("custom", "opus", "rejected")] * 4).worth("custom", "opus") == 1.0


def order(root, calib, past):
    tasks = [t for t in build_tasks(scan(root)) if t.kind in ("bughunt", "todo")]
    price(tasks, "", parse_budget("20M"), ["opus"], calib, past=past)
    return [t.kind for t in sorted(tasks, key=lambda t: -t.options[0].value)]


def test_a_kind_with_none_of_four_verified_ranks_lower(shop, calib, monkeypatch):
    write(shop, "src/d.py", LONG)
    write(shop, "tests/check.py", "import pathlib\nassert not list(pathlib.Path('.').glob('src/*.bad'))\n"
                                  "for file in pathlib.Path('src').glob('*.py'):\n"
                                  "    compile(file.read_text(), str(file), 'exec')\n")
    commit(shop)
    assert order(shop, calib, Past(scan(shop)))[0] == "bughunt"

    def job(folder, prompt, live):
        write(folder, f"src/{len(list(folder.glob('src/*')))}.bad", "x\n")
    Team(monkeypatch, work=job)
    s = scan(shop)
    s.test = f'"{sys.executable}" tests/check.py'
    hunts = [t for t in build_tasks(s, per_kind=7) if t.kind == "bughunt"]
    r = execute(s, hunts, parse_budget("20M"), calib, "", ["opus"], **QUIET)
    assert [j["verdict"] for j in r["jobs"]] == ["parked"] * 4
    assert order(shop, calib, Past(scan(shop)))[0] == "todo"


def test_with_a_limit_of_commits_the_kinds_that_go_well_here_come_first(shop, calib):
    tasks = [t for t in build_tasks(scan(shop)) if t.kind in ("bughunt", "todo")]
    for fate, kind in (("verified", "bughunt"), ("rejected", "todo")):
        price(tasks, "", parse_budget("20M"), ["opus"], calib, past=past_with(*[("bughunt", "opus", fate)] * 4))
        assert [t.kind for t, _ in best_plan(tasks, 20e6, {t.id: ["opus"] for t in tasks}, 3)] == [kind] * 3


def judged(root, calib, monkeypatch, trial, tasks=None, work=works, **options):
    """A run whose tests always end like this."""
    monkeypatch.setattr(laststand.Run, "set_up_tests", lambda self: setattr(self, "bench", "there is one"))
    monkeypatch.setattr(laststand.Run, "try_out", lambda self, job: trial)
    Team(monkeypatch, work=work)
    s = scan(root)
    s.test = "there are some"
    return execute(s, tasks or [t for t in build_tasks(s) if t.kind == "todo"], parse_budget("20M"), calib, "",
                   ["opus"], **{**QUIET, **options})


@pytest.mark.parametrize("trial, then", [(Trial(), "bughunt c, todo d"), (Trial("1 failed"), "todo d, bughunt c")])
def test_a_run_learns_from_its_own_jobs_too(shop, calib, monkeypatch, trial, then):
    """A third bug hunt is worth more than the TODOs, unless the first one has not passed the tests."""
    known = threading.Event()  # the second one starts while the tests look at the first one

    def job(folder, prompt, live):
        write(folder, f"{prompt[0]}.txt", "new\n")
        assert prompt[0] == "a" or known.wait(20)

    def listen(line):
        if "[1] ok" in line or "[1] parked" in line:
            known.set()
    r = judged(shop, calib, monkeypatch, trial, work=job, say=listen, tasks=[
        Task(f"{kind}-{n}", kind, f"{kind} {n}", n, size, write=True, file=f"src/{n}.py")  # all four cost the same
        for n, kind, size in (*((n, "bughunt", 1000) for n in "abc"), ("d", "todo", 4050))])
    assert ", ".join(j["title"] for j in r["jobs"]) == f"bughunt a, bughunt b, {then}"


@pytest.mark.parametrize("trial, verdict, fared", [
    (Trial(), "verified", [True] * 3), (Trial("1 failed"), "parked", [False] * 3),
    (Trial("no space left", none=True), "parked", []),
])
def test_only_work_that_does_not_pass_the_tests_counts_against_a_kind(shop, calib, monkeypatch, trial, verdict, fared):
    """And not what has become of it if they cannot run, or if the user ends them."""
    r = judged(shop, calib, monkeypatch, trial)
    assert {j["verdict"] for j in r["jobs"]} == {verdict}
    assert [good for *_, good in Past(scan(shop)).fared] == fared


def half(folder, prompt, live):
    """It is stopped once it has changed a first line."""
    works(folder, prompt, live)
    return Result(False, 5000, 0.02, error="stopped at its cost cap")


def decide(root, r, then):
    """The user takes over what a run has done, or throws it away. Or waits with that."""
    if then == "merge":
        sh(root, "merge", "-q", r["branch"])
    elif then == "squash":
        sh(root, "merge", "-q", "--squash", r["branch"])
        sh(root, "commit", "-q", "-m", "all of it")
    if then != "wait":
        sh(root, "branch", "-D", r["branch"])


@pytest.mark.parametrize("then, fared", [
    ("wait", []), ("merge", [True] * 3), ("squash", [True] * 3), ("throw away", [False] * 3),
])
def test_what_is_not_finished_is_offered_again_once_the_user_has_decided(shop, calib, monkeypatch, then, fared):
    """Only that decision says whether such jobs are worth it here. That the tests pass does not: half of a job is not
    what was paid for."""
    r = judged(shop, calib, monkeypatch, Trial(), work=half)
    ids = {j["id"] for j in r["jobs"] if j["verdict"] == "unfinished"}
    decide(shop, r, then)
    jobs, why = offered(shop)
    assert len(ids) == 3 and ids & set(jobs) == (ids if then != "wait" else set())
    assert {why.get(tid) for tid in ids} == {f"waits for your review on {r['branch']}" if then == "wait" else None}
    assert [good for *_, good in Past(scan(shop)).fared] == fared


def ends_early(folder, prompt, live):
    """It ends by itself once it has changed a first line or has written a first test, and says so."""
    if "src/a.py" in prompt:
        works(folder, prompt, live)
    else:
        write(folder, "tests/test_a.py", "def test_f0():\n    pass\n")
    return Result(True, 5000, 0.02, "UNFINISHED: all others")


def says_so(*_):
    return Result(True, 5000, 0.02, "UNFINISHED: all others")


def one_job(root, kind):
    """About src/a.py. The prompt of a `tests` job does not matter here, so ends_early() can tell them apart."""
    [task] = [t for t in offered(root)[0].values() if (t.kind, t.file) == (kind, "src/a.py")]
    return replace(task, prompt="tests") if kind == "tests" else task


@pytest.mark.parametrize("kind", ["todo", "tests"])
@pytest.mark.parametrize("doubt, verdict", [("", "unfinished"), (", but they do not look at it", "unverified")])
@pytest.mark.parametrize("then", ["wait", "merge", "squash", "throw away"])
def test_so_is_what_says_itself_that_it_is_not_finished(shop, calib, monkeypatch, then, doubt, verdict, kind):
    """Whether the tests vouch for that part or not. And a file that has some tests by then still needs the others."""
    task = one_job(shop, kind)
    r = judged(shop, calib, monkeypatch, Trial(doubt=doubt), [task], work=ends_early)
    assert [j["verdict"] for j in r["jobs"]] == [verdict]
    decide(shop, r, then)
    jobs, why = offered(shop)
    assert (task.id in jobs) == (then != "wait")
    assert why.get(task.id) == (f"waits for your review on {r['branch']}" if then == "wait" else None)


@pytest.mark.parametrize("kind", ["todo", "tests"])
@pytest.mark.parametrize("before", [True, False])
def test_what_says_so_and_has_changed_nothing_is_offered_again(shop, calib, monkeypatch, kind, before):
    """Also if the user has taken over a first part `before`."""
    task = one_job(shop, kind)
    if before:
        decide(shop, judged(shop, calib, monkeypatch, Trial(), [task], work=ends_early), "merge")
    for _ in range(2):
        r = judged(shop, calib, monkeypatch, Trial(), [one_job(shop, kind)], work=says_so)
        assert [j["verdict"] for j in r["jobs"]] == ["failed"] and task.id in offered(shop)[0]
    judged(shop, calib, monkeypatch, Trial(), [one_job(shop, kind)], work=lambda *_: None)
    assert task.id not in offered(shop)[0]  # until one of them says nothing of the kind


@pytest.mark.parametrize("ok, verdict", [(False, "unfinished"), (True, "verified")])
def test_older_records_do_not_say_whether_a_job_was_finished(shop, calib, monkeypatch, ok, verdict):
    """Those of 0.6.0 have another verdict for what was not. Before that, such work never landed."""
    def job(folder, prompt, live):
        write(folder, "tests/test_a.py", "def test_f0():\n    pass\n")
        return Result(ok, 5000, 0.02, error="stopped at its cost cap")
    [task] = [t for t in offered(shop)[0].values() if (t.kind, t.file) == ("tests", "src/a.py")]
    r = judged(shop, calib, monkeypatch, Trial(), [task], work=job)
    [file] = laststand.state_dir(shop).glob("run-*.json")
    record = json.loads(file.read_text(encoding="utf-8"))
    assert record["jobs"][0].pop("finished") is ok and record["jobs"][0]["verdict"] == verdict
    file.write_text(json.dumps(record), encoding="utf-8")
    decide(shop, r, "merge")
    assert (task.id in offered(shop)[0]) == (not ok)


def test_unfinished_tests_wait_too_although_they_are_in_a_file_of_their_own(shop, calib, monkeypatch):
    """The commit does not say which file they are about."""
    def job(folder, prompt, live):
        write(folder, "tests/test_all.py", f"# {len(list(folder.glob('tests/*')))}\n")
        return half(folder, "", live)
    tasks = [t for t in offered(shop)[0].values() if t.kind == "tests" and t.file == "src/a.py"]
    r = judged(shop, calib, monkeypatch, Trial(), tasks, work=job)
    [job] = r["jobs"]
    assert (job["verdict"], list(job["files"])) == ("unfinished", ["tests/test_all.py"])
    assert offered(shop)[1][job["id"]] == f"waits for your review on {r['branch']}"
    decide(shop, r, "throw away")
    assert job["id"] in offered(shop)[0]


@pytest.mark.parametrize("about, name, text", [
    ("src/a.py", "tests/test_a.py", "def test_f0():\n    pass\n"),
    ("src/d.rs", "src/d.rs", "fn f() {}\n" * 30 + "#[cfg(test)]\nmod tests {}\n"),
])
@pytest.mark.parametrize("then", ["wait", "merge", "squash", "throw away"])
def test_unfinished_tests_are_offered_again_although_the_file_has_some_now(shop, calib, monkeypatch, then, about, name,
                                                                           text):
    """Until such a job has ended well. After that, a file that has tests needs none, as always."""
    write(shop, "src/d.rs", "fn f() {}\n" * 30)
    commit(shop)

    def job(folder, prompt, live):
        write(folder, name, text)
        return Result(False, 5000, 0.02, error="stopped at its cost cap")
    [task] = [t for t in offered(shop)[0].values() if (t.kind, t.file) == ("tests", about)]
    r = judged(shop, calib, monkeypatch, Trial(), [task], work=job)
    decide(shop, r, then)
    jobs, why = offered(shop)
    assert (task.id in jobs) == (then != "wait") and (task.id in why) == (then == "wait")
    if then in ("merge", "squash"):
        assert [j["verdict"] for j in judged(shop, calib, monkeypatch, Trial(), [task], work=lambda *_: None)["jobs"]
                ] == ["unchanged"]
    elif then == "throw away":  # the user writes some themselves
        write(shop, name, f"{text}\n")
        commit(shop)
    assert task.id not in offered(shop)[0]


@pytest.mark.parametrize("fates, again", [
    ("merge, throw away", True), ("merge, throw away, throw away", True), ("squash, throw away", True),
    ("throw away, merge", True), ("merge, wait", False),
])
def test_tests_that_were_taken_over_half_done_are_not_enough_whatever_became_of_later_ones(shop, calib, monkeypatch,
                                                                                           fates, again):
    [task] = [t for t in offered(shop)[0].values() if (t.kind, t.file) == ("tests", "src/a.py")]

    def once(name, text):
        def job(folder, prompt, live):
            write(folder, name, text)
            return Result(False, 5000, 0.02, error="stopped at its cost cap")
        return judged(shop, calib, monkeypatch, Trial(), [task], work=job)
    for n, then in enumerate(fates.split(", ")):
        decide(shop, once(f"tests/test_more_{n}.py" if then == "throw away" else "tests/test_a.py", f"# {n}\n"), then)
    assert (task.id in offered(shop)[0]) == again


@pytest.mark.parametrize("first", ["verified", "unfinished"])
def test_what_waits_for_the_user_goes_on_waiting_if_a_later_run_has_not_finished_it(shop, calib, monkeypatch, first):
    """As after --again. There are two branches with tests for that file, and the user has only decided about one."""
    [task] = [t for t in offered(shop)[0].values() if (t.kind, t.file) == ("tests", "src/a.py")]

    def once(ok):
        def job(folder, prompt, live):
            write(folder, "tests/test_all.py", f"# {ok}\n")
            return Result(ok, 5000, 0.02, error="stopped at its cost cap")
        return judged(shop, calib, monkeypatch, Trial(), [task], work=job)
    r = once(first == "verified")
    assert [j["verdict"] for j in r["jobs"]] == [first]
    decide(shop, once(False), "throw away")
    assert offered(shop)[1][task.id] == f"waits for your review on {r['branch']}"


def test_a_job_that_was_done_before_is_offered_again_if_the_last_run_has_not_finished_it(shop, calib, monkeypatch):
    """As after --again: all three were done, and little has changed since."""
    done = {j["id"] for j in do(shop, calib, monkeypatch, "todo", work=lambda *_: None)["jobs"]}
    assert len(done) == 3 and not done & set(offered(shop)[0])
    decide(shop, judged(shop, calib, monkeypatch, Trial(), work=half), "merge")
    assert done <= set(offered(shop)[0])


def test_a_job_that_was_done_before_stays_so_if_the_last_one_was_stopped_before_it_had_changed_anything(
        shop, calib, monkeypatch):
    """That says nothing about the work of the first one. Or after a run with --again that loses its connection, all
    would come back. The run itself counts: its audit was done by then."""
    done = {j["id"] for j in do(shop, calib, monkeypatch, "todo", work=lambda *_: None)["jobs"]}
    again = [t for t in build_tasks(scan(shop)) if t.kind in ("security", "todo")]
    r = judged(shop, calib, monkeypatch, Trial(), again, work=lambda folder, prompt, live: (
        Result(False, 5000, 0.02, error="stopped") if "src/" in prompt else None))
    assert {j["id"]: j["verdict"] for j in r["jobs"] if j["kind"] == "todo"} == dict.fromkeys(done, "failed")
    assert not {"security", "todo"} & {t.kind for t in offered(shop)[0].values()}


@pytest.mark.parametrize("error", [laststand.Misfit("another job has changed a.py"), RuntimeError("git has failed")])
def test_work_that_nobody_could_judge_counts_neither_way(shop, calib, monkeypatch, error):
    monkeypatch.setattr(laststand.Worktree, "commit", lambda *_: (_ for _ in ()).throw(error))
    r = do(shop, calib, monkeypatch, "todo")
    assert {j["verdict"] for j in r["jobs"]} == {"parked"} and not Past(scan(shop)).fared


@pytest.mark.parametrize("take", ["all", "one", "none"])
def test_what_the_user_takes_over_counts_and_what_they_throw_away_counts_against_it(shop, calib, monkeypatch, take):
    r = do(shop, calib, monkeypatch, "todo")
    assert Past(scan(shop)).fared == []  # nobody has judged it yet: there are no tests, and the branch is there
    if take == "all":
        sh(shop, "merge", "-q", "--squash", r["branch"])
        sh(shop, "commit", "-q", "-m", "all of it")
    elif take == "one":
        sh(shop, "cherry-pick", next(j["commit"] for j in r["jobs"] if "src/b.py" in j["title"]))
    sh(shop, "branch", "-D", r["branch"])
    good = [good for *_, good in Past(scan(shop)).fared]
    assert sorted(good) == {"all": [True] * 3, "one": [False, False, True], "none": [False] * 3}[take]


def test_work_that_was_taken_over_on_another_branch_or_waits_on_a_server_is_not_thrown_away(shop, calib, monkeypatch):
    r = do(shop, calib, monkeypatch, "todo")
    sh(shop, "update-ref", f"refs/remotes/origin/{r['branch']}", r["branch"])  # pushed, for a pull request
    sh(shop, "update-ref", "refs/remotes/origin/pr/7", r["branch"])  # which git has fetched as well
    sh(shop, "branch", "-D", r["branch"])
    assert not Past(scan(shop)).fared and set(offered(shop)[1].values()) >= {f"waits for your review on {r['branch']}"}
    sh(shop, "switch", "-q", "-c", "release")
    sh(shop, "merge", "-q", f"origin/{r['branch']}")
    sh(shop, "switch", "-q", "main")
    assert [good for *_, good in Past(scan(shop)).fared] == [True] * 3


def test_work_that_was_squashed_on_the_server_was_taken_over(shop, calib, monkeypatch):
    """The user has fetched that, but has not merged it yet. The branch of the run is deleted there and here."""
    r = do(shop, calib, monkeypatch, "todo")
    sh(shop, "switch", "-q", "-c", "elsewhere")
    sh(shop, "merge", "-q", "--squash", r["branch"])
    sh(shop, "commit", "-q", "-m", "all of it (#1)")
    sh(shop, "update-ref", "refs/remotes/origin/main", "elsewhere")
    sh(shop, "switch", "-q", "main")
    sh(shop, "branch", "-D", "elsewhere", r["branch"])
    assert [good for *_, good in Past(scan(shop)).fared] == [True] * 3


@pytest.mark.parametrize("take", ["first", "both", "second"])
def test_two_jobs_that_have_changed_the_same_file(shop, calib, monkeypatch, take):
    def job(folder, prompt, live):
        file = folder / "src/a.py"
        top, bottom = "return x + 1\n", "return x + 49\n"
        old = top if "Resolve" in prompt or "TODO" in prompt else bottom
        file.write_text(file.read_text().replace(old, f"return {len(prompt)}\n"))
    tasks = [t for t in offered(shop)[0].values() if t.kind in ("bughunt", "todo") and t.file == "src/a.py"]
    Team(monkeypatch, work=job)
    r = run(shop, calib, tasks)
    first, second = r["jobs"]
    assert first["files"].keys() == second["files"].keys() == {"src/a.py"} and first["files"] != second["files"]
    if take == "both":
        sh(shop, "merge", "-q", "--squash", r["branch"])
        sh(shop, "commit", "-q", "-m", "both")
    else:
        sh(shop, "cherry-pick", {"first": first, "second": second}[take]["commit"])
    sh(shop, "branch", "-D", r["branch"])
    past = Past(scan(shop))
    # Alone, the second one leaves a file that no run has seen: nobody can tell what is in there.
    assert {kind: good for kind, _, good in past.fared} == {
        "both": {first["kind"]: True, second["kind"]: True}, "first": {first["kind"]: True}, "second": {}}[take]


def test_the_rest_of_a_run_does_not_count_as_a_change_of_the_users(shop, calib, monkeypatch):
    """Two jobs have each rewritten a part of the same file, and the user takes one of them."""
    def job(folder, prompt, live):
        lines = (folder / "src/a.py").read_text().splitlines()
        start = 0 if "TODO" in prompt else 130
        lines[start:start + 60] = [f"# {len(prompt)} {n}" for n in range(60)]
        write(folder, "src/a.py", "\n".join(lines) + "\n")
    tasks = [t for t in offered(shop)[0].values() if t.kind in ("bughunt", "todo") and t.file == "src/a.py"]
    Team(monkeypatch, work=job)
    r = run(shop, calib, tasks)
    sh(shop, "cherry-pick", r["jobs"][0]["commit"])
    sh(shop, "branch", "-D", r["branch"])
    assert len(r["jobs"]) == 2 and not {j["id"] for j in r["jobs"]} & set(offered(shop)[0])


@pytest.mark.parametrize("how", ["squash", "cherry-pick", "rebase"])
def test_nobody_can_tell_whether_work_was_taken_over_into_a_file_that_has_changed_as_well(shop, calib, monkeypatch,
                                                                                          how):
    r = do(shop, calib, monkeypatch, "todo")
    write(shop, "src/a.py", (shop / "src/a.py").read_text().replace("return x + 40\n", "return x + 40  # mine\n"))
    commit(shop)
    if how == "squash":
        sh(shop, "merge", "-q", "--squash", r["branch"])
        sh(shop, "commit", "-q", "-m", "all of it")
    elif how == "cherry-pick":
        sh(shop, "cherry-pick", f"{r['base']}..{r['branch']}")
    else:
        sh(shop, "rebase", "-q", "main", r["branch"])
        sh(shop, "switch", "-q", "main")
        sh(shop, "merge", "-q", "--ff-only", r["branch"])
    sh(shop, "branch", "-D", r["branch"])
    assert [good for *_, good in Past(scan(shop)).fared] == [True] * 2
    assert not {j["id"] for j in r["jobs"]} & set(offered(shop)[0])


@pytest.mark.parametrize("earlier", [False, True])
def test_the_state_from_before_the_run_does_not_count_as_taken_over(shop, calib, monkeypatch, earlier):
    """A job has put a file back to what it was a moment ago, or before an earlier run."""
    if earlier:
        do(shop, calib, monkeypatch, "deps")
    write(shop, "src/a.py", LONG)
    commit(shop, "without a TODO")
    write(shop, "src/a.py", LONG + "# TODO: round\n")
    commit(shop)
    r = do(shop, calib, monkeypatch, "todo", work=lambda folder, prompt, live: write(folder, "src/a.py", LONG)
           if "src/a.py" in prompt else None)
    assert "unverified" in [j["verdict"] for j in r["jobs"]]
    assert f"waits for your review on {r['branch']}" in offered(shop)[1].values() and not Past(scan(shop)).fared
    sh(shop, "branch", "-D", r["branch"])
    assert [good for *_, good in Past(scan(shop)).fared] == [False]


def test_a_branch_that_the_run_had_to_leave_is_its_own_as_well(shop, calib, monkeypatch):
    """The user has looked at it while the run was going on, so that it could not move on."""
    def job(folder, prompt, live):
        works(folder, prompt, live)
        if branch := sh(shop, "for-each-ref", "--format=%(refname:short)", "refs/heads/laststand"):
            sh(shop, "switch", "-q", branch)
    r = do(shop, calib, monkeypatch, "todo", work=job)
    sh(shop, "switch", "-q", "main")
    assert len(sh(shop, "for-each-ref", "refs/heads").splitlines()) == 3 and r["branch"].startswith("laststand-")
    assert not Past(scan(shop)).fared
    assert {offered(shop)[1][j["id"]] for j in r["jobs"]} == {f"waits for your review on {r['branch']}"}


def test_work_that_the_user_has_taken_over_without_a_branch(shop, calib, monkeypatch):
    r = do(shop, calib, monkeypatch, "todo")
    sh(shop, "switch", "-q", "--detach")
    sh(shop, "merge", "-q", "--squash", r["branch"])
    sh(shop, "commit", "-q", "-m", "all of it")
    sh(shop, "branch", "-D", r["branch"])
    assert [good for *_, good in Past(scan(shop)).fared] == [True] * 3


def test_work_from_a_computer_that_did_not_know_the_time_yet(shop, calib, monkeypatch):
    """Some have no clock of their own, and begin in 1970. git takes such a small number for something else."""
    r = do(shop, calib, monkeypatch, "todo")
    record = laststand.state_dir(shop) / f"run-{r['stamp']}.json"
    record.write_text(json.dumps({**r, "began": 50}), "utf-8")
    sh(shop, "merge", "-q", "--squash", r["branch"])
    monkeypatch.setenv("GIT_COMMITTER_DATE", "@100 +0000")
    sh(shop, "commit", "-q", "-m", "all of it")
    sh(shop, "branch", "-D", r["branch"])
    assert [good for *_, good in Past(scan(shop)).fared] == [True] * 3


def test_a_new_file_is_found_even_if_it_looks_like_one_that_the_user_has_deleted(shop, calib, monkeypatch):
    """git would call that a new name, and show it in another way."""
    text = (shop / "src/c.py").read_text()
    Team(monkeypatch, work=lambda folder, *_: write(folder, "src/new.py", text))
    r = run(shop, calib, [t for t in build_tasks(scan(shop)) if t.kind == "todo"][:1])
    sh(shop, "merge", "-q", "--squash", r["branch"])
    sh(shop, "rm", "-q", "src/c.py")
    sh(shop, "commit", "-q", "-m", "a new name for it")
    sh(shop, "branch", "-D", r["branch"])
    assert [good for *_, good in Past(scan(shop)).fared] == [True]


def test_if_git_does_not_answer_nobody_is_judged(shop, calib, monkeypatch):
    write(shop, "HEAD", "a file with that name\n")
    commit(shop)
    r = do(shop, calib, monkeypatch, "todo")
    sh(shop, "merge", "-q", r["branch"])
    sh(shop, "branch", "-D", r["branch"])
    assert [good for *_, good in Past(scan(shop)).fared] == [True] * 3
    write(shop, ".git/refs/remotes/origin/gone", "1" * 40 + "\n")
    past = Past(scan(shop))
    assert not past.fared and {j["id"] for j in r["jobs"]} <= set(past.done)


def test_all_runs_that_count_are_looked_at_from_their_beginning(shop, calib, monkeypatch):
    first = do(shop, calib, monkeypatch, "todo")
    sh(shop, "merge", "-q", first["branch"])
    sh(shop, "branch", "-D", first["branch"])
    second = do(shop, calib, monkeypatch, "security")
    file = laststand.state_dir(shop) / f"run-{second['stamp']}.json"
    file.write_text(json.dumps({**json.loads(file.read_text("utf-8")), "began": time.time() + 200_000}), "utf-8")
    assert [good for *_, good in Past(scan(shop)).fared] == [True] * 3


def test_if_git_has_forgotten_where_a_run_began_nobody_is_judged(shop, calib, monkeypatch):
    """What was there before the run would pass for something that has come later."""
    r = do(shop, calib, monkeypatch, "todo")
    sh(shop, "branch", "-D", r["branch"])
    file = laststand.state_dir(shop) / f"run-{r['stamp']}.json"
    for base, fared in ((r["base"], [False] * 3), ("1" * 40, [])):
        record = {**json.loads(file.read_text("utf-8")), "base": base, "began": time.time() + 200_000}
        file.write_text(json.dumps(record), "utf-8")
        assert [good for *_, good in Past(scan(shop)).fared] == fared


def test_settings_that_change_how_git_names_files_change_nothing(shop, calib, monkeypatch):
    write(shop, "web/src/a.py", LONG + "# TODO: x\n")
    commit(shop)
    sh(shop, "config", "diff.relative", "true")
    sh(shop, "config", "diff.noprefix", "true")
    r = do(shop / "web", calib, monkeypatch, "todo")
    sh(shop, "merge", "-q", r["branch"])
    assert [j["files"].keys() for j in r["jobs"]] == [{"web/src/a.py"}]
    assert [good for *_, good in Past(scan(shop / "web")).fared] == [True]
    assert not {j["id"] for j in r["jobs"]} & set(offered(shop / "web")[0])


def test_a_repository_without_tests_does_not_drift_away_from_editing(shop, calib, monkeypatch):
    """What nobody has judged counts neither for nor against it, however often it happens."""
    def job(folder, prompt, live):
        for name in "abc":
            if f"src/{name}.py" in prompt:
                write(folder, f"src/{name}{time.time_ns()}.txt", "x\n")
    for _ in range(3):
        do(shop, calib, monkeypatch, "todo", "security", work=job)
        for name in "abc":
            change(shop, f"src/{name}.py", 150)
    past = Past(scan(shop))
    assert len(records(shop)) == 3 and past.worth("security", "opus") == past.worth("todo", "opus") == 1.0


def test_estimates_are_those_of_the_model(tmp_path):
    rows = [dict(kind="tests", model=m, guess=1000, tokens=n, usd=0.01, ok=True)
            for m, n in [("haiku", 2000)] * 6 + [("opus", 500)] * 3]
    calib = laststand.Calibration(tmp_path / "history.jsonl")
    for row in rows:
        calib.record(**row)
    ratios = [calib.ratio("tests", m) for m in ("haiku", "opus", "sonnet", "")] + [calib.ratio("docs", "opus")]
    assert ratios == [2.0, 0.5, 2.0, 2.0, 2.0]
    [t] = [Task("t", "tests", "t", "p", 1000)]
    price([t], "", parse_budget("2M"), ["haiku", "opus"], calib)
    assert t.options[0].tokens == 4 * t.options[1].tokens


# ------------------------------------------------------------ the command line

def cli(capsys, *args):
    """What laststand prints, and its exit code."""
    code = laststand.main([str(arg) for arg in args])
    return code, capsys.readouterr().out


def test_a_second_run_buys_no_duplicates(shop, monkeypatch, capsys):
    Team(monkeypatch, work=works)
    assert cli(capsys, "run", shop, "-b", "20M", "-y")[0] == 0
    [first] = records(shop)
    assert {j["kind"] for j in first["jobs"]} == {"tests", "todo", "bughunt", "docs", "ci", "security", "deps",
                                                  "review", "commits"}
    code, out = cli(capsys, "run", shop, "-b", "20M", "-y")
    assert code == 1 and len(records(shop)) == 1 and out.endswith(
        "\nplan: nothing new to do here. Add jobs with --task\n")
    done, waits, _ = out.splitlines()
    again = "note: not offered again, unless you say --again: "
    assert done.startswith(f"{again}11 jobs: done on 20") and done.endswith(", and little has changed since")
    assert waits == f"{again}3 jobs: waits for your review on {first['branch']}"
    write(shop, "src/new.py", LONG)
    commit(shop, "something new")
    assert cli(capsys, "run", shop, "-b", "20M", "-y")[0] == 0
    ids = [{j["id"] for j in r["jobs"]} - {"commits-run"} for r in records(shop)]
    assert {j["title"] for j in records(shop)[1]["jobs"]} >= {"Write tests for src/new.py", "Bug hunt in src/new.py",
                                                              "Review 1 new commit"}
    assert not {t for t in ids[0] & ids[1] if not t.startswith("review")} - {
        j["id"] for j in first["jobs"] if j["kind"] in ("security", "docs", "ci")}  # a quarter of the code is new


def test_all_jobs_are_offered_again_if_the_user_says_so(shop, calib, monkeypatch, capsys):
    before = cli(capsys, "plan", shop, "-b", "20M")[1]
    do(shop, calib, monkeypatch, "bughunt", "security", "review")
    assert "Bug hunt in" not in cli(capsys, "plan", shop, "-b", "20M")[1].split("not offered")[0]
    again = cli(capsys, "plan", shop, "-b", "20M", "--again")[1]
    assert "not offered" not in again
    assert "Bug hunt in" in cli(capsys, "scan", shop, "--again")[1] and "not offered" in cli(capsys, "scan", shop)[1]
    titles = [t.title for t in build_tasks(scan(shop))]
    assert len(titles) > 10 and all((t in before) == (t in again) for t in titles)


def test_scan_shows_every_job_and_says_which_are_not_offered(shop, calib, monkeypatch, capsys):
    before = cli(capsys, "scan", shop)[1]
    assert "not offered" not in before
    r = do(shop, calib, monkeypatch, "bughunt", "security")
    offers, rest = cli(capsys, "scan", shop)[1].split("\nThese are not offered again, unless you say --again:\n")
    for j in r["jobs"]:
        assert j["id"] not in offers and j["title"] in rest
        assert ("done on 20" if j["verdict"] == "report" else f"waits for your review on {r['branch']}") in next(
            line for line in rest.splitlines() if j["id"] in line)
    assert {t.id for t in build_tasks(scan(shop))} <= {*re.findall(r"[\w-]+", offers + rest)}


def test_why_a_job_has_its_value_and_its_size(shop, calib, monkeypatch, capsys):
    assert "value" not in cli(capsys, "plan", shop, "-b", "$0.0001", "--why")[1]  # not enough for a single one
    past = past_with(*[("todo", "haiku", "rejected")] * 4)
    for _ in range(3):
        calib.record(kind="todo", model="haiku", guess=1000, tokens=3000, usd=0.01, ok=True)
    tasks = build_tasks(scan(shop))
    price(tasks, "find bugs", parse_budget("20M"), ["haiku", "opus"], calib, past=past)
    for t in tasks:
        for o in t.options:
            assert math.prod(x for x, _ in o.factors) == pytest.approx(o.value)
    [first, second, _] = [t for t in tasks if t.kind == "todo"]
    out = "\n".join(laststand.why(t, t.options[n]) for t, n in ((first, 0), (second, 0), (tasks[-2], 1)))
    assert out.startswith("value ")
    assert (" = 45 for a `todo` job, x 1.2 for what the scan has found there, x 0.6 for the model, "
            "x 0.333 for how such jobs have gone here so far\n") in out
    assert out.count("as number 2 of its kind") == 1 and "for the goal" not in out and "x 3 as measured" in out
    monkeypatch.setattr(laststand, "Past", lambda *a, **k: past)
    assert "x 0.333 for how such jobs have gone here so far\n" in cli(capsys, "plan", shop, "-b", "20M", "--why")[1]
    out = cli(capsys, "plan", shop, "-b", "20M", "-g", "fix the bugs", "--why")[1]
    assert re.search(r"^1\. .*\n     value .* = .*\n     \S+ tokens = .*\n2\. ", out, re.M)
    assert out.count("\n     value ") == out.count(" tokens = ") >= 5 and "x 3 for the goal" in out  # `fix` and `bugs`


# ------------------------------------------------------------ what a killed run leaves behind

def killed(root, *jobs):
    """What a killed run leaves: a working copy for each of its jobs, with what they had done by then."""
    place = laststand.state_dir(root) / "work"
    place.mkdir(parents=True, exist_ok=True)
    copies = []
    for job in jobs:
        copies.append(laststand.Worktree(root, place, sh(root, "rev-parse", "HEAD")))
        job(copies[-1])
    return copies


def half_done(copy):
    write(copy.path, "src/a.py", "x = 1\n")
    write(copy.path, "src/new.py", "y = 2\n")
    write(copy.path, "notes.log", "ignored\n")


def next_run(root, calib, monkeypatch):
    Team(monkeypatch)
    said = []
    r = run(root, calib, [t for t in build_tasks(scan(root)) if t.kind == "security"], say=lambda *x: said.append(x))
    assert r["exit"] == 0
    return r, [str(x[0]) for x in said if "killed" in str(x)], sorted(
        f.name.replace(r["stamp"], "S") for f in (laststand.state_dir(root) / "out").glob("*left*"))


def test_what_a_killed_run_has_left_is_saved_before_it_is_deleted(shop, calib, monkeypatch):
    write(shop, ".gitignore", "*.log\n")
    commit(shop)
    start = sh(shop, "rev-parse", "HEAD")
    killed(shop, half_done, lambda copy: None)
    change(shop, "src/a.py", 50)
    before = picture(shop)
    r, said, kept = next_run(shop, calib, monkeypatch)
    assert picture(shop) == before and only_checkout(shop) and kept == ["S-left-1", "S-left-1.patch"]
    [line] = said
    assert f"an earlier run was killed and has left changes (its changes: out/{r['stamp']}-left-1.patch)" in line
    assert line.strip() in r["notes"]
    out = laststand.state_dir(shop) / "out"
    assert (out / f"{r['stamp']}-left-1" / "notes.log").read_text() == "ignored\n"
    sh(shop, "switch", "-q", "--detach", start)
    sh(shop, "apply", str(out / f"{r['stamp']}-left-1.patch"))
    assert (shop / "src/a.py").read_text() == "x = 1\n" and (shop / "src/new.py").read_text() == "y = 2\n"


def test_what_has_landed_is_not_saved_once_more(shop, calib, monkeypatch):
    """The run was killed while it cleaned up, or its last jobs were still at work."""
    with monkeypatch.context() as during:
        during.setattr(laststand, "drop_worktree", lambda *_: None)
        do(shop, calib, monkeypatch, "todo", workers=3)
    assert not only_checkout(shop)
    _, said, kept = next_run(shop, calib, monkeypatch)
    assert only_checkout(shop) and said == kept == []


@pytest.mark.parametrize("pointer", [None, "gitdir: {shop}/.git\n", "nonsense"])
def test_a_copy_cannot_lead_git_to_another_repository(shop, calib, monkeypatch, pointer):
    """A job may have changed the pointer in there. The user's home folder can be a repository as well."""
    [copy] = killed(shop, half_done)
    (copy.path / ".git").unlink()
    if pointer:
        write(copy.path, ".git", pointer.format(shop=shop))
    home = laststand.HOME
    sh(home, "init", "-q")
    before = picture(shop)
    _, said, kept = next_run(shop, calib, monkeypatch)
    assert picture(shop) == before and only_checkout(shop) and len(said) == 1 and "S-left-1.patch" in kept
    assert sh(home, "ls-files") == ""


def test_what_has_landed_only_in_part_is_saved(shop, calib, monkeypatch):
    with monkeypatch.context() as during:
        during.setattr(laststand, "drop_worktree", lambda *_: None)
        do(shop, calib, monkeypatch, "todo")
    [copy] = laststand.state_dir(shop).glob("work/*")  # the last job has changed a file in there, and it has landed
    write(copy, "src/late.py", "what the session has still written\n")
    _, said, kept = next_run(shop, calib, monkeypatch)
    assert len(said) == 1 and kept == ["S-left-1.patch"] and only_checkout(shop)


def test_a_filter_that_does_not_work_does_not_keep_the_work_from_being_saved(shop, calib, monkeypatch):
    write(shop, ".gitattributes", "*.bin filter=broken\n")
    commit(shop)
    sh(shop, "config", "filter.broken.clean", "false")
    sh(shop, "config", "filter.broken.required", "true")
    killed(shop, lambda copy: write(copy.path, "data.bin", "paid for\n"))
    r, said, kept = next_run(shop, calib, monkeypatch)
    assert len(said) == 1 and kept == ["S-left-1"] and only_checkout(shop)
    assert (laststand.state_dir(shop) / "out" / f"{r['stamp']}-left-1/data.bin").read_text() == "paid for\n"


def test_what_cannot_be_saved_stays_until_it_can(shop, calib, monkeypatch):
    [copy] = killed(shop, half_done)
    with monkeypatch.context() as during:
        during.setattr(laststand.Worktree, "keep", lambda *_: (_ for _ in ()).throw(OSError(28, "No space left")))
        _, [said], kept = next_run(shop, calib, monkeypatch)
    assert "they could not be saved: [Errno 28] No space left. They are in " + str(copy.path) in said
    assert kept == [] and (copy.path / "src/new.py").exists()
    _, said, kept = next_run(shop, calib, monkeypatch)
    assert len(said) == 1 and "S-left-1.patch" in kept and only_checkout(shop)


def test_git_was_killed_as_well(shop, calib, monkeypatch):
    def cut_off(copy):
        half_done(copy)
        (Path(copy.gitdir) / "index.lock").touch()
    killed(shop, cut_off)
    _, said, kept = next_run(shop, calib, monkeypatch)
    assert len(said) == 1 and "S-left-1.patch" in kept and only_checkout(shop)


def test_there_is_nothing_to_save_in_a_copy_that_no_job_has_seen(shop, calib, monkeypatch):
    """git was still making the first one. The second one is what Windows did not delete of one that is done with."""
    def unfinished(copy):
        (Path(copy.gitdir) / "locked").write_text("initializing")
        (Path(copy.gitdir) / "index").unlink()
        (copy.path / "src/a.py").unlink()

    def remains(copy):
        half_done(copy)
        shutil.rmtree(copy.gitdir)
        (copy.path / ".git").unlink()
    killed(shop, unfinished, remains)
    bench = laststand.state_dir(shop) / "bench"
    bench.mkdir()
    half_done(laststand.Worktree(shop, bench, "HEAD"))  # only tests were at work in there
    _, said, kept = next_run(shop, calib, monkeypatch)
    assert said == kept == [] and only_checkout(shop) and not list(bench.iterdir())


@pytest.mark.skipif(WINDOWS, reason="git deletes them there")
def test_a_run_that_was_killed_while_it_deleted_its_copies_has_left_nothing(shop, calib, monkeypatch):
    """Files that are missing in there would pass for work."""
    def cut_off(path, **_):
        for file in Path(path).rglob("*.py"):
            file.unlink()
        raise KeyboardInterrupt
    with monkeypatch.context() as during:
        during.setattr(laststand.shutil, "rmtree", cut_off)
        with pytest.raises(KeyboardInterrupt):
            do(shop, calib, monkeypatch, "todo")
    assert not only_checkout(shop)
    _, said, kept = next_run(shop, calib, monkeypatch)
    assert said == kept == [] and only_checkout(shop)


def test_a_copy_that_git_does_not_know_any_more_stays(shop, calib, monkeypatch):
    """The repository was cloned again into the same folder, or the folder of laststand is on another disk now."""
    [copy] = killed(shop, half_done)
    shutil.rmtree(copy.gitdir)
    for _ in range(2):
        _, [said], kept = next_run(shop, calib, monkeypatch)
        assert "git does not know this copy any more" in said and str(copy.path) in said and "Delete" in said
        assert kept == [] and (copy.path / "src/new.py").read_text() == "y = 2\n"


def test_a_copy_that_the_user_has_locked_is_saved_as_well(shop, calib, monkeypatch):
    [copy] = killed(shop, half_done)
    sh(shop, "worktree", "lock", "--reason", "not saved yet", str(copy.path))
    _, said, kept = next_run(shop, calib, monkeypatch)
    assert len(said) == 1 and "S-left-1.patch" in kept and only_checkout(shop)


@pytest.mark.skipif(WINDOWS, reason="needs the right to create symlinks")
def test_a_link_in_the_place_of_a_copy_leads_nowhere(shop, calib, monkeypatch, tmp_path):
    write(tmp_path / "mine", "diary.txt", "private\n")
    copies = killed(shop, half_done, half_done)
    for copy in copies:
        shutil.rmtree(copy.path)
        copy.path.symlink_to(tmp_path / "mine")
    shutil.rmtree(copies[1].gitdir)
    _, said, kept = next_run(shop, calib, monkeypatch)
    assert said == kept == [] and not list(copies[0].path.parent.iterdir()) and only_checkout(shop)
    assert (tmp_path / "mine/diary.txt").read_text() == "private\n"


@pytest.mark.parametrize("deadline", [None, 1, 3600])
def test_what_is_left_is_saved_even_if_a_filter_never_answers(shop, calib, monkeypatch, deadline):
    write(shop, ".gitattributes", "*.bin filter=hangs\n")
    commit(shop)
    sh(shop, "config", "filter.hangs.clean", "sleep 100")
    killed(shop, lambda copy: write(copy.path, "data.bin", "paid for\n"))
    monkeypatch.setattr(laststand, "PATIENCE", 100 if deadline == 1 else 1)  # or less, if the deadline comes first
    monkeypatch.setattr(laststand, "LEAST_PATIENCE", 1)
    Team(monkeypatch)
    began, said = time.monotonic(), []
    r = run(shop, calib, [t for t in build_tasks(scan(shop)) if t.kind == "security"], say=lambda *x: said.append(x),
            deadline=deadline and time.time() + deadline)
    assert time.monotonic() - began < 30 and only_checkout(shop)
    assert "looking at what an earlier run has left behind" in str(said[0])
    assert (laststand.state_dir(shop) / "out" / f"{r['stamp']}-left-1/data.bin").read_text() == "paid for\n"


# ------------------------------------------------------------ records that are whole

def test_a_full_disk_leaves_the_last_record_whole(shop, calib, monkeypatch):
    write_text, saved = Path.write_text, []

    def full(self, text, **options):
        if self.name.startswith(("run-", "report-")):
            saved.append(self.name)
            if len(saved) > 2:
                write_text(self, text[:100], **options)
                raise OSError(28, "No space left on device")
        return write_text(self, text, **options)
    monkeypatch.setattr(Path, "write_text", full)
    assert do(shop, calib, monkeypatch, "todo")["exit"] == 1
    monkeypatch.undo()
    [r] = [json.loads(f.read_text("utf-8")) for f in (shop.parent / "home/repos").glob("*/run-*.json")]
    assert r["stop"] == "still running" and [j["verdict"] for j in r["jobs"]] == ["unverified"]
    assert not list((shop.parent / "home/repos").glob("*/*.new"))


def test_a_report_that_is_open_in_another_program_is_written_all_the_same(shop, calib, monkeypatch):
    """Windows does not let anybody put another file in its place then."""
    monkeypatch.setattr(laststand.os, "replace", in_use)
    r = do(shop, calib, monkeypatch, "security")
    assert records(shop)[0]["stop"] == "all jobs done" and "Security audit" in Path(r["report"]).read_text("utf-8")
    assert not list(laststand.state_dir(shop).glob("*.new"))


def in_use(*_):
    raise PermissionError(13, "The process cannot access the file because it is being used by another process")


def test_a_virus_scanner_does_not_end_a_run(shop, calib, monkeypatch):
    """It has every new file open for a moment, and nobody can replace or delete it on Windows until then."""
    unlink = Path.unlink
    monkeypatch.setattr(laststand.os, "replace", in_use)
    monkeypatch.setattr(Path, "unlink", lambda self, missing_ok=False: in_use() if self.suffix == ".new"
                        else unlink(self, missing_ok))
    r = do(shop, calib, monkeypatch, "security")
    assert records(shop)[0]["stop"] == "all jobs done" and "Security audit" in Path(r["report"]).read_text("utf-8")


def test_if_a_record_can_neither_be_replaced_nor_written_the_new_one_stays(tmp_path, monkeypatch):
    def full(self, text, **options):
        write_text(self, text if self.suffix == ".new" else text[:3], **options)
        if self.suffix != ".new":
            raise OSError(28, "No space left on device")
    write_text, record = Path.write_text, tmp_path / "run-1.json"
    record.write_text("the old one")
    monkeypatch.setattr(laststand.os, "replace", in_use)
    monkeypatch.setattr(Path, "write_text", full)
    with pytest.raises(OSError, match="No space left"):
        laststand.write_whole(record, "the new one")
    assert (tmp_path / "run-1.json.new").read_text() == "the new one"
