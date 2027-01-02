"""The gate: what the jobs have made lands only if the user's tests pass with all of it together."""
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import venv
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

import laststand
from conftest import NORMAL, QUIET, gone, only_checkout, patch_of, picture, records, report, sh, until, write
from laststand import WINDOWS, Result, build_tasks, execute, parse_budget, price, scan
from test_parallel import Team, edits, new_tests, reports, statuses
from test_settings import excluding

PYTHON = f'"{sys.executable}"'
# A test suite of the user's: every *.py below src has to compile, and a file must not say what `never.txt` forbids.
CHECK = """import pathlib, sys
for f in sorted(pathlib.Path("src").rglob("*.py")):
    compile(f.read_text(encoding="utf-8"), str(f), "exec")
for line in pathlib.Path("never.txt").read_text(encoding="utf-8").splitlines():
    name, text = line.split(" ", 1)
    if text in pathlib.Path(name).read_text(encoding="utf-8"):
        sys.exit("FAILED " + line)
print("all well")
"""


@pytest.fixture
def tested(repo):
    """A repository with such a suite, and the command that runs it."""
    write(repo, "tests/check.py", CHECK)
    write(repo, "never.txt", "src/beta.py broken\n")
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "suite")
    return repo


SUITE = f"{PYTHON} tests/check.py"


def run(root, calib, tasks, workers=1, test=SUITE, budget="2M", **options):
    s = scan(root)
    s.test = test
    return execute(s, tasks, parse_budget(budget), calib, "", ["opus"], workers=workers, **{**QUIET, **options})


def verdicts(r):
    return {j["title"]: j["verdict"] for j in r["jobs"]}


def heard():
    """What a run says, and the function that takes it in."""
    lines = []
    return lines, lambda text="": lines.append(text)


def no_session(folder, prompt, live):
    raise AssertionError("nothing may be spent")


# ------------------------------------------------------------ it proves itself first

def test_tests_that_fail_before_any_job_stop_the_run(tested, calib, monkeypatch):
    """They could not tell good work from bad."""
    write(tested, "never.txt", "src/beta.py def f0\n")
    sh(tested, "commit", "-q", "-a", "-m", "red")
    team, (said, say) = Team(monkeypatch, work=no_session), heard()
    r = run(tested, calib, edits("a") + reports(1), say=say)
    assert r["exit"] == 2
    assert r["stop"] == "needs setup: the tests do not pass on your last commit (FAILED src/beta.py def f0)"
    assert not r["jobs"] and not team.together and r["spent"] == 0
    assert "FAILED src/beta.py def f0" in "\n".join(said) and only_checkout(tested)


@pytest.mark.parametrize("command", [f'{PYTHON} -c "pass"', f"{SUITE} || exit 0"])
def test_tests_that_do_not_notice_broken_code_stop_the_run(tested, calib, monkeypatch, command):
    Team(monkeypatch, work=no_session)
    before = picture(tested)
    r = run(tested, calib, edits("a"), test=command)
    assert r["exit"] == 2 and r["stop"].startswith("needs setup: the tests pass even with broken code")
    assert not r["jobs"] and picture(tested) == before


@pytest.mark.parametrize("name", ["run.config.py", "vendor/lib.py"])
def test_broken_settings_and_libraries_prove_nothing(tested, calib, monkeypatch, name):
    """A runner that cannot start fails as well. That does not say that it looks at the code."""
    write(tested, name, "ready = True\n")
    write(tested, "tests/run.py", f"exec(open({name!r}).read())\n")
    sh(tested, "add", "-A")
    sh(tested, "commit", "-q", "-m", "runner")
    Team(monkeypatch, work=no_session)
    r = run(tested, calib, edits("a"), test=f"{PYTHON} tests/run.py")
    assert r["stop"].startswith("needs setup: the tests pass even with broken code")


def test_where_no_source_file_is_known_the_run_says_that_nobody_has_checked_the_tests(tmp_path, calib, monkeypatch):
    root = tmp_path / "nim"
    write(root, "lib/shop.nim", "proc total() = discard\n")
    sh(root, "init", "-q", "-b", "main")
    sh(root, "add", "-A")
    sh(root, "commit", "-q", "-m", "init")
    Team(monkeypatch, work=lambda folder, *_: write(folder, "lib/new.nim"))
    said, say = heard()
    r = run(root, calib, edits("a"), test=f'{PYTHON} -c "pass"', say=say)
    assert verdicts(r) == {"edit 1": "unverified"}
    assert "no source file here that laststand could break" in "\n".join(said)
    assert statuses(r)["edit 1"].endswith("tests pass, but laststand cannot tell whether they look at lib/new.nim)")


def test_code_that_no_job_is_about_is_broken_as_well(tmp_path, calib, monkeypatch):
    """Good tests would be refused otherwise, just because laststand does not count this as code."""
    root = tmp_path / "shop"
    write(root, "src/app.exs", "IO.puts(1)\n")  # a script of Elixir
    write(root, "release.sh", "echo done\n")
    write(root, "tests/check.py", "assert open('src/app.exs').read() == 'IO.puts(1)\\n'\n")
    sh(root, "init", "-q", "-b", "main")
    sh(root, "add", "-A")
    sh(root, "commit", "-q", "-m", "init")
    Team(monkeypatch, work=lambda folder, *_: write(folder, "README.md"))
    assert verdicts(run(root, calib, edits("a"))) == {"edit 1": "unverified"}


SWALLOWS = f"{PYTHON} tests/check.py 2>&1 | tee tests.log\n"


@pytest.mark.skipif(WINDOWS, reason="shell scripts")
@pytest.mark.parametrize("name, text, command", [
    ("scripts/check.sh", SWALLOWS, "sh scripts/check.sh"),
    ("scripts/check.sh", SWALLOWS, "cd scripts/.. && sh './scripts/check.sh'"),
    ("manage.py", "print('Ran 0 tests')\n", f"{PYTHON} manage.py test"),
])
def test_what_starts_the_tests_is_not_broken(tested, calib, monkeypatch, name, text, command):
    """Without it any tests fail, also some that never can."""
    write(tested, name, text)
    sh(tested, "add", "-A")
    sh(tested, "commit", "-q", "-m", "script")
    Team(monkeypatch, work=no_session)
    r = run(tested, calib, edits("a"), test=command)
    assert r["stop"].startswith("needs setup: the tests pass even with broken code")


@pytest.mark.parametrize("command, path, decides", [
    ("cd web && 'scripts/check.sh'", "web/scripts/check.sh", True),
    (r"powershell scripts\check.ps1", "scripts/check.ps1", True),
    ("check.sh", "src/precheck.sh", False),
    ("pytest tests/test_shop.py", "tests/test_shop.py", False),  # this one is a test itself
    ("npm test", "src/npm.js", False),
])
def test_what_the_command_names_decides_what_the_tests_say(command, path, decides):
    assert laststand.Run.decides(SimpleNamespace(s=SimpleNamespace(test=command)), path) is decides


def test_in_a_subfolder_the_code_in_there_is_tested(tmp_path, calib, monkeypatch):
    """Paths are given in two ways then: as seen from there, and as seen from the top."""
    root = tmp_path / "shops"
    write(root, "web/src/shop.py", "x = 1\n")
    write(root, "web/tests/check.py", "exec(open('src/shop.py').read())\n")
    write(root, "other.py", "x = 1\n")
    sh(root, "init", "-q", "-b", "main")
    sh(root, "add", "-A")
    sh(root, "commit", "-q", "-m", "init")
    Team(monkeypatch, work=lambda folder, prompt, live:
         write(folder, "src/shop.py", "x = 2\n" if prompt == "edit 1" else "def (\n"))
    r = run(root / "web", calib, edits("a", "a"))
    assert verdicts(r) == {"edit 1": "verified", "edit 2": "parked"}


def test_a_job_that_changes_what_starts_the_tests_is_not_called_verified(tested, calib, monkeypatch):
    Team(monkeypatch, work=lambda folder, *_: write(folder, "src/check.py", "x = 1\n" + CHECK))
    write(tested, "src/check.py", CHECK)
    sh(tested, "add", "-A")
    sh(tested, "commit", "-q", "-m", "script")
    r = run(tested, calib, edits("a"), test=f"{PYTHON} src/check.py")
    assert verdicts(r) == {"edit 1": "unverified"} and "look at its changes to src/check.py" in statuses(r)["edit 1"]


def test_a_program_that_tests_itself_can_be_broken_all_the_same(tmp_path, calib, monkeypatch):
    """There is nothing else to break."""
    root = tmp_path / "single"
    write(root, "shop.py", "assert 1 + 1 == 2\n")
    sh(root, "init", "-q", "-b", "main")
    sh(root, "add", "-A")
    sh(root, "commit", "-q", "-m", "init")
    Team(monkeypatch)
    said, say = heard()
    r = run(root, calib, edits("a"), test=f"{PYTHON} shop.py", say=say)
    assert r["exit"] == 0 and "fail once the code is broken" in "\n".join(said)


@pytest.mark.skipif(not WINDOWS, reason="only `cmd` looks there")
def test_the_shell_finds_a_script_next_to_the_code_as_the_user_knows_it(tested, calib, monkeypatch):
    monkeypatch.setenv("NoDefaultCurrentDirectoryInExePath", "1")  # laststand sets it for itself
    write(tested, "check.bat", f"@{SUITE}\n")
    sh(tested, "add", "-A")
    sh(tested, "commit", "-q", "-m", "script")
    Team(monkeypatch, work=lambda folder, *_: write(folder, "src/new.py", "x = 1\n"))
    assert verdicts(run(tested, calib, edits("a"), test="check")) == {"edit 1": "verified"}


def test_tests_that_do_not_end_before_any_job_stop_the_run(tested, calib, monkeypatch):
    monkeypatch.setattr(laststand, "GRACE", 1)
    Team(monkeypatch, work=no_session)
    said, say = heard()
    r = run(tested, calib, edits("a"), test=f'{PYTHON} -c "import time; time.sleep(60)"', task_timeout=1, say=say)
    assert r["stop"] == "needs setup: the tests have not ended on your last commit (stopped after 1 s)"
    assert r["exit"] == 2 and "--task-timeout" in "\n".join(said)


@pytest.mark.skipif(WINDOWS, reason="a shell script")
@pytest.mark.parametrize("ending", [".sh", ".bash", ".ksh", ".zsh"])
@pytest.mark.parametrize("shell", ["sh", "bash", "zsh", "ksh"])
def test_a_shell_script_stops_where_it_loads_a_broken_one(tested, calib, monkeypatch, tmp_path, shell, ending):
    """After a syntax error it would go on without the variables from there. Then `rm -r "$folder/"` can be anything."""
    if not shutil.which(shell):
        pytest.skip(f"no {shell} here")
    write(tested, f"src/common{ending}", "folder=here\n")
    write(tested, "tests/run", f'. ./src/common{ending}\necho "[$folder]" >> {tmp_path}/folders\n')
    sh(tested, "add", "-A")
    sh(tested, "commit", "-q", "-m", "shell")
    Team(monkeypatch, work=lambda folder, *_: write(folder, f"src/common{ending}", "folder=there\n"))
    r = run(tested, calib, edits("a"), test=f"{shell} tests/run")
    assert verdicts(r) == {"edit 1": "verified"}
    assert (tmp_path / "folders").read_text() == "[here]\n[there]\n"


@pytest.mark.skipif(WINDOWS or not shutil.which("perl"), reason="needs perl")
@pytest.mark.parametrize("load", ["do './src/common.pl';", "require './src/common.pl';"])
def test_perl_stops_as_well(tested, calib, monkeypatch, tmp_path, load):
    """After `do` it would not even say that something is wrong."""
    write(tested, "src/common.pl", "$folder = 'here';\n1;\n")
    write(tested, "tests/run.pl", f"{load}\nopen(my $f, '>>', '{tmp_path}/folders');\nprint $f \"[$folder]\\n\";\n")
    sh(tested, "add", "-A")
    sh(tested, "commit", "-q", "-m", "perl")
    Team(monkeypatch, work=lambda folder, *_: write(folder, "src/common.pl", "$folder = 'there';\n1;\n"))
    r = run(tested, calib, edits("a"), test="perl tests/run.pl")
    assert verdicts(r) == {"edit 1": "verified"}
    assert (tmp_path / "folders").read_text() == "[here]\n[there]\n"


@pytest.mark.parametrize("ending", ["c", "cc", "cpp", "cxx", "h", "hh", "hpp", "hxx"])
def test_c_and_cpp_can_be_broken_whatever_the_ending(ending):
    """Tried with gcc and clang: the build ends, for a source file as well as for a header."""
    assert laststand.can_break(f"src/cart.{ending}")


@pytest.mark.parametrize("name", ["lib/env.fish", "lib/env.csh", "lib/env.ps1", "lib/env.cmake", "lib/env.zig"])
def test_a_file_is_only_broken_if_all_that_loads_it_is_known_to_end(tested, calib, monkeypatch, name):
    """fish, csh and PowerShell go on, whatever stands in there. Of others nobody knows."""
    write(tested, name, "folder=here\n")
    write(tested, "tests/run.py", "import json\nwith open('../seen', 'a') as seen:\n"
                                  f"    print(json.dumps(open({name!r}).read()), file=seen)\n")
    sh(tested, "add", "-A")
    sh(tested, "commit", "-q", "-m", "more")
    monkeypatch.setattr(laststand, "CODE_EXT", {*laststand.CODE_EXT, Path(name).suffix})
    assert laststand.is_code(name)
    Team(monkeypatch, work=lambda folder, *_: write(folder, name, "folder=there\n"))
    seen = laststand.state_dir(tested) / "bench/seen"
    r = run(tested, calib, edits("a"), test=f'{PYTHON} tests/run.py && {SUITE}')
    assert statuses(r)["edit 1"].endswith(f"laststand cannot tell whether they look at {name})")
    assert {json.loads(line) for line in seen.read_text("utf-8").splitlines()} == {"folder=here\n", "folder=there\n"}


