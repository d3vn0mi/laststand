"""Several jobs at a time: a run gets more done before its deadline, and every promise still holds."""
import os
import signal
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import pytest

import laststand
from conftest import (
    QUIET,
    UNTESTED,
    clean,
    kept_files,
    only_checkout,
    patch_of,
    picture,
    records,
    sh,
    until,
    write,
    writer_stub,
)
from laststand import WINDOWS, Result, Task, build_tasks, execute, parse_budget, scan


class Team:
    """Plays every session, and notes which ones are at work together. `size` of them wait for each other, from
    number `start` on, so that they are for sure: no test may depend on how fast git is.
    `work(folder, prompt, live)` does a job; None means that it went well."""

    def __init__(self, monkeypatch, size=1, work=None, pause=0.0, start=1):
        self.work, self.pause, self.present, self.together = work, pause, set(), []
        self.lock, self.meeting, self.start = threading.Lock(), threading.Barrier(size), start
        monkeypatch.setattr(laststand, "run_claude", self.session)

    def session(self, prompt, cwd, model, write, max_usd, timeout, live, **_):
        with self.lock:
            self.present.add(prompt)
            self.together.append(set(self.present))
            meets = 0 <= len(self.together) - self.start < self.meeting.parties
        if meets:
            self.meeting.wait(20)
        time.sleep(self.pause)
        try:
            return self.work and self.work(Path(cwd), prompt, live) or Result(True, 20_000, 0.1, "done")
        finally:
            with self.lock:
                self.present.discard(prompt)

    @property
    def peak(self):
        return max(map(len, self.together))


def edits(*files):
    """Editing jobs that are about these files, the best one first. "" is one of which nobody can say what it
    will change."""
    return [Task(f"custom-{i}", "custom", f"edit {i}", f"edit {i}", 10_000, write=True, file=f, score=90 - i)
            for i, f in enumerate(files, 1)]


def reports(n):
    return [Task(f"custom-r{i}", "custom", f"read {i}", f"read {i}", 10_000, score=60 - i) for i in range(1, n + 1)]


def run(root, calib, tasks, workers, budget="2M", test="", **options):
    s, options = scan(root), {**QUIET, **options}
    s.test = test
    return execute(s, tasks, parse_budget(budget), calib, "", ["opus"], workers=workers, **options)


def statuses(r):
    return {j["title"]: j["status"] for j in r["jobs"]}


# ------------------------------------------------------------ who works beside whom

@pytest.mark.parametrize("workers", [1, 3])
def test_as_many_jobs_are_at_work_as_allowed(repo, calib, monkeypatch, workers):
    team = Team(monkeypatch, workers, pause=0.05)
    r = run(repo, calib, edits(*"abcdef"), workers)
    assert team.peak == workers and len(r["jobs"]) == 6 and r["stop"] == "all jobs done" and r["exit"] == 0


def test_two_editing_jobs_never_work_on_the_same_file(repo, calib, monkeypatch):
    team, tasks = Team(monkeypatch, 2, pause=0.1), build_tasks(scan(repo))
    run(repo, calib, tasks, 4)
    about = {t.prompt: t.file for t in tasks if t.write}
    assert sorted(about.values()).count("src/alpha.py") == 3  # its tests, its TODOs, a bug hunt
    for group in team.together:
        files = [about[prompt] for prompt in group if prompt in about]
        assert len(files) == len(set(files)), files
    assert team.peak > 1


def test_a_job_that_could_change_anything_has_no_other_editor_beside_it(repo, calib, monkeypatch):
    team = Team(monkeypatch, 2, pause=0.1)
    r = run(repo, calib, edits("", "a", "", "b", "c") + reports(3), 4)
    assert len(r["jobs"]) == 8
    for group in team.together:
        editors = [p for p in group if p.startswith("edit")]
        assert len(editors) == 1 or not {"edit 1", "edit 3"} & group, group
    assert any({"edit 1", "read 1"} <= group for group in team.together)  # a job that only reads may work beside it


def test_a_job_that_has_to_wait_for_all_others_is_not_overtaken(repo, calib, monkeypatch):
    """It is worth more than the ones behind it. If they kept starting beside each other, it would come last."""
    said = []

    def job(folder, prompt, live):
        if prompt == "edit 2":  # there is a free place beside it for a while
            assert until(lambda: any("[1] ok" in line for line in said))
            time.sleep(0.3)
    Team(monkeypatch, 2, job)
    r = run(repo, calib, edits("a", "b", "", "c", "d", "e", "f"), 2, say=lambda text="": said.append(text))
    assert [j["title"] for j in r["jobs"]] == [f"edit {i}" for i in range(1, 8)]


def new_tests(*files):
    return [Task(f"tests-{i}", "tests", f, f, 1000, write=True, file=f) for i, f in enumerate(files)]


@pytest.mark.parametrize("there, about, known", [
    ("tests/test_x.py", "{}.py", True),
    ("tests/TEST_X.PY", "{}.py", True),
    ("", "{}.py", False),
    ("tests/check.sh", "{}.ts", False),  # or each of them adds a `test` of its own to package.json
    ("web/x.test.js", "{}.tsx", True),  # the same tools run both
    ("src/OrderTest.java", "{}.kt", True),
    ("tests/test_x.cpp", "{}.h", True),
    ("", "a.cpp b.hpp c.h d.c", False),  # one CMakeLists.txt for all of them
    ("src/lib.rs", "{}.rs", True),  # they are in the source there
])
def test_the_first_tests_in_a_language_are_the_work_of_one_job(repo, calib, monkeypatch, there, about, known):
    """The others would each invent a layout of their own."""
    sh(repo, "rm", "-q", "-r", "tests")
    if there:
        write(repo, there, "#[cfg(test)]\nmod tests {}\n")
        sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "other tests")
    team = Team(monkeypatch, 3, lambda folder, prompt, live: write(folder, f"tests/{prompt}"), pause=0.2,
                start=1 if known else 2)
    run(repo, calib, new_tests(*(about.split() if " " in about else map(about.format, "abcd"))), 3)
    assert len(team.together[1]) == (2 if known else 1) and team.peak == 3


