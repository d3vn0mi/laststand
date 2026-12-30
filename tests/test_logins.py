"""Several logins of Claude Code, and which one pays for which repository. What the user has named for one of them must
never go through another one."""
import json
import os
import random
import re
import shutil
import signal
import sys
import threading
import time
from types import SimpleNamespace

import laststand
import pytest
import test_several
from laststand import Result

from conftest import (NORMAL, PLAN_LOGIN, REAL_CLAUDE_CLI, REAL_RUN_CLAUDE, answer_auth, ctrl_c, gone, records, sh,
                      until, write)
from test_several import a_repo, call, planned, ran, sized
from test_settings import ours, theirs

turns = test_several.turns


def table(name, *repos, folder=None):
    """A [login.NAME] table for these folders."""
    names = ", ".join(f"'{repo}'" for repo in repos)
    return f"[login.{name}]\nfolder = '{folder or f'~/.claude-{name}'}'\nrepos = [{names}]\n"


def pays(root, **typed):
    """The name of the login that pays for this repository, going by the user's own settings."""
    args = laststand.settings({"cmd": "scan", **typed}, root)
    return laststand.login_for(root, args.logins, copied=laststand.scan(root).is_git).name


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
    assert work.environment() == {**os.environ, "CLAUDE_CONFIG_DIR": str(work.folder),
                                  "ANTHROPIC_CONFIG_DIR": str(work.folder)}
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
    (table("a" * 32), "the name can only have letters, digits, - and _, and 31 of them at most"),
    ("[login]\nfolder = '~/.claude-work'\n", "login has to be a table: [login.NAME]"),
    (table("work", "~/code") + table("me", "~/x", "~/code/"), "[login.me] repos: ~/code is there for [login.work]"),
])
def test_a_mistake_in_a_table_is_said_before_anything_begins(repo, capsys, text, said):
    ours(text)
    for command in ["scan", repo], ["plan", repo, "-b", "2M"], ["scan", repo, "--no-config"]:
        code, out, err = call(capsys, *command)
        assert (code, out) == (2, "") and err.startswith("error: ") and said in err and err.count("\n") == 1


def test_a_folder_is_only_there_once_however_it_is_spelt(code):
    ours(table("work", code / "work") + table("me", f"{code}/private/../work"))
    with pytest.raises(RuntimeError, match=r"\[login\.me\] repos: .* is there for \[login\.work\]"):
        laststand.own_logins()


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
    for text in "this is not TOML\n" + table("work", repo), table("work", repo).replace("login", "Login"), (
            f"nonsense = 1\nlogin.work.repos = ['{repo}']\n"):
        ours(text)
        code, out, err = call(capsys, "scan", repo, "--no-config")
        assert (code, out) == (2, "") and "config.toml: " in err, text


@pytest.mark.parametrize("form", ["utf-16", "utf-16-le", "latin-1", "folder", "dangling link", "ascii in two bytes"])
def test_what_nobody_can_read_may_be_about_a_login(repo, capsys, form):
    """An editor or a shell can write a file in another way than laststand reads it. Then no option helps."""
    file, text = laststand.HOME / "config.toml", "# für die Arbeit\n" + table("work", repo)
    if form == "ascii in two bytes":  # that is valid UTF-8 as well, and the word is not in there
        form, text = "utf-16-be", table("work", repo)
    laststand.HOME.mkdir(exist_ok=True)
    if form == "folder":
        file.mkdir()
    elif form == "dangling link":
        if laststand.WINDOWS:
            pytest.skip("not everybody may make links there")
        file.symlink_to("gone.toml")
    else:
        file.write_bytes(text.encode(form))
    for command in ["scan", repo], ["scan", repo, "--no-config"], ["plan", repo, "-b", "2M", "--no-config"], []:
        code, out, err = call(capsys, *command)
        assert (code, out) == (2, "") and re.fullmatch(r"error: .*config\.toml: .*\n", err), command
    assert err.endswith(": it has to be text in UTF-8\n") == (form in ("utf-16", "utf-16-le", "latin-1"))


@pytest.fixture
def closed(tmp_path):
    """Close a folder, so that nobody can look into it."""
    folders = []

    def close(folder):
        folder.mkdir(exist_ok=True)
        folders.append(folder)
        folder.chmod(0)
        if os.access(folder, os.X_OK):
            pytest.skip("who runs this can look into any folder")
        return folder
    yield close
    for folder in folders:
        folder.chmod(0o700)


def test_a_table_that_nobody_can_get_to_is_not_taken_for_none(repo, capsys, closed):
    """After a call with sudo, laststand's folder can belong to somebody else."""
    ours(table("work", repo))
    file = closed(laststand.HOME) / "config.toml"
    for command in ["scan", repo], ["plan", repo, "-b", "2M", "--no-config"], []:
        code, out, err = call(capsys, *command)
        assert (code, out) == (2, "") and "denied" in err and str(file) in err


def test_a_folder_that_nobody_can_look_into_names_nothing(code, capsys, closed, states):
    shop, there = a_repo(code / "work", "shop"), closed(code / "closed") / "code"
    ours(table("work", code / "work", there) + table("me", "~/x", folder=there))
    assert who(capsys, shop) == TEAM
    assert f"note: [login.work] names what is not there: {there}" in call(capsys, "plan", shop, "-b", "2M")[1]


def test_a_login_has_one_table(code, capsys):
    """With two, one of them could go on after the other one has come to its limit."""
    folder, link = code / "claude-work", code / "link"
    ours(table("work", "~/a", folder=folder) + table("me", "~/b", folder=f"{folder}/"))
    said = f"[login.me] folder: {folder} is there for [login.work] as well. Name all of its repositories in one table"
    code_, out, err = call(capsys, "scan", code)
    assert (code_, out) == (2, "") and err.endswith(f"config.toml: {said}\n")
    if not laststand.WINDOWS:
        folder.mkdir()
        link.symlink_to(folder, target_is_directory=True)
        ours(table("work", "~/a", folder=folder) + table("me", "~/b", folder=link))
        assert call(capsys, "scan", code)[2].endswith(f"{said.replace(str(folder), str(link))}\n")


def test_the_table_of_the_normal_login_is_one_like_any_other(code, monkeypatch):
    """What is in there cannot be in a second one."""
    usual, link, shop = code / "usual", code / "link", a_repo(code, "shop")
    usual.mkdir()
    places = [usual]
    if not laststand.WINDOWS:
        link.symlink_to(usual, target_is_directory=True)
        places.append(link)
    for place in places:
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(place))
        ours(table("me", shop, folder=usual))
        assert [login.name for login in laststand.own_logins()] == ["me"] and pays(shop) == "me"
        ours(table("me", shop, folder=usual) + table("work", shop, folder=code / "other"))
        with pytest.raises(RuntimeError, match=r"\[login\.work\] repos: .* is there for \[login\.me\] as well"):
            laststand.own_logins()
        ours(table("me", shop, folder=usual) + table("work", code / "work", folder=usual))
        with pytest.raises(RuntimeError, match=r"\[login\.work\] folder: .* is there for \[login\.me\] as well"):
            laststand.own_logins()
    monkeypatch.setattr(laststand.Path, "home", lambda: code)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "")  # as good as none
    ours(table("me", shop, folder=code / ".claude"))
    assert [login.name for login in laststand.own_logins()] == ["me"]


def test_the_normal_login_can_have_a_name(tmp_path, capsys, monkeypatch, started):
    """Or nothing in ~/work could go through it once ~/work is there for another one. Claude Code keeps it in ~/.claude,
    if nobody names a folder. So nobody does."""
    shop, mine, other = a_repo(tmp_path / "work", "shop"), a_repo(tmp_path / "work", "mine"), a_repo(tmp_path, "other")
    usual, folder = tmp_path / ".claude", tmp_path / "claude-work"
    monkeypatch.setattr(laststand.Path, "home", lambda: tmp_path)
    ours(table("work", shop.parent, folder=folder) + table("me", mine, folder=usual))
    said = "nobody is logged in for [login.me]. To do so, run `claude` once without CLAUDE_CONFIG_DIR"
    assert call(capsys, "run", other, "-b", "2M", "--yes") == (2, "", f"error: {said}\n")
    for each in usual, folder:
        each.mkdir()

    def run(root, used):
        monkeypatch.setenv("WHO", json.dumps({"configDirectory": str(used)}))
        code, out, _ = call(capsys, "run", root, "-b", "2M", "--yes", "--only", "bughunt", "--again")
        return code, re.search("paid by: (.*)", out)[1], {login for _, login in started()}
    of_me = 0, "your Claude max plan (me)", {f"None, others in {usual}"}
    assert run(mine, usual) == run(other, usual) == of_me  # and it still pays for all that no table names
    of_work = 0, TEAM, {str(folder)}
    assert run(shop, folder) == of_work
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(folder))  # in this terminal, the other one is the normal one
    assert run(mine, usual) == of_me and run(shop, folder) == run(other, folder) == of_work


def test_the_login_of_this_terminal_can_be_one_with_a_name(code, capsys, monkeypatch, states):
    """Somebody has said so with CLAUDE_CONFIG_DIR, for all that begins there. It is still the same login: with one
    limit, and one name."""
    shop, notes, other = a_repo(code / "work", "shop"), a_repo(code / "private", "notes"), a_repo(code, "other")
    folder = code / "claude-work"
    folder.mkdir()
    ours(table("me", code / "private") + table("work", code / "work", folder=folder))
    of_me = "your Claude pro plan (me)"
    assert [who(capsys, root) for root in (shop, notes, other)] == [TEAM, of_me, MAX]
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(folder))
    assert [who(capsys, root) for root in (shop, notes, other)] == [TEAM, of_me, TEAM]
    assert [login.name for login in laststand.own_logins()] == ["work", "me"]
    states.update({"": [week(1, 1)], "work": [week(40, 20)], "me": [week(50, 40)]})
    out = overview(capsys)[1]
    assert re.findall("paid by: (.*)", out) == [TEAM, of_me] and MAX not in out
    assert f"\n\nIn any other repository, {USES}\n" in out and f"\n\nIn a repository of [login.me], {USES}\n" in out
    found = json.loads(call(capsys, "status", "--json")[1])
    assert found["paid_by"] == TEAM and [login["name"] for login in found["logins"]] == ["work", "me"]
    ours(table("work", folder=folder))  # it is in use, although no table names anything
    states["work"] = [week(40, 20)]
    assert f"\n\nIn the folder of a project, {USES}\n" in overview(capsys)[1]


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
    ours(table("work", code / "work" / "gone", code / "gone", code / "private" / "gone"))
    assert pays(shop) == "" and pays(code / "private") == ""  # which is a folder without git


def test_a_copy_made_with_git_worktree_belongs_to_its_repository(code):
    """And one that lies in a folder of a login belongs to that one, wherever it comes from."""
    shop, copy = a_repo(code / "work", "shop"), code / "copy"
    sh(shop, "worktree", "add", "-q", str(copy))
    ours(table("work", code / "work"))
    assert pays(copy) == "work"
    notes, inside = a_repo(code / "private", "notes"), code / "work" / "notes"
    sh(notes, "worktree", "add", "-q", str(inside))
    assert (pays(notes), pays(inside)) == ("", "work")
    within = copy / "notes"  # it is no part of the copy around it
    sh(notes, "worktree", "add", "-q", "--detach", str(within))
    assert pays(within) == ""


def test_two_copies_cannot_send_each_other_round_and_round(code, monkeypatch):
    """Somebody could build that with submodules in copies of each other."""
    one, two = code / "one", code / "two"
    for each in one, two:
        write(each, ".git", "gitdir: somewhere\n")
    monkeypatch.setattr(laststand, "git_folder", lambda top: code / "gits" / top.name)
    monkeypatch.setattr(laststand, "main_checkout", lambda top: (two if top == one else one) / "in")
    with pytest.raises(RuntimeError, match=f"nobody can tell where {re.escape(str(one))} comes from: "):
        laststand.at_home(two / "src", one)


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
    ours(table("work", code / "work", copy) + table("me", code / "private"))
    assert (pays(copy), pays(notes)) == ("work", "me")  # nothing is closer than the folder itself
    ours(table("work", code / "work") + table("me", code / "private", shop))
    assert pays(copy) == pays(shop) == "me"


def test_a_bare_repository_and_its_copies(code):
    bare = code / "work" / "shop.git"
    sh(a_repo(code, "first"), "clone", "-q", "--bare", ".", str(bare))
    copy = code / "copy"
    sh(bare, "worktree", "add", "-q", str(copy), "main")
    for name in code / "work", bare:
        ours(table("work", name))
        assert pays(copy) == "work"
    sh(bare, "read-tree", "main")  # it gets an index if somebody uses it to put the files on a server, for example
    assert pays(copy) == "work"


def test_a_bare_repository_can_be_next_to_a_file_that_leads_to_it(code):
    """So that git works in the folder around its copies."""
    around, copy = code / "work" / "shop", code / "copy"
    sh(a_repo(code, "first"), "clone", "-q", "--bare", ".", str(around / ".bare"))
    write(around, ".git", "gitdir: ./.bare\n")
    sh(around, "worktree", "add", "-q", "main")
    sh(around, "worktree", "add", "-q", "-b", "second", str(copy))
    ours(table("work", around))
    assert pays(copy) == pays(around / "main") == "work"


def test_a_copy_can_be_in_the_git_folder_of_its_repository(code, capsys, states):
    """Some programs put theirs there. It comes from the same place as any other copy."""
    lib, project = a_repo(code, "first"), a_repo(code, "project")
    sh(project, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(lib), "lib")
    copy = project / ".git" / "modules" / "lib" / "copies" / "one"
    sh(project / "lib", "worktree", "add", "-q", "--detach", str(copy))
    ours(table("work", project / "lib"))
    assert who(capsys, copy) == TEAM
    shop, kept = code / "shop", code / "gits" / "shop"
    kept.parent.mkdir()
    sh(a_repo(code, "second"), "clone", "-q", ".", str(shop), "--separate-git-dir", str(kept))
    sh(shop, "worktree", "add", "-q", "--detach", str(kept / "copies" / "one"))
    ours(table("work", shop))
    assert who(capsys, kept / "copies" / "one").startswith("nobody can tell where the repository is that ")