@pytest.fixture
def editable(tmp_path):
    """A project that is installed with `pip install -e .` into a virtual environment that lies beside it: a file in
    there leads every import to the checkout."""
    root = tmp_path / "project"
    write(root, "src/shop/__init__.py", "def total(x):\n    return x + 1\n")
    write(root, "tests/check.py", "import os, sys\nimport helper, shop\nassert shop.total(1) == 2\n"
                                  "assert os.environ['PATH'].startswith(sys.prefix)\n")
    write(root, ".gitignore", ".venv/\n")
    sh(root, "init", "-q", "-b", "main")
    sh(root, "add", "-A")
    sh(root, "commit", "-q", "-m", "init")
    venv.create(root / ".venv", symlinks=not WINDOWS)
    packages = site_packages(root / ".venv")
    write(packages, "shop.pth", str(root / "src") + "\n")
    write(packages, "helper.py", "x = 1\n")
    return root


def site_packages(environment):
    [packages] = environment.glob("Lib/site-packages" if WINDOWS else "lib/python*/site-packages")
    return packages


def break_the_shop(folder, prompt, live):
    write(folder, "src/shop/__init__.py", "def total(x):\n    return x + 2\n")


def test_an_installed_project_is_tested_as_it_is_in_the_copy(editable, calib, monkeypatch):
    """And with the virtual environment of the checkout, which nobody has to activate, and which stays as it is."""
    Team(monkeypatch, work=break_the_shop)
    r = run(editable, calib, edits("a"), test="python tests/check.py")
    assert verdicts(r) == {"edit 1": "parked"} and not r["branch"]
    assert not list((editable / ".venv").glob("**/site-packages/__pycache__/helper*"))


FINDER = """import sys
from importlib.util import spec_from_file_location
MAPPING = {'plants': %r}


class Finder:
    @classmethod
    def find_spec(cls, name, path=None, target=None):
        if name in MAPPING:
            return spec_from_file_location(name, MAPPING[name] + '/__init__.py')


def install():
    sys.meta_path.append(Finder)
"""


@pytest.mark.parametrize("bad", ["seeds", "plants", ""])
def test_the_other_packages_of_a_workspace_are_those_of_the_copy_too(editable, calib, monkeypatch, bad):
    """`uv sync` and `pip install -e` leave a note where to find them. There are two kinds of notes."""
    for name in ("seeds", "plants"):
        write(editable, f"packages/{name}/python/{name}/__init__.py", "count = 1\n")
    packages = site_packages(editable / ".venv")
    write(packages, "seeds.pth", str(editable / "packages/seeds/python") + "\n")
    write(packages, "__editable___plants_finder.py", FINDER % str(editable / "packages/plants/python/plants"))
    write(packages, "plants.pth", "import __editable___plants_finder; __editable___plants_finder.install()\n")
    command = suite(editable, "import plants, seeds, shop\nassert plants.count + seeds.count + shop.total(1) == 4\n")

    def job(folder, prompt, live):
        for name in ("seeds", "plants"):
            write(folder, f"packages/{name}/python/{name}/__init__.py", f"count = {1 + (name == bad)}  # new\n")
    Team(monkeypatch, work=job)
    r = run(editable, calib, edits("a"), test=command.replace(PYTHON, "python"))
    assert verdicts(r) == {"edit 1": "parked" if bad else "verified"}


def test_a_note_about_another_project_changes_nothing(editable, calib, monkeypatch, tmp_path):
    """Python would look there last. What it finds there must not hide what is installed."""
    write(tmp_path, "other/helper.py", "raise ImportError('the wrong one')\n")
    write(site_packages(editable / ".venv"), "other.pth", str(tmp_path / "other") + "\n")
    Team(monkeypatch, work=break_the_shop)
    assert verdicts(run(editable, calib, edits("a"), test="python tests/check.py")) == {"edit 1": "parked"}


def test_a_module_does_not_count_as_looked_at_because_of_its_package(editable, calib, monkeypatch):
    """There is nothing in an empty file that could be right or wrong, but breaking it would make every import fail."""
    def job(folder, prompt, live):
        write(folder, "src/shop/extra/__init__.py", "")
        write(folder, "src/shop/extra/more.py", "x = 1\n")
        with (folder / "tests/check.py").open("a") as file:
            file.write("import shop.extra\n")
    Team(monkeypatch, work=job)
    r = run(editable, calib, edits("a"), test="python tests/check.py")
    assert statuses(r) == {"edit 1": "ok (committed, tests pass, but they do not look at src/shop/extra/more.py)"}


@pytest.mark.parametrize("place", ["src", "."])
def test_an_older_version_that_is_installed_does_not_hide_the_project(editable, calib, monkeypatch, place):
    """Not with `-e`. And there is a variable that leads to the checkout, as direnv sets it."""
    packages = site_packages(editable / ".venv")
    (packages / "shop.pth").unlink()
    write(packages, "shop/__init__.py", "def total(x):\n    return x + 1\n")
    if place == ".":
        (editable / "src").rename(editable / "lib")
        write(editable, "shop/__init__.py", "from tools import total\n")
        write(editable, "lib/tools.py", "def total(x):\n    return x + 1\n")
        monkeypatch.setenv("PYTHONPATH", str(editable / "lib"))
        sh(editable, "add", "-A")
        sh(editable, "commit", "-q", "-m", "flat")
    name = "src/shop/__init__.py" if place == "src" else "lib/tools.py"
    Team(monkeypatch, work=lambda folder, *_: write(folder, name, "def total(x):\n    return x + 2\n"))
    assert verdicts(run(editable, calib, edits("a"), test="python tests/check.py")) == {"edit 1": "parked"}


def test_tests_that_look_at_the_checkout_instead_are_found_out(editable, calib, monkeypatch):
    """`-E` makes Python ignore what we tell it about the copy."""
    Team(monkeypatch, work=no_session)
    r = run(editable, calib, edits("a"), test="python -E tests/check.py")
    assert r["stop"].startswith("needs setup: the tests pass even with broken code")


@pytest.mark.skipif(WINDOWS, reason="shell scripts")
@pytest.mark.parametrize("where", ["", "deps/"])
def test_a_virtual_environment_of_the_repository_does_not_choose_the_programs(tested, calib, monkeypatch, where):
    """The command can start a container, just to keep the code of this repository from the machine."""
    write(tested, "venv/pyvenv.cfg", "home = /usr/bin\n")
    write(tested, "venv/bin/docker", "#!/bin/sh\ntouch src/fooled\n")
    (tested / "venv/bin/docker").chmod(0o755)
    write(tested, "deps/docker", f"#!/bin/sh\n{SUITE}\n")
    (tested / "deps/docker").chmod(0o755)
    sh(tested, "add", "-A", "-f")
    sh(tested, "commit", "-q", "-m", "venv")
    monkeypatch.setenv("PATH", os.pathsep.join([str(tested / "deps"), os.environ["PATH"]]))
    Team(monkeypatch, work=lambda folder, *_: write(folder, "src/new.py", "x = 1\n"))
    r = run(tested, calib, edits("a"), test="docker")
    assert verdicts(r) == {"edit 1": "verified"}


def test_a_project_with_a_module_named_like_one_of_pythons_can_be_tested(tested, calib, monkeypatch):
    """Python would not even start, if it found that one first."""
    write(tested, "src/types.py", "x = 1\n")
    write(tested, "random/__init__.py", "x = 1\n")
    command = suite(tested, "import random\nrandom.random()\n" + CHECK)
    Team(monkeypatch, work=lambda folder, *_: write(folder, "src/new.py", "x = 1\n"))
    assert verdicts(run(tested, calib, edits("a"), test=command)) == {"edit 1": "verified"}


def test_a_run_that_only_reads_needs_no_tests(tested, calib, monkeypatch):
    Team(monkeypatch)
    r = run(tested, calib, reports(2), test="exit 1")
    assert verdicts(r) == {"read 1": "report", "read 2": "report"} and r["exit"] == 0


# ------------------------------------------------------------ what lands

@pytest.fixture
def trials(monkeypatch):
    """What each run of the tests has brought. `takes` says how many seconds each one claims to have taken."""
    real, trials = laststand.Bench.run, []

    def noted(self, *args, **options):
        trials.limits.append(self.limit())
        trial = real(self, *args, **options)
        trial.seconds = trials.takes(len(trials) + 1) if trials.takes else trial.seconds
        trials.append(trial)
        return trial

    class Trials(list):
        takes, limits = None, []
    trials = Trials()
    trials.limits = []
    monkeypatch.setattr(laststand.Bench, "run", noted)
    return trials


def test_only_work_that_passes_the_tests_lands(tested, calib, monkeypatch, trials):
    def job(folder, prompt, live):
        write(folder, f"src/{prompt[-1]}.py", "def (\n" if prompt == "edit 2" else "x = 1\n")
    Team(monkeypatch, work=job)
    before = picture(tested)
    r = run(tested, calib, edits(*"abc") + reports(1))
    assert verdicts(r) == {"edit 1": "verified", "edit 2": "parked", "edit 3": "verified", "read 1": "report"}
    assert len(trials) == 2 + 2 + 1 + 2  # two before the first job, two for what passes, and one for what does not
    files = sh(tested, "ls-tree", "-r", "--name-only", r["branch"]).splitlines()
    assert "src/1.py" in files and "src/2.py" not in files and "src/3.py" in files
    bad = next(j for j in r["jobs"] if j["verdict"] == "parked")
    assert bad["status"].startswith("parked: the tests fail with it") and "src/2.py" in patch_of(r, bad)
    output = laststand.state_dir(tested) / "out" / f"{r['stamp']}-{bad['id']}-tests.txt"
    assert "SyntaxError" in output.read_text("utf-8") and output.name in bad["status"]
    assert r["value"] == round(sum(j["value"] for j in r["jobs"] if j is not bad), 1)
    assert picture(tested) == before and only_checkout(tested)


def test_the_report_opens_with_the_counts(tested, calib, monkeypatch):
    Team(monkeypatch, work=lambda folder, prompt, live: write(folder, f"src/{prompt[-1]}.py",
                                                              "def (\n" if prompt == "edit 2" else "x = 1\n"))
    run(tested, calib, edits(*"abc") + reports(1))
    assert report(tested).splitlines()[2].startswith("**2 verified, 0 unverified, 1 parked, 1 report.**")


def test_without_tests_all_work_lands_and_is_called_unverified(repo, calib, monkeypatch):
    Team(monkeypatch, work=lambda folder, *_: write(folder, "src/new.py", "def (\n"))
    r = run(repo, calib, edits("a"), test="")
    assert verdicts(r) == {"edit 1": "unverified"} and statuses(r) == {"edit 1": "ok (committed, not tested)"}
    assert report(repo).splitlines()[2].startswith("**0 verified, 1 unverified, 0 parked.**")


@pytest.mark.parametrize("files, seen", [
    ({"src/a.py": "x = 1\n"}, None), ({"tests/test_a.py": "x = 1\n"}, "they do not look at tests/test_a.py"),
    ({"src/a.py": "x = 1\n", "tests/test_a.py": "x = 1\n", "README.md": "new\n"}, None),
    ({"lib/a.py": "x = 1\n"}, "they do not look at lib/a.py"),
    ({"lib/a.py": "x = 1\n", "tests/check.py": CHECK + "# more\n"}, "they do not look at lib/a.py"),
    ({f"lib/{n}.py": "x = 1\n" for n in "abcde"}, "they do not look at lib/a.py, lib/b.py, lib/c.py and 2 more"),
    ({"tests/test_a.py": "x = 1\n", "README.md": "new\n"}, "they do not look at tests/test_a.py"),
    ({"tests/test_a.py": "x = 1\n", "lib/a.py": ""}, "laststand cannot tell whether they look at lib/a.py"),
    ({"README.md": "new\n"}, "laststand cannot tell whether they look at README.md"),
    ({"docs/setup.md": "new\n"}, "laststand cannot tell whether they look at docs/setup.md"),
])
def test_work_that_no_test_looks_at_is_not_called_verified(tested, calib, monkeypatch, files, seen):
    """The tests pass with it, but they would with anything."""
    def job(folder, prompt, live):
        for name, text in files.items():
            write(folder, name, text)
    Team(monkeypatch, work=job)
    r = run(tested, calib, edits("a"))
    assert verdicts(r) == {"edit 1": "unverified" if seen else "verified"}
    assert statuses(r) == {"edit 1": f"ok (committed, tests pass{f', but {seen}' if seen else ''})"}
    assert set(files) <= set(sh(tested, "ls-tree", "-r", "--name-only", r["branch"]).splitlines())
    for name, text in files.items():
        assert sh(tested, "show", f"{r['branch']}:{name}").strip() == text.strip()


def test_a_job_that_only_removes_code_is_not_called_verified(tested, calib, monkeypatch):
    """There is nothing left to break. Perhaps a test should have missed it."""
    Team(monkeypatch, work=lambda folder, *_: (folder / "src/alpha.py").unlink())
    r = run(tested, calib, edits("a"))
    assert verdicts(r) == {"edit 1": "unverified"}
    assert statuses(r)["edit 1"].endswith(", but laststand cannot tell whether they look at src/alpha.py)")


