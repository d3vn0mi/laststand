"""Jobs run in a working copy of their own. Whatever they do there, the user's checkout stays as it is."""
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import laststand
from conftest import (
    QUIET,
    UNTESTED,
    clean,
    ctrl_c,
    kept_files,
    make_files,
    make_messy,
    only_checkout,
    patch_of,
    picture,
    records,
    sh,
    todo_jobs,
    write,
    writer_stub,
)
from laststand import WINDOWS, Result, build_tasks, execute, parse_budget, scan


def use(monkeypatch, behave, then=lambda live: Result(True, 40_000, 0.2, "done")):
    """Let `behave(folder, prompt)` play every job. What it returns is the job's result. None: what `then` says,
    and that is that it went well."""
    def stub(prompt, cwd, *a, live, **k):
        return behave(Path(cwd), prompt) or then(live)
    monkeypatch.setattr(laststand, "run_claude", stub)


def run(repo, calib, jobs=todo_jobs, budget="1M"):
    s = scan(repo)
    return execute(s, jobs(s), parse_budget(budget), calib, "", ["opus"], **QUIET)


def titles(repo):
    return [t.title for t in build_tasks(scan(repo))]


# ------------------------------------------------------------ the checkout

def wreck(folder):
    """The worst that a job can do to the folder it is given."""
    for f in list(folder.rglob("*")):
        if f.is_file() and f.name != ".git":
            f.write_text("overwritten\n") if f.suffix == ".py" else f.unlink()
    (folder / "new.py").write_text("x = 1\n")


@pytest.mark.parametrize("ending", ["ok", "failed", "outage", "crash", "interrupt"])
def test_a_run_does_not_touch_the_checkout_however_it_ends(repo, calib, monkeypatch, ending):
    make_messy(repo)
    before = picture(repo)

    def job(folder, prompt):
        wreck(folder)
        if ending == "crash":
            raise ValueError("boom")
        if ending != "interrupt":
            return Result(ending == "ok", 40_000, 0.2, "t", error=ending, outage=ending == "outage")
    use(monkeypatch, job, then=ctrl_c)
    if ending == "crash":
        with pytest.raises(ValueError):
            run(repo, calib, build_tasks)
    else:
        run(repo, calib, build_tasks)
    assert picture(repo) == before and only_checkout(repo)
    [r] = records(repo)
    edits = [j for j in r["jobs"] if laststand.KINDS[j["kind"]].write]
    if ending == "ok":  # and the work is on a branch
        assert len(edits) > 3 and all(j["status"].startswith("ok") for j in edits)
        assert "new.py" in sh(repo, "ls-tree", "-r", "--name-only", r["branch"])
    else:  # and nothing that was changed is lost
        assert r["branch"] == "" and "new.py" in patch_of(r, edits[0])


def test_a_mock_run_leaves_the_repository_alone(repo):
    make_messy(repo)
    before = picture(repo)
    assert laststand.main(["run", str(repo), "-b", "2M", "--executor", "mock", "-y"]) == 0
    assert picture(repo) == before


@pytest.mark.skipif(sys.platform == "win32", reason="needs the right to create symlinks")
def test_a_repository_cannot_choose_where_a_run_writes(repo, tmp_path):
    """0.1.0 kept its files in the repository, which could turn them into links to any file of the user's."""
    victim = tmp_path / "bashrc"
    victim.write_text("mine\n")
    (repo / ".laststand").symlink_to(tmp_path)
    (tmp_path / "out").symlink_to(victim)
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "links")
    before = sorted(tmp_path.iterdir())
    assert laststand.main(["run", str(repo), "-b", "2M", "--executor", "mock", "-y"]) == 0
    assert victim.read_text() == "mine\n" and set(tmp_path.iterdir()) - set(before) == {tmp_path / "home"}


# ------------------------------------------------------------ what a job sees