@pytest.mark.parametrize("hidden", [".bare", ".git", "."])
def test_a_copy_can_have_the_name_of_a_folder_in_the_repository(code, capsys, states, hidden):
    """A folder that only has a bare repository and its copies is none of them. So what is in there is no part. Nor is
    a bare repository itself, if they are right in there."""
    around = code / "shop"
    first = a_repo(code, "first", **{"docs/a.py": "x = 1\n", ".gitignore": "out/\n"})
    sh(first, "clone", "-q", "--bare", ".", str(around / hidden))
    if hidden == ".bare":
        write(around, ".git", "gitdir: ./.bare\n")
    for name in "main", "docs", "out":
        sh(around, "worktree", "add", "-q", "--detach", name)
    write(around / "main", "out/app.py", "x = 1\n" * 60)
    ours(table("work", around / "out"))
    assert (who(capsys, around / "main" / "out"), who(capsys, around / "out")) == (MAX, TEAM)
    ours(table("work", around / "docs"))
    assert [who(capsys, around / name) for name in ("main", "main/docs", "docs", "docs/docs")] == [MAX, MAX, TEAM, TEAM]
    ours(table("work", around / "docs" / "docs"))
    assert who(capsys, around / "main").startswith(only_a_part(around / "docs" / "docs"))
    write(code, "notes.py", "x = 1\n" * 60)  # a folder without git has it in there
    assert who(capsys, code).startswith(f"[login.work] names {around / 'docs' / 'docs'}, and that is only a part of ")
    ours(table("work", around / "main" / "client"))  # which has moved out
    assert who(capsys, code) == MAX


@pytest.mark.parametrize("hidden", [".bare", ".git", "../gits/shop.git"])
def test_what_is_next_to_a_bare_repository_is_not_from_it(code, capsys, states, hidden):
    around = code / "shop"
    around.mkdir()
    sh(a_repo(code, "first"), "clone", "-q", "--bare", ".", str(around / hidden))
    if hidden != ".git":
        write(around, ".git", f"gitdir: {hidden}\n")
    sh(around, "worktree", "add", "-q", "--detach", "main")
    write(around, "notes/app.py", "x = 1\n" * 60)
    a_repo(around, "mine")
    ours(table("work", (around / hidden).resolve()))
    assert [who(capsys, around / name) for name in ("main", "notes", "mine")] == [TEAM, MAX, MAX]
    assert who(capsys, around).startswith("[login.work] ") and f" that is only a part of {around}. " in who(
        capsys, around)
    sh(around, "worktree", "add", "-q", "--detach", str(code / "copy"))
    sh(around, "config", "extensions.worktreeConfig", "true")  # by hand. Now git takes each copy for a bare one, too
    assert [who(capsys, folder) for folder in (code / "copy", around / "main", around / "notes")] == [TEAM, TEAM, MAX]


def test_a_bare_repository_is_at_home_where_it_is(code, capsys, states):
    """Also if that is in a copy of another one, just like one with files. What else is in there belongs to the copy."""
    mono, copy = a_repo(code, "mono", **{".gitignore": "all/\n"}), code / "copy"
    sh(mono, "worktree", "add", "-q", str(copy))
    sh(a_repo(code, "first"), "clone", "-q", "--bare", ".", str(copy / "all" / ".bare"))
    write(copy / "all", ".git", "gitdir: ./.bare\n")
    sh(copy / "all", "worktree", "add", "-q", "--detach", "main")
    write(copy / "all", "notes/app.py", "x = 1\n" * 60)
    a_repo(copy / "all", "mine")
    write(mono, "all/notes/app.py", "x = 1\n" * 60)
    ours(table("work", mono / "all"))
    assert [who(capsys, copy / "all" / name) for name in ("main", "mine", "notes")] == [MAX, MAX, TEAM]
    sh(mono, "worktree", "add", "-q", "--detach", str(code / "other"))
    same, *parts = (root / "all" / "notes" / "client" for root in (copy, mono, code / "other"))
    for folder in same, *parts:
        write(folder, "app.py", "x = 1\n")
    for part in parts:
        ours(table("work", part))
        assert who(capsys, same.parent).startswith(f"[login.work] names {part}, which {same} is a copy of, and ")
    ours(table("work", copy / "all" / "main" / "src"))  # that is a part of what is in the bare one
    write(same.parent, "src/app.py", "x = 1\n")
    assert who(capsys, same.parent) == MAX


@pytest.mark.parametrize("hidden", [".bare", ".git"])
def test_a_repository_with_files_can_say_that_it_is_bare(code, capsys, states, hidden):
    """Some programs set that by mistake. And who wants to have only copies from now on can still have the files."""
    shop, copy = a_repo(code, "shop", **{"client/app.py": "x = 1\n", ".gitignore": "new/\n"}), code / "copy"
    sh(shop, "worktree", "add", "-q", str(copy))
    sh(shop, "config", "core.bare", "true")
    if hidden == ".bare":
        (shop / ".git").rename(shop / ".bare")
        write(shop, ".git", "gitdir: ./.bare\n")
        sh(shop, "worktree", "repair", str(copy))
    ours(table("work", shop))
    assert who(capsys, copy) == TEAM
    ours(table("work", shop / "client"))
    assert who(capsys, copy).startswith(only_a_part(shop / "client"))
    assert (who(capsys, shop / "client"), who(capsys, shop / "src")) == (TEAM, MAX)
    ours(table("work", shop / hidden))  # that has all of the code
    assert who(capsys, copy) == who(capsys, shop / "client") == TEAM
    for root in shop, copy:
        write(root, "new/app.py", "x = 1\n" * 60)
    ours(table("work", shop / "new"))
    assert who(capsys, copy / "new") == TEAM
    inside, other = shop / "new" / "lib.git", code / "other"
    sh(a_repo(code, "first"), "clone", "-q", "--bare", ".", str(inside))
    sh(inside, "worktree", "add", "-q", "--detach", str(other))
    ours(table("work", other, inside) + table("me", shop))
    assert who(capsys, other) == TEAM  # it is at home where it is named


@pytest.mark.parametrize("name", [".bare", "git"])
def test_a_git_folder_can_have_another_name(code, capsys, states, name):
    """If the `.git` next to it leads there, the repository is where it is, also if it only has copies by now."""
    shop, copy = a_repo(code, "shop", **{"client/app.py": "x = 1\n"}), code / "copy"
    sh(shop, "init", "-q", f"--separate-git-dir={shop / name}")
    sh(shop, "worktree", "add", "-q", str(copy))
    for _ in range(2):
        ours(table("work", shop))
        assert who(capsys, copy) == TEAM
        ours(table("work", shop / "client"))
        assert who(capsys, copy).startswith(only_a_part(shop / "client"))
        for folder in "src", "client":
            shutil.rmtree(shop / folder, ignore_errors=True)


def test_a_git_file_can_lead_to_a_repository_that_has_its_files_elsewhere(code, capsys, states):
    """Such as in a submodule that somebody has copied by hand. Then git does not take the files there for its own."""
    lib, project = a_repo(code, "lib"), a_repo(code, "project")
    sh(project, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(lib), "lib")
    shutil.copytree(project / "lib", project / "lib2")
    around = code / "around"
    shutil.copytree(project / "lib", around / "lib", ignore=shutil.ignore_patterns(".git"))
    write(around / "lib", ".git", f"gitdir: {project / '.git' / 'modules' / 'lib'}\n")
    ours(table("work", project / "lib"))
    assert who(capsys, project / "lib2") == who(capsys, around / "lib") == TEAM
    assert who(capsys, around).startswith(f"[login.work] pays for {around / 'lib'}, and that is only a part of ")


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
    ours(table("work", copy / "client"))  # that is the same part
    with pytest.raises(RuntimeError, match="only a part of "):
        pays(mono)
    ours(table("work", mono / "client" / "app.py"))  # and that is less of it
    with pytest.raises(RuntimeError, match="only a part of "):
        pays(mono)
    ours(table("work", mono, mono / "client"))  # all of it has this login
    assert pays(mono) == pays(mono / "client") == pays(copy) == "work"
    ours(table("work", mono / "cli", mono / "client" / "app"))  # those only begin with the same letters
    assert pays(mono) == ""
    assert pays(a_repo(code, "other")) == ""


def only_a_part(folder, name="work"):
    return f"[login.{name}] names {folder}, and that is only a part of this repository. "


def test_a_part_with_a_git_folder_of_its_own_is_still_one(code, capsys, states):
    """The repository around it goes on having its files, until somebody commits that they are gone."""
    mono = a_repo(code, "mono", **{"client/app.py": "x = 1\n"})
    client = mono / "client"
    ours(table("work", client))
    (client / ".git").mkdir()  # git takes no notice of that
    assert who(capsys, mono).startswith(only_a_part(client)) and who(capsys, client).startswith(only_a_part(client))
    a_repo(mono, "client")
    assert who(capsys, mono).startswith(only_a_part(client)) and who(capsys, client) == TEAM
    write(mono, ".gitignore", "client/\n")
    sh(mono, "rm", "-r", "-q", "--cached", "client")
    assert who(capsys, mono).startswith(only_a_part(client))  # jobs get a copy of the last commit
    sh(mono, "add", ".gitignore")
    sh(mono, "commit", "-q", "-m", "client has moved out")
    assert (who(capsys, mono), who(capsys, client)) == (MAX, TEAM)


def test_a_part_counts_wherever_git_has_it(code, capsys, states):
    """In the last commit, in the index, or as a new file, which a review gets to see as well."""
    mono = a_repo(code, "mono", **{"client/app.py": "x = 1\n", ".gitignore": "gen/\n"})
    client, new = mono / "client", mono / "new"
    (client / "app.py").unlink()
    client.rmdir()
    ours(table("work", client))
    assert who(capsys, mono).startswith(only_a_part(client))
    sh(mono, "commit", "-q", "-a", "-m", "gone")
    assert who(capsys, mono) == MAX
    ours(table("work", new, mono / "gen"))
    write(mono, "gen/app.py", "x = 1\n")
    write(new, "app.py", "x = 1\n")
    assert who(capsys, mono).startswith(only_a_part(new))
    sh(mono, "config", "status.showUntrackedFiles", "no")  # then a review does not see it either
    assert who(capsys, mono) == MAX
    sh(mono, "add", "new")
    assert who(capsys, mono).startswith(only_a_part(new))


def test_a_part_counts_in_a_copy_wherever_that_is_by_now(code, capsys, states):
    """git only knows where it was when somebody has made it. The copy itself still knows where it comes from."""
    mono, copy, moved = a_repo(code, "mono", **{"client/app.py": "x = 1\n"}), code / "copy", code / "moved"
    sh(mono, "worktree", "add", "-q", str(copy))
    ours(table("work", copy / "client"))
    assert who(capsys, mono).startswith(only_a_part(copy / "client"))
    copy.rename(moved)
    assert who(capsys, mono).startswith(only_a_part(copy / "client"))  # nobody can ask that one
    ours(table("work", moved / "client"))
    assert who(capsys, mono).startswith(only_a_part(moved / "client"))
    a_repo(code, "copy", **{"client/app.py": "x = 1\n"})
    ours(table("work", copy / "client"))
    assert who(capsys, mono) == MAX  # another repository is there now
    (mono / "src" / ".git").mkdir()  # git takes no notice of that, and the folder is not where names begin
    write(mono, ".gitignore", "src/client/\n")
    ours(table("work", mono / "src" / "client"))
    assert who(capsys, mono) == MAX
    ours(table("work", copy / "client"))
    moved.rename(code / "away")
    copy.rename(code / "other")
    (code / "away").rename(copy)
    mono.rename(code / "mono-2")  # then the copy cannot tell
    assert who(capsys, code / "mono-2").startswith(only_a_part(copy / "client"))


def test_a_part_that_is_gone_can_be_spelt_in_another_way(code, capsys, states):
    """As long as it is there, the disk says whether that is the same."""
    mono = a_repo(code, "mono", **{"Client/caf\u00e9/app.py": "x = 1\n"})
    sh(mono, "rm", "-r", "-q", "Client")
    ours(table("work", mono / "client" / "cafe\u0301"))
    assert who(capsys, mono).startswith("[login.work] names ") and " only a part of " in who(capsys, mono)


@pytest.fixture
def reviewed(capsys, monkeypatch, states):
    """What a review of this folder gets to see of the lines that the tests have written."""
    prompts = []
    monkeypatch.setattr(laststand, "run_claude", lambda prompt, *_, **__: prompts.append(prompt) or Result(
        True, 1000, 0.01, "Nothing found."))

    def review(root):
        prompts.clear()
        assert call(capsys, "run", root, "-b", "2M", "--yes", "--no-smart", "--only", "review", "--again")[0] == 0
        return sorted({*re.findall(r"^[+-](\w+) = 1$", prompts[0], re.M)} - {"x"})
    return review