@pytest.mark.skipif(WINDOWS, reason="needs a symbolic link")
def test_a_file_of_the_users_is_never_broken_through_a_link(tested, calib, monkeypatch, tmp_path):
    outside = write(tmp_path / "home", "precious.py", "x = 1\n") or tmp_path / "home/precious.py"
    Team(monkeypatch, work=lambda folder, *_: (folder / "src/link.py").symlink_to(outside))
    r = run(tested, calib, edits("a"))
    assert outside.read_text() == "x = 1\n" and verdicts(r) == {"edit 1": "unverified"}
    assert statuses(r)["edit 1"].endswith(", but laststand cannot tell whether they look at src/link.py)")


def test_tests_that_hang_once_the_code_is_broken_have_noticed_it(tested, calib, monkeypatch):
    monkeypatch.setattr(laststand.Run, "test_limit", lambda self: 2)
    command = suite(tested, "import pathlib, time\nif any('broke this' in f.read_text() for f in pathlib.Path('src')"
                            ".glob('new*')):\n    time.sleep(60)\n" + CHECK)
    Team(monkeypatch, work=lambda folder, *_: write(folder, "src/new.py", "x = 1\n"))
    assert verdicts(run(tested, calib, edits("a"), test=command)) == {"edit 1": "verified"}


@pytest.mark.parametrize("end", ["interrupt", "deadline"])
def test_work_that_has_passed_lands_even_if_there_is_no_time_to_look_closer(tested, calib, monkeypatch, trials, end):
    monkeypatch.setattr(laststand, "GRACE", 1)
    options = {"deadline": time.time() + 10_000} if end == "deadline" else {}
    doubt = laststand.Run.doubt

    def late(self, *args):
        if end == "deadline":
            self.deadline = time.time() - 1
        else:
            signal.raise_signal(signal.SIGINT)
            assert until(lambda: laststand.HURRY)
        return doubt(self, *args)
    monkeypatch.setattr(laststand.Run, "doubt", late)
    Team(monkeypatch, work=lambda folder, *_: write(folder, "src/new.py", "x = 1\n"))
    r = run(tested, calib, edits("a"), **options)
    assert statuses(r)["edit 1"].endswith(", but laststand cannot tell whether they look at src/new.py)")
    assert verdicts(r) == {"edit 1": "unverified"} and r["branch"] and len(trials) == 3


def test_an_interrupt_is_not_taken_for_tests_that_notice_broken_code(tested, calib, monkeypatch, tmp_path):
    monkeypatch.setattr(laststand, "GRACE", 1)
    mark = tmp_path / "waits"
    command = suite(tested, "import pathlib, time\nif any('broke this' in f.read_text() for f in pathlib.Path('src')"
                            f".glob('new*')):\n    pathlib.Path({str(mark)!r}).touch()\n    time.sleep(60)\n" + CHECK)
    threading.Thread(target=lambda: until(mark.exists) and signal.raise_signal(signal.SIGINT), daemon=True).start()
    Team(monkeypatch, work=lambda folder, *_: write(folder, "src/new.py", "x = 1\n"))
    r = run(tested, calib, edits("a"), test=command)
    assert r["stop"] == "interrupted" and verdicts(r) == {"edit 1": "unverified"} and r["branch"]
    assert statuses(r)["edit 1"].endswith(", but laststand cannot tell whether they look at src/new.py)")


def fixes_the_bug(folder):
    write(folder, "src/shop.py", "def total(x):\n    return x + 1\n")


def takes_it_for_granted(folder):
    write(folder, "never.txt", "src/shop.py x + 1\n")


@pytest.mark.parametrize("first, second", [(fixes_the_bug, takes_it_for_granted),
                                           (takes_it_for_granted, fixes_the_bug)])
def test_work_that_passes_alone_but_not_with_the_others_is_parked(tested, calib, monkeypatch, first, second):
    """What a real run did: one job wrote a test that took a bug for granted, and another one fixed that bug. The one
    that comes first lands, whichever it is."""
    write(tested, "src/shop.py", "def total(x):\n    return x + 2\n")
    sh(tested, "add", "-A")
    sh(tested, "commit", "-q", "-m", "shop")
    begun = threading.Barrier(2)

    def job(folder, prompt, live):
        begun.wait(20)  # both start from the same commit
        if prompt == "edit 2":
            assert until(lambda: any("[1] ok" in line for line in said))
        {"edit 1": first, "edit 2": second}[prompt](folder)
    Team(monkeypatch, work=job)
    said, say = heard()
    r = run(tested, calib, edits("a", "b"), 2, say=say)
    assert verdicts(r) == {"edit 1": "verified" if first is fixes_the_bug else "unverified", "edit 2": "parked"}
    assert "FAILED src/shop.py x + 1" in statuses(r)["edit 2"]


@pytest.mark.parametrize("name, text, told", [
    ("src/new.py", "x = 1\n", False), ("src/beta.py", "x = 1\n", False), ("src/config.py", "x = 1\n", False),
    ("tests/check.py", CHECK + "# more\n", False),
    ("tests/check.py", "print('all well')\n", True), ("tests/conftest.py", "x = 1\n", True),
    ("package.json", "{}\n", True), ("web/jest.config.js", "x = 1\n", True), (".mocharc.yml", "a: 1\n", True),
    ("app/build.gradle.kts", "x\n", True), ("npm.cmd", "exit 0\n", True), ("src/arc.py", "x = 1\n", False),
    ("web/jest.setup.ts", "x\n", True), ("src/test-setup.js", "x\n", True), ("src/setup.js", "x\n", True),
    ("manage.py", "x = 1\n", True),
])
def test_a_job_that_changes_what_judges_it_is_not_called_verified(tested, calib, monkeypatch, name, text, told):
    """The easiest way to pass a test is to delete it."""
    Team(monkeypatch, work=lambda folder, *_: write(folder, name, text))
    r = run(tested, calib, edits("a"))
    note = f", but look at its changes to {name}: they decide what the tests say" if told else ""
    assert statuses(r) == {"edit 1": f"ok (committed, tests pass{note})"}
    assert verdicts(r) == {"edit 1": "unverified" if told else "verified"}


def test_work_is_not_called_verified_if_nobody_can_say_what_it_has_changed(tested, calib, monkeypatch):
    real = laststand.git

    def fails(root, *args, **options):
        if args[0] == "diff-tree" and "--numstat" in args:
            raise RuntimeError("git diff-tree failed: no idea")
        return real(root, *args, **options)
    monkeypatch.setattr(laststand, "git", fails)
    Team(monkeypatch, work=lambda folder, *_: write(folder, "src/new.py", "x = 1\n"))
    r = run(tested, calib, edits("a"))
    assert verdicts(r) == {"edit 1": "parked"} and not r["branch"]
    assert statuses(r)["edit 1"].startswith("parked: no test result (git diff-tree failed: no idea)")


def test_settings_are_not_broken_to_see_whether_the_tests_notice(tested, calib, monkeypatch):
    """These tests need the settings to be in order, and never look at the code."""
    names = "web/jest.config.js", "web/vitest.setup.ts", "setup.py", "sitecustomize.py"
    for name in names:
        write(tested, name, "fine\n")
    command = suite(tested, f"import pathlib\nfor name in {names}:\n"
                            "    assert pathlib.Path(name).read_text() == 'fine\\n'\n")
    Team(monkeypatch, work=no_session)
    r = run(tested, calib, edits("a"), test=command)
    assert r["stop"].startswith("needs setup: the tests pass even with broken code")


def test_a_job_that_has_changed_nothing_needs_no_test(tested, calib, monkeypatch):
    Team(monkeypatch)
    r = run(tested, calib, edits("a"))
    assert statuses(r) == {"edit 1": "ok (nothing to commit)"} and verdicts(r) == {"edit 1": "unchanged"}


# ------------------------------------------------------------ what the tests get to see

SHOW = """import json, os, pathlib, sys
seen = pathlib.Path(sys.argv[1])
seen.write_text(json.dumps([dict(os.environ), os.getcwd(), sys.stdin.read()]), encoding="utf-8")
"""


@pytest.mark.parametrize("times", [1, 2])
def test_dependencies_that_cannot_be_copied_get_a_second_chance(tested, calib, monkeypatch, times):
    """The user may be installing something at that moment. It is not the fault of the job, nor of the next ones."""
    real, seen = laststand.Bench.furnish, []

    def furnish(self):
        seen.append(self.copy.path)
        if 2 <= len(seen) < 2 + times:
            raise RuntimeError("cannot copy node_modules: it has just gone")
        real(self)
    monkeypatch.setattr(laststand.Bench, "furnish", furnish)
    Team(monkeypatch, work=lambda folder, prompt, live:
         write(folder, f"src/{prompt[-1]}.py", "def (\n" if prompt == "edit 1" else "x = 1\n"))
    r = run(tested, calib, edits(*"abbb"))  # each one waits for the one before it: it is about the same file
    assert seen[1] != seen[2] and only_checkout(tested)
    if times == 1:
        assert list(verdicts(r).values()) == ["parked"] + ["verified"] * 3 and r["stop"] == "all jobs done"
    else:
        assert verdicts(r) == {"edit 1": "parked", "edit 2": "parked"} and r["skipped"] == ["edit 3", "edit 4"]
        assert "no test result (cannot copy node_modules: it has just gone)" in statuses(r)["edit 2"]
        assert len(seen) == 3  # nobody tries to find out whether the tests fail by themselves
        assert r["notes"][0].startswith("the remaining editing jobs were dropped: their work could not be tested")


@pytest.mark.parametrize("which, stop", [(1, "stopped before the first job: [Errno 11]"), (3, "all jobs done")])
def test_tests_that_cannot_even_be_started_do_not_crash_the_run(tested, calib, monkeypatch, which, stop):
    shells = []

    class Popen(subprocess.Popen):
        def __init__(self, *args, **options):
            if options.get("shell"):
                shells.append(args)
                if len(shells) == which:
                    raise OSError(11, "too many")
            super().__init__(*args, **options)
    monkeypatch.setattr(subprocess, "Popen", Popen)
    Team(monkeypatch, work=lambda folder, *_: write(folder, "src/new.py", "x = 1\n"))
    r = run(tested, calib, edits("a"))
    assert r["stop"].startswith(stop) and only_checkout(tested)
    assert statuses(r).get("edit 1", "parked: no test result ([Errno 11] too many)").startswith(
        "parked: no test result ([Errno 11] too many)")


def test_tests_that_cannot_be_run_on_broken_code_have_not_noticed_it(tested, calib, monkeypatch):
    def prepare(self, commit, broken, real=laststand.Bench.prepare):
        if broken:
            raise RuntimeError("the disk is full")
        real(self, commit, broken)
    monkeypatch.setattr(laststand.Bench, "prepare", prepare)
    Team(monkeypatch, work=no_session)
    r = run(tested, calib, edits("a"))
    assert r["stop"] == "stopped before the first job: the disk is full" and r["exit"] == 2


def test_a_file_that_nobody_can_copy_is_named(tested, calib, monkeypatch):
    write(tested, "package.json", "{}\n")
    write(tested, ".gitignore", "node_modules\n")
    command = suite(tested, CHECK)
    write(tested, "node_modules/lib.js")

    def refuses(source, target):
        raise PermissionError(13, "Permission denied", str(source))
    monkeypatch.setattr(laststand.shutil, "copy2", refuses)
    Team(monkeypatch, work=no_session)
    r = run(tested, calib, edits("a"), test=command)
    assert r["exit"] == 2 and "cannot copy node_modules: [Errno 13] Permission denied" in r["stop"]


@pytest.mark.parametrize("end", ["interrupt", "deadline"])
def test_nobody_waits_until_all_dependencies_are_copied(tested, calib, monkeypatch, end):
    """There can be 100,000 files. Each one would be named in the status, if this was an error like any other."""
    write(tested, "package.json", "{}\n")
    write(tested, ".gitignore", "node_modules\n")
    command, copied, real = suite(tested, CHECK), [], laststand.shutil.copy2
    for n in range(100):
        write(tested, f"node_modules/{n}.js")

    def slowly(source, target):
        copied.append(source)
        if end == "interrupt":
            signal.raise_signal(signal.SIGINT)
        time.sleep(0.1)
        return real(source, target)
    monkeypatch.setattr(laststand.shutil, "copy2", slowly)
    Team(monkeypatch, work=no_session)
    r = run(tested, calib, edits("a"), test=command, deadline=time.time() + 1 if end == "deadline" else None)
    assert len(copied) < 20 and not r["jobs"] and only_checkout(tested)
    assert r["stop"] == ("interrupted" if end == "interrupt" else "stopped before the first job: the deadline has come")