def test_a_job_sees_the_last_commit_and_nothing_else(repo, calib, monkeypatch):
    make_messy(repo)
    seen = {}

    def look(folder, prompt):
        seen.update({f.relative_to(folder).as_posix(): f.read_text() for f in folder.rglob("*") if f.is_file()})
    use(monkeypatch, look)
    run(repo, calib)
    seen.pop(".git")
    assert set(seen) == set(sh(repo, "ls-tree", "-r", "--name-only", "HEAD").splitlines())
    assert seen["config.py"] == "HOST = 'prod'\n" and seen["staged.py"] == "x = 1\n" and "old.py" in seen


def test_the_next_job_sees_finished_work_but_not_failed_work(repo, calib, monkeypatch):
    seen = []

    def job(folder, prompt):
        n = len(seen)
        seen.append({f.name for f in folder.glob("step*")} | {f.name for f in folder.glob("trash/*")})
        (folder / f"step{n}").write_text("x\n")
        (folder / ".gitignore").write_text("trash/\n")
        (folder / "trash").mkdir()
        (folder / "trash" / f"left{n}").write_text("x\n")
        return Result(n != 1, 1000, 0.01, "t", error="boom")
    use(monkeypatch, job)
    run(repo, calib, lambda s: [t for t in build_tasks(s) if t.write][:3])
    assert seen == [set(), {"step0"}, {"step0"}]


def test_a_review_sees_the_files_without_the_work_of_other_jobs(repo, calib, monkeypatch):
    seen = {}

    def job(folder, prompt):
        kind = "review" if "Code-review" in prompt else "edit"
        seen[kind] = (folder / "w.py").exists() or seen.get(kind, False)
        (folder / "w.py").write_text(f"{len(seen)}\n")
    use(monkeypatch, job)
    run(repo, calib, lambda s: [t for t in build_tasks(s) if t.write or t.kind == "review"], budget="3M")
    assert seen == {"edit": True, "review": False}


def test_what_a_report_job_changes_goes_nowhere(repo, calib, monkeypatch):
    before = picture(repo)
    use(monkeypatch, lambda folder, prompt: wreck(folder))
    r = run(repo, calib, lambda s: [t for t in build_tasks(s) if t.kind == "security"])
    assert r["jobs"][0]["status"] == "ok" and r["branch"] == "" and picture(repo) == before


def test_a_job_that_stops_ignoring_private_files_cannot_deliver_them(repo, calib, monkeypatch):
    make_messy(repo)
    use(monkeypatch, lambda folder, prompt: (folder / ".gitignore").unlink())
    r = run(repo, calib)
    delivered = sh(repo, "ls-tree", "-r", "--name-only", r["branch"]).splitlines()
    assert r["jobs"][0]["status"] == UNTESTED and not {"key.local", "private/data.txt"} & set(delivered)


# ------------------------------------------------------------ what git does not take

@pytest.fixture
def with_submodule(repo, tmp_path):
    """The sample repository with another one in its folder `lib`."""
    library = make_files(tmp_path / "library")
    sh(library, "init", "-q", "-b", "main")
    sh(library, "add", "-A")
    sh(library, "commit", "-q", "-m", "init")
    sh(repo, "-c", "protocol.file.allow=always", "submodule", "--quiet", "add", library.as_uri(), "lib")
    sh(repo, "commit", "-q", "-m", "with a library")
    return repo


def two_edits(s):
    return [t for t in build_tasks(s) if t.write][:2]


def test_ignored_files_that_a_job_wrote_are_kept_beside_the_commit(repo, calib, monkeypatch):
    def job(folder, prompt):
        write(folder, ".gitignore", "local/\n")
        write(folder, "local/a/settings.ini")
        write(folder, "made.py")
    use(monkeypatch, job)
    r = run(repo, calib)
    [j] = r["jobs"]
    assert kept_files(r, j) == {"local/a/settings.ini": "work that was paid for\n"}
    assert j["status"] == (f"{UNTESTED} (kept in out/{r['stamp']}-{j['id']}, because git does not take it: "
                           "local/a/settings.ini)")
    assert "made.py" in sh(repo, "ls-tree", "--name-only", r["branch"])
    assert not list(laststand.state_dir(repo).glob("out/*.patch"))  # what is in the commit needs no patch


