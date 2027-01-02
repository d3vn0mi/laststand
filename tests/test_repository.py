"""The documents say what the code does."""
import json
import os
import re
import shlex
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

import conftest
import laststand
from conftest import QUIET, writer_stub

ROOT = Path(laststand.__file__).resolve().parent
README = (ROOT / "README.md").read_text(encoding="utf-8")
PAGES = sorted(p.relative_to(ROOT).as_posix() for p in [*ROOT.glob("*.md"), *ROOT.glob("docs/*.md")])
SCRIPTS_PAGE = (ROOT / "docs/scripts.md").read_text(encoding="utf-8")
USE_CASES = (ROOT / "docs/use-cases.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("tag, ok", [(f"v{laststand.VERSION}", True), ("v9.9.9", False)])
def test_release_notes_exist_for_this_version_only(tag, ok):
    p = subprocess.run([sys.executable, ROOT / "scripts" / "release_notes.py", tag],
                       capture_output=True, encoding="utf-8")
    assert (p.returncode == 0) == ok and bool(p.stdout.strip()) == ok, p.stderr
    assert "## [" not in p.stdout  # one version's notes, not the whole file


def test_citation_names_this_version():
    assert f"\nversion: {laststand.VERSION}\n" in (ROOT / "CITATION.cff").read_text(encoding="utf-8")


WORKFLOW = ROOT / ".github/workflows/ci.yml"


@pytest.mark.skipif(not WORKFLOW.exists(), reason="the source package does not have it")
def test_machines_that_share_the_tests_do_all_of_them_together(monkeypatch):
    """What none of them does would never run, and nobody would see that."""
    shares = {"all others": [""]}
    for machine, share in re.findall(r'\{ (.+), share: "(.+)" \}', WORKFLOW.read_text(encoding="utf-8")):
        shares.setdefault(machine, []).append(share)
    assert len(shares) > 1
    for machine, parts in shares.items():
        done = []
        for part in parts:
            monkeypatch.setenv("TEST_SHARE", part)
            conftest.pytest_collection_modifyitems(items := list(range(9)))
            done += items
        assert sorted(done) == list(range(9)), machine


@pytest.mark.parametrize("page", [*ROOT.glob("*.md"), *ROOT.glob("docs/*.md")], ids=lambda page: page.name)
def test_every_table_is_whole(page):
    """An empty line ends one, and what comes after it is shown as a lot of strokes."""
    text = re.sub(r"^```.*?^```$", "", page.read_text(encoding="utf-8"), flags=re.S | re.M)
    for table in re.findall(r"(?:^\|.*\n)+", text, re.M):
        head, line, *rows = table.splitlines()
        assert re.fullmatch(r"\|(:?-+:?\|)+", line) and rows, head
        assert len({len(re.findall(r"(?<!\\)\|", row)) for row in (head, line, *rows)}) == 1, head


def test_readme_documents_every_option(capsys):
    with pytest.raises(SystemExit):
        laststand.main(["run", "--help"])
    options = set(re.findall(r"(?<!\w)--[a-z][a-z-]+", capsys.readouterr().out)) - {"--help", "--smart-model"}
    table = README.split("## Options")[1].split("\n## ")[0]
    assert options and {o for o in options if o not in table} == set()


def test_every_file_that_no_model_may_read_is_named():
    listed = re.findall(r"`([^`]+)`", (ROOT / "SECURITY.md").read_text(encoding="utf-8")
                        .split("Files that usually hold secrets")[1].split("\n- ")[0])
    assert [f"**/{name}" for name in listed] == list(laststand.SECRETS)


SETTINGS_PAGE = (ROOT / "docs" / "settings.md").read_text(encoding="utf-8")
JOBS_PAGE = (ROOT / "docs" / "jobs.md").read_text(encoding="utf-8")


def table(page, heading):
    """The cells of the table below a heading, by what is in the first one."""
    rows = re.findall(r"^\| `([\w-]+)` \|(.*)\|$", page.split(f"\n## {heading}\n")[1].split("\n## ")[0], re.M)
    return {name: [cell.strip() for cell in rest.split(" | ")] for name, rest in rows}


def test_documented_costs_and_worths_are_the_ones_in_the_code():
    rows = table((ROOT / "docs" / "how-it-works.md").read_text(encoding="utf-8"), "Jobs")
    assert set(rows) == set(laststand.KINDS)
    for name, kind in laststand.KINDS.items():
        numbers = [float(cell.replace(",", "")) for cell in rows[name][-3:]]
        assert numbers == [kind.value, kind.tokens, kind.per_token], name


ENDINGS = {  # of each language that the page names
    "Astro": ".astro", "C": ".c .h", "C#": ".cs", "C++": ".cc .cpp .cxx .hh .hpp .hxx", "Clojure": ".clj .cljs .cljc",
    "Dart": ".dart", "Elixir": ".ex", "Erlang": ".erl", "F#": ".fs", "Gleam": ".gleam", "Go": ".go",
    "Groovy": ".groovy", "Haskell": ".hs", "Java": ".java", "JavaScript": ".js .jsx .mjs .cjs", "Julia": ".jl",
    "Kotlin": ".kt", "Lua": ".lua", "MATLAB": ".m", "Objective-C": ".m .mm", "OCaml": ".ml", "Perl": ".pl .pm .t",
    "PHP": ".php", "PowerShell": ".ps1 .psm1", "Python": ".py", "R": ".r", "Ruby": ".rb", "Rust": ".rs",
    "Scala": ".scala", "shell": ".sh .bash .zsh .ksh .bats", "Solidity": ".sol", "Svelte": ".svelte",
    "Swift": ".swift", "TypeScript": ".ts .tsx .mts .cts", "Vue": ".vue", "Zig": ".zig",
}


def test_the_page_says_what_laststand_can_do_in_each_language():
    page = (ROOT / "docs" / "how-it-works.md").read_text(encoding="utf-8").split("\n## Languages\n")[1]
    rows = re.findall(r"^\| (.+) \| (yes|no) \| (yes|no) \|$", page.split("\n## ")[0], re.M)
    said = {name: (finds, breaks) for names, finds, breaks in rows for name in names.split(", ")}
    assert set(said) == set(ENDINGS)
    assert {ending for endings in ENDINGS.values() for ending in endings.split()} == laststand.CODE_EXT
    runs = {".py", *laststand.JS, *(ending for _, of, _ in laststand.TEST_TOOLS for ending in of)}
    for name, endings in ENDINGS.items():
        source = {ending for ending in endings.split() if not laststand.is_test_path(f"a{ending}")}
        can = tuple("yes" if source <= those else "no" for those in (runs, laststand.BROKEN.keys()))
        assert said[name] == can, name


def test_every_setting_is_documented_with_what_it_is_by_default():
    rows, built_in = table(SETTINGS_PAGE, "All settings"), laststand.BUILT_IN["settings"]
    assert set(rows) == set(laststand.SETTINGS)
    assert [name for name in rows if rows[name][1] in ("yes", "fewer")] == list(laststand.FOR_REPOSITORIES)
    assert {name for name in rows if rows[name][1] == "yes"} == set(laststand.ADD_UP)  # others only narrow
    assert [name for name in rows if rows[name][1] == "if you agree"] == list(laststand.ON_REQUEST)
    assert {rows[name][1] for name in rows} == {"yes", "no", "fewer", "if you agree"}
    for name, (*_, unless) in rows.items():
        if unless.startswith("`"):
            assert tomllib.loads(f"it = {unless.strip('`')}")["it"] == built_in[name], name
        else:
            assert not built_in.get(name) or name == "code", name


def test_every_mode_is_documented_with_its_settings():
    rows = table(SETTINGS_PAGE, "Modes")
    assert set(rows) == set(laststand.MODES)
    for name, (_, reserve, jobs, more) in rows.items():
        said = f"reserve = {reserve}\njobs = {jobs}\n{more}".replace("`", "")
        assert tomllib.loads(said) == tomllib.loads(laststand.CATALOG)["mode"][name], name


def test_every_key_of_a_job_is_documented_with_what_it_is_by_default():
    rows = table(JOBS_PAGE, "All keys")
    assert list(rows) == list(laststand.JOB)
    for name, (_, unless) in rows.items():
        if unless.startswith("`"):
            value = tomllib.loads(f"it = {unless.split('`')[1]}")["it"]
            kinds = [laststand.make_kind("", "x", {"prompt": "x", "write": write}) for write in (True, False)]
            assert value == getattr(kinds[name != "per-token"], name.replace("-", "_")), name


def test_every_example_of_a_job_is_on_the_page():
    listed = re.findall(r"^\| \[([\w-]+)\]\(\.\./examples/\1\.toml\) \|", JOBS_PAGE, re.M)
    assert sorted(listed) == sorted(file.stem for file in (ROOT / "examples").iterdir())


def test_the_page_shows_what_a_repository_really_asks_for(repo):
    section = SETTINGS_PAGE.split("\n## What a repository can only ask for\n")[1]
    example, shown = (section.split(f"\n```{kind}\n")[1].split("\n```\n")[0] for kind in ("toml", "text"))
    (repo / "laststand.toml").write_text(example, encoding="utf-8")
    asked = []
    laststand.settings({"cmd": "plan"}, repo, lambda text: asked.append(text))
    assert " ".join(asked[0].split()) + " Do you agree to all of this? [y/N]" == " ".join(shown.split())


def names(part):
    """What the first cells of the tables name."""
    return {name for cell in re.findall(r"^\| (`[^|]*`) \|", part, re.M) for name in re.findall(r"`(\w+)`", cell)}


def test_every_name_in_a_document_is_explained(repo, capsys, monkeypatch):
    """And no other one is."""
    def document(*args):
        assert laststand.main([args[0], str(repo), *args[1:], "--json"]) == 0
        return json.loads(capsys.readouterr().out)
    monkeypatch.setattr(laststand, "run_claude", writer_stub)
    page = {part.split("\n")[0]: part for part in re.split(r"\n##+ ", SCRIPTS_PAGE)}
    both, for_scan, for_plan = map(names, re.split(r"\n`(?:scan|plan)` adds:\n", page["`scan` and `plan`"]))
    ever, after = map(names, page["Jobs"].split("\nAfter a run, there is also:\n"))
    s, p = document("scan"), document("plan", "-b", "30k", "--max-commits", "1")
    r = document("run", "-b", "1M", "-y", "--no-test")
    assert (set(s), set(p), set(r)) == (both | for_scan, both | for_plan, names(page["`run`"]))
    assert set(s["jobs"][0]) == ever - {"model", "usd", "seconds", "cost", "est_tokens", "value"}
    assert set(p["jobs"][0]) == set(p["standby"][0]) == ever - {"est_tokens"}
    assert set(r["jobs"][0]) == ever - {"cost"} | after
    assert set(p["left_out"][0]) == {"id", "title"}
    done = document("scan")["not_offered"][0]
    assert all(f"`{name}`" in page["`scan` and `plan`"] for name in done) and set(done) == {"id", "title", "why"}
    assert {j["verdict"] for j in r["jobs"]} <= set(re.findall(r"`(\w+)`", page["Jobs"].split("| `verdict` |")[1]))


END = SCRIPTS_PAGE.split("\n## When a run is over\n")[1]


@pytest.mark.parametrize("command", re.findall(r"(?<=[|,] )`([^`]+ [^`]*LASTSTAND_SUMMARY[^`]*)`", END))
def test_the_examples_for_the_end_of_a_run_get_the_summary(repo, calib, monkeypatch, tmp_path, command):
    """Only the program that they start is another one: nobody would hear the real one here."""
    windows = command.startswith("powershell")
    if windows != laststand.WINDOWS:
        pytest.skip("this one is for another system")
    seen = tmp_path / "seen.txt"
    if windows:  # the object is a real one
        for call in (").Popup(", ").Speak("):
            command = command.replace(call, f") | Out-Null; Set-Content '{seen}' (")
    else:
        name = command.split()[0]
        write = tmp_path / "bin" / name
        write.parent.mkdir()
        write.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$@\" > '{seen}'\n")
        write.chmod(0o755)
        monkeypatch.setenv("PATH", f"{write.parent}{os.pathsep}{os.environ['PATH']}")
    r = laststand.execute(laststand.scan(repo), [], laststand.parse_budget("$2"), calib, "", ["haiku"], **QUIET)
    assert laststand.call_afterwards(command, repo, r, laststand.parse_budget("$2")) == ""
    assert "0 verified, 0 unverified, 0 parked, $0.000 of $2.00 spent" in seen.read_text()


