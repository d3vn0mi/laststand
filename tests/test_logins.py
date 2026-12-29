"""Several logins of Claude Code, and which one pays for which repository. What the user has named for one of them must
never go through another one."""
import json
import os
import sys

import laststand
import pytest

from conftest import NORMAL, REAL_CLAUDE_CLI, REAL_RUN_CLAUDE, answer_auth, sh, write
from test_several import a_repo, call
from test_settings import ours, theirs


def table(name, *repos, folder=None):
    """A [login.NAME] table for these folders."""
    names = ", ".join(f"'{repo}'" for repo in repos)
    return f"[login.{name}]\nfolder = '{folder or f'~/.claude-{name}'}'\nrepos = [{names}]\n"


def pays(root, **typed):
    """The name of the login that pays for this repository, going by the user's own settings."""
    args = laststand.settings({"cmd": "scan", **typed}, root)
    return laststand.login_for(root, args.logins).name


# ----------------------------------------------------------------- the table

def test_without_a_table_there_is_only_the_normal_login(repo):
    assert pays(repo) == "" and [login.name for login in laststand.own_logins()] == [""]
    assert laststand.own_logins() == [NORMAL] and NORMAL.environment() == os.environ


def test_a_login_has_a_folder_that_claude_code_keeps_it_in(repo, monkeypatch, tmp_path):
    monkeypatch.setattr(laststand.Path, "expanduser", lambda self: tmp_path / str(self)[2:] if str(
        self).startswith("~") else self)
    ours(table("work", "~/code", repo))
    normal, work = laststand.own_logins()
    assert (normal, work.name, work.folder) == (NORMAL, "work", tmp_path / ".claude-work")
    assert work.environment() == {**os.environ, "CLAUDE_CONFIG_DIR": str(work.folder)}
    assert work.repos == (tmp_path / "code", repo) and pays(repo) == "work"


@pytest.mark.parametrize("text, said", [
    ("[login.work]\nrepos = ['~/code']\n", "[login.work] has no folder. "),
    ("[login.work]\nfolder = '~/.claude-work'\n", "[login.work] has no repos. "),
    ("[login.work]\nfolder = '.claude-work'\nrepos = []\n", '[login.work] folder: ".claude-work" '),
    ("[login.work]\nfolder = ''\nrepos = []\n", "[login.work] folder takes "),
    ("[login.work]\nfolder = 3\nrepos = []\n", "[login.work] folder takes "),
    ("[login.work]\nfolder = '~/.claude-work'\nrepos = '~/code'\n", "[login.work] repos takes a list of folders"),
    ("[login.work]\nfolder = '~/.claude-work'\nrepos = ['code/shop']\n", '[login.work] repos: "code/shop" '),
    ("[login.work]\nfolder = '~/.claude-work'\nrepos = [1]\n", "[login.work] repos takes a list of folders"),
    ("[login.work]\nfolder = '~/.claude-work'\nrepos = []\nkey = 'x'\n", "[login.work] key: there is no such key"),
    ("[login.'my work']\nfolder = '~/.claude-work'\nrepos = []\n", '[login.my work]: the name can only have letters'),
    ("[login]\nfolder = '~/.claude-work'\n", "login has to be a table: [login.NAME]"),
    (table("work", "~/code") + table("me", "~/x", "~/code/"), "[login.me] repos: ~/code is there for [login.work]"),
])
def test_a_mistake_in_a_table_is_said_before_anything_begins(repo, capsys, text, said):
    ours(text)
    for command in ["scan", repo], ["plan", repo, "-b", "2M"], ["scan", repo, "--no-config"]:
        code, out, err = call(capsys, *command)
        assert (code, out) == (2, "") and err.startswith("error: ") and said in err and err.count("\n") == 1


def test_a_repository_cannot_name_a_login(repo, capsys):
    theirs(repo, table("mine", repo))
    code, out, err = call(capsys, "scan", repo)
    assert (code, out) == (2, "")
    assert err.startswith("error: laststand.toml: [login.NAME] is for you to decide, not for a repository. ")


def test_going_without_settings_does_not_change_who_pays(repo, capsys):
    """Or code that one login is named for would go through another one because of an option."""
    ours("[settings]\nmax-commits = 1\n" + table("work", repo))
    args = laststand.settings({"cmd": "scan", "no_config": True}, repo)
    assert args.max_commits == 15 and args.files == "" and laststand.login_for(repo, args.logins).name == "work"
    for text in "this is not TOML", "[settings]\nnonsense = 1\n", "[nonsense]\n":  # nobody is named in there
        ours(text)
        assert pays(repo, no_config=True) == ""
    ours("this is not TOML\n" + table("work", repo))
    code, out, err = call(capsys, "scan", repo, "--no-config")
    assert (code, out) == (2, "") and "config.toml: " in err


