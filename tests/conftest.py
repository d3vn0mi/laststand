"""What the test files share: a sandbox, sample repositories, and a stand-in for the `claude` CLI."""
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import laststand  # noqa: E402
from laststand import Calibration, Result, build_tasks  # noqa: E402

REAL_RUN_CLAUDE = laststand.run_claude  # captured at import, before the autouse fixture replaces it
REAL_CLAUDE_CLI = laststand.claude_cli
NORMAL = laststand.Login()  # the one that pays if nobody has said anything about it
REAL_CLAUDE_COMMAND = laststand.claude_command
FIND_TESTS = laststand.find_tests
FAKE_CLAUDE = [sys.executable, str(Path(__file__).with_name("fake_claude.py"))]
QUIET = dict(say=lambda *_: None)
UNTESTED = "ok (committed, not tested)"  # the status of work that lands where no tests are named

# What `claude auth status` answers, with invented identity fields.
IDENTITY = {"email": "someone@example.org", "orgId": "org-1234", "orgName": "Someone's Organization"}
PLAN_LOGIN = {"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty", "subscriptionType": "max",
              **IDENTITY}
KEY_LOGIN = {"loggedIn": True, "authMethod": "api_key", "apiProvider": "firstParty",
             "apiKeySource": "ANTHROPIC_API_KEY", **IDENTITY}


def answer_auth(monkeypatch, auth, version="2.1.358 (Claude Code)", usage="", by_settings=None, late=None):
    """A `claude` that only answers the free questions; a job must never reach it. `by_settings` is who is logged in for
    a session that reads the user's own settings of Claude Code, if that is somebody else. A job reads none. The
    question that ends with `late` gets no answer in time."""
    def cli(args, login, timeout=30):
        if args[-1] == late:
            raise subprocess.TimeoutExpired("claude", timeout)
        out = {"--version": version, "--restricted auth status": auth, "auth status": by_settings or auth,
               "-p /usage": usage}[" ".join(args[:2] if args[0] == "-p" else args)]
        return subprocess.CompletedProcess(args, 0, out if isinstance(out, str) else json.dumps(out), "")
    monkeypatch.setattr(laststand, "claude_cli", cli)


def pytest_collection_modifyitems(items):
    """TEST_SHARE=1/2 runs every second test, and TEST_SHARE=2/2 all the others. So two machines take half the time."""
    part, parts = map(int, (os.environ.get("TEST_SHARE") or "1/1").split("/"))
    items[:] = items[part - 1::parts]


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    laststand.start_over()  # without the settings of the test before
    laststand.GIVEN_UP.clear()  # or its Ctrl-C
    monkeypatch.setattr(laststand, "HOME", tmp_path / "home")
    monkeypatch.setenv("LASTSTAND_HOME", str(tmp_path / "home"))  # for tests that start it as a program
    (tmp_path / "me").mkdir()
    for name in "HOME", "USERPROFILE":  # some machines have the temporary folder in there: then all paths begin with ~
        monkeypatch.setenv(name, str(tmp_path / "me"))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "no-gitconfig"))  # not the developer's own settings
    for k, v in (("GIT_AUTHOR_NAME", "t"), ("GIT_AUTHOR_EMAIL", "t@t"),
                 ("GIT_COMMITTER_NAME", "t"), ("GIT_COMMITTER_EMAIL", "t@t")):
        monkeypatch.setenv(k, v)

    def boom(*a, **k):
        raise AssertionError("real claude must never be called from tests")
    monkeypatch.setattr(laststand, "run_claude", boom)
    monkeypatch.setattr(laststand, "claude_command", boom)  # whatever else a test replaces: this one finds the CLI
    answer_auth(monkeypatch, PLAN_LOGIN)
    # Or every run would have to name a command for the tests, and a deadline.
    monkeypatch.setattr(laststand, "find_tests", lambda s: ("", "", ""))
    monkeypatch.setitem(laststand.BUILT_IN["mode"]["burn"], "deadline", "10h")
    handlers = {sig: signal.getsignal(sig) for sig in laststand.STOP_SIGNALS}
    yield
    for sig, handler in handlers.items():  # a run only notes them
        signal.signal(sig, handler)
    laststand.HURRY.clear()