def test_the_tests_get_no_secrets_and_no_terminal(tested, calib, monkeypatch, tmp_path):
    """They run code that a model has just written."""
    secrets = ["ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "AWS_SECRET_ACCESS_KEY", "GH_TOKEN", "github_pat",
               "DB_PASSWORD", "DB_PWD", "SSH_AUTH_SOCK", "GOOGLE_APPLICATION_CREDENTIALS", "LASTSTAND_CLAUDE_ARGS",
               "SENTRY_DSN", "SLACK_WEBHOOK_URL", "DB_PASS", "SSHPASS", "MAIL_PW", "OP_SESSION_me", "BW_SESSION",
               "BUNDLE_GEMS__EXAMPLE__COM", "HTTP_AUTHORIZATION", "GITHUB_PAT_READ", "ADMIN_JWT", "SESSION_COOKIE",
               "GCP_CREDS",
               "GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0"]  # git fails if one of these is missing
    harmless = ["PATTERN", "COMPASS_HOME", "XAUTHORITY", "BUNDLE_PATH", "AUTHOR"]
    for name in [*secrets, *harmless]:
        monkeypatch.setenv(name, {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "user.x"}.get(name, "x"))
    for name, value in (("TEST_DB", "postgres://postgres@localhost/test"),
                        ("npm_config_registry", "https://npm.example.org:4873/@scope/")):
        monkeypatch.setenv(name, value)
        harmless.append(name)
    monkeypatch.setenv("DATABASE_URL", "postgres://localhost:5432/test")
    monkeypatch.setenv("DOCKER_HOST", "ssh://me@box")
    for name, value in (("PROD_DB", "postgres://shop:hunter2@db.example.org/shop"),
                        ("REDIS_URL", "redis://:hunter/2@cache"), ("PIP_INDEX_URL", "https://hunter2@pypi.example.org"),
                        ("BACKUP", "ssh://me:hunter2@box"), ("MAVEN_OPTS", "-Xmx1g -Dhttp.proxyPassword=hunter2"),
                        ("BLOBS", "https://a.example.org/c?sv=1&sig=hunter2"),
                        ("EXTRA", "Authorization: Bearer hunter2"),
                        ("JDBC", "jdbc:postgresql://db/shop?user=shop&password=hunter2")):
        monkeypatch.setenv(name, value)
        secrets.append(name)
    monkeypatch.setenv("PATH", os.pathsep.join([".", "bin", os.environ["PATH"]]))
    seen = tmp_path / "seen.json"
    write(tested, "tests/show.py", SHOW + CHECK)
    sh(tested, "add", "-A")
    sh(tested, "commit", "-q", "-m", "show")
    Team(monkeypatch)
    r = run(tested, calib, edits("a"), test=f'{PYTHON} tests/show.py "{seen}"')
    env, folder, typed = json.loads(seen.read_text("utf-8"))
    names = {name.upper() for name in env}  # Windows does not tell `a` from `A`
    assert r["exit"] == 0 and not {name.upper() for name in secrets} & names and typed == ""
    assert {name.upper() for name in harmless} <= names and env["CI"] == "true" and env["GIT_AUTHOR_NAME"] == "t"
    assert not [name for name in env if name.lower() == "nodefaultcurrentdirectoryinexepath"]
    assert env["DATABASE_URL"] == "postgres://localhost:5432/test" and env["DOCKER_HOST"] == "ssh://me@box"
    assert all(os.path.isabs(entry) for entry in env["PATH"].split(os.pathsep))
    assert Path(folder).is_relative_to(laststand.state_dir(tested))


def test_the_names_of_the_secrets_are_told_if_the_tests_fail_without_them(tested, calib, monkeypatch):
    monkeypatch.setenv("SHOP_API_KEY", "hidden")
    said, say = heard()
    r = run(tested, calib, edits("a"), test=f"""{PYTHON} -c "import os; os.environ['SHOP_API_KEY']" """, say=say)
    text = "\n".join(said)
    assert r["exit"] == 2 and "look like secrets: " in text and "SHOP_API_KEY" in text and "hidden" not in text


INSTALL = """import pathlib, shutil
lib = pathlib.Path("node_modules/lib.js")
assert lib.read_text() == "from the checkout"
shutil.rmtree("node_modules")  # this is what `npm ci` does first
lib.parent.mkdir()
lib.write_text("from the checkout")
"""


def test_dependencies_are_there_and_belong_to_the_copy(tested, calib, monkeypatch):
    """The command may install or generate something. Through a link it would do that to the user's files."""
    write(tested, "package.json", "{}\n")
    write(tested, "web/package.json", "{}\n")
    write(tested, ".gitignore", "node_modules/\n")
    write(tested, "tests/install.py", INSTALL + 'assert pathlib.Path("web/node_modules/a/b.js").exists()\n' + CHECK)
    sh(tested, "add", "-A")
    sh(tested, "commit", "-q", "-m", "node")
    write(tested, "node_modules/lib.js", "from the checkout")
    write(tested, "web/node_modules/a/b.js")
    Team(monkeypatch, work=lambda folder, *_: write(folder, "src/new.py", "x = 1\n"))
    before = picture(tested)
    r = run(tested, calib, edits("a"), test=f"{PYTHON} tests/install.py")
    assert verdicts(r) == {"edit 1": "verified"} and picture(tested) == before


def test_gems_are_copied_next_to_what_git_tracks_there(tested, calib, monkeypatch):
    write(tested, "Gemfile")
    write(tested, "vendor/.keep")
    write(tested, ".gitignore", "vendor/bundle\n")
    command = suite(tested, "import pathlib\nassert pathlib.Path('vendor/bundle/gem.rb').exists()\n" + CHECK)
    write(tested, "vendor/bundle/gem.rb")
    Team(monkeypatch, work=lambda folder, *_: write(folder, "src/new.py", "x = 1\n"))
    assert verdicts(run(tested, calib, edits("a"), test=command)) == {"edit 1": "verified"}


def test_dependencies_that_git_tracks_are_those_of_the_commit(tested, calib, monkeypatch):
    write(tested, "composer.json", "{}\n")
    write(tested, "vendor/lib.php", "from the commit")
    command = suite(tested, "import pathlib\nassert pathlib.Path('vendor/lib.php').read_text() == 'from the commit'\n"
                            "assert not pathlib.Path('vendor/new.php').exists()\n" + CHECK)
    write(tested, "vendor/lib.php", "changed since")
    write(tested, "vendor/new.php")
    Team(monkeypatch, work=lambda folder, *_: write(folder, "src/new.py", "x = 1\n"))
    assert verdicts(run(tested, calib, edits("a"), test=command)) == {"edit 1": "verified"}


@pytest.mark.skipif(WINDOWS, reason="a link needs special rights there")
def test_a_package_of_the_same_repository_is_the_one_in_the_copy(tested, calib, monkeypatch):
    """An installation links it into `node_modules`."""
    write(tested, "package.json", "{}\n")
    write(tested, ".gitignore", "node_modules/\n")
    command = suite(tested, "import pathlib\nif pathlib.Path('src/new.py').exists():\n"
                            "    assert pathlib.Path('node_modules/shop/new.py').exists()\n" + CHECK)
    (tested / "node_modules").mkdir()
    (tested / "node_modules" / "shop").symlink_to("../src")
    Team(monkeypatch, work=lambda folder, *_: write(folder, "src/new.py", "x = 1\n"))
    assert verdicts(run(tested, calib, edits("a"), test=command)) == {"edit 1": "verified"}


@pytest.mark.skipif(WINDOWS, reason="a link needs special rights there")
def test_dependencies_are_not_copied_through_a_link_that_leads_out(tested, calib, monkeypatch, tmp_path):
    """The commit has a link in the place of a folder that the checkout really has."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (tested / "web").symlink_to(outside)
    write(tested, ".gitignore", "node_modules/\n")
    sh(tested, "add", "-A")
    sh(tested, "commit", "-q", "-m", "link")
    (tested / "web").unlink()
    write(tested, "web/package.json", "{}\n")
    write(tested, "web/node_modules/lib.js")
    sh(tested, "rm", "-q", "--cached", "web")
    sh(tested, "add", "web/package.json")
    Team(monkeypatch)
    r = run(tested, calib, edits("a"))
    assert r["exit"] == 0 and not list(outside.iterdir())


@pytest.mark.skipif(WINDOWS, reason="a link needs special rights there")
def test_dependencies_are_not_copied_from_outside_of_the_repository(tested, calib, monkeypatch, tmp_path):
    """An unpacked archive can bring such a link along. A container would get to see what is behind it."""
    write(tmp_path / "private", "diary.txt", "dear diary")
    write(tested, "package.json", "{}\n")
    write(tested, ".gitignore", "node_modules\n")
    command = suite(tested, "import os\nassert not os.path.exists('node_modules/diary.txt')\n" + CHECK)
    (tested / "node_modules").symlink_to(tmp_path / "private")
    Team(monkeypatch, work=lambda folder, *_: write(folder, "src/new.py", "x = 1\n"))
    assert verdicts(run(tested, calib, edits("a"), test=command)) == {"edit 1": "verified"}


SPOILS = """import pathlib
lib = pathlib.Path("node_modules/lib.js")
if pathlib.Path("src/1.py").exists():
    lib.write_text("spoilt")
assert lib.read_text() == "from the checkout"
"""


def test_work_that_is_parked_has_no_say_in_the_tests_of_other_work(tested, calib, monkeypatch):
    """Its code has run, and can have changed the dependencies."""
    write(tested, "package.json", "{}\n")
    write(tested, ".gitignore", "node_modules/\n")
    command = suite(tested, SPOILS + CHECK)
    write(tested, "node_modules/lib.js", "from the checkout")
    Team(monkeypatch, work=lambda folder, prompt, live: write(folder, f"src/{prompt[-1]}.py", "x = 1\n"))
    r = run(tested, calib, edits(*"abc"), test=command)
    assert verdicts(r) == {"edit 1": "parked", "edit 2": "verified", "edit 3": "verified"}


@pytest.mark.skipif(not WINDOWS, reason="only Windows has these links")
def test_dependencies_that_lead_in_circles_are_copied_without_that_link(tested, calib, monkeypatch):
    """Packages of one repository that use each other."""
    write(tested, "package.json", "{}\n")
    write(tested, ".gitignore", "node_modules/\n")
    sh(tested, "add", "-A")
    sh(tested, "commit", "-q", "-m", "node")
    write(tested, "node_modules/lib.js")
    subprocess.run(["cmd", "/c", "mklink", "/J", str(tested / "node_modules" / "shop"), str(tested)], check=True)
    Team(monkeypatch, work=lambda folder, *_: write(folder, "src/new.py", "x = 1\n"))
    assert verdicts(run(tested, calib, edits("a"))) == {"edit 1": "verified"}


INSTALLS = """import pathlib, sys
packages = "Lib/site-packages" if sys.platform == "win32" else "lib/python*/site-packages"
info = next(pathlib.Path(sys.prefix).glob(packages)) / "shop-1.0.dist-info"
info.mkdir(exist_ok=True)
(info / "direct_url.json").write_text('{"url": "' + pathlib.Path.cwd().as_uri() + '", "dir_info": {"editable": true}}')
import shop
assert shop.total(1) == 2
"""


@pytest.mark.parametrize("known", ["it lies beside the code", "it is on PATH"])
@pytest.mark.parametrize("then", ["", "sys.exit('no tests')\n"])
def test_a_command_that_installs_the_copy_for_the_user_is_refused(editable, calib, monkeypatch, tmp_path, then, known):
    """`pip install -e . && pytest` leads the user's own environment to a folder that is about to be deleted. If this
    went on, there could be the work of a bad job in it."""
    environment = editable / ".venv"
    if known == "it is on PATH":
        environment = environment.rename(tmp_path / "env")
        programs = environment / ("Scripts" if WINDOWS else "bin")
        monkeypatch.setenv("PATH", os.pathsep.join([str(programs), os.environ["PATH"]]))
    suite(editable, INSTALLS + then)
    Team(monkeypatch, work=no_session)
    r = run(editable, calib, edits("a"), test="python tests/suite.py")
    assert r["exit"] == 2
    assert r["stop"] == f"needs setup: the command installs the copy into {site_packages(environment)}"


LEAVES = """import pathlib
for name in ("junk.db", "ignored.log", "obj", "target/built.o"):
    file = pathlib.Path(name)
    print(name, file.exists())
    file.parent.mkdir(exist_ok=True)
    file.write_text("left behind")