def test_changes_that_cannot_be_saved_are_reported_and_do_not_end_the_run(repo, calib, monkeypatch):
    def full(*_, **__):
        raise OSError(28, "No space left on device")

    def job(folder, prompt):
        write(folder, ".gitignore", "local/\n")
        write(folder, "local/settings.ini")
    monkeypatch.setattr(laststand.shutil, "copyfile", full)
    use(monkeypatch, job)
    r = run(repo, calib, two_edits)
    assert len(r["jobs"]) == 2 and all("No space left on device" in j["status"] for j in r["jobs"])


def test_work_in_the_folder_of_a_submodule_is_kept_and_hidden_from_the_next_job(with_submodule, calib, monkeypatch):
    """git neither commits it nor cleans it up."""
    seen = []

    def job(folder, prompt):
        seen.append([f.name for f in (folder / "lib").iterdir()])
        write(folder, "lib/docs/guide.md")
    use(monkeypatch, job)
    r = run(with_submodule, calib, two_edits)
    assert seen == [[], []] and r["branch"] == ""
    for j in r["jobs"]:
        assert j["status"].startswith("ok (nothing to commit) (kept in out/") and "lib/docs/guide.md" in j["status"]
        assert kept_files(r, j) == {"lib/docs/guide.md": "work that was paid for\n"}


def test_work_that_git_refuses_is_kept(repo, calib, monkeypatch):
    """For example a file that is not in the encoding that the repository asks for."""
    write(repo, ".gitattributes", "*.ps1 text working-tree-encoding=UTF-16\n")
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "attributes")

    def job(folder, prompt):
        write(folder, "setup.ps1")
        write(folder, "src/alpha.py")
        (folder / "notes.txt").unlink()
    use(monkeypatch, job)
    r = run(repo, calib, two_edits)
    [j] = r["jobs"]  # the next one would fail in the same way
    assert j["status"].startswith("parked: git add failed: ") and "setup.ps1" in j["status"]
    assert set(kept_files(r, j)) == {"setup.ps1", "src/alpha.py"} and only_checkout(repo)


def test_work_is_kept_even_if_git_cannot_make_a_patch_of_it(repo, tmp_path):
    """In a partial clone, the old version of a file can be missing."""
    old, base = sh(repo, "rev-parse", "HEAD:tests/test_beta.py"), sh(repo, "rev-parse", "HEAD")
    sh(repo, "sparse-checkout", "set", "src")
    lost = repo / ".git" / "objects" / old[:2] / old[2:]
    lost.chmod(0o600)  # Windows does not delete what is write-protected
    lost.unlink()
    copy = laststand.Worktree(repo, tmp_path / "work", base)
    for name in ("tests/test_beta.py", "src/new.py"):
        write(copy.path, name)
    said = copy.keep(tmp_path / "out", landed=False)
    assert "could be saved" not in said and not (tmp_path / "out.patch").exists()
    assert {f.name for f in (tmp_path / "out").rglob("*.py")} == {"test_beta.py", "new.py"}


@pytest.mark.skipif(WINDOWS, reason="has no such names")
def test_files_with_odd_names_are_kept_and_named_in_one_line(repo, tmp_path):
    base = sh(repo, "rev-parse", "HEAD")
    copy = laststand.Worktree(repo, tmp_path / "work", base)
    write(copy.path, ".gitignore", "*.local\n")
    write(copy.path, " a.local")
    write(copy.path, "b\n  $0.00  all is well.local")
    said = copy.keep(tmp_path / "out", landed=False)
    assert {f.name for f in (tmp_path / "out").iterdir()} == {" a.local", "b\n  $0.00  all is well.local"}
    assert "\n" not in said


@pytest.mark.parametrize("settings", [{"core.autocrlf": "true", "core.safecrlf": "true"},
                                      {"submodule.recurse": "true"}])