@pytest.mark.parametrize("endings", [
    ".js .jsx .ts .tsx .mjs .cjs .mts .cts .vue .svelte .astro", ".java .kt .scala .groovy", ".ex .exs",
    ".c .cc .cpp .cxx .h .hh .hpp .hxx", ".m .mm", ".clj .cljs .cljc", ".pl .pm .t", ".sh .bash .zsh .ksh .bats",
    ".ps1 .psm1",
])
def test_all_of_these_are_one_language(endings):
    [name] = {laststand.language(f"src/x{ending}") for ending in endings.split()}
    others = laststand.CODE_EXT - {*endings.split()}
    assert name not in {laststand.language(f"src/x{ending}") for ending in others}


def test_all_other_jobs_go_on_while_the_first_tests_are_written(repo, calib, monkeypatch):
    """Tests in another language too, whether there are some or not. Here, there are some in Python."""
    team = Team(monkeypatch, 4, lambda folder, prompt, live: write(folder, f"tests/{prompt}"), pause=0.2)
    r = run(repo, calib, new_tests("a.ts", "b.ts", "c.py", "d.go", "e.go") + edits("f.ts"), 4)
    assert {"a.ts", "c.py", "d.go", "edit 1"} in team.together and len(r["jobs"]) == 6
    assert not any({"a.ts", "b.ts"} <= group or {"d.go", "e.go"} <= group for group in team.together)


def test_tests_that_are_not_checked_out_have_shown_how_as_well(repo, calib, monkeypatch):
    sh(repo, "sparse-checkout", "set", "src")
    team = Team(monkeypatch, 2, pause=0.2)
    run(repo, calib, new_tests("src/a.py", "src/b.py"), 2)
    assert not (repo / "tests").exists() and team.peak == 2


def test_a_job_that_has_written_no_test_has_not_shown_the_others_how(repo, calib, monkeypatch):
    team = Team(monkeypatch, 1, pause=0.2)
    run(repo, calib, new_tests("a.ts", "b.ts", "c.ts"), 3)
    assert team.peak == 1


def test_jobs_that_would_write_the_same_test_file_do_not_work_beside_each_other(repo, calib, monkeypatch):
    """The tests of both `api/utils.js` and `web/utils.ts` could go into `tests/utils.test.js`."""
    write(repo, "web/x.test.js")
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "the first tests")
    team = Team(monkeypatch, 2, pause=0.1)
    r = run(repo, calib, new_tests("api/utils.js", "web/utils.ts", "web/pool.ts"), 3)
    assert len(r["jobs"]) == 3 and not any({"api/utils.js", "web/utils.ts"} <= group for group in team.together)


# ------------------------------------------------------------ money

def all_of_it(folder, prompt, live):
    time.sleep(0.01)
    return Result(True, int(live.max_tokens), 0.01, "t")


@pytest.mark.parametrize("workers", [2, 4])
@pytest.mark.parametrize("budget", ["45k", "150k", "400k", "3M"])
def test_the_limit_holds_for_all_jobs_together(repo, calib, monkeypatch, workers, budget):
    """Each of them takes all that it may. No job can count on money that one at work could still need."""
    Team(monkeypatch, work=all_of_it)
    r = run(repo, calib, edits(*"abcdef") + reports(6), workers, budget)
    assert r["jobs"] and r["spent"] <= 0.95 * r["budget"]


@pytest.mark.parametrize("budget", ["$0.3", "$2", "60k", "900k"])
def test_spend_that_nobody_knows_is_booked_for_every_job(repo, calib, monkeypatch, budget):
    Team(monkeypatch, work=lambda *_: Result(False, error="timeout", known=False))
    r = run(repo, calib, reports(9), 4, budget)
    assert r["jobs"] and 0 < r["spent"] <= 0.95 * r["budget"]


def test_beside_others_a_job_needs_twice_its_estimate(repo, calib, monkeypatch):
    """With less it would probably be cut off. It gets what the others leave, once they are done."""
    team = Team(monkeypatch, pause=0.1)
    r = run(repo, calib, reports(3), 3, "70k")  # 20k each: two would leave the third a cap of 26k at most
    assert team.peak == 1 and len(r["jobs"]) == 3 and r["exit"] == 0


def test_the_first_jobs_leave_room_for_others(repo, calib, monkeypatch):
    """A cap of four times the estimate for the first one would leave three of four places empty."""
    caps = []
    Team(monkeypatch, 4, lambda folder, prompt, live: caps.append(live.max_tokens))
    run(repo, calib, reports(4), 4, "190k")
    assert len(caps) == 4 and all(cap >= 2 * 20_000 for cap in caps)


def test_a_job_is_not_capped_below_what_it_will_probably_need(repo, calib, monkeypatch):
    """Even if its share of the places is less: it would be cut off for sure."""
    caps = {}
    Team(monkeypatch, work=lambda folder, prompt, live: caps.update({prompt: live.max_tokens}))
    jobs = [Task("custom-b", "custom", "big", "big", 30_000, score=90),
            Task("custom-s", "custom", "small", "small", 100, score=5)]
    run(repo, calib, jobs, 2, "60k")  # half of it is less than the 40k that the big one needs
    assert caps["big"] >= 40_000 and "small" in caps


def test_what_the_jobs_at_work_will_cost_is_not_planned_a_second_time(repo, calib, monkeypatch):
    """Next to the first one there is no room for the other on Opus. It gets Haiku, instead of having to wait."""
    Team(monkeypatch, 2)
    jobs = [Task("custom-a", "custom", "a", "a", 10_000, pinned=True), Task("custom-b", "custom", "b", "b", 20_000)]
    r = execute(scan(repo), jobs, parse_budget("48k"), calib, "", ["haiku", "opus"], workers=2,
                approved={"custom-a": {"opus"}, "custom-b": {"haiku", "opus"}}, **QUIET)
    assert [j["model"] for j in r["jobs"]] == ["opus", "haiku"]


