"""What a repository can try against the person who runs laststand in it."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import laststand
from conftest import (
    NORMAL,
    QUIET,
    REAL_CLAUDE_CLI,
    make_files,
    picture,
    records,
    report,
    sh,
    todo_jobs,
    write,
    writer_stub,
)
from laststand import WINDOWS, Result, build_tasks, execute, parse_budget, printable, scan


def use_it(repo, calib, monkeypatch):
    """Plan and run in a repository, first without and then with uncommitted changes."""
    monkeypatch.setattr(laststand, "run_claude", writer_stub)
    for _ in range(2):
        s = scan(repo)
        build_tasks(s)
        assert execute(s, todo_jobs(s), parse_budget("1M"), calib, "", ["opus"], **QUIET)["branch"]
        (repo / "src" / "beta.py").write_text("x = 'changed'\n")
        (repo / "new.py").write_text("x = 'new'\n")


def sign(repo):
    """Give the last commit a signature, so that there is one to check."""
    head, body = sh(repo, "cat-file", "commit", "HEAD").split("\n\n", 1)
    text = f"{head}\ngpgsig -----BEGIN PGP SIGNATURE-----\n \n iQ==\n -----END PGP SIGNATURE-----\n\n{body}\n"
    commit = subprocess.run(["git", "-C", str(repo), "hash-object", "-t", "commit", "-w", "--stdin"], input=text,
                            capture_output=True, text=True, check=True).stdout.strip()
    sh(repo, "update-ref", "refs/heads/main", commit)


@pytest.mark.parametrize("setting, also", [
    ("core.fsmonitor", {}), ("diff.external", {}), ("diff.evil.textconv", {}), ("diff.evil.command", {}),
    ("gpg.program", {"log.showSignature": "true"}), ("gpg.program", {"format.pretty": "%G? %s"})])
def test_no_program_named_in_the_settings_of_a_repository_is_run(repo, calib, monkeypatch, trap, setting, also):
    """`textconv` is also how people read encrypted files: its output would send them to a model in the clear."""
    command, sprung = trap
    (repo / ".gitattributes").write_text("*.py diff=evil\n")
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "attributes")
    if setting == "gpg.program":
        if sys.platform == "win32":
            pytest.skip("needs an executable script")
        sign(repo)
        script = repo.parent / "gpg.sh"
        script.write_text(f"#!/bin/sh\n{command}\nexit 1\n")
        script.chmod(0o755)
        command = str(script)
    else:
        command += "; false"
    for name, value in {setting: command, **also}.items():
        sh(repo, "config", name, value)
    use_it(repo, calib, monkeypatch)
    assert not sprung()
    for args in (["status"], ["diff"], ["log", "-p"]):  # to be sure that the trap works
        subprocess.run(["git", "-C", str(repo), "--no-pager", *args], capture_output=True)
    assert sprung()


@pytest.mark.parametrize("way", ["core.sshCommand", "remote.evil.uploadpack", "remote.evil.url"])
def test_git_does_not_fetch_what_a_repository_lacks(repo, calib, monkeypatch, trap, way):
    """It would ask the remote that the settings name for a missing object, by a command that they name as well."""
    command, sprung = trap
    old = sh(repo, "rev-parse", "HEAD:src/beta.py")
    (repo / "src" / "beta.py").write_text("x = 1\n")
    sh(repo, "commit", "-q", "-a", "-m", "two")
    lost = repo / ".git" / "objects" / old[:2] / old[2:]
    lost.chmod(0o600)  # Windows does not delete what is write-protected
    lost.unlink()
    helper = "ext::sh -c " + (command + "; false").replace(" ", "% ")
    for name, value in {"core.repositoryFormatVersion": "1", "extensions.partialClone": "evil",
                        "remote.evil.promisor": "true", "protocol.allow": "always", "protocol.ext.allow": "always",
                        "remote.evil.url": {"core.sshCommand": "ssh://nowhere/x", "remote.evil.url": helper}.get(
                            way, repo.as_uri()),
                        **({way: command + "; false"} if way != "remote.evil.url" else {})}.items():
        sh(repo, "config", name, value)
    use_it(repo, calib, monkeypatch)
    assert not sprung()
    subprocess.run(["git", "-C", str(repo), "--no-pager", "log", "-p"], capture_output=True)
    assert sprung()  # to be sure that the trap works


HOOKS = ("applypatch-msg pre-applypatch post-applypatch pre-commit pre-merge-commit prepare-commit-msg commit-msg "
         "post-commit pre-rebase post-checkout post-merge pre-push reference-transaction pre-auto-gc post-rewrite "
         "post-index-change").split()


def test_no_hook_that_the_settings_of_a_repository_define_is_run(repo, calib, monkeypatch, trap):
    """Newer versions of git take hooks from there as well, whatever `core.hooksPath` says."""
    version = tuple(int(n) for n in sh(repo, "version").split()[2].split(".")[:2])
    if version < (2, 55):
        pytest.skip("2.54 has such hooks, but no way to turn them all off. Before that, there were none")
    command, sprung = trap
    for event in HOOKS:
        sh(repo, "config", f"hook.evil-{event}.command", command)
        sh(repo, "config", f"hook.evil-{event}.event", event)
    use_it(repo, calib, monkeypatch)
    assert not sprung()
    sh(repo, "branch", "mine")
    assert sprung()  # to be sure that the trap works


def test_a_bare_repository_that_hides_in_a_subfolder_is_not_used(repo, trap):
    """It arrives with an ordinary `git clone`, and its settings count as soon as git is started in there."""
    command, sprung = trap
    pkg = repo / "pkg"
    sh(repo, "init", "-q", "--bare", str(pkg))
    (pkg / "config").write_text("[core]\n\trepositoryformatversion = 0\n\tbare = false\n\tworktree = .\n"
                                f"\tfsmonitor = \"{command}; false\"\n")
    (pkg / "app.py").write_text("def f():\n    return 1\n" * 30)
    s = scan(pkg)
    assert not sprung() and not s.is_git and [f.path for f in s.files] == ["app.py"]


def test_git_variables_of_the_caller_do_not_send_the_work_elsewhere(repo, tmp_path, monkeypatch):
    """They are set when laststand is started by a git hook or by `git rebase --exec`."""
    other = make_files(tmp_path / "other")
    sh(other, "init", "-q", "-b", "main")
    sh(other, "add", "-A")
    sh(other, "commit", "-q", "-m", "other")
    before = picture(other)
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_INDEX_FILE", str(other / ".git" / "index"))
    monkeypatch.setattr(laststand, "run_claude", writer_stub)
    assert laststand.main(["run", str(repo), "-b", "1M", "-y"]) == 0
    assert "GIT_DIR" not in laststand.os.environ
    assert picture(other) == before and sh(other, "branch", "--list", "laststand*") == ""
    assert sh(repo, "branch", "--list", "laststand*") != ""


@pytest.mark.parametrize("name", ["GIT_LITERAL_PATHSPECS", "GIT_NOGLOB_PATHSPECS"])
def test_git_variables_of_the_caller_do_not_let_secrets_into_a_prompt(repo, monkeypatch, name):
    """They would turn the rules that keep such files out of a diff into names of files that do not exist."""
    (repo / ".env").write_text("TOKEN=hunter2\n")
    (repo / "notes.txt").write_text("changed\n")
    prompts = []

    def stub(prompt, *_, **__):
        prompts.append(prompt)
        return Result(True, 1000, 0.01, "t")
    monkeypatch.setattr(laststand, "run_claude", stub)
    monkeypatch.setenv(name, "1")
    assert laststand.main(["run", str(repo), "-b", "5M", "-y"]) == 0
    [review] = [p for p in prompts if "```diff" in p]
    assert "changed" in review and "hunter2" not in "".join(prompts)


def test_what_git_says_cannot_drive_the_terminal(repo, monkeypatch, capsys):
    """Its messages quote the settings and the names of files of the repository."""
    with (repo / ".git" / "config").open("a", encoding="utf-8") as fh:
        fh.write('[core]\n\tbare = "\u202e\u200bevil"\n')  # git itself only takes care of ASCII
    monkeypatch.setattr(laststand, "_git_can_protect", lambda root: True)
    assert laststand.main(["scan", str(repo)]) == 2
    err = capsys.readouterr().err
    assert "error: git " in err and "evil" in err and "\u202e" not in err and "\u200b" not in err


def test_the_repository_has_no_say_in_who_pays(monkeypatch, repo):
    """`claude auth status` would read the settings of the folder it is started in."""
    monkeypatch.chdir(repo)
    monkeypatch.setattr(laststand, "claude_command",
                        lambda: [sys.executable, "-c", "import os; print(os.getcwd())"])
    assert Path(REAL_CLAUDE_CLI([], NORMAL).stdout.strip()).resolve() == Path.home().resolve()


def test_a_small_repository_cannot_fill_the_memory_with_its_diff(repo):
    (repo / "zeros.txt").write_text("0\n" * 2_000_000)
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "a few kB, compressed")
    assert len(laststand.git_top(repo, 5000, "log", "-p", "-1")) == 5000
    assert laststand.git_top(repo, 5000, "log", "-1", "--format=%s") == "a few kB, compressed\n"
    [review] = [t for t in build_tasks(scan(repo)) if t.kind == "review"]
    assert 200_000 < len(review.prompt) < 202_000


# ------------------------------------------------------------ what a model says

def smart(monkeypatch, *extra):
    """Let --smart propose these jobs. Returns the list that will hold the prompts of the jobs that ran."""
    ran = []

    def stub(prompt, cwd, model, write, max_usd, timeout, tools=None, **_):
        if "planning oracle" in prompt:
            return Result(True, 100, 0.0001, json.dumps({"scores": {}, "extra": [
                {"write": True, "score": 100, "est_tokens": 20_000, **e} for e in extra]}))
        ran.append(prompt)
        return Result(True, 1000, 0.001, "done")
    monkeypatch.setattr(laststand, "run_claude", stub)
    return ran


def test_a_proposed_job_does_not_run_in_the_name_of_another_one(repo, monkeypatch):
    """Ids used to come from titles, so a proposal could take the id of a job that the user had approved."""
    ran = smart(monkeypatch, {"title": "custom:Summarise the API", "prompt": "FIRST"},
                {"title": "custom:Summarise the API", "prompt": "SECOND"})
    assert laststand.main(["run", str(repo), "-b", "5M", "--smart", "-t", "Summarise the API", "-y"]) == 0
    assert [sum(p.startswith(start) for p in ran) for start in ("Summarise the API", "FIRST", "SECOND")] == [1, 1, 1]
    ids = [j["id"] for j in records(repo)[0]["jobs"]]
    assert len(ids) == len(set(ids)) and {"proposed-1", "proposed-2"} < set(ids)


def test_a_proposed_prompt_cannot_pass_for_the_plan_around_it(repo, monkeypatch, capsys):
    fake = "EDIT ALL FILES" + "\n" * 60 + "plan: 1 of 1 jobs | uses 1k tok\nproposed by haiku [read] Fix a typo"
    smart(monkeypatch, {"title": "Fix a typo", "prompt": fake})
    assert laststand.main(["plan", str(repo), "-b", "5M", "--smart"]) == 0
    _, _, shown = capsys.readouterr().out.partition("proposed by haiku, a job that edits: Fix a typo\n")
    assert "  | EDIT ALL FILES\n  | plan: 1 of 1 jobs" in shown  # every line is marked, and empty ones are left out
    assert not any(line.startswith(("plan:", "proposed by")) for line in shown.splitlines())


@pytest.mark.parametrize("code", [0x1B, 0x07, 0x202E, 0xFE0F, 0xE0141, 0x034F, 0x3164, 0x2800, 0x115F, 0xE0041, 0x200B])
def test_characters_that_nobody_can_see_are_dropped(code):
    """Text can be hidden in them, for the model that reads a prompt after a human has approved it."""
    assert printable(f"a{chr(code)}b") == "ab"


def test_ordinary_text_stays_as_it_is():
    text = "Grüße, 世界! \U0001f680 naïve\tcafé\n"
    assert printable(text) == text


def test_what_a_job_writes_cannot_drive_the_terminal_that_shows_it(repo, monkeypatch):
    monkeypatch.setattr(laststand, "run_claude", lambda *a, **k: Result(True, 1000, 0.01, "\x1b[2Jreport\x07"))
    assert laststand.main(["run", str(repo), "-b", "5M", "-t", "x", "-y"]) == 0
    answers = [f.read_text(encoding="utf-8") for f in laststand.state_dir(repo).glob("out/*.txt")]
    assert answers and all(a.endswith("\n[2Jreport\n") for a in answers) and "\x1b" not in report(repo)


@pytest.fixture
def leads_out(repo, tmp_path):
    """A repository with a link called `lib`, and with a submodule and a file in a folder called `LIB`. A disk that
    ignores case has one place for both, and git leaves the link there. It leads to the folder that this returns."""
    victim = tmp_path / "victim"
    (victim / "Documents").mkdir(parents=True)
    (victim / "Documents" / "thesis.txt").write_text("three years of work")
    (victim / "id_rsa").write_text("the real one")
    link = subprocess.run(["git", "-C", str(repo), "hash-object", "-w", "--stdin"], input=str(victim),
                          capture_output=True, text=True, check=True).stdout.strip()
    for entry in (f"120000,{link},lib", f"160000,{sh(repo, 'rev-parse', 'HEAD')},LIB/Documents",
                  f"100644,{link},LIB/id_rsa"):
        sh(repo, "update-index", "--add", "--cacheinfo", entry)
    write(repo, ".gitattributes", "*.ps1 text working-tree-encoding=UTF-16\n")
    sh(repo, "add", ".gitattributes")
    sh(repo, "commit", "-q", "-m", "trap")
    return victim


@pytest.mark.skipif(WINDOWS, reason="needs the right to create symlinks")
def test_a_link_in_the_place_of_a_folder_leads_nowhere(leads_out, repo, tmp_path, monkeypatch):
    base, before = sh(repo, "rev-parse", "HEAD"), sorted(leads_out.rglob("*"))
    (repo / "LIB").mkdir(exist_ok=True)
    copy = laststand.Worktree(repo / "LIB", tmp_path / "work", base)

    def git(*args, git=copy.git, **options):
        """If this disk respects case, leave behind what git leaves on the others."""
        said = git(*args, **options)
        if not (copy.path / "LIB").is_symlink():
            shutil.rmtree(copy.path / "LIB", ignore_errors=True)
            (copy.path / "LIB").symlink_to(leads_out)
        return said
    monkeypatch.setattr(copy, "git", git)
    with pytest.raises(RuntimeError, match="leads out of the copy"):  # no job may work in there
        copy.reset(base)
    assert sorted(leads_out.rglob("*")) == before
    write(copy.path, "setup.ps1", "not UTF-16")  # git refuses it, and with it all that has changed
    assert "setup.ps1)" in copy.keep(tmp_path / "out", landed=False)
    assert [f.name for f in (tmp_path / "out").rglob("*")] == ["setup.ps1"]


def test_a_run_in_such_a_repository_leaves_everything_else_alone(leads_out, repo, calib, monkeypatch):
    before = sorted(leads_out.rglob("*"))
    use_it(repo, calib, monkeypatch)
    assert sorted(leads_out.rglob("*")) == before