def test_settings_of_the_users_do_not_keep_work_from_being_committed(with_submodule, calib, monkeypatch, settings):
    for name, value in settings.items():
        sh(with_submodule, "config", name, value)
    use(monkeypatch, lambda folder, prompt: write(folder, "made.py", "x = 1\ny = 2\n"))
    r = run(with_submodule, calib)
    assert [j["status"] for j in r["jobs"]] == [UNTESTED]


@pytest.mark.parametrize("yes", ["true", "1"])
def test_in_a_sparse_checkout_work_is_committed_wherever_it_is(repo, calib, monkeypatch, yes):
    sh(repo, "sparse-checkout", "set", "src")
    sh(repo, "config", "--worktree", "core.sparseCheckout", yes)

    def job(folder, prompt):
        assert (folder / "src" / "alpha.py").exists() and not (folder / "tests").exists()
        write(folder, "tests/test_alpha.py")
        write(folder, "src/new.py")
    use(monkeypatch, job)
    before = picture(repo)
    r = run(repo, calib)
    assert r["jobs"][0]["status"] == UNTESTED and picture(repo) == before
    delivered = sh(repo, "ls-tree", "-r", "--name-only", r["branch"]).splitlines()
    assert {"tests/test_alpha.py", "tests/test_beta.py", "src/new.py"} <= set(delivered)


def test_what_a_sparse_checkout_leaves_out_still_exists(repo):
    write(repo, ".github/workflows/ci.yml", "on: push\n")
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "ci")
    before = titles(repo)
    assert "Write tests for src/alpha.py" in before
    assert not {"Write tests for src/beta.py", "Add CI workflow"} & set(before)
    sh(repo, "sparse-checkout", "set", "src")
    assert not (repo / "tests").exists() and titles(repo) == before


# ------------------------------------------------------------ what jobs are made for

def test_files_with_uncommitted_changes_are_nobodys_target(repo):
    assert any("src/beta.py" in t for t in titles(repo)) and "Write README" in titles(repo)
    (repo / "src" / "beta.py").write_text((repo / "src" / "beta.py").read_text() + "# TODO mine\n")
    (repo / "src" / "gamma.py").write_text((repo / "src" / "beta.py").read_text())  # not committed yet
    (repo / "README.md").write_text("a draft\n")
    jobs = titles(repo)
    assert any("src/alpha.py" in t for t in jobs) and "Review uncommitted changes" in jobs
    assert not any("beta" in t or "gamma" in t or "README" in t for t in jobs)


def review_prompt(repo):
    return next(t.prompt for t in build_tasks(scan(repo)) if t.kind == "review")


def test_git_never_deletes_what_is_in_a_copy(repo, calib, monkeypatch):
    """It would follow a link that something outside of our reach puts in the place of a folder meanwhile."""
    real = laststand._git

    def watched(root, *args, **env):
        if args[:2] == ("worktree", "remove") and not laststand.WINDOWS:
            assert not Path(args[-1]).exists()
        return real(root, *args, **env)
    monkeypatch.setattr(laststand, "_git", watched)
    monkeypatch.setattr(laststand, "run_claude", writer_stub)
    run(repo, calib)
    assert only_checkout(repo)


def test_folders_that_are_too_deep_do_not_cost_the_report(repo, calib, monkeypatch):
    def too_deep(*args, **options):
        raise RecursionError
    monkeypatch.setattr(laststand.shutil, "rmtree", too_deep)
    monkeypatch.setattr(laststand, "run_claude", writer_stub)
    assert run(repo, calib)["exit"] == 0
    [r] = records(repo)
    assert r["jobs"]


def test_the_review_of_recent_commits_only_gets_the_name_of_a_huge_file(repo):
    """git needs ten seconds to compare two versions of a data file of 60 MB, and nobody could review that."""
    for text in ("[]\n", "{}\n"):
        (repo / "data.json").write_text(text * 1_800_000)
        sh(repo, "add", "-A")
        sh(repo, "commit", "-q", "-m", "data")
    prompt = review_prompt(repo)
    assert "Binary files a/data.json and b/data.json differ" in prompt and "+{}" not in prompt