def test_a_review_of_earlier_commits_leaves_out_what_has_moved_out_since(code, reviewed):
    """They still have the code that somebody has named for another login. There, the disk no longer says how it is
    spelt, and git only knows capitals of ASCII."""
    mono = a_repo(code, "mono", **{"src/Client[1].py": "theirs = 1\n", "src/\u00c9t\u00e9/app.py": "summer = 1\n"})
    write(mono, "src/Client1.py", "ours = 1\n")  # which a pattern of that name would find
    sh(mono, "add", "-A")
    sh(mono, "commit", "-q", "-m", "another one")
    sh(mono, "rm", "-r", "-q", "src/Client[1].py", "src/\u00c9t\u00e9")
    sh(mono, "commit", "-q", "-m", "they have moved out")
    assert reviewed(mono) == ["ours", "summer", "theirs"]
    ours(table("work", mono / "src" / "client[1].py"))
    assert reviewed(mono) == reviewed(mono / "src") == ["ours", "summer"]
    ours(table("work", mono / "src" / "client[1].py", mono / "src" / "e\u0301te\u0301"))
    assert reviewed(mono) == reviewed(mono / "src") == ["ours"]
    sh(mono, "config", "diff.relative", "true")  # then git names files by the folder that somebody is in
    assert reviewed(mono / "src") == ["ours"]
    ours(table("work", mono, mono / "src" / "client[1].py"))  # it is all for one login
    assert reviewed(mono) == ["ours", "summer", "theirs"]


def test_a_review_goes_on_with_older_commits_and_looks_at_those_as_well(code, reviewed):
    """If it leaves out some commits, others take their place."""
    mono = a_repo(code, "mono", **{"CLIENT/old.py": "older = 1\n"})
    sh(mono, "rm", "-r", "-q", "CLIENT")
    sh(mono, "commit", "-q", "-m", "away")
    for n in range(10):
        write(mono, "client/app.py", f"theirs{n} = 1\n")
        sh(mono, "add", "-A")
        sh(mono, "commit", "-q", "-m", f"theirs {n}")
    sh(mono, "rm", "-r", "-q", "client")
    write(mono, "ours.py", "ours = 1\n")
    sh(mono, "add", "-A")
    sh(mono, "commit", "-q", "-m", "moved out")
    assert reviewed(mono) == ["ours", *(f"theirs{n}" for n in range(10))]
    ours(table("work", mono / "client"))
    assert reviewed(mono) == ["ours"]


def test_a_review_of_a_folder_goes_back_further_than_one_of_all(code, reviewed):
    """To the last commits that have changed something in there."""
    mono = a_repo(code, "mono", **{"src/client/app.py": "theirs = 1\n"})
    sh(mono, "rm", "-r", "-q", "src/client")
    sh(mono, "commit", "-q", "-m", "moved out")
    for n in range(10):
        write(mono, "notes.md", f"{n}\n")
        sh(mono, "add", "-A")
        sh(mono, "commit", "-q", "-m", f"note {n}")
    assert reviewed(mono / "src") == ["theirs"]
    ours(table("work", mono / "src" / "client"))
    assert reviewed(mono / "src") == []


@pytest.mark.parametrize("later, on_top", [("notes.md", 6), (".env", 11)])
def test_a_review_looks_as_far_back_as_it_shows(code, reviewed, later, on_top):
    """Commits that it shows nothing of do not count."""
    mono = a_repo(code, "mono", **{"client/app.py": "theirs = 1\n"})
    sh(mono, "rm", "-r", "-q", "client")
    sh(mono, "commit", "-q", "-m", "moved out")
    for n in range(on_top):
        write(mono, later, f"{n}\n")
        sh(mono, "add", "-A")
        sh(mono, "commit", "-q", "-m", f"later {n}")
    assert reviewed(mono) == ["theirs"]
    ours(table("work", mono / "client"))
    assert reviewed(mono) == []


def test_a_review_does_not_say_where_a_file_has_come_from(code, reviewed):
    """git shows it as moved. Then the lines that it has lost on the way are in there as well."""
    mono = a_repo(code, "mono", **{"client/app.py": "ours = 1\n" * 20 + "theirs = 1\n"})
    for n in range(10):
        write(mono, "notes.md", f"{n}\n")
        sh(mono, "add", "-A")
        sh(mono, "commit", "-q", "-m", f"note {n}")
    sh(mono, "mv", "client/app.py", "src/moved.py")
    write(mono, "src/moved.py", "ours = 1\n" * 20)
    sh(mono, "commit", "-q", "-a", "-m", "moved within")
    assert reviewed(mono) == ["theirs"]
    ours(table("work", mono / "client"))
    assert reviewed(mono) == ["ours"]


def test_what_has_moved_out_is_named_in_both_places(code, capsys, reviewed):
    """The old name keeps the last commits apart. Nobody should take that for a mistake, and nobody else can know."""
    mono, client = a_repo(code, "mono", **{"client/app.py": "theirs = 1\n"}), code / "work" / "client"
    (mono / "client").rename(client)
    sh(mono, "commit", "-q", "-a", "-m", "it has moved out")

    def notes(root, *how):
        return planned(capsys, root, "-b", "2M", "--again", *how)[1]["notes"]
    left_out = "the review leaves out client, because another login is there for that"
    ours(table("work", code / "work"))
    assert reviewed(mono) == ["theirs"] and left_out not in notes(mono)
    ours(table("work", code / "work", mono / "client"))
    assert reviewed(mono) == [] and left_out in notes(mono) and left_out not in notes(a_repo(code, "shop"))
    ours(table("work", code / "work", mono / "client", code / "wrok"))
    assert (f"[login.work] names what is not there: {mono / 'client'}, {code / 'wrok'}. If that has moved out of a "
            "repository, name both places as long as its last commits have it") in notes(mono)
    assert left_out not in notes(mono, "--skip", "review")
    ours(table("work", code / "work" / "client" / "app.py"))  # a file is there as well
    assert "names what is not there" not in str(notes(mono))
    ours(table("work", code / "work", mono / "client"))
    write(mono, "new.py", "x = 1\n")
    assert left_out not in notes(mono)  # it reviews what has changed since


@pytest.mark.skipif(laststand.WINDOWS, reason="not everybody may make links there")
def test_a_link_can_be_where_a_part_was(code, capsys, reviewed):
    """That is how somebody moves it out, and everything still finds it. What git has is still in there."""
    mono, client = a_repo(code, "mono", **{"client/app.py": "theirs = 1\n"}), code / "disk" / "client"
    client.parent.mkdir()
    (mono / "client").rename(client)
    shop = a_repo(code, "shop")
    (shop / "client").symlink_to(client, target_is_directory=True)  # a new one, that git does not have yet
    ours(table("work", shop / "client"))
    assert who(capsys, shop) == MAX and who(capsys, shop / "client") == TEAM
    (mono / "client").symlink_to(client, target_is_directory=True)
    ours(table("work", mono / "client"))
    assert who(capsys, mono).startswith(only_a_part(mono / "client"))
    sh(mono, "add", "-A")
    sh(mono, "commit", "-q", "-m", "it has moved out")
    assert who(capsys, mono) == MAX and reviewed(mono) == []
    ours("")
    assert reviewed(mono) == ["theirs"]


def test_a_repository_in_a_repository_has_a_login_of_its_own(code):
    outer = a_repo(code, "outer", **{".gitignore": "inner/\n"})
    inner = a_repo(outer, "inner")
    ours(table("work", inner))
    assert (pays(outer), pays(inner)) == ("", "work")
    ours(table("work", outer))
    assert (pays(outer), pays(inner)) == ("work", "work")


def test_what_git_ignores_is_no_part_of_the_repository(code):
    """Its copies are made without that. And in that folder itself, jobs see nothing else."""
    shop = a_repo(code, "shop", **{".gitignore": "notes/\n"})
    write(shop, "notes/app.py", "x = 1\n" * 60)
    ours(table("work", shop / "notes"))
    assert (pays(shop), pays(shop / "notes")) == ("", "work")
    ours(table("work", shop) + table("me", shop / "notes"))
    assert (pays(shop), pays(shop / "notes")) == ("work", "me")
    copy = code / "copy"
    sh(shop, "worktree", "add", "-q", str(copy))
    write(copy, "notes/app.py", "x = 1\n" * 60)
    assert (pays(copy), pays(copy / "notes")) == ("work", "me")  # it is the same there
    (copy / "notes" / ".git").mkdir()  # git takes no notice of that
    laststand.FACTS.clear()
    assert pays(copy / "notes") == "me"
    write(copy, "notes/.git/description", "Something was here once.\n")  # nor of that
    laststand.FACTS.clear()
    assert pays(copy / "notes") == "me"


def test_a_submodule_belongs_to_the_folder_that_it_is_in(code):
    lib, shop = a_repo(code, "lib"), a_repo(code / "work", "shop")
    sh(shop, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(lib), "lib")
    sh(shop, "commit", "-q", "-m", "lib")
    ours(table("work", code / "work"))
    assert pays(shop / "lib") == "work" and pays(lib) == ""
    ours(table("work", shop / "lib"))
    assert (pays(shop / "lib"), pays(shop)) == ("work", "")


def who(capsys, *typed):
    """Who would pay for what somebody types, or why nobody would. To look at a plan is free."""
    plan = planned(capsys, *typed, "-b", "2M")[1]
    return plan["paid_by"] or plan["problem"]


@pytest.mark.skipif(laststand.WINDOWS, reason="not everybody may make links there")
def test_a_link_in_a_folder_belongs_to_what_is_in_there(code, capsys, monkeypatch, states):
    """That is how it looks to whoever has put it there. Where it leads to counts as well, but says less."""
    client, other = a_repo(code / "disk", "client"), a_repo(code / "disk", "other")
    link, namesake = code / "work" / "client", a_repo(code / "work", "other")
    link.symlink_to(client, target_is_directory=True)
    ours(table("work", code / "work"))
    assert who(capsys, link) == who(capsys, link / "src") == TEAM
    assert who(capsys, client, link) == who(capsys, link, client) == TEAM
    monkeypatch.chdir(link)
    monkeypatch.setenv("PWD", str(link))  # as each shell does. For the system, the link is not there any more
    assert who(capsys) == who(capsys, "src") == TEAM
    (code / "work" / "shop").mkdir()
    monkeypatch.chdir(code / "work" / "shop")
    monkeypatch.setenv("PWD", str(code / "work" / "shop"))
    assert who(capsys, "../client") == TEAM
    # That leads out of there again. The one that has this name in there is another one.
    assert who(capsys, link / ".." / "other") == who(capsys, "../client/../other") == who(capsys, other) == MAX
    assert who(capsys, namesake) == TEAM


@pytest.mark.skipif(laststand.WINDOWS, reason="not everybody may make links there")
def test_each_link_on_the_way_counts(code, capsys, monkeypatch, states):
    """One can lead to the next one, and `..` can follow after any of them."""
    client, work = a_repo(code / "disk", "client"), code / "work"
    write(work / "plain", "app.py", "x = 1\n" * 60)
    for link, to in (work / "client", client), (code / "again", work / "client"), (code / "short", "work/client"), (
            code / "inside", work / "client" / "src"), (code / "all", work), (code / "plain", work / "plain"):
        link.symlink_to(to, target_is_directory=True)
    ours(table("work", work))
    for typed in "again", "again/src", "short", "inside", "inside/..", "all/client", "work/client/src/..", "plain":
        assert who(capsys, f"{code}/{typed}") == TEAM, typed
    assert who(capsys, f"{code}/work/client/../client") == TEAM
    (work / "deep").mkdir()
    (work / "deep" / "client").symlink_to(client, target_is_directory=True)
    (code / "deep").symlink_to(work / "deep", target_is_directory=True)
    for n in range(1, 6):  # the last one of these is in ~/work
        (code / f"link{n}").symlink_to(code / f"link{n + 1}" if n < 5 else work / "client", target_is_directory=True)
    assert who(capsys, code / "deep" / "client") == who(capsys, code / "link1") == TEAM
    for folder in "a/b", "other/x":
        (code / folder).mkdir(parents=True)
    for link, to in ("a/b/x", code / "other" / "x"), ("a/up", code):
        (code / link).symlink_to(to, target_is_directory=True)
    assert who(capsys, code / "a" / "up" / "again") == TEAM  # what follows after a link can be one as well
    assert who(capsys, f"{code}/a/b/x/../../work/client") == TEAM  # also if that begins with `..`
    monkeypatch.chdir(work / "client" / "src")
    monkeypatch.setenv("PWD", str(work / "client" / "src"))
    assert who(capsys, "..") == who(capsys, "../src/..") == TEAM
    monkeypatch.chdir(code / "inside")
    monkeypatch.setenv("PWD", str(code / "inside"))
    assert who(capsys) == who(capsys, "..") == TEAM


@pytest.mark.skipif(laststand.WINDOWS, reason="not everybody may make links there")
def test_the_way_to_a_neighbour_counts_as_a_shell_goes_it(code, capsys, monkeypatch, states):
    """For `cd ../lib`, that is another link in ~/work. For the system, `..` leads out of the folder behind the link."""
    links = [code / "work" / name for name in ("shop", "lib")]
    for link in links:
        link.symlink_to(a_repo(code / "disk", link.name), target_is_directory=True)
    ours(table("work", code / "work"))
    monkeypatch.chdir(links[0])
    monkeypatch.setenv("PWD", str(links[0]))
    assert who(capsys, "../lib") == who(capsys, "../lib/src") == who(capsys, f"{links[0]}/../lib") == TEAM
    links[1].unlink()
    assert who(capsys, "../lib") == MAX  # there is only one way now
    a_repo(code / "work", "lib")
    assert who(capsys, "../lib") == MAX  # and that one leads somewhere else


@pytest.mark.skipif(laststand.WINDOWS, reason="not everybody may make links there")
def test_a_link_in_a_copy_is_one_in_the_repository(code, capsys, states):
    """That is where somebody has put it."""
    lib, shop, copy = a_repo(code / "disk", "lib"), a_repo(code / "work", "shop"), code / "copy"
    (shop / "lib").symlink_to(lib, target_is_directory=True)
    sh(shop, "add", "-A")
    sh(shop, "commit", "-q", "-m", "lib")
    sh(shop, "worktree", "add", "-q", str(copy))
    ours(table("work", code / "work"))
    assert who(capsys, shop / "lib") == who(capsys, copy / "lib") == TEAM and who(capsys, lib) == MAX