# ----------------------------------------------------------------- which one

@pytest.fixture
def code(tmp_path):
    """A folder with projects, and one with others."""
    for name in "work", "private":
        (tmp_path / name).mkdir()
    return tmp_path


def test_a_folder_stands_for_all_that_is_in_it(code):
    shop, notes = a_repo(code / "work", "shop"), a_repo(code / "private", "notes")
    ours(table("work", code / "work"))
    assert (pays(shop), pays(shop / "src"), pays(notes)) == ("work", "work", "")
    plain = code / "work" / "plain"  # without git
    plain.mkdir()
    assert pays(plain) == "work"
    assert pays(a_repo(code, "work-2")) == ""  # it only begins with the same letters


def test_the_closest_folder_counts(code):
    client, shop = a_repo(code / "work" / "clients", "one"), a_repo(code / "work", "shop")
    for tables in (table("work", code / "work"), table("client", client)), (
            table("client", client.parent), table("work", code / "work")):
        ours("".join(tables))
        assert (pays(client), pays(shop)) == ("client", "work")


def test_a_folder_counts_however_it_is_spelt(code):
    shop = a_repo(code / "work", "shop")
    for name in f"{code}/private/../work", f"{code}/work/", f"{shop}/", f"{shop}/src/..":
        ours(table("work", name))
        assert pays(shop) == "work", name


@pytest.mark.skipif(laststand.WINDOWS, reason="not everybody may make links there")
def test_a_link_leads_to_the_same_login(code):
    shop = a_repo(code / "work", "shop")
    (code / "link").symlink_to(code / "work", target_is_directory=True)
    ours(table("work", code / "link"))
    assert pays(shop) == "work"
    ours(table("work", code / "work"))
    assert pays(code / "link" / "shop") == "work"


def test_a_folder_that_is_not_there_names_nothing(code):
    shop = a_repo(code / "work", "shop")
    ours(table("work", code / "work" / "gone", code / "gone"))
    assert pays(shop) == ""


def test_a_copy_made_with_git_worktree_belongs_to_its_repository(code):
    """And one that lies in a folder of a login belongs to that one, wherever it comes from."""
    shop, copy = a_repo(code / "work", "shop"), code / "copy"
    sh(shop, "worktree", "add", "-q", str(copy))
    ours(table("work", code / "work"))
    assert pays(copy) == "work"
    notes, inside = a_repo(code / "private", "notes"), code / "work" / "notes"
    sh(notes, "worktree", "add", "-q", str(inside))
    assert (pays(notes), pays(inside)) == ("", "work")


def test_a_repository_between_two_logins_is_left_out(code, capsys):
    """Nobody but the user can know which one is meant."""
    shop = a_repo(code / "work", "shop")
    copy, notes = code / "private" / "shop", a_repo(code / "private", "notes")
    sh(shop, "worktree", "add", "-q", str(copy))
    ours(table("work", code / "work") + table("me", code / "private"))
    assert (pays(shop), pays(notes)) == ("work", "me")
    with pytest.raises(RuntimeError, match=r"\[login\.me\].*\[login\.work\]") as problem:
        pays(copy)
    assert str(copy) in str(problem.value) and str(shop) in str(problem.value)


def test_a_bare_repository_and_its_copies(code):
    bare = code / "work" / "shop.git"
    sh(a_repo(code, "first"), "clone", "-q", "--bare", ".", str(bare))
    copy = code / "copy"
    sh(bare, "worktree", "add", "-q", str(copy), "main")
    ours(table("work", code / "work"))
    assert pays(copy) == "work"


def test_a_part_of_a_repository_has_no_login_of_its_own(code):
    """The sessions see all of it. So the part that somebody has named would go through the login of the rest."""
    mono = a_repo(code, "mono", **{"client/app.py": "x = 1\n"})
    copy = code / "copy"
    sh(mono, "worktree", "add", "-q", str(copy))
    ours(table("work", mono / "client"))
    for root in mono, mono / "client", mono / "src", copy:
        with pytest.raises(RuntimeError, match=r"\[login\.work\].*only a part of ") as problem:
            pays(root)
        assert str(mono / "client") in str(problem.value)
    ours(table("work", mono, mono / "client"))
    with pytest.raises(RuntimeError, match="only a part of "):  # it could have another folder next time
        pays(mono)
    assert pays(a_repo(code, "other")) == ""