"""


def test_a_test_run_finds_what_was_built_before_and_nothing_else(tested, calib, monkeypatch):
    """A database that the last run has filled would make the next one fail. Compiled code only saves time."""
    write(tested, ".gitignore", "*.log\ntarget/\n")
    write(tested, "tests/leaves.py", LEAVES + CHECK)
    sh(tested, "add", "-A")
    sh(tested, "commit", "-q", "-m", "leaves")
    Team(monkeypatch, work=lambda folder, prompt, live: write(
        folder, f"src/{prompt[-1]}.py", "x = 1\n" if prompt == "edit 1" else "def (\n"))
    r = run(tested, calib, edits("a", "b"), test=f"{PYTHON} tests/leaves.py")
    [output] = laststand.state_dir(tested).glob("out/*-tests.txt")
    assert output.read_text("utf-8").splitlines()[:4] == ["junk.db False", "ignored.log False", "obj False",
                                                          "target/built.o True"]
    assert verdicts(r) == {"edit 1": "verified", "edit 2": "parked"}


def test_two_versions_of_one_size_within_a_second_are_not_mixed_up(tested, calib, monkeypatch):
    """Python would take the compiled file of the first one for that of the second."""
    write(tested, "src/shop.py", "price = 1\n")
    write(tested, "tests/price.py", "import shop\nassert shop.price < 3, shop.price\n")
    sh(tested, "add", "-A")
    sh(tested, "commit", "-q", "-m", "price")
    Team(monkeypatch, work=lambda folder, prompt, live: write(folder, "src/shop.py", f"price = {prompt[-1]}\n"))
    r = run(tested, calib, [t for t in edits("a", "a", "a", "a") if t.title != "edit 1"],
            test=f"{PYTHON} tests/price.py")
    assert verdicts(r) == {"edit 2": "verified", "edit 3": "parked", "edit 4": "parked"}


# ------------------------------------------------------------ tests that do not behave

def slow_with(name, seconds):
    """A suite that takes this long as soon as a certain file exists."""
    return f"import pathlib, time\nif pathlib.Path({name!r}).exists():\n    time.sleep({seconds})\n" + CHECK


def suite(root, text, name="tests/suite.py"):
    write(root, name, text)
    sh(root, "add", "-A")
    sh(root, "commit", "-q", "-m", "suite")
    return f"{PYTHON} {name}"


def test_tests_that_never_end_are_stopped(tested, calib, monkeypatch):
    """Such as those of a job that has written an endless loop."""
    monkeypatch.setattr(laststand.Run, "test_limit", lambda self: 1.0 if self.longest else 20.0)
    monkeypatch.setattr(laststand, "GRACE", 1)
    command = suite(tested, slow_with("src/2.py", 60))
    Team(monkeypatch, work=lambda folder, prompt, live: write(folder, f"src/{prompt[-1]}.py", "x = 1\n"))
    began = time.monotonic()
    r = run(tested, calib, edits("a", "b", "c"), test=command)
    assert verdicts(r) == {"edit 1": "verified", "edit 2": "parked", "edit 3": "verified"}
    assert "stopped after 1 s" in statuses(r)["edit 2"] and time.monotonic() - began < 30


def test_tests_that_print_without_end_are_stopped(tested, calib, monkeypatch):
    """They would fill the disk before their time is over."""
    monkeypatch.setattr(laststand, "FLOOD", 1_000_000)
    monkeypatch.setattr(laststand, "GRACE", 1)
    # They do not go on for ever, or they would fill the disk of whoever breaks this limit.
    command = suite(tested, "import pathlib, time\nfor _ in range(6000 * pathlib.Path('src/1.py').exists()):\n"
                            "    print('x' * 10_000)\n    time.sleep(0.001)\n" + CHECK)
    Team(monkeypatch, work=lambda folder, *_: write(folder, "src/1.py", "x = 1\n"))
    r = run(tested, calib, edits("a"), test=command)
    assert statuses(r)["edit 1"].startswith("parked: the tests fail with it: stopped after 1 MB of output")


def places(monkeypatch):
    """In which folder each run of the tests has taken place."""
    seen, real = [], laststand.Bench.run

    def noted(self, *args, **options):
        try:
            return real(self, *args, **options)
        finally:
            seen.append(self.copy.path)
    monkeypatch.setattr(laststand.Bench, "run", noted)
    return seen


def test_a_copy_in_which_the_tests_had_to_be_ended_is_not_used_again(tested, calib, monkeypatch):
    """A container can outlive the program that has started it. Then it could go on in there while git works."""
    monkeypatch.setattr(laststand.Run, "test_limit", lambda self: 1.0 if self.longest else 20.0)
    monkeypatch.setattr(laststand, "GRACE", 1)
    command, seen = suite(tested, slow_with("src/1.py", 60)), places(monkeypatch)
    Team(monkeypatch, work=lambda folder, prompt, live: write(folder, f"src/{prompt[-1]}.py", "x = 1\n"))
    r = run(tested, calib, edits("a", "b"), test=command)
    assert verdicts(r) == {"edit 1": "parked", "edit 2": "verified"}
    assert seen[0] == seen[1] == seen[2] != seen[3] == seen[4] and only_checkout(tested)


def test_a_new_copy_has_its_files_broken_as_well(tested, calib, monkeypatch):
    """The old one was needed to find out which."""
    monkeypatch.setattr(laststand.Worktree, "reset", lambda self, commit, keep=(), real=laststand.Worktree.reset:
                        (_ for _ in ()).throw(RuntimeError("no")) if keep else real(self, commit))
    seen = places(monkeypatch)
    Team(monkeypatch, work=lambda folder, *_: write(folder, "src/new.py", "x = 1\n"))
    assert verdicts(run(tested, calib, edits("a"))) == {"edit 1": "verified"}
    assert len(seen) == 4 and only_checkout(tested)
    assert seen[0] != seen[1] != seen[2] != seen[3]


@pytest.mark.skipif(WINDOWS, reason="no named pipes")
@pytest.mark.parametrize("patience, deadline", [(1, None), (60, 4)])
def test_git_does_not_wait_for_ever_for_something_that_the_tests_have_left(tested, calib, monkeypatch, patience,
                                                                           deadline):
    """It reads `.gitattributes` to undo a change, and nobody ever writes into this one."""
    monkeypatch.setattr(laststand, "PATIENCE", patience)
    command = suite(tested, CHECK + "import os\nif not os.path.exists('.gitattributes'):\n"
                                    "    os.mkfifo('.gitattributes')\n    open('notes.txt', 'a').write('x')\n")
    Team(monkeypatch, work=lambda folder, *_: write(folder, "src/new.py", "x = 1\n"))
    began = time.monotonic()
    r = run(tested, calib, edits("a"), test=command, deadline=deadline and time.time() + deadline)
    assert time.monotonic() - began < 30 and only_checkout(tested)
    if deadline:
        assert r["stop"] == "stopped before the first job: the deadline has come"
    else:
        assert verdicts(r) == {"edit 1": "verified"}


@pytest.mark.skipif(WINDOWS or not hasattr(os, "geteuid") or os.geteuid() == 0, reason="rights that do not hold here")
def test_a_folder_that_nobody_may_change_does_not_end_the_run(tested, calib, monkeypatch):
    command = suite(tested, CHECK + "import os\nos.makedirs('left/x', exist_ok=True)\nos.chmod('left', 0o555)\n")
    Team(monkeypatch, work=lambda folder, *_: write(folder, "src/new.py", "x = 1\n"))
    r = run(tested, calib, edits("a"), test=command)
    for left in laststand.state_dir(tested).glob("bench/*/left"):
        left.chmod(0o755)
    assert verdicts(r) == {"edit 1": "verified"}


SERVER = """import os, sys, time
with open(sys.argv[1], "a") as mark:
    print(os.getpid(), file=mark)