@pytest.fixture
def calib(tmp_path):
    return Calibration(path=tmp_path / "home" / "history.jsonl")


def sh(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, encoding="utf-8",
                          check=True).stdout.strip()


def write(folder, name, text="work that was paid for\n"):
    (folder / name).parent.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(text.encode())  # with line feeds, on every system


def make_files(root):
    (root / "src").mkdir(parents=True)
    (root / "tests").mkdir()
    body = "\n".join(f"def f{i}(x):\n    return x + {i}\n" for i in range(40))
    (root / "src" / "alpha.py").write_text(body + "\n# TODO: one\n# FIXME: two\n")
    (root / "src" / "beta.py").write_text(body)
    (root / "tests" / "test_beta.py").write_text("def test_b():\n    assert True\n")
    (root / "notes.txt").write_text("TODO not code\n")
    return root


@pytest.fixture
def plain(tmp_path):
    return make_files(tmp_path / "plain")


@pytest.fixture
def repo(tmp_path):
    root = make_files(tmp_path / "repo")
    sh(root, "init", "-q", "-b", "main")
    sh(root, "add", "-A")
    sh(root, "commit", "-q", "-m", "init")
    return root


@pytest.fixture
def fake_claude(monkeypatch, tmp_path):
    """Let sessions run for real, but with fake_claude.py in the place of the CLI. Call it with the
    behaviour you want; what it returns tells you the arguments and the prompt of the last session."""
    log = tmp_path / "session.json"

    def behave(how):
        monkeypatch.setenv("FAKE_CLAUDE", how)
        monkeypatch.setenv("FAKE_CLAUDE_LOG", str(log))
        monkeypatch.setattr(laststand, "run_claude", REAL_RUN_CLAUDE)
        monkeypatch.setattr(laststand, "claude_command", lambda: FAKE_CLAUDE)
        return lambda: [e for line in log.read_text("utf-8").splitlines() if "args" in (e := json.loads(line))][-1]
    return behave


@pytest.fixture
def trap(tmp_path):
    """A shell command that leaves a mark, and a question: has anything run it since the last time?"""
    mark = tmp_path / "sprung"

    def sprung():
        hit = mark.exists()
        mark.unlink(missing_ok=True)
        return hit
    return f"echo x > '{mark.as_posix()}'", sprung


def clean(root):
    return sh(root, "status", "--porcelain") == ""


def full_disk(monkeypatch, folder, after=0):
    """No record and no report can be written below this folder any more, once so many have been."""
    ours, seen = laststand.write_whole, []

    def write_whole(path, text):
        if folder in path.parents:
            seen.append(path)
            if len(seen) > after:
                raise OSError(28, "No space left on device")
        ours(path, text)
    monkeypatch.setattr(laststand, "write_whole", write_whole)


def records(root):
    """The run records of a repository, oldest first."""
    runs = [json.loads(f.read_text(encoding="utf-8")) for f in laststand.state_dir(root).glob("run-*.json")]
    return sorted(runs, key=lambda r: r["stamp"])


def report(root):
    """The newest report about a repository."""
    return (laststand.state_dir(root) / f"report-{records(root)[-1]['stamp']}.md").read_text(encoding="utf-8")


def todo_jobs(s):  # one editing job
    return [t for t in build_tasks(s) if t.kind == "todo"]


def writer_stub(prompt, cwd, model, write, max_usd, timeout, **_):
    if write:
        (Path(cwd) / "w.py").write_text("x = 1\n")
    return Result(True, tokens=40_000, usd=0.2, text="t")


def until(condition):
    """Wait for something that another thread or process does, but not until it would happen by itself: whatever hangs
    in a test does so for 60 seconds."""
    end = time.monotonic() + 30
    while not condition():
        if time.monotonic() > end:
            return False
        time.sleep(0.01)
    return True