# ------------------------------------------------------------ results

def test_the_work_of_all_jobs_ends_up_on_one_branch(repo, calib, monkeypatch):
    def job(folder, prompt, live):
        (folder / f"{prompt[-1]}.py").write_text(prompt)
    Team(monkeypatch, 3, job)
    before = picture(repo)
    r = run(repo, calib, edits(*"abcdef"), 3)
    assert set(statuses(r).values()) == {UNTESTED}
    commits = sh(repo, "log", "--format=%s %P", "--name-only", f"main..{r['branch']}").replace("\n\n", " ").splitlines()
    assert len(commits) == 6 and all(len(c.split()) == 5 for c in commits), commits  # one parent and one file each
    assert {c.split()[-1] for c in commits} == {f"{i}.py" for i in range(1, 7)}
    assert picture(repo) == before and only_checkout(repo)


ALPHA = Path("src/alpha.py")


def first_line(folder, text="# first\n"):
    (folder / ALPHA).write_text(text + (folder / ALPHA).read_text())


def last_line(folder):
    (folder / ALPHA).write_text((folder / ALPHA).read_text() + "# last\n")


def same_new_file(folder):
    (folder / "tests" / "__init__.py").write_text("")


def two(repo, calib, monkeypatch, one, other):
    """Two jobs that begin with the same commit, and a third one that changes nothing."""
    def job(folder, prompt, live):
        {"edit 1": one, "edit 2": other}.get(prompt, lambda _: None)(folder)
    Team(monkeypatch, 2, job)
    return run(repo, calib, edits("a", "b", "c"), 2)


def test_changes_in_different_places_of_a_file_are_put_together(repo, calib, monkeypatch):
    r = two(repo, calib, monkeypatch, first_line, last_line)
    text = sh(repo, "show", f"{r['branch']}:{ALPHA.as_posix()}")
    assert text.startswith("# first\ndef f0") and text.endswith("# last") and "parked" not in str(statuses(r))
    assert "# last" in sh(repo, "log", "-p", r["branch"])


def test_the_same_change_twice_is_no_conflict(repo, calib, monkeypatch):
    r = two(repo, calib, monkeypatch, same_new_file, same_new_file)
    assert sorted(statuses(r).values()) == [UNTESTED, "ok (nothing to commit)", "ok (nothing to commit)"]


def other_first_line(folder):
    first_line(folder, "# other\n")


def delete(folder):
    (folder / ALPHA).unlink()


def binary(content):
    return lambda folder: (folder / ALPHA).write_bytes(bytes(range(256)) + content)


@pytest.mark.parametrize("one, other", [(first_line, other_first_line), (first_line, delete), (delete, first_line),
                                        (binary(b"1"), binary(b"2"))])
def test_a_change_that_no_longer_fits_is_kept_as_a_patch(repo, calib, monkeypatch, one, other):
    """Only that job has failed. Its patch has its own changes, not the reverse of what others did meanwhile."""
    r = two(repo, calib, monkeypatch, one, other)
    ok, _, parked = sorted(statuses(r).values())
    assert ok == UNTESTED, statuses(r)
    assert parked.startswith("parked: another job has changed src/alpha.py meanwhile (its changes: out/")
    [job] = [j for j in r["jobs"] if j["status"] == parked]
    assert job["verdict"] == "parked"
    sh(repo, "apply", "--check", str(next(laststand.state_dir(repo).glob(f"out/*{job['id']}.patch"))))
    assert patch_of(r, job).count("diff --git") == 1 and clean(repo) and only_checkout(repo)


@pytest.mark.parametrize("rule, fits", [("-merge", False), ("binary", False), ("merge=binary", False), ("text", True)])
def test_a_file_that_must_not_be_merged_line_by_line_is_not(repo, calib, monkeypatch, rule, fits):
    """Such as a lock file: the lines of two versions would make a third one, which no tool has ever written."""
    write(repo, ".gitattributes", f"*.py {rule}\n")
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "rules")
    r = two(repo, calib, monkeypatch, first_line, last_line)
    parked = [s for s in statuses(r).values() if s.startswith("parked: another job has changed src/alpha.py meanwhile")]
    assert len(parked) == (0 if fits else 1) and len(r["jobs"]) == 3


def test_new_files_outside_of_a_sparse_checkout_are_put_together(repo, calib, monkeypatch):
    """With this kind of index, git has one entry for all of a folder that is not checked out."""
    write(repo, "far/old.py")
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "far")
    sh(repo, "sparse-checkout", "set", "--cone", "--sparse-index", "src")
    r = two(repo, calib, monkeypatch, lambda f: write(f, "far/1.py"), lambda f: write(f, "far/2.py"))
    files = sh(repo, "ls-tree", "-r", "--name-only", r["branch"]).splitlines()
    assert {"far/old.py", "far/1.py", "far/2.py"} <= set(files) and "parked" not in str(statuses(r))


def test_an_error_while_changes_are_put_together_costs_only_that_job(repo, calib, monkeypatch):
    """It is about the files of this one. The next one changes others."""
    merge, tried = laststand.Worktree.merge, []

    def once(self, *args):
        tried.append(args)
        if len(tried) == 1:
            raise RuntimeError("git write-tree failed: an odd name")
        return merge(self, *args)
    monkeypatch.setattr(laststand.Worktree, "merge", once)
    Team(monkeypatch, 3, lambda folder, prompt, live: write(folder, f"{prompt[-1]}.py"))
    r = run(repo, calib, edits(*"abcde"), 3)
    parked = [s for s in statuses(r).values() if s.startswith("parked")]
    assert len(r["jobs"]) == 5 and len(parked) == 1 and r["stop"] == "all jobs done"
    assert parked[0].startswith("parked: git write-tree failed: an odd name (its changes: out/")