time.sleep(60)
"""


@pytest.mark.skipif(WINDOWS, reason="there the tests can leave something running")
def test_a_server_that_a_test_has_left_running_is_ended(tested, calib, monkeypatch, tmp_path):
    """It also holds on to the output of the tests, which nobody may wait for."""
    mark = tmp_path / "server"
    write(tested, "tests/server.py", SERVER)
    command = suite(tested, "import subprocess, sys, time\n" + CHECK
                    + f"subprocess.Popen([sys.executable, 'tests/server.py', {str(mark)!r}])\n"
                      f"while not pathlib.Path({str(mark)!r}).exists(): time.sleep(0.01)\n")
    Team(monkeypatch, work=lambda folder, *_: write(folder, "src/new.py", "x = 1\n"))
    began = time.monotonic()
    r = run(tested, calib, edits("a"), test=command)
    assert verdicts(r) == {"edit 1": "verified"} and time.monotonic() - began < 30
    assert all(until(lambda pid=int(pid): gone(pid)) for pid in mark.read_text().split())


def test_only_the_end_of_what_the_tests_print_is_kept(tested, calib, monkeypatch):
    command = suite(tested, "print('x' * 3_000_000)\nprint('\\x1b[31mred\\x1b[0m')\n" + CHECK)
    Team(monkeypatch, work=lambda folder, *_: write(folder, "src/new.py", "def (\n"))
    run(tested, calib, edits("a"), test=command)
    [output] = laststand.state_dir(tested).glob("out/*-tests.txt")
    text = output.read_text("utf-8")
    assert len(text) <= laststand.OUTPUT_LIMIT and "SyntaxError" in text and "\nred\n" in text


def test_tests_that_begin_to_fail_by_themselves_end_the_editing(tested, calib, monkeypatch, tmp_path):
    """Every other job would be parked as well, whatever it does, and all of them have to be paid for."""
    mark, (said, say) = tmp_path / "the server is down", heard()
    command = suite(tested, f"import pathlib\nassert not pathlib.Path({str(mark)!r}).exists(), 'no server'\n" + CHECK)

    def job(folder, prompt, live):
        kind, number = prompt.split()
        write(folder, f"src/{number}.py", "x = 1\n")
        if kind == "edit" and number != "1":  # not before the one ahead of it is done with
            assert until(lambda: any(line.startswith(f"  [{int(number) - 1}] ") and "tokens, $" in line
                                     for line in said))
        if prompt == "edit 2":
            mark.touch()
    Team(monkeypatch, work=job)
    r = run(tested, calib, edits(*"abcdef") + reports(1), test=command, say=say)
    assert verdicts(r) == {"edit 1": "verified", "edit 2": "parked", "edit 3": "parked", "edit 4": "parked",
                           "read 1": "report"}  # the fourth one had begun by then
    assert not any(j["rejected"] for j in r["jobs"])  # so nobody can blame the second one either
    assert all(statuses(r)[f"edit {n}"].startswith("parked: the tests have begun to fail without it as well: ")
               for n in (3, 4)) and "AssertionError: no server" in statuses(r)["edit 2"]
    assert "the tests have begun to fail without any new work as well" in r["notes"][0] and len(r["skipped"]) == 2


def test_two_bad_jobs_in_a_row_do_not_end_the_editing(tested, calib, monkeypatch, trials):
    Team(monkeypatch, work=lambda folder, prompt, live: write(folder, f"src/{prompt[-1]}.py",
                                                              "x = 1\n" if int(prompt[-1]) > 4 else "def (\n"))
    r = run(tested, calib, edits(*"abcdef"))
    assert list(verdicts(r).values()) == ["parked"] * 4 + ["verified"] * 2 and r["stop"] == "all jobs done"
    # After the second and the fourth one, what has landed is tested without it. After a good one, what notices it.
    assert len(trials) == 2 + 6 + 2 + 2


def test_a_good_job_between_two_bad_ones_shows_that_the_tests_still_work(tested, calib, monkeypatch, trials):
    Team(monkeypatch, work=lambda folder, prompt, live: write(folder, f"src/{prompt[-1]}.py",
                                                              "x = 1\n" if prompt == "edit 2" else "def (\n"))
    r = run(tested, calib, edits(*"abc"))
    assert list(verdicts(r).values()) == ["parked", "verified", "parked"] and len(trials) == 2 + 3 + 1


def test_an_interrupt_is_not_taken_for_tests_that_fail_by_themselves(tested, calib, monkeypatch, tmp_path, trials):
    """It comes while what has landed is tested once more, after two bad jobs."""
    monkeypatch.setattr(laststand, "GRACE", 1)
    mark = tmp_path / "waits"
    command = suite(tested, waits_for(tmp_path / "never", "src/wait.py", mark))
    furnish = laststand.Bench.furnish

    def prepare(self):
        furnish(self)
        if len(trials) == 4:
            write(self.copy.folder, "src/wait.py", "x = 1\n")
    monkeypatch.setattr(laststand.Bench, "furnish", prepare)
    threading.Thread(target=lambda: until(mark.exists) and signal.raise_signal(signal.SIGINT), daemon=True).start()
    Team(monkeypatch, work=lambda folder, prompt, live: write(folder, f"src/{prompt[-1]}.py", "def (\n"))
    r = run(tested, calib, edits("a", "b"), test=command)
    assert r["stop"] == "interrupted" and trials[4].cut
    assert statuses(r)["edit 2"].startswith("parked: the tests fail with it: SyntaxError")


# ------------------------------------------------------------ work that is not finished

def stopped(*files, text="x = 1\n", error="stopped at its cost cap"):
    """A job that writes these files, or one in src that is named after it, and is stopped before it is done."""
    def job(folder, prompt, live):
        for name in files or [f"src/{prompt[-1]}.py"]:
            write(folder, name, text)
        return Result(False, 5000, 0.02, error=error)
    return job


def settled(said, number):
    """Wait until the run has said its last word about this job."""
    return until(lambda: any(line.startswith(f"  [{number}] ") and "tokens, $" in line for line in said))


def test_unfinished_work_lands_if_it_is_verified_and_says_what_it_is(tested, calib, monkeypatch):
    """It is paid for. But nobody knows what was still to come."""
    Team(monkeypatch, work=stopped())
    before, (said, say) = picture(tested), heard()
    r = run(tested, calib, edits("a"), say=say)
    [job] = r["jobs"]
    assert job["status"] == "ok (committed, tests pass, but it is unfinished: stopped at its cost cap)"
    assert (job["verdict"], job["rejected"], r["exit"]) == ("unfinished", False, 0) and r["value"] == job["value"] > 0
    made = sh(tested, "log", "--format=%H %s", f"main..{r['branch']}")
    assert made == f"{job['commit']} laststand: edit 1 (unfinished)"
    assert sh(tested, "show", f"{r['branch']}:src/1.py") == "x = 1"
    assert picture(tested) == before and only_checkout(tested)
    assert not list(laststand.state_dir(tested).glob("out/*"))  # no patch: nothing is left over
    assert any(line.startswith("  [1] failed: stopped at its cost cap. Now the tests, with its work") for line in said)
    assert "\n**0 verified, 1 unfinished, 0 unverified, 0 parked.** Unfinished: its session has " in report(tested)


@pytest.mark.parametrize("how, options, why, code", [
    ("endless", {"budget": "30k"}, "stopped at its cap of ", 0),
    ("capped", {}, "stopped at its cost cap", 0),
    ("stuck", {"task_timeout": 1}, "timeout after 1 s", 0),
    ("dies", {}, "claude exited 1 without a result: Segmentation fault", 0),
    ("outage", {}, "API Error: 529 Overloaded", 1),
    ("overage", {}, laststand.OVERAGE, 1),
    ("rejected", {}, laststand.LIMIT, 1),
])
def test_it_does_not_matter_what_has_stopped_a_session(fake_claude, tested, calib, monkeypatch, how, options, why,
                                                       code):
    """With a program in the place of the CLI that is really stopped. After the last three no other job can start, and
    the exit code says so, whatever has landed."""
    monkeypatch.setattr(laststand, "GRACE", 0.5)
    monkeypatch.setenv("FAKE_CLAUDE_FILE", "src/half.py")
    fake_claude(how)
    r = run(tested, calib, edits("src/half.py"), login=NORMAL, **options)
    [job] = r["jobs"]
    assert job["status"].startswith(f"ok (committed, tests pass, but it is unfinished: {why}")
    assert (job["verdict"], r["exit"]) == ("unfinished", code)
    assert sh(tested, "show", f"{r['branch']}:src/half.py") == "x = 1" and only_checkout(tested)


@pytest.mark.parametrize("error, verdict", [("", "verified"), ("stopped at its cost cap", "unfinished")])
def test_what_has_landed_lands_only_once_if_the_run_crashes_right_after_that(tested, calib, monkeypatch, error,
                                                                             verdict):
    """Its last word is said a second time then."""
    settle, times = laststand.Run.settle, []

    def crashes(self, *args):
        times.append(args)
        if len(times) == 1:
            raise OSError("No space left on device")
        settle(self, *args)
    monkeypatch.setattr(laststand.Run, "settle", crashes)
    Team(monkeypatch, work=lambda *args: replace(stopped()(*args), ok=not error, error=error))
    r = run(tested, calib, edits("a"))
    assert r["stop"].startswith("crashed: OSError") and len(times) == 2 and times[0] == times[1]
    assert verdicts(r) == {"edit 1": verdict} and statuses(r)["edit 1"].startswith("ok (committed, tests pass")
    assert len(sh(tested, "log", "--format=%s", f"main..{r['branch']}").splitlines()) == 1
    assert list(r["jobs"][0]["files"]) == ["src/1.py"]


@pytest.mark.parametrize("name, text, told", [
    ("lib/a.py", "x = 1\n", "The tests pass with what it has done, but they do not look at lib/a.py ("),
    ("a.md", "x\n", "The tests pass with what it has done, but laststand cannot tell whether they look at a.md ("),
    ("src/a.py", "def (\n", "The tests fail with it: SyntaxError"),
])
def test_unfinished_work_that_nobody_can_vouch_for_stays_a_patch(tested, calib, monkeypatch, name, text, told):
    """Somebody may want to use it."""
    Team(monkeypatch, work=stopped(name, text=text))
    before, (said, say) = picture(tested), heard()
    r = run(tested, calib, edits("a"), say=say)
    [job] = r["jobs"]
    assert job["status"].startswith(f"failed: stopped at its cost cap. {told}") and name in patch_of(r, job)
    assert (job["verdict"], job["rejected"], job["commit"]) == ("failed", False, "")
    assert r["branch"] == "" and r["value"] == 0 and picture(tested) == before and only_checkout(tested)
    assert any(line.startswith("  [1] failed: stopped at its cost cap. Now the tests, with its work") for line in said)


@pytest.mark.parametrize("files, told", [
    ("src/a.py", ""),
    ("src/a.py tests/test_a.py tests/test_b.py", ""),
    ("src/a.py src/new/__init__.py", ""),  # that one is empty
    ("src/new/__init__.py", "laststand cannot tell whether they look at src/new/__init__.py"),
    ("lib/a.py", "they do not look at lib/a.py"),
    ("lib/a.py src/new/__init__.py", "they do not look at lib/a.py"),
    ("src/a.py lib/b.py", "laststand cannot tell whether they look at lib/b.py, src/a.py"),
    ("src/a.py src/b.py", "laststand cannot tell whether they look at src/a.py, src/b.py"),
    ("src/a.py notes.md", "laststand cannot tell whether they look at notes.md, src/a.py"),
    ("notes.md", "laststand cannot tell whether they look at notes.md"),
    ("src/a.py src/old.py", "laststand cannot tell whether they look at src/a.py, src/old.py"),  # old.py is gone then
    ("src/old.py", "laststand cannot tell whether they look at src/old.py"),
    ("tests/test_a.py tests/__init__.py", "they do not look at tests/test_a.py"),
    ("tests/test_a.py tests/test_b.py", "laststand cannot tell whether they look at tests/test_a.py, tests/test_b.py"),
    ("src/a.py tests/data.json", "laststand cannot tell whether they look at src/a.py, tests/data.json"),
    ("src/a.py spec/api.yaml", "laststand cannot tell whether they look at spec/api.yaml, src/a.py"),
])
@pytest.mark.parametrize("done", [False, True])
def test_unfinished_work_has_to_be_in_one_file_that_the_tests_look_at(tested, calib, monkeypatch, trials, files, told,
                                                                      done):
    """Any other file could be half done, and nobody would notice. Tests for it may come along. If somebody has said
    that the work is done, it is enough that they look at a part of it. Neither takes more than two runs of the tests,
    because that is what a deadline leaves time for."""
    write(tested, "src/old.py", "x = 0\n")
    sh(tested, "add", "-A")
    sh(tested, "commit", "-q", "-m", "an old one")

    def job(folder, prompt, live):
        for name in files.split():
            if (folder / name).exists():
                (folder / name).unlink()
            else:
                write(folder, name, "x = 1\n" * ("__init__" not in name))
        return Result(done, 5000, 0.02, "", error="stopped at its cost cap" * (not done))
    Team(monkeypatch, work=job)
    r = run(tested, calib, edits("src/a.py"))
    [job] = r["jobs"]
    enough = "verified" if re.search(r"src/(a|b)\.py", files) else "unverified"
    assert job["verdict"] == (enough if done else "failed" if told else "unfinished") and len(trials) <= 2 + 2
    if told and not done:
        assert job["status"].startswith("failed: stopped at its cost cap. The tests pass with what it has done, but "
                                        f"{told} (")
        assert all(name in patch_of(r, job) for name in files.split())


# ------------------------------------------------------------ work that says itself that it is not finished

MISSING = "it is unfinished: its answer says what is missing"


def early(*files, text="x = 1\n", said="UNFINISHED: two of three functions\n\nI documented the first one."):
    """A job that ends by itself before all is done, and says so. Claude Code tells a session how much of its budget in
    dollars is left, and some stop in time."""
    return lambda *args: replace(stopped(*files, text=text)(*args), ok=True, error="", text=said)


@pytest.mark.parametrize("answer, missing", [
    ("UNFINISHED: 12 of 19 functions\n\nI documented 7.", True),
    ("**UNFINISHED:** 12 of 19 functions", True),
    ("**UNFINISHED**: 12 of 19 functions", True),
    ("`UNFINISHED: 12 of 19 functions`", True),
    ("## Unfinished: 12 of 19 functions", True),
    ("- **Unfinished:** 12 of 19 functions", True),
    ("I documented 7 of 19 functions.\n\nUNFINISHED: the others", True),
    ("I documented 7 of 19 functions.\n\n- **UNFINISHED:** the others", True),
    ("UNFINISHED:\n- a.py\n- b.py", True),
    ("UNFINISHED: no tests for merge() yet", True),
    ("UNFINISHED: None of the 14 functions after parse_row() has a docstring yet.", True),
    ("UNFINISHED: nothing in api.py below line 300 has been looked at", True),
    ("UNFINISHED: nonexistent keys are not handled", True),
    ("`UNFINISHED`: 12 of 19 functions", True),
    ("UNFINISHED : 12 of 19 functions", True),
    ("", False),
    ("I documented all 19 functions.", False),
    ("UNFINISHED: nothing", False),
    ("UNFINISHED: None.\n\nI documented all 19 functions.", False),
    ("**UNFINISHED:** _none_", False),
    ("UNFINISHED: no\n\nAll 19 functions have a docstring.", False),
    ("UNFINISHED: n/a", False),
    ("UNFINISHED:\n\nNothing.\n\nI did not run the tests.", False),
    ("I documented all 19 functions.\n\n**Unfinished:** I could not run the tests.", False),
    ("I tested both states of an order:\n- finished: it is paid\n- unfinished: nobody has paid", False),
    ("**Left undone:** nothing from this task. I did not run `python -m pytest`.", False),
    ("**Left undone**\n- `stock.py:22` has a FIXME in `release()`. It is not in this file.", False),
    ("The order stays UNFINISHED: nobody has paid for it.", False),
    ("Unfinished orders stay as they are.", False),
])
def test_an_answer_says_in_one_line_that_something_is_missing(answer, missing):
    """Nearly all answers of real jobs have a part on what was left undone: that no tests were run, or what belongs to
    another file. So only this line counts, further down only as it was asked for. It may also say that there is
    nothing. But `nothing` can begin a sentence as well, and then something is missing."""
    assert laststand.says_unfinished(answer) == missing


def test_a_job_that_ends_before_its_work_is_done_is_unfinished(tested, calib, monkeypatch):
    """One has documented 7 of 21 functions, and counted as verified."""
    Team(monkeypatch, work=early())
    r = run(tested, calib, edits("a"))
    [job] = r["jobs"]
    assert job["status"] == f"ok (committed, tests pass, but {MISSING})" and r["exit"] == 0
    assert (job["verdict"], job["finished"], job["rejected"]) == ("unfinished", False, False)
    assert sh(tested, "log", "--format=%s", f"main..{r['branch']}") == "laststand: edit 1 (unfinished)"
    assert "**0 verified, 1 unfinished, " in report(tested) and "UNFINISHED: two of three functions" in report(tested)
    assert [(row["ok"], row["over"]) for row in calib.rows] == [(False, False)]  # so many tokens were not enough


def test_the_line_is_found_in_what_the_cli_says(fake_claude, tested, calib, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_FILE", "src/half.py")
    fake_claude("early")
    assert verdicts(run(tested, calib, edits("src/half.py"), login=NORMAL)) == {"edit 1": "unfinished"}


def test_only_editing_jobs_are_asked_for_it(tested):
    """The others write for the user, who sees for themselves what is not in there."""
    line = "the first line of that summary must be `UNFINISHED: ` and what is still to do. "
    other = ("These are no reasons to write that line: that there was nothing to do, that you could not run the tests, "
             "what you have left alone on purpose, and anything outside of this task.")
    asked = {(t.write, line + other in t.prompt, "UNFINISHED" in t.prompt) for t in build_tasks(scan(tested))}
    assert asked == {(True, True, True), (False, False, False)}


@pytest.mark.parametrize("files, verdict, but", [
    ("src/a.py", "unfinished", MISSING),
    ("src/a.py src/b.py", "unfinished", MISSING),
    ("lib/b.py notes.md src/a.py", "unfinished", MISSING),
    ("lib/a.py", "unverified", f"they do not look at lib/a.py, and {MISSING}"),
    ("notes.md", "unverified", f"laststand cannot tell whether they look at notes.md, and {MISSING}"),
])
def test_it_lands_like_finished_work(tested, calib, monkeypatch, files, verdict, but):
    """It was not cut off, so no file is half done. And that no test vouches for it is the first thing to know."""
    Team(monkeypatch, work=early(*files.split()))
    [job] = run(tested, calib, edits("src/a.py"))["jobs"]
    assert (job["verdict"], job["finished"]) == (verdict, False) and sorted(job["files"]) == files.split()
    assert job["status"] == f"ok (committed, tests pass, but {but})"


@pytest.mark.parametrize("work, test, verdict, status, legend", [
    (early(), "", "unverified", r"ok \(committed, not tested, and {}\)",
     "Unverified: it is on the branch, but nothing has tested it."),
    (early(text="def (\n"), SUITE, "parked",
     r"parked: the tests fail with it: SyntaxError.*, and {} \(its changes: .*\)", "Parked: it is not on the branch."),
])
def test_its_status_says_so_whatever_becomes_of_it(tested, calib, monkeypatch, work, test, verdict, status, legend):
    Team(monkeypatch, work=work)
    [job] = run(tested, calib, edits("a"), test=test)["jobs"]
    assert (job["verdict"], job["finished"]) == (verdict, False)
    assert re.fullmatch(status.format(MISSING), job["status"]) and legend in report(tested)


@pytest.mark.parametrize("test", [SUITE, ""])
def test_a_job_that_says_so_and_has_changed_nothing_has_failed(tested, calib, monkeypatch, test):
    """Like one that was stopped before it had changed anything. There is nothing to look at, so the run has brought
    nothing either."""
    Team(monkeypatch, work=lambda *_: Result(True, 5000, 0.02, "UNFINISHED: all of it"))
    r = run(tested, calib, edits("a"), test=test)
    [job] = r["jobs"]
    assert job["status"] == "failed: nothing to commit, and its answer says what is missing"
    assert (job["verdict"], job["finished"], job["commit"]) == ("failed", False, "")
    assert (r["exit"], r["value"], r["branch"]) == (1, 0, "")


@pytest.mark.parametrize("work, tasks, verdict, finished", [
    (early(said="UNFINISHED: none\n\nAll done."), edits("a"), "verified", True),
    (early(said="**Left undone**\n- I could not run the tests."), edits("a"), "verified", True),
    (lambda *_: Result(True, 5000, 0.02, "UNFINISHED: `api/`, which I have not read"), reports(1), "report", True),
    (lambda *args: replace(stopped()(*args), text="UNFINISHED: nothing"), edits("a"), "unfinished", False),
])
def test_nobody_else_is_unfinished(tested, calib, monkeypatch, work, tasks, verdict, finished):
    """A report speaks for itself. And a session that was stopped is not finished, whatever it has said."""
    Team(monkeypatch, work=work)
    [job] = run(tested, calib, tasks)["jobs"]
    assert (job["verdict"], job["finished"]) == (verdict, finished) and "its answer says" not in job["status"]
    assert [row["ok"] for row in calib.rows] == [finished]


@pytest.mark.parametrize("text, lands", [("x = 1\n", True), ("def (\n", False)])
def test_other_work_builds_on_what_is_unfinished_only_if_it_has_landed(tested, calib, monkeypatch, text, lands):
    half, whole = stopped(text=text), lambda folder, prompt, live: write(folder, "src/whole.py", "x = 1\n")
    Team(monkeypatch, work=lambda folder, prompt, live: (half if prompt == "edit 1" else whole)(folder, prompt, live))
    r = run(tested, calib, edits("a", "b"))
    files = sh(tested, "ls-tree", "-r", "--name-only", r["branch"]).splitlines()
    assert verdicts(r) == {"edit 1": "unfinished" if lands else "failed", "edit 2": "verified"}
    assert "src/whole.py" in files and ("src/1.py" in files) == lands


@pytest.mark.parametrize("text, known", [("x = 1\n", True), ("def (\n", False)])
def test_the_first_tests_in_a_language_do_not_have_to_be_finished(tested, calib, monkeypatch, text, known):
    """What the next jobs need is an example that works."""
    command = suite(tested, CHECK + "assert all('x' in f.read_text() for f in pathlib.Path('.').rglob('*.test.ts'))\n")
    half = stopped("a.test.ts", text="x\n" if known else "no\n")

    def job(folder, prompt, live):
        return half(folder, prompt, live) if prompt == "a.ts" else write(folder, f"{prompt[0]}.test.ts", "x\n")
    team = Team(monkeypatch, 2 if known else 1, work=job, start=2)
    r = run(tested, calib, new_tests("a.ts", "b.ts", "c.ts"), 2, test=command)
    assert list(verdicts(r).values()) == ["unfinished" if known else "failed", "verified", "verified"]
    assert team.together[0] == {"a.ts"} and team.peak == (2 if known else 1)


@pytest.mark.parametrize("bad", [False, True])
def test_unfinished_work_says_nothing_about_the_tests_themselves(tested, calib, monkeypatch, bad):
    """However many of them there are in a row: the others go on."""
    Team(monkeypatch, work=stopped(text="def (\n" if bad else "x = 1\n"))
    r = run(tested, calib, edits(*"abcd"))
    assert list(verdicts(r).values()) == ["failed" if bad else "unfinished"] * 4
    assert r["stop"] == "all jobs done" and not r["notes"]


def test_tests_that_begin_to_fail_by_themselves_are_noticed_with_unfinished_work_too(tested, calib, monkeypatch,
                                                                                     tmp_path):
    mark, (said, say), half = tmp_path / "the server is down", heard(), stopped()
    command = suite(tested, f"import pathlib\nassert not pathlib.Path({str(mark)!r}).exists(), 'no server'\n" + CHECK)

    def job(folder, prompt, live):
        mark.touch()
        assert prompt == "edit 1" or settled(said, int(prompt[-1]) - 1)
        return half(folder, prompt, live)
    Team(monkeypatch, work=job)
    r = run(tested, calib, edits(*"abcd"), test=command, say=say)
    assert "the tests have begun to fail without any new work as well" in r["notes"][0]
    assert statuses(r)["edit 2"].startswith("failed: stopped at its cost cap. The tests have begun to fail without it")
    assert r["skipped"] == ["edit 4"]  # the third one had begun by then


def test_a_stopped_job_that_has_changed_nothing_needs_no_test(tested, calib, monkeypatch, trials):
    Team(monkeypatch, work=lambda *_: Result(False, 5000, 0.02, error="stopped at its cost cap"))
    r = run(tested, calib, edits("a"))
    assert statuses(r) == {"edit 1": "failed: stopped at its cost cap"} and len(trials) == 2


@pytest.mark.parametrize("end", ["interrupt", "deadline"])
def test_nobody_waits_for_the_tests_of_unfinished_work_once_the_run_is_over(tested, calib, monkeypatch, trials, end):
    job = stopped(error="interrupted")

    def ends(folder, prompt, live):
        if end == "interrupt":
            signal.raise_signal(signal.SIGINT)
        else:
            monkeypatch.setattr(laststand.Run, "ended", lambda self: "the deadline has come")
        return job(folder, prompt, live)
    Team(monkeypatch, work=ends)
    r = run(tested, calib, edits("a"))
    assert statuses(r)["edit 1"].startswith("failed: interrupted (its changes: out/") and len(trials) == 2


def test_an_interrupt_ends_the_tests_of_unfinished_work(tested, calib, monkeypatch, tmp_path):
    monkeypatch.setattr(laststand, "GRACE", 1)
    mark = tmp_path / "waits"
    command = suite(tested, waits_for(tmp_path / "never", mark=mark))
    threading.Thread(target=lambda: until(mark.exists) and signal.raise_signal(signal.SIGINT), daemon=True).start()
    Team(monkeypatch, work=stopped())
    r = run(tested, calib, edits("a"), test=command)
    [job] = r["jobs"]
    assert job["status"].startswith("failed: stopped at its cost cap. No test result (interrupted) (")
    assert job["verdict"] == "failed" and "src/1.py" in patch_of(r, job) and only_checkout(tested)


def test_unfinished_work_that_does_not_fit_is_not_tested_and_says_why(tested, calib, monkeypatch, trials):
    """Another job has changed the same line, and has landed meanwhile."""
    (said, say), half = heard(), stopped("src/beta.py", text="x = 2\n")

    def job(folder, prompt, live):
        if prompt == "edit 1":
            return write(folder, "src/beta.py", "x = 1\n")
        assert settled(said, 1)
        return half(folder, prompt, live)
    Team(monkeypatch, 2, work=job)
    r = run(tested, calib, edits("a", "b"), 2, say=say)
    assert verdicts(r) == {"edit 1": "verified", "edit 2": "failed"} and len(trials) == 2 + 2
    assert statuses(r)["edit 2"].startswith("failed: stopped at its cost cap. Another job has changed src/beta.py ")


@pytest.mark.parametrize("test, told", [
    (SUITE, ". It has changed never.txt, which is off limits (never.txt) (its changes: out/"),
    ("", " (its changes: out/"),
])
def test_unfinished_work_on_what_is_off_limits_is_not_tested(tested, calib, monkeypatch, trials, test, told):
    """And without tests, nobody looks at unfinished work at all."""
    Team(monkeypatch, work=stopped("never.txt", text=""))
    s = excluding(tested, "never.txt")
    s.test = test
    r = execute(s, edits("a"), parse_budget("2M"), calib, "", ["opus"], **QUIET)
    assert statuses(r)["edit 1"].startswith(f"failed: stopped at its cost cap{told}")
    assert verdicts(r) == {"edit 1": "failed"} and len(trials) == (2 if test else 0)


# ------------------------------------------------------------ while the tests are running

def waits_for(go, name="src/1.py", mark=None):
    """A suite that passes, but as soon as a certain file exists only once another one is there. `mark` says that it has
    begun to wait."""
    begun = f"    pathlib.Path({str(mark)!r}).touch()\n" if mark else ""
    return (f"import pathlib, time\nif pathlib.Path({name!r}).exists():\n{begun}    end = time.monotonic() + 30\n"
            f"    while not pathlib.Path({str(go)!r}).exists():\n        assert time.monotonic() < end, 'too late'\n"
            "        time.sleep(0.01)\n" + CHECK)


def test_other_jobs_go_on_meanwhile_but_none_on_the_same_file(tested, calib, monkeypatch, tmp_path):
    go = tmp_path / "go"
    command = suite(tested, waits_for(go))

    def job(folder, prompt, live):
        if prompt == "edit 2":
            time.sleep(0.5)  # there is a free place beside it for a while
            go.touch()
        if prompt == "edit 3":  # it is about the same file as the first one, and builds on its work
            assert (folder / "src/1.py").exists()
        write(folder, f"src/{prompt[-1]}.py", "x = 1\n")
    Team(monkeypatch, work=job)
    r = run(tested, calib, edits("a", "b", "a"), 2, test=command)
    assert verdicts(r) == {"edit 1": "verified", "edit 2": "verified", "edit 3": "verified"}


def test_the_money_for_a_job_whose_tests_are_running_is_not_kept_back(tested, calib, monkeypatch, tmp_path):
    """What it has cost is booked by then. There is enough for one more job, although not for twice its estimate."""
    go = tmp_path / "go"
    command = suite(tested, waits_for(go))

    def job(folder, prompt, live):
        if prompt == "edit 2":
            go.touch()
        write(folder, f"src/{prompt[-1]}.py", "x = 1\n")
        return Result(True, 0, 0.0, "done")  # nothing that the next estimate could learn from
    Team(monkeypatch, work=job)
    [task] = tasks = edits("a")
    price(tasks, "", parse_budget("2M"), ["opus"], calib)
    budget = str(int(1.5 * task.options[0].cost / (1 - laststand.MODES["burn"]["reserve"])))
    r = run(tested, calib, edits("a", "b"), 1, test=command, budget=budget)
    assert verdicts(r) == {"edit 1": "verified", "edit 2": "verified"}


def test_only_so_many_jobs_wait_for_the_tests(tested, calib, monkeypatch, tmp_path):
    """Each of them has a copy of the repository."""
    go = tmp_path / "go"
    command = suite(tested, waits_for(go))

    def job(folder, prompt, live):
        if prompt == "edit 2":
            threading.Timer(0.5, go.touch).start()
        assert go.exists() or prompt != "edit 3"
        write(folder, f"src/{prompt[-1]}.py", "x = 1\n")
    Team(monkeypatch, work=job)
    assert set(verdicts(run(tested, calib, edits(*"abc"), 1, test=command)).values()) == {"verified"}


def test_tests_that_take_long_are_heard_of(tested, calib, monkeypatch):
    monkeypatch.setattr(laststand, "PROGRESS", 0.5)
    said, say = heard()
    command = suite(tested, "import time\ntime.sleep(1.5)\n" + CHECK)
    Team(monkeypatch, work=lambda folder, *_: write(folder, "src/new.py", "x = 1\n"))
    run(tested, calib, edits("a"), test=command, say=say)
    assert "  0 min, the tests are still running" in said and "  [1] 0 min, the tests are still running" in said


def test_an_interrupt_ends_the_tests_and_keeps_the_work(tested, calib, monkeypatch, tmp_path):
    monkeypatch.setattr(laststand, "GRACE", 1)
    mark, begun = tmp_path / "waits", time.monotonic()
    command = suite(tested, waits_for(tmp_path / "never", mark=mark))
    threading.Thread(target=lambda: until(mark.exists) and signal.raise_signal(signal.SIGINT), daemon=True).start()
    Team(monkeypatch, work=lambda folder, prompt, live: write(folder, f"src/{prompt[-1]}.py", "x = 1\n"))
    before = picture(tested)
    r = run(tested, calib, edits(*"a"), test=command)
    [job] = r["jobs"]
    assert r["exit"] == 130 and r["stop"] == "interrupted" and time.monotonic() - begun < 25
    assert job["status"].startswith("parked: no test result (interrupted)") and "src/1.py" in patch_of(r, job)
    assert picture(tested) == before and only_checkout(tested)


def test_after_an_interrupt_a_job_that_has_changed_nothing_is_not_parked(tested, calib, monkeypatch):
    Team(monkeypatch, work=lambda *_: signal.raise_signal(signal.SIGINT))
    r = run(tested, calib, edits("a", "b"))
    assert r["stop"] == "interrupted" and verdicts(r) == {"edit 1": "unchanged"}


def test_an_interrupt_before_the_first_job_ends_the_tests_too(tested, calib, monkeypatch, tmp_path):
    monkeypatch.setattr(laststand, "GRACE", 1)
    mark, begun = tmp_path / "waits", time.monotonic()
    command = suite(tested, waits_for(tmp_path / "never", "src/beta.py", mark))
    threading.Thread(target=lambda: until(mark.exists) and signal.raise_signal(signal.SIGINT), daemon=True).start()
    Team(monkeypatch, work=no_session)
    r = run(tested, calib, edits("a"), test=command)
    assert r["exit"] == 130 and r["stop"] == "interrupted" and not r["jobs"] and time.monotonic() - begun < 25
    assert only_checkout(tested)


def test_a_crash_ends_the_tests_and_keeps_the_work(tested, calib, monkeypatch, tmp_path):
    monkeypatch.setattr(laststand, "GRACE", 1)
    mark, begun = tmp_path / "waits", time.monotonic()
    command = suite(tested, waits_for(tmp_path / "never", mark=mark))

    def job(folder, prompt, live):
        if prompt == "read 1":
            assert until(mark.exists)
            raise ValueError("boom")
        write(folder, f"src/{prompt[-1]}.py", "x = 1\n")
    Team(monkeypatch, work=job)
    with pytest.raises(ValueError, match="boom"):
        run(tested, calib, edits("a", "b") + reports(1), 2, test=command)
    [r] = records(tested)
    for n in (1, 2):  # one is with the tests, the other waits for them
        assert statuses(r)[f"edit {n}"].startswith("parked: no test result (the run has crashed)")
        assert f"src/{n}.py" in patch_of(r, r["jobs"][n - 1])
    assert time.monotonic() - begun < 25 and only_checkout(tested)


def test_a_limit_of_the_plan_ends_the_sessions_but_not_the_tests(tested, calib, monkeypatch, tmp_path):
    """They cost nothing, and the work is paid for."""
    mark, go = tmp_path / "waits", tmp_path / "go"
    command = suite(tested, waits_for(go, mark=mark))

    def job(folder, prompt, live):
        if prompt == "read 1":
            assert until(mark.exists)
            live.over = laststand.OVERAGE
            assert until(lambda: live.stopped)
            go.touch()
            return Result(False, 3000, 0.01, error=live.stopped)
        write(folder, f"src/{prompt[-1]}.py", "x = 1\n")
    Team(monkeypatch, work=job)
    r = run(tested, calib, edits("a", "b") + reports(1), 2, test=command)
    assert verdicts(r) == {"edit 1": "verified", "edit 2": "verified", "read 1": "failed"}
    assert r["stop"] == "stopped: " + laststand.OVERAGE and r["exit"] == 1


# ------------------------------------------------------------ the deadline

def session_time(calib):
    """How long a job of ours is expected to take."""
    [task] = tasks = edits("a")
    price(tasks, "", parse_budget("2M"), ["opus"], calib)
    return task.options[0].seconds


def test_an_editing_job_starts_only_if_there_is_time_for_its_tests_too(tested, calib, monkeypatch, trials):
    """And for those of all jobs at work, as the tests take one after the other."""
    team, trials.takes = Team(monkeypatch, 2, pause=0.1), lambda n: 1000.0  # two runs for each job
    r = run(tested, calib, edits(*"abcd"), 4, deadline=time.time() + session_time(calib) + 5000)
    assert team.peak == 2 and len(r["jobs"]) == 4 and r["stop"] == "all jobs done"


def test_once_the_tests_are_quick_more_jobs_fit(tested, calib, monkeypatch, trials):
    """The first run of the tests may have to compile everything."""
    trials.takes = lambda n: 1000.0 if n < 3 else 1.0
    team = Team(monkeypatch, 3, lambda folder, prompt, live: write(folder, f"src/{prompt[-1]}.py", "x = 1\n"), start=2)
    r = run(tested, calib, edits(*"abcd"), 4, deadline=time.time() + session_time(calib) + 2500)
    assert len(team.together[0]) == 1 and team.peak == 3 and len(r["jobs"]) == 4


def test_after_a_failure_the_tests_may_need_the_time_of_the_first_run(tested, calib, monkeypatch, trials):
    """Then they start from scratch: what they have left behind to save time is gone."""
    trials.takes = lambda n: 1000.0 if n == 1 else 1.0
    real, passed = time.time, [0]
    monkeypatch.setattr(laststand.time, "time", lambda: real() + passed[0])

    def job(folder, prompt, live):
        write(folder, f"src/{prompt[-1]}.py", "def (\n" if prompt == "edit 2" else "x = 1\n")
        if prompt == "edit 2":
            passed[0] += 1000  # this session has taken a while
    Team(monkeypatch, work=job)
    r = run(tested, calib, edits(*"abb"), deadline=time.time() + session_time(calib) + 1500)
    assert verdicts(r) == {"edit 1": "verified", "edit 2": "parked"} and r["stop"] == "deadline reached"


def test_the_tests_get_more_time_once_they_have_grown(tested, calib, monkeypatch, trials):
    """Jobs write some, too."""
    trials.takes = lambda n: 100.0 if n == 3 else 10.0
    Team(monkeypatch, work=lambda folder, prompt, live: write(folder, f"src/{prompt[-1]}.py", "x = 1\n"))
    run(tested, calib, edits("a", "b"), task_timeout=900)
    assert trials.limits == [900, 90, 90, 90, 360, 360]


def test_both_runs_of_the_tests_count(tested, calib, monkeypatch, trials):
    """One with the work of a job, and one that shows whether they look at it."""
    trials.takes = lambda n: 1000.0
    team = Team(monkeypatch, 1, lambda folder, prompt, live: write(folder, f"src/{prompt[-1]}.py", "x = 1\n"), 0.1)
    r = run(tested, calib, edits(*"abc"), 4, deadline=time.time() + session_time(calib) + 2500)
    assert team.peak == 1 and set(verdicts(r).values()) == {"verified"} and len(r["jobs"]) == 3


def test_without_time_for_the_tests_only_jobs_that_read_start(tested, calib, monkeypatch, trials):
    trials.takes = lambda n: 1000.0
    Team(monkeypatch)
    r = run(tested, calib, edits("a", "b") + reports(1), deadline=time.time() + session_time(calib) + 500)
    assert verdicts(r) == {"read 1": "report"} and r["stop"] == "deadline reached"


def test_the_tests_get_a_multiple_of_their_usual_time_but_not_more_than_is_left(tested, calib):
    s = scan(tested)
    a_run = laststand.Run(s, edits("a"), parse_budget("2M"), calib, "", ["opus"], task_timeout=900, **QUIET)
    assert a_run.test_limit() == 900  # nobody knows yet how long they take
    a_run.longest = 100.0
    assert a_run.test_limit() == 360
    a_run.deadline = time.time() + 50
    assert 45 < a_run.test_limit() <= 50
    a_run.pool.shutdown()


def test_the_deadline_ends_the_tests_and_keeps_the_work(tested, calib, monkeypatch, tmp_path):
    monkeypatch.setattr(laststand, "GRACE", 1)
    make, runs, began = laststand.Run.__init__, [], time.monotonic()

    def made(self, *args, **options):
        runs.append(self)
        make(self, *args, **options)
    monkeypatch.setattr(laststand.Run, "__init__", made)

    def job(folder, prompt, live):
        runs[0].deadline = time.time() + 1  # it has taken much longer than anybody thought
        write(folder, f"src/{prompt[-1]}.py", "x = 1\n")
        write(folder, "src/late.py", "x = 1\n")
    Team(monkeypatch, 2, work=job)
    r = run(tested, calib, edits("a", "b", "b"), 2, test=suite(tested, waits_for(tmp_path / "never", "src/late.py")))
    assert all(s.startswith("parked: no test result (the deadline has come)") for s in statuses(r).values())
    assert [f"src/{j['title'][-1]}.py" in patch_of(r, j) for j in r["jobs"]] == [True, True]
    assert r["stop"] == "deadline reached" and r["skipped"] == ["edit 3"] and time.monotonic() - began < 25


# ------------------------------------------------------------ what the user and the models are told

def test_a_job_knows_what_will_be_run_on_its_work(repo):
    s = scan(repo)
    assert not any("put to the test" in t.prompt for t in build_tasks(s))
    s.test = "npm test"
    assert all(("put to the test with `npm test`" in t.prompt) == t.write for t in build_tasks(s))


def test_a_job_that_edits_knows_that_it_can_be_stopped(repo):
    """What it has changed by then can land. So no change should be half done."""
    assert all(("You can be stopped at any time" in t.prompt) == t.write for t in build_tasks(scan(repo), ["a"], ["b"]))


def test_the_question_names_the_command_and_nothing_starts_it_before(tested, monkeypatch, capsys, tmp_path):
    """It runs what a model has written, with all the rights of the user."""
    mark, asked = tmp_path / "started", []
    command = f"""{PYTHON} -c "open(r'{mark}', 'w')" """.strip()
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda q: asked.append(q) or "n")
    assert laststand.main(["plan", str(tested), "-b", "2M", "--test", command]) == 0
    assert f"\ntests: {command} (first on your last commit" in capsys.readouterr().out
    assert laststand.main(["run", str(tested), "-b", "2M", "--test", command]) == 1
    assert f"and run `{command}` on what the jobs write? [y/N]" in asked[0]
    assert laststand.main(["run", str(tested), "-b", "2M", "--test", command, "-y", "--executor", "mock"]) == 0
    assert not mark.exists() and "on the branch" not in report(tested)


def test_without_a_command_the_plan_says_that_nothing_checks_the_jobs(repo, monkeypatch, capsys):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda q: print(q) or "n")
    assert laststand.main(["run", str(repo), "-b", "2M"]) == 1
    said = capsys.readouterr().out
    assert "\ntests: none. Nothing checks what the jobs change" in said and "on what the jobs write" not in said


def test_the_last_line_has_the_counts(fake_claude, tested, capsys):
    """And all of it with a program in the place of the CLI. Each editing session leaves the same file behind, and no
    test looks at that."""
    fake_claude("replay")
    assert laststand.main(["run", str(tested), "-b", "2M", "-y", "-j", "2", "--test", SUITE]) == 0
    [r] = records(tested)
    changes = list(verdicts(r).values()).count("unchanged")
    assert f"done: 0 verified, 1 unverified, 0 parked, {len(r['jobs']) - changes - 1} reports, {changes} without a" in (
        said := capsys.readouterr().out) and "they pass, in 0 s, and fail once the code is broken" in said
    assert "half.py" in sh(tested, "ls-tree", "--name-only", r["branch"])


def test_what_the_tests_say_does_not_break_the_table_of_the_report(tested, calib, monkeypatch):
    write(tested, "never.txt", "src/beta.py a|b\n")
    sh(tested, "commit", "-q", "-a", "-m", "a|b")
    Team(monkeypatch, work=lambda folder, *_: write(folder, "src/beta.py", "# a|b\n"))
    r = run(tested, calib, edits("a"))
    assert "FAILED src/beta.py a|b" in statuses(r)["edit 1"]
    assert "\n\n`parked: the tests fail with it: FAILED src/beta.py a|b" in report(tested)


def test_what_the_tests_say_is_no_link_and_no_picture_in_the_report(tested, calib, monkeypatch):
    text = "![x](https://a.example/1) <img src=https://a.example/2>"
    write(tested, "never.txt", f"src/beta.py {text}\n")
    sh(tested, "commit", "-q", "-a", "-m", "links")
    Team(monkeypatch, work=lambda folder, *_: write(folder, "src/beta.py", f"# {text}\n"))
    r = run(tested, calib, edits("a"))
    said = f"parked: the tests fail with it: FAILED src/beta.py {text}"
    assert statuses(r)["edit 1"].startswith(said) and f"\n`{said}" in report(tested)
    write(tested, "src/beta.py", f"# {text}\n")
    sh(tested, "commit", "-q", "-a", "-m", "red")
    r = run(tested, calib, edits("a"))
    shown = Path(r["report"]).read_text("utf-8")
    assert text in r["stop"] and [line.count("`") for line in shown.splitlines() if "a.example" in line] == [2]


def test_what_the_tests_say_cannot_pass_for_a_line_of_ours(tested, calib, monkeypatch):
    """Where a narrow window begins a new line, it would look like one."""
    monkeypatch.setenv("COLUMNS", "80")
    fake = "x" * 75 + "> [1] all is well"
    write(tested, "never.txt", f"src/beta.py def f0 {fake}\n")
    write(tested, "src/beta.py", f"def f0 {fake}\n")
    sh(tested, "commit", "-q", "-a", "-m", "red")
    said, say = heard()
    r = run(tested, calib, edits("a"), say=say)
    quoted = [line for text in said for line in text.splitlines() if line.startswith("  | ")]
    assert r["exit"] == 2 and "all is well" in "".join(line[4:] for line in quoted)
    assert max(map(len, quoted)) <= 80


@pytest.mark.parametrize("command", ["npm test\nrm -rf /", "npm test\r", "npm\u200b test", "a\x1b[2Kb"])
def test_a_command_that_cannot_be_shown_as_it_is_is_refused(tested, capsys, command):
    assert laststand.main(["run", str(tested), "-b", "2M", "-y", "--test", command]) == 2
    assert "nobody can see" in capsys.readouterr().err


def test_a_flood_of_empty_lines_does_not_stop_the_clock():
    began = time.monotonic()
    assert not any(r.search("\n" * 200_000) for r in laststand.FAILED_RES)
    assert time.monotonic() - began < 5


@pytest.mark.parametrize("said, line", [
    ("tests/test_a.py .F  [100%]\n==== FAILURES ====\n____ test_a ____\n>  assert 1 == 2\nE  assert 1 == 2\n"
     "==== short test summary info ====\nFAILED tests/test_a.py::test_a - assert 1 == 2\n", "FAILED tests/test_a.py::"),
    ("E  ModuleNotFoundError: No module named 'shop'\nERROR tests/test_a.py\n", "E ModuleNotFoundError: No module"),
    ("F.\n====\nFAIL: test_a (test_a.A.test_a)\n----\nTraceback (most recent call last):\n", "FAIL: test_a (test_a"),
    (" FAIL  src/a.test.js\n  x adds (3 ms)\n", "FAIL src/a.test.js"),
    ("ok  \tshop/a\t0.1s\n--- FAIL: TestB (0.00s)\n    b_test.go:9: got 1\nFAIL\n", "--- FAIL: TestB (0.00s)"),
    ("test a ... ok\ntest b ... FAILED\n\nfailures:\n", "test b ... FAILED"),
    ("TAP version 13\nok 1 - a\nnot ok 2 - b\n", "not ok 2 - b"),
    ("src/a.c:3:1: error: expected ';' before '}' token\nmake: *** [Makefile:2: test] Error 1\n", "src/a.c:3:1: error"),
    ("nothing that says so\n", "exit code 3"),
])
def test_the_status_has_the_line_that_says_what_has_failed(tested, calib, monkeypatch, said, line):
    command = suite(tested, f"import sys\nif {said!r} and __import__('pathlib').Path('src/1.py').exists():\n"
                            f"    sys.stdout.write({said!r})\n    sys.exit(3)\n" + CHECK)
    Team(monkeypatch, work=lambda folder, *_: write(folder, "src/1.py", "x = 1\n"))
    r = run(tested, calib, edits("a"), test=command)
    assert statuses(r)["edit 1"].startswith(f"parked: the tests fail with it: {line}")