def gone(pid):
    """Whether this process has ended. In a container, there can be nobody who clears away what is left of it."""
    try:
        if Path("/proc/self").exists():
            return Path(f"/proc/{pid}/stat").read_text().rpartition(") ")[2][0] == "Z"
        os.kill(pid, 0)
    except (ProcessLookupError, FileNotFoundError):
        return True


def ctrl_c(live):
    """What a session goes through when the user presses Ctrl-C. This one cannot say any more what it has used."""
    signal.raise_signal(signal.SIGINT)
    assert until(lambda: live.stopped)
    return Result(False, error=live.stopped, known=False)


def patch_of(run, job):
    """The patch that keeps what a job changed but did not deliver, as text."""
    return next(laststand.state_dir(run["repo"]).glob(f"out/{run['stamp']}-{job['id']}.patch")).read_text("utf-8")


def kept_files(run, job):
    """What a job wrote and git did not take: name -> content."""
    folder = laststand.state_dir(run["repo"]) / "out" / f"{run['stamp']}-{job['id']}"
    return {f.relative_to(folder).as_posix(): f.read_text("utf-8") for f in folder.rglob("*") if f.is_file()}


def make_messy(root):
    """Leave every kind of unfinished work in a checkout."""
    for name, text in ((".gitignore", "private/\n*.local\n"), ("config.py", "HOST = 'prod'\n"),
                       ("staged.py", "x = 1\n"), ("old.py", "x = 1\n")):
        (root / name).write_text(text)
    sh(root, "add", "-A")
    sh(root, "commit", "-q", "-m", "more")
    (root / "src" / "beta.py").write_text("put aside\n")
    sh(root, "stash", "push", "-q", "-m", "mine")
    (root / "staged.py").write_text("x = 'staged'\n")
    sh(root, "add", "staged.py")
    (root / "staged.py").write_text("x = 'staged, then changed'\n")
    (root / "src" / "beta.py").write_text("x = 'changed'\n")
    (root / "old.py").unlink()
    (root / "new file.py").write_text("x = 'new'\n")
    (root / "config.py").write_text("HOST = 'localhost'\n")
    sh(root, "update-index", "--assume-unchanged", "config.py")  # `git status` does not show this one
    (root / "private").mkdir()
    (root / "private" / "data.txt").write_text("ignored\n")
    (root / "key.local").write_text("ignored\n")
    (root / "empty folder").mkdir()


def picture(root):
    """All that a run has to leave alone: refs, stash, index, settings, and every file and folder with its times."""
    refs = [r for r in sh(root, "for-each-ref", "--format=%(refname) %(objectname)").splitlines()
            if not r.startswith("refs/heads/laststand")]
    files = {f.relative_to(root).as_posix(): (f.stat().st_mtime_ns, f.read_bytes() if f.is_file() else None)
             for f in root.rglob("*") if f.relative_to(root).parts[0] != ".git"}
    inside = {f: (root / ".git" / f).read_bytes() for f in ("HEAD", "index", "config", "logs/HEAD", "info/exclude")
              if (root / ".git" / f).exists()}
    return refs, sh(root, "stash", "list"), files, inside


def only_checkout(root):
    """True when no working copy of laststand's is left."""
    return len(sh(root, "worktree", "list").splitlines()) == 1 and not list(laststand.state_dir(root).glob("work/*"))


def does(monkeypatch, *results):
    """What the sessions of a run bring, one after the other. The last one goes on for ever."""
    left = list(results)

    def session(prompt, cwd, model, edits, *_, **__):
        r = left.pop(0) if len(left) > 1 else left[0]
        if isinstance(r, BaseException):
            raise r
        if edits:
            write(cwd, f"src/new{len(left)}.py")
        return r
    monkeypatch.setattr(laststand, "run_claude", session)


# A run with a single job, and what that brings
ONE = ["--max-commits", "0", "--only", "security", "-j", "1", "--models", "haiku"]
FINE = Result(True, 21_000, 0.0123, "fine")