@pytest.mark.parametrize("one, other", [(delete, same_new_file), (same_new_file, delete)])
def test_a_file_that_one_job_has_deleted_does_not_come_back(repo, calib, monkeypatch, one, other):
    r = two(repo, calib, monkeypatch, one, other)
    files = sh(repo, "ls-tree", "-r", "--name-only", r["branch"]).splitlines()
    assert ALPHA.as_posix() not in files and "tests/__init__.py" in files and "parked" not in str(statuses(r))


def test_line_endings_stay_as_the_repository_has_them(repo, calib, monkeypatch):
    """With this setting git converts what it stores, except for files that it has stored like this before."""
    (repo / "notes.txt").write_bytes(b"one\r\ntwo\r\nthree\r\nfour\r\n")
    sh(repo, "-c", "core.autocrlf=false", "add", "-A")
    sh(repo, "commit", "-q", "-m", "notes")
    sh(repo, "config", "core.autocrlf", "true")

    def replace(old, new):
        return lambda folder: (folder / "notes.txt").write_bytes((folder / "notes.txt").read_bytes().replace(old, new))
    r = two(repo, calib, monkeypatch, replace(b"one", b"1"), replace(b"four", b"4"))
    p = subprocess.run(["git", "-C", str(repo), "cat-file", "blob", f"{r['branch']}:notes.txt"], capture_output=True)
    assert p.stdout == b"1\r\ntwo\r\nthree\r\n4\r\n"


def executable(folder):
    first_line(folder)
    (folder / ALPHA).chmod(0o755)


@pytest.mark.skipif(WINDOWS, reason="there are no executable bits")
@pytest.mark.parametrize("one, other", [(executable, last_line), (last_line, executable)])
def test_a_new_mode_and_a_new_text_are_put_together(repo, calib, monkeypatch, one, other):
    r = two(repo, calib, monkeypatch, one, other)
    assert sh(repo, "ls-tree", r["branch"], ALPHA.as_posix()).startswith("100755")
    assert sh(repo, "show", f"{r['branch']}:{ALPHA.as_posix()}").endswith("# last")


def test_putting_changes_together_runs_no_program_that_the_repository_names(repo, calib, monkeypatch, trap):
    command, sprung = trap
    (repo / ".gitattributes").write_text("*.py merge=evil\n")
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "merge")
    sh(repo, "config", "merge.evil.driver", command)
    r = two(repo, calib, monkeypatch, first_line, last_line)
    assert "parked" not in str(statuses(r)) and not sprung()
    sh(repo, "checkout", "-q", "-b", "other", "HEAD")
    for branch, change in (("main", first_line), ("other", last_line)):  # to be sure that the trap works
        sh(repo, "checkout", "-q", branch)
        change(repo)
        sh(repo, "commit", "-q", "-a", "-m", branch)
    subprocess.run(["git", "-C", str(repo), "merge", "main"], capture_output=True)
    assert sprung()


# ------------------------------------------------------------ however it ends

def at_work_until_stopped(folder, prompt, live):
    """What a session does that is interrupted: it reports what it has used."""
    writer_stub(prompt, folder, "opus", "edit" in prompt, 1, 1)
    assert until(lambda: live.stopped)
    return Result(False, 3000, 0.01, error=live.stopped)


def test_a_signal_ends_all_sessions_and_books_each_of_them(repo, calib, monkeypatch):
    before = picture(repo)

    def job(folder, prompt, live):
        if prompt == "edit 1":
            signal.raise_signal(signal.SIGINT)
        return at_work_until_stopped(folder, prompt, live)
    Team(monkeypatch, 3, job)
    r = run(repo, calib, edits(*"abcdef"), 3)
    assert r["stop"] == "interrupted" and r["exit"] == 130 and r["spent"] == 9000
    assert [j["status"].split(" (")[0] for j in r["jobs"]] == ["failed: interrupted"] * 3
    assert all("w.py" in patch_of(r, j) for j in r["jobs"]) and len(r["skipped"]) == 3
    assert picture(repo) == before and only_checkout(repo)


def test_a_signal_while_work_is_being_committed_does_not_cost_it(repo, calib, monkeypatch):
    commit = laststand.Worktree.commit

    def unlucky(self, *args):
        signal.raise_signal(signal.SIGINT)
        return commit(self, *args)
    monkeypatch.setattr(laststand.Worktree, "commit", unlucky)

    def job(folder, prompt, live):
        if prompt == "edit 1":
            return writer_stub(prompt, folder, "opus", True, 1, 1)
        return at_work_until_stopped(folder, prompt, live)
    Team(monkeypatch, 2, job)
    r = run(repo, calib, edits(*"abcd"), 2)
    assert statuses(r)["edit 1"] == UNTESTED and "w.py" in sh(repo, "ls-tree", "--name-only", r["branch"])
    assert r["stop"] == "interrupted" and len(r["jobs"]) == 2 and only_checkout(repo)


@pytest.fixture
def stuck(repo, monkeypatch, tmp_path):
    """From now on git hangs, because a filter of the user's never answers. Usually, one signal comes then, and no
    other: with `kill` or a closed terminal nobody is there to press Ctrl-C again."""
    monkeypatch.setattr(laststand, "GRACE", 2)
    (repo / ".gitattributes").write_text("*.py filter=stuck\n")
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "filter")
    hangs = tmp_path / "hangs"

    def now(what, signals=True):
        sh(repo, "config", f"filter.stuck.{what}", f"touch '{hangs.as_posix()}'; sleep 60; cat")
        if signals:
            threading.Thread(target=lambda: until(hangs.exists) and signal.raise_signal(signal.SIGINT),
                             daemon=True).start()
    return now