def test_a_folder_also_counts_by_its_true_path(code):
    """Windows can show it under another letter as well, and no link says so."""
    shop = a_repo(code / "work", "shop")
    ours(table("work", code / "work") + table("me", code / "mapped"))
    with pytest.raises(RuntimeError, match="two logins could pay for it: "):
        laststand.login_for(shop, laststand.own_logins(), [code / "mapped" / "shop"])


@pytest.mark.skipif(laststand.WINDOWS, reason="not everybody may make links there")
def test_a_link_that_leads_into_itself_comes_to_an_end(code, capsys):
    for name, to in ("itself", "itself"), ("further", "further/in"), ("one", "two"), ("two", "one"):
        (code / name).symlink_to(to)
    ours(table("work", code / "work"))
    for name in "itself", "further", "one":
        assert call(capsys, "scan", code / name)[0] == 2 and len(laststand.as_reached(str(code / name))) <= 100


@pytest.mark.skipif(laststand.WINDOWS, reason="not everybody may make links there")
def test_a_link_to_a_part_names_no_more_than_what_it_is_in(code, capsys, states):
    """Somebody has put it into ~/work, so who goes through it means work. But a part that is named is still a part."""
    mono = a_repo(code, "mono", **{"client/app.py": "x = 1\n", "client/deep/app.py": "x = 1\n"})
    link, across = code / "work" / "client", mono / "client" / "deep" / "across"
    link.symlink_to(mono / "client", target_is_directory=True)
    across.symlink_to(mono / "src", target_is_directory=True)
    deep = code / "work" / "deep"
    deep.symlink_to(mono / "client" / "deep", target_is_directory=True)
    ours(table("work", code / "work"))
    assert who(capsys, link) == who(capsys, link / "deep") == TEAM and who(capsys, mono / "client") == MAX
    assert who(capsys, deep) == TEAM
    ours(table("work", mono / "client") + table("me", mono))
    assert who(capsys, mono / "client").startswith(only_a_part(mono / "client"))
    ours(table("work", mono / "client"))
    assert who(capsys, link).startswith(only_a_part(mono / "client"))
    assert who(capsys, across).startswith(only_a_part(mono / "client"))
    ours(table("work", code / "work") + table("me", link / "deep"))
    assert who(capsys, link / "deep").startswith(only_a_part(link / "deep", "me"))
    write(mono, ".gitignore", "lib/\n")
    (a_repo(mono, "lib") / "up").symlink_to(mono / "src", target_is_directory=True)
    ours(table("work", mono / "lib"))  # which is no part of the repository around it
    assert (who(capsys, mono / "lib" / "up"), who(capsys, mono)) == (TEAM, MAX)


@pytest.mark.skipif(laststand.WINDOWS, reason="not everybody may make links there")
def test_a_link_to_all_of_it_names_all_of_it(code, capsys, states):
    mono, link = a_repo(code, "mono", **{"client/app.py": "x = 1\n"}), code / "work" / "mono"
    link.symlink_to(mono, target_is_directory=True)
    ours(table("work", code / "work", mono / "client"))
    assert who(capsys, link) == who(capsys, link / "src") == TEAM
    assert who(capsys, mono).startswith(only_a_part(mono / "client"))
    ours(table("work", code / "work") + table("me", mono / "client"))
    assert who(capsys, link).startswith(only_a_part(mono / "client", "me"))


@pytest.mark.skipif(laststand.WINDOWS, reason="not everybody may make links there")
@pytest.mark.parametrize("pwd", [None, "", "relative", "/nowhere", "/"])
def test_only_a_true_word_of_the_shell_counts(code, capsys, monkeypatch, states, pwd):
    client, here = a_repo(code / "disk", "client"), code / "work" / "clients"
    here.mkdir(parents=True)
    (here / "client").symlink_to(client, target_is_directory=True)
    ours(table("work", code / "work"))
    monkeypatch.chdir(here / "client")
    if pwd is None:
        monkeypatch.delenv("PWD", raising=False)
    else:
        monkeypatch.setenv("PWD", pwd)
    assert who(capsys) == MAX  # nobody can know better
    monkeypatch.chdir(here)
    assert who(capsys, "client") == TEAM


@pytest.mark.skipif(laststand.WINDOWS, reason="not everybody may make links there")
def test_a_link_between_two_logins_is_left_out(code, capsys, states):
    shop, link = a_repo(code / "work", "shop"), code / "private" / "shop"
    link.symlink_to(shop, target_is_directory=True)
    ours(table("work", code / "work") + table("me", code / "private"))
    assert who(capsys, shop) == TEAM
    assert who(capsys, link) == (
        f"two logins could pay for it: [login.me] for {link}, and [login.work] for {shop}. It is the same code, so "
        "both would have to be the same one")
    assert who(capsys, shop, link).startswith("two logins could pay for it: ")  # that is one repository
    ours(table("work", shop) + table("me", code / "private"))  # nothing is closer than the folder itself
    assert who(capsys, link) == who(capsys, shop, link) == TEAM


def test_what_git_cannot_say_is_not_taken_for_a_folder_without_git(code, capsys, monkeypatch, states):
    """Then nobody knows where this code comes from. It could be that of a repository that has a login."""
    shop, copy, notes = a_repo(code / "work", "shop"), code / "copy", a_repo(code / "private", "notes")
    sh(shop, "worktree", "add", "-q", str(copy))
    ours(table("work", code / "work"))
    assert (who(capsys, copy), who(capsys, notes)) == (TEAM, MAX)
    unsure = f"nobody can tell whose code is in {copy}: git rev-parse failed: "
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")  # some machines say there that the owner does not matter
    monkeypatch.setenv("GIT_TEST_ASSUME_DIFFERENT_OWNER", "1")
    for root in copy, copy / "src":
        assert who(capsys, root).startswith(unsure) and "ownership" in who(capsys, root)
    assert who(capsys, shop).startswith(f"nobody can tell whose code is in {shop}: ")
    monkeypatch.delenv("GIT_TEST_ASSUME_DIFFERENT_OWNER")
    shop.rename(code / "work" / "shop-2")
    for root in copy, copy / "src":
        assert who(capsys, root).startswith(unsure) and "repository: " in who(capsys, root)  # by any git
    assert (who(capsys, code / "work" / "shop-2"), who(capsys, notes)) == (TEAM, MAX)
    monkeypatch.setattr(laststand, "find_tool", lambda name: None)
    assert who(capsys, copy) == f"{unsure}git not found"
    ours("")  # without a table there is only one login, and nobody has to know
    assert who(capsys, copy) == who(capsys, notes) == MAX


def test_nobody_can_say_who_pays_for_a_copy_of_what_is_not_there(code, capsys, states):
    """That is no reason to take the copy for code that nobody has named."""
    shop, copy = a_repo(code / "work", "shop"), code / "copy"
    sh(shop, "worktree", "add", "-q", str(copy))
    ours(table("work", shop))
    shop.rename(code / "elsewhere")  # now none of the folders in the table is there
    assert who(capsys, copy).startswith(f"nobody can tell whose code is in {copy}: ")
    assert who(capsys, code / "elsewhere") == MAX


def test_a_broken_repository_somewhere_else_changes_nothing(code, capsys, states):
    """Nobody has to know what the folders around a login's repository are, only what the one is that is looked at."""
    odd, notes = code / "odd", a_repo(code / "private", "notes")
    client = a_repo(odd, "client")
    write(odd, ".git", "gitdir: /nowhere\n")
    ours(table("work", client))
    assert (who(capsys, notes), who(capsys, client)) == (MAX, TEAM)
    assert who(capsys, odd).startswith(f"nobody can tell whose code is in {odd}: ")


def test_a_copy_is_found_out_where_git_does_not_look(code, capsys, monkeypatch, states):
    """It goes up no further than to the folders that this names, nor to another disk. And what it ignores in a copy is
    no part of it."""
    shop, copy = a_repo(code / "work", "shop", **{".gitignore": "gen/\n"}), code / "copy"
    sh(shop, "worktree", "add", "-q", str(copy))
    write(copy, "gen/app.py", "x = 1\n" * 60)
    ours(table("work", code / "work"))
    assert who(capsys, copy / "gen") == TEAM
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(copy))
    assert who(capsys, copy / "src") == TEAM


def test_where_a_copy_comes_from_can_be_unknown(code, capsys, states):
    """A repository can have its git folder elsewhere, and that does not say where the repository itself is."""
    shop, copy = a_repo(code / "work", "shop"), code / "copy"
    (code / "gits").mkdir()
    sh(shop, "init", "-q", f"--separate-git-dir={code / 'gits' / 'shop.git'}")
    sh(shop, "worktree", "add", "-q", str(copy))
    ours(table("work", shop, shop / "src"))  # all of it has this login
    assert who(capsys, shop) == TEAM
    for _ in range(2):
        said = who(capsys, copy)
        assert said.startswith(f"nobody can tell where the repository is that {copy} comes from: ")
        assert str(code / "gits" / "shop.git") in said
        sh(code / "gits", "init", "-q")  # what is around that folder can be another repository
    ours("")
    assert who(capsys, copy) == MAX
    ours(table("work", code / "gits"))  # all of the code is in there as well
    assert who(capsys, shop) == who(capsys, shop / "src") == TEAM
    ours(table("work", shop) + table("me", code / "gits"))
    assert who(capsys, shop) == TEAM  # but the folder that has the files says more
    sh(shop, "config", "core.bare", "true")  # by mistake. Now git says that there are no files, so its folder has to do
    ours(table("work", shop, code / "gits"))
    assert who(capsys, copy) == TEAM


def test_a_git_folder_says_nothing_about_what_happens_to_be_next_to_it(code, capsys, states):
    """Usually the repository is around it. But it can be kept elsewhere under the same name."""
    shop, gits, copy = a_repo(code / "work", "shop", **{"notes.md": "Theirs.\n"}), code / "gits", code / "copy"
    gits.mkdir()
    write(gits, "notes.md", "Mine.\n")  # many have a file of that name
    sh(shop, "init", "-q", f"--separate-git-dir={gits / '.git'}")
    sh(shop, "worktree", "add", "-q", str(copy))
    ours(table("work", code / "work") + table("me", code / "private"))
    assert who(capsys, shop) == TEAM
    assert who(capsys, copy).startswith(f"nobody can tell where the repository is that {copy} comes from: ")
    sh(shop, "rm", "-q", "-r", "src")  # also if that is its only file: one name can be the same by chance
    sh(shop, "commit", "-q", "-m", "one file")
    assert who(capsys, copy).startswith(f"nobody can tell where the repository is that {copy} comes from: ")


def test_a_repository_that_somebody_works_on_is_still_where_it_was(code, capsys, states):
    """However much of it is changed, and also in the middle of a merge."""
    shop, copy = a_repo(code / "work", "shop", **{f"{name}.py": "x = 1\n" for name in "abcd"}), code / "copy"
    sh(shop, "worktree", "add", "-q", str(copy))
    ours(table("work", code / "work"))
    sh(shop, "checkout", "-q", "-b", "other")
    for text in "x = 2\n", "x = 3\n":
        for name in "abcd":
            write(shop, f"{name}.py", text)
        sh(shop, "commit", "-q", "-a", "-m", text)
        sh(shop, "checkout", "-q", "main")
    laststand.git(shop, "merge", "-q", "other")  # all of its files but one wait for somebody to say how
    assert len(laststand.git(shop, "ls-files", "-u").splitlines()) == 12 and who(capsys, copy) == TEAM
    write(shop, "src/app.py", "x = 4\n")
    assert who(capsys, copy) == TEAM
    sh(shop, "commit", "-q", "-a", "-m", "merged")
    for file in shop.rglob("*.py"):
        file.write_text("x = 5\n")
    assert who(capsys, copy) == TEAM


def test_files_that_are_missing_do_not_hide_where_a_repository_is(code, capsys, states):
    shop, copy, bare = a_repo(code / "work", "shop", **{"a.py": "", "b.py": ""}), code / "copy", code / "work" / "none"
    sh(shop, "worktree", "add", "-q", str(copy))
    ours(table("work", code / "work"))
    for name in "a.py", "src/app.py":  # somebody can be in the middle of moving most of them
        (shop / name).unlink()
        assert who(capsys, copy) == TEAM
    sh(shop, "clone", "-q", "--no-checkout", ".", str(bare))  # it only has a git folder
    sh(bare, "worktree", "add", "-q", "--detach", str(code / "other"))
    assert who(capsys, code / "other") == TEAM
    for root in bare, code / "other":  # but somebody can put more next to that
        write(root, "new/app.py", "x = 1\n" * 60)
    ours(table("work", bare / "new"))
    assert who(capsys, code / "other" / "new") == TEAM


def test_a_repository_can_have_its_files_elsewhere(code, capsys, states):
    """Such as one for the settings of all programs. Its parts are there, and not next to its git folder."""
    dots, home, copy = code / "dots.git", code / "home", code / "copy"
    write(home, "work/app.py", "x = 1\n" * 60)
    write(home, "vimrc", "set nu\n")
    sh(code, "init", "-q", "--bare", "-b", "main", str(dots))
    for args in ("config", "core.bare", "false"), ("config", "core.worktree", str(home)), ("add", "."), (
            "commit", "-q", "-m", "init"), ("worktree", "add", "-q", "--detach", str(copy)):
        sh(home, f"--git-dir={dots}", *args)
    ours(table("work", home))
    assert who(capsys, copy) == TEAM
    ours(table("work", home, home / "work"))
    assert who(capsys, copy) == TEAM
    ours(table("work", home / "work"))
    assert who(capsys, copy).startswith(only_a_part(home / "work"))