def test_a_repository_in_a_repository_has_a_login_of_its_own(code):
    outer = a_repo(code, "outer", **{".gitignore": "inner/\n"})
    inner = a_repo(outer, "inner")
    ours(table("work", inner))
    assert (pays(outer), pays(inner)) == ("", "work")
    ours(table("work", outer))
    assert (pays(outer), pays(inner)) == ("work", "work")


def test_a_submodule_belongs_to_the_folder_that_it_is_in(code):
    lib, shop = a_repo(code, "lib"), a_repo(code / "work", "shop")
    sh(shop, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(lib), "lib")
    sh(shop, "commit", "-q", "-m", "lib")
    ours(table("work", code / "work"))
    assert pays(shop / "lib") == "work" and pays(lib) == ""
    ours(table("work", shop / "lib"))
    assert (pays(shop / "lib"), pays(shop)) == ("work", "")


def test_in_a_folder_without_git_all_is_one(code):
    plain = code / "plain"
    write(plain, "client/app.py", "x = 1\n")
    ours(table("work", plain / "client"))
    with pytest.raises(RuntimeError, match="only a part of "):
        pays(plain)
    assert pays(plain / "client") == "work"


@pytest.mark.skipif(not hasattr(os, "getuid"), reason="only there a folder is told by its number")
def test_folders_without_a_number_are_told_by_their_names(tmp_path, monkeypatch):
    """Some file systems give the same number to all: 0."""
    one, two = tmp_path / "one", tmp_path / "two"
    one.mkdir()
    two.mkdir()
    real = os.stat

    def numberless(path, *args, **options):
        found = list(real(path, *args, **options))
        found[1] = 0
        return os.stat_result(found)
    monkeypatch.setattr(os, "stat", numberless)
    assert laststand.same_folder(one, tmp_path / "two" / ".." / "one") and not laststand.same_folder(one, two)


# ----------------------------------------------------------------- how claude is started

STAND_IN = '''\
"""In the place of the `claude` CLI: writes down what it was started for, and with which login."""
import json, os, sys

args, folder = sys.argv[1:], os.environ.get("CLAUDE_CONFIG_DIR")
prompt = "" if args[0] != "-p" or args[1] == "/usage" else sys.stdin.read()
what = args[0] if args[0] != "-p" else args[1] if not prompt else "scoring" if "planning oracle" in prompt else "job"
with open(os.environ["STARTED"], "a", encoding="utf-8") as fh:
    fh.write(json.dumps([what, folder, os.getcwd()]) + "\\n")
who = {"loggedIn": True, "authMethod": "claude.ai", "subscriptionType": "team" if folder else "max"}
who.update(json.loads(os.environ.get("WHO", "{}")))
answers = {"--version": "2.1.358 (Claude Code)", "auth": json.dumps(who), "/usage": "{}"}
print(answers.get(what) or json.dumps({
    "type": "result", "subtype": "success", "is_error": False, "total_cost_usd": 0.01, "usage": {},
    "modelUsage": {"claude-opus-5-6": {"inputTokens": 100, "outputTokens": 100}},
    "result": '{"scores": {}}' if what == "scoring" else "Nothing found."}))
'''


@pytest.fixture
def started(monkeypatch, tmp_path):
    """Let laststand start that. Returns what it has been started for since the last time, as (what, folder) pairs."""
    program, log = tmp_path / "claude.py", tmp_path / "started.jsonl"
    program.write_text(STAND_IN, encoding="utf-8")
    monkeypatch.setenv("STARTED", str(log))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setattr(laststand, "claude_command", lambda: [sys.executable, str(program)])
    monkeypatch.setattr(laststand, "claude_cli", REAL_CLAUDE_CLI)
    monkeypatch.setattr(laststand, "run_claude", REAL_RUN_CLAUDE)

    def since():
        lines = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
        log.unlink(missing_ok=True)
        return [tuple(json.loads(line)[:2]) for line in lines]
    return since


ALL_FIVE = {"--version", "auth", "/usage", "scoring", "job"}