def test_a_git_that_hangs_costs_neither_the_end_of_the_run_nor_the_work(repo, calib, monkeypatch, stuck):
    """It hangs when it has to commit the work, and again when it has to tell which files have changed."""
    def job(folder, prompt, live):
        stuck("clean")
        first_line(folder)
        return writer_stub(prompt, folder, "opus", True, 1, 1)
    Team(monkeypatch, 1, job)
    began = time.monotonic()
    r = run(repo, calib, edits("a", "b"), 1)
    assert time.monotonic() - began < 40 and r["stop"] == "interrupted" and r["exit"] == 130 and only_checkout(repo)
    [job] = r["jobs"]
    assert job["status"].startswith("parked: git add failed: it took too long (kept in out/")
    kept = kept_files(r, job)
    assert kept["w.py"] == "x = 1\n" and kept[ALPHA.as_posix()] == "# first\n" + (repo / ALPHA).read_text()
    assert r["spent"] == job["tokens"] > 0


def test_a_copy_that_was_broken_off_by_the_user_is_not_an_error(repo, calib, monkeypatch, stuck):
    stuck("smudge")
    Team(monkeypatch, 1)
    began = time.monotonic()
    r = run(repo, calib, edits("a", "b"), 2)
    assert time.monotonic() - began < 40 and r["stop"] == "interrupted" and r["exit"] == 130 and only_checkout(repo)
    assert r["jobs"] == [] and len(r["skipped"]) == 2


@pytest.mark.parametrize("what, wait, test", [("clean", 3, ""), ("clean", -1, ""), ("smudge", 3, ""),
                                              ("smudge", 3, "exit 0")])
def test_a_deadline_ends_a_git_that_hangs_as_well(repo, calib, monkeypatch, stuck, what, wait, test):
    """The filter wants a password, perhaps, and at night nobody is there. A job may end just before the deadline, or
    be ended by it. And it can be the copy for a job that cannot be made, or the one for the tests."""
    monkeypatch.setattr(laststand, "LEAST_PATIENCE", 1)
    monkeypatch.setattr(laststand.Calibration, "seconds", lambda *_: 0.1)  # or no job would start

    def job(folder, prompt, live):
        first_line(folder)
        stuck("clean", signals=False)
        until(lambda: time.time() > deadline - wait)
    Team(monkeypatch, 1, job)
    if what == "smudge":
        stuck("smudge", signals=False)
    began, deadline = time.monotonic(), time.time() + 6
    r = run(repo, calib, edits("a", "b"), 1, deadline=deadline, test=test)
    assert time.monotonic() - began < 30 and only_checkout(repo)
    if what == "clean":
        [job] = r["jobs"]
        assert "git add failed: it took too long" in job["status"]
        assert kept_files(r, job)[ALPHA.as_posix()] == "# first\n" + (repo / ALPHA).read_text()
    else:
        assert r["jobs"] == [] and "it took too long" in r["stop"]


def test_git_may_still_save_the_work_once_the_deadline_has_come(repo, calib, monkeypatch):
    """That can take longer than a moment. The job was paid for."""
    (repo / ".gitattributes").write_text("*.py filter=slow\n")
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "filter")
    monkeypatch.setattr(laststand.Calibration, "seconds", lambda *_: 0.1)

    def job(folder, prompt, live):
        first_line(folder)
        sh(repo, "config", "filter.slow.clean", "sleep 2; cat")
        until(lambda: time.time() > deadline + 0.5)
    Team(monkeypatch, 1, job)
    deadline = time.time() + 3
    r = run(repo, calib, edits("a", "b"), 1, deadline=deadline)
    assert [j["verdict"] for j in r["jobs"]] == ["unverified"] and r["stop"] == "deadline reached"


@pytest.mark.parametrize("signals, least, most", [(1, 6, 14), (12, 0, 5)])
def test_git_gets_less_time_with_each_further_ctrl_c(repo, monkeypatch, signals, least, most):
    monkeypatch.setattr(laststand, "GRACE", 6)
    monkeypatch.setattr(laststand, "HURRY", [time.monotonic()] * signals)
    began = time.monotonic()
    with pytest.raises(RuntimeError, match="git stuck failed: it took too long"):
        laststand.git(repo, "-c", "alias.stuck=!sleep 60", "stuck", check=True)
    assert least <= time.monotonic() - began < most and len(laststand.HURRY) == signals + 1  # less for the next one


@pytest.mark.parametrize("pressed, takes", [(-100, 2), (4.5, 5.5)])
def test_git_gets_its_time_whenever_ctrl_c_was_pressed(repo, monkeypatch, pressed, takes):
    """Long before git was started, or when it has been at work for longer than that already."""
    monkeypatch.setattr(laststand, "GRACE", 4)
    signals = [time.monotonic() + pressed] if pressed < 0 else []
    monkeypatch.setattr(laststand, "HURRY", signals)
    if not signals:
        threading.Timer(pressed, lambda: signals.append(time.monotonic())).start()
    laststand.git(repo, "-c", f"alias.slow=!sleep {takes}", "slow", check=True)
    assert len(signals) == 1


def test_work_that_cannot_be_saved_is_not_deleted(repo, calib, monkeypatch):
    """The disk is full: neither a commit nor a patch nor a copy of the file is possible."""
    git = laststand.Worktree.git

    def full(self, *args, **options):
        if args[0] == "diff-index":
            raise OSError(28, "No space left on device")
        return git(self, *args, **options)

    def job(folder, prompt, live):
        if prompt == "edit 1":
            write(folder, "w.py")
            return Result(False, 100, 0.001, error="it broke")
    Team(monkeypatch, 1, job)
    with monkeypatch.context() as during:
        during.setattr(laststand.Worktree, "git", full)
        r = run(repo, calib, edits("a", "b"), 1)
    [copy] = laststand.state_dir(repo).glob("work/*")
    assert statuses(r) == {"edit 1": f"failed: it broke (not all of its changes could be saved: [Errno 28] No space "
                                     f"left on device. They are in {copy}, and the next run tries again)",
                           "edit 2": "ok (nothing to commit)"}  # in another copy
    assert (copy / "w.py").exists() and r["stop"] == "all jobs done"
    r = run(repo, calib, edits("a"), 1)
    assert only_checkout(repo) and "w.py" in (copy.parent.parent / "out" / f"{r['stamp']}-left-1.patch").read_text()