@pytest.mark.parametrize("committed", [True, False])
def test_a_review_knows_that_its_diff_was_cut(repo, monkeypatch, committed):
    """A model takes what it sees for all there is, and its report would not say that nobody has seen the rest."""
    (repo / "src/beta.py").write_text("x = 1\n" * 1000)
    if committed:
        sh(repo, "commit", "-q", "-a", "-m", "long")
    whole = review_prompt(repo)
    assert whole.count("+x = 1") == 1000 and "is missing" not in whole
    monkeypatch.setattr(laststand, "DIFF_LIMIT", 500)
    cut = review_prompt(repo)
    assert cut.count("+x = 1") < 100
    assert "The rest is missing, because it is too long. Begin your report by saying which part you have seen." in cut


def test_a_change_right_after_the_last_commit_is_reviewed(repo):
    """git goes by the size and the time of a file, unless its own notes are not any newer."""
    sh(repo, "config", "core.trustctime", "false")  # that one cannot be set here, and is another second now and then
    for text in ("x = 1\n", "x = 2\n"):
        (repo / "src/beta.py").write_text(text)
        os.utime(repo / "src/beta.py", (1_700_000_000, 1_700_000_000))
        if text == "x = 1\n":
            sh(repo, "commit", "-q", "-am", "one")
    os.utime(repo / ".git/index", (1_700_000_000, 1_700_000_000))
    assert "+x = 2" in review_prompt(repo)


def test_the_review_of_uncommitted_changes_has_new_files_but_no_secrets(repo):
    make_messy(repo)
    (repo / ".env").write_text("TOKEN=hunter2\n")
    before = picture(repo)
    prompt = review_prompt(repo)
    assert all(text in prompt for text in ("staged, then changed", "x = 'changed'", "x = 'new'", "old.py"))
    assert "hunter2" not in prompt and "ignored\n" not in prompt
    assert "in the state before these changes" in prompt and picture(repo) == before


def test_a_repository_told_not_to_show_new_files_does_not_get_them_read(repo):
    """Such as one in the home folder, where every private file is a new file."""
    sh(repo, "config", "status.showUntrackedFiles", "no")
    (repo / "diary.txt").write_text("dear diary\n")
    assert scan(repo).dirty == set() and "dear diary" not in review_prompt(repo)
    (repo / "notes.txt").write_text("changed\n")
    assert scan(repo).dirty == {"notes.txt"} and "dear diary" not in review_prompt(repo)


def test_the_plan_says_that_uncommitted_work_is_left_alone(repo, capsys):
    (repo / "src" / "beta.py").write_text("x = 1\n")
    assert laststand.main(["plan", str(repo), "-b", "2M"]) == 0
    assert "They do not see your uncommitted changes in 1 file, and leave them alone" in capsys.readouterr().out


# ------------------------------------------------------------ the branch and the patches

def test_a_patch_of_failed_work_can_be_applied(repo, calib, monkeypatch):
    def job(folder, prompt):
        (folder / "src" / "alpha.py").write_text("half done\n")
        (folder / "logo.bin").write_bytes(bytes(range(256)))
        return Result(False, 40_000, 0.2, error="boom")
    use(monkeypatch, job)
    r = run(repo, calib)
    status = r["jobs"][0]["status"]
    assert status.startswith("failed: boom (its changes: out/") and r["value"] == 0
    assert sh(repo, "branch", "--list", "laststand*") == ""
    sh(repo, "apply", str(Path(r["report"]).parent / status.split("its changes: ")[1].rstrip(")")))
    assert (repo / "src" / "alpha.py").read_text() == "half done\n"
    assert (repo / "logo.bin").read_bytes() == bytes(range(256))