def test_each_call_of_claude_gets_the_login_of_the_repository(tmp_path, capsys, started):
    shop, folder = a_repo(tmp_path, "shop"), tmp_path / "claude-work"
    folder.mkdir()
    ours(table("work", shop, folder=folder))
    code, out, _ = call(capsys, "run", shop, "-b", "2M", "--yes", "--smart", "--only", "bughunt")
    calls = started()
    assert code == 0 and "paid by: your Claude team plan (work)\n" in out
    assert {what for what, _ in calls} == ALL_FIVE and {login for _, login in calls} == {str(folder)}


@pytest.mark.parametrize("own", [None, "somewhere"])
def test_the_normal_login_is_what_it_always_was(tmp_path, capsys, monkeypatch, started, own):
    """Also if somebody has named another folder for all that this terminal starts."""
    if own:
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", own)
    shop, other = a_repo(tmp_path, "shop"), a_repo(tmp_path, "other")
    ours(table("work", other))
    code, out, _ = call(capsys, "run", shop, "-b", "2M", "--yes", "--smart", "--only", "bughunt")
    calls = started()
    assert code == 0 and "paid by: your Claude " in out and "(work)" not in out
    assert {what for what, _ in calls} == ALL_FIVE and {login for _, login in calls} == {own}


def test_nobody_is_asked_about_a_folder_that_is_not_there(tmp_path, capsys, started):
    """`claude` would make it."""
    shop, folder = a_repo(tmp_path, "shop"), tmp_path / "claude-work"
    ours(table("work", shop, folder=folder))
    said = f"nobody is logged in for [login.work]. To do so, run `claude` once with CLAUDE_CONFIG_DIR={folder}"
    code, out, err = call(capsys, "run", shop, "-b", "2M", "--yes")
    assert (code, out, err) == (2, "", f"error: {said}\n") and started() == [] and not folder.exists()
    code, out, _ = call(capsys, "plan", shop, "-b", "2M")
    assert code == 0 and said in out  # a plan is possible all the same


@pytest.mark.parametrize("who, said", [
    ({"loggedIn": False}, "nobody is logged in for [login.work]. To do so, run `claude` once with CLAUDE_CONFIG_DIR="),
    ({"authMethod": "api_key", "apiKeySource": "ANTHROPIC_API_KEY"}, "the key from ANTHROPIC_API_KEY would pay"),
    ({"authMethod": "api_key", "apiKeySource": "/login managed key"}, "the key from /login managed key would pay"),
    ({"authMethod": "api_key"}, "an API key would pay"),
    ({"authMethod": "third_party", "apiProvider": "bedrock"}, "your bedrock account would pay"),
    ({"authMethod": "oauth_token"}, "the token in your environment would pay"),
    ({"authMethod": None}, "the token in your environment would pay"),
    ({"configDirectory": "/somewhere/else"}, "`claude` uses /somewhere/else here, and not the folder of [login.work]"),
])
def test_a_login_with_a_name_has_to_be_that_of_a_plan(tmp_path, capsys, monkeypatch, started, who, said):
    """Or the money of somebody else would pay for code that this login is named for."""
    shop, folder = a_repo(tmp_path, "shop"), tmp_path / "claude-work"
    folder.mkdir()
    ours(table("work", shop, folder=folder))
    monkeypatch.setenv("WHO", json.dumps(who))
    code, out, err = call(capsys, "run", shop, "-b", "2M", "--yes")
    assert (code, out) == (2, "") and err.startswith(f"error: {said}") and err.count("\n") == 1
    assert not {"job", "scoring"} & {what for what, _ in started()}


def test_the_folder_that_claude_has_used_can_be_spelt_in_another_way(tmp_path, capsys, monkeypatch, started):
    shop, folder = a_repo(tmp_path, "shop"), tmp_path / "claude-work"
    folder.mkdir()
    ours(table("work", shop, folder=folder))
    monkeypatch.setenv("WHO", json.dumps({"configDirectory": f"{shop}/../claude-work"}))
    assert call(capsys, "run", shop, "-b", "2M", "--yes", "--only", "bughunt")[0] == 0
    assert "job" in {what for what, _ in started()}


def test_a_login_that_nobody_can_ask_about_pays_for_nothing(tmp_path, capsys, monkeypatch):
    shop, folder = a_repo(tmp_path, "shop"), tmp_path / "claude-work"
    folder.mkdir()
    ours(table("work", shop, folder=folder))
    answer_auth(monkeypatch, "no JSON")
    code, out, err = call(capsys, "run", shop, "-b", "2M", "--yes")
    assert (code, out) == (2, "") and err == (
        "error: `claude auth status` gave no usable answer about [login.work], so nobody knows who would pay\n")