def test_a_submodule_can_have_a_login_of_its_own(code, capsys, states):
    """git keeps what it knows about it in the project around it. That is no reason to take it for a part of that."""
    lib, shop, copy = a_repo(code, "lib"), a_repo(code / "work", "shop"), code / "copy"
    for root, *args in (shop, "submodule", "add", "-q", str(lib), "lib"), (shop, "commit", "-q", "-m", "lib"), (
            shop / "lib", "worktree", "add", "-q", str(copy)):
        sh(root, "-c", "protocol.file.allow=always", *args)
    ours(table("work", code / "work") + table("me", shop / "lib"))
    of_me = "your Claude pro plan (me)"
    assert (who(capsys, shop), who(capsys, shop / "lib"), who(capsys, copy)) == (TEAM, of_me, of_me)
    sh(shop / "lib", "sparse-checkout", "init")  # then each checkout has settings of its own
    assert who(capsys, copy) == of_me
    ours(table("work", code / "work"))
    assert who(capsys, copy) == TEAM


def test_a_submodule_in_a_copy_goes_by_what_the_copy_comes_from(code, capsys, states):
    lib, shop, copy = a_repo(code, "lib"), a_repo(code / "work", "shop"), code / "copy"
    for root, *args in (shop, "submodule", "add", "-q", str(lib), "lib"), (shop, "commit", "-q", "-m", "lib"), (
            shop, "worktree", "add", "-q", str(copy)), (copy, "submodule", "update", "-q", "--init"):
        sh(root, "-c", "protocol.file.allow=always", *args)
    ours(table("work", shop))
    assert who(capsys, copy / "lib") == who(capsys, copy) == TEAM and who(capsys, lib) == MAX
    of_me = "your Claude pro plan (me)"
    ours(table("work", shop) + table("me", shop / "lib"))
    assert (who(capsys, copy), who(capsys, copy / "lib")) == (TEAM, of_me)
    sh(copy, "rm", "-q", "--cached", "lib")  # its folder stays
    sh(copy, "commit", "-q", "-m", "without lib")
    assert (who(capsys, copy), who(capsys, copy / "lib")) == (TEAM, of_me)
    assert who(capsys, a_repo(copy, "other")) == MAX  # this one is at home where it is


NO_COPY = "Jobs would work right in there, because git knows no commit of it, and see all of it"


def test_without_a_commit_the_sessions_see_all_that_is_in_the_folder(code, capsys, states):
    """Also what git does not list, such as another repository. Once there is a commit, they get a copy without that."""
    new, client = code / "new", code / "new" / "clients" / "one"
    write(new, "notes/app.py", "x = 1\n" * 60 + "# TODO: one\n")
    write(client, "app.py", "x = 1\n")
    ours(table("work", client))
    said = f"[login.work] names {client}, and that is only a part of {new}. {NO_COPY}. Name all of it, or "
    assert who(capsys, new).startswith(said) and who(capsys, client) == TEAM
    assert who(capsys, new / "notes") == MAX  # it is not in there
    a_repo(client.parent, "one")
    assert who(capsys, new).startswith(said)
    sh(new, "init", "-q", "-b", "main")
    assert who(capsys, new).startswith(said)
    write(new, ".gitignore", "clients/\n")
    assert who(capsys, new).startswith(said)
    sh(new, "add", "notes", ".gitignore")
    sh(new, "commit", "-q", "-m", "init")
    assert who(capsys, new) == MAX and who(capsys, client) == TEAM
    later = a_repo(new / "later", "client")  # in a folder that nobody has committed
    ours(table("work", later))
    assert who(capsys, new / "later").startswith(f"[login.work] names {later}, and that is only a part of ")
    assert who(capsys, new) == MAX


def test_a_copy_of_another_repository_is_a_part_of_the_folder_as_well(code, capsys, states):
    """It has the code of a login that nobody has named the folder for."""
    shop, notes, plain = a_repo(code / "work", "shop"), a_repo(code / "private", "notes"), code / "plain"
    copy, inside = plain / "some" / "copy", code / "work" / "plain" / "notes"
    ours(table("work", code / "work"))
    for root, place in (notes, plain / "notes"), (notes, inside), (a_repo(code, "x"), plain / "node_modules" / "x"):
        sh(root, "worktree", "add", "-q", "--detach", str(place))
    (plain / "odd" / ".git").mkdir(parents=True)  # whatever that is, it comes from nowhere else
    assert (who(capsys, plain), who(capsys, inside.parent)) == (MAX, TEAM)
    for place in copy, plain / ".hidden" / "copy", plain / "node_modules" / "copy":  # they see more than a scan does
        sh(shop, "worktree", "add", "-q", "--detach", str(place))
        assert who(capsys, plain) == (
            f"[login.work] pays for {place}, and that is only a part of {plain}. {NO_COPY}. Run laststand for each "
            "project in there")
        sh(shop, "worktree", "remove", str(place))
    assert who(capsys, plain) == MAX
    for around in plain / "notes", plain / "odd", a_repo(plain, "clone"):  # one in another repository, or in a copy
        sh(shop, "worktree", "add", "-q", "--detach", str(around / "copy"))
        assert who(capsys, plain).startswith(f"[login.work] pays for {around / 'copy'}, and that is only a part of ")
        sh(shop, "worktree", "remove", str(around / "copy"))


def test_a_part_that_is_named_in_another_copy_is_in_the_folder_as_well(code, capsys, states):
    """git need not have it: the sessions see all that is on the disk."""
    plain, fix, mono = code / "plain", code / "fix", a_repo(code, "mono", **{".gitignore": "client/\n"})
    shop = a_repo(plain, "shop", **{"client/app.py": "x = 1\n", "old/app.py": "x = 1\n"})
    sh(shop, "worktree", "add", "-q", str(fix))

    def said(named, there, root=plain):
        return f"[login.work] names {named}, which {there} is a copy of, and that is only a part of {root}. {NO_COPY}. "
    for part in "client", "client/app.py":
        ours(table("work", fix / part))
        assert who(capsys, plain).startswith(said(fix / part, shop / part))
    ours(table("work", fix / "old", plain / "new"))
    sh(shop, "rm", "-r", "-q", "old")
    assert who(capsys, plain) == MAX  # it is no longer there
    for folder in shop / "old", plain / "new":  # such as a submodule that nobody has checked out
        folder.mkdir()
    assert who(capsys, plain) == MAX
    copy = plain / "some" / "copy"
    sh(mono, "worktree", "add", "-q", str(copy))
    ours(table("work", mono / "client"))
    assert who(capsys, plain) == who(capsys, copy) == MAX
    for root in mono, copy:
        write(root, "client/app.py", "x = 1\n" * 60)
    assert who(capsys, plain).startswith(said(mono / "client", copy / "client"))
    assert (who(capsys, copy), who(capsys, copy / "client")) == (MAX, TEAM)
    for root in mono, copy:
        write(root, "client/one/app.py", "x = 1\n")
    ours(table("work", mono / "client" / "one"))  # and if the folder is itself in a copy
    why = said(mono / "client" / "one", copy / "client" / "one", copy / "client")
    assert who(capsys, copy / "client").startswith(why)
    (copy / "client" / ".git").mkdir()  # git takes no notice of an empty one
    assert who(capsys, copy / "client").startswith(why)


def test_a_copy_can_be_without_a_commit(code, capsys, states):
    """That is a new branch without a history. Then jobs work right in the copy."""
    mono, copy = a_repo(code, "mono", **{"client/app.py": "x = 1\n"}), code / "copy"
    sh(mono, "worktree", "add", "-q", str(copy))
    sh(copy, "checkout", "-q", "--orphan", "new")
    ours(table("work", mono / "client"))
    assert who(capsys, copy).startswith(f"[login.work] names {mono / 'client'}, which {copy / 'client'} is a copy of, ")
    sh(copy, "rm", "-r", "-q", "-f", "client")
    assert who(capsys, copy) == MAX
    ours(table("work", mono))
    assert who(capsys, copy) == TEAM


def test_a_closed_folder_somewhere_else_changes_nothing(code, capsys, closed, states):
    """Nor one on a server that does not answer."""
    write(code / "plain", "app.py", "x = 1\n" * 60)
    ours(table("work", closed(code / "closed") / "client"))
    assert who(capsys, code / "plain") == MAX


@pytest.mark.skipif(not laststand.WINDOWS, reason="only Windows has those")
def test_a_junction_is_a_link(code, capsys, states):
    """Everybody can make one. npm does, and those can lead around in circles. For Python they are folders."""
    from _winapi import CreateJunction
    client, plain = a_repo(code / "disk", "client"), code / "plain"
    CreateJunction(str(client), str(code / "work" / "client"))
    CreateJunction(str(code / "work" / "client"), str(code / "again"))
    ours(table("work", code / "work"))
    assert who(capsys, code / "work" / "client") == who(capsys, code / "work" / "client" / "src") == TEAM
    assert (who(capsys, code / "again"), who(capsys, client)) == (TEAM, MAX)
    names = "abcdef"
    for name in names:
        write(plain, f"{name}/app.py", "x = 1\n" * 60)
    for one in names:
        for other in names.replace(one, ""):
            CreateJunction(str(plain / other), str(plain / one / other))
    assert who(capsys, plain) == MAX


@pytest.mark.skipif(laststand.WINDOWS, reason="not everybody may make links there")
def test_a_git_folder_can_be_a_link(code, capsys, states):
    """Some tools do that, for a second checkout. Then this one comes from there as well."""
    shop, place = a_repo(code / "work", "shop"), code / "plain" / "again"
    place.mkdir(parents=True)
    (place / ".git").symlink_to(shop / ".git", target_is_directory=True)
    write(place, "src/app.py", "x = 1\n" * 60)
    ours(table("work", code / "work"))
    assert who(capsys, place) == TEAM
    assert who(capsys, place.parent).startswith(f"[login.work] pays for {place}, and that is only a part of ")
    (place / ".git").unlink()
    (place / ".git").symlink_to(code / "gone")
    assert who(capsys, place).startswith(f"nobody can tell whose code is in {place}: ")
    write(place.parent, ".gitignore", "again/\n")
    a_repo(place.parent, ".")  # then git answers for the one around it, and that does not have these files
    assert who(capsys, place) == f"nobody can tell whose code is in {place}: its .git leads to nowhere"


@pytest.mark.skipif(laststand.WINDOWS, reason="not everybody may make links there")
def test_what_is_in_a_folder_is_reached_in_the_same_way(code, capsys, states):
    notes, link = a_repo(code / "private", "notes"), code / "work" / "plain"
    sh(notes, "worktree", "add", "-q", str(code / "plain" / "notes"))
    link.symlink_to(code / "plain", target_is_directory=True)
    ours(table("work", code / "work"))
    assert (who(capsys, link), who(capsys, link / "notes")) == (TEAM, TEAM)
    assert (who(capsys, code / "plain"), who(capsys, code / "plain" / "notes")) == (MAX, MAX)


@pytest.mark.skipif(laststand.WINDOWS, reason="not everybody may make links there")
def test_a_part_can_be_named_through_a_link(code, capsys, states):
    mono, plain, link = a_repo(code, "mono", **{"client/app.py": "x = 1\n"}), code / "plain", code / "link"
    write(plain, "client/app.py", "x = 1\n")
    ours(table("work", link))
    for root in mono, plain:
        link.unlink(missing_ok=True)
        link.symlink_to(root / "client", target_is_directory=True)
        assert who(capsys, root).startswith(f"[login.work] names {link}, and that is only a part of ")


def test_upper_and_lower_case_are_the_same_where_the_disk_says_so(code, capsys, states):
    mono = a_repo(code, "mono", **{"client/app.py": "x = 1\n"})
    if not (other := type(mono)(str(mono).swapcase())).exists():
        pytest.skip("they are not the same here")
    ours(table("work", other))
    assert who(capsys, mono) == TEAM
    ours(table("work", mono))
    assert who(capsys, other) == TEAM
    ours(table("work", other / "CLIENT"))
    assert who(capsys, mono).startswith("[login.work] names ") and " only a part of " in who(capsys, mono)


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

args = [arg for arg in sys.argv[1:] if arg != "--restricted" or "-p" in sys.argv]
folder, others = os.environ.get("CLAUDE_CONFIG_DIR"), os.environ.get("ANTHROPIC_CONFIG_DIR")
prompt = "" if args[0] != "-p" or args[1] == "/usage" else sys.stdin.read()
what = args[0] if args[0] != "-p" else args[1] if not prompt else "scoring" if "planning oracle" in prompt else "job"
with open(os.environ["STARTED"], "a", encoding="utf-8") as fh:
    fh.write(json.dumps([what, folder if folder == others else f"{folder}, others in {others}"]) + "\\n")
who = {"loggedIn": True, "authMethod": "claude.ai", "subscriptionType": "team" if folder else "max",
       "configDirectory": folder or "/home/somebody/.claude"}
other = json.loads(os.environ.get("WHO", "{}"))
who = who | other if isinstance(other, dict) else other
version = os.environ.get("VERSION", "2.1.358") + " (Claude Code)"
answers = {"--version": version, "auth": json.dumps(who), "/usage": "{}"}
print(answers.get(what) or json.dumps({
    "type": "result", "subtype": "success", "is_error": False, "total_cost_usd": 0.01, "usage": {},
    "modelUsage": {"claude-opus-5-6": {"inputTokens": 100, "outputTokens": 100}},
    "result": '{"scores": {}}' if what == "scoring" else "Nothing found."}))