@pytest.mark.parametrize("why", ["interrupted", "stopped: " + laststand.OVERAGE])
def test_no_job_starts_once_the_run_has_to_end(repo, calib, monkeypatch, why):
    """In a large repository it takes a while to make a copy for the next one, and a lot can happen meanwhile."""
    make, begun, now = laststand.Worktree.__init__, [], threading.Event()

    def slow(self, *args):
        make(self, *args)
        assert not begun or now.wait(20)

    def job(folder, prompt, live):
        begun.append(prompt)
        if why == "interrupted":
            signal.raise_signal(signal.SIGINT)
        else:
            live.over = laststand.OVERAGE
        now.set()
        return at_work_until_stopped(folder, prompt, live)
    monkeypatch.setattr(laststand.Worktree, "__init__", slow)
    Team(monkeypatch, 1, job)
    r = run(repo, calib, edits(*"abcd"), 4)
    assert begun == ["edit 1"] and len(r["jobs"]) == 1 and len(r["skipped"]) == 3 and r["stop"] == why
    assert only_checkout(repo)


@pytest.mark.skipif(WINDOWS, reason="a program cannot press Ctrl-C there")
@pytest.mark.parametrize("times", [1, 2])
def test_ctrl_c_does_not_break_off_a_git_that_works(repo, calib, monkeypatch, tmp_path, times):
    """Even if it is pressed twice, as some people always do. The work would only be saved as a patch."""
    (repo / ".gitattributes").write_text("w.py filter=slow\n")
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "filter")
    sh(repo, "config", "filter.slow.clean", f"touch '{tmp_path}/adding'; sleep 0.5; cat")

    def press():
        until((tmp_path / "adding").exists)
        for _ in range(times):
            os.kill(os.getpid(), signal.SIGINT)
            time.sleep(0.1)
    threading.Thread(target=press).start()
    Team(monkeypatch, 1, lambda folder, prompt, live: writer_stub(prompt, folder, "opus", True, 1, 1))
    r = run(repo, calib, edits("a", "b"), 1)
    assert statuses(r) == {"edit 1": UNTESTED} and r["stop"] == "interrupted"


def test_the_first_reason_to_stop_is_the_one_to_report(repo, calib, monkeypatch):
    def job(folder, prompt, live):
        time.sleep(0.3 * int(prompt[-1]))
        return Result(False, error=f"outage {prompt[-1]}", known=False, outage=True)
    Team(monkeypatch, 2, job)
    assert run(repo, calib, reports(3), 2)["stop"] == "stopped: outage 1"


def test_paid_usage_ends_all_sessions_at_once(repo, calib, monkeypatch):
    def job(folder, prompt, live):
        if prompt == "edit 2":
            live.over = laststand.OVERAGE  # which came with its last response, so its own work is complete
            return None
        return at_work_until_stopped(folder, prompt, live)
    Team(monkeypatch, 3, job)
    r = run(repo, calib, edits(*"abcdef"), 3)
    assert r["stop"] == "stopped: " + laststand.OVERAGE and r["exit"] == 1 and len(r["jobs"]) == 3
    assert statuses(r)["edit 2"].startswith("ok")
    assert all(s.startswith("failed: " + laststand.OVERAGE) for t, s in statuses(r).items() if t != "edit 2")


def test_after_an_outage_no_job_starts_and_those_at_work_may_finish(repo, calib, monkeypatch):
    refused = threading.Event()

    def job(folder, prompt, live):
        if prompt == "edit 1":
            refused.set()
            return Result(False, error="API error", known=False, outage=True)
        assert refused.wait(20)
        time.sleep(0.3)
        assert not live.stopped
        return writer_stub(prompt, folder, "opus", True, 1, 1)
    Team(monkeypatch, 2, job)
    r = run(repo, calib, edits(*"abcd"), 2)
    assert r["stop"] == "stopped: API error" and r["exit"] == 1
    assert statuses(r)["edit 2"] == UNTESTED and len(r["jobs"]) == 2


def test_a_crash_ends_the_other_sessions_too(repo, calib, monkeypatch):
    before = picture(repo)

    def job(folder, prompt, live):
        if prompt == "edit 1":
            raise ValueError("boom")
        return at_work_until_stopped(folder, prompt, live)
    Team(monkeypatch, 3, job)
    with pytest.raises(ValueError, match="boom"):
        run(repo, calib, edits(*"abcd"), 3)
    [r] = records(repo)
    assert r["stop"] == "crashed: ValueError: boom" and [j["finished"] for j in r["jobs"]] == [False] * 3
    assert statuses(r).pop("edit 1").startswith("interrupted (spend unknown, its cap is booked)")
    assert sum(s.startswith("failed: interrupted (its changes: ") for s in statuses(r).values()) == 2
    assert picture(repo) == before and only_checkout(repo)


def test_a_git_that_takes_no_work_at_all_is_reported_once(repo, calib, monkeypatch):
    def no(*_):
        raise RuntimeError("git write-tree failed: No space left on device")
    monkeypatch.setattr(laststand.Worktree, "commit", no)
    Team(monkeypatch, 3, lambda folder, prompt, live: writer_stub(prompt, folder, "opus", True, 1, 1))
    r = run(repo, calib, edits(*"abcde"), 3)
    assert len(r["jobs"]) == 3 and len(r["skipped"]) == 2 and "".join(r["notes"]).count("were dropped") == 1