def test_an_interrupted_job_is_charged_and_its_changes_are_kept(repo, calib, monkeypatch):
    def job(folder, prompt):
        (folder / "src" / "alpha.py").write_text("half done\n")
    use(monkeypatch, job, then=ctrl_c)
    r = run(repo, calib)
    [j] = r["jobs"]
    assert r["stop"] == "interrupted" and r["exit"] == 130 and r["spent"] > 0 and r["value"] == 0
    assert j["status"].startswith("failed: interrupted (spend unknown, its cap is booked) (its changes: out/")
    assert "half done" in patch_of(r, j)


def test_a_crash_is_reported_before_it_is_raised(repo, calib, monkeypatch):
    def job(folder, prompt):
        raise ValueError("boom")
    use(monkeypatch, job)
    with pytest.raises(ValueError):
        run(repo, calib)
    assert records(repo)[0]["stop"] == "crashed: ValueError: boom"


def test_the_branch_can_be_checked_out_while_the_run_goes_on(repo, calib, monkeypatch):
    def job(folder, prompt):
        name = f"{len(list(folder.glob('step*')))}"
        if name == "1":
            sh(repo, "checkout", "-q", sh(repo, "branch", "--list", "laststand/*", "--format=%(refname:short)"))
        (folder / f"step{name}").write_text("x\n")
    use(monkeypatch, job)
    r = run(repo, calib, lambda s: [t for t in build_tasks(s) if t.write][:3])
    assert [j["status"] for j in r["jobs"]] == [UNTESTED] * 3
    assert sh(repo, "rev-parse", "--abbrev-ref", "HEAD") == f"laststand/{r['stamp']}" and clean(repo)
    assert r["branch"] == f"laststand-{r['stamp']}"  # git does not move a branch that somebody has checked out
    assert {"step0", "step1", "step2"} <= set(sh(repo, "ls-tree", "--name-only", r["branch"]).splitlines())


def test_a_commit_of_the_users_on_the_branch_is_not_dropped(repo, calib, monkeypatch):
    """They look at the first result while the run goes on, correct it there, and go back to their own branch."""
    def job(folder, prompt):
        n = len(list(folder.glob("step*")))
        if n == 1:
            sh(repo, "checkout", "-q", sh(repo, "branch", "--list", "laststand/*", "--format=%(refname:short)"))
            write(repo, "correction.py")
            sh(repo, "add", "-A")
            sh(repo, "commit", "-q", "-m", "mine")
            sh(repo, "checkout", "-q", "main")
        write(folder, f"step{n}")
    use(monkeypatch, job)
    r = run(repo, calib, lambda s: [t for t in build_tasks(s) if t.write][:3])
    assert [j["status"] for j in r["jobs"]] == [UNTESTED] * 3
    assert "correction.py" in sh(repo, "ls-tree", "--name-only", f"laststand/{r['stamp']}")
    assert {"step0", "step1", "step2"} <= set(sh(repo, "ls-tree", "--name-only", r["branch"]).splitlines())


@pytest.mark.parametrize("folder_is_left", [True, False])
@pytest.mark.parametrize("locked", [True, False])  # as it stays if a run ends while git still makes the copy
def test_what_is_left_of_an_earlier_run_is_no_obstacle(repo, calib, monkeypatch, locked, folder_is_left):
    left = laststand.state_dir(repo) / "work" / "1"
    sh(repo, "worktree", "add", "-q", "--detach", *(["--lock"] if locked else []), str(left))
    if not folder_is_left:
        laststand.shutil.rmtree(left)
    monkeypatch.setattr(laststand, "run_claude", writer_stub)
    for _ in range(2):
        assert run(repo, calib)["jobs"][0]["status"] == UNTESTED and only_checkout(repo)