'''


@pytest.fixture
def started(monkeypatch, tmp_path):
    """Let laststand start that. Returns what it has been started for since the last time, as (what, folder) pairs. A
    login is kept in that folder. Some of those for API accounts are kept in another one, which has to be the same."""
    program, log = tmp_path / "claude.py", tmp_path / "started.jsonl"
    program.write_text(STAND_IN, encoding="utf-8")
    monkeypatch.setenv("STARTED", str(log))
    for name in "CLAUDE_CONFIG_DIR", "ANTHROPIC_CONFIG_DIR", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN":
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(laststand, "claude_command", lambda: [sys.executable, str(program)])
    monkeypatch.setattr(laststand, "claude_cli", REAL_CLAUDE_CLI)
    monkeypatch.setattr(laststand, "run_claude", REAL_RUN_CLAUDE)

    def since():
        lines = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
        log.unlink(missing_ok=True)
        return [tuple(json.loads(line)) for line in lines]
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
    assert {what for what, _ in calls} == ALL_FIVE
    assert {login for _, login in calls} == {f"{own}, others in None" if own else None}


def test_nobody_is_asked_about_a_folder_that_is_not_there(tmp_path, capsys, started):
    """`claude` would make it."""
    shop, folder = a_repo(tmp_path, "shop"), tmp_path / "claude-work"
    ours(table("work", shop, folder=folder))
    said = ("nobody is logged in for [login.work]. To do so, run `claude` once with "
            f"CLAUDE_CONFIG_DIR={folder.as_posix()}")
    code, out, err = call(capsys, "run", shop, "-b", "2M", "--yes")
    assert (code, out, err) == (2, "", f"error: {said}\n") and started() == [] and not folder.exists()
    code, out, _ = call(capsys, "plan", shop, "-b", "2M")
    assert code == 0 and said in out  # a plan is possible all the same
    ours(table("work", shop, folder=tmp_path / "claude work"))
    quote = '"' if laststand.WINDOWS else "'"
    said = f" with CLAUDE_CONFIG_DIR={quote}{tmp_path.as_posix()}/claude work{quote}\n"
    assert call(capsys, "run", shop, "-b", "2M", "--yes")[2].endswith(said)  # so that it can be copied


def test_nobody_is_asked_about_a_folder_that_nobody_can_get_to(tmp_path, capsys, started, closed):
    shop = a_repo(tmp_path, "shop")
    ours(table("work", shop, folder=closed(tmp_path / "closed") / "claude"))
    code, out, err = call(capsys, "run", shop, "-b", "2M", "--yes")
    assert (code, out) == (2, "") and err.startswith("error: nobody is logged in for [login.work]. ")
    assert started() == []


@pytest.mark.parametrize("who, said", [
    ({"loggedIn": False}, "nobody is logged in for [login.work]. To do so, run `claude` once with CLAUDE_CONFIG_DIR="),
    ({"authMethod": "api_key", "apiKeySource": "ANTHROPIC_API_KEY"}, "the key from ANTHROPIC_API_KEY would pay"),
    ({"authMethod": "api_key", "apiKeySource": "/login managed key"}, "the key from /login managed key would pay"),
    ({"authMethod": "api_key"}, "an API key would pay"),
    ({"authMethod": "api_key_helper", "apiKeySource": "apiKeyHelper"}, "the key from apiKeyHelper would pay"),
    ({"authMethod": "third_party", "apiProvider": "bedrock"}, "your bedrock account would pay"),
    ({"authMethod": "oauth_token"}, "a token from an Anthropic profile or from settings would pay"),
    ({"authMethod": "new"}, "something that `claude` calls new would pay"),
    ({"configDirectory": "/somewhere/else"}, "`claude` uses /somewhere/else here, and not the folder of [login.work]"),
    ({"configDirectory": "/some\nerror: where"}, "`claude` uses /some error: where here, and not the folder of "),
    (["loggedIn"], "`claude auth status` gave no usable answer about [login.work], so nobody knows who would pay"),
    ({"configDirectory": None}, "`claude` does not say which folder it uses, and it has to be that of [login.work]"),
    ({"configDirectory": ""}, "`claude` does not say which folder it uses, and it has to be that of [login.work]"),
    ({"configDirectory": ["x"]}, "`claude` does not say which folder it uses, and it has to be that of [login.work]"),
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


def test_no_model_is_asked_to_score_jobs_if_that_login_cannot_pay(tmp_path, capsys, monkeypatch, started):
    """A plan is free, and shown all the same. But --smart is a session as well."""
    shop, folder = a_repo(tmp_path, "shop"), tmp_path / "claude-work"
    folder.mkdir()
    ours(table("work", shop, folder=folder))
    monkeypatch.setenv("WHO", json.dumps({"authMethod": "api_key", "apiKeySource": "ANTHROPIC_API_KEY"}))
    code, out, _ = call(capsys, "plan", shop, "-b", "2M", "--smart")
    assert code == 0 and "scoring" not in {what for what, _ in started()}
    assert "\nnote: oracle skipped: the key from ANTHROPIC_API_KEY would pay, and not a plan. " in out
    ours(table("work", shop / "src", folder=folder))  # and here nobody knows which login it would be
    code, out, _ = call(capsys, "plan", shop, "-b", "2M", "--smart")
    assert code == 0 and started() == [] and "\nnote: oracle skipped: [login.work] names " in out
    ours("")  # without a deadline a run could not start. That does not matter to the scores
    monkeypatch.setenv("WHO", "{}")
    monkeypatch.delitem(laststand.BUILT_IN["mode"]["burn"], "deadline")
    out = call(capsys, "plan", shop, "-b", "2M", "--smart")[1]
    assert "scoring" in {what for what, _ in started()} and "To run this, add --deadline" in out


@pytest.mark.parametrize("version, enough", [("2.1.248", False), ("2.1.285", False), ("2.1.286", True)])
def test_a_login_with_a_name_needs_a_claude_that_tells_a_plan_from_an_api_account(
        tmp_path, capsys, monkeypatch, started, version, enough):
    shop, folder = a_repo(tmp_path, "shop"), tmp_path / "claude-work"
    folder.mkdir()
    monkeypatch.setenv("VERSION", version)
    assert call(capsys, "run", shop, "-b", "2M", "--yes", "--only", "bughunt")[0] == 0  # the normal one does not
    ours(table("work", shop, folder=folder))
    code, _, err = call(capsys, "run", shop, "-b", "2M", "--yes", "--only", "bughunt", "--again")
    assert (code, err) == (0, "") if enough else (code, err) == (
        2, f"error: Claude Code 2.1.286 or later is needed for [login.work], this is {version}: run `claude update`\n")


def test_the_folder_that_claude_has_used_can_be_spelt_in_another_way(tmp_path, capsys, monkeypatch, started):
    shop, folder = a_repo(tmp_path, "shop"), tmp_path / "claude-work"
    folder.mkdir()
    ours(table("work", shop, folder=folder))
    monkeypatch.setenv("WHO", json.dumps({"configDirectory": f"{shop}/../claude-work"}))
    assert call(capsys, "run", shop, "-b", "2M", "--yes", "--only", "bughunt")[0] == 0
    assert "job" in {what for what, _ in started()}


@pytest.mark.parametrize("auth, late", [("no JSON", None), (PLAN_LOGIN, "--version"), (PLAN_LOGIN, "status")])
def test_a_login_that_nobody_can_ask_about_pays_for_nothing(tmp_path, capsys, monkeypatch, auth, late):
    shop, folder = a_repo(tmp_path, "shop"), tmp_path / "claude-work"
    folder.mkdir()
    ours(table("work", shop, folder=folder))
    answer_auth(monkeypatch, auth, late=late)
    code, out, err = call(capsys, "run", shop, "-b", "2M", "--yes")
    assert (code, out) == (2, "") and err == (
        "error: `claude auth status` gave no usable answer about [login.work], so nobody knows who would pay\n")


# ----------------------------------------------------------------- several repositories

MAX, TEAM = "your Claude max plan", "your Claude team plan (work)"
OUT = "nobody is logged in for [login.work]"


def window(used, minutes=60, model=""):
    """A limit: of a session, or of the week of one model."""
    return laststand.Window("weekly_scoped" if model else "session", f"Current week ({model})" if model else
                            "Current session", used, laststand.time.time() + 60 * minutes, model)


@pytest.fixture
def states(monkeypatch):
    """What `claude` says about each login, by its name: who that is, or its windows. A run asks for them."""
    found = {}
    monkeypatch.setattr(laststand, "preflight", lambda login: found.get(
        f"who {login.name}", ({"": MAX, "work": TEAM}.get(login.name, f"your Claude pro plan ({login.name})"), "")))
    monkeypatch.setattr(laststand, "usage", lambda payer, login: (found.get(login.name, []), False))
    return found


@pytest.fixture
def paid(monkeypatch):
    """Which login has paid for which repository: a (folder, login) pair for each session. `paid.work` can do a job,
    and None means that it went well."""
    seen = SimpleNamespace(sessions=[], work=lambda folder, live: None)

    def session(prompt, cwd, *_, live, login, **__):
        folder = laststand.state_dir(cwd)
        seen.sessions.append((folder, login.name))
        return seen.work(folder.name.rsplit("-", 1)[0], live) or Result(True, 1000, 0.01, "Nothing found.")
    monkeypatch.setattr(laststand, "run_claude", session)
    return seen


@pytest.fixture
def four(tmp_path, states):
    """Four repositories, the smallest first: `work` pays for the second and the last one."""
    roots = [sized(tmp_path, name, count) for count, name in enumerate(("one", "two", "three", "four"), 1)]
    ours(table("work", roots[1], roots[3]))
    return roots


def test_a_plan_says_which_login_pays_for_what(four, capsys):
    code, out, err = call(capsys, "plan", *four, "-b", "2M")
    top, *parts = re.split(r"\nrepository \d of 4: ", out)
    assert (code, err) == (0, "") and f"\npaid by: {MAX}\npaid by: {TEAM}\n" in top
    assert [part.splitlines()[0] for part in parts] == [
        f"{root}, paid by {payer}" for root, payer in zip(four, (MAX, TEAM, MAX, TEAM), strict=True)]
    assert out.count("paid by: ") == 2 and "a Claude plan is not billed per token" in top
    _, plan, _ = planned(capsys, *four, "-b", "2M")
    assert [one["paid_by"] for one in plan["repositories"]] == [MAX, TEAM, MAX, TEAM]
    assert plan["paid_by"] == f"{MAX} and {TEAM}" and plan["problem"] == ""
    for roots, payer in ((four[0], four[2]), MAX), ((four[1], four[3]), TEAM):  # with one login all is as it was
        out = call(capsys, "plan", *roots, "-b", "2M")[1]
        assert out.count("paid by") == 1 and f"\npaid by: {payer}\n" in out
        assert planned(capsys, *roots, "-b", "2M")[1]["paid_by"] == payer


def test_without_a_terminal_there_is_one_reason_for_all(four, capsys, states, paid):
    """That is not the fault of any login. So it says nothing about them."""
    states.update({"": [window(20)], "work": [window(30)]})
    assert call(capsys, "run", *four, "-b", "2M") == (
        2, "", "error: nobody is here to agree to what this costs. To run it without a question, add --yes\n")


def test_the_question_names_all_that_pay(four, capsys, monkeypatch, states):
    questions = []
    monkeypatch.setattr(laststand, "somebody_is_here", lambda: True)
    monkeypatch.setattr(laststand, "confirm", lambda question: questions.append(question))
    states.update({"": [window(20)], "work": [window(30)]})
    code, out, _ = call(capsys, "run", *four, "-b", "2M")
    assert code == 1 and questions == [
        f"\nSpend up to 1.9M tokens now, in 4 repositories, paid by {MAX} and {TEAM}? [y/N] "]
    first, second = out.split("\ntokens count ")[0].split("\npaid by: ")[1:]
    assert first.startswith(f"{MAX}\n  Current session: 20% used, ")
    assert second.startswith(f"{TEAM}\n  Current session: 30% used, ")


def test_what_to_do_about_an_api_account_is_not_a_part_of_the_question(four, capsys, monkeypatch, states):
    """"...to use it, unset the key and your Claude team plan (work)?" """
    questions, key = [], "an API account, billed per token (key from /login managed key)"
    states["who "] = f"{key}. Your Claude plan is not used", ""
    monkeypatch.setattr(laststand, "somebody_is_here", lambda: True)
    monkeypatch.setattr(laststand, "confirm", lambda question: questions.append(question))
    out = call(capsys, "run", *four, "-b", "2M")[1]
    assert out.count("Your Claude plan is not used") == 1 and f"\npaid by: {key}. Your Claude plan is not used\n" in out
    assert f"\nrepository 1 of 4: {four[0]}, paid by {key}\n" in out
    call(capsys, "run", four[0], "-b", "2M")
    assert [question.partition(" now, ")[2] for question in questions] == [
        f"in 4 repositories, paid by {key} and {TEAM}? [y/N] ", f"paid by {key}? [y/N] "]
    assert planned(capsys, *four, "-b", "2M")[1]["paid_by"] == f"{key} and {TEAM}"


def test_a_plan_says_for_which_ones_nobody_would_pay_yet(four, capsys, states):
    states["who work"] = "", OUT
    out = call(capsys, "plan", *four, "-b", "2M")[1]
    assert f"\npaid by: {MAX}\npaid by: nobody yet: {OUT}\n" in out
    nobody = "nobody yet ([login.work])"
    assert re.findall(r"\nrepository \d of 4: (.*)", out) == [
        f"{root}, paid by {payer}" for root, payer in zip(four, (MAX, nobody, MAX, nobody), strict=True)]
    _, plan, _ = planned(capsys, *four, "-b", "2M")
    assert (plan["paid_by"], plan["problem"]) == (MAX, OUT)
    out = call(capsys, "plan", four[1], four[3], "-b", "2M")[1]
    assert out.count("paid by") == 1  # it goes for both


@pytest.mark.parametrize("seed", range(8))
def test_no_session_ever_starts_with_another_login(tmp_path, capsys, states, paid, seed):
    """Whatever the folders, the budget, and what the jobs cost."""
    roll = random.Random(seed)
    roots = [sized(tmp_path / roll.choice("ab"), f"repo{n}", roll.randint(1, 6)) for n in range(5)]
    tables, whose = {"x": [], "y": [], "z": []}, {}
    for root in roots:
        if name := roll.choice(["", "x", "y", "z"]):
            tables[name].append(root)
        whose[laststand.state_dir(root)] = name
    ours("".join(table(name, *repos) for name, repos in tables.items()))
    paid.work = lambda name, live: roll.random() < 0.1 and Result(
        False, 1000, 0.01, error="API Error: 529 Overloaded", outage=True) or None
    code, r, _ = ran(capsys, *roll.sample(roots, 5), "-b", roll.choice(["200k", "3M"]), "-j", str(roll.randint(1, 4)),
                     *(["--smart"] if roll.random() < 0.5 else []))
    assert paid.sessions and all(login == whose[folder] for folder, login in paid.sessions) and code in (0, 1)
    for one in r["repositories"]:
        name = whose[laststand.state_dir(laststand.Path(one["repo"]))]
        assert one["paid_by"] == (f"your Claude pro plan ({name})" if name else MAX)


@pytest.mark.parametrize("state, why", [
    ({"work": [window(100)]}, f"the limit of {TEAM} is reached, and laststand does not go beyond it"),
    ({"work": [window(100, model="Opus")]}, f"the limit of opus in {TEAM} is reached. Name other models with --models"),
    ({"who work": ("", OUT)}, OUT)])
def test_a_login_that_cannot_pay_leaves_out_what_it_is_for(four, capsys, states, paid, state, why):
    """No other login pays instead. What it could have had is for the others."""
    states.update(state)
    code, r, _ = ran(capsys, *four, "-b", "2M", "--models", "opus")
    assert code == 0 and {login for _, login in paid.sessions} == {""}
    assert [one["repo"] for one in r["repositories"]] == [str(four[0]), str(four[2])]
    assert r["left_out"] == [{"repo": str(root), "why": why} for root in (four[1], four[3])]
    assert r["stop"] == "all have had their turn" and r["paid_by"] == MAX
    out = call(capsys, "run", *four, "-b", "2M", "--yes", "--models", "opus", "--again")[1]
    assert f"\npaid by: {MAX}\n" in out and f"paid by: {TEAM}" not in out
    assert f"\nnote: without {four[1]}: {why}\nnote: without {four[3]}: {why}\n" in out
    assert f"\nrepository 1 of 2: {four[0]}, with up to 950.0k tokens, " in out  # half of it, and not a quarter


def test_if_no_login_can_pay_each_says_how_full_it_is(four, capsys, states, paid):
    states.update({"": [window(100, 90)], "work": [window(100, 30)]})
    code, out, err = call(capsys, "run", *four, "-b", "2M", "--yes")
    assert code == 2 and paid.sessions == [] and err.startswith("error: none of these repositories can be used\n")
    assert [line.split(", resets")[0] for line in out.splitlines()] == [
        f"paid by: {MAX}", "  Current session: 100% used", f"paid by: {TEAM}", "  Current session: 100% used"]
    for root, payer in zip(four, (MAX, TEAM, MAX, TEAM), strict=True):
        assert f"\nwithout {root}: the limit of {payer} is reached, " in err
    states["who work"] = "", OUT
    code, out, err = call(capsys, "run", four[1], four[3], "-b", "2M", "--yes")
    assert (code, out, err) == (2, "", f"error: {OUT}\n")


@pytest.mark.parametrize("over, result", [
    (laststand.LIMIT, Result(False, 100, 0.01, error=laststand.LIMIT, outage=True)),
    (laststand.OVERAGE, Result(True, 100, 0.01, "done")),
    ("", Result(False, 100, 0.01, error="API Error: 529 Overloaded", outage=True))])
def test_what_ends_one_login_does_not_end_the_others(four, capsys, paid, turns, over, result):
    why = over or result.error

    def work(name, live):
        if name == "two":
            live.over = over
            return result
    paid.work = work
    code, r, _ = ran(capsys, *four, "-b", "2M", "-j", "1")
    assert code == r["exit"] == 1 and [turn.name for turn in turns] == ["one", "two", "three"]
    last = r["repositories"][3]
    assert (last["repo"], last["jobs"], last["stop"]) == (str(four[3]), [], f"its turn has not come: {why}")
    assert r["left_out"] == [] and r["stop"] == why
    assert turns[2].may == pytest.approx(1_900_000 - sum(one["spent"] for one in r["repositories"][:2]))  # all of it
    out = call(capsys, "run", *four, "-b", "2M", "--yes", "--again")[1]
    assert f"\nrepository 4 of 4: {four[3]}, paid by {TEAM}: its turn has not come: {why}\n" in out


def test_whoever_had_no_login_left_is_not_told_about_ctrl_c(four, capsys, paid):
    """The turn of that one would not have come anyway."""
    def work(name, live):
        if name == "two":
            live.over = laststand.LIMIT
            return Result(False, 100, 0.01, error=laststand.LIMIT, outage=True)
        return ctrl_c(live) if name == "three" else None
    paid.work = work
    code, r, _ = ran(capsys, *four, "-b", "2M", "-j", "1")
    assert code == 130 and r["stop"] == "interrupted" and [one["stop"] for one in r["repositories"][1:]] == [
        f"stopped: {laststand.LIMIT}", "interrupted", f"its turn has not come: {laststand.LIMIT}"]


@pytest.mark.parametrize("last", ["three", "four"])
def test_the_end_says_that_a_limit_was_reached_even_if_nobody_was_waiting(four, capsys, paid, last):
    """The last one of a login has cut its own work short. That is no reason to say that all is well."""
    def work(name, live):
        if name == last:
            live.over = laststand.LIMIT
            return Result(False, 100, 0.01, error=laststand.LIMIT, outage=True)
    paid.work = work
    code, r, _ = ran(capsys, *four, "-b", "2M", "-j", "1")
    assert code == 1 and len(r["repositories"]) == 4 and r["left_out"] == [] and r["stop"] == laststand.LIMIT


@pytest.mark.parametrize("last", ["two", "four"])
def test_a_login_can_come_to_its_limit_while_the_jobs_are_scored(four, capsys, paid, last):
    """If its other repositories have their scores by then, no job of theirs could run any more. And if they have none
    yet, it is not even asked."""
    def work(name, live):
        if name == last:
            live.over = laststand.LIMIT
            return Result(False, 100, 0.01, error=laststand.LIMIT, outage=True)
    paid.work = work
    code, r, err = ran(capsys, *four, "-b", "2M", "--smart")
    assert code == 0 and [one["repo"] for one in r["repositories"]] == [str(four[0]), str(four[2])]
    [first, *_] = re.findall(r"^plan: .* of the (\S+ tokens) that", err.split("\nrepository 1 of 2")[1], re.M)
    assert first == "950.0k tokens"  # half of all, since only two are left
    assert r["left_out"] == [{"repo": str(root), "why": f"{laststand.LIMIT}. No job was started"}
                             for root in (four[1], four[3])]
    asked = ["", "work", "", "work"] if last == "four" else ["", "work", ""]
    assert [login for _, login in paid.sessions] == asked + [""] * (len(paid.sessions) - len(asked))
    code, out, err = call(capsys, "run", four[1], four[3], "-b", "2M", "--smart", "--yes")
    assert (code, err) == (2, f"error: {laststand.LIMIT}. No job was started\n") and "\nplan: " not in f"\n{out}"


@pytest.mark.parametrize("of_work, last", [("one two", "one"), ("one two", "two"), ("one three", "one"),
                                           ("one three", "three")])
def test_once_a_login_has_ended_its_part_is_for_the_others(tmp_path, capsys, states, paid, turns, of_work, last):
    """Wherever its repositories are in the queue, and whether they have their scores by then or not."""
    roots = {name: sized(tmp_path, name, count) for count, name in enumerate(("one", "two", "three"), 1)}
    ours(table("work", *(roots[name] for name in of_work.split())))
    [other] = (root for name, root in roots.items() if name not in of_work.split())

    def work(name, live):
        if name == last:
            live.over = laststand.LIMIT
            return Result(False, 100, 0.01, error=laststand.LIMIT, outage=True)
    paid.work = work
    code, r, _ = ran(capsys, *roots.values(), "-b", "2M", "--smart")
    assert code == 0 and [one["repo"] for one in r["repositories"]] == [str(other)]
    assert r["left_out"] == [{"repo": str(roots[name]), "why": f"{laststand.LIMIT}. No job was started"}
                             for name in of_work.split()]
    assert r["paid_by"] == f"{TEAM} and {MAX}"  # the scores cost something as well
    assert turns[0].may == pytest.approx(1_900_000, rel=0.001)  # all but what the scores have cost
    out = call(capsys, "run", *roots.values(), "-b", "2M", "--smart", "--yes", "--again")[1]
    if last != "three":  # by then, the one in the middle has its plan
        assert len(set(re.findall(r"of the (\S+ tokens) that it may spend", out))) == 1


def test_only_those_that_have_paid_are_said_to_have(four, capsys, paid):
    paid.work = lambda name, live: ctrl_c(live)
    code, r, _ = ran(capsys, *four, "-b", "2M", "-j", "1")
    assert code == 130 and len(paid.sessions) == 1 and r["spent"] > 0 and r["paid_by"] == MAX


def test_without_a_deadline_the_first_reset_of_all_logins_counts(four, capsys, monkeypatch, states, paid):
    monkeypatch.delitem(laststand.BUILT_IN["mode"]["burn"], "deadline")
    states.update({"": [window(10, 90.5)], "work": [window(20, 30.5)]})
    code, out, err = call(capsys, "run", *four, "-b", "2M", "--yes")
    assert code == 2 and paid.sessions == [] and err == (
        "error: mode burn spends all it can, so it has to know until when. Add --deadline 30m, for example. Or spend "
        "little, on what is worth most: --mode conserve\n")
    assert [line.split(", resets")[0] for line in out.splitlines()] == [
        f"paid by: {MAX}", "  Current session: 10% used", f"paid by: {TEAM}", "  Current session: 20% used"]


def test_tokens_count_the_same_in_all_of_them(four, capsys, states, paid):
    """One login has no Opus left, the other one has. A token of Haiku is still the same part of the budget."""
    states["work"] = [window(100, model="Opus")]
    options = "-b", "3M", "--models", "haiku,opus"
    code, r, _ = ran(capsys, *four, *options)
    used = [{job["model"] for job in one["jobs"]} for one in r["repositories"]]
    assert code == 0 and "opus" in used[0] | used[2] and used[1] | used[3] == {"haiku"}
    counting = "tokens count at the price of opus: a haiku token is 0.025"
    assert {one["counting"] for one in r["repositories"]} == {counting}
    assert r["repositories"][1]["spent"] == pytest.approx(len(r["repositories"][1]["jobs"]) * 1000 * 0.025)
    out = call(capsys, "run", *four, *options, "--yes", "--again")[1]
    assert f"\n{counting}\n" in out and out.count("\nnote: without opus: that limit is reached\n") == 2
    states[""] = [window(100, model="Opus")]  # now no login has any
    r = ran(capsys, *four, *options, "--again")[1]
    assert {one["counting"] for one in r["repositories"]} == {""}  # so there is nothing to compare


def test_one_that_nobody_can_say_a_login_for_does_not_hold_up_the_others(four, capsys, paid):
    ours(table("work", four[1], four[2] / "src"))
    why = f"[login.work] names {four[2] / 'src'}, and that is only a part of this repository. "
    code, r, _ = ran(capsys, *four, "-b", "2M")
    assert code == 0 and [one["why"].startswith(why) for one in r["left_out"]] == [True]
    assert {folder.name.rsplit("-", 1)[0]: login for folder, login in paid.sessions} == {
        "one": "", "two": "work", "four": ""}
    code, plan, _ = planned(capsys, *four, "-b", "2M", "--again")  # to look at a plan is free
    assert code == 0 and [one["problem"].startswith(why) for one in plan["repositories"]] == [False, False, True, False]
    assert plan["problem"].startswith(why)
    out = call(capsys, "plan", *four, "-b", "2M", "--again")[1]
    assert f"\npaid by: {MAX}\npaid by: {TEAM}\npaid by: nobody yet: {why}" in out
    assert f"\nrepository 2 of 4: {four[1]}, paid by {TEAM}\n" in out
    assert f"\nrepository 3 of 4: {four[2]}, paid by nobody yet\n" in out
    ours(table("work", four[1], four[2] / "src", four[3] / "src"))
    out = call(capsys, "plan", *four, "-b", "2M", "--again")[1]
    assert out.count("\npaid by: nobody yet: [login.work] names ") == 2  # each has its own reason
    ours(table("work", four[1], four[2] / "src"))
    paid.sessions.clear()
    code, out, _ = call(capsys, "run", *four, "-b", "2M", "--yes", "--executor", "mock", "--again")
    assert code == 0 and paid.sessions == [] and " in 4 repositories" in out and "[login" not in out  # nobody pays


def test_a_run_writes_down_who_has_paid(four, capsys, paid):
    assert call(capsys, "run", four[1], "-b", "2M", "--yes", "--models", "haiku,opus")[0] == 0
    [r] = records(four[1])
    assert r["paid_by"] == TEAM and f"\n- mode: burn\n- paid by: `{TEAM}`\n- spent: " in report_of(four[1])
    assert re.search(r"\n- spent: .*\n- tokens count at the price of opus: .*\n- ended: ", report_of(four[1]))
    assert call(capsys, "run", four[0], "-b", "2M", "--yes", "--executor", "mock")[0] == 0
    [r] = records(four[0])
    assert r["paid_by"] == "nobody, this is a mock run"
    assert "\n- paid by: `nobody, this is a mock run`\n" in report_of(four[0])
    r = ran(capsys, *four, "-b", "2M", "--again")[1]
    assert r["paid_by"] == f"{MAX} and {TEAM}"
    assert [one["paid_by"] for one in r["repositories"]] == [MAX, TEAM, MAX, TEAM]


def report_of(root):
    [path] = laststand.state_dir(root).glob("report-*.md")
    return path.read_text(encoding="utf-8")


# ----------------------------------------------------------------- laststand without a command

def week(used, hours):
    return laststand.Window("weekly_all", "Current week (all models)", used, laststand.time.time() + 3600 * hours)


def overview(capsys):
    """What it shows, without the times, which are always other ones."""
    code, out, err = call(capsys)
    return code, re.sub(r", resets [^.\n]*", "", out), err


USES = "this uses some of what would be lost. It shows you the plan first, and asks:"
LITTLE = "this spends little, on what is worth most. It shows you the plan first, and asks:"
SMALL = "Claude does not say how many tokens you have left. So begin small, and look here again afterwards.\n"


@pytest.mark.parametrize("command", [[], ["plan", "-b", "2M"], ["run", "-b", "2M", "--yes"]])
def test_a_mistake_in_the_options_for_claude_is_said_before_anybody_is_asked(capsys, monkeypatch, code, command):
    """Without a command, all logins are asked at the same time, and each of these threads would crash."""
    asked = []
    monkeypatch.setattr(laststand, "claude_cli", lambda args, login: asked.append(args))
    for name in "one", "two":
        (code / f"login-{name}").mkdir()
    ours("".join(table(name, a_repo(code / "work", name), folder=code / f"login-{name}") for name in ("one", "two")))
    monkeypatch.setenv("LASTSTAND_CLAUDE_ARGS", "--settings my.json")
    monkeypatch.chdir(code / "work" / "one")
    assert call(capsys, *command) == (
        2, "", 'error: LASTSTAND_CLAUDE_ARGS: --settings takes the whole path of a file, and "my.json" is none\n')
    assert asked == []


def test_it_shows_all_logins_the_most_urgent_first(capsys, states, code):
    ours(table("work", code / "work") + table("spare", code))
    states.update({"": [week(90, 60)], "work": [window(10, 200), week(40, 20)],
                   "spare": [window(50, 100), week(100, 50)]})  # only its session ends sooner
    assert overview(capsys) == (0, f"""\
paid by: {TEAM}
  Current session: 10% used. If it goes on like this, 70% will be lost then
  Current week (all models): 40% used. If it goes on like this, 55% will be lost then

In a repository of [login.work], {USES}

  laststand run -b 2M --mode burn --deadline 2h

paid by: your Claude pro plan (spare)
  Current session: 50% used. If it goes on like this, 25% will be lost then
  Current week (all models): 100% used

Until that resets, laststand starts no job. It is free to see what a budget buys:

  laststand plan -b 2M --no-smart

paid by: {MAX}
  Current week (all models): 90% used. If it goes on like this, it is used up in about 12 h

There is nothing to spare before the current week resets. In any other repository, {LITTLE}

  laststand run -b 500k --mode conserve

{SMALL}""", "")


def test_a_login_with_a_problem_does_not_hide_the_others(capsys, states, monkeypatch, code):
    asked, usage = [], laststand.usage
    monkeypatch.setattr(laststand, "usage", lambda payer, login: asked.append(login.name) or usage(payer, login))
    ours(table("work", code / "work"))
    states.update({"": [week(40, 20)], "who work": ("", OUT)})
    code, out, err = overview(capsys)
    assert (code, err) == (0, "") and out.endswith(f"--deadline 2h\n\npaid by: nobody yet: {OUT}\n\n{SMALL}")
    assert asked == [""]  # to ask in a folder that is not there would make it
    states.update({"who ": ("", "claude is not logged in"), "who work": (TEAM, "")})
    code, out, err = overview(capsys)
    assert (code, err) == (0, "") and out.startswith("paid by: nobody yet: claude is not logged in\n\n")
    assert f"\n\npaid by: {TEAM}\n" in out
    states["who work"] = "", OUT
    assert call(capsys) == (2, "", f"error: claude is not logged in\n{OUT}\n")
    states["who work"] = states["who "] = "", "claude is not there"  # that is one problem, and not two
    assert call(capsys) == (2, "", "error: claude is not there\n")


def test_a_login_without_a_repository_is_only_shown(capsys, states):
    ours(table("work"))
    states.update({"": [week(90, 60)], "work": [week(40, 20)]})
    assert overview(capsys)[1].startswith(
        f"paid by: {TEAM}\n  Current week (all models): 40% used. If it goes on like this, 55% will be lost then\n\n"
        "Nothing uses this login yet. Name your repositories in [login.work]\n\npaid by: ")
    assert json.loads(call(capsys, "status", "--json")[1])["logins"][0]["next"] == ""


def test_a_program_gets_all_logins(capsys, states, code):
    ours(table("work", code / "work") + table("me", code))
    states.update({"": [week(40, 20)], "work": [week(100, 50)], "who me": ("", "nobody is logged in for [login.me]")})
    result, out, _ = call(capsys, "status", "--json")
    found = json.loads(out)
    version, (work, me) = found.pop("version"), found.pop("logins")
    assert (result, version) == (0, laststand.VERSION) and set(work) == set(me) == {*found, "name", "repos"}
    assert [(one["paid_by"], one["problem"], one["next"]) for one in (found, work, me)] == [
        (MAX, "", "laststand run -b 2M --mode burn --deadline 2h"), (TEAM, "", "laststand plan -b 2M --no-smart"),
        ("", "nobody is logged in for [login.me]", "")]
    assert [[one["used"] for one in part["windows"]] for part in (found, work, me)] == [[40], [100], []]
    assert (work["name"], work["repos"], me["name"], me["repos"]) == ("work", [str(code / "work")], "me", [str(code)])


def test_all_of_them_are_asked_at_the_same_time(capsys, monkeypatch, code):
    """So it takes as long as the slowest one, and not as long as all of them."""
    ours(table("work", code / "work") + table("me", code))
    who, how_much = threading.Barrier(3, timeout=20), threading.Barrier(3, timeout=20)
    monkeypatch.setattr(laststand, "preflight", lambda login: who.wait() is None or (MAX + login.name, ""))
    monkeypatch.setattr(laststand, "usage", lambda *_: how_much.wait() is None or ([], False))
    assert call(capsys)[0] == 0 and not who.broken and not how_much.broken


@pytest.mark.skipif(laststand.WINDOWS, reason="a signal cannot be sent to oneself there")
def test_nobody_has_to_wait_for_an_answer(capsys, monkeypatch, code):
    ours(table("work", code / "work"))
    never, waiting = threading.Event(), []

    def preflight(login):
        if login.name:
            waiting.append(threading.current_thread())
            never.wait(30)
        else:
            threading.Timer(0.3, os.kill, [os.getpid(), signal.SIGINT]).start()  # as a terminal does it
        return MAX, ""
    monkeypatch.setattr(laststand, "usage", lambda *_: ([], False))
    monkeypatch.setattr(laststand, "preflight", preflight)
    began = time.monotonic()
    try:
        assert call(capsys)[0] == 130 and time.monotonic() - began < 10
        assert [thread.daemon for thread in waiting] == [True]  # or Python itself would wait for it in the end
    finally:
        never.set()
        for thread in waiting:
            thread.join(10)


@pytest.mark.skipif(laststand.WINDOWS, reason="a signal cannot be sent to oneself there")
@pytest.mark.parametrize("answered", [False, True])
def test_ctrl_c_also_ends_what_is_asked_about_the_other_logins(capsys, monkeypatch, tmp_path, answered):
    """They are asked with a `claude` of their own, and it can take that one long to give up. The normal one may have
    answered by then: before Python 3.13, a thread counts as ended if Ctrl-C hits a join() of it."""
    program, pids = tmp_path / "claude.py", tmp_path / "pids"
    program.write_text(
        f"import os, sys, time\nif {answered} and 'CLAUDE_CONFIG_DIR' not in os.environ:\n    sys.exit()\n"
        f"with open({str(pids)!r}, 'a') as fh:\n    fh.write(f'{{os.getpid()}}\\n')\ntime.sleep(60)\n")
    monkeypatch.setattr(laststand, "claude_command", lambda: [sys.executable, str(program)])
    monkeypatch.setattr(laststand, "claude_cli", REAL_CLAUDE_CLI)
    (tmp_path / "one").mkdir()
    ours(table("work", folder=tmp_path / "one"))

    def started():
        return pids.read_text().split() if pids.exists() else []

    def press():
        until(lambda: len(started()) == (1 if answered else 2))
        time.sleep(0.3 * answered)
        os.kill(os.getpid(), signal.SIGINT)  # as a terminal does it: raise_signal() would only wake up this thread
    began, key = time.monotonic(), threading.Thread(target=press)
    key.start()
    code, _, _ = call(capsys)
    key.join()
    assert code == 130 and started() and all(until(lambda pid=int(pid): gone(pid)) for pid in started())
    assert time.monotonic() - began < 25  # after 30 seconds, nobody waits for an answer any more


def elsewhere():
    return threading.current_thread() is not threading.main_thread()


@pytest.mark.skipif(laststand.WINDOWS, reason="a signal cannot be sent to oneself there")
def test_ctrl_c_also_ends_what_is_just_being_started(capsys, monkeypatch, tmp_path):
    """Then there is nothing to end yet when it comes, but right after that."""
    looked, late = threading.Event(), []

    class Asked(set):
        def __iter__(self):
            looked.set()
            return super().__iter__()

        def add(self, process):
            if elsewhere():
                late.append(process)
                os.kill(os.getpid(), signal.SIGINT)
                looked.wait(10)
            super().add(process)
    monkeypatch.setattr(laststand, "ASKED", Asked())
    monkeypatch.setattr(laststand, "claude_command", lambda: [
        sys.executable, "-c", "import time; time.sleep(60)" if elsewhere() else ""])
    monkeypatch.setattr(laststand, "claude_cli", REAL_CLAUDE_CLI)
    (tmp_path / "one").mkdir()
    ours(table("work", folder=tmp_path / "one"))
    began = time.monotonic()
    assert call(capsys)[0] == 130 and [until(lambda p=p: gone(p.pid)) for p in late] == [True]
    assert time.monotonic() - began < 25  # it would give up by itself after 30 seconds


@pytest.mark.skipif(laststand.WINDOWS, reason="a signal cannot be sent to oneself there")
def test_nothing_more_is_asked_after_ctrl_c(capsys, monkeypatch, tmp_path):
    """It can come between two questions about another login. The program has ended when that one would begin."""
    over, threads, started = threading.Event(), [], []

    class Asked(set):
        def add(self, process):
            started.append(elsewhere())
            super().add(process)

    def command():
        if elsewhere():
            threads.append(threading.current_thread())
            os.kill(os.getpid(), signal.SIGINT)
            over.wait(20)
        return [sys.executable, "-c", ""]
    monkeypatch.setattr(laststand, "ASKED", Asked())
    monkeypatch.setattr(laststand, "claude_command", command)
    monkeypatch.setattr(laststand, "claude_cli", REAL_CLAUDE_CLI)
    (tmp_path / "one").mkdir()
    ours(table("work", folder=tmp_path / "one"))
    assert call(capsys)[0] == 130
    over.set()
    threads[0].join(20)
    assert True not in started and capsys.readouterr().err == ""


def test_a_wrong_name_is_pointed_out_before_a_model_sees_anything(four, capsys, states, paid):
    """--smart starts a session before anybody can read the plan."""
    ours(table("work", four[0].with_name("fuor")) + table("me", "~/x", folder=four[0]))
    seen = []

    def work(name, live):
        seen.append(capsys.readouterr().out)
    paid.work = work
    note = f"note: [login.work] names what is not there: {four[0].with_name('fuor')}\n"
    for roots in four[:1], four[:2]:
        out = call(capsys, "run", *roots, "-b", "2M", "--smart", "--yes", "--again")[1]
        assert seen[0].count(note) == 1 and ("".join(seen) + out).count(note) == 2  # and with the plan
        seen.clear()
        assert note not in call(capsys, "run", *roots, "-b", "2M", "--smart", "--yes", "--executor", "mock")[1]
    assert call(capsys, "plan", *four, "-b", "2M", "--no-smart")[1].count(note) == 1


def test_a_folder_that_is_not_there_is_named(four, capsys, states, paid):
    """The name can be wrong, and then the normal login pays for what was meant. That must not go unnoticed."""
    gone = [four[0].with_name(name) for name in ("fuor", "a", "b", "c")]
    ours(table("work", four[1], gone[0]) + table("me", *gone[1:]))
    states[""] = [week(90, 60)]
    wrong = f"[login.work] names what is not there: {gone[0]}"
    others = f"[login.me] names what is not there: {', '.join(map(str, gone[1:]))}"
    out = call(capsys)[1]
    of_work, of_me = out.split("\npaid by: ")[1:]
    assert f"\n  {wrong}\n" in of_work and f"\n  {others}\n" in of_me and out.count("is not there") == 2
    for command in ["plan", *four], ["run", *four, "--yes"], ["plan", four[3]], ["run", four[2], "--yes"]:
        out = call(capsys, *command, "-b", "2M", "--again")[1]
        assert out.count(f"\nnote: {wrong}\n") == out.count(f"\nnote: {others}\n") == 1
    for command in ["run", *four, "--yes", "--executor", "mock", "-b", "2M"], ["scan", four[3]]:
        assert "is not there" not in call(capsys, *command)[1]  # nobody pays for that
    ours(table("work", *four))
    assert "is not there" not in call(capsys)[1] + call(capsys, "plan", *four, "-b", "2M", "--again")[1]