def test_work_that_is_on_the_branch_is_reported_so_even_if_the_run_crashes(repo, calib, monkeypatch):
    def full(*_, **__):
        raise OSError("No space left on device")
    monkeypatch.setattr(calib, "record", full)
    Team(monkeypatch, 1, lambda folder, prompt, live: writer_stub(prompt, folder, "opus", True, 1, 1))
    r = run(repo, calib, edits("a", "b"), 1)  # not raised: the report says it, and nobody needs a traceback for that
    assert [{**r, "report": ""}] == [{**saved, "report": ""} for saved in records(repo)] and r["exit"] == 1
    assert statuses(r) == {"edit 1": UNTESTED} and "w.py" in sh(repo, "ls-tree", "--name-only", r["branch"])
    assert r["stop"].startswith("crashed: OSError") and r["spent"] == r["jobs"][0]["tokens"] > 0  # booked once
    assert sh(repo, "branch", "--list", "laststand*").split() == [r["branch"]] and only_checkout(repo)


def test_the_user_is_told_where_the_work_is_even_if_no_report_can_be_written(repo, calib, monkeypatch):
    """The disk is full: no file can be written any more."""
    git, said = laststand.Worktree.git, []

    def full(*_, **__):
        raise OSError(28, "No space left on device")
    Team(monkeypatch, 1, lambda folder, prompt, live: write(folder, "w.py"))
    with monkeypatch.context() as during:
        during.setattr(laststand.Worktree, "git", lambda self, *args, **options: full() if args[0] == "diff-index"
                       else git(self, *args, **options))
        during.setattr(Path, "write_text", full)
        r = run(repo, calib, edits("a", "b"), 1, say=said.append)
    [copy] = laststand.state_dir(repo).glob("work/*")
    assert (copy / "w.py").exists() and any(str(copy) in line for line in said)
    assert r["exit"] == 1 and "the report could not be completed: [Errno 28] No space left" in r["notes"][-1]


def test_a_copy_that_cannot_be_made_does_not_end_the_jobs_at_work(repo, calib, monkeypatch):
    make = laststand.Worktree.__init__

    def once(self, root, folder, *how):
        if list(folder.glob("*")):
            raise RuntimeError("git worktree failed: No space left on device")
        make(self, root, folder, *how)
    monkeypatch.setattr(laststand.Worktree, "__init__", once)
    Team(monkeypatch, 1, lambda folder, prompt, live: writer_stub(prompt, folder, "opus", True, 1, 1), pause=0.2)
    r = run(repo, calib, edits("a", "b", "c"), 2)
    assert statuses(r) == {"edit 1": UNTESTED} and r["exit"] == 1
    assert r["stop"] == "stopped: git worktree failed: No space left on device" and only_checkout(repo)


# ------------------------------------------------------------ time

def learned(calib, model, speed):
    calib.rows.append(dict(kind="custom", model=model, guess=20_000, tokens=20_000, usd=0.1, ok=True,
                           seconds=20_000 / speed))


def test_no_job_starts_that_would_miss_the_deadline(repo, calib, monkeypatch):
    Team(monkeypatch)
    learned(calib, "opus", 200)  # 100 seconds for one of these jobs
    r = run(repo, calib, reports(2), 1, deadline=time.time() + 60)
    assert r["jobs"] == [] and r["stop"] == "deadline reached" and r["exit"] == 2
    r = run(repo, calib, reports(2), 1, deadline=time.time() + 200)
    assert len(r["jobs"]) == 2


def test_a_job_gets_no_more_time_than_the_deadline_leaves(repo, calib, monkeypatch):
    limits = []

    def session(prompt, cwd, model, write, max_usd, timeout, **_):
        limits.append(timeout)
        return Result(True, 20_000, 0.1, "done")
    monkeypatch.setattr(laststand, "run_claude", session)
    for longest in (900, 50):
        run(repo, calib, reports(1), 1, deadline=time.time() + 100, task_timeout=longest)
    assert 90 < limits[0] <= 100 and limits[1] == 50


def test_a_faster_model_can_still_make_it(repo, calib, monkeypatch):
    Team(monkeypatch)
    learned(calib, "opus", 200)
    learned(calib, "haiku", 2000)
    r = execute(scan(repo), reports(1), parse_budget("2M"), calib, "", ["haiku", "opus"],
                deadline=time.time() + 60, **QUIET)
    assert [j["model"] for j in r["jobs"]] == ["haiku"]


def test_the_time_that_jobs_take_is_learned(repo, calib, monkeypatch):
    Team(monkeypatch, work=lambda *_: Result(True, 30_000, 0.1, "t", seconds=10.0))
    run(repo, calib, reports(1), 1)
    assert laststand.Calibration(calib.path).seconds("opus", 60_000) == pytest.approx(20)
    assert calib.seconds("haiku", 60_000) == pytest.approx(20)  # better than no idea


# ------------------------------------------------------------ the command line

def test_the_plan_says_how_long_it_takes_and_how_many_jobs_run_at_a_time(repo, capsys):
    assert laststand.main(["plan", str(repo), "-b", "2M"]) == 0
    many = capsys.readouterr().out
    assert laststand.main(["plan", str(repo), "-b", "2M", "-j", "1"]) == 0
    one = capsys.readouterr().out
    assert laststand.main(["plan", str(repo), "-b", "2M", "--mode", "conserve"]) == 0
    assert "min with up to 4 at a time\n" in many and "min, one at a time\n" in one
    assert "min, one at a time\n" in capsys.readouterr().out
    minutes = [float(out.split("in about ")[1].split(" min")[0]) for out in (many, one)]
    assert 0 < minutes[0] < minutes[1]


def test_a_plan_takes_at_least_as_long_as_its_longest_job(repo, capsys, monkeypatch):
    monkeypatch.setattr(laststand.Calibration, "seconds", lambda *_: 600.0)
    assert laststand.main(["plan", str(repo), "-b", "2M", "--only", "security"]) == 0
    assert "plan: 1 of 1 jobs" in (out := capsys.readouterr().out) and "in about 10 min with up to 4 at a time" in out