def test_git_makes_or_deletes_one_copy_at_a_time(repo, tmp_path, monkeypatch):
    """A run does that in two threads: for the jobs, and for the tests."""
    at_work, together, real = [], [], laststand._git

    def git(root, *args, **how):
        if args[0] != "worktree":
            return real(root, *args, **how)
        at_work.append(args)
        time.sleep(0.02)
        together.append(len(at_work))
        try:
            return real(root, *args, **how)
        finally:
            at_work.remove(args)
    monkeypatch.setattr(laststand, "_git", git)

    def make_and_delete(name):
        laststand.drop_worktree(repo, laststand.Worktree(repo, tmp_path / name, "HEAD").path)
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(make_and_delete, "abcd"))
    assert max(together) == 1 and len(together) >= 8 and only_checkout(repo)


def test_a_run_can_start_in_a_worktree_of_the_users(repo, tmp_path, calib, monkeypatch):
    mine = tmp_path / "mine"
    sh(repo, "worktree", "add", "-q", "-b", "topic", str(mine))
    assert laststand.state_dir(mine) == laststand.state_dir(repo) == laststand.state_dir(repo / "src")  # so: one lock
    monkeypatch.setattr(laststand, "run_claude", writer_stub)
    r = run(mine, calib)
    assert r["jobs"][0]["status"] == UNTESTED and clean(mine) and clean(repo)
    assert sh(mine, "rev-parse", "--abbrev-ref", "HEAD") == "topic"
    assert len(sh(repo, "worktree", "list").splitlines()) == 2  # theirs is still there, ours is gone


def test_a_folder_that_was_never_committed_gets_reports_only(repo, calib):
    fresh = repo / "fresh"
    fresh.mkdir()
    (fresh / "app.py").write_text("def f():\n    return 1\n" * 30)
    s = scan(fresh)
    assert not s.is_git and [f.path for f in s.files] == ["app.py"]


def test_git_that_fails_is_not_taken_for_a_clean_checkout(repo, capsys):
    (repo / ".git" / "index").write_bytes(b"garbage")
    assert laststand.main(["plan", str(repo), "-b", "2M"]) == 2
    assert "error: git status failed" in capsys.readouterr().err


def test_without_git_no_editing_job_ever_starts(plain, calib, monkeypatch):
    """There is no copy to work in: it would edit the user's own files."""
    use(monkeypatch, lambda folder, prompt: pytest.fail("an editing job was started"))
    s = scan(plain)
    r = execute(s, todo_jobs(s), parse_budget("1M"), calib, "", ["opus"], **QUIET)
    assert todo_jobs(s) and r["jobs"] == []


def test_a_run_that_git_ends_still_says_where_its_work_is(repo, monkeypatch, capsys):
    """A lock that nobody will ever remove: git refuses to go on in this copy."""
    def job(prompt, cwd, model, write, *_, **__):
        if write and not (Path(cwd) / "made.py").exists():
            (Path(cwd) / "made.py").write_text("x = 1\n")
        elif not write:
            Path(sh(cwd, "rev-parse", "--absolute-git-dir"), "index.lock").write_text("")
        return Result(True, 1000, 0.01, "t")
    monkeypatch.setattr(laststand, "run_claude", job)
    assert laststand.main(["run", str(repo), "-b", "2M", "-w", "make it", "-t", "read it", "-y", "-j", "1"]) == 1
    out = capsys.readouterr().out
    [r] = records(repo)
    assert "\nstopped: git reset failed: " in out and r["stop"].startswith("stopped: git reset failed: ")
    assert f"\nchanges: on branch {r['branch']}, " in out
    assert "made.py" in sh(repo, "ls-tree", "--name-only", r["branch"])
    assert [j["title"] for j in r["jobs"]] == ["make it", "read it"]  # the next one never got to start
    assert set(titles(repo)) == set(r["skipped"])
    assert "\nreport: " in out and clean(repo)


def test_files_of_the_checkout_are_never_taken_for_those_of_git(tmp_path):
    """Settings that name programs could be in there. So if git does not say where its own files are, that is it."""
    write(tmp_path / "worktrees/evil", "gitdir", str(tmp_path / "work/1/.git"))
    (tmp_path / "work/1").mkdir(parents=True)
    with pytest.raises(RuntimeError, match="not a git repository"):
        laststand.gitdir_of(tmp_path, tmp_path / "work/1")