def test_the_page_names_every_variable_for_the_end_of_a_run():
    code = (ROOT / "laststand.py").read_text(encoding="utf-8").split("\ndef call_afterwards(")[1].split("\ndef ")[0]
    assert names(END.split("| Variable | Holds |")[1]) == set(re.findall(r'"(LASTSTAND_\w+)"', code))


@pytest.mark.parametrize("example", [block for page in (README, SETTINGS_PAGE, JOBS_PAGE, SCRIPTS_PAGE, USE_CASES)
                                     for block in re.findall(r"^```toml\n(.*?)^```$", page, re.M | re.S)])
def test_the_examples_of_settings_can_be_copied(repo, capsys, example):
    yours = any(word in example for word in ("[mode.", "[model.", "[login.", "[job.", "models =", "after-run ="))
    file = laststand.HOME / "config.toml" if yours else repo / "laststand.toml"
    file.parent.mkdir(exist_ok=True)
    file.write_text(example, encoding="utf-8")
    assert laststand.main(["plan", str(repo), "-b", "2M"]) == 0
    named = file.name in capsys.readouterr().out  # only one that is in use is
    assert named or "[model." in example or "[login." in example


# An address of a file in this repository, for pages that are also read in other places
OURS = re.compile(r"https://(?:github\.com/d3vn0mi/laststand/blob|raw\.githubusercontent\.com/d3vn0mi/laststand)/main/")