@pytest.mark.parametrize("number", ["0", "-1", "many"])
def test_a_number_of_jobs_that_makes_no_sense_is_refused(repo, capsys, number):
    assert laststand.main(["run", str(repo), "-b", "2M", "-j", number, "-y"]) == 2
    assert "--jobs" in capsys.readouterr().err


def test_there_is_news_of_a_session_only_once_in_a_while(monkeypatch):
    monkeypatch.setattr(laststand, "PROGRESS", 0.2)
    live = laststand.Live()
    assert live.news() == ""
    time.sleep(0.25)
    assert live.news() and live.news() == ""


def test_every_line_says_which_job_it_is_about(repo, calib, monkeypatch):
    monkeypatch.setattr(laststand, "PROGRESS", 0)
    said = []

    def job(folder, prompt, live):
        live.doing = f"Read {prompt}"
        assert until(lambda: any(f"last step: Read {prompt}" in line for line in said))
    Team(monkeypatch, 2, job)
    run(repo, calib, reports(2), 2, say=lambda text="": said.append(text))
    for n in (1, 2):
        about = [line for line in said if f"[{n}]" in line]
        assert about[0].startswith(f"[{n}] starts: read {n} (opus, about 20.0k tokens, ")
        assert f"last step: Read read {n}" in about[1]
        assert about[-1].startswith(f"  [{n}] ok: 20.0k tokens, $")


@pytest.mark.skipif(WINDOWS, reason="looks for a process by the number that the shell knows it by")
@pytest.mark.parametrize("ask, more", [("git", ()), ("git_top", (9,))])
def test_ctrl_c_while_nothing_is_being_run_ends_git_and_what_it_waits_for(repo, tmp_path, ask, more):
    """Such as a filter that hangs while the repository is being scanned."""
    child = tmp_path / "child"

    def press():
        until(lambda: child.exists() and child.read_text().strip())
        os.kill(os.getpid(), signal.SIGINT)  # to the main thread, which waits for git
    threading.Thread(target=press, daemon=True).start()
    began = time.monotonic()
    with pytest.raises(KeyboardInterrupt), laststand.stoppable():
        getattr(laststand, ask)(repo, *more, "-c", f"alias.stuck=!echo $$ > '{child}'; exec sleep 60", "stuck")
    assert time.monotonic() - began < 20
    assert until(lambda: subprocess.run(["ps", "-p", child.read_text().strip()], capture_output=True).returncode)


def test_a_run_does_without_the_folder_for_temporary_files(repo, calib, monkeypatch, tmp_path):
    """It can be full, or be cleaned up while a run is going on."""
    laststand.HOME.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "gone"))
    r = two(repo, calib, monkeypatch, first_line, last_line)
    assert "parked" not in str(statuses(r)) and r["stop"] == "all jobs done"
    assert sh(repo, "show", f"{r['branch']}:{ALPHA.as_posix()}").endswith("# last")


def test_a_git_that_cannot_be_started_has_failed(repo, monkeypatch):
    """There can be too many processes for a moment."""
    def full(*_, **__):
        raise BlockingIOError(11, "Resource temporarily unavailable")
    monkeypatch.setattr(laststand.subprocess, "Popen", full)
    assert laststand.git(repo, "status") == "" and laststand._git(repo, "branch", "x").returncode
    with pytest.raises(RuntimeError, match="git status failed: .*Resource temporarily unavailable"):
        laststand.git(repo, "status", check=True)


def test_a_git_that_has_ended_by_itself_is_not_said_to_be_broken_off(repo, monkeypatch):
    """However late it was: what it says is what the user has to know."""
    wait = subprocess.Popen.wait
    monkeypatch.setattr(subprocess.Popen, "wait", lambda self, timeout=None: wait(self))  # it ends within one step
    monkeypatch.setattr(laststand, "GRACE", 0)
    monkeypatch.setattr(laststand, "HURRY", [time.monotonic()])
    with pytest.raises(RuntimeError, match="'nonsense' is not a git command"):
        laststand.git(repo, "nonsense", check=True)
    assert len(laststand.HURRY) == 1


def test_a_git_that_fails_without_a_word_is_not_said_to_be_broken_off(repo):
    with pytest.raises(RuntimeError, match="git quiet failed: exit code 3$"):
        laststand.git(repo, "-c", "alias.quiet=!exit 3", "quiet", check=True)


@pytest.mark.skipif(WINDOWS, reason="nothing can ignore its end there")
def test_nothing_is_left_behind_by_a_git_that_is_broken_off(repo, monkeypatch, tmp_path):
    """Neither its lock, which would keep the user from committing, nor a filter that does not listen."""
    child = tmp_path / "child"
    write(repo, ".gitattributes", "*.py filter=deaf\n")
    write(repo, "new.py")
    monkeypatch.setattr(laststand, "HURRY", [time.monotonic()] * 12)
    laststand.git(repo, "-c", f"filter.deaf.clean=trap '' TERM; echo $$ > '{child}'; sleep 60", "add", "new.py")
    assert not (repo / ".git" / "index.lock").exists()
    assert until(lambda: subprocess.run(["ps", "-p", child.read_text().strip()], capture_output=True).returncode)


def test_what_git_has_started_can_outlive_it(repo):
    """Such as a filter that hangs, on Windows: ending git does not always end that one, and it holds git's output."""
    began = time.monotonic()
    laststand.git(repo, "-c", "alias.leave=!sleep 15 &", "leave", check=True)
    assert time.monotonic() - began < 10


@pytest.mark.skipif(WINDOWS, reason="process groups are a POSIX idea")
def test_ctrl_c_does_not_reach_git(repo):
    """In a terminal it goes to the whole group. git would drop a commit that it has half done."""
    group = laststand.git(repo, "-c", "alias.group=!ps -o pgid= -p $$", "group")
    assert int(group) != os.getpgrp()