def links(page) -> list[str]:
    text = (ROOT / page).read_text(encoding="utf-8")
    return ["".join(link) for link in re.findall(r"\]\(([^)\s]+)\)|(?:src|href)=\"([^\"]+)\"", text)]


@pytest.mark.parametrize("page", PAGES)
def test_links_between_documents_lead_somewhere(page):
    for target in links(page):
        ours = OURS.match(target)
        if re.match(r"[a-z]+:", target) and not ours:
            continue
        path, _, anchor = target[ours.end() if ours else 0:].partition("#")
        file = (ROOT if ours else (ROOT / page).parent) / path if path else ROOT / page
        assert file.exists(), f"{page} links to {target}"
        if anchor:
            heads = re.findall(r"^#+ (.+)$", file.read_text(encoding="utf-8"), re.M)
            slugs = {re.sub(r"[^\w\- ]", "", h.lower()).replace(" ", "-") for h in heads}
            assert anchor in slugs, f"{page} links to {target}"


def commands(page):
    """What a page tells its readers to type: lines of an example, and words in the middle of a text."""
    text = (ROOT / page).read_text(encoding="utf-8")
    examples = "\n".join(re.findall(r"(?ms)^```[^\n]*\n(.*?)^```", text)).replace("\\\n", " ")
    for line in re.findall(r"(?m)^(?:\$|) *(laststand .*)$", examples) + re.findall(r"`(laststand [^`\n]+)`", text):
        yield shlex.split(re.split(r" \d?[|>]", line)[0], comments=True)[1:]  # the rest is for the shell


@pytest.mark.parametrize("page", [page for page in PAGES if page not in ("CHANGELOG.md", "ROADMAP.md")])
def test_every_command_in_the_documents_works(page, repo, tmp_path):
    """At least laststand takes it. In burn mode, a run needs a deadline."""
    (tmp_path / "home").mkdir(exist_ok=True)
    [kind] = re.findall(r"(?ms)^```toml\n(.*?)^```", USE_CASES)
    (tmp_path / "home/config.toml").write_text(f"[mode.friday]\ndeadline = '8h'\n{kind}")  # two of the examples
    for words in commands(page):
        if words == ["--version"]:  # it ends the program
            continue
        typed = vars(laststand.command_line().parse_args(words))
        if typed["cmd"] in ("scan", "plan", "run"):
            typed.pop("repo")
            args = laststand.settings(typed, repo)
            assert args.cmd != "run" or args.executor == "mock" or args.thrifty or args.deadline, words


def test_readme_can_be_read_without_the_files_next_to_it():
    """PyPI shows it too, and a relative link leads nowhere there."""
    assert [target for target in links("README.md") if not re.match(r"https://|#", target)] == []
